# Z-Library 补全下载

<cite>
**本文档引用的文件**
- [download_ebooks_from_zlibrary.py](file://download_ebooks_from_zlibrary.py)
- [download_from_zlibrary_booklist.py](file://download_from_zlibrary_booklist.py)
- [zlibrary_booklist_workflow.py](file://zlibrary_booklist_workflow.py)
- [zlibrary_runtime.py](file://zlibrary_runtime.py)
- [Zlibrary.py](file://Zlibrary.py)
- [env_config.py](file://env_config.py)
- [library_index.py](file://library_index.py)
- [test_zlibrary_booklist_workflow.py](file://tests/test_zlibrary_booklist_workflow.py)
- [test_zlibrary_runtime.py](file://tests/test_zlibrary_runtime.py)
</cite>

## 目录
1. [介绍](#介绍)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 介绍

本仓库提供了一套基于 Z-Library E-Api 的电子书批量下载与补齐能力，核心解决两类使用场景：

- **补全下载（`download_ebooks_from_zlibrary.py`）**：扫描工程根目录下所有「处理结果.txt」中「未找到的文件清单」条目，调用 Z-Library `search` 搜索 epub 格式，命中后直接 `downloadBook` 落盘，同时回填「已找到并复制的文件」段，并以 `download_progress.json` 记录断点，支持重复运行以计算补齐率。
- **书单批量下载（`download_from_zlibrary_booklist.py`）**：从剪贴板解析 z-booklist 页面 URL，通过 Selenium 渲染后交由 `zlibrary_booklist_workflow.parse_booklist_html` 解析为结构化书单，再逐本匹配本地索引或调用 API 下载。

认证链路统一由 `zlibrary_runtime.load_zlibrary_auth` 抽象：先尝试用 `email + password` 调 `getProfile` 推导出稳定的 `remix userid / remix_userkey`，后续全部走免密直连；`create_zlibrary_client` 工厂注入可替换的 `client_factory`，便于单元测试替换为 Mock。

配额机制通过 `Zlibrary.getDownloadsLeft()` 计算（`downloads_limit - downloads_today`，默认上限 10），并在下载前显式检查；重复下载通过 `library_index.normalize_text` 的前缀命中判断来规避。

## 项目结构

下图展示与本能力相关的主要文件及其职责分工：

```mermaid
graph TB
    subgraph "入口脚本"
        DL["download_ebooks_from_zlibrary.py<br/>补全下载主流程"]
        BL["download_from_zlibrary_booklist.py<br/>书单页批量下载"]
    end

    subgraph "运行时抽象"
        RT["zlibrary_runtime.py<br/>认证推导/客户端工厂/待处理文件发现"]
        EC["env_config.py<br/>.env 解析"]
    end

    subgraph "协议封装"
        ZL["Zlibrary.py<br/>E-Api 登录/搜索/profile/downloadBook"]
    end

    subgraph "工作流工具"
        WF["zlibrary_booklist_workflow.py<br/>lxml 解析/safe_filename/build_target_file_path"]
        IDX["library_index.py<br/>normalize_text/索引构建"]
    end

    DL --> RT
    BL --> WF
    BL --> RT
    RT --> EC
    RT --> ZL
    WF --> IDX
```

**图表来源**
- [download_ebooks_from_zlibrary.py:1-302](file://download_ebooks_from_zlibrary.py#L1-L302)
- [download_from_zlibrary_booklist.py:1-499](file://download_from_zlibrary_booklist.py#L1-L499)
- [zlibrary_runtime.py:1-52](file://zlibrary_runtime.py#L1-L52)
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)
- [Zlibrary.py:1-357](file://Zlibrary.py#L1-L357)
- [env_config.py:1-56](file://env_config.py#L1-L56)
- [library_index.py:1-200](file://library_index.py#L1-L200)

**章节来源**
- [download_ebooks_from_zlibrary.py:1-302](file://download_ebooks_from_zlibrary.py#L1-L302)
- [download_from_zlibrary_booklist.py:1-499](file://download_from_zlibrary_booklist.py#L1-L499)
- [zlibrary_runtime.py:1-52](file://zlibrary_runtime.py#L1-L52)

## 核心组件

| 组件 | 职责 | 关键方法/类 |
| --- | --- | --- |
| `ZLibraryDownloader` | 补全下载的编排器 | `read_missing_books`、`search_and_download_book`、`update_result_file`、`run` |
| `DownloadStats` | 统计与断点进度持久化 | `save_progress`、`load_progress`、`reset` |
| `ZLibraryAuth` | 认证凭证数据类 | `remix_userid`、`remix_userkey` |
| `BooklistDownloader` | 书单页解析与并行下载 | `parse_booklist`、`download_book`、`run` |
| `Zlibrary` | E-Api 协议封装 | `login`、`loginWithToken`、`search`、`downloadBook`、`getDownloadsLeft` |
| `parse_booklist_html` | lxml 解析 `z-bookcard` 节点 | 返回 `(booklist_title, books)` |
| `find_local_library_match` | 本地库前缀命中匹配 | 按 `(title, ext)` → `(safe_title, ext)` → `stem_norm` 前缀优先级匹配 |

**章节来源**
- [download_ebooks_from_zlibrary.py:60-200](file://download_ebooks_from_zlibrary.py#L60-L200)
- [download_from_zlibrary_booklist.py:60-200](file://download_from_zlibrary_booklist.py#L60-L200)
- [zlibrary_runtime.py:1-52](file://zlibrary_runtime.py#L1-L52)
- [Zlibrary.py:1-357](file://Zlibrary.py#L1-L357)
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)

## 架构总览

补全下载链路与书单下载链路的调用时序如下：

```mermaid
sequenceDiagram
    participant User as "用户"
    participant Main as "main() / process_booklists_from_clipboard()"
    participant Runtime as "zlibrary_runtime"
    participant Env as "env_config.load_zlibrary_env"
    participant Client as "Zlibrary"
    participant FS as "文件系统"

    User->>Main: 执行脚本
    Main->>Runtime: load_zlibrary_auth()
    Runtime->>Env: load_zlibrary_env(.env)
    Env-->>Runtime: {email, password, remix_*}
    alt email+password 存在
        Runtime->>Client: client(email, password)
        Client->>Client: login → getProfile()
        Client-->>Runtime: profile{id, remix_userkey}
        Runtime-->>Main: ZLibraryAuth(remix_userid, remix_userkey)
    else 仅 remix_* 存在
        Runtime-->>Main: ZLibraryAuth(直写)
    end
    Main->>Runtime: create_zlibrary_client(auth)
    Runtime->>Client: client(remix_userid, remix_userkey)
    Main->>Client: getProfile() / search(message, extensions)
    Client-->>Main: books[] / downloadResult
    Main->>FS: 写入 .epub + 更新 处理结果.txt
```

**图表来源**
- [download_ebooks_from_zlibrary.py:230-302](file://download_ebooks_from_zlibrary.py#L230-L302)
- [zlibrary_runtime.py:10-52](file://zlibrary_runtime.py#L10-L52)
- [env_config.py:30-56](file://env_config.py#L30-L56)
- [Zlibrary.py:36-72](file://Zlibrary.py#L36-L72)
- [Zlibrary.py:290-357](file://Zlibrary.py#L290-L357)

## 详细组件分析

### 组件一：`download_ebooks_from_zlibrary.py` — 补全下载主流程

该脚本是「从已失败的批次中自动补齐」的核心入口，围绕「处理结果.txt」这一约定型产出物工作。

#### 1. 目录与配置文件约定

| 约定项 | 默认值 | 说明 |
| --- | --- | --- |
| 根目录 | `J:\书单`（硬编码） | 程序启动时传入 `root_dir` |
| 结果文件名 | `处理结果.txt` | 在根目录下递归查找 |
| 目标保存目录 | `处理结果.txt` 所在同级目录 | 与结果文件同层存放下载的 epub |
| 进度文件 | `{root_dir}/download_progress.json` | 断点续传状态 |
| 账号配置 | `.env`（脚本所在项目目录） | 读取 `ZLIBRARY_EMAIL`、`ZLIBRARY_PASSWORD` 或 `ZLIBRARY_REMIX_USERID`、`ZLIBRARY_REMIX_USERKEY` |

#### 2. `处理结果.txt` 语义与读取逻辑

`read_missing_books()` 使用标记位切换模式：遇到 `未找到的文件清单：` 行进入缺失区，之后累积以 `- ` 开头的行并剥离 `《》` 书名，遇空行即结束该区块。若文件不存在则返回空列表。

写入侧 `update_result_file()` 维护两段标记：`已找到并复制的文件：` 和 `未找到的文件清单：`，成功时在已找到区追加 `- 《书名》 -> 文件名`，失败时跳过对应缺失行（实现去重），从而保证幂等重试不会重复写入。

#### 3. 搜索与下载算法

`search_and_download_book()` 的执行顺序为：

1. `client.search(message=book_name, extensions=["epub"])` 限定 epub 扩展名搜索。
2. 在 `results["books"]` 中按 `book_name.lower() in title.lower()` 做大小写不敏感包含匹配，命中即取第一条。
3. 每次循环前调用 `client.getDownloadsLeft()` 校验剩余配额，≤ 0 时抛出带 `"QUOTA_EXCEEDED"` 消息的异常，被外层捕获后主动终止后续队列。
4. `client.downloadBook(found_book)` 返回 `(filename, content)`，落盘到 `target_dir/filename`。
5. 成功后调用 `update_result_file(book_name, success=True, filename)` 回填结果；异常分支调用 `success=False`。

#### 4. 断点续传

`DownloadStats.save_progress()` 将数据类序列化为 JSON，`load_progress()` 容错加载失败时回退到新建实例。`main()` 在每处理完一个结果文件后把 `result_file` 路径加入 `processed_file_list`，下次 `find_pending_result_files` 会排除这些路径。

#### 5. 完整命令行调用示例

由于 `__main__` 中直接调用 `main(root_dir=Path(r"J:\书单"))` 且无 argparse 参数解析，常用调用方式为：

```bash
python download_ebooks_from_zlibrary.py          # 使用默认根目录 J:\书单
python -m download_ebooks_from_zlibrary.py       # 以模块方式执行
```

如需覆盖根目录与进度文件，修改 `__main__` 处的 `default_root_dir` 与 `progress_file` 参数。

```mermaid
flowchart TD
    Start(["main(root_dir)"]) --> LoadProgress["LoadStats.load_progress(progress_file)"]
    LoadProgress --> Reset["stats.reset()"]
    Reset --> LoadConfig["ZLibraryConfig.load_account_info()"]
    LoadConfig --> FindPending["find_pending_result_files(root_dir, processed_file_list)"]
    FindPending --> HasFile{"是否有待处理文件?"}
    HasFile -->|否| CheckQuota["create_zlibrary_client → getDownloadsLeft()"]
    HasFile -->|是| LoopFiles["遍历每个 result_file"]
    LoopFiles --> SetCfg["设置 config.result_file/config.target_dir"]
    SetCfg --> NewDL["ZLibraryDownloader(config, stats)"]
    NewDL --> ReadMissing["read_missing_books()"]
    ReadMissing --> RunLoop["for book in missing_books"]
    RunLoop --> Search["search(message, extensions=['epub'])"]
    Search --> Match{"标题包含书名?"}
    Match -->|否| FailCount["failed_books += 1"]
    Match -->|是| CheckLeft["getDownloadsLeft() <= 0 ?"]
    CheckLeft -->|是| QuotaEx["raise QUOTA_EXCEEDED"]
    CheckLeft -->|否| Download["downloadBook → 写磁盘"]
    Download --> UpdateFile["update_result_file(success=True)"]
    UpdateFile --> IncOk["downloaded_books += 1"]
    IncOk --> Sleep["time.sleep(2)"]
    Sleep --> SaveStats["save_progress"]
    FailCount --> UpdateFileFail["update_result_file(success=False)"]
    UpdateFileFail --> NextBook["下一本书"]
    QuotaEx --> BreakLoop["break 终止队列"]
    BreakLoop --> SaveStats
    SaveStats --> NextBook
    NextBook --> Done(["打印统计并退出"])
```

**图表来源**
- [download_ebooks_from_zlibrary.py:60-302](file://download_ebooks_from_zlibrary.py#L60-L302)

**章节来源**
- [download_ebooks_from_zlibrary.py:1-302](file://download_ebooks_from_zlibrary.py#L1-L302)

### 组件二：`download_from_zlibrary_booklist.py` — 书单页 URL 解析与逐个下载

#### 1. URL 解析策略

`process_booklists_from_clipboard(save_dir, base_url="https://1lib.sk", ...)` 从剪贴板逐行读取，按规则分类：

| 输入形式 | 判定规则 | 处理方式 |
| --- | --- | --- |
| 完整 URL | 以 `http://`/`https://` 开头 | `urlparse` 判 `netloc` 是否以 `lib.sk` 结尾，合法才收集 |
| 相对路径 | 以 `/` 开头 | `urljoin(base_url, path)` |
| 纯路径 | 不含 `/` | 忽略 |
| 其他路径 | 不以 `/` 开头 | `urljoin(base_url, '/' + path)` |

未命中任何有效链接时 `logger.error` 并 `exit(1)`。

#### 2. Selenium 渲染与 `Show more` 分页

`parse_booklist()` 动态导入 `selenium`，启动 headless Chrome，等待 `z-bookcard` 节点出现后，循环点击 `.page-load-more` 按钮（最多 50 次、间隔 3 秒），直到元素不可见或超时。最终取 `driver.page_source` 交给 `parse_booklist_html(page_content)`。

若 `parse_booklist_html` 返回的书单标题非空，则以安全化后的标题作为子目录：`self.save_dir = self.save_dir / safe_title`，并重新 `_load_downloaded_books()` 避免重复下载。

#### 3. 本地库优先 + API 兜底

`download_book(book)` 的决策链：

1. 已下载集合去重。
2. 若启用本地索引且存在索引，`find_local_library_match` 命中则 `copy2` 到目标路径并记录。
3. 否则构造文件路径，先判断目标文件是否存在，存在则跳过。
4. 第一次搜索用 `extensions=[book['format']]` 精确扩展名过滤；按 `book_id` 精确匹配。
5. 未命中则第二次搜索只传 `book['title']`，按 `title` 相等匹配。
6. 成功后 `client.downloadBook` 落盘。

#### 4. 并行下载与配额守卫

`run()` 在任务提交阶段排除已下载书籍，`as_completed` 回调中每完成一本即 `getDownloadsLeft()`，≤ 0 时 `break` 停止后续任务。失败任务 `continue`，整体不中断。

```mermaid
flowchart TD
    Start(["BooklistDownloader.run()"]) --> CheckQ["getDownloadsLeft() <= 0 ?"]
    CheckQ -->|是| Quit["终止操作"]
    CheckQ -->|否| Parse["parse_booklist() → parse_booklist_html"]
    Parse --> HasBooks{"books 为空?"}
    HasBooks -->|是| End(["返回空"])
    HasBooks -->|否| Pool["ThreadPoolExecutor(max_workers=10)"]
    Pool --> Submit["submit(download_book, book)"]
    Submit --> DoneC["as_completed 逐一处理"]
    DoneC --> Already{"已在 downloaded_books?"}
    Already -->|是| Skip["跳过"]
    Already -->|否| LocalMatch{"本地索引命中?"}
    LocalMatch -->|是| Copy["copy2 → 记录"]
    LocalMatch -->|否| Search1["search(title, extensions=[format]) 按 book_id 匹配"]
    Search1 --> Found1{"命中?"}
    Found1 -->|是| Dnld["downloadBook"]
    Found1 -->|否| Search2["search(title) 按 title 相等匹配"]
    Search2 --> Found2{"命中?"}
    Found2 -->|是| Dnld
    Found2 -->|否| Fail["记录失败"]
    Dnld --> Write["build_target_file_path → 写磁盘"]
    Write --> CountInc["downloaded_books 计数"]
    CountInc --> QCheck["getDownloadsLeft() <= 0 ?"]
    QCheck -->|是| Break["break 停止后续"]
    QCheck -->|否| Next["继续"]
```

**图表来源**
- [download_from_zlibrary_booklist.py:60-499](file://download_from_zlibrary_booklist.py#L60-L499)

**章节来源**
- [download_from_zlibrary_booklist.py:1-499](file://download_from_zlibrary_booklist.py#L1-L499)

### 组件三：`zlibrary_booklist_workflow.py` — 解析、清洗与路径构建

#### 1. `safe_filename`

替换不安全字符 `< > : " / \ | ? *` 为下划线；UTF-8 编码超过 240 字节时截断为前 200 字符 + `...` + 末尾 10 字符。

#### 2. `build_target_file_path`

规范化扩展名（缺 `.` 则补点），返回 `save_dir / f"{file_stem}{normalized_extension}"`。

#### 3. `parse_booklist_html`

使用 `lxml.html.fromstring` 解析：

- 标题：`/html/head/title/text()`，空则回退 `未命名书单`。
- 书目：遍历 `//z-bookcard`，读 `div[slot="title"]`、`div[slot="author"]`、`id`、`download`、`language`、`year`、`extension` 属性。
- 下载地址拼接：`f"{base_url}{download_path}"`，默认 `https://1lib.sk`。
- 任一关键字段缺失即跳过该卡片。

#### 4. `find_local_library_match`

三级匹配优先级：

1. 精确键 `(title, normalized_extension)`；
2. 降级键 `(safe_filename(title), normalized_extension)`；
3. 模糊前缀：对 `local_files_index["__records__"]` 按 `ext` 过滤，取出 `stem_norm` **以 `normalize_text(title)` 前缀开头** 的记录，再按 `(size DESC, mtime DESC)` 排序择优返回。

`normalize_text` 正则移除非中文/非标字符合并小写，这是前缀命中判断的关键——它让中英文混排书名在去掉标点符号后仍能对齐。

```mermaid
flowchart TD
    In(["book dict, local_files_index"]) --> Ext["extract extension"]
    Ext --> Exact{"(title, ext) in index?"}
    Exact -->|是| ReturnExact["返回 Path"]
    Exact -->|否| SafeKey{"(safe_title, ext) in index?"}
    SafeKey -->|是| ReturnSafe["返回 Path"]
    SafeKey -->|否| Norm["title_norm = normalize_text(title)"]
    Norm --> Candidates["筛选 ext == normalized_extension 且 stem_norm.startswith(title_norm)"]
    Candidates --> Any{"有候选?"}
    Any -->|否| NoneRet["返回 None"]
    Any -->|是| Best["按 (size, mtime) 最大者"]
    Best --> ReturnBest["返回 Path"]
```

**图表来源**
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)

**章节来源**
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)
- [library_index.py:30-40](file://library_index.py#L30-L40)

### 组件四：认证链路 — `load_zlibrary_auth` 与 `create_zlibrary_client`

#### 1. `load_zlibrary_auth` 推导过程

```mermaid
flowchart TD
    Start(["load_zlibrary_auth(env_path, client_factory)"]) --> LoadEnv["load_zlibrary_env(env_path)"]
    LoadEnv --> HasEmailPwd{"email & password 都存在?"}
    HasEmailPwd -->|是| TempClient["client_factory(email, password)"]
    TempClient --> Profile["client.getProfile()['user']"]
    Profile --> BuildAuth["ZLibraryAuth(remix_userid=str(id), remix_userkey=profile['remix_userkey'])"]
    HasEmailPwd -->|否| Direct["ZLibraryAuth(remix_userid/remix_userkey 原样传递)"]
    BuildAuth --> Ret(["返回 ZLibraryAuth"])
    Direct --> Ret
```

**图表来源**
- [zlibrary_runtime.py:10-32](file://zlibrary_runtime.py#L10-L32)

要点：

- `client_factory` 默认参数为 `Zlibrary`，测试中可替换为 Mock，从而绕过真实网络调用。
- 当 `.env` 中已存在 `ZLIBRARY_REMIX_USERID` / `ZLIBRARY_REMIX_USERKEY` 时，直接透传，无需再登录，即**免密直连**。

#### 2. `create_zlibrary_client`

校验 `remix_userid` 与 `remix_userkey` 非空后，调用 `client_factory(remix_userid, remix_userkey)`。二者缺一抛出 `ValueError("缺少必要的认证信息：remix_userid 和 remix_userkey")`。

#### 3. `Zlibrary` 构造函数与 Cookie 会话

- 若同时传入 `email` + `password`，调 `login()`；否则若传入 `remix_userid` + `remix_userkey`，调 `loginWithToken()`。
- `__setValues` 在登录成功后写入 `__cookies` 中的 `remix_userid` 与 `remix_userkey`，并把 `__loggedin` 置真。
- `__makePostRequest` / `__makeGetRequest` 在未登录且非 `override` 时拒绝请求（打印 `Not logged in`）。
- `getProfile` 复用同一 session cookie，因此一次登录后多次调用均保持认证态。

`loginWithToken` 走的是 `/eapi/user/profile` GET 接口，仅凭 `remix_userid`/`remix_userkey` 两个 Cookie 字段即可完成鉴权，这就是“免密直连”的差异所在。

#### 4. `Zlibrary` 关键 E-Api 方法

| 方法 | 接口 | 用途 |
| --- | --- | --- |
| `login(email, password)` | POST `/eapi/user/login` | 用户名密码登录 |
| `loginWithToken(uid, key)` | GET `/eapi/user/profile` (携带 Remix Cookie) | 免密直连 |
| `search(...)` | POST `/eapi/book/search` | 搜索（支持 `message/yearFrom/yearTo/languages/extensions/order/page/limit`） |
| `downloadBook(book)` | GET `/eapi/book/{id}/{hash}/file` → 二次 GET ddl | 获取下载链接并拉取二进制内容 |
| `getProfile()` | GET `/eapi/user/profile` | 获取个人信息及配额 |
| `getDownloadsLeft()` | 内部调用 `getProfile()` | `downloads_limit - downloads_today` |

`getBookForamt`、`sendTo`、`saveBook`、`deleteUserBook`、`unsaveUserBook` 等均为同一套 `__makeGetRequest` 封装下的辅助方法。

```mermaid
classDiagram
    class Zlibrary {
        -string __email
        -string __name
        -string __kindle_email
        -any __remix_userid
        -string __remix_userkey
        -string __domain
        -boolean __loggedin
        -dict __headers
        -dict __cookies
        +login(email, password) dict
        +loginWithToken(remix_userid, remix_userkey) dict
        +search(message, yearFrom, yearTo, languages, extensions, order, page, limit) dict
        +downloadBook(book) tuple
        +getProfile() dict
        +getDownloadsLeft() int
        +isLoggedIn() bool
        -__makePostRequest(url, data, override) dict
        -__makeGetRequest(url, params, cookies) dict
        -__setValues(response) dict
    }

    class ZLibraryAuth {
        +string remix_userid
        +string remix_userkey
    }

    class ZLibraryConfig {
        +Path target_dir
        +Path result_file
        +load_account_info(config_path) ZLibraryConfig
    }

    class DownloadStats {
        +int total_files
        +int processed_files
        +int total_books
        +int downloaded_books
        +int failed_books
        +list processed_file_list
        +string start_time
        +save_progress(progress_file) void
        +load_progress(progress_file) DownloadStats
        +reset() void
    }

    class BooklistDownloader {
        +string booklist_url
        +Path save_dir
        +Dict local_files_index
        +parse_booklist() list
        +download_book(book) bool
        +run() void
    }

    ZLibraryAuth <.. ZLibraryConfig : "继承"
    ZLibraryConfig --> Zlibrary : "create_zlibrary_client 使用"
    ZLibraryDownloader ..> Zlibrary : "通过 create_zlibrary_client 获得"
    BooklistDownloader ..> Zlibrary : "通过 create_zlibrary_client 获得"
```

**图表来源**
- [Zlibrary.py:16-72](file://Zlibrary.py#L16-L72)
- [Zlibrary.py:290-357](file://Zlibrary.py#L290-L357)
- [zlibrary_runtime.py:6-52](file://zlibrary_runtime.py#L6-L52)
- [download_ebooks_from_zlibrary.py:10-60](file://download_ebooks_from_zlibrary.py#L10-L60)
- [download_from_zlibrary_booklist.py:60-95](file://download_from_zlibrary_booklist.py#L60-L95)

#### 5. `find_pending_result_files`

`root_dir.rglob("处理结果.txt")` 递归枚举并按字符串比较排除 `processed_files` 集合中的路径，保证重复运行跳过已完成项。

**章节来源**
- [zlibrary_runtime.py:1-52](file://zlibrary_runtime.py#L1-L52)
- [Zlibrary.py:16-72](file://Zlibrary.py#L16-L72)
- [Zlibrary.py:290-357](file://Zlibrary.py#L290-L357)
- [env_config.py:30-56](file://env_config.py#L30-L56)

## 依赖关系分析

```mermaid
graph LR
    A["download_ebooks_from_zlibrary.py"] --> B["zlibrary_runtime.py"]
    A --> C["dataclasses/json/pathlib/datetime"]
    B --> D["Zlibrary.py"]
    B --> E["env_config.py"]
    F["download_from_zlibrary_booklist.py"] --> G["zlibrary_booklist_workflow.py"]
    F --> B
    F --> H["library_index.py"]
    F --> I["concurrent.futures"]
    G --> J["lxml.html"]
    G --> H
    H --> K["sqlite3/re/hashlib"]
    D --> L["requests"]
```

**图表来源**
- [download_ebooks_from_zlibrary.py:1-25](file://download_ebooks_from_zlibrary.py#L1-L25)
- [download_from_zlibrary_booklist.py:1-30](file://download_from_zlibrary_booklist.py#L1-L30)
- [zlibrary_runtime.py:1-5](file://zlibrary_runtime.py#L1-L5)
- [zlibrary_booklist_workflow.py:1-3](file://zlibrary_booklist_workflow.py#L1-L3)
- [library_index.py:1-10](file://library_index.py#L1-L10)
- [Zlibrary.py:1-10](file://Zlibrary.py#L1-L10)

**章节来源**
- [download_ebooks_from_zlibrary.py:1-302](file://download_ebooks_from_zlibrary.py#L1-L302)
- [download_from_zlibrary_booklist.py:1-499](file://download_from_zlibrary_booklist.py#L1-L499)

## 性能考量

- **批量查询**：`search` 支持 `page`/`limit` 分页参数，但当前两处调用均未显式传入，使用服务端默认分页，长书单可能只返回首页结果。若需覆盖，可直接向 `search` 传入 `page`/`limit`。
- **并发限制**：书单下载默认 `max_workers = 10`，大量并发会显著增加配额消耗速率与反爬风险；可按需调低。
- **I/O 串行化**：补全下载每次下载后 `time.sleep(2)`，下单请求间又 `time.sleep(5)`，属于有意降频以避免触发限流。
- **本地库优先**：`find_local_library_match` 优先走 SQLite 索引的 `copy2` 复制，完全不消耗 API 配额；只有本地缺失时才发起网络请求。建议先把本地书库建好索引以获得最佳效果。
- **进度持久化**：`download_progress.json` 每次处理后立即落盘，长任务可在中途恢复，不必从头重新处理全部结果文件。

[本节为通用指导，不直接分析具体源码文件]

## 故障排查指南

### 常见错误与原因对照表

| 现象 | 可能原因 | 定位位置 |
| --- | --- | --- |
| `读取 .env 账号配置失败` 或直接报 `ValueError: 缺少必要的认证信息` | `.env` 缺失 / `email+password` 或 `remix_*` 均缺失 | `env_config.load_zlibrary_env` / `create_zlibrary_client` |
| 提示 `今日下载次数已用完` 并终止 | `downloads_limit - downloads_today ≤ 0`（普通账号每天 10 本） | `Zlibrary.getDownloadsLeft`、`search_and_download_book`、`BooklistDownloader.download_book` |
| 打印 `处理图书时出错: QUOTA_EXCEEDED` | 配额耗尽后被显式 raise | `search_and_download_book` 内抛异常 |
| `未找到: 《...》` 一直失败 | 搜索标题不含关键字、`extensions=["epub"]` 限制过严、或书单页实际格式非 epub | `search_and_download_book` 的包含匹配逻辑 |
| `网络请求错误` / 超时 | 代理/DNS/SSL/TLS 问题或服务端延迟 | `download_book` 的 `requests.exceptions.RequestException` 捕获 |
| 书单页解析出 0 条书 | Selenium 渲染失败、页面结构变化、`z-bookcard` 元素缺失 | `parse_booklist` 中 `WebDriverWait` 与 `parse_booklist_html` |
| `剪贴板中未找到有效zlibrary书单链接` | 粘贴文本不是 URL 或不以 `lib.sk` 结尾 | `process_booklists_from_clipboard` |
| `Not logged in` 打印 | 访问了需要登录的接口但会话失效 | `__makePostRequest` / `__makeGetRequest` 的 `isLoggedIn` 检查 |
| 下载的文件名为乱码或文件名过长报错 | `safe_filename` 尚未覆盖某些非法字符或超长路径 | `zlibrary_booklist_workflow.safe_filename` |

### 凭据过期

`.env` 中的 `remix_userid`/`remix_userkey` 长期有效，但若被重置需重新生成。推荐保留 `ZLIBRARY_EMAIL` + `ZLIBRARY_PASSWORD`，让 `load_zlibrary_auth` 每次启动都走一遍 `getProfile` 刷新派生出的密钥。

### 配额耗尽

配额由 `downloads_limit - downloads_today` 给出，默认为 10。补全下载的 `main()` 在检测到 `QUOTA_EXCEEDED` 时会主动 `break` 终止后续队列，并保存断点供次日续传。若需突破限制，需要在账户端调整配额或使用更高订阅等级。

### 网络超时与反爬

Selenium 端的 `TimeoutException` 会被捕获并记录日志，最多重试 50 次 `Show more` 点击；单次点击之间休眠 2 秒。建议在代理可用时运行，或在爬虫被封时降低 `max_workers` 并加长休眠时间。

```mermaid
stateDiagram-v2
    [*] --> 空闲
    空闲 --> 登录中 : "load_zlibrary_auth"
    登录中 --> 认证成功 : "getProfile 成功"
    登录中 --> 凭据无效 : "请求失败/字段缺失"
    认证成功 --> 下载中 : "search + downloadBook"
    下载中 --> 配额已满 : "downloads_left <= 0"
    下载中 --> 下载完成 : "写入文件"
    下载完成 --> 下载中 : "下一本书"
    配额已满 --> 已暂停 : "break 并保存进度"
    已暂停 --> 下载中 : "次日重启继续"
    凭据无效 --> 空闲 : "修复 .env 重试"
```

**图表来源**
- [download_ebooks_from_zlibrary.py:120-200](file://download_ebooks_from_zlibrary.py#L120-L200)
- [download_from_zlibrary_booklist.py:350-499](file://download_from_zlibrary_booklist.py#L350-L499)

**章节来源**
- [Zlibrary.py:290-357](file://Zlibrary.py#L290-L357)
- [download_ebooks_from_zlibrary.py:120-302](file://download_ebooks_from_zlibrary.py#L120-L302)
- [download_from_zlibrary_booklist.py:350-499](file://download_from_zlibrary_booklist.py#L350-L499)

## 结论

本项目把 Z-Library 的能力收敛成两条清晰路径：**以 `处理结果.txt` 为契约的增量补全下载**与**以剪贴板驱动的 z-booklist 批量下载**。两者共享 `zlibrary_runtime` 抽象的认证推导、客户端工厂与待处理文件发现能力，底层均建立在 `Zlibrary` 对 E-Api 的统一封装之上。关键设计取舍包括：

- 用 `email→getProfile→remix*` 推导代替直接存储易变的会话 cookie，实现长期稳定的免密直连；
- 用 `normalize_text` 前缀判断消除本地库重复下载；
- 用 `download_progress.json` 与 `processed_file_list` 实现可中断、可复跑的分批补齐；
- 用 `client_factory` 注入点把网络 I/O 解耦出来，使行为可验证。

面向生产使用时，请优先确保 `.env` 配置完整、本地库索引已生成、配额充足，并在代理环境下运行以降低反爬与超时的概率。

[本节为总结性内容，不直接分析具体源码文件]