# 一体化流程（本地搜索 + Z-Library 下载）

<cite>
**本文档引用的文件**
- [collect_ebooks_with_booklists.py](file://collect_ebooks_with_booklists.py)
- [collect_local_ebooks.py](file://collect_local_ebooks.py)
- [download_ebooks_from_zlibrary.py](file://download_ebooks_from_zlibrary.py)
- [local_ebooks_workflow.py](file://local_ebooks_workflow.py)
- [zlibrary_runtime.py](file://zlibrary_runtime.py)
- [env_config.py](file://env_config.py)
- [web_api.py](file://web_api.py)
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
- [zlibrary_download_store.py](file://zlibrary_download_store.py)
- [zlibrary_async_const.py](file://zlibrary_async_const.py)
- [frontend/src/DownloadsPage.tsx](file://frontend/src/DownloadsPage.tsx)
- [frontend/src/api.ts](file://frontend/src/api.ts)
- [README.md](file://README.md)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [常见问题](#常见问题)
9. [结论](#结论)

## 引言

本章节聚焦「一体化流程」：先对本地书库执行书单检索与复制，再对未能命中的书名自动转入 Z-Library 进行补全下载，从而形成一条端到端的自动化链路。其价值在于把两条原本需要人工拼接的命令合并成一个可编排、可断点续传、幂等的执行过程，降低重复劳动并提升鲁棒性。

该流程由编排脚本 `collect_ebooks_with_booklists.py` 统一驱动，底层复用两个职责明确的子模块：
- `collect_local_ebooks.py`：负责从本地硬盘查找清单中的电子书并复制到输出目录，同时维护 `处理结果.txt` 作为阶段契约文件。
- `download_ebooks_from_zlibrary.py`：基于同一份 `处理结果.txt` 中的「未找到的文件清单」，调用 Z-Library 接口搜索并批量下载，同时回写进度与配额状态。

此外，Web UI 还暴露了一条「文件名修复」接口，可在本地搜索结果已经落地之后，按站点元信息把文件统一重命名为 `标题 (作者)` 形式，从而补齐一体化流程在最后一步的命名一致性保证。

## 项目结构

与一体化流程直接相关的源码集中在仓库根目录，下图展示这些文件之间的组织关系与数据流向。

```mermaid
graph TB
    subgraph "编排层"
        A["collect_ebooks_with_booklists.py"]
        A2["web_api.py<br/>POST /api/zlib/downloads/fix-names"]
    end
    subgraph "本地搜索层"
        B["collect_local_ebooks.py"]
        C["local_ebooks_workflow.py"]
    end
    subgraph "Z-Library 下载层"
        D["download_ebooks_from_zlibrary.py"]
        E["zlibrary_runtime.py"]
        F["zlibrary_download_manager.py"]
        G["zlibrary_download_store.py"]
    end
    subgraph "前端"
        H["DownloadsPage.tsx"]
        I["api.ts"]
    end
    subgraph "配置层"
        J["env_config.py"]
        K[".env"]
    end
    subgraph "中间产物"
        L["处理结果.txt"]
        M["download_progress.json"]
        N["_file_index.sqlite3"]
        O["_downloads.db"]
        P["单本好书/"]
    end

    A --> B
    A --> D
    A2 --> F
    F --> G
    B --> C
    D --> E
    E --> J
    J --> K
    A --> L
    A --> M
    B --> N
    B --> P
    D --> P
    H --> I
    I --> A2
    F --> O
```

**图示来源**
- [collect_ebooks_with_booklists.py:1-111](file://collect_ebooks_with_booklists.py#L1-L111)
- [web_api.py:595-604](file://web_api.py#L595-L604)
- [collect_local_ebooks.py:451-663](file://collect_local_ebooks.py#L451-L663)
- [download_ebooks_from_zlibrary.py:1-302](file://download_ebooks_from_zlibrary.py#L1-L302)
- [zlibrary_download_manager.py:202-285](file://zlibrary_download_manager.py#L202-L285)
- [zlibrary_download_store.py:25-70](file://zlibrary_download_store.py#L25-L70)
- [frontend/src/DownloadsPage.tsx:108-140](file://frontend/src/DownloadsPage.tsx#L108-L140)
- [frontend/src/api.ts:171-175](file://frontend/src/api.ts#L171-L175)

### 关键产物约定

| 产物 | 位置 | 作用 |
| --- | --- | --- |
| `处理结果.txt` | 每个书单输出目录内 | 第一阶段写入已找到/未找到清单；第二阶段读取缺失清单并回写成功项 |
| `download_progress.json` | 输出目录根下 | 记录 Z-Library 下载的配额、已处理结果文件、统计与开始时间 |
| `_file_index.sqlite3` | 搜索目录根下 | SQLite 索引文件，避免每次都遍历磁盘 |
| `_downloads.db` | Web UI 工作目录下 | 下载队列持久化表，新增 `name_fixed` 列追踪重命名状态 |
| `单本好书/` | 输出目录下 | 书单仅含一本书时的专属收纳目录 |

**本节来源**
- [collect_ebooks_with_booklists.py:30-45](file://collect_ebooks_with_booklists.py#L30-L45)
- [zlibrary_download_store.py:33-70](file://zlibrary_download_store.py#L33-L70)
- [local_ebooks_workflow.py:1-12](file://local_ebooks_workflow.py#L1-L12)

## 核心组件

### `process_ebooks` —— 编排入口

`process_ebooks` 是整条链路的唯一编排函数，它接收书单目录、本地搜索目录与输出目录，按固定顺序依次执行业务阶段，并在剪贴板模式时提前返回。

```mermaid
flowchart TD
    Start(["调用 process_ebooks"]) --> Prepare["转换为 Path<br/>创建输出目录与单本好书目录"]
    Prepare --> CheckIndex{"是否跳过索引更新?"}
    CheckIndex -->|"否"| IndexOk{"check_file_list_update 需要更新?"}
    IndexOk -->|"是"| GenIdx["generate_file_list 重建索引"]
    IndexOk -->|"否"| UseIdx["使用历史索引"]
    GenIdx --> DecideMode
    UseIdx --> DecideMode
    IndexOk -->|"否"| SkipMsg["打印已跳过索引更新"]
    SkipMsg --> DecideMode
    DecideMode{"clipboard_content 非空?"}
    DecideMode -->|"是"| ClipMode["extract_book_names<br/>process_book_list(剪贴板模式)<br/>print 完成并 return"]
    DecideMode -->|"否"| DirMode["process_book_list_directory(list_dir,...)"]
    DirMode --> Retry["retry_missing_local_books 二次补偿扫描"]
    Retry --> CleanProgress["删除 download_progress.json 断点缓存"]
    CleanProgress --> ZLib["download_from_zlibrary(output_dir)"]
    ZLib --> End(["打印最终路径并退出"])
```

**图示来源**
- [collect_ebooks_with_booklists.py:15-105](file://collect_ebooks_with_booklists.py#L15-L105)

**本节来源**
- [collect_ebooks_with_booklists.py:15-111](file://collect_ebooks_with_booklists.py#L15-L111)

### `process_book_list_directory` —— 书单批量调度

该函数在本地搜索层内部负责遍历书单目录下的 `.txt/.md/.html/.htm` 文件，借助 `classify_list_file` 区分「已处理 / 已有目录 / 待处理」三种状态，并通过 `本地书整理_处理进度.txt` 记录已成功处理的清单路径，从而实现跨次执行的幂等。

关键点：
- 当某本书单处理抛出异常时会记录到 `_处理错误.txt` 并中断后续文件，属于「逐文件隔离失败」策略。
- 移动书单原文至目标输出目录，便于审计追踪。

**本节来源**
- [collect_local_ebooks.py:451-600](file://collect_local_ebooks.py#L451-L600)

### `retry_missing_local_books` —— 第一阶段的补偿重试

第一次本地扫描结束后，所有未命中书籍会沉淀为 `处理结果.txt` 的「未找到的文件清单」。该函数会重新扫描这些清单，尝试在输出目录中新近产生的文件上再做一次匹配，并把新增命中的条目追加进「已找到并复制的文件」，把仍未命中的保留下来留给下一阶段。

```mermaid
flowchart TD
    RStart(["进入 retry_missing_local_books"]) --> Scan["rglob 收集全部 处理结果.txt"]
    Scan --> LoopFile{"还有结果文件?"}
    LoopFile -->|"无"| REnd(["返回"])
    LoopFile -->|"有"| Parse["解析 未找到的文件清单"]
    Parse --> HasMissing{"存在缺失书?"}
    HasMissing -->|"否"| NextFile["处理下一个结果文件"]
    HasMissing -->|"是"| PerBook["逐个书名做 clean_name + search_file"]
    PerBook --> DupCheck{"目录内是否有相同内容文件?"}
    DupCheck -->|"是"| AppendFound["追加 本次重试跳过 行"]
    DupCheck -->|"否"| CopyCheck{"search_file 命中?"}
    CopyCheck -->|"否"| AppendMissing["保留到 新缺失行"]
    CopyCheck -->|"是"| TryCopy["shutil.copy2 复制"]
    TryCopy --> AppendResult["追加 成功/失败 行"]
    AppendFound --> UpdateFile
    AppendResult --> UpdateFile
    AppendMissing --> UpdateFile["重组 结果文件 段落并落盘"]
    UpdateFile --> NextFile
```

**图示来源**
- [collect_local_ebooks.py:600-663](file://collect_local_ebooks.py#L600-L663)

**本节来源**
- [collect_local_ebooks.py:600-663](file://collect_local_ebooks.py#L600-L663)

### `DownloadStats` 与 `ZLibraryDownloader` —— 第二阶段断点与配额治理

`DownloadStats` 以 dataclass 形式承载统计与进度，支持持久化与重置；`ZLibraryDownloader` 封装了「读缺失清单 → 搜索 → 判断配额 → 下载 → 回写结果文件」的完整循环，并通过 `QUOTA_EXCEEDED` 异常向上冒泡以终止队列。

**本节来源**
- [download_ebooks_from_zlibrary.py:33-100](file://download_ebooks_from_zlibrary.py#L33-L100)
- [download_ebooks_from_zlibrary.py:100-200](file://download_ebooks_from_zlibrary.py#L100-L200)

### 认证与客户端 —— `ZLibraryAuth` / `load_zlibrary_auth`

`zlibrary_runtime.py` 暴露统一的认证加载逻辑：优先使用 `ZLIBRARY_REMIX_USERID` / `ZLIBRARY_REMIX_USERKEY`，若不存在则根据 `ZLIBRARY_EMAIL` / `ZLIBRARY_PASSWORD` 通过登录态换取 `remix_userkey`。`create_zlibrary_client` 负责构造实际客户端并校验凭证完整性。

**本节来源**
- [zlibrary_runtime.py:1-52](file://zlibrary_runtime.py#L1-L52)
- [env_config.py:1-56](file://env_config.py#L1-L56)

### `POST /api/zlib/downloads/fix-names` —— 文件名修复

除了 CLI 编排链路之外，Web API 还提供 `/api/zlib/downloads/fix-names` 端点，用于在下载记录已经落地之后，统一把文件名规范化为 `标题 (作者)`。它由 `web_api.py` 暴露，委托给 `ZLibraryDownloader.fix_names()` 执行，后者再调用底层数据库查询和站点元信息查询。

触发条件与行为：
- 仅处理 `status` 为 `done` 或 `reused` 且 `name_fixed` 字段不等于 `"ok"` 的记录；已标记为正确的行会被直接跳过。
- 没有 `path` 或 `book_url` 中不包含 `/book/<token>/` 的行直接记作 `skipped`，不修改任何记录，等待下次重新入队。
- 对每条记录调用 `_fix_one`：先从 book URL 提取 10 字符 book token，再经下载并发信号量限流后请求站点详情页元信息；取不到标题、本地文件不存在、目标文件已存在或文件重命名失败，都记录 `failed` 及具体原因。
- 成功后通过 `source.replace(target)` 原子重命名，并把 `name`、`path`、`name_fixed="ok"`、`error=""` 写回下载库。
- 返回值是一个结构化摘要 `checked / renamed / already / failed / skipped`，前缀被包裹在 `{ "ok": True }` 响应体中交给前端渲染提示文案。

```mermaid
flowchart TD
    Req(["POST /api/zlib/downloads/fix-names"]) --> Manager["ZLibraryDownloader.fix_names()"]
    Manager --> Query["store.fetch_downloads(db_path)<br/>筛选 status∈{done,reused}<br/>且 name_fixed != ok"]
    Query --> Empty{"结果为空?"}
    Empty -->|"是"| ReturnEmpty["返回 {checked:0,<br/>renamed:0,already:0,failed:0,skipped:0}"]
    Empty -->|"否"| Gather["asyncio.gather(_fix_one(row))"]
    Gather --> One{"row.path 或<br/>book_url/token 有效?"}
    One -->|"否"| Skipped["记为 skipped"]
    One -->|"是"| Detail["get_by_id(token)<br/>受下载并发信号量限流"]
    Detail --> TitleOk{"拿到标题?"}
    TitleOk -->|"否"| FailedMeta["name_fixed=failed<br/>原因：元信息里没有标题"]
    TitleOk -->|"是"| Exists{"源文件仍存在?"}
    Exists -->|"否"| FailedPath["name_fixed=failed<br/>原因：本地文件已不在记录的路径"]
    Exists -->|"是"| SameStem{"stem == 期望名称?"}
    SameStem -->|"是"| Already["name_fixed=ok<br/>already += 1"]
    SameStem -->|"否"| Collide{"目标名冲突?"}
    Collide -->|"是"| FailedExist["name_fixed=failed<br/>原因：目标文件名已存在"]
    Collide -->|"否"| Rename["source.replace(target)<br/>回写 name/path/name_fixed"]
    Rename --> Renamed["renamed += 1"]
```

**本节来源**
- [web_api.py:595-604](file://web_api.py#L595-L604)
- [zlibrary_download_manager.py:202-285](file://zlibrary_download_manager.py#L202-L285)
- [zlibrary_download_store.py:33-70](file://zlibrary_download_store.py#L33-L70)
- [frontend/src/api.ts:171-175](file://frontend/src/api.ts#L171-L175)
- [frontend/src/DownloadsPage.tsx:108-140](file://frontend/src/DownloadsPage.tsx#L108-L140)
- [zlibrary_async_const.py:86-92](file://zlibrary_async_const.py#L86-L92)

## 架构总览

下图展示一体化流程各模块之间的运行时交互关系。编排器只关心两件事：产出一份正确的中间产物，然后交给下一级消费；Web 侧则在下载完成后提供额外的文件名规范化能力。

```mermaid
sequenceDiagram
    participant User as "用户/CLI/WebUI"
    participant Orchestrator as "collect_ebooks_with_booklists"
    participant Local as "collect_local_ebooks"
    participant Index as "_file_index.sqlite3"
    participant Result as "处理结果.txt"
    participant Zlib as "download_ebooks_from_zlibrary"
    participant Runtime as "zlibrary_runtime"
    participant Env as ".env"
    participant WebAPI as "web_api.fix-names"
    participant Manager as "zlibrary_download_manager"
    participant Store as "zlibrary_download_store"

    User->>Orchestrator: process_ebooks(list_dir, search_dir, output_dir)
    Orchestrator->>Local: generate_file_list / check_file_list_update
    Local->>Index: 重建或加载索引
    Orchestrator->>Local: process_book_list_directory(...)
    Local->>Local: extract_book_names
    Local->>Local: search_file 并 shutil.copy2
    Local->>Result: 写入 已找到并复制的文件 / 未找到的文件清单
    Orchestrator->>Local: retry_missing_local_books
    Local->>Result: 回写重试发现的新结果
    Orchestrator->>Orchestrator: 删除 download_progress.json
    Orchestrator->>Zlib: main(output_dir)
    Zlib->>Result: rglob 读取所有 处理结果.txt
    Zlib->>Runtime: create_zlibrary_client
    Runtime->>Env: load_zlibrary_env
    Zlib->>Zlib: read_missing_books / search_and_download_book
    Zlib->>Result: update_result_file 回写成功项
    Zlib->>Zlib: save_progress 断点续传
    WebAPI->>Manager: fix_names()
    Manager->>Store: fetch_downloads()
    Store-->>Manager: {status,name,path,book_url,name_fixed,...}
    Manager->>Runtime: get_by_id(token) 获取站点头部元信息
    Manager->>Manager: _fix_one / _mark_name
    Manager-->>WebAPI: {checked,renamed,already,failed,skipped}
```

**图示来源**
- [collect_ebooks_with_booklists.py:15-105](file://collect_ebooks_with_booklists.py#L15-L105)
- [collect_local_ebooks.py:451-663](file://collect_local_ebooks.py#L451-L663)
- [download_ebooks_from_zlibrary.py:1-302](file://download_ebooks_from_zlibrary.py#L1-L302)
- [zlibrary_runtime.py:1-52](file://zlibrary_runtime.py#L1-L52)
- [web_api.py:595-604](file://web_api.py#L595-L604)
- [zlibrary_download_manager.py:202-285](file://zlibrary_download_manager.py#L202-L285)
- [env_config.py:1-56](file://env_config.py#L1-L56)

## 详细组件分析

### 编排器 `collect_ebooks_with_booklists.py`

#### 输入约定

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `list_dir` | `str \| Path` | 书单文件所在目录（`.txt/.md/.html/.htm`） |
| `search_dir` | `str \| Path` | 本地电子书库根目录 |
| `output_dir` | `str \| Path` | 输出归档目录（含每个书单的子目录） |
| `skip_index_update` | `bool` | 是否跳过索引刷新检查 |
| `clipboard_content` | `str \| None` | 非空时启用剪贴板模式，忽略 `list_dir` |

默认值来自脚本末尾的 `__main__` 块中的硬编码路径，可通过 Web UI 或在调用处覆盖。

#### 执行阶段划分

1. **准备阶段**：转换路径、确保 `output_dir` 与 `output_dir/单本好书` 存在。
2. **索引阶段**：按需重建 `_file_index.sqlite3`。
3. **本地搜索阶段**：
   - 剪贴板模式：仅处理剪贴板内容，处理完即返回，不进入目录补偿与 Z-Library 下载。
   - 目录模式：遍历书单目录，生成各自的 `处理结果.txt`。
4. **补偿阶段**：`retry_missing_local_books` 再次扫描未命中清单。
5. **断点清理阶段**：删除 `download_progress.json`，保证之前记录的“未找到”会被重新纳入 Z-Library 搜索。
6. **补全下载阶段**：调用 `download_from_zlibrary`，读取 `处理结果.txt` 的缺失清单并批量下载。

#### 返回状态与异常隔离

- 顶层 `try/except` 捕获 `KeyboardInterrupt` 与通用 `Exception`，仅影响编排层的打印，不会导致 Python 进程留下部分锁死状态。
- 书单级异常被 `process_book_list_directory` 的局部 try/except 捕获并记录至 `_处理错误.txt`，随后 `break` 停止后续书单——这是「同阶段内异常阻断后续书单，但不阻断其他阶段」的边界。
- Z-Library 侧通过捕获 `QUOTA_EXCEEDED` 主动 `break` 队列，并始终在 `finally` 中保存进度。

**本节来源**
- [collect_ebooks_with_booklists.py:15-111](file://collect_ebooks_with_booklists.py#L15-L111)

### 与 `collect_local_ebooks.py` 的职责边界与复用关系

| 关注点 | `collect_local_ebooks.py` | `download_ebooks_from_zlibrary.py` | `collect_ebooks_with_booklists.py` |
| --- | --- | --- | --- |
| 主要职责 | 本地检索与复制、维护结果文件 | 根据结果文件缺失清单下载 Z-Library | 编排两阶段、管理中间产物生命周期 |
| 输入 | 书单目录/剪贴板、搜索目录 | 输出目录根 | list_dir / search_dir / output_dir |
| 输出 | `处理结果.txt`、复制后的电子书、索引 | `处理结果.txt` 更新、`download_progress.json` | 汇总日志与最终路径 |
| 幂等依据 | 进度文件 + 同名目录判定 | `processed_file_list` + `download_progress.json` | 各阶段内部幂等 |

为什么需要独立编排脚本而非直接拼接两条命令？原因在于**中间文件的语义契约与生命周期管理**。本地阶段输出的 `处理结果.txt` 格式必须被下载阶段精确解析（`处理总结：`、`已找到并复制的文件：`、`未找到的文件清单：` 三段结构），而编排脚本还承担着：
- 在 Z-Library 阶段启动前清空旧的下载断点，防止上次残留的配额统计误导本次执行。
- 在目录模式下额外注入一次补偿重试，弥补首次扫描可能因索引失效导致的漏网之鱼。
- 提供「剪贴板模式快速路径」与「多书单批量模式」的统一入口，使 Web UI 无需关心两套分支。

**本节来源**
- [collect_local_ebooks.py:451-663](file://collect_local_ebooks.py#L451-L663)
- [download_ebooks_from_zlibrary.py:200-302](file://download_ebooks_from_zlibrary.py#L200-L302)

### CLI 参数说明

`collect_ebooks_with_booklists.py` 本身不以 argparse 方式接受命令行参数，而是通过脚本末尾的 `__main__` 块定义默认常量并使用 `sys.argv` 未显式解析的方式运行。若要覆盖路径，建议通过以下方式之一：

- Web UI：根目录执行 `python web_server.py`，选择「电子书收集与下载」卡片后填入书单目录、搜索目录、输出目录，并可勾选「不更新索引」或「从剪贴板读取书单」。
- 修改脚本内 `__main__` 块的 `LIST_DIR` / `SEARCH_DIR` / `OUTPUT_DIR`。
- 通过 `process_ebooks(...)` 直接函数式调用。

`download_ebooks_from_zlibrary.py` 的 `main` 接受 `root_dir` 与可选 `progress_file`，并在默认情况下以 `root_dir/download_progress.json` 作为进度文件。

| 入口 | 关键参数 | 行为 |
| --- | --- | --- |
| `process_ebooks` | `list_dir`, `search_dir`, `output_dir`, `skip_index_update`, `clipboard_content` | 主编排 |
| `main` (Z-Lib) | `root_dir`, `progress_file` | 查找并处理待处理的结果文件 |
| `generate_file_list` | `search_dir`, `folders_to_update` | 重建/增量更新索引 |
| `process_book_list` | `list_file`, `search_dir`, `from_clipboard`, `output_dir`, `clipboard_content` | 处理单个清单 |
| `POST /api/zlib/downloads/fix-names` | 无参数 | 按站点元信息把 `done`/`reused` 且 `name_fixed≠ok` 的记录重命名为 `标题 (作者)` |

**本节来源**
- [collect_ebooks_with_booklists.py:105-111](file://collect_ebooks_with_booklists.py#L105-L111)
- [download_ebooks_from_zlibrary.py:232-245](file://download_ebooks_from_zlibrary.py#L232-L245)
- [web_api.py:595-604](file://web_api.py#L595-L604)

### 典型使用场景

#### 场景一：从一份书单自动生成最终书库

1. 将书单文本放入 `list_dir`（或直接粘贴到剪贴板）。
2. 调用 `process_ebooks(list_dir, SEARCH_DIR, OUTPUT_DIR)`。
3. 第一阶段输出每个书单对应的 `处理结果.txt` 与已复制文件；若某书未命中，会落在 `未找到的文件清单：` 段。
4. 第二阶段自动读取缺失清单并调用 Z-Library 下载，同时更新 `处理结果.txt` 与 `download_progress.json`。
5. （可选）在 Web UI 点击「修复文件名」按钮，或通过 `fixDownloadNames()` 发起 POST 请求，把已经落地的书籍重命名为 `标题 (作者)` 形式。

#### 场景二：二次执行幂等性

- 第一阶段：若某书单已存在同名目录，`classify_list_file` 返回 `existing_dir`，跳过处理；同时把该清单写入 `本地书整理_处理进度.txt`。
- 第一阶段内：`previously_copied` 集合会跳过已在 `处理结果.txt` 中记录过的书名，避免重复复制。
- 第二阶段：`find_pending_result_files` 会排除已写入 `stats.processed_file_list` 的结果文件，配合 `download_progress.json` 实现断点续传；配额耗尽时抛出 `QUOTA_EXCEEDED` 终止队列但依然保存进度。
- 文件名修复：`fix_names()` 只对 `status` 为 `done`/`reused` 且 `name_fixed != 'ok'` 的记录重试；已成功的行直接记入 `already`，因此重复点击不会重复请求站点元信息，也不会产生副作用。

```mermaid
stateDiagram-v2
    [*] --> 准备
    准备 --> 索引阶段 : 生成/校验索引
    索引阶段 --> 本地搜索阶段 : 完成
    本地搜索阶段 --> 补偿阶段 : 产出处理结果.txt
    补偿阶段 --> 断点清理 : 补齐漏网之书
    断点清理 --> 补全下载阶段 : 清空旧断点
    补全下载阶段 --> 已完成 : 全部处理完毕
    补全下载阶段 --> 配额耗尽 : 剩余次数为0
    配额耗尽 --> 已完成 : 保存断点后退出
    已完成 --> 文件名修复 : done/reused 且 name_fixed!=ok
    文件名修复 --> 已完成 : checked/renamed/already/failed/skipped
```

[此图为概念流程图，不涉及具体代码映射]

### 常见问题

#### 问题一：中间文件路径不一致导致衔接失败

现象：第二阶段找不到 `处理结果.txt`，或读到的是旧版本导致统计数据归零。

原因与建议：
- 确保 `output_dir` 一致。`process_ebooks` 会把 `download_progress.json` 放在 `output_dir` 根下，而 `find_pending_result_files` 会在 `output_dir.rglob("处理结果.txt")` 中递归查找。若两次调用使用了不同的 `output_dir`，进度文件与结果文件会彼此脱节。
- 编排脚本在第二阶开始前会主动删除 `download_progress.json`，因此**不要**在自定义路径下手写一份不会被删除的断点文件。
- 确认 `process_book_list_directory` 生成的结果文件位于 `output_dir/<书单stem>/处理结果.txt`，因为 `resolve_output_dir` 在非剪贴板模式下使用 `list_path.stem` 作为子目录名。

**本节来源**
- [collect_ebooks_with_booklists.py:70-85](file://collect_ebooks_with_booklists.py#L70-L85)
- [local_ebooks_workflow.py:12-25](file://local_ebooks_workflow.py#L12-L25)
- [zlibrary_runtime.py:42-52](file://zlibrary_runtime.py#L42-L52)

#### 问题二：第一阶段无结果时第二阶段的行为

如果所有书都已被本地命中，`处理结果.txt` 中「未找到的文件清单：」段为空。此时：
- `read_missing_books` 返回空列表，`stats.total_books` 为 0。
- `run()` 不会进入下载循环，但仍会打印统计信息与当日剩余配额。
- 如果 `root_dir` 下没有任何 `处理结果.txt`，`find_pending_result_files` 返回空列表，`result_files` 为 falsy，程序会尝试调用 `getDownloadsLeft()` 获取配额并输出「今日剩余下载配额」。

因此**不会抛异常**，也不会误删任何数据。

**本节来源**
- [download_ebooks_from_zlibrary.py:201-245](file://download_ebooks_from_zlibrary.py#L201-L245)

#### 问题三：配额限制与重试建议

Z-Library 普通账号每日下载配额为 10 本，超额后会触发 `QUOTA_EXCEEDED`。

建议做法：
- 当前批次的配额用尽后，程序会打印「检测到下载限额已满，主动终止当前及后续队列，保存断点供明天续传」并跳出循环。
- 次日再次执行时，由于 `download_progress.json` 已被上一轮写入 `processed_file_list`，未被处理的结果文件将被排除，从而只处理尚未完成的清单；但由于编排器每次启动都会删除 `download_progress.json`，建议在真正需要「跨天续传」的场景下自行备份该文件后再调用编排器，或者**直接调用** `download_ebooks_from_zlibrary.main(root_dir, progress_file=...)` 以绕过编排器的自动清理逻辑。
- 如需更激进的重试，可在业务侧增加外部重试包装，利用 `download_progress.json` 定位失败书目。

**本节来源**
- [download_ebooks_from_zlibrary.py:256-302](file://download_ebooks_from_zlibrary.py#L256-L302)

#### 问题四：文件名修复反复点击却报失败

现象：点击「修复文件名」后提示失败，但下一批文件并未继续尝试。

原因与建议：
- 只有 `status` 为 `done` 或 `reused` 且 `name_fixed` 字段不等于 `"ok"` 的行才会被处理。只要某行曾经被标记为 `ok`，即使下一次站点元信息查询失败，该行也不会再被重复拉取。
- 当 `path` 为空或 `book_url` 中不含 `/book/<token>/` 时，行为是 `skipped` 而非失败——这类记录需要在重新入队时附带书籍页链接。
- 真正的失败会落库到 `name_fixed=failed` 与对应 `error` 字段（例如「元信息里没有标题」「本地文件已不在记录的路径」「目标文件名已存在」「重命名失败」）。排查时应直接查看这些行的 error 字段，而不是认为整个请求失败。
- 修复接口通过下载并发信号量限流，网络异常会转为 `failed` 并保留错误串，下次点击即可重试，已成功的行不受影响。

**本节来源**
- [zlibrary_download_manager.py:202-285](file://zlibrary_download_manager.py#L202-L285)
- [web_api.py:595-604](file://web_api.py#L595-L604)

## 依赖关系分析

```mermaid
graph LR
    Orchestrator["collect_ebooks_with_booklists.py"] --> Local["collect_local_ebooks.py"]
    Orchestrator --> ZLib["download_ebooks_from_zlibrary.py"]
    Orchestrator --> Workflow["local_ebooks_workflow.py"]
    Local --> Index["library_index.py"]
    Local --> Workflow
    ZLib --> Runtime["zlibrary_runtime.py"]
    Runtime --> Auth["env_config.py"]
    Runtime --> API["Zlibrary.py"]
    WebAPI["web_api.py"] --> Manager["zlibrary_download_manager.py"]
    Manager --> Store["zlibrary_download_store.py"]
    Manager --> Const["zlibrary_async_const.py"]
    Frontend["DownloadsPage.tsx"] --> WebAPI
    Frontend --> ApiTS["frontend/src/api.ts"]
```

**图示来源**
- [collect_ebooks_with_booklists.py:8-12](file://collect_ebooks_with_booklists.py#L8-L12)
- [download_ebooks_from_zlibrary.py:10-19](file://download_ebooks_from_zlibrary.py#L10-L19)
- [web_api.py:595-604](file://web_api.py#L595-L604)
- [zlibrary_download_manager.py:1-20](file://zlibrary_download_manager.py#L1-L20)
- [frontend/src/DownloadsPage.tsx:1-5](file://frontend/src/DownloadsPage.tsx#L1-L5)
- [frontend/src/api.ts:1-3](file://frontend/src/api.ts#L1-L3)

耦合关系简要说明：
- 编排器对本地层与下载层均为**单向调用**，没有反向回调，耦合度低。
- 唯一真正的「紧耦合」是 `处理结果.txt` 的三段文本契约，由两方共同遵守。
- 认证链路 `download_ebooks_from_zlibrary -> zlibrary_runtime -> env_config` 是清晰的一层依赖，且失败时抛出 `ValueError` 以便上层感知。
- Web 侧的「文件名修复」通过 `POST /api/zlib/downloads/fix-names` 走独立的 `web_api → zlibrary_download_manager → zlibrary_download_store` 链路，不与 `处理结果.txt` 或 `download_progress.json` 互相影响，可安全地在全流程之后再调用。

**本节来源**
- [collect_ebooks_with_booklists.py:8-12](file://collect_ebooks_with_booklists.py#L8-L12)
- [download_ebooks_from_zlibrary.py:10-19](file://download_ebooks_from_zlibrary.py#L10-L19)
- [zlibrary_runtime.py:1-52](file://zlibrary_runtime.py#L1-L52)
- [web_api.py:595-604](file://web_api.py#L595-L604)

## 性能考量

- **索引复用**：`check_file_list_update` 默认以 24 小时为阈值判断是否需要重建 `_file_index.sqlite3`，可显著减少初次扫描时间。通过 Web UI 勾选「不更新索引」可直接跳过该判断。
- **增量同步**：`generate_file_list` 支持传入 `folders_to_update` 实现对指定文件夹只做增量重建，适合大书库只新增少量文件时的加速场景。
- **网络节流**：Z-Library 下载循环中内置 `time.sleep(2)` 以避免请求过于频繁；每处理完一个结果文件后额外休眠 5 秒，降低瞬时并发。
- **内存占用**：书单内容与结果文件均以逐行方式读写，不做一次性全量字符串拼接，内存压力可控。
- **I/O 安全**：重试阶段仅在确实存在新增命中时才重写结果文件，避免无意义的落盘。
- **元信息查询并发**：文件名修复端点通过 `self._semaphore` 复用下载并发门限，单次点击最多并行拉起有限数量的站点详情请求，不会无界增长网络连接。

[本节为通用指导，不引用具体源码片段]

## 故障排查指南

| 现象 | 排查步骤 |
| --- | --- |
| 第二阶段完全没下载任何书 | 检查 `output_dir` 下是否存在 `处理结果.txt`；确认其中 `未找到的文件清单：` 段不为空 |
| 第二阶段提示配额不足 | 查看控制台「今日剩余下载次数」；等待次日或使用 VIP 账号；必要时手工保留 `download_progress.json` 后重跑 |
| 第一阶段卡住不动 | 检查首次索引是否正在生成 `_file_index.sqlite3`；或考虑增大 `force_threshold_hours` 阈值 |
| 某本书多次重复复制 | 检查输出目录是否已有同名文件；`search_file` 与 `_find_same_content_file` 均已防重，需确认文件名规范化一致 |
| 编排出错后后续书单不再执行 | 查看 `output_dir/_处理错误.txt` 定位第一个失败的书单名 |
| 点击「修复文件名」返回 0 个已改名 | 确认确有 `status` 为 `done`/`reused` 且 `name_fixed != ok` 的记录；若全部为 `already` 表示已正确 |
| 文件名修复报告失败 | 查看对应行的 `name_fixed` 与 `error` 字段，常见原因是缺少书籍链接、目标名冲突或原文件已不存在；修复后再次点击即可重试 |

**本节来源**
- [collect_local_ebooks.py:560-600](file://collect_local_ebooks.py#L560-L600)
- [download_ebooks_from_zlibrary.py:256-302](file://download_ebooks_from_zlibrary.py#L256-L302)
- [zlibrary_download_manager.py:202-285](file://zlibrary_download_manager.py#L202-L285)

## 结论

一体化流程通过单一编排函数把「本地搜索 → 补偿重试 → 断点清理 → Z-Library 补全」串成一条自描述的流水线。它的核心设计取舍是：
- **用契约文件替代函数间参数传递**（`处理结果.txt`），让两个独立的子系统可以解耦演进。
- **以进度文件驱动幂等与续传**，使第二次执行天然回到正确状态。
- **以异常隔离与配额中断保护整体体验**，单点失败不拖垮全局。
- **以 REST 接口补充最后一步的命名一致性**，`POST /api/zlib/downloads/fix-names` 在不干扰主链路的前提下，对 `done`/`reused` 且 `name_fixed≠ok` 的记录按站点元信息统一重命名为 `标题 (作者)`。

对于使用者而言，只需准备书单与本地书库路径，即可一键得到尽可能完整的电子书收藏；对于开发者而言，新增能力时应首先明确它对 `处理结果.txt` 格式的影响，并保持 `collect_ebooks_with_booklists.py` 对中间产物生命周期的独占管理，同时遵循「失败可重试、成功幂等」的原则扩展 Web 侧辅助工具。