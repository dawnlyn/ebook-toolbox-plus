## 使用的框架与工具

本项目未引入第三方日志库。Python 侧存在**两套互不相干的日志输出机制**，均由 `download_from_zlibrary_booklist.py` 定义的标准库 `logging` 门面和若干独立脚本的文件追加方案组成。运行期新增的**会话本地缓存**（`output/zlib_session.json`）与**入队补作者缓存**（内存 `author_cache` + 站点分页索引）**不产生任何日志行**，也不修改既有 logger 或 `log_lines` 契约。

### 标准 `logging` 路径——仅 Z-Library 书单下载器使用

`download_from_zlibrary_booklist.py` 定义了仓库中唯一的 `setup_logging(save_dir: Path) -> logging.Logger`，通过 `logging.getLogger('zlibrary_downloader')` 取得命名 logger：

- 若 `logger.handlers` 已存在则直接返回（幂等保护，避免重复追加处理器）。
- 在 `save_dir/logs/` 下生成文件名形如 `zlibrary_download_YYYYMMDD_HHMMSS.log`。
- 注册 `FileHandler`（UTF-8）与 `StreamHandler`（控制台），两者共用 Formatter `'%(asctime)s - %(levelname)s - %(message)s'`，logger 级别为 `logging.INFO`。

`BooklistDownloader.__init__` 经 `self.logger = setup_logging(self.save_dir)` 注入；同文件末尾辅助位置再次 `logging.getLogger('zlibrary_downloader')` 复用同一实例；`BooklistDownloader.create`、`parse_booklist`、`download_books` 等方法均通过 `self.logger.info/warning/error` 记录结果。

需要说明的是，`zlibrary_download_manager.py`（下载入队/配额管理）本身**仍不导入 `logging`**：它只 import 数据常量，把作者数组用 `json.dumps` 持久化到 SQLite、并通过文件名仍取 `first_author` 来保留站点原始标题；其行为变更不产生额外日志行，与前述集中式 logger 解耦。

### 轻量 print + `log_lines` 追加文件路径——AZW3/EPUB 转换类脚本

`azw3_to_image_epub.py` **不导入 `logging`**，采用三要素模式：

1. 模块常量 `LOG_FILENAME = "azw3_image_epub_log.log"`。
2. `convert_directory(target_dir, recursive=False, log_lines=None) -> dict`：接受一个可变 `list`，把每本书的处理轨迹追加进去（失败时额外 `print` 失败消息），并返回 `{converted, skipped, failed}` 计数字典；成功路径追加 `"已输出 {target.name}"`，`FileExistsError` / `NotImageBook` 计为 `skipped`，其他异常计为 `failed`。
3. `azw3_to_image_epubs(target_dirs=None, recursive=False)`：对每个目录创建新的 `log_lines = []`，调用 `convert_directory` 后以 `a` 模式、UTF-8 写入 `{target_dir}/azw3_image_epub_log.log`，内容包含 `处理时间` / `处理目录` / `递归` 三段头再加逐行明细，最后 `print(f"日志已保存到: {log_file}")`。

`fix_image_epub.py` 与 `rename_epub_with_catalog.py` 遵循完全相同的 pattern：各自定义 `LOG_FILENAME`（`fix_image_epub_log.log` 与硬编码 `rename_log.log`）、提供 `log_lines` 收集函数（`fix_directory`）与末尾统一追加写入的逻辑。

### 与会话缓存 / 作者缓存的关系

`output/zlib_session.json`（由 `zlibrary_async.ZlibClient.save_session()` / `restore_session()` 读写）与内存级的 `DownloadManager._author_cache`（`AUTHOR_CACHE_SECONDS = 900.0` / `AUTHOR_RETRY_SECONDS = 120.0`）都是**纯粹的运行期优化设施**：前者落盘 `remix_userid`/`remix_userkey`，重启时用 GET EAPI_PROFILE_PATH 校验有效即复用，否则删除文件或保留原文件；后者按书号查 `downloaded_by_id()` 整批回填 title/href/book_url/authors。二者均不走 `logging.getLogger('zlibrary_downloader')`，也不向 `log_lines` 追加条目，因此不会改变现有日志产出形式。

## 关键文件

- `download_from_zlibrary_booklist.py`：唯一 `setup_logging(save_dir)` 与 `logging.getLogger('zlibrary_downloader')` 门面；所有该模块内的日志经过 `self.logger`。
- `zlibrary_download_manager.py`：**不导入 `logging`**；负责把 `book_id`/`title`/作者数组 `json.dumps` 写入 SQLite、并以 `first_author` 构造落盘文件名（见 `enqueue()` 及 `book_token()`/`first_listed_author()`）。同时维护 `AUTHOR_CACHE_SECONDS=900.0` 与 `AUTHOR_RETRY_SECONDS=120.0` 的按书号作者缓存，且 `enqueue()` 对带作者的批量项只拉一次站点已下载书目再按 id 与 token 建索引，命中回填 title/href/book_url/authors 而不再产生任何日志。
- `zlibrary_async.py`：`REMIX_COOKIES = ("remix_userid", "remix_userkey")`、`SESSION_FILE = output/zlib_session.json`，以及 `login()` → `save_session()` 落盘、`restore_session()` 读回并按 GET EAPI_PROFILE_PATH 校验有效则复用、401/403 删文件、网络故障保留文件的完整会话生命周期。
- `zlibrary_async_const.py`：文件名格式化入口 `book_filename(title, authors=None)`、截断 `shorten_title(title, limit=64)`、**新增 `shorten_author(author)`（限长 `MAX_AUTHOR_CHARS=32`，调用 `shorten_title` 实现）**、非法字符剥离 `strip_forbidden(text)`、正则 `NAME_TAIL` 与 `FALLBACK_STEM="book"`、`UNKNOWN_AUTHOR="Unknown"`、**新增 `name_taken(directory, stem, suffix="", ignore, dotted)` 与 `free_stem(directory, stem, suffix, ignore, dotted, reserved)` 用于并发落盘名抢占防护**；**该模块不涉及任何日志 IO**。当前测试位于 `tests/test_book_filename.py`。
- `web_api.py`：`run_script_websocket` 通过 `dedent` 内联拼装 Python 源码并 `print("开始执行: ...")`，再经 `asyncio.create_subprocess_exec` 启动子进程，把 stdout/stderr 通过 WebSocket 原样转发给前端；新增的 `script_id == "azw3_to_image_epub"` 分支只 import 并调用 `azw3_to_image_epubs`，**不接入 `logging`**；GET `/api/zlib/session` 返回 `{logged_in, profile}` 供前端挂载时无感恢复，该端点走 `zlib_view` 包装但不打印额外日志行。
- `frontend/src/App.css`：`.login-state`（`white-space: nowrap; border-radius: 999px; border: 1px solid var(--glass-border); font-size: 0.78rem; padding: 0.15rem 0.5rem`）、`.login-state.ok`（`color: var(--success-color); border-color: rgba(16,185,129,0.45); background: rgba(16,185,129,0.12)`）、`.login-state.off`（`color: var(--text-secondary)`）三类样式规则，对应登录态视觉展示，**该 CSS 不参与日志系统**，仅为前端状态呈现层变更。
- `tests/test_azw3_to_image_epub.py`：以 `convert_directory(root, log_lines=lines)` 直接断言 `summary["converted/skipped/failed"]` 以及 `log_lines` 中的条目（如 `any("broken.azw3" in line for line in lines)`），体现测试对 `log_lines` 契约的使用。
- `tests/test_zlibrary_booklist_workflow.py`：通过 `downloader.logger = self._LoggerStub()` 替换默认 logger。
- `tests/test_zlibrary_download_manager.py`：覆盖 `enqueue()` 解析 `book_id`/`title` 并存入 `data_item` 表、`data_item.author` 以 `json.dumps` 存储、且 `first_author` 用于文件名生成的契约；同时补充了同名不同书号复用判定、`_reuse_path`、`_pending` 等待门以及 `free_stem` 目录抢占竞态的分支用例。
- `tests/test_book_filename.py`：覆盖 `strip_forbidden`、`shorten_title`（64 字截断含 CJK）、**`shorten_author`（32 字截断并以 `…` 收尾，超长作者仅取第一位）**、`book_filename`（`Mysterious Creatures A Guide… (George M. Eberhart)` 不被截成 Ge… 再补 Unknown、`活着 (余华)` 与 `['余华']` 去重不叠名、空标题回退 `book`、站点已有括号尾缀不二次追加）、**新增 `FreeStemTests` 覆盖 `name_taken` 与 `free_stem` 的占用判断、glob 元字符转义与自增编号逻辑**。
- `tests/test_zlibrary_async.py`：覆盖 `save_session()` 落盘 `remix_userid`/`remix_userkey`、`restore_session()` 在文件缺失 / 不成套 / 401/403 时返回假、网络异常保留文件但返回假、成功时复用 cookies 并填充 `profile["remix_userid"]`。

## 架构与约定

1. **集中式 logger 门面固定于单文件**：需要结构化记录的位置应使用 `logging.getLogger('zlibrary_downloader')` 或通过 `self.logger`（由 `setup_logging` 注入），避免产生孤儿 logger。
2. **`setup_logging` 单次幂等**：检查 `logger.handlers` 判定是否已初始化，重复调用不会追加多个 `FileHandler`。
3. **Z-Library 日志文件定位**：任务根目录下的 `logs/` 子目录，文件名 `zlibrary_download_{YYYYMMDD_HHMMSS}.log`，UTF-8，格式 `'%(asctime)s - %(levelname)s - %(message)s'`，最低级别 `INFO`。
4. **AZW3/EPUB 转换器日志完全独立**：不走 `logging` 模块；日志行经 `log_lines` 参数在 `convert_directory` ↔ `azw3_to_image_epubs()`（或 `fix_directory` ↔ `fix_image_epubs()`）之间透传，最终由顶层函数以追加模式写入 `<target_dir>/<LOG_FILENAME>`。每条记录包含「处理时间 / 处理目录 / 递归」头段与各行 `已输出…`、`跳过 …`、`处理 … 时出错` 字符串。
5. **Web API 层不在集中式日志体系内**：`web_api.py` 不导入 `logging`；`run_script_websocket` 通过 `print`（被重定向到 UTF-8 TextIOWrapper 的 stdout）暴露进度与异常，再由 WebSocket 转发给前端；`/api/zlib/session` 仅返回 JSON 状态对象，不发日志行。**前端 `frontend/src/App.css` 中的 `.login-state` / `.login-state.ok` / `.login-state.off` 属于 UI 表现层，不接入任何日志子系统**，登录态来源为上次会话文件（`output/zlib_session.json`）或 `.env` 兜底自动恢复，与日志系统解耦。
6. **下载管理器与运行期缓存不接入 logging**：`zlibrary_download_manager.py` 的 `enqueue()`、`book_token()`、`first_listed_author()`、`title_key()`、`downloaded_by_id()` 等为纯计算/SQL 逻辑；`AUTHOR_CACHE_SECONDS`/`AUTHOR_RETRY_SECONDS` 控制的内存级作者补齐只改返回数据结构（title/href/book_url/authors 字段回填），不产生额外的日志行。
7. **会话缓存不介入日志系统**：`ZlibClient.login()` 落盘 `output/zlib_session.json`、`restore_session()` 重启读回并用 GET EAPI_PROFILE_PATH 校验（401/403 删文件、网络故障保留文件）、`logout()` 清理文件、`close()` 保留，这一整条链路不写入 `logging` 门面，也不向 AZW3/EPUB 脚本的 `log_lines` 追加条目。
8. **测试隔离**：单元测试不触发 `setup_logging`、不会在磁盘生成 Z-Library 日志文件；`test_azw3_to_image_epub.py` 通过 `log_lines=` 直接断言日志内容，`test_fix_image_epub.py`、`test_book_filename.py`、`test_zlibrary_download_manager.py` 完全不涉及日志体系，而是分别通过 `logging` stub、`log_lines` 列表与 `session_file()` 写盘断言来验证行为契约。
9. **文件名格式化与日志体系解耦**：`zlibrary_async_const.book_filename`、`shorten_author`（以 `MAX_AUTHOR_CHARS=32` 限制作者宽度并以 `…` 收尾）、`zlibrary_download_manager.fix_names` 以及 `enqueue()` 的作者补齐逻辑都只修改文件名落盘与返回字段值，它们不产生额外的日志行；Z-Library 下载流程的日志仍经由前述集中式 `zlibrary_downloader` logger 输出，三者保持解耦。`NAME_TAIL` 正则只用于从名字尾提取作者括号，使长标题 64 字截断作用于 base 部分，避免 `Ge…` 被误补为 `Unknown`；新实现的 `name_taken`/`free_stem` 通过 glob 转义与 `reserved` 进程内占号集合防止并发落盘名抢占，属于文件名编排而非日志输出。