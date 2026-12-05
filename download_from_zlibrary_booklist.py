"""
根据 zlibrary Booklist 批量下载电子书
1. 从配置文件读取帐号信息，并登录Zlibrary；
2. 读取剪贴板中的 Zlibrary Booklist 网址，访问对应的书单页面，解析并逐个下载电子书；
3. 将下载的电子书保存到以书单命名的文件夹中；
"""

from pathlib import Path
import asyncio
import time
from typing import List, Dict, Optional
from shutil import copy2
from curl_cffi.requests import exceptions as curl_exceptions
import pyperclip
from urllib.parse import urlparse, urljoin
import logging
from datetime import datetime
from library_index import generate_file_index, load_index_records
from zlibrary_booklist_workflow import (
    build_target_file_path,
    find_local_library_match,
    parse_booklist_html,
    safe_filename,
)
from zlibrary_runtime import ZLibraryAuth, create_zlibrary_client, load_zlibrary_auth

def setup_logging(save_dir: Path) -> logging.Logger:
    """配置日志记录器"""
    # 获取logger
    logger = logging.getLogger('zlibrary_downloader')

    # 如果logger已经有处理器，说明已经配置过，接返回
    if logger.handlers:
        return logger

    # 创建logs目录
    log_dir = save_dir / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)

    # 生成日志文件名
    log_file = log_dir / f'zlibrary_download_{datetime.now().strftime("%Y%m%d_%H%M%S")}.log'

    # 配置日志格式
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    # 文件处理器
    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    file_handler.setFormatter(formatter)

    # 控制台处理器
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    # 配置logger
    logger.setLevel(logging.INFO)
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    return logger

class BooklistDownloader:
    """Z-Library书单下载器"""

    def __init__(self, booklist_url: str, save_dir: Path = None, local_library_path: Path = None,
                 local_files_index: Dict = None, use_local_index: bool = True,
                 client=None, config: ZLibraryAuth = None):
        self.booklist_url = booklist_url
        self.save_dir = save_dir or Path("downloads")
        self.local_library_path = local_library_path
        self.use_local_index = use_local_index
        self.local_files_index = local_files_index if use_local_index else {}
        self.config = config if config is not None else ZLibraryAuth()
        self.client = client
        self.downloaded_books = set()
        self.max_workers = 10  # 并发下载数
        self.total_books = 0
        self.logger = setup_logging(self.save_dir)

        # 创建下载目录
        self.save_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    async def create(cls, booklist_url: str, save_dir: Path = None, local_library_path: Path = None,
                     local_files_index: Dict = None, use_local_index: bool = True):
        """Resolve credentials, open an authenticated client and log the account quota."""
        from env_config import load_zlibrary_env

        try:
            config = await load_zlibrary_auth()
        except Exception as e:
            print(f"读取 .env 账号配置失败: {e}")
            config = ZLibraryAuth()

        if not config.remix_userid or not config.remix_userkey:
            raise ValueError("缺少必要的认证信息：remix_userid 和 remix_userkey")

        proxies = list(load_zlibrary_env().get("proxies") or [])
        client = await create_zlibrary_client(config, proxies=proxies or None)

        downloader = cls(
            booklist_url, save_dir, local_library_path, local_files_index, use_local_index,
            client=client, config=config,
        )
        user_profile = (await client.get_profile())["user"]
        downloader.logger.info("\n登录信息:")
        downloader.logger.info(f"用户名: {user_profile.get('name', 'N/A')}")
        downloader.logger.info(f"邮箱: {user_profile.get('email', 'N/A')}")
        downloader.logger.info(f"今日已下载: {user_profile.get('downloads_today', 0)} 本")
        downloader.logger.info(f"下载上限: {user_profile.get('downloads_limit', 10)} 本")
        downloader.logger.info(f"剩余下载配额: {await client.get_downloads_left()} 本\n")
        return downloader

    async def close(self):
        if self.client is not None:
            await self.client.close()

        # 设置请求头
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        }

    def _load_downloaded_books(self) -> set:
        """加载已下载的书籍列表"""
        downloaded = set()
        if self.save_dir.exists():
            for ext in ['.epub', '.pdf', '.txt', '.mobi', '.azw3']:
                for file_path in self.save_dir.glob(f'*{ext}'):
                    if file_path.is_file():
                        downloaded.add(file_path.stem)
        return downloaded

    def _render_page_sync(self) -> str:
        """Render the booklist page with headless Chrome and return its DOM."""
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.common.exceptions import TimeoutException

        options = webdriver.ChromeOptions()
        options.add_argument('--headless')
        options.add_argument('--ignore-certificate-errors')
        options.add_argument('--ignore-ssl-errors')
        driver = webdriver.Chrome(options=options)

        try:
            driver.get(self.booklist_url)
            WebDriverWait(driver, 20).until(
                EC.presence_of_element_located((By.TAG_NAME, "z-bookcard"))
            )
            self.logger.info("正在加载书单页面……")

            retry_count = 0
            max_retries = 50
            while retry_count < max_retries:
                try:
                    show_more = WebDriverWait(driver, 10).until(
                        EC.presence_of_element_located((By.CLASS_NAME, "page-load-more"))
                    )
                    if not show_more.is_displayed():
                        self.logger.info("已加载所有内容")
                        break
                    driver.execute_script("arguments[0].click();", show_more)
                    retry_count += 1
                    self.logger.info(f"{retry_count}/{max_retries}  加载更多书籍...")
                    time.sleep(3)
                except TimeoutException:
                    self.logger.info("没有更多内容需要加载")
                    break
                except Exception as e:
                    self.logger.error(f"点击'Show more'按钮时出错: {e}")
                    retry_count += 1
                    time.sleep(2)
                if retry_count >= max_retries:
                    self.logger.info(f"达到最大点击次数限制({max_retries}次),继续处理已加载的内容……")

            return driver.page_source
        finally:
            driver.quit()

    async def parse_booklist(self) -> List[Dict[str, str]]:
        """解析书单页面，获取书籍信息列表"""
        try:
            page_content = await asyncio.to_thread(self._render_page_sync)
            booklist_title, books = parse_booklist_html(page_content)

            if booklist_title:
                self.logger.info(f"正在加载书单页面: {booklist_title}")
            else:
                self.logger.info("正在加载书单页面……")

            self.save_dir = self.save_dir / safe_filename(booklist_title)
            self.save_dir.mkdir(parents=True, exist_ok=True)
            self.downloaded_books = self._load_downloaded_books()

            if not books:
                self.logger.warning("未找到任何书籍元素，可能是页面结构发生变化")
                return []

            self.logger.info(f"成功解析 {len(books)} 本书籍信息")
            return books

        except Exception as e:
            self.logger.error(f"解析书单页面失败: {str(e)}")
            self.logger.debug("错误详情:", exc_info=True)
            return []

    async def download_book(self, book: Dict[str, str]) -> bool:
        """下载单本书籍"""
        try:
            # 检查是否已下载
            if book['title'] in self.downloaded_books:
                self.logger.info(f"[{len(self.downloaded_books)}/{self.total_books}] 已下载: 《{book['title']}》，跳过")
                return True

            # 构造文件名
            safe_book_title = safe_filename(book['title'])
            file_extension = book['format'].lower()

            # 仅在启用本地索引时进行本地文件搜索
            if self.use_local_index and self.local_files_index:
                source_path = find_local_library_match(book, self.local_files_index)
                if source_path:
                    target_stem = book['title'] if source_path.stem == book['title'] else safe_book_title
                    target_path = build_target_file_path(self.save_dir, target_stem, file_extension)

                    if not target_path.exists():
                        target_path.parent.mkdir(parents=True, exist_ok=True)
                        copy2(source_path, target_path)
                        self.downloaded_books.add(book['title'])
                        self.logger.info(f"\n[{len(self.downloaded_books)}/{self.total_books}] 在本地文件库中找到匹配文件，成功复制: \n{source_path} -> {target_path}\n")
                        return True
                    else:
                        self.logger.info(f"目标位置已存在同名文件: {target_path}，跳过……")
                        return True
            elif not self.use_local_index:
                self.logger.info("已禁用本地文件库搜索，直接进行网络下载...")

            # 如果本地没有找到，继续原有的下载逻辑
            self.logger.info(f"本地文件库中未找到匹配文件《{safe_book_title}》，继续从网络下载……")

            # 检查必要的字段
            if not book.get('book_id') or not book.get('title'):
                self.logger.error(f"错误：缺少必要的书籍信息")
                return False

            # 构造文件名
            file_path = build_target_file_path(self.save_dir, safe_book_title, file_extension)

            # 检查文件是否已存在
            if file_path.exists():
                self.logger.info(f"文件已存在: {file_path}，跳过")
                return True

            self.logger.info(f"正在搜索书籍信息: 《{book['title']}》(ID: {book['book_id']})")

            # 通过search API获取完整书籍信息
            book_detail = None

            # 第一次搜索：使用完整书名（包含格式后缀）
            try:
                search_results = await self.client.search(book['title'], extensions=[book['format']])

                if search_results and 'books' in search_results:
                    # 优先使用book_id精确匹配
                    for result in search_results['books']:
                        if str(result.get('id')) == str(book['book_id']):
                            book_detail = result
                            break
            except Exception as e:
                self.logger.warning(f"使用完整匹配搜索时出错: {str(e)}")

            # 如果第一次搜索未找到，尝试第二次搜索：仅使用书名
            if not book_detail:
                try:
                    search_results = await self.client.search(book['title'])
                    if search_results and 'books' in search_results:
                        # 使用标题匹配
                        for result in search_results['books']:
                            if str(result.get('title')) == str(book['title']):
                                book_detail = result
                                break
                except Exception as e:
                    self.logger.error(f"搜索书籍时出错: {str(e)}")
                    return False

            if not book_detail:
                self.logger.error(f"未找到匹配的书籍信息：《{book['title']}》")
                return False

            self.logger.info(f"正在下载: 《{book_detail['title']}》 ({book_detail['extension']})")

            # 使用API下载图书
            downloaded = await self.client.download_book(book_detail)
            if not downloaded:
                self.logger.error(f"下载《{book['title']}》未返回内容")
                return False
            filename, content = downloaded
            if not content:
                self.logger.error(f"下载失败: 《{book_detail['title']}》")
                return False

            # 保存文件
            file_path = build_target_file_path(self.save_dir, safe_book_title, book_detail['extension'])
            with file_path.open('wb') as f:
                f.write(content)

            self.downloaded_books.add(book['title'])
            self.logger.info(f"\n\n[{len(self.downloaded_books)}/{self.total_books}] 下载成功: {file_path}\n")

            return True

        except curl_exceptions.RequestException as e:
            self.logger.error(f"网络请求错误: {str(e)}")
            return False
        except KeyboardInterrupt:
            self.logger.info("\n用户中断下载")
            raise
        except Exception as e:
            self.logger.error(f"下载《{book['title']}》时出错: {str(e)}")
            return False

    def _safe_filename(self, filename: str) -> str:
        """生成安全的文件名"""
        return safe_filename(filename)

    async def run(self):
        """运行下载流程"""
        try:
            # 检查下载配额
            downloads_left = await self.client.get_downloads_left()
            self.logger.info(f"\n当前剩余下载配额: {downloads_left}")
            if downloads_left <= 0:
                self.logger.info("下载配额已用完，终止操作\n")
                return

            # 解析书单
            self.logger.info(f"正在解析书单: {self.booklist_url}")
            books = await self.parse_booklist()
            if not books:
                self.logger.info("未找到任何图书信息\n")
                return

            self.total_books = len(books)
            self.logger.info(f"找到 {self.total_books} 本图书")

            # 受限并发下载，配额耗尽即停止派发新任务
            semaphore = asyncio.Semaphore(self.max_workers)
            exhausted = asyncio.Event()

            async def download_one(book: Dict[str, str]) -> None:
                if exhausted.is_set():
                    return
                async with semaphore:
                    if exhausted.is_set():
                        return
                    try:
                        await self.download_book(book)
                    except Exception as e:
                        self.logger.error(f"下载《{book['title']}》时发生错误: {e}")
                        return
                    if await self.client.get_downloads_left() <= 0:
                        self.logger.info("\n下载配额已用完，停止后续下载\n")
                        exhausted.set()

            await asyncio.gather(
                *(
                    download_one(book)
                    for book in books
                    if book['title'] not in self.downloaded_books
                )
            )

            self.logger.info("\n下载完成!")
            self.logger.info(f"总计: {self.total_books} 本")
            self.logger.info(f"成功: {len(self.downloaded_books)} 本")
            self.logger.info(f"失败: {self.total_books - len(self.downloaded_books)} 本")
            self.logger.info(f"下载目录: {self.save_dir}")
            self.logger.info(f"剩余下载配额: {await self.client.get_downloads_left()}\n")

        except Exception as e:
            self.logger.error(f"运行下载流程时出错: {e}")

async def process_booklists_from_clipboard(save_dir: Path, base_url: str = "https://1lib.sk",
                                   local_library_path: Path = None, use_local_index: bool = True):
    """从剪贴板获取书单链接并处理下载"""
    # 添加logger初始化
    logger = setup_logging(save_dir)

    clipboard_content = await asyncio.to_thread(pyperclip.paste)

    # 处理每一行内容
    raw_urls = [line.strip() for line in clipboard_content.split('\n') if line.strip()]
    urls = []

    for raw_url in raw_urls:
        # 如果是完整URL
        if raw_url.startswith(('http://', 'https://')):
            if urlparse(raw_url).netloc.endswith('lib.sk'):
                urls.append(raw_url)
        # 如果是相对路径（以/开头）
        elif raw_url.startswith('/'):
            urls.append(urljoin(base_url, raw_url))
        # 如果不包含/，则跳过
        elif '/' not in raw_url:
            continue
        # 如果是纯路径（不以/开头）
        else:
            urls.append(urljoin(base_url, '/' + raw_url))

    if not urls:
        logger.error("剪贴板中未找到有效zlibrary书单链接")
        logger.info("请复制书单链接到剪贴板后重试")
        logger.info("支持的格式：")
        logger.info("1. 完整URL：https://1lib.sk/booklist/...")
        logger.info("2. 相对路径：/booklist/...")
        logger.info("3. 纯路径：booklist/...")
        exit(1)

    logger.info(f"找到 {len(urls)} 个书单链接:")
    for i, url in enumerate(urls, 1):
        logger.info(f"{i}. {url}")
    logger.info("")

    # 仅在启用本地索引时构建索引
    local_files_index = {}
    if use_local_index and local_library_path and local_library_path.exists():
        local_files_index = build_local_files_index(local_library_path)
    elif not use_local_index:
        logger.info("已禁用本地文件库索引功能")

    # 逐个处理书单
    for i, booklist_url in enumerate(urls, 1):
        logger.info("-" * 50)
        logger.info(f"处理第 {i}/{len(urls)} 个书单:")
        logger.info(f"URL: {booklist_url}")
        try:
            # 创建下载器时传入已建立的索引
            downloader = await BooklistDownloader.create(
                booklist_url,
                save_dir,
                local_library_path,
                local_files_index=local_files_index,
                use_local_index=use_local_index
            )
            try:
                # 检查下载配额
                if await downloader.client.get_downloads_left() <= 0:
                    logger.info("下载配额已用完，终止操作")
                    break
                await downloader.run()
            finally:
                await downloader.close()
        except KeyboardInterrupt:
            logger.info("\n用户中断下载")
            break
        except Exception as e:
            logger.error(f"处理书单时出错: {e}")
            continue

        # 书单间添加延时
        if i < len(urls):
            logger.info("\n等待5秒后处理下一个书单...")
            await asyncio.sleep(5)

    logger.info("\n所有书单处理完成!")

def build_local_files_index(local_library_path: Path) -> Dict:
    """建立本地文件索引"""
    logger = logging.getLogger('zlibrary_downloader')
    local_files_index = {}
    indexed_files = load_index_records(local_library_path)
    if not indexed_files:
        logger.info(f"本地索引缺失，正在重建: {local_library_path}")
        generate_file_index(local_library_path)
        indexed_files = load_index_records(local_library_path)

    logger.info(f"正在从 SQLite 索引读取本地文件库: {local_library_path / '_file_index.sqlite3'}，请耐心等待……")
    normalized_records = []
    for record in indexed_files:
        key = (record.stem, record.ext)
        local_files_index[key] = record.path
        normalized_records.append(
            {
                "path": record.path,
                "stem_norm": record.stem_norm,
                "ext": record.ext,
                "size": record.size,
                "mtime": record.mtime,
            }
        )
    local_files_index["__records__"] = normalized_records

    logger.info(f"已读取本地文件索引，共计 {len(normalized_records)} 个电子书文件")

    return local_files_index

if __name__ == "__main__":
    save_dir = Path(r"I:\zlibrary_booklists")
    local_library_path = Path(r"I:")  # 设置本地文件库路径
    BASE_URL = "https://1lib.sk"
    USE_LOCAL_INDEX = True  # 控制是否使用本地索引

    # 从剪贴板读取书单链接
    asyncio.run(process_booklists_from_clipboard(
        save_dir,
        BASE_URL,
        local_library_path,
        use_local_index=USE_LOCAL_INDEX
    ))
