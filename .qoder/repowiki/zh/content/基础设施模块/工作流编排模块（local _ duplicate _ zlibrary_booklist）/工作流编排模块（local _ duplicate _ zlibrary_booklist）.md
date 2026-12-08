# 工作流编排模块（local / duplicate / zlibrary_booklist）

<cite>
**本文档引用的文件**
- [local_ebooks_workflow.py](file://local_ebooks_workflow.py)
- [duplicate_finder_workflow.py](file://duplicate_finder_workflow.py)
- [zlibrary_booklist_workflow.py](file://zlibrary_booklist_workflow.py)
- [web_api.py](file://web_api.py)
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
- [library_index.py](file://library_index.py)
- [remove_duplicates_on_report.py](file://remove_duplicates_on_report.py)
- [tests/test_local_ebooks_workflow.py](file://tests/test_local_ebooks_workflow.py)
- [tests/test_duplicate_finder_workflow.py](file://tests/test_duplicate_finder_workflow.py)
- [tests/test_zlibrary_booklist_workflow.py](file://tests/test_zlibrary_booklist_workflow.py)
- [tests/test_zlibrary_download_manager.py](file://tests/test_zlibrary_download_manager.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言
本仓库的「工作流编排模块」由三个独立的 workflow 脚本组成，它们共同服务于电子书收集、重复文件清理与 Z-Library 书单解析下载三大场景。三者虽各自独立，但通过共享的数据契约与下游消费脚本形成协作链路：`local_ebooks_workflow` 负责决定输出目录、识别已复制书籍与分类待处理清单；`zlibrary_booklist_workflow` 负责从 HTML 书单页提取书目并匹配本地书库；`duplicate_finder_workflow` 生成人类可读的重复文件报告并被删除脚本反向消费。

这三个编排函数还通过 REST API 暴露出下载队列的控制能力，统一经过 `web_api.py` 中的 FastAPI 路由转交给 `zlibrary_download_manager.DownloadManager` 执行。因此本节除三份 workflow 之外，也覆盖下载入口入队阶段的新增字段 `authors`、`book_ref` 与下载完成后的名称修复流程，以及对应的端点 `POST /api/zlib/downloads/stop`、`POST /api/zlib/downloads/retry`、`POST /api/zlib/downloads/fix-names`，和底层 `DownloadManager.stop`、`retry_record`、`retry_failed`、`fix_names`。

## 项目结构
三份 workflow 脚本位于仓库根目录，彼此不互相 import，而是通过各自的公共函数被上层业务脚本调用。`library_index.py` 提供 `normalize_text`、`build_book_key` 等文本规范化能力供 local 与 zlibrary 两条链路复用。`remove_duplicates_on_report.py` 通过 import `parse_checked_paths_from_report` 消费 `duplicate_finder_workflow` 的报告输出。下载相关控制端点集中在 `web_api.py`，真正的状态机、并发门限、配额缓存与数据库落盘全部位于 `zlibrary_download_manager.py`。

```mermaid
graph TB
    subgraph "本地书单编排"
        LEW["local_ebooks_workflow.py"]
        LIZ["library_index.py"]
    end
    subgraph "重复文件编排"
        DFW["duplicate_finder_workflow.py"]
        RDOR["remove_duplicates_on_report.py"]
    end
    subgraph "Z-Library 书单编排"
        ZBW["zlibrary_booklist_workflow.py"]
        LIZ2["library_index.py"]
    end
    LIZ --> LEW
    LIZ2 --> ZBW
    RDOR --> DFM
```

**图表来源**
- [local_ebooks_workflow.py:1-58](file://local_ebooks_workflow.py#L1-L58)
- [duplicate_finder_workflow.py:1-89](file://duplicate_finder_workflow.py#L1-L89)
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)
- [library_index.py:1-40](file://library_index.py#L1-L40)
- [remove_duplicates_on_report.py:1-22](file://remove_duplicates_on_report.py#L1-L22)

**章节来源**
- [local_ebooks_workflow.py:1-58](file://local_ebooks_workflow.py#L1-L58)
- [duplicate_finder_workflow.py:1-89](file://duplicate_finder_workflow.py#L1-L89)
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)

## 核心组件
本节逐一梳理三份 workflow 暴露的公共接口及其语义，同时补充下载入队与名称修复两个新行为。

### local_ebooks_workflow.py
- 常量 `SINGLE_BOOK_DIRNAME = "单本好书"`：当清单仅含一本或零本书时，统一落入该子目录，避免每个书单都创建一个同名文件夹。
- `resolve_output_dir(base_output_dir, list_path, book_names, from_clipboard, clipboard_dir_name=None) -> Path`：三段式决策——若 `len(book_names) <= 1` 则返回 `base_output_dir / "单本好书"`；否则若 `from_clipboard` 为真且未传 `clipboard_dir_name` 则抛出 `ValueError("剪贴板模式缺少目录名")`；最后返回 `base_output_dir / list_path.stem`。`base_output_dir` 与 `list_path` 都会被 `Path(...)` 归一化。
- `extract_previously_copied_books(result_content) -> set[str]`：定位固定小节头 `FOUND_SECTION_HEADER = "已找到并复制的文件："`, 截取其后首个双换行块，以 `- 《书名》` 前缀加 `》` 终止符解析出书名集合；不存在该小节直接返回空集合。
- `extract_existing_copied_section(result_content) -> str`：同样定位小节头并返回其首个区块原文 strip 结果；无小节返回空串，便于增量追加。
- `classify_list_file(file_path, processed_files, existing_dirs) -> "processed" | "existing_dir" | "pending"`：按完整路径字符串精确命中优先判 `processed`；再按 `file_path.stem.lower()` 判 `existing_dir`；其余均为 `pending`。

**章节来源**
- [local_ebooks_workflow.py:1-58](file://local_ebooks_workflow.py#L1-L58)

### duplicate_finder_workflow.py
- `FileInfoRecord(path, size, name)`：基于 dataclass 的轻量记录，承载候选文件的绝对路径、大小与原始名，是后续过滤与选择的载体。
- `generate_index_name(path) -> str`：取 `path.resolve()` 的全路字符串，把 Windows 非法字符 `<>:\"/\|?*` 逐个替换成下划线；替换后仍超过 100 字符则退化为 `hashlib.md5(...).hexdigest()`。
- `select_preferred_file(files, include_path=None, exclude_path=None, shortest_path=True) -> Path`：先对输入列表 copy，再按 `exclude_path`（单值或列表）剔除任意包含匹配项；随后按 `include_path` 同样语义做保留过滤；最终用 `min` 或 `max` 在剩余 `Path` 上按长度选最短/最长。
- `format_duplicate_report(root_dir, duplicates, generated_at=None) -> str`：以 `# 重复文件报告` 开头，写入搜索目录与生成时间戳；对每个 kept 文件输出 `- [ ] path`，其下每个副本输出 `- [x] path`，组间以空行加 `---` 分隔，末尾补一个换行。
- `parse_checked_paths_from_report(report_content) -> list[str]`：读取所有以 `- [x]` 开头的行，截去 `"] "` 前缀后返回勾选路径列表，供清理脚本消费。

**章节来源**
- [duplicate_finder_workflow.py:1-89](file://duplicate_finder_workflow.py#L1-L89)

### zlibrary_booklist_workflow.py
- `safe_filename(filename: str) -> str`：把 `<>:\"/\|?*` 替换为下划线；UTF-8 编码后超过 240 字节时截断为前 200 字符 + `...` + 末尾 10 字节。
- `build_target_file_path(save_dir, file_stem, extension) -> Path`：扩展名若不以 `.` 开头则补齐，再拼接到目标目录。
- `parse_booklist_html(page_content, base_url="https://1lib.sk") -> (booklist_title, books)`：使用 lxml 解析 `/html/head/title/text()` 得到默认 `"未命名书单"`；遍历 `//z-bookcard`，借助 `_get_text` 容错抓取 title/author，读 id/language/year/extension，并用 `download_url = f"{base_url}{download_path}"` 计算下载地址；title、author 或 book_id 任一缺失的卡片直接跳过。
- `find_local_library_match(book, local_files_index) -> Path | None`：三级命中策略——精确键 `(title, normalized_extension)` → `safe_filename(title)` fallback → 遍历 `__records__` 中同扩展名且 `stem_norm` 以标准化 title 前缀开头的记录，按 `(size, mtime)` 双关键字取最大者作为最佳匹配。
- `_get_text(element, xpath: str) -> str`：包装 `element.xpath(xpath)`，遇异常或空结果均返回空串。

**章节来源**
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)

### 下载入口、名称修复与队列控制端点
除了队列入队 `POST /api/zlib/download`、快照查询 `GET /api/zlib/downloads` 与清空完成项 `POST /api/zlib/downloads/clear` 外，当前 FastAPI 层额外暴露三个修改型端点：

| 端点 | 请求体 | 行为 |
| --- | --- | --- |
| `POST /api/zlib/downloads/stop` | `{ "id": 编号? }` | `id` 可选；未提供即停止全部运行或排队任务；提供时只停指定编号。参数转换失败返回 400。 |
| `POST /api/zlib/downloads/retry` | `{ "id": 编号? }` | `id` 可选；未提供重跑全部 `failed` 记录；提供时重试单个记录。仅允许 `failed` 状态，其它状态抛 `ZlibConfigError`。 |
| `POST /api/zlib/downloads/fix-names` | 无 | 调用 `DownloadManager.fix_names()`，把已完成条目修正为 `标题 (作者)` 形式并返回汇总统计。 |

`DownloadManager.enqueue(items, *, subdir="", domain="")` 现在支持两种入队形态：当元素是字典时取值规则为 `link = entry.get("link")`、`title = entry.get("filename_hint")`、`authors = entry.get("authors") or []`、`book_url = entry.get("book_ref")`；非字典元素会被降级为空的 title/authors/book_url。无论哪种分支，只要 `link` 为空就抛 `ZlibConfigError("下载入口不能为空")`。

入队时立即生成最终文件名：`name = book_filename(title, authors) if (title or authors) else ""`，并通过 `store.insert_download(db_path, name=..., link=..., domain=..., book_url=..., status="queued", created_at=_stamp())` 连同 `book_ref` 一并落库。`_spawn(record_id, link, name, subdir, domain)` 随即创建后台协程，任务结束时从 `_tasks` 中弹出自身。

`fix_names()` 的行为要点：

- 从 store 取出所有状态为 `done` 或 `reused` 且 `name_fixed != "ok"` 的行，作为本次检查集合，并初始化汇总 `{"checked": ..., "renamed": 0, "already": 0, "failed": 0, "skipped": 0}`；
- 若无候选行直接返回汇总，不会发起任何网络请求；
- 对每一行通过 `asyncio.gather(*[self._fix_one(row) for row in rows])` 并发驱动 `_fix_one`，再聚合 outcome 计数；
- 元信息查询本身复用 `_semaphore`，因此与真实下载共享同一并发门限。

`_fix_one(row)` 的状态机如下：

```mermaid
flowchart TD
    A["_fix_one 入口"] --> B{"path 存在且 book_url 含 '/book/' ?"}
    B -->|否| S["返回 'skipped'"]
    B -->|是| T["提取 /book/<token>/ 片段"]
    T --> U{"token 有效 ?"}
    U -->|否| S
    U -->|是| Q["acquire _semaphore"]
    Q --> C["await client.get_by_id(token)"]
    C --> D{"detail.name 是否为非空串?"}
    D -->|否| F["标记 failed + '元信息里没有标题'"]
    D -->|是| E["wanted = book_filename(title, authors)"]
    E --> G{"source.exists() ?"}
    G -->|否| F2["标记 failed + '本地文件已不在记录的路径'"]
    G -->|是| H{"source.stem == wanted ?"}
    H -->|是| OK["标记 ok，写入 name_fixed='ok'"]
    H -->|否| I{"target 是否已存在?"}
    I -->|是| F3["标记 failed + '目标文件名已存在'"]
    I -->|否| J["source.replace(target)"]
    J --> K{"成功 ?"}
    K -->|是| R["标记 renamed + 更新 name/path/name_fixed"]
    K -->|否| F4["捕获 OSError，标记 failed"]
```

**图表来源**
- [zlibrary_download_manager.py:202-265](file://zlibrary_download_manager.py#L202-L265)

`enqueue` 与 `fix_names` 的测试用例覆盖了以下关键断言：

- 传入 `{ "link": ..., "filename_hint": "活着", "authors": ["余华"], "book_ref": "https://z-library.sk/book/T1/x.html" }` 后，记录的 `name` 必须为 `活着 (余华)`，`book_url` 原样落库，且实际下载文件也以该名结尾；
- `fix_names` 对《植物知道地球的奥秘.epub》按接口返回的 name/authors 重命名为对应格式，并把 `name_fixed` 置为 `ok`；再次运行 `fix_names` 会返回 `checked == 0`，证明已经确认正确的行不再查询接口；
- 名称已经正确（如 `活着 (余华).epub`）的行走 `already` 分支，只写 `name_fixed='ok'` 不改名；
- 接口返回 5xx 时该行走 `failed` 并保留原始文件，下次点击 `fix_names` 可重新尝试；
- 没有 `book_url` 的记录直接返回 `skipped`，且不触发任何元信息查询；
- 目标文件名冲突与源文件不存在分别报告 `failed`，且不影响其它行；
- 状态为 `queued`/`downloading`/`failed` 的行都不参与本轮；
- 8 条候选行并发走完后 `meta_peak` 等于构建的 limit（2），说明 `_semaphore` 确实限制了元信息查询并发。

`stop` 与 `retry_record` 的基础语义保持原有设计：`stop(None)` 取消全部 `self._tasks`；`stop(record_id)` 要求 `record_id` 存在于 `_tasks`，否则抛 `ZlibConfigError(f"编号 {record_id} 已经不在下载队列里")`；`retry_record` 仅接受 `failed` 状态的记录，其它状态报“只有失败的记录可以重试”。两者的 URL 与 id 参数错误都经由 `web_api` 层的 `except (TypeError, ValueError)` 折叠为 400。

```mermaid
flowchart TD
    A["客户端 POST /api/zlib/downloads/stop<br/>payload = {'id': N?]"] --> B["web_api.zlib_downloads_stop"]
    B --> C["_download_manager(request)<br/>从 app.state 取出 DownloadManager"]
    C --> D{"payload.id 是否为整数?"}
    D -->|否| E["zlib_failure('id 需要是编号')<br/>HTTP 400"]
    D -->|是| F["manager.stop(None 或 int(id))"]
    F --> G{"record_id 是否在 _tasks ?"}
    G -->|否| H["raise ZlibConfigError<br/>'编号 ... 已经不在下载队列里'"]
    G -->|是| I["task.cancel() 逐个取消"]
    I --> J["asyncio.gather(return_exceptions=True)"]
    J --> K["返回 {'stopped', 'ids'}"]
    L["客户端 POST /api/zlib/downloads/retry"] --> M["web_api.zlib_downloads_retry"]
    M --> N["manager.retry_record(id) 或 retry_failed()"]
    N --> O{"状态 == 'failed' ?"}
    O -->|否| P["raise ZlibConfigError<br/>'只有失败的记录可以重试'"]
    O -->|是| Q["_drop_temp_file + 重置行 + _spawn"]
    Q --> R["返回 {'retried', 'ids'}"]
    S["客户端 POST /api/zlib/downloads/fix-names"] --> T["web_api.zlib_downloads_fix_names"]
    T --> U["manager.fix_names()<br/>gather(_fix_one 各行)"]
    U --> V["{checked, renamed, already, failed, skipped}"]
```

**图表来源**
- [web_api.py:560-590](file://web_api.py#L560-L590)
- [zlibrary_download_manager.py:120-265](file://zlibrary_download_manager.py#L120-L265)

**章节来源**
- [web_api.py:560-590](file://web_api.py#L560-L590)
- [zlibrary_download_manager.py:90-265](file://zlibrary_download_manager.py#L90-L265)
- [tests/test_zlibrary_download_manager.py:550-748](file://tests/test_zlibrary_download_manager.py#L550-L748)

## 架构总览
三者的数据流转围绕「输入 → 解析/归类 → 输出」展开，局部耦合通过 library_index 的文本规范化实现；而三类编排职责又通过 FastAPI 层聚合到统一的下载队列后端，并在入队和完成后两端增加最终命名与元信息查询能力。

```mermaid
flowchart TD
    A["本地书单 Markdown"] --> B["collect_local_ebooks.extract_book_names"]
    B --> C["local_ebooks_workflow.resolve_output_dir"]
    C --> D["输出目录 单本好书 / list_path.stem / clipboard_dir_name"]
    E["Z-Library HTML 书单"] --> F["zlibrary_booklist_workflow.parse_booklist_html"]
    F --> G["find_local_library_match 三级命中"]
    G --> H["本地书库 SQLite 索引"]
    I["磁盘扫描结果"] --> J["duplicate_finder_workflow.generate_index_name"]
    J --> K["select_preferred_file 过滤与选优"]
    K --> L["format_duplicate_report 报告"]
    L --> M["remove_duplicates_on_report.parse_checked_paths_from_report"]
    N["library_index.normalize_text / build_book_key"] -.-> G
    N -.-> B
    W["FastAPI web_api.py"] --> V["DownloadManager.enqueue/snapshot/clear"]
    V --> S["stop(record_id?)"]
    V --> T["retry_record(record_id) / retry_failed()"]
    V --> X["fix_names()"]
    X --> Y["_fix_one 并发闸 + _mark_name"]
```

**图表来源**
- [local_ebooks_workflow.py:1-58](file://local_ebooks_workflow.py#L1-L58)
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)
- [duplicate_finder_workflow.py:1-89](file://duplicate_finder_workflow.py#L1-L89)
- [library_index.py:1-40](file://library_index.py#L1-L40)
- [remove_duplicates_on_report.py:1-22](file://remove_duplicates_on_report.py#L1-L22)
- [web_api.py:560-590](file://web_api.py#L560-L590)
- [zlibrary_download_manager.py:90-265](file://zlibrary_download_manager.py#L90-L265)

## 详细组件分析

### local_ebooks_workflow 决策流程
`resolve_output_dir` 与 `classify_list_file` 构成本地书单落盘的核心决策层。前者根据清单规模与运行模式选择目录，后者在批量处理时决定某个清单是继续、跳过还是视为已有。

```mermaid
flowchart TD
    Start(["resolve_output_dir 入口"]) --> CheckCount{"book_names 数量 <= 1 ?"}
    CheckCount -->|是| SingleDir["返回 base_output_dir / '单本好书'"]
    CheckCount -->|否| CheckClip{"from_clipboard ?"}
    CheckClip -->|是| ClipName{"存在 clipboard_dir_name ?"}
    ClipName -->|否| RaiseErr["抛出 ValueError('剪贴板模式缺少目录名')"]
    ClipName -->|是| ClipDir["返回列表所在目录下的 clipboard_dir_name"]
    CheckClip -->|否| MultiDir["返回 base_output_dir / list_path.stem"]
    SingleDir --> End(["结束"])
    ClipDir --> End
    MultiDir --> End
    RaiseErr --> End
```

**图表来源**
- [local_ebooks_workflow.py:11-24](file://local_ebooks_workflow.py#L11-L24)

`classify_list_file` 的分类语义清晰且幂等：`processed_files` 使用完整路径字符串做精确命中优先判断，确保已跑过的清单不会被误判；`existing_dirs` 使用 `stem.lower()` 做忽略大小写的目录名匹配；二者都不命中才返回 `pending`。

**章节来源**
- [local_ebooks_workflow.py:11-58](file://local_ebooks_workflow.py#L11-L58)

### duplicate_finder_workflow 数据结构与报告协议
`FileInfoRecord` 是唯一的数据载体，配合过滤器形成可组合的选择管线。报告生成与解析构成稳定的外部契约，被删除脚本消费。

```mermaid
sequenceDiagram
    participant Finder as "find_duplicated_files"
    participant WF as "duplicate_finder_workflow"
    participant Report as "报告文件"
    participant Cleaner as "remove_duplicates_on_report"

    Finder->>WF: generate_index_name(path)
    WF-->>Finder: 合法文件名或MD5
    Finder->>WF: select_preferred_file(files, include, exclude, shortest)
    WF-->>Finder: 选定路径
    Finder->>WF: format_duplicate_report(root_dir, duplicates)
    WF-->>Report: "# 重复文件报告" 文本
    Cleaner->>Report: 读取报告
    Cleaner->>WF: parse_checked_paths_from_report(content)
    WF-->>Cleaner: 勾选路径列表
    Cleaner->>Cleaner: send2trash 逐个投递回收站
```

**图表来源**
- [duplicate_finder_workflow.py:1-89](file://duplicate_finder_workflow.py#L1-L89)
- [remove_duplicates_on_report.py:1-22](file://remove_duplicates_on_report.py#L1-L22)

`generate_index_name` 的超长回退逻辑保证了索引键始终可用：先做非法字符替换，仍超 100 字符则降级为 MD5，从而保证跨平台、跨语言环境下的稳定性。`select_preferred_file` 内部对 `files` 先做 copy，再进行原地覆盖赋值，因此多次调用不会污染外层列表。

**章节来源**
- [duplicate_finder_workflow.py:9-89](file://duplicate_finder_workflow.py#L9-L89)

### zlibrary_booklist_workflow 解析与匹配链
解析环节高度依赖外部 HTML 结构；匹配环节则通过三级策略应对命名差异。

```mermaid
flowchart TD
    HTML["HTML 页面内容"] --> Parse["parse_booklist_html"]
    Parse --> Title["xpath /html/head/title/text()"]
    Parse --> Cards["xpath //z-bookcard"]
    Cards --> Loop{"遍历卡片"}
    Loop --> Text["_get_text 抓取 title/author"]
    Text --> Fields["提取 id/language/year/extension/download"]
    Fields --> Filter{"title & author & book_id 齐全 ?"}
    Filter -->|否| Skip["跳过该卡片"]
    Filter -->|是| BuildURL["download_url = base_url + download"]
    BuildURL --> Append["追加到 books 列表"]
    Cards --> Return["返回 (booklist_title, books)"]
```

**图表来源**
- [zlibrary_booklist_workflow.py:20-58](file://zlibrary_booklist_workflow.py#L20-L58)

`find_local_library_match` 的三级命中策略逐级放宽约束，是解决「下载目录文件名与本地书库不一致」的关键设计：第一级精确键要求标题与扩展名完全一致；第二级用 `safe_filename` 去掉非法符号后再匹配；第三级回到 `__records__` 归一化记录，按标准化标题前缀筛选并按 `(size, mtime)` 双关键字取最优。该函数的关键前提是 `local_files_index` 中存在名为 `__records__` 的键且值为字典列表，否则遍历时访问字段将抛异常。

**章节来源**
- [zlibrary_booklist_workflow.py:20-86](file://zlibrary_booklist_workflow.py#L20-L86)

### 下载入口与新名称修复流程
下载入口入队不再只存 `filename_hint`，而是同步生成最终显示名并与 `book_ref` 一起落库：

```mermaid
flowchart LR
    FE["前端提交<br/>link + filename_hint + authors + book_ref"] --> API["POST /api/zlib/download"]
    API --> ENQ["DownloadManager.enqueue"]
    ENQ --> NAME["book_filename(title, authors)"]
    NAME --> DB["store.insert_download(name, link, domain, book_url)"]
    DB --> SPAWN["_spawn(record_id, link, hint, subdir, domain)"]
    SPAWN --> RUN["_run 下载 → store.update_download"]
    RUN --> FIX["POST /api/zlib/downloads/fix-names"]
    FIX --> GX["fix_names 并发 gather(_fix_one 每行)"]
    GX --> SEM["_fix_one 通过 _semaphore 获取元信息查询许可"]
    SEM --> OK["name_fixed='ok' 或 renamed"]
```

**图表来源**
- [zlibrary_download_manager.py:90-265](file://zlibrary_download_manager.py#L90-L265)

新增字段在 `enqueue` 中的落盘位置与含义如下：

| 请求字段 | 入队时去向 | 说明 |
| --- | --- | --- |
| `link` | `row.link` | 下载入口，可为绝对 URL 或 token，经 `resolve_download_target` 校验与展开。 |
| `filename_hint` | `title` 临时变量，最终由 `book_filename(title, authors)` 产 `row.name` | 原始显示提示，未必带作者后缀。 |
| `authors` | `entry.get("authors") or []`，传给 `book_filename` | 用于组装“标题 (作者)”的最终名。 |
| `book_ref` | `row.book_url` | 站点书籍页链接，由 `fix_names` 解析其中的 `/book/<token>/` 段落查元信息。 |

`_mark_name(record_id, state, error, name="")` 是名称状态机的持久化统一出口：总是写 `name_fixed` 与 `error`，仅在传入 `name` 时同时写 `name`。`_brief(exc)` 把 `exc.message` 或原始字符串截断到 `MAX_ERROR_LENGTH` 再入库，避免长堆栈撑大存储。

| `name_fixed` 取值 | 触发条件 | 是否变更文件 |
| --- | --- | --- |
| `skipped` | 无 `path` 或 `book_url` 不含 `/book/`，或 token 无效 | 否 |
| `already` | `source.stem == wanted` | 否，只写 `name_fixed` |
| `failed` | 元信息缺标题、本地文件缺失、目标已存在、`OSError` 重命名失败 | 否 |
| `renamed` | `source.replace(target)` 成功 | 是，同时更新 `path` 与 `name` |

`test_enqueue_formats_the_name_and_keeps_the_book_reference` 断言了最终 `name`、`book_url` 与下载文件名的一致性；`test_renames_to_title_with_author_and_remembers_it`、`test_already_correct_rows_are_marked_without_renaming`、`test_lookup_failure_is_retried_on_the_next_click`、`test_rows_without_a_book_reference_are_skipped`、`test_rename_refuses_to_overwrite_an_existing_file`、`test_missing_local_file_is_reported`、`test_unfinished_rows_are_not_considered`、`test_metadata_queries_share_the_download_gate` 共同覆盖上述八种状态分支与并发门限语义。

**章节来源**
- [zlibrary_download_manager.py:90-265](file://zlibrary_download_manager.py#L90-L265)
- [tests/test_zlibrary_download_manager.py:620-748](file://tests/test_zlibrary_download_manager.py#L620-L748)

### 下载队列控制：stop 与 retry 的行为边界
stop 与 retry 共享同一套参数校验、异常折叠与底层 `DownloadManager` 语义，差异集中在目标行数与前置状态校验上。

```mermaid
flowchart TD
    A["DownloadManager.stop(record_id?)"] --> B{"record_id is not None ?"}
    B -->|是| C{"record_id in self._tasks ?"}
    C -->|否| E["raise ZlibConfigError<br/>'编号 ... 已经不在下载队列里'"]
    C -->|是| D["target_ids += record_id"]
    B -->|否| D
    D --> F["对每个 target 调用 cancel()"]
    F --> G{targets 是否非空?}
    G -->|是| H["asyncio.gather(return_exceptions=True)"]
    G -->|否| I["静默返回 stopped=0"]
    H --> J["返回 {'stopped', 'ids'}"]

    K["DownloadManager.retry_record(record_id)"] --> L["fetch_downloads 找 id"]
    L --> M{"找到记录 ?"}
    M -->|否| N["raise ZlibConfigError<br/>'没有编号为 ... 的下载记录'"]
    M -->|是| O{"row.status == 'failed' ?"}
    O -->|否| P["raise ZlibConfigError<br/>'只有失败的记录可以重试'"]
    O -->|是| Q["_drop_temp_file + 重置为 queued + _spawn"]
    Q --> R["返回 {'retried': 1, 'ids': [record_id]}"]
```

**图表来源**
- [zlibrary_download_manager.py:120-200](file://zlibrary_download_manager.py#L120-L200)

被取消的下载任务并不会只取消事件循环层面的 coroutine，而是在 `_run` 的 `except asyncio.CancelledError` 分支中显式落盘：状态写为 `failed`、`bytes_done` 与 `bytes_total` 清零、`error` 记录 `已停止下载（不保留进度）`、写入 `finished_at`。这样无论上层是通过 `/api/zlib/downloads/stop` 中断、还是服务重启时 `mark_interrupted` 回填，失败态都是自洽且可被查询到的。对于未被删除的 `.part` 残留，`_drop_temp_file` 会按 `row["path"]` 或其 `safe_filename(name)` 重建路径后 `unlink(missing_ok=True)`，即使文件不存在也不会抛错。

`retry_record` 对 `failed` 状态做显式守卫，其它状态一律拒绝；`retry_failed` 拉取全部 `failed` 记录并逐一复用同样的 `_retry_row` 逻辑，因此在没有失败项时直接返回 `{"retried": 0, "ids": []}`。

**章节来源**
- [zlibrary_download_manager.py:120-200](file://zlibrary_download_manager.py#L120-L200)

## 依赖关系分析
三层 workflow 的耦合面集中在两个方向：横向复用 `library_index` 的文本规范化，纵向把报告写入标准文本协议供下游消费；下载队列控制层则通过 FastAPI 路由与 app state 把请求导入 `DownloadManager`。

```mermaid
graph LR
    LIB["library_index.py<br/>normalize_text / build_book_key"]
    LEW["local_ebooks_workflow.py"]
    ZBW["zlibrary_booklist_workflow.py"]
    DFM["duplicate_finder_workflow.py"]
    RDR["remove_duplicates_on_report.py"]
    API["web_api.py<br/>/downloads/stop · /downloads/retry · /downloads/fix-names"]
    DM["zlibrary_download_manager.py<br/>DownloadManager"]

    LIB --> LEW
    LIB --> ZBW
    RDR --> DFM
    API --> DM
```

**图表来源**
- [library_index.py:1-40](file://library_index.py#L1-L40)
- [local_ebooks_workflow.py:1-58](file://local_ebooks_workflow.py#L1-L58)
- [zlibrary_booklist_workflow.py:1-2](file://zlibrary_booklist_workflow.py#L1-L2)
- [duplicate_finder_workflow.py:1-89](file://duplicate_finder_workflow.py#L1-L89)
- [remove_duplicates_on_report.py:1-22](file://remove_duplicates_on_report.py#L1-L22)
- [web_api.py:560-590](file://web_api.py#L560-L590)
- [zlibrary_download_manager.py:90-265](file://zlibrary_download_manager.py#L90-L265)

- `library_index.normalize_text` 去除非 `\u4e00-\u9fff\w` 字符并转小写，`build_book_key` 把标准化后的标题与扩展名拼接为可索引键。`zlibrary_booklist_workflow.find_local_library_match` 复用了 `normalize_text` 进行前缀匹配，而 `local_ebooks_workflow` 本身通过测试间接依赖该库构建的索引。
- `remove_duplicates_on_report` 只依赖 `parse_checked_paths_from_report`，与 `format_duplicate_report` 保持隐式文本契约，任何格式变更都需要同步更新测试用例。
- 下载队列端的 stop、retry 与 fix-names 都由 `web_api.py` 通过 `_download_manager(request)` 拿到应用生命周期内的 `DownloadManager` 实例，再委托给对应方法；`ZlibConfigError` 通过 `zlib_failure` 统一映射到 `ZLIB_ERROR_STATUS["config_error"] = 400`。`enqueue` 在构造行时额外落盘 `name`（由 `book_filename(title, authors)` 生成）、`domain`、`book_url`。

**章节来源**
- [library_index.py:1-40](file://library_index.py#L1-L40)
- [remove_duplicates_on_report.py:1-22](file://remove_duplicates_on_report.py#L1-L22)
- [web_api.py:560-590](file://web_api.py#L560-L590)
- [zlibrary_download_manager.py:90-265](file://zlibrary_download_manager.py#L90-L265)

## 性能考量
- **正则与迭代开销**：`extract_previously_copied_books` 与 `classify_list_file` 均为线性扫描，时间复杂度 O(n)，数据量不大时可接受。
- **HTML 解析**：`parse_booklist_html` 使用 lxml 一次性构建 DOM 树，单次解析代价稳定；当书单极大时可考虑分页拉取后再分批解析。
- **索引键生成**：`generate_index_name` 每次都会 `path.resolve()` 并在超长时计算 MD5，高频调用场景建议缓存。
- **匹配回退**：`find_local_library_match` 的第三级遍历 `__records__` 是全表扫描，建议在记录较多时改用前缀索引或字典映射，避免二次匹配退化。
- **报告序列化**：`format_duplicate_report` 逐行拼接字符串，对数千条记录时应考虑流式写出而非内存拼装。
- **队列 stop 与 retry 的元操作**：`snapshot` 与 `retry_failed` 都会 `fetch_downloads(self.db_path)` 全表扫描一次，`retry_record` 使用 Python 侧的 `next` 线性查找，数据量大时有退化风险；`clear_finished` 走 store 层 SQL 条件删除，开销更集中。
- **配额缓存**：`_quota_exhausted` 每 `QUOTA_CACHE_SECONDS`（60 秒）才发一次网络请求获取限额，并用 `_spend_quota` 在本地递减计数，使大批次下载不会触发等额 profile 请求。
- **并发门限**：`_semaphore` 容量来自 `clamp_concurrency(limit)`，既限制真正并发的下载数，也决定 `limit` 字段在快照中的上限。
- **`fix_names` 的元信息查询**：虽然整体使用 `asyncio.gather` 并发调度 `_fix_one`，但每个 `_fix_one` 都需先 `acquire(self._semaphore)`，因此元信息查询的实际并发上限就是下载并发数，不会因为候选行数增多而放大接口压力。

## 故障排查指南

| 现象 | 可能原因 | 定位方式 |
| --- | --- | --- |
| 剪贴板模式抛出 `ValueError` | 调用了 `resolve_output_dir(..., from_clipboard=True)` 但未提供 `clipboard_dir_name` | 检查上层调用是否显式传入该参数 |
| 书单解析结果为空 | 目标站点 HTML 结构发生变化，`//z-bookcard` 或 slot 名称不再匹配 | 对比样例 HTML；确认 `parse_booklist_html` 的 XPath 与 slot 属性 |
| 本地匹配总是回退到 `__records__` | 首两级键不存在；或 `format` 未包含点号导致 `normalized_extension` 不一致 | 确认 `book["format"]` 取值；核对 `local_files_index` 的键是否带 `.` |
| 回落到 `__records__` 前提缺失 | `local_files_index` 不含 `__records__` 键 | 检查 `build_local_files_index` 是否成功填充该键 |
| 报告时间戳不可信或格式异常 | 未显式传 `generated_at` 时使用 `datetime.now()` | 生成报告时固定时间戳，便于重放 |
| 中文目录名导致索引键过长 | 目录名超长时被切分为 MD5，丢失可读性 | 缩短目录层级；或在上层做名字裁剪 |
| 文件名超长 | UTF-8 编码超过 240 字节 | `safe_filename` 已自动截断为 200+...+10；必要时在上层进一步限制长度 |
| `POST /api/zlib/downloads/stop` 返回 400 `id 需要是编号` | 请求体中 `id` 为空或无法 `int()` 转换 | 确认 payload 形如 `{"id": 123}` |
| `POST /api/zlib/downloads/retry` 返回 400 `id 需要是编号` | 同上，`id` 不是数字字符串 | 同上 |
| stop 报 `编号 X 已经不在下载队列里` | 指定编号的 task 已完成或尚未进入 `_tasks` | 先用 `GET /api/zlib/downloads` 查看实际 `running` 列表 |
| retry 报 `没有编号为 X 的下载记录` | `X` 不在数据库中 | 用 snapshots 的 `records[].id` 核对 |
| retry 报 `只有失败的记录可以重试` | 目标行状态不是 `failed` | 仅在 `failed` 记录上重试；整体重跑改用 `{}`（不传 `id`） |
| stop 后仍有 `.part` 残留 | 传输层文件已被其他进程占用或删除失败 | `_drop_temp_file` 以 `missing_ok=True` 兜底，可手动清理 |
| 停止的任务显示 `已停止下载（不保留进度）` | 属于预期行为：取消分支强制把字节计数清零 | 若需恢复进度需使用其它途径；如需重跑请对 failure 调用 retry |
| 入队后 `name` 不含作者 | 只传了 `filename_hint` 而未传 `authors`，或两者都为空 | 入队字典需同时填写 `filename_hint` 与 `authors` |
| `fix_names` 全部返回 `skipped` | 记录缺少 `path`，或 `book_url` 不含 `/book/` | 检查入队时是否保留了 `book_ref`，且站点链接仍为 `/book/<token>/` 形式 |
| `fix_names` 某行返回 `元信息里没有标题` | 接口返回的 detail 无 `name` 字段 | 核对 `FakeClient.details` 或直接观察 get_by_id 响应 |
| `fix_names` 返回 `目标文件名已存在` | 同名目标已被其它文件或另一条记录创建 | 先比对冲突文件所有者，再决定是否删除并重试 |
| `fix_names` 重复点击不再产生接口请求 | 上一轮已把 `name_fixed` 置为 `ok` 或 `failed` | 这是有意设计：已确认行跳过，失败行仍可重试 |

**章节来源**
- [local_ebooks_workflow.py:11-24](file://local_ebooks_workflow.py#L11-L24)
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)
- [duplicate_finder_workflow.py:44-89](file://duplicate_finder_workflow.py#L44-L89)
- [web_api.py:560-590](file://web_api.py#L560-L590)
- [zlibrary_download_manager.py:90-265](file://zlibrary_download_manager.py#L90-L265)
- [tests/test_zlibrary_download_manager.py:550-748](file://tests/test_zlibrary_download_manager.py#L550-L748)

## 结论
三个 workflow 以最小侵入的方式解耦了「目录决策—HTML 解析—报告产出」三条职责链：`local_ebooks_workflow` 用三段式规则统一落盘行为，`zlibrary_booklist_workflow` 用三级匹配消化现实世界中的文件名漂移，`duplicate_finder_workflow` 用稳定文本协议打通生成与删除两端。下载队列控制端点 `POST /api/zlib/downloads/stop`、`POST /api/zlib/downloads/retry` 与新增的 `POST /api/zlib/downloads/fix-names` 则通过 `web_api.py` 统一封装了 `DownloadManager.stop`、`retry_record`、`retry_failed`、`fix_names` 的行为，并把 `ZlibConfigError` 标准化为 400 响应，让取消、重试、未知编号/非失败记录等异常处于同一可见面。

本次更新的重点在于「最终命名」的两段式设计：入队阶段立刻用 `book_filename(title, authors)` 生成 `row.name` 并与 `book_ref` 一起落库，保证历史查询、快照与 UI 显示名自洽；完成后由 `fix_names` 通过 `/book/<token>/` 回查站点元信息修正显示名。`_fix_one` 的 `skipped / already / failed / renamed` 四态配合 `name_fixed` 字段，使得重试既安全又不重复查询成功的条目，同时通过共享 `_semaphore` 让元信息查询受控在并发门限之内。

对外部 HTML 结构的强耦合与 `__records__` 全表回退仍是当前主要风险点；同时队列端的线性查找（retry_record）与 report 的内存拼接在大对象下也需要缓存优化。建议通过快照夹具与自动化测试持续回归 HTML 解析、报告协议与名称修复状态机，并把 `__records__` 的匹配回退逐步升级为索引友好的结构，以进一步提升大规模书库下的查询与运维体验。