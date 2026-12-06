# ebook_toolbox 电子书处理工具箱

面向个人电子书库整理的脚本集合，覆盖本地书单检索、Z-Library 补全下载、书单页抓取、重复文件报告和若干独立清理工具。

## 快速开始

1. 安装依赖：

   ```bash
   pip install curl_cffi beautifulsoup4 lxml fastapi uvicorn pyperclip selenium docx2txt ebooklib send2trash pywin32
   ```

2. 复制项目根目录下的 `.env.example` 为 `.env`，填写 Z-Library 账号信息：

   ```dotenv
   ZLIBRARY_EMAIL=your_email@example.com
   ZLIBRARY_PASSWORD=your_password

   # 或者直接使用 remix token
   ZLIBRARY_REMIX_USERID=
   ZLIBRARY_REMIX_USERKEY=

   # 出口代理，逗号分隔，支持 http:// 与 socks5://；留空表示直连
   ZLIBRARY_PROXIES=

   # 可选 z-library.sk / z-lib.sk / 1lib.sk，默认 z-library.sk
   ZLIBRARY_DOMAIN=z-library.sk

   # 下载落盘目录，留空则写入 output/zlibrary
   ZLIBRARY_DOWNLOAD_DIR=

   # 同时下载的书数，1-100，默认 5
   ZLIBRARY_DOWNLOAD_CONCURRENCY=5
   ```

   网络访问说明：站点在限流时会返回 HTTP 503 挑战页，客户端内置的求解器会在本地算完再重试；若返回 513/517（浏览器校验），则自动改由 DrissionPage 附着本机 Chrome 读取页面。所有 HTTP 访问都通过 `curl_cffi` 以 Chrome 的 TLS 指纹发出。

3. **Web 可视化控制台（推荐）**

   界面是独立的 React + Vite 工程，产物 `frontend/dist` 由后端挂载；缺少产物时浏览器只会看到 `{"detail": "Not Found"}`。首次使用先构建：

   ```bash
   cd frontend && npm install && npm run build
   ```

   回到根目录启动：

   ```bash
   python web_server.py
   ```
   > 启动后将会自动弹出浏览器界面（地址为 `http://127.0.0.1:8000`）。
   > 界面为左右双栏：左侧固定导航（首页、书单、下载历史、下载列表、个人信息、设置、工具），右侧上方是固定账户栏（邮箱、密码带明文切换、站点下拉、两个暂未启用的 Remix 字段、登录/登出/保存），下方区域独立滚动。

   - **首页**：搜索栏单独一行，下列全部筛选参数（普通/全文、返回条数、格式、语言、年份区间、精确匹配）。只有点击按钮才发请求；未搜索时展示推荐内容。
   - **书单**：行式列表，每行是「标题 + 作者 + 数量 + 浏览量」再加前 9 张封面预览；点击标题进入书单详情，详情页的封面墙与首页一致。
   - **下载历史**：标题筛选（仅本地已加载行）、服务端日期范围（起止必须成对填写）；「加载下一页」追加到尾部，新加载的行默认不勾选；刷新只取第一页，追加过的页会收回。当日下载配额进度条在顶栏，登录时读一次，之后由「刷新配额」按钮更新。
   - **下载列表**：顶部是固定的工具条（不随列表滚动），右侧按钮依次为刷新、停止下载、重新下载失败项、修复文件名、清除下载记录。列表按编号正序不分页展示本机全部下载记录，列为编号、状态、文件名、完整路径（含扩展名）、进度、速度、时间、操作；速度是最近 0.5 秒窗口的实际字节速率，仅对下载中的行有意义；操作列对进行中的行给「停止下载」，对失败的行给「重试」，其余显示占位。停止会取消排队与进行中的任务，清空该行的字节并删除未完成的 `.part`，不保留进度。任务运行期间每秒轮询进度，空闲后不再自动请求。「修复文件名」按编号顺序读取每条记录的书籍元信息，把已下载文件改成 `标题 (作者)` 命名；查询并发与下载并发共用同一个闸，已确认正确的行不再查询（因此接口 5xx 只需再点一次），入队时没带书籍链接的老记录会被跳过并计入「跳过」。「清除下载记录」只删记录，不动磁盘文件；「重新下载失败项」清除失败项残留的 `.part`、把该行状态与字节重置后按原编号重新入队。记录存于 `output/downloads.sqlite3`，重启后端仍在。
   - **设置**：下载目录、并发下载数量（1-100，默认 5）与出口代理（逗号分隔，需带 `http://` 或 `socks5://` 前缀，留空表示直连）；保存写入 `.env`，目录与并发立即作用于当前客户端与队列，并发数只影响之后入队的任务，修改代理会重建客户端因此需要重新登录。协议前缀缺失时返回 400 且不落盘。顶栏只提交凭据四项，不会覆盖目录、并发与代理配置。
   - **书籍详情**：上半左侧只有封面，右侧依次是标题、作者、下载、评分、简介与其余字段（两列）；下半为相关推荐。字段按书页实际存在的 `property_*` 行读取。
   - 下载文件名统一为 `标题 (作者)`（站点自己的命名习惯，多作者取第一位）：Windows 禁用字符 `< > : " / \ | ? *` 与控制字符直接删除，标题按字符数计（中文算一个）最长 64 个，超出截断并补 `…`，扩展名仍按 `Content-Disposition` 的建议文件名优先、其次按 Content-Type 推断。
   - 封面墙上的每张封面带固定覆层，左上角为复选框，工具条支持全选/反选/下载选中；下载是入队，不在页面上等待完成。封面右下角的「已下载」按最近 3 页下载历史中的书目令牌判定。
   - 页面保活：各页常驻挂载，切换导航不会重新请求；站点切换只提示数据已过期，需点「刷新」或对应按钮才重新获取。
   - 原有的脚本卡片与 API 测试面板移到「工具」页。API 测试面板的域名跟随顶栏，结果以卡片呈现并可展开原始 JSON；状态条显示本次实际使用的通道（curl 或浏览器）、HTTP 状态码与 503 求解次数。

   后端接口为 `POST /api/zlib/login`、`POST /api/zlib/logout`、`GET /api/zlib/search`、`GET /api/zlib/fulltext`、`GET /api/zlib/limits`、`GET /api/zlib/recommended`、`GET /api/zlib/booklists`、`GET /api/zlib/booklists/books`、`GET /api/zlib/book`、`GET /api/zlib/history`、`POST /api/zlib/download`（入队，单条用 `link`、批量用 `items`）、`GET /api/zlib/downloads`、`POST /api/zlib/downloads/clear`、`POST /api/zlib/downloads/retry`（可带 `id` 只重试一条）、`POST /api/zlib/downloads/stop`（可带 `id` 只停一条）、`POST /api/zlib/downloads/fix-names`、`GET /api/zlib/download/directory`、`GET /api/zlib/eapi`、`GET /api/zlib/eapi/{endpoint}`；除 `downloads` 两个端点外均接受可选的 `domain` 参数。

   **脚本卡片支持以下选项：**
   - **不更新索引**：勾选后跳过文件索引的刷新检查，直接使用已有 SQLite 索引，适用于索引已是最新的情况，可节省等待时间。
   - **从剪贴板读取书单**：勾选后可从浏览器剪贴板直接读取书单内容（需包含《》标记的书名），无需指定书单文件目录。点击「读取剪贴板」按钮获取内容，或执行脚本时自动读取。剪贴板模式仅处理剪贴板内容，不会继续处理本地书单目录。

4. （可选使用命令行）按需手动运行单独的脚本文件，并在命令行覆盖默认路径。

5. 跑测试验证当前改动：

   ```bash
   python -m unittest discover -s tests
   ```

## 主要能力

![image-20241126202601631](./assets/image-20241126202601631.png)

### 本地电子书搜索与整理 (collect_local_ebooks.py)

- `collect_local_ebooks.py`：从文本文件或剪贴板提取《书名》清单，搜索本地电子书库并生成 `处理结果.txt` / `处理日志.txt`

- 根据书单内容在本地硬盘上查找指定的电子书文件，并将它们复制到到对应书单目录中。
  - 支持从剪贴板或文本文件读取书名清单（使用《》标记的书名）
  - Web UI 中勾选「从剪贴板读取书单」可直接从浏览器剪贴板读取内容，无需指定文件目录
  - Web UI 中勾选「不更新索引」可跳过索引刷新，直接使用历史索引加速处理
  - 按文件类型优先级搜索：epub > pdf > txt > mobi > azw3
  - 使用统一的 SQLite 文件索引 `_file_index.sqlite3`
- 注意事项：
  - 首次运行会生成本地硬盘文件索引，耗时较长，请耐心等待
  - 书名清单需要使用《》标记；使用剪贴板模式时，检测到不含《》的文本会终止运行；
  - 搜索时会忽略文件名中的标点符号和大小写
  - 文件名匹配规则：标准化后必须以搜索词开头
  - 同一本书存在多个版本时，优先选择更高格式优先级、再选更大的文件
  - 复制前会检查输出目录中是否已经存在相同内容的文件，避免同内容重复拷贝

### Z-Library电子书下载 (download_ebooks_from_zlibrary.py)

自动读取书单目录中的缺失的电子书，从Z-Library自动搜索并批量下载。

- `download_ebooks_from_zlibrary.py`：读取书单目录下的 `处理结果.txt`，对“未找到的文件”，从Z-Library自动搜索并批量下载。

  Z-Library的普通账号每天下载配额是10本书，如果不够用，可以考虑购买VIP账号。

- `download_from_zlibrary_booklist.py`：解析 Z-Library 书单页面并批量下载

  ![image-20241208124257577](./assets/image-20241208124257577.png)

  根据 Z-Library Booklists 中相关书单网址，自动解析书单页面包含的电子书并批量下载。

  - 复制一个或多个 Z-Library 书单页面URL到剪贴板
  - 通过URL访问书单Web页面，解析其中的电子书信息，并逐个下载电子书
  - 自动处理登录和电子书搜索匹配
  - 下载前搜索统一 SQLite 本地索引，先按精确标题命中，再按标准化标题前缀匹配，只下载本地没有的书

### 根据本地书单文件批量下载电子书工具（collect_ebooks_with_booklists.py）

- `collect_ebooks_with_booklists.py`：先本地搜索，再对缺失项调用 Z-Library 下载

整合了上述两个脚本的操作，首先根据本地书单文件在本地硬盘上搜索电子书，然后从Z-Library下载未找到的电子书。

通过 Web UI 执行时，支持以下扩展选项：
  - **不更新索引**：跳过索引刷新检查，直接使用历史索引
  - **从剪贴板读取书单**：从剪贴板读取书单内容进行处理，处理完成后直接结束，不会继续执行目录扫描、重试和 Z-Library 下载等后续步骤



### 重复文件处理

- `find_duplicated_files.py`：建立索引、识别重复文件、导出 Markdown 报告
- `remove_duplicates_on_report.py`：按报告中的 `- [x]` 项把文件移入回收站

- 重复文件判断规则：
  - 业务层“同一本书”使用标准化书名加扩展名匹配
  - 物理层“同一个文件”使用 `size -> quick hash -> full hash` 分层判定
  - 专门的重复文件检测可以识别“文件名不同但内容相同”的重复文件

### 独立小工具

- `clean_booknames.py`：清理电子书文件名中的 `(Z-Library)`、编号尾缀等冗余信息

- `rename_epub_with_catalog.py`：为 EPUB 合集文件名补充一级目录信息

  这个脚本用于处理EPUB电子书合集的文件名，自动添加合集内容（一级目录）信息。

  - 自动处理文件名中包含"全集"、"套装"、"作品集"等关键词的文件
  - 读取EPUB文件的一级目录信息，添加到文件名中（格式：原文件名 [目录信息].epub）

  使用示例：

  ```
  原文件名
     鲁迅全集(Z-Library).epub
  处理后的文件名
     鲁迅全集 [朝花夕拾\_野草\_故事新编\_华盖集].epub
  如果目录过长，会截断
     鲁迅全集 [朝花夕拾\_野草...].epub
  ```

- `fix_image_epub.py`：修复纯图片 EPUB 的固定盒子版式

  Epubor Ultimate 一类工具从 Kindle（KFX/TopReader）转出的扫描书，会把每页钉成
  `img.singlePage { position:absolute; width:800px; height:1123px }`，整包没有一条分页规则。
  这类文件在 Kindle 自家渲染器里正常，在按自身视口分页的阅读器（如 SumatraPDF）里
  图片不缩放且跨页显示。本脚本向命中的样式表追加覆盖规则
  （`position:static`、`width:100%`、`height:auto`、`page-break-after:always`），
  并去掉 HTML 上与真实像素不符的 `width`/`height` 属性；其余条目按原字节复制，
  `mimetype` 仍是首个且不压缩的条目。

  - 输出写到同目录的新文件（后缀 `.fixed.epub`），原文件不改动
  - 只处理样式表里带固定像素图片盒子的书，普通文字 EPUB 跳过
  - 已存在同名 `.fixed.epub` 时跳过；处理记录写入目录下的 `fix_image_epub_log.log`

  ```bash
  python fix_image_epub.py --target-dir "K:\Downloads" --recursive
  ```

- `pull_md_images_to_local.py`：将 Markdown 中的远程图片下载到本地并改写链接

- `doc2md.py`：将目录中的 `.doc/.docx` 合并为单个 Markdown

## 示例命令

```bash
python collect_ebooks_with_booklists.py
python download_ebooks_from_zlibrary.py
python download_from_zlibrary_booklist.py
python clean_booknames.py --directory "J:\电子书\2024年"
python pull_md_images_to_local.py --md-file "D:\notes\article.md"
python doc2md.py --input-dir "G:\Download\创作"
python rename_epub_with_catalog.py --target-dir "J:\zlibrary" "K:\ebooks"
python fix_image_epub.py --target-dir "K:\Downloads"
```

## 书单素材

`1000+书单合集_famotime.rar` 本压缩包包含了我多年积攒的1000+书单，不知道读什么时可以按单索书。也可以从这个书单开始构建你的电子书库。
