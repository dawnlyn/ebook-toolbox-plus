# 并发下载队列与任务管理器（DownloadManager）

<cite>
**本文引用的文件**
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
- [web_api.py](file://web_api.py)
- [zlibrary_transport.py](file://zlibrary_transport.py)
- [zlibrary_async.py](file://zlibrary_async.py)
- [zlibrary_async_const.py](file://zlibrary_async_const.py)
- [zlibrary_download_store.py](file://zlibrary_download_store.py)
- [frontend/src/DownloadsPage.tsx](file://frontend/src/DownloadsPage.tsx)
- [frontend/src/api.ts](file://frontend/src/api.ts)
- [frontend/src/useLocalDownloads.ts](file://frontend/src/useLocalDownloads.ts)
- [tests/test_zlibrary_download_manager.py](file://tests/test_zlibrary_download_manager.py)
- [tests/test_book_filename.py](file://tests/test_book_filename.py)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：入队契约、定时重试、重试端点与状态机说明](#附录入队契约定时重试重试端点与状态机说明)

## 简介

`zlibrary_download_manager.py` 是 Web 控制台下载入口的异步编排模块。提交请求只负责把条目持久化为 `queued` 记录并调度后台协程；真实下载、进度聚合、配额检查、失败重试、生命周期恢复以及基于历史记录的名称还原都交由该模块完成。其设计目标是把 HTTP 下载流程从 Web API 层完全剥离，使前端通过 SQLite 与内存快照就能看到稳定、可序列化的执行状态。

当前实现的关键行为如下：

- `DownloadManager.__init__` 的公开签名为 `(resolve_client, db_path=None, limit=5)`，不再包含 `threads` 参数或任何 per-task 连接扇出配置。
- 每个下载任务始终使用单连接顺序写入文件；底层传输以身份编码发起流式 GET，并通过 `on_progress(done, total)` 上报累积字节数。
- `DownloadManager._progress` 以 0.5 秒为窗口计算平均速率，对外暴露为 `snapshot()` 中的 `bytes_per_second` 字段。
- 分块 Range 下载已被撤回；传输层只保留 `fetch_binary(url, dest_path, timeout, on_progress)`，不再接收 `plan_ranges`、`response_url` 或线程数等参数。
- DiamWall 挑战解析位于 `CurlTransport.fetch_binary` 内部，发生在一次 GET 返回后；响应码非 200 时直接抛 `ParseFailed`。
- 并发上限由 `limit` 控制，可通过 `set_limit(value)` 调整新建信号量。
- 失败项支持批量 `retry_failed()` 与指定编号的 `retry_record(record_id)`。
- 支持无参或带编号的 `stop(record_id?)`，未命中的编号直接报错。
- 白名单域名与 `/dl/` 前缀校验仍由 `resolve_download_target` 提供。
- 基于实例变量缓存的 60 秒配额窗口，以及仅对非复用结果执行的本地扣减。
- `snapshot()` 合并数据库记录、内存进度与速度字段，并统计活跃任务数。
- 服务启动时标记上次中断的活跃记录，关闭时取消待处理任务并把对应记录写回失败状态。
- FastAPI 的 `lifespan` 把管理器注入到 `application.state.download_manager`。
- `local_matches(items, root=None)` 与静态方法 `local_stems(root=None)` 按「标题 (作者)」文件名规则扫描下载目录，返回键列表；不命中旧文件名的书籍不视为已本地下载。
- 名字解析改用正则尾缀匹配 `NAME_TAIL`，允许一层嵌套括号，把书名末尾已有括号内容优先当作作者；截断只对截断前的标题主体应用 64 字上限，不会叠出 `X (余华) (余华)`。
- **入队时一次性生成最终文件名**：`enqueue` 先用 `book_filename(hint, authors)` 计算出 `标题 (作者)` 形式的记录名，再通过 `_spawn` 的新签名把它作为 `final_name` 传给 `_run` 和 `download_book(..., final_name=...)`；下载环节直接使用这条成品名，不再二次截断。
- **前端新增“定时重试”能力**：`DownloadsPage.tsx` 用 `intervalText` / `autoRetry` 两个状态维护间隔秒数，点击“定时重试”后按正数（含浮点）间隔反复调用 `retry_failed()`，再次点击“停止定时重试”才关闭。
- **失败重试路径复用记录中已经生成的成品名**，因此长标题不会被重新截断成 `… (Ge… (Unknown))`，`John Langan & Paul Tremblay (ed)` 这类带一层嵌套括号的作者也能保持完整。
- 对应测试已同步到 `tests/test_zlibrary_download_manager.py` 与 `tests/test_book_filename.py`，覆盖长标题与重复入队命名。

本节为概念性概述，不涉及具体文件行引用。

## 项目结构

与下载队列相关的主要实现由三个层次组成：

| 层级 | 主要职责 | 相关文件 |
|---|---|---|
| Web API 层 | 接收下载请求、解析参数、返回 ID 列表与快照、停止任务、重试失败项、清理已完成记录、查询本地已下载 | [web_api.py](file://web_api.py) |
| 下载编排层 | 创建任务、限制并发、校验目标、更新进度、统计速率、管理生命周期、修复书名与扫描本地匹配 | [zlibrary_download_manager.py](file://zlibrary_download_manager.py) |
| Z-Library 客户端层 | 登录、额度查询、下载、站点已下载书目遍历、按 ID 获取图书元信息 | [zlibrary_async.py](file://zlibrary_async.py) |
| 常量协议层 | 域名、认证、搜索、下载、书目、EAPI 路径常量与通用异常 | [zlibrary_async_const.py](file://zlibrary_async_const.py) |
| 传输与服务器协议层 | 发起身份编码的 GET 流式下载，求解 503 DiamWall 挑战，错误态拒绝非页面内容，向上传递进度回调 | [zlibrary_transport.py](file://zlibrary_transport.py) |
| 存储层 | 维护 `downloads` 表、`name_fixed` 结果列以及 `book_id`/`title`/`authors` 三列的补全接口 | [zlibrary_download_store.py](file://zlibrary_download_store.py) |
| 前端页面层 | 调用后端下载接口，在下载页轮询显示进度、速度与操作列，并提供本地文件匹配能力与定时重试按钮 | [frontend/src/DownloadsPage.tsx](file://frontend/src/DownloadsPage.tsx)、[frontend/src/api.ts](file://frontend/src/api.ts)、[frontend/src/useLocalDownloads.ts](file://frontend/src/useLocalDownloads.ts) |

```mermaid
graph TB
    Browser["浏览器"] --> DownloadBar["DownloadBar<br/>提交入队请求"]
    DownloadsPage["DownloadsPage<br/>停止 / 重试 / 清除 / 刷新<br/>定时重试输入框"] --> Api["FastAPI"]
    BooklistPage["BooklistDetailPage / HomePage<br/>useLocalDownloads()"] --> LocalApi["POST /api/zlib/local-downloads"]
    DownloadBar --> ZlibDownload["/api/zlib/download"]
    DownloadsPage --> StopEndpoint["/api/zlib/downloads/stop"]
    DownloadsPage --> RetryEndpoint["/api/zlib/downloads/retry"]
    DownloadsPage --> ClearEndpoint["/api/zlib/downloads/clear"]
    DownloadsPage --> FixNameEndpoint["/api/zlib/downloads/fix-names"]
    DownloadsPage --> SnapshotEndpoint["/api/zlib/downloads"]
    ZlibDownload --> Manager["DownloadManager<br/>enqueue → _spawn → _run"]
    StopEndpoint --> ManagerStop["DownloadManager.stop(record_id?)"]
    RetryEndpoint --> ManagerRetry["DownloadManager.retry_failed / retry_record"]
    ClearEndpoint --> ManagerClear["DownloadManager.clear_finished"]
    FixNameEndpoint --> ManagerFix["DownloadManager.fix_names"]
    LocalApi --> ManagerLocal["DownloadManager.local_matches"]
    Manager --> Store["SQLite downloads 表"]
    Manager --> Semaphore["asyncio.Semaphore<br/>limit"]
    Manager --> Client["ZlibClient<br/>download_book / downloaded_books"]
    Client --> Transport["CurlTransport<br/>fetch_binary"]
    Client --> EapiPaths["EAPI_DOWNLOADED_PATH<br/>/eapi/user/book/downloaded"]
    Client --> Transport
    Transport --> Server["单次 GET /dl/{token}<br/>Range 分块已移除"]
```

当前对外可见入口集中在后端 API。前端已通过 `api.ts` 声明类型，并在 `DownloadsPage.tsx` 中提供刷新、停止、重试、修复文件名与清除五组按钮；`BooklistDetailPage`、`HomePage`、`BookDetailPage`、`HistoryPage` 则通过 `useLocalDownloads` 钩子调用 `checkLocalDownloads(items)`，最终发起到 `/api/zlib/local-downloads` 的请求。成功响应中的 `running`、`limit`、`records` 与 `download_dir` 由下载页面统一展示在工具栏下方。

站点书目回退的新数据源也走同一客户端通道：`DownloadManager.author_index()` 使用默认域下的 `ZlibClient` 调用 `downloaded_books(limit=200, max_pages=60, pause=0.4)`，而 `DownloadManager.download_history()` 与 `get_limits()` 等其他方法仍保持各自原有的签名与分页策略。

**小节来源**
- [web_api.py:1-73](file://web_api.py#L1-L73)
- [web_api.py:577-582](file://web_api.py#L577-L582)
- [web_api.py:614-617](file://web_api.py#L614-L617)
- [frontend/src/DownloadsPage.tsx:1-249](file://frontend/src/DownloadsPage.tsx#L1-L249)
- [frontend/src/useLocalDownloads.ts:1-19](file://frontend/src/useLocalDownloads.ts#L1-L19)
- [frontend/src/api.ts:182-187](file://frontend/src/api.ts#L182-L187)
- [zlibrary_async.py:333-353](file://zlibrary_async.py#L333-L353)

## 核心组件

### ZlibClient.downloaded_books：站点已下载书目枚举器

`downloaded_books(*, limit=200, max_pages=60, pause=0.4)` 是本轮引入的新页面方法，用于直接拉取用户在该站点的“已下载”列表。它是 `DownloadManager.author_index()` 的书目回退数据来源，也是以后扩展批量去重、元信息校验的公共入口。

其行为可以拆解为以下几步：

1. 先调用 `_require_profile()`，确保已经使用 `login()` 或 `login_from_env()` 完成认证。
2. 初始化空 `entries = []` 与 `page = 1`。
3. 在 `while page and page <= max_pages:` 循环内拼装 URL：
   ```python
   url = "%s%s?page=%d&limit=%d" % (self.mirror, EAPI_DOWNLOADED_PATH, page, int(limit))
   ```
4. 通过 `await self.transport.fetch(url)` 取得页面，再用 `page_html(response, url)` 包装后交给 `_json_object(page_html(...), "downloaded response")` 解析；JSON 解析失败会转为 `ParseFailed`。
5. 把 `document.get("books") or []` 中的全部条目追加到 `entries`。
6. 从 `document.get("pagination") or {}` 取出 `next` 字段，用 `int(... or 0)` 归一化成下一页编号。
7. 只要 `page` 为非零值就调用 `await asyncio.sleep(pause)`，再进入下一页；`pause` 默认 0.4 秒，单元测试可以把其替换成 `0.0`。
8. 当 `page` 变为 0 或者已超过 `max_pages` 时结束循环，返回累计的 `entries`。

文档字符串约定的每个条目都携带四个字段：

| 字段名 | 含义 |
|---|---|
| `title` | 站点侧返回的书名，可能带副标题或其他排版后缀。 |
| `author` | 逗号分隔的作者串，来自站点书目条目而不是记录自身的元信息。 |
| `extension` | 站点记录的电子书扩展名。 |
| `filesize` | 站点记录的文件大小，可用于后续比对本地文件大小是否一致。 |

返回值是扁平的 `list[dict]`，不做标题归一化，也不去重；因此同一本书若有多个版本、多个作者或多次重新上传，站点侧会出现多条记录。上游调用方应自行决定采用第一条还是全部参与消歧。

这一方法与旧的“每本书一个请求”的方案相比，关键收益是把几千本下载的解析压到几十个 `GET /eapi/user/book/downloaded` 请求。例如 `limit=200`、`max_pages=60` 的默认组合最多能覆盖约 12000 条站点记录；若账户实际只有 3000 本，最后一页会得到空的 `books` 或 `pagination.next=0`，循环会在下一轮退出。

需要注意的是，该方法并不承担 `fix_names()` 的作者消歧逻辑。`DownloadManager.author_index()` 把它拿到之后，再用 `title_key(normalize_title)` 做全角/半角、弯引号、常见分隔符的统一，并构建 `{归一化标题: {作者串: 原站点标题}}`。真正的归属判断随后由 `_author_from_index(index, name, stem)` 从 `name`、`stem` 以及去掉末尾 ` (...)` 后的前缀三次探测，必要时再做以 key 开头的近似前缀匹配。

```mermaid
flowchart TD
    Start(["downloaded_books(limit=200, max_pages=60, pause=0.4)"]) --> Auth["_require_profile()"]
    Auth --> Init["entries = [], page = 1"]
    Init --> LoopCheck{"page 非零 且 ≤ max_pages ?"}
    LoopCheck -->|否| Return["返回 entries"]
    LoopCheck -->|是| BuildUrl["拼接 mirror/EAPI_DOWNLOADED_PATH<br/>?page=N&limit=M"]
    BuildUrl --> Fetch["transport.fetch(url)"]
    Fetch --> Parse["_json_object(page_html(resp))"]
    Parse --> Extend["entries.extend(document['books'] or [])"]
    Extend --> NextPage["page = int(next or 0)"]
    NextPage --> ShouldPause{"page 是否为非零值?"}
    ShouldPause -->|是| Sleep["await asyncio.sleep(pause)"]
    ShouldPause -->|否| LoopCheck
    Sleep --> LoopCheck
```

**图表来源**
- [zlibrary_async.py:333-353](file://zlibrary_async.py#L333-L353)

#### EAPI_DOWNLOADED_PATH 常量位置

请求路径常量定义在 `zlibrary_async_const.py` 顶部，与 PROFILE 及 DOWNLOADS 常量并列：

```python
EAPI_PROFILE_PATH     = "/eapi/user/profile"
EAPI_DOWNLOADED_PATH  = "/eapi/user/book/downloaded"
```

它没有自己的数值边界保护或 URL 安全校验，只是纯字符串；`ZlibClient` 负责拼上 `mirror`，并由上层 `_require_profile()` 保证会话有效。调用方如果希望使用不同域，请传入新的 `ZlibClient(domain=...)`，不要把域名放入常量。

**小节来源**
- [zlibrary_async.py:333-353](file://zlibrary_async.py#L333-L353)
- [zlibrary_async_const.py:11-24](file://zlibrary_async_const.py#L11-L24)
- [zlibrary_download_manager.py:288-308](file://zlibrary_download_manager.py#L288-L308)
- [tests/test_zlibrary_async.py:392-406](file://tests/test_zlibrary_async.py#L392-L406)

### DownloadManager

`DownloadManager` 是一个基于异步信号量的并发任务管理器。它现在只显式维护下载并发上限、内存进度、待完成任务和配额缓存，不再保存 per-task 线程数。

| 字段 | 类型 | 含义 |
|---|---|---|
| `_resolve_client` | Callable[[str \| None], ZlibClient] | 根据域名单例获取 Zlib 客户端。 |
| `db_path` | `Path` | 下载的 SQLite 数据库路径。 |
| `limit` | `int` | 通过 `clamp_concurrency` 约束后的最大并发任务数。 |
| `_semaphore` | `asyncio.Semaphore` | 每次 `set_limit` 可能重建的新信号量。 |
| `_live` | `dict[int, dict]` | `record_id → {done, total, rate, mark_at, mark_done}`，仅在任务处于信号量内时保留。 |
| `_tasks` | `dict[int, asyncio.Task]` | `record_id → asyncio.Task`，追踪尚未完成的调度任务。 |
| `_quota` | `(timestamp, limits)` | 最近一次账户限额读取的带时间戳缓存。 |
| `_author_index_task` | `asyncio.Task \| None` | 本轮共享的站点书目拉取任务；第一次需要时才创建，之后复用。 |

关键方法及其当前语义如下：

- **初始化**：`__init__(resolve_client, db_path=None, limit=5)` 把 `db_path` 转换为 `Path`，随后用 `self.limit = clamp_concurrency(limit)` 约束并发度、创建 `asyncio.Semaphore(self.limit)`、初始化内存字典与配额缓存，最后调用 `mark_interrupted()` 恢复上一次残留的活跃记录。
- **`mark_interrupted()`**：查询仍处于活跃状态的记录，把它们改为 `failed`，错误消息为“服务停止时中断”，并写入完成时间。
- **`set_limit(value)`**：重新约束并发数量；如果新值等于当前 `limit`，不重建信号量。否则保存到 `self.limit`，并用新数值构造新的 `asyncio.Semaphore`；已进入原信号量的任务不受影响，只有后续等待者受新阈值限制。返回值是新的 `self.limit`。
- **`enqueue(items, *, subdir="", domain="")`**：逐个校验条目；字典项优先读 `link`、`filename_hint`、`authors`、`book_ref`、`book_id`、`title`。若条目不带作者，但带 `book_id` 或书链接，则先调用 `downloaded_by_id(domain)` 一次性查站点书目补齐。每项通过 `book_filename(hint, authors)` 计算出最终记录名 `name`，然后调用 `insert_download(status="queued")` 得到 `record_id`；下载阶段通过 `_spawn(record_id, link, name, subdir, domain)` 把这条**已命名的成品**传给运行器。全部完成后返回列表形式的 created IDs。
- **`_spawn(record_id, link, hint, subdir, domain)`**：通过 `asyncio.create_task(self._run(...))` 创建协程，登记进 `self._tasks`，再用 `add_done_callback` 自动从字典弹出自身。
- **`retry_failed()`**：查询所有 `status=failed` 的记录；为空时返回 `{retried: 0, ids: []}`，否则遍历 `_retry_row` 并把返回的行 id 聚合成 `[record_id, ...]`。
- **`retry_record(record_id)`**：查找给定编号；不存在报 `没有编号为 {record_id} 的下载记录`，状态不是 `failed` 报 `编号 {record_id} 当前是 <actual_status>，只有失败的记录可以重试`；命中后调用 `_retry_row`，最终返回 `{retried: 1, ids: [record_id]}`。
- **`_retry_row(row)`**：尝试按 `row.get("domain")` 取得客户端，成功时把 `client.download_dir` 作为临时文件基准，失败时 `base=None`；之后删除 `.part`、重置记录的 `path/bytes_done/bytes_total/error/finished_at`，并以原始 `link/name/domain` 重新入队。**这里用的是记录里已经成型的 `name`**，因此长标题和 `(...) (ed)` 形式的作者不会被重新截断。
- **`stop(record_id=None)`**：先判断指定编号是否在 `self._tasks` 中，不在则抛 `ZlibConfigError(f"编号 {record_id} 已经不在下载队列里")`；随后选出目标协程，对它们逐一 `cancel()`，若存在目标再 `await asyncio.gather(*targets, return_exceptions=True)`；返回 `{stopped: len(ids), ids}`。
- **`_drop_temp_file(row, base)`**：静态方法，先用 `row["path"]` 作为候选文件名；若 `path` 为空但 `name` 存在且 `base` 不为 `None`，则拼接 `<base>/<safe_filename(name)>`；最后在缺少文件时忽略 OSError。
- **`_run(record_id, link, hint, subdir, domain)`**：先把四元状态 `(done, total, rate, mark_at, mark_done)` 放入 `state`，再进入 `async with self._semaphore:`。进入后登记 `self._live[record_id]`，写出 `downloading`，解析客户端、下载目标与最终目录，执行配额检查，然后调用：

  ```python
  outcome = await client.download_book(
      target, dest_dir=directory, filename_hint=hint,
      on_progress=lambda done, total: self._progress(state, done, total),
  )
  ```

  成功分支按 `outcome.get("reused")` 决定 `reused` 或 `done`，非复用结果调用 `_spend_quota()`；失败分支捕获异常并记录 `failed` 及被截断至 `MAX_ERROR_LENGTH` 的错误信息。无论正常或异常，都在 `finally` 中弹出 `_live`。函数外层捕获 `asyncio.CancelledError`，清理 `_live`、写入 `status=failed`、`bytes_done=0`、`bytes_total=0`、`error="已停止下载（不保留进度）"` 并完成时间戳，然后重新抛出让上层看到取消原因。
- **`_progress(state, done, total)`**：静态方法。无条件覆盖 `state["done"]`；只在 `total` 为真时更新 `total`。以 `time.monotonic() - state["mark_at"]` 判断是否达到 `RATE_WINDOW_SECONDS`（0.5 秒），达到后才结算 `rate = round(max(0, done - mark_done) / elapsed, 1)`，并同时刷新 `mark_at` 与 `mark_done`。
- **`_quota_exhausted(client)`**：使用 `(now, cached)` 比较 `QUOTA_CACHE_SECONDS`（60.0 秒）；缓存有效时直接解释 `daily_remaining <= 0`。`get_limits()` 抛错时被视作未耗尽并返回 `False`。
- **`_spend_quota()`**：若缓存中不存在配额则静默返回；否则把本地 `daily_remaining` 减一，最小保持为 0。
- **`snapshot()`**：读取数据库中全部记录，对每条记录覆写 `bytes_done`、`bytes_total` 以及 `_live` 中存在的 `rate` 到 `bytes_per_second`；随后按 `store.ACTIVE_STATUSES` 统计 `running`；最终返回 `records`、`running`、`limit`、`download_dir`。
- **`_download_dir()`**：解析默认客户端并返回 `posix_path(client.download_dir)`；解析失败时返回空字符串。
- **`clear_finished(scope="")`**：`scope='completed'` 走 `store.clear_completed_downloads`，其余情况走 `store.clear_finished_downloads`；返回 `{"removed": N, "running": len(self._live)}`。
- **`wait_all()`**：只要 `self._tasks` 非空就 `gather` 一次剩余任务，用于测试和服务关闭。
- **`shutdown()`**：先收集 `self._tasks.values()`，再依次 `cancel()` 这些任务，最后 `gather` 等待各自记录取消结果；每个 `_run` 内部会把自己对应的记录写回 `failed`，因此无需外部再次改库。
- **`local_matches(items, root=None) -> list[str]`**：按「标题 (作者)」规则计算每个条目的期望 stem；调用 `local_stems(root)` 收集磁盘上所有文件的 stem 集合，返回匹配到的条目 `key` 列表。空 key 或缺少 title 的条目直接跳过；没有任意匹配时返回空列表。
- **`local_stems(root=None) -> set[str]`**：静态方法。root 为空时使用 `ZlibClient.resolve_download_dir(None)` 获得默认目录；目录不存在则返回空集；否则递归收集目录下所有文件的 `stem`。
- **`fix_names() -> dict`**：筛选状态为 `done` 或 `reused`、且 `name_fixed != 'ok'` 的记录，按完整路径分组后并行处理每组。输出 `{checked, renamed, already, failed, skipped, unknown}`，其中 `unknown` 取代了旧实现的 `ambiguous` 与 `unmatched`。
- **`author_index() -> dict \| None`**：通过默认域的 `client.downloaded_books()` 构建 `{归一化标题: [站点条目, …]}`，出错或整轮拉取失败时返回 `None`。这是本轮新增的方法引用，不再直接访问旧版 `client.downloaded` 列表。
- **`_candidates_for(index, name, stem)`**：下载历史里标题对得上的条目，按 `href` / `id` 去重；支持精确 key 与前缀查找，对记录名中的作者括号尾缀与 DEDUP_TAIL 去重序号都做试探性剥离。
- **`_distinct_authors(entries) -> int`**：计数候选里出现的不同第一位作者数量，小于等于 1 才视为确定归属。
- **`_resolve_candidate(candidates, source)`**：作者本身唯一则直接命中；否则先比 filesize + extension，再回退到 `_file_digest` 的 md5 对比，仍无法区分则整体返回 `None`。
- **`_index() -> Future`**：惰性缓存 `author_index()` 的结果；同一轮多次调用只真正请求一次站点书目，失败结果也复用。
- **`_fix_group(rows) -> str`**：对一组同名路径执行判定。`path` 为空或文件不存在直接记 `skipped`；优先通过 `_metadata_name` 利用 `book_url` 取回权威名称，失败回退到站点书目索引；找不到唯一一本时按 `source.stem`（去掉自身加的去重序号）以空作者列表走 `book_filename`，生成 `标题 (Unknown)` 并留未标记；同文件重命名一次即可，其他指向该文件的记录同步更新。
- **`_metadata_name(row, source) -> str`**：从 `row['book_url']` 中提取 book token，通过 `client.get_by_id(token)` 取得 `name` 与 `authors`，组合成 `标题 (作者)`；取不到元信息时静默返回空字符串，让上层回退到站点书目。
- **`_apply_name(rows, source, wanted, state, error, book_url='') -> str`**：对 placeholder 名称返回 `unknown`，对正常目标名返回 `already` / `renamed`；目标名被占用时改调用 `_free_name`，在扩展名前追加递增序号，每个书名各自从 1 数起。
- **`_free_name(source, wanted) -> Path`**：`wanted` 没被占用就用它，占着则依次试 `wanted_1`、`wanted_2`……直到空位；计数只跟着书名走。
- **`_mark_rows(rows, state, error, name='', path='', book_url='') -> void`**：把同一判定同时写入本组所有行的 `name_fixed`、`error`，并附带更新的 `name`、`path` 与 `book_url`。

#### 类视图

```mermaid
classDiagram
    class DownloadManager {
        -_resolve_client
        -db_path
        -limit : int
        -_semaphore
        -_live : dict~int, dict~
        -_tasks : dict~int, Task~
        -_quota : (timestamp, limits)
        -_author_index_task : Task?
        +__init__(resolve_client, db_path=None, limit=5)
        +mark_interrupted() int
        +set_limit(value) int
        +enqueue(items, subdir, domain) list~int~
        +_spawn(record_id, link, hint, subdir, domain) void
        +retry_failed() dict
        +retry_record(record_id) dict
        +_retry_row(row) int
        +stop(record_id) dict
        +_drop_temp_file(row, base) void
        +_run(record_id, link, hint, subdir, domain) coroutine
        +_progress(state, done, total) void
        +_quota_exhausted(client) bool
        +_spend_quota() void
        +local_matches(items, root) list~str~
        +local_stems(root) set~str~
        +fix_names() dict
        +author_index() dict?
        +_candidates_for(index, name, stem) list
        +_distinct_authors(entries) int
        +_resolve_candidate(candidates, source) dict?
        +_index() Future
        +_fix_group(rows) str
        +_metadata_name(row, source) str
        +_apply_name(rows, source, wanted, state, error, book_url) str
        +_free_name(source, wanted) Path
        +_mark_rows(rows, state, error, name, path, book_url) void
        +snapshot() dict
        +_download_dir() str
        +clear_finished(scope) dict
        +wait_all() coroutine
        +shutdown() coroutine
    }

    class ZlibClient {
        +login(email, password)
        +get_by_id(book_id)
        +get_limits()
        +downloaded_books(limit, max_pages, pause)
        +download_book(link, dest_dir, filename_hint, authors)
    }

    DownloadManager --> ZlibClient : "author_index / download_book / get_by_id"
```

**图表来源**
- [zlibrary_download_manager.py:59-200](file://zlibrary_download_manager.py#L59-L200)
- [zlibrary_download_manager.py:224-380](file://zlibrary_download_manager.py#L224-L380)
- [zlibrary_async.py:205-353](file://zlibrary_async.py#L205-L353)

**小节来源**
- [zlibrary_download_manager.py:59-200](file://zlibrary_download_manager.py#L59-L200)
- [zlibrary_download_manager.py:224-380](file://zlibrary_download_manager.py#L224-L380)
- [zlibrary_download_manager.py:288-380](file://zlibrary_download_manager.py#L288-L380)

### 入队元信息采集与一次性命名

本节是本次文档更新的核心部分。

`enqueue()` 的字典分支现在会依次提取 `link`、`filename_hint`、`authors`、`book_ref`、`book_id`、`title`。若条目本身不含作者，但带 `book_id` 或书链接，则在本批处理开始前调用 `downloaded_by_id(domain)` 一次性拉取站点书目，再用 `book_id` 或书 token 回填作者、标题、提示名与 `book_ref`。这个“先补齐、再命名”的顺序保证了 `book_filename(hint, authors)` 始终拿到完整作者后再拼出记录名。

| 源字段 | 提取方式 | 落库列 | 取值约定 |
|---|---|---|---|
| `entry["book_id"]` | `str(entry.get("book_id") or "").strip()` | `downloads.book_id` | 站点的数字书号；未提供时为 `""` |
| `entry["title"]` | `str(entry.get("title") or "").strip()`，缺省回退到 `filename_hint` | `downloads.title` | 完整原始标题，不参与 `book_filename` 的 64 字截断 |
| `entry["authors"]` | `all_authors(entry.get("authors") or [])`，或由站点书目补齐 | `downloads.authors` | JSON 序列化后的作者串；普通字符串项时为 `"[]"` |

三者均通过 `insert_download` 的 `**fields` 机制写入。`store.insert_download` 依据 `_COLUMNS` 的顺序映射占位参数，并对未出现键使用 `_DEFAULTS` 再回退 `""`。`_DEFAULTS` 只定义了 `bytes_done` 与 `bytes_total` 两个数字默认值；对 `book_id`、`title`、`authors` 而言，缺失键最终落到空字符串，不会触发 sqlite 层的 NOT NULL 检查。

最关键的变化在于**命名时机与参数传递路径**：

1. `enqueue` 先计算 `name = book_filename(hint, authors)`，得到最终的 `标题 (作者)`。
2. `insert_download` 把这个 `name` 写入 `downloads.name`。
3. `_spawn(record_id, link, name, subdir, domain)` 把这条成品名传给 `._run`，再由下载器以 `final_name=...` 的形式传给 `download_book(..., final_name=...)`。
4. 下载客户端发现 `final_name` 非空后，直接用 `strip_forbidden(final_name)` 作为 stem，不再重算书名，也不再对标题主体做第二次 `shorten_title`。

由于整个命名发生在入队时刻，下载环节的行为变成了“按记录名落盘”。这解决了两类问题：长标题不会再被 `… (Ge… (Unknown))` 重复截断；失败重试也不会因为重新执行命名逻辑而丢失作者括号，`John Langan & Paul Tremblay (ed)` 可以原样复用。

普通字符串形式的 entry 仍然走裸链接分支，此时 `hint`、`authors`、`book_url`、`book_id`、`title` 全为空，记录名同样为空，实际产物由客户端回退为 `book (Unknown)` 风格的 stem。

#### 旧库自动补齐

`DOWNLOADS_COLS`、`COLNAMES`、`CREATE TABLE` 语句与 `_ADDED_COLUMNS` 共同定义了三列的存在性与默认值：

```python
_ADDED_COLUMNS = (
    ("book_url", "TEXT NOT NULL DEFAULT ''"),
    ("name_fixed", "TEXT NOT NULL DEFAULT ''"),
    ("book_id", "TEXT NOT NULL DEFAULT ''"),
    ("title", "TEXT NOT NULL DEFAULT ''"),
    ("authors", "TEXT NOT NULL DEFAULT ''"),
)
```

`_connect` 在执行 `PRAGMA table_info(downloads)` 后逐列比对；任一列缺失就会发出 `ALTER TABLE ... ADD COLUMN`。因此**任何版本的历史库都会在一次 `_connect` 调用中被补齐**，不需要独立的迁移脚本。新增的三列使用 `NOT NULL DEFAULT ''`，所以既不会改写既有行，也不会阻止插入。

`SCHEMA` 字面量本身仍然只包含旧版固定列；`book_id`、`title`、`authors` 属于“运行期补齐”的增量列。这一点意味着：

1. 直接用该 SQL 文本重建一张同名表会丢失这三列，需要重新运行一遍 `_connect` 或手动补建。
2. 直接读取 `SCHEMA` 字符串无法反映最新表结构，应以 PRAGMA 或 `_COLUMNS` 为准。
3. 老版客户端导出的 `downloads.sqlite3` 只要被 `_connect` 打开过一次，就能立即被新代码读写这三列。

测试 `test_old_database_grows_the_missing_columns` 明确验证了这一行为：先手写只含基础列的 LEGACY_TABLE，再插入一条带 `book_id`/`title`/`authors` 的记录，断言三个新列的值分别为 `25019004`、`标题`、`["甲","乙"]`，并且 `book_url` 与 `name_fixed` 补齐为空字符串；最后通过 PRAGMA 确认五个新列已全部出现在表上。

#### 去重辅助列的使用位置

`_distinct_authors(entries)` 原本对候选站点条目计算第一位作者的不同值数量；本轮把判别依据从站点返回的 `author` 统一收口为 `entries[].author` 语义，其本质仍然是**“同一个候选列表中出现了几位不同的第一位作者”**，长度 ≤ 1 时认为归属确定。`_distinct_authors` 本身是一个纯计数方法，不再自行读取 `downloads` 表的作者列——作者列的作用体现在 `enqueue` 侧，使得将来可以从历史行重建作者的候选集合。

| 位置 | 读取方式 | 用途 |
|---|---|---|
| `enqueue` 循环 | `all_authors(entry.get("authors") or [])` | 存入 `downloads.authors` 的 JSON 文本 |
| `enqueue` 循环 | `_needs_author(e)` 决定是否提前调用 `downloaded_by_id` | 避免对每条书单独拉取书目 |
| `insert_download` | `_COLUMNS` 与 `**fields` | 映射到第三方的 `book_id`、`title`、`authors` 三列 |
| 旧库初始化 | `_ADDED_COLUMNS` | 对存量表补齐三列，缺失则存 `""` |
| `_distinct_authors` | `first_listed_author(entry["author"])` | 站点候选列表消歧；返回值 ≤ 1 算唯一 |

```mermaid
flowchart TD
    Entry(["enqueue item"]) --> IsDict{"entry 是 dict ?"}
    IsDict -->|是| ReadLink["link = strip(entry['link'])"]
    ReadLink --> ReadHint["hint = strip(entry['filename_hint'])"]
    ReadHint --> NeedAuthor{"需要作者？"}
    NeedAuthor -->|是| LoadIndex["downloaded_by_id(domain)<br/>按 book_id / book_token 回填"]
    NeedAuthor -->|否| AuthorsSet["authors = all_authors(...)"]
    LoadIndex --> AuthorsSet
    AuthorsSet --> NameCalc["name = book_filename(hint, authors)"]
    NameCalc --> Insert["insert_download(name,<br/>book_id,title,authors,'queued')"]
    Insert --> Spawn["_spawn(record_id, link, name, subdir, domain)"]
    IsDict -->|否| Bare["bare link，三列为空"]
    Bare --> NameCalc
    Insert --> OldDb["_connect(db_path)"]
    OldDb --> Pragma["PRAGMA table_info"]
    Pragma --> Missing{"book_id/title/authors 存在?"}
    Missing -->|否| Alter["ALTER TABLE ADD COLUMN<br/>TEXT NOT NULL DEFAULT ''"]
    Missing -->|是| Ready["三列就绪"]
    Alter --> Commit["conn.commit()"]
    Commit --> Ready
```

**图表来源**
- [zlibrary_download_manager.py:157-217](file://zlibrary_download_manager.py#L157-L217)
- [zlibrary_download_store.py:14-74](file://zlibrary_download_store.py#L14-L74)

**小节来源**
- [zlibrary_download_manager.py:157-217](file://zlibrary_download_manager.py#L157-L217)
- [zlibrary_download_store.py:14-74](file://zlibrary_download_store.py#L14-L74)
- [tests/test_zlibrary_download_manager.py:291-346](file://tests/test_zlibrary_download_manager.py#L291-L346)

### download_book 与 Connection 规模变化

本次最重要的语义变化发生在 `_run` 中。原来的调用形式：

```python
outcome = await client.download_book(
    target, dest_dir=directory, filename_hint=hint,
    on_progress=lambda done, total: self._progress(state, done, total),
    threads=self.threads,
)
```

已被替换为不含 `threads` 参数的版本。`DownloadManager.__init__` 也不再接受 `threads`，公共签名简化为 `(resolve_client, db_path=None, limit=5)`。这带来三个直接影响：

1. 每任务的 Range 扇出已被撤回，`self.threads`、`set_threads` 以及与线程数相关的文档描述都不应再出现在本模块的行为说明中。
2. `DownloadManager.limit` 现在是唯一的实时连接数量控制器；`limit=5` 代表最多五个同时进行的下载任务，每个任务占用一条底层 TCP 连接。
3. `env_config.DOWNLOAD_THREADS_DEFAULT`、`clamp_threads` 等符号虽然仍存在于环境中，但与本管理器当前的下载方式无关；生产代码不会再把 `download_threads` 传给 `DownloadManager`。

测试侧也同步变更：`build_manager(root, client, limit=5)` 构造器只传 `limit`，`test_concurrency_gate_is_respected`、`test_limit_change_applies_to_new_tasks`、`test_limit_is_clamped` 等都只验证 `AsyncTaskSemaphore(limit)` 的效果。此前断言 `FakeClient.download_book(...)` 第二条参数为 `threads=...` 的部分不再适用。

```mermaid
flowchart TD
    Env(["应用启动"]) --> Lifespan["lifespan 创建 DownloadManager"]
    Lifespan --> Params["构造参数: resolve_client,<br/>db_path=None, limit=load_zlibrary_env()['download_concurrency']"]
    Params --> Gate["Semaphore(self.limit)"]
    Gate --> Enqueue["enqueue(items)"]
    Enqueue --> Run["_run 取得信号量槽位"]
    Run --> Call["client.download_book(target,<br/>dest_dir, filename_hint, on_progress)"]
    Call --> SingleConn["单连接顺序 GET<br/>不带 threads / plan_ranges"]
    SingleConn --> OnProgress["on_progress(done, total)<br/>_progress(window=0.5s)"]
    OnProgress --> Done["写入 downloaded 结果"]
```

**图表来源**
- [zlibrary_download_manager.py:59-105](file://zlibrary_download_manager.py#L59-L105)
- [zlibrary_download_manager.py:221-300](file://zlibrary_download_manager.py#L221-L300)
- [web_api.py:32-41](file://web_api.py#L32-L41)
- [tests/test_zlibrary_download_manager.py:44-60](file://tests/test_zlibrary_download_manager.py#L44-L60)

**小节来源**
- [zlibrary_download_manager.py:59-105](file://zlibrary_download_manager.py#L59-L105)
- [zlibrary_download_manager.py:221-300](file://zlibrary_download_manager.py#L221-L300)
- [tests/test_zlibrary_download_manager.py:44-60](file://tests/test_zlibrary_download_manager.py#L44-L60)

### 名字解析：NAME_TAIL 与 64 字截断边界

`zlibrary_async_const.py` 现在使用新的 `NAME_TAIL` 正则表达名字末尾的作者括号：

```python
NAME_TAIL = re.compile(r"\s*\(((?:[^()]|\([^()]*\))*)\)$")
```

它与旧写法的主要区别有两点：

1. **不再接受多层嵌套**。`(?:[^()]|\([^()]*\))*` 允许外层括号内容中包含恰好一层括号，因此像 `Creatures Thirty Years of Monsters (John Langan & Paul Tremblay (ed))` 能够被完整识别为尾部作者。
2. **匹配的是最后一处完整的括号尾缀**，而不仅仅是第一个左括号之后的内容；这对书名本身就带着作者括号（如丛书名、系列名）的词条尤其重要。

`book_filename(title, authors)` 据此改为以下流程：

1. `raw = strip_forbidden(title)`，只清非法字符，不做截断。
2. `match = NAME_TAIL.search(raw)`。
3. 若匹配成功且 `match.group(1).strip()` 作为作者与 `first_author(authors)` 相等，则说明站点标题已经自带作者；此时 `base = raw[: match.start()]` 剥离尾部，`author` 使用该回显值。
4. 否则 `base = raw`，`author = first_author(authors) or tail`；`tail` 是尾括号内的文字，若无作者则由 `UNKNOWN_AUTHOR` 兜底。
5. `stem = shorten_title(base) or FALLBACK_STEM`，即**只对截断前的标题主体**应用 64 字上限。
6. 返回 `"%s (%s)" % (stem, author or UNKNOWN_AUTHOR)`。

由此产生四条稳定约束：

- 长书名会被切成 64 个可见字符，最后一个字符通常是 `…`，但作者不会被一起截断。
- 形如 `Mysterious Creatures A Guide to Cryptozoology, 2 Volume Set (George M. Eberhart)` 的长书名即使超过 64 字，`NAME_TAIL` 匹配到的仍是完整的作者尾部，`base` 被正确切分为标题部分；若它最终恰好等于输入，说明输入已是合法的 `标题 (作者)`。
- 作者本身带有括号的情况（`John Langan & Paul Tremblay (ed)`）不会被 `longer titles are cut with an ellipsis inside the limit` 或重复格式化拆散。
- 同一位作者不会因为两次调用而出现 `X (余华) (余华)`：`author == tail` 时直接沿用标题主体，`book_filename('活着 (余华)', ['余华'])` 返回 `活着 (余华)`；不同作者则会追加为 `活着 (余华) (牛大春)`。

`tests/test_book_filename.py` 新增了三组用例，覆盖了 64 字截断位置、`... (余华)` 不被改成 `Unknown`，以及 `John Langan & Paul Tremblay (ed)` 的双重嵌套场景。测试 `LongTitleTest.test_long_title_still_lands_with_the_author_intact` 与 `RetryNamesAreStable.test_retry_uses_the_finished_name_from_the_record` 则把这条命名契约扩展到下载器的落盘与重试路径。

```mermaid
flowchart TD
    Input(["book_filename(title, authors)"]) --> Strip["strip_forbidden(title)"]
    Strip --> Tail["NAME_TAIL.search(raw)"]
    Tail --> MatchFound{"找到尾括号?"}
    MatchFound -->|否| AuthorFallback["author = first_author(authors) or Unknown"]
    AuthorFallback --> ShortenBase["stem = shorten_title(raw)"]
    MatchFound -->|是| CheckSame{"match.group(1) 等于第一位作者?"}
    CheckSame -->|是| BaseStripped["base = raw 中尾括号之前的部分"]
    BaseStripped --> ShortenBase
    CheckSame -->|否| UseRaw["base = raw<br/>author 用首位作者或 tail"]
    UseRaw --> ShortenBase
    ShortenBase --> Result["return f'{stem} ({author or Unknown})'"]
```

**图表来源**
- [zlibrary_async_const.py:118-137](file://zlibrary_async_const.py#L118-L137)

**小节来源**
- [zlibrary_async_const.py:118-137](file://zlibrary_async_const.py#L118-L137)
- [tests/test_book_filename.py:33-113](file://tests/test_book_filename.py#L33-L113)
- [tests/test_zlibrary_download_manager.py:327-346](file://tests/test_zlibrary_download_manager.py#L327-L346)

### fetch_binary：单连接、Identity 头与错误语义

`CurlTransport.fetch_binary` 是当前唯一承担二进制文件的实现。它的工作边界如下：

1. `IDENTITY_HEADERS = {"Accept-Encoding": "identity"}` 在整个传输类顶部定义，供流式 GET 携带。
2. 循环最多执行两次：第一次 `GET` 时使用 identity 头并打开 `stream=True`。
3. 若首次响应状态位于 `WAF_RETRY_STATUSES`（HTTP 503），调用 `_solve_challenge(session, host, await _read_text(got))` 求解挑战；成功后继续下一次请求。
4. 两次请求仍没有可用响应时抛出 `ParseFailed("DiamWall 挑战后仍无法下载: %s", http_status=503)`。
5. 对可用响应做严格校验：非 200 立即关闭响应并抛 `ParseFailed(f"下载失败 HTTP {status}: %s", http_status=status)`。
6. 使用 `content_disposition_filename(headers)` 推导真实扩展名，缺失时用 `extension_for_content_type` 推断。
7. 以 `CHUNK_SIZE = 1 << 16` 遍历 `response.aiter_content()`，把所有片段顺序写入 `dest.name.part`。
8. 第一个 chunk 会额外触发一次 `on_progress(written, total)`，后续每个 chunk 同样上报累计 `written` 与总长度 `total`。
9. 任意 `BaseException` 都会删除临时文件再向上抛出；`finally` 确保关闭响应。
10. 成功后用 `temp.replace(dest)` 原子落盘，并返回含 `path`、`bytes`、`total`、`content_type`、`suggested_filename`、`transport="curl"` 的结果。

**身份编码对服务端缓存友好**：

- `Accept-Encoding: identity` 明确告诉中间层不要压缩这个响应体。
- CDN 与代理通常不把身份请求与压缩请求混为不同的缓存键，所以同一令牌的后续读取更容易命中共享边缘缓存。
- 由于不再发出 `Range: bytes=` 请求，也不解析响应中的 `Content-Range`，服务端只需按完整对象交付即可。
- 文件大小应优先以 `Content-Length` 推断；若头部缺失则 `total=0`，此时客户端只能以最后一次 `on_progress(total)` 提供的值作为估计总量，而不能反推出权威大小。

这与 W018 Hash 章节中“当服务端不提供 Content-Range 时，Content-Length 是可靠参考”的既有说明保持一致，只是现在的实现路径更加单一——不再需要 Range 头或分段解析逻辑。

```mermaid
flowchart TD
    Start(["fetch_binary(url, dest)"]) --> Ensure["建立会话"]
    Ensure --> Get1["GET(IDENTITY_HEADERS, stream=True)"]
    Get1 --> Challenge{"status in WAF_RETRY_STATUSES ?"}
    Challenge -->|是| Solve["_solve_challenge(session, host, text)"]
    Solve --> Get2["重新 GET"]
    Get2 --> CheckStatus{"status == 200 ?"}
    Challenge -->|否| CheckStatus
    CheckStatus -->|否| CloseAndFail["关闭响应<br/>抛出 ParseFailed(HTTP)"]
    CheckStatus -->|是| Prepare["推导文件名后缀<br/>total = Content-Length"]
    Prepare --> OpenTemp["写入 temp = dest.name.part"]
    OpenTemp --> FirstChunk["读取首块并 on_progress(written, total)"]
    FirstChunk --> StreamBody["循环 aiter_content<br/>追加写入并持续 on_progress"]
    StreamBody --> Success["temp.replace(dest)"]
    Success --> Result["返回 {path, bytes, total,<br/>content_type, suggested_filename, transport='curl'}"]
```

**图表来源**
- [zlibrary_transport.py:38-106](file://zlibrary_transport.py#L38-L106)
- [zlibrary_transport.py:160-272](file://zlibrary_transport.py#L160-L272)

**小节来源**
- [zlibrary_transport.py:30-46](file://zlibrary_transport.py#L30-L46)
- [zlibrary_transport.py:160-272](file://zlibrary_transport.py#L160-L272)

### resolve_download_target：域名白名单与下载前缀校验

`resolve_download_target` 承担入口合法性校验。其行为边界值得特别注意。

| 输入场景 | 处理规则 | 异常情况 |
|---|---|---|
| 空字符串 | 直接拒绝 | 抛出配置错误，提示缺少下载入口 |
| 完整 URL，含协议 | 提取主机名并加入域名白名单 | 不在白名单内时报错 |
| 完整 URL，不在允许的下载前缀下 | 被拒绝 | 报错只允许 `/dl/` 形式 |
| 纯相对 token，以 `/` 开头 | 去除首个斜杠 | 不含路径分隔符时拼接镜像地址 |
| 纯相对 token，以 `dl/` 开头 | 去除前缀后再拼接 | 其余判断同上 |
| 其他非完整 URL | 若包含路径分隔符或 `..` 引用 | 提示下载 token 不能包含路径分隔符 |
| 合法 token | 返回 `mirror/dl/{token}` | 无错误 |

需要注意两点：

1. 规范文档要求“解析为绝对 URL”，因此合法相对 token 会被组合为镜像域名加 `/dl/` 前缀的绝对路径。
2. 对于已经带有协议头的完整 URL，函数只做主机名与 `/dl/` 前缀检查，不再附加镜像前缀，这与相对 token 的拼装行为不同。

#### 下载目标解析流程

```mermaid
flowchart TD
    Entry(["resolve_download_target(client, link)"]) --> HasProtocol{"含协议头 ?"}
    HasProtocol -->|是| ParseUrl["urlparse 取 netloc 与 path"]
    ParseUrl --> DomainOk{"域名在白名单?"}
    DomainOk -->|否| ErrorDomain["报错域名不在白名单"]
    DomainOk -->|是| PathOk{"path 以 /dl/ 开头?"}
    PathOk -->|否| ErrorPrefix["报错只允许 /dl/ 前缀"]
    PathOk -->|是| ReturnFull["返回原 URL"]
    HasProtocol -->|否| Normalize["去掉首个斜杠"]
    Normalize --> StripDl["去掉 dl/ 前缀"]
    StripDl --> SlashCheck{"含斜杠、反斜杠或父级引用?"}
    SlashCheck -->|是| ErrorToken["报错 token 不能含路径分隔符"]
    SlashCheck -->|否| Build["拼接 mirror/dl/token"]
    Build --> ReturnRelative["返回绝对 URL"]
```

**图表来源**
- [zlibrary_download_manager.py:34-55](file://zlibrary_download_manager.py#L34-L55)

**小节来源**
- [zlibrary_download_manager.py:34-55](file://zlibrary_download_manager.py#L34-L55)

### sanitize_subdir：子目录名净化策略

`sanitize_subdir` 的职责是把前端传来的 `subdir` 转化为安全目录名。当前实现顺序是：

1. 将空值归一为空字符串。
2. 去掉两端空白。
3. 把 `..` 整体替换为下划线。
4. 交给 `zlibrary_booklist_workflow.safe_filename` 做进一步净化。

这意味着文件名可能仍保留字母、数字、常见分隔符等被 `safe_filename` 接受的字符；但显式出现的 `..` 不会变成目录穿越所需的父级路径。由于替换发生在外部净化之前，后续净化函数应被视为第二道防线。

**小节来源**
- [zlibrary_download_manager.py:21-28](file://zlibrary_download_manager.py#L21-L28)

### local_matches 与 local_stems：按「标题 (作者)」匹配本地文件

`local_matches(items, root=None)` 与 `local_stems(root=None)` 为站点书单的下载前置判定提供支持。二者的核心约定是：**只有文件名遵循「标题 (作者)」规则的书籍才被认为已在本地，其它命名方式的旧文件不会使该条目变为已下载**。

处理流程如下：

1. 遍历 `items or []`，读取 `{key, title, authors}`。key 和 title 必须均为非空字符串，否则整个条目被跳过。
2. 用 `book_filename(title, authors)` 计算期望 stem。stem 为空时跳过该条目。
3. 相同 stem 的所有 key 共用一个期望文件名，便于同一本书有多个条目时一次性匹配。
4. 调用 `local_stems(root)` 拿到磁盘上的 stem 集合；root 为空时使用 `ZlibClient.resolve_download_dir(None)` 解析默认目录。
5. 目录不存在时 `local_stems` 返回空集，整批返回空结果。
6. 返回所有 stem 命中项的 key 列表。

`local_stems(root=None)` 是静态方法：

- root 为 None 时从 `ZlibClient.resolve_download_dir(None)` 取出默认下载目录。
- 目录不是文件夹时直接返回空 `set`。
- 使用 `directory.rglob("*")` 递归扫描所有文件并收集 `path.stem`。

```mermaid
flowchart TD
    Input(["local_matches(items, root)"]) --> Loop["逐项读取 key / title / authors"]
    Loop --> Validate{"key 与 title 非空?"}
    Validate -->|否| Skip["跳过该项"]
    Validate -->|是| ComputeStem["book_filename(title, authors)"]
    ComputeStem --> StemEmpty{"stem 为空?"}
    StemEmpty -->|是| Skip
    StemEmpty -->|否| Group["以 stem → [keys] 汇总"]
    Group --> EmptyWanted{"有任何 wanted stem?"}
    EmptyWanted -->|否| ReturnEmpty["返回 []"]
    EmptyWanted -->|是| Scans["local_stems(root) rglob 收集全部 stem"]
    Scans --> Match["wanted stem ∈ stems ?"]
    Match --> Collect["收集对应 keys"]
    Collect --> ReturnKeys["返回匹配的 key 列表"]
```

**图表来源**
- [zlibrary_download_manager.py:491-517](file://zlibrary_download_manager.py#L491-L517)

后端新增的 POST 端点对应这一能力：

| 端点 | 入参 | 返回值 |
|---|---|---|
| `POST /api/zlib/local-downloads` | `items: [{key, title, authors}, …]` 或空对象 | `{ok: True, keys: [...]}` |

`web_api.zlib_local_downloads` 直接从 `payload` 读取 `items`，为空时回退到空列表，然后调用 `DownloadManager.local_matches(...)`。前端 `api.ts.checkLocalDownloads` 负责 JSON 序列化与错误信封转换；`useLocalDownloads.ts` 在每次列出书籍列表后调用该端点，并把命中 key 集合挂在组件状态上。

**小节来源**
- [zlibrary_download_manager.py:491-517](file://zlibrary_download_manager.py#L491-L517)
- [web_api.py:577-582](file://web_api.py#L577-L582)
- [frontend/src/api.ts:182-187](file://frontend/src/api.ts#L182-L187)
- [frontend/src/useLocalDownloads.ts:1-19](file://frontend/src/useLocalDownloads.ts#L1-L19)
- [tests/test_zlibrary_download_manager.py:881-909](file://tests/test_zlibrary_download_manager.py#L881-L909)

### fix_names：按完整路径分组、优先站点元信息的改名器

`fix_names()` 负责把已完成下载的条目恢复到「标题 (作者)」格式。它是本轮改动中与下载管理器耦合最紧密的方法，行为比旧版复杂得多。

**选择范围**：查询所有 `status` 为 `done` 或 `reused`、且 `name_fixed != 'ok'` 的记录。未完成、正在运行或已经确认过的行都会被排除，因而幂等。

**去重尾缀常量**：

- `DEDUP_TAIL = re.compile(r"\s*_\d+$")` 是模块级常量，代表“改名撞名时由我们自己追加的去重尾缀”。
- 在对站点标题做精确或前缀匹配前，先从记录名与 stem 中剥离 `_N` 尾缀，否则会把已经被编号过的文件误判为查不到这本书。
- `AUTHOR_TAIL = re.compile(r"\s*\([^()]*\)$")` 用于剥掉记录名末尾的 ` (作者)` 括号尾缀，因为记录里的名字可能已经是旧格式。
- `AUTHOR_SPLIT` 支持 `[',;，；/&|]+` 等多种站点作者分隔符。

**分组**：记录按 `row.get("path")` 分组；`path` 为空的行使用固定散列前缀 `#row-{id}` 作为独立组。这样同一个物理文件的多份记录（比如重复入队产生）会在一次重命名中被同步更新为新的路径与 `ok` 状态。

**并发**：每一组单独调用 `_fix_group(group)`，然后用 `asyncio.gather` 并行执行所有组。同一文件内的所有行在同一个 `_fix_group` 中串行处理，保证同一磁盘文件只被 rename 一次。

**判定优先级**：

1. 若 `path` 为空，直接返回 `skipped`，不消耗任何站点请求。
2. 以 `path` 构造 `Path`，不存在时同样返回 `skipped`，不触发网络。
3. 先尝试 `_metadata_name(row, source)`。该方法从 `row['book_url']` 提取 book token，通过 `client.get_by_id(token)` 取得站点元信息的 `name` 与 `authors`，再组合成 `标题 (作者)`。**这是权威的来源，因为文件名本身可能已经被别处的脚本修改过。**
4. 元信息调用失败时静默返回空字符串，**不视为失败**，转而进入站点书目回退路径。
5. 站点书目回退使用本轮共享的 `_index()`，也就是只请求一次 `client.downloaded_books()`。找到唯一候选人后从站点标题推导出新名称；找不到或多名作者无法区分时进入未知占位路径。
6. 计算目标 stem；与源 stem 相同时只写 `already`，不改名、不碰 mtime。
7. 目标文件已存在时**不再判失败**，改调用 `_free_name` 在扩展名前追加 `_1`、`_2`……直到空位，每个书名各自从 1 数起；如果上一轮已经加过序号，本轮直接使用原 stem 并返回 `unknown` 或 `already`。
8. 成功 `source.replace(target)` 后标记 `renamed`。

**输出字段语义（已替换 ambiguous/unmatched 为 unknown）**：

| 字段 | 计数含义 | 典型原因 |
|---|---|---|
| `checked` | 参与判定的记录总数 | 初筛后 `done` / `reused` 且 `name_fixed != ok` 的数量 |
| `renamed` | 实际重命名的记录数 | 新 stem 与源 stem 不同，且目标文件未被占用 |
| `already` | 已经是正确名称的记录数 | 源 stem 等于期望名称，只更新 `name_fixed=ok` |
| `skipped` | 没有可操作的完整路径 | `path` 为空、文件不在磁盘，或站点下载历史整轮没拉到 |
| `unknown` | 未能定位唯一一本书或历史记录缺失 | 站点对不上唯一一本、历史没拉到，或作者为空 |
| `failed` | 重命名被操作系统拒绝 | 目标名虽被占用但仍发生 OSError |

`_mark_rows(rows, state, error, name='', path='', book_url='')` 把 `name_fixed` 与 `error` 强制写入，并可选更新 `name`、`path` 与 `book_url`。因此 `unknown`、`skipped`、`failed` 会把错误信息落到对应行，而 `already` 与 `renamed` 只更新成功字段。

**重要语义约束（本轮变化点）**：

- 作者从不从记录自身取得，因为记录名字可能本身就是错的；作者必须来自 book 链接对应的站点元信息，或者回退到站点已下载书目索引。
- 同名多作者时不再标记 `ambiguous`，而是走 `_resolve_candidate` 按 filesize + extension 再按 md5 区分；仍无法区分则整体返回 `None`，交由 `_fix_group` 以 `source.stem` 走 `book_filename(stem, [])` 生成 `标题 (Unknown)`，并把 `name_fixed` 置为空字符串，留出未标记以便下次重新判定。
- 站点书目索引在一轮 `fix_names()` 中最多真正拉取一次；`_index()` 用 `_author_index_task` 缓存 Future。
- 元信息查询使用 `async with self._semaphore`，因此改名过程共享下载信号量，不会额外增加连接规模。
- 下载历史整轮拉取失败时 `author_index()` 返回 `None`，此时 `_fix_group` 把整组记为 `skipped` 而不做任何占位改名，避免把真实作者冲掉。

```mermaid
flowchart TD
    Start(["fix_names()"]) --> Fetch["fetch_downloads 筛选 done/reused<br/>且 name_fixed != ok"]
    Fetch --> Empty{"有记录?"}
    Empty -->|否| ReturnZero["{checked:0, ...}"]
    Empty -->|是| Groups["按 path 分组"]
    Gather["gather(*_fix_group(group))"] --> CheckPath{"path 为空或文件不存在?"}
    CheckPath -->|是| Skipped["skipped"]
    CheckPath -->|否| Metadata["_metadata_name(book_url token)"]
    Metadata --> MetaOk{"取得 name+authors?"}
    MetaOk --> NameFromSite["book_filename(title, authors)"]
    MetaOk -->|否| Index["_index → author_index()"]
    Index --> IndexOk{"返回非 None ?"}
    IndexOk -->|否| SkippedSkip["skipped（站点下载历史没拉到）"]
    IndexOk -->|是| Candidate["_candidates_for + _resolve_candidate<br/>作者唯一 → 命中<br/> filesize+ext → 命中<br/> md5 → 命中<br/> 仍不行 → None"]
    Candidate --> HitOK{"找到唯一候选?"}
    HitOK -->|是| AuthorTitle["first_listed_author(hit.author)<br/>book_filename(title, [author])"]
    HitOK -->|否| UnknownPlace["book_filename(DEDUP_TAIL.sub('', stem), [])<br/>→ 标题 (Unknown)，name_fixed=''"]
    NameFromSite --> Compare{"stem == expected?"}
    AuthorTitle --> Compare
    Compare -->|是| Already["already, name_fixed=ok"]
    Compare -->|否| Exists{"目标文件已存在?"}
    Exists -->|是| Free["_free_name → <name>_1, <name>_2 ...<br/>仍冲突则用原 stem"]
    Free --> Placeholder{"wanted 为 placeholder ?"}
    Placeholder -->|是| PlaceUnknown["unknown"]
    Placeholder -->|否| DoRename["source.replace(target)"]
    DoRename --> Renamed["renamed"]
    Exists -->|否| DoRename
    Already --> Merge["聚合 summary"]
    Renamed --> Merge
    UnknownPlace --> Merge
    Skipped --> Merge
    SkippedSkip --> Merge
    Merge --> ReturnSummary["返回 {checked, renamed, already,<br/>failed, skipped, unknown}"]
```

**图表来源**
- [zlibrary_download_manager.py:224-286](file://zlibrary_download_manager.py#L224-L286)
- [zlibrary_download_manager.py:288-400](file://zlibrary_download_manager.py#L288-L400)

`web_api.zlib_downloads_fix_names` 是无参的 POST 入口：

| 端点 | 入参 | 返回值 |
|---|---|---|
| `POST /api/zlib/downloads/fix-names` | 无 | `{ok: True, checked, renamed, already, failed, skipped, unknown}` |

前端 `DownloadsPage.tsx` 中的“修复文件名”按钮会调用该端点，并根据 `payload.renamed`、`payload.already`、`payload.failed`、`payload.unknown`、`payload.skipped` 显示操作结果。

**小节来源**
- [zlibrary_download_manager.py:224-286](file://zlibrary_download_manager.py#L224-L286)
- [zlibrary_download_manager.py:288-400](file://zlibrary_download_manager.py#L288-L400)
- [web_api.py:614-617](file://web_api.py#L614-L617)
- [frontend/src/DownloadsPage.tsx:1-249](file://frontend/src/DownloadsPage.tsx#L1-L249)
- [tests/test_zlibrary_download_manager.py:669-858](file://tests/test_zlibrary_download_manager.py#L669-L858)

### _candidates_for、_resolve_candidate 与 _distinct_authors：作者消歧辅助

这三个方法是 `fix_names()` 的书目回退核心，负责解决同名书籍的归属问题，并在本轮统一收归到“唯一一本才算命中”的语义。

`author_index()` 在本轮实现了全新的站点枚举能力：

- 通过 `await self._resolve_client(None)` 取得默认域下的 `ZlibClient`。
- 调用 `await client.downloaded_books()`，不带额外参数时采用默认 `limit=200`、`max_pages=60`、`pause=0.4`。
- 把 `{title, author, href, id, filesize, extension}` 映射为 `{归一化标题: [站点条目, …]}` 列表，而不是旧版的 `title → {作者串: 站点标题}`；异常或整轮失败均返回 `None`，而不是空字典。
- 标题为空时跳过该条目。
- 任何异常都被吞掉，返回 `None`——这保证了即使书库接口不可用，也不会阻塞整轮改名。

`_candidates_for(index, name, stem)`：

- 对 `name` 与 `stem` 各做一次探针，每次先保留原始值，再剥离 `DEDUP_TAIL`（`\s*_\d+$`）后的变体，最后剥离 `AUTHOR_TAIL`（`\s*\([^()]*\)$`）后的变体。
- 去重时同时使用 `title_key(raw)` 做精确匹配，并要求 key 长度至少为 `PREFIX_MIN_KEY = 12` 才允许走前缀查找，从而避免短词（如书名缩写）误命中大量条目。
- 命中 bucket 后用 `{entry.get("href") or entry.get("id")}`, 或回退到 `(title, author)` 组成的 marker 做整条去重，保证同一本书不会被重复加入候选列表。

`_distinct_authors(entries)`：

- 通过 `first_listed_author(entry.get("author"))` 取每个条目的首位作者，返回不同值的集合长度。
- 只有长度为 0 或 1 时才算确定性归属；大于 1 时直接让 `_resolve_candidate` 继续往下比大小、再比 md5。

`_resolve_candidate(candidates, source)` 的分歧判定顺序如下：

1. 候选为空直接返回 `None`。
2. 若 `_distinct_authors(candidates) <= 1`，直接命中 `candidates[0]`，不再做后续比对。
3. 否则读取源文件的 `stat().st_size` 与 `suffix`，过滤出 `filesize` 相等且扩展名一致的候选；若在过滤后只剩唯一作者，则命中。
4. 仍未区分时调用 `_file_digest(source)`，用 1MB 分块计算完整文件的 md5，再筛选 `md5` 字段与之相等的候选；过滤后只剩唯一作者即命中。
5. 上述三路全部失败返回 `None`，交由 `_fix_group` 走 `Unknown` 占位。

`_index()` 是真正的惰性缓存：首次调用时通过 `asyncio.ensure_future` 启动 `author_index()`，并把 Future 挂在 `self._author_index_task`；之后的调用直接 `await` 同一个任务。**注意失败结果也会被缓存**，因此若某轮拉取整体失败，同一轮内后续调用都会快速拿到 `None`。

```mermaid
flowchart TD
    Need(["_index()"]) --> HasTask{"_author_index_task is None?"}
    HasTask -->|否| Await["await 已有 Future"]
    HasHasTask -->|是| Spawn["ensure_future(author_index())"]
    Spawn --> Save["挂到 self._author_index_task"]
    Save --> Await
    Await --> LoadBooks["client.downloaded_books()<br/>limit=200, max_pages=60"]
    LoadBooks --> Normalized["title_key(normalize) → [entries]"]
    Normalized --> ReturnIndex["返回 index 字典"]
    ReturnIndex --> Resolve["_candidates_for(index, name, stem)"]
    Resolve --> Probe["name / stem / unduped / stripped-author<br/>精确 key + 前缀 ≥12"]
    Probe --> DedupByHREF["按 href/id 整条去重"]
    DedupByHREF --> DistinctCheck{"_distinct_authors ≤ 1 ?"}
    DistinctCheck -->|是| Match["命中 candidates[0]"]
    DistinctCheck -->|否| SizeExt["filesize 与 extension 双条件过滤"]
    SizeExt --> SizeMatch{"过滤后仍唯一作者 ?"}
    SizeMatch -->|是| Match
    SizeMatch -->|否| Md5["1MB 分块 md5(_file_digest)"]
    Md5 --> Md5Match{"md5 匹配且仍唯一作者 ?"}
    Md5Match -->|是| Match
    Md5Match -->|否| NoHit["返回 None"]
    Match --> Apply["_apply_name 生成 title (author)"]
    NoHit --> Unknown["_fix_group 生成 title (Unknown)"]
```

**图表来源**
- [zlibrary_download_manager.py:288-400](file://zlibrary_download_manager.py#L288-L400)

**小节来源**
- [zlibrary_download_manager.py:288-400](file://zlibrary_download_manager.py#L288-L400)
- [tests/test_zlibrary_download_manager.py:669-858](file://tests/test_zlibrary_download_manager.py#L669-858)

### 并发控制、配额检查与失败重试

并发上限由构造函数中的 `clamp_concurrency(limit)` 决定，随后用于实例化信号量。用户可通过 `set_limit()` 调整，但该调整只影响新建的 `asyncio.Semaphore`；已在执行中的任务会继续运行直至释放信号量，这是有意设计而非同步缺陷。

真正的下载调用仍然发生在线程模型退化为单连接之后的 `_run` 中，并且不再传入任何 `threads`：

```python
outcome = await client.download_book(
    target,
    dest_dir=directory,
    filename_hint=hint,
    on_progress=lambda done, total: self._progress(state, done, total),
)
```

因此当前系统的网络负载估算公式已经回到“`limit` 个同时运行的下载任务 × 单连接”，不再乘上每个任务的 Range 连接数。旧文档中把 `limit × threads` 称为峰值连接数的段落需要整体裁剪。

配额检查放在真正的 `download_book` 调用之前，使用 `client.get_limits()` 返回值中的 `daily_remaining`。`_quota_exhausted` 以 `(timestamp, limits)` 保存在实例变量 `self._quota` 中，窗口长度为 `QUOTA_CACHE_SECONDS = 60.0`。同一批次内的后续下载可以直接复用这一窗口缓存，不需要再次发起远程账户查询。

实际发生磁盘写入时，只有在 `outcome.reused=false` 的情况下才调用 `_spend_quota()`，使本地的 `daily_remaining` 减一；`reused=true` 的结果仅改变状态，不消耗配额。当配额耗尽时，会抛出 `ZlibConfigError("当日下载配额已用尽")`，`_run` 中的 except 分支把记录写入 `failed` 并携带错误信息。由于这个抛出发生在循环内的单条任务中，同一个 `enqueue` 批次中的其他任务仍然可以继续入队和排队，不会被整个批量阻塞。

`retry_failed()` 提供失败项重新下载能力。它会：

1. 查询所有 `status=failed` 的记录。
2. 如果列表为空，立即返回 `{retried: 0, ids: []}`。
3. 对每条记录逐一调用 `_retry_row`。
4. `_retry_row` 解析第一条记录的域获取 temp 基准，调用 `_drop_temp_file`，重置记录为 `queued`，清空 `path/bytes_done/bytes_total/error/finished_at`，再通过 `_spawn` 把原始 `link/name/domain` 重新入队。**这里的 `name` 就是入队时生成过的成品名**，因此失败重试不会产生新的截断或括号推导。
5. 最终返回 `{retried: len(ids), ids}`。

`retry_record(record_id)` 的行为更精确：找不到记录报 `没有编号为 {record_id} 的下载记录`；非 `failed` 报 `编号 {record_id} 当前是 <actual_status>，只有失败的记录可以重试`；命中后同样走 `_retry_row`，但只返回 `[record_id]`。

#### 重试与配额窗口流程图

```mermaid
flowchart TD
    Start(["retry_failed() / retry_record(record_id)"]) --> Fetch["fetch_downloads(...)"]
    Fetch --> Empty{"有失败记录?"}
    Empty -->|否| ReturnZero["{retried: 0, ids: []}"]
    Empty -->|是| ResolveBase["解析 domain 获取 client.download_dir"]
    ResolveBase --> Loop{"还有失败记录?"}
    Loop -->|是| DropTemp["_drop_temp_file(row, base)"]
    DropTemp --> ResetRow["update_download(status=queued,<br/>清空 path/bytes/error/finished_at)"]
    ResetRow --> Spawn["_spawn(link, name, '', domain)<br/>复用记录中已生成的成品名"]
    AppendId --> AppendId["收集 row.id"]
    AppendId --> Loop
    Loop -->|否| ReturnRetried["{retried: N, ids: [...]}"]
    ReturnZero --> End(["结束"])
    ReturnRetried --> End
```

**图表来源**
- [zlibrary_download_manager.py:127-155](file://zlibrary_download_manager.py#L127-L155)

`stop(record_id?)` 则从 `self._tasks` 字典中挑选目标键，找不到指定 id 即抛错；否则对目标协程调用 `cancel()` 并 `gather` 等待它们各自收尾。这避免了“取消部分、留下另一部分仍在运行”的不确定状态。

```mermaid
flowchart TD
    Enter(["stop(record_id?)"]) --> Lookup{"record_id in _tasks ?"}
    Lookup -->|否| Reject["raise ZlibConfigError('编号 ... 已经不在下载队列里')"]
    Lookup -->|是| Select["选出 targets = [self._tasks[key] ...]"]
    Select --> Cancel["for task in targets: task.cancel()"]
    Cancel --> Gather["await gather(*targets, return_exceptions=True)"]
    Gather --> Return["{stopped: len(targets), ids: [...]}"]
```

**图表来源**
- [zlibrary_download_manager.py:157-200](file://zlibrary_download_manager.py#L157-L200)

配额检查则在 `_run` 中获得信号量之后执行，顺序为：写入 `downloading`、解析客户端和目标地址、确定下载目录、调用 `await self._quota_exhausted(client)`。配额不足时立即抛出配额耗尽错误，`outcome = await client.download_book(...)` 不会被执行。

```mermaid
flowchart TD
    Enter("_run 取得信号量") --> Active["加入 _live[record_id] 并写 downloading"]
    Active --> Resolve["resolve_download_target"]
    Resolve --> Directory["sanitize_subdir + download_dir"]
    Directory --> Limits{"_quota_exhausted(client)"}
    Limits -->|False| Download["client.download_book(<br/>target, dest_dir, filename_hint, on_progress)"]
    Limits -->|True| RaiseQuota["raise ZlibConfigError('当日下载配额已用尽')"]
    RaiseQuota --> Failed["except 分支写入<br/>status=failed<br/>error=当日下载配额已用尽"]
    Download --> Progress["_progress(window=0.5s) → rate"]
    Progress --> WriteResult{"outcome.reused ?"}
    WriteResult -->|是| WriteReused["status=reused"]
    WriteResult -->|否| SpendLocal["_spend_quota() 本地扣减"]
    SpendLocal --> WriteDone["status=done"]
    WriteReused --> Pop["_live 移除"]
    WriteDone --> Pop
    FailQuota --> Pop
    Pop --> Exit(["任务结束"])
```

**图表来源**
- [zlibrary_download_manager.py:221-311](file://zlibrary_download_manager.py#L221-L311)
- [zlibrary_download_manager.py:274-290](file://zlibrary_download_manager.py#L274-L290)

**小节来源**
- [zlibrary_download_manager.py:127-200](file://zlibrary_download_manager.py#L127-L200)
- [zlibrary_download_manager.py:221-311](file://zlibrary_download_manager.py#L221-L311)

### snapshot：内存、持久记录与速度快照

`snapshot()` 的行为应以当前实现为准：

- 先从数据库取出全部记录。
- 对每条记录的 `bytes_done`、`bytes_total` 覆写为 `_live[record["id"]]` 中的 `done` / `total`。
- 把 `_live` 中的 `rate` 写入新字段 `bytes_per_second`；若该行未出现在 `_live` 中，则该字段不会被覆盖，记录保持数据库版本。
- `running` 通过对 `store.ACTIVE_STATUSES` 判定记录当前状态得到。
- 返回字段包括 `records`、`running`、`limit` 以及当前 `download_dir`。
- `_download_dir()` 解析客户端并返回规范化路径；解析失败时返回空字符串。

此外，前端 `DownloadList` 已声明可选的 `bytes_per_second?: number`，`formatSpeed` 对非 `downloading` 状态统一渲染为 `—`；因此即使服务器未下发该字段，前端也不会因缺失属性而崩溃。

**小节来源**
- [zlibrary_download_manager.py:292-311](file://zlibrary_download_manager.py#L292-L311)
- [frontend/src/api.ts:180-209](file://frontend/src/api.ts#L180-L209)

### 速度计算：每 0.5 秒结算一次

`_progress` 维护五元状态 `(done, total, rate, mark_at, mark_done)`：

1. 每次进度回调都会无条件覆盖 `state["done"]`，并仅在 `total` 为真时更新 `total`。
2. 以 `time.monotonic()` 减去 `mark_at` 计算窗口时长；等于或大于 `RATE_WINDOW_SECONDS`（0.5 秒）时才结算 `rate`。
3. 结算结果为 `round(max(0, done - mark_done) / elapsed, 1)`，保证不会出现负速度。
4. 结算成功后同时刷新 `mark_at` 与 `mark_done`。
5. 0.5 秒窗口内，`rate` 保持上一次值不变，`mark_done` 不回滚，因而下一窗口只统计自上一次标记以来的增量。

由于现在只有一个连续下载源，`done` 的增长来自一个 GET 流的 chunk 累积；速度反映的是整次下载在最近半秒内的吞吐，而不需要像 Range 方案那样区分多个连接各自的速度。

```mermaid
stateDiagram-v2
    [*] --> 空闲 : "rate=0, mark_at=now, mark_done=0"
    空闲 --> 采集 : "_progress(done, total)"
    采集 --> 窗口未满 : "elapsed < RATE_WINDOW_SECONDS"
    窗口未满 --> 采集 : "下一次 on_progress"
    窗口未满 --> 空闲 : "rate 保持上一次值"
    采集 --> 窗口已满 : "elapsed ≥ 0.5s"
    窗口已满 --> 空闲 : "rate = max(0, delta) / elapsed"
    空闲 --> [*]
```

**图表来源**
- [zlibrary_download_manager.py:274-285](file://zlibrary_download_manager.py#L274-L285)

**小节来源**
- [zlibrary_download_manager.py:274-285](file://zlibrary_download_manager.py#L274-L285)

### 前端 DownloadsPage：工具条、速度列与定时重试

`DownloadsPage.tsx` 现在通过 `api.ts` 暴露的 `fetchDownloads`、`clearDownloads`、`retryDownloads`、`stopDownloads`、`fixDownloadNames` 以及四个辅助格式化函数完成整页交互。页面顶部工具栏除了已有的刷新、停止、重试、修复文件名、清除下载记录等按钮外，还新增了**定时重试区间控件**，位于标题 `下载列表` 右侧、总速度按钮左侧。

| UI 元素 | 绑定状态 | 行为 |
|---|---|---|
| `intervalText` 文本框 | `'60'` | 用户输入的间隔秒数；开启定时重试后被禁用 |
| `autoRetry` 开关 | `false` | 当前是否处于持续重试状态 |
| “定时重试” / “停止定时重试” | `autoRetry` | 切换持续重试；校验通过后立即执行一次 `retry()` |
| “停止下载” | `running` | 无参停止全部任务 |
| “重新下载失败项（N）” | `failed` | 无参重试全部失败项；存在失败项时文案带计数 |
| “刷新” | `busy` | 重新读取 `/api/zlib/downloads` |
| “修复文件名” | `busy` | `POST /api/zlib/downloads/fix-names` |
| “清除下载记录” | `busy \|\| records.length === 0` | 默认清除所有非活跃记录 |

`toggleAutoRetry()` 的规则如下：

1. 若 `autoRetry` 已是 `true`，设置 `setAutoRetry(false)` 并显示“已停止定时重试。”。
2. 否则取 `Number(intervalText.trim())`。
3. 如果 `intervalText` 不符合 `^\d+(\.\d+)?$`，或者 `seconds <= 0`，设置提示“间隔秒数要填大于 0 的数字，定时重试没有开启。”，**不改变 `autoRetry` 开关**。
4. 校验通过后设置 `setAutoRetry(true)`，提示“已开始定时重试：每 N 秒重试一次失败项，点「停止定时重试」结束。”，并立即调用一次 `void retry()`。

两个 `useEffect` 分别承担不同的定时职责：

| effect | 触发依赖 | 行为 |
|---|---|---|
| 自动重试定时器 | `autoRetry`、`intervalText` | `setInterval(() => retryRef.current(), seconds * 1000)`；组件卸载或开关关闭时 `clearInterval` |
| 进度轮询器 | `active` | 首次进入与每次切回下载页时延迟加载快照 |
| 活跃度轮询器 | `running` | `setInterval(load, POLL_MS = 1000)`；`running === 0` 时清理间隔 |

第三个 effect 是 `useEffect(() => { retryRef.current = retry }, [])`，作用是让内部定时器永远读到最新的 `retry` 引用，从而避免闭包持有初始版本。

界面布局上，标题区由 `h2`、`.auto-retry` 包裹的 `input + span 秒 + button` 构成，紧随其后的是总速度与五组操作按钮。表格标题行仍包含 `编号`、`状态`、`文件名`、`完整路径`、`进度`、`速度`、`时间`、`操作` 共八列；底部状态区显示 `并发上限 {limit} · 下载中 {running} · {records.length} 条记录` 以及 `目录 {directory}`。`SHOW_FIX_NAMES` 常量被硬编码为 `false`，因此“修复文件名”按钮默认不显示。

`actOn(record)` 仍保持原有语义：处于 `queued` 或 `downloading` 的任务调用 `stopDownloads(record.id)`，失败记录调用 `retryDownloads(record.id)`，操作结果通过 `setStatus` 反馈。

#### 定时重试时序图

```mermaid
sequenceDiagram
    participant User as 用户
    participant Page as DownloadsPage
    participant Effect as autoRetry useEffect
    participant API as retryDownloads
    participant Server as /api/zlib/downloads/retry

    User->>Page: 点击“定时重试”
    Page->>Page: toggleAutoRetry()
    Page->>Page: intervalText 格式校验
    alt 非正数或非数字
        Page->>User: 提示“间隔秒数要填大于 0 的数字…”
    else 校验通过
        Page->>Page: autoRetry = true
        Page->>API: retry() 执行一次
        API->>Server: POST 无参重试
        Server-->>API: retried / ids
        Effect->>Effect: setInterval(seconds * 1000)
        Effect->>API: 按间隔重复 retry()
        User->>Page: 点击“停止定时重试”
        Page->>Page: autoRetry = false
        Page->>User: 提示“已停止定时重试。”
        Effect->>Effect: clearInterval()
    end
```

**图表来源**
- [frontend/src/DownloadsPage.tsx:129-167](file://frontend/src/DownloadsPage.tsx#L129-L167)
- [frontend/src/DownloadsPage.tsx:193-210](file://frontend/src/DownloadsPage.tsx#L193-L210)

#### 页面结构图

```mermaid
flowchart TB
    Page["DownloadsPage"] --> Toolbar["下载列表标题区"]
    Page --> AutoRetry["intervalText 文本框 + 秒 + 定时重试按钮"]
    Page --> Buttons["刷新 / 停止 / 重试 / 修复 / 清除"]
    Page --> Footer["并发上限 · 下载中 · N 条记录 · 目录"]
    Page --> Table["编号 状态 文件名 路径 进度 速度 时间 操作"]
    AutoRetry --> Toggle["toggleAutoRetry()"]
    Toggle --> Interval["useEffect(seconds * 1000)"]
    Interval --> Retry["retry()"]
    Buttons --> Stop["stopAll()"]
    Buttons --> RetryAll["retry()"]
    Buttons --> Clear["clear(scope)"]
    Buttons --> Fix["fixNames()"]
    Table --> Speed["formatSpeed(record)"]
    Table --> Action["actOn(record)"]
```

**图表来源**
- [frontend/src/DownloadsPage.tsx:1-314](file://frontend/src/DownloadsPage.tsx#L1-L314)

**小节来源**
- [frontend/src/DownloadsPage.tsx:1-314](file://frontend/src/DownloadsPage.tsx#L1-L314)

## 架构总览

下载任务的生命周期可分为排队、验证、配额检查、实际下载、结果写入五个阶段；当某项失败或用户主动停止时，还可以由 `retry_failed()` / `retry_record()` 跳过残留临时文件并重试，或由 `stop()` 取消任务并清零进度。`fix_names()` 与 `local_matches()` 是独立的横向能力，分别面向历史记录还原与站点书单预判定，二者都复用 `DownloadManager` 的信号量与客户端解析通道。

站点书目回退新增了第四层调用栈：`DownloadManager._index()` → `author_index()` → `ZlibClient.downloaded_books(limit=200, max_pages=60, pause=0.4)` → `/eapi/user/book/downloaded`。该链路使用站点返回的 `title` / `author` / `extension` / `filesize` 字段，不做网络层以外的业务解析。

```mermaid
flowchart TD
    Start(["enqueue 入口"]) --> ValidateItem["校验 entries"]
    ValidateItem --> AuthorCheck{"需要作者？"}
    AuthorCheck -->|是| Prefill["downloaded_by_id(domain)<br/>按 book_id / book_token 回填"]
    AuthorCheck -->|否| NameStep["name = book_filename(hint, authors)"]
    Prefill --> NameStep
    NameStep --> Insert["插入 queued 记录<br/>book_id / title / authors"]
    Insert --> CreateTask["asyncio.create_task(_run)<br/>_spawn(record_id, link, name, ...)"]
    CreateTask --> SemaphoreCheck{"是否获得信号量"}
    SemaphoreCheck -->|否| Wait["继续排队，不占用资源"]
    SemaphoreCheck -->|是| MarkDownloading["写入 _live<br/>状态改为 downloading"]
    MarkDownloading --> Resolve["解析客户端与下载目标"]
    Resolve --> Sanitize["sanitize_subdir 净化子目录"]
    Sanitize --> QuotaCheck{_quota_exhausted(client)?}
    QuotaCheck -->|否| ProceedAssume["假设仍可下载"]
    QuotaCheck -->|是| FailQuota["抛当日下载配额已用尽"]
    QuotaCheck -->|否| Download["client.download_book<br/>单连接顺序 GET"]
    Download --> Progress["_progress(window=0.5s) → rate"]
    Progress --> FanOut["底层传输 on_progress(done, total)"]
    FanOut --> WriteResult{"outcome.reused ?"}
    WriteResult -->|是| WriteReused["status=reused"]
    WriteResult -->|否| SpendLocal["_spend_quota() 本地扣减"]
    SpendLocal --> WriteDone["status=done"]
    WriteReused --> Pop["_live 移除"]
    WriteDone --> Pop
    FailQuota --> Failed["status=failed<br/>error=当日下载配额已用尽"]
    Failed --> QueueMore["同一批剩余记录继续排队"]
    QueueMore --> End(["结束"])
    Wait --> Continue["等待下一个可用槽位"]
    Pop --> Exit(["任务结束，_tasks 回调移除"])
```

**图表来源**
- [zlibrary_download_manager.py:157-217](file://zlibrary_download_manager.py#L157-L217)
- [zlibrary_download_manager.py:221-300](file://zlibrary_download_manager.py#L221-L300)

**本节来源**
- [zlibrary_download_manager.py:59-311](file://zlibrary_download_manager.py#L59-L311)

## 详细组件分析

### Connection 规模与 limit 语义

`DownloadManager` 的 docstring 指出：

> Runs download tasks through a semaphore sized by the configured limit.

当前语义可以表述为：**`limit` 就是同时进入下载段的协程数，也是底层 TCP 连接的峰值数量**。

旧文档中把线程数和并发度的乘积解释为连接规模的段落已经不再成立，因为：

- `__init__` 不再接受 `threads`。
- `_run` 不再把 `threads` 传给 `client.download_book`。
- `zlibrary_transport.CurlTransport.fetch_binary` 不再构建 Range 请求计划，也没有 `_fetch_head`、`_fetch_ranged`、`_fetch_part`、`response_url`、`content_range_total`、`plan_ranges` 等符号。
- `tests/test_zlibrary_download_manager.py` 中的构造器变为 `build_manager(root, client, limit=5)`，只验证信号量并发。

因此正确的规模估计是：

| 场景 | 同时运行的下载任务 | 每个任务的底层连接 | 理论最大连接数 |
|---|---:|---:|---:|
| 空闲 | 0 | 0 | 0 |
| 恰好填满信号量 | `self.limit` | 1 | `limit` |
| 用户调用 `set_limit(new)` | 新信号量限制排队任务 | 1 | `new` |
| 旧版 `limit=5` | 5 | 1 | 约 5 |

例如部署方把 `ZLIBRARY_DOWNLOAD_CONCURRENCY=5` 时，系统最多同时持有五条面向服务器的活动连接，而不是原先文档中的 80 条。

**小节来源**
- [zlibrary_download_manager.py:59-105](file://zlibrary_download_manager.py#L59-L105)
- [zlibrary_download_manager.py:221-246](file://zlibrary_download_manager.py#L221-L246)
- [tests/test_zlibrary_download_manager.py:44-60](file://tests/test_zlibrary_download_manager.py#L44-L60)

### set_threads 已被移除

文档中关于“运行时修改线程数生效时机”“`set_threads(value)` 调整每任务 Range 连接数”“默认 DOWNLOAD_THREADS_DEFAULT 为 16”“构造器 build_manager(root, client, limit=5, threads=16)”等说明已全部失效。

当前状态如下：

1. `DownloadManager.__init__(resolve_client, db_path=None, limit=5)` 没有 `threads` 参数。
2. 类上没有 `set_threads`、`self.threads` 或任何 per-task 连接计数字段。
3. `_run` 中的 `client.download_book(...)` 不带 `threads`。
4. `web_api.lifespan` 只传入 `limit=load_zlibrary_env()["download_concurrency"]`。
5. `tests/test_zlibrary_download_manager.py.build_manager` 只传 `limit`；`test_limit_*` 系列也只验证信号量。
6. `tests/test_small_tool_entrypoints.py` 只断言若干小工具的命令行入口，不包含任何与下载管理器线程有关的调用。

如果上游仍在使用旧版 `set_threads`，应当把它迁移为只调用 `set_limit(new_value)`。`set_limit` 会重建新的 `asyncio.Semaphore(self.limit)`，并使之后的入队任务遵守新上限；正在执行的任务不会提前结束。

```mermaid
flowchart LR
    Old(["废弃的 set_threads(n)"]) --> NoLongerPresent["该方法已不存在"]
    Current(["需要改变连接上限"]) --> Limit["set_limit(new)"]
    Limit --> Clamp["clamp_concurrency(new)"]
    Clamp --> NewSemaphore["重建 asyncio.Semaphore(self.limit)"]
    NewSemaphore --> FutureTasks["之后入队的任务受新 limit 限制"]
```

**图表来源**
- [zlibrary_download_manager.py:59-115](file://zlibrary_download_manager.py#L59-L115)

**小节来源**
- [zlibrary_download_manager.py:59-115](file://zlibrary_download_manager.py#L59-L115)

### 表结构与旧库列补齐

`zlibrary_download_store.py` 用 `_COLUMNS`、`_DEFAULTS`、`_ADDED_COLUMNS`、`SCHEMA`、`_connect` 一起维护下载表的当前形态：

| 符号 | 内容 | 作用 |
|---|---|---|
| `DOWNLOAD_DB_FILENAME` | `downloads.sqlite3` | 数据库文件名 |
| `DOWNLOAD_DB_ROOT` | `output` 子目录 | 默认存放位置 |
| `ACTIVE_STATUSES` | `("queued", "downloading")` | 活跃状态族，用于 `mark_interrupted` / `clear_finished_downloads` / `count_active_downloads` |
| `COMPLETED_STATUSES` | `("done", "reused")` | 成功状态族，用于 `clear_completed_downloads` |
| `FINISHED_STATUSES` | `("done", "reused", "failed")` | 已完成状态族 |
| `_COLUMNS` | `name/link/path/domain/status/bytes_done/bytes_total/error/created_at/finished_at/book_url/name_fixed/book_id/title/authors` | 合法插入/更新列集合 |
| `_DEFAULTS` | `{"bytes_done": 0, "bytes_total": 0}` | 未显式传值时使用的默认值 |
| `_ADDED_COLUMNS` | `book_url`、`name_fixed`、`book_id`、`title`、`authors`，全部为 `TEXT NOT NULL DEFAULT ''` | 运行期补齐，仅补缺失列 |
| `SCHEMA` | 不含新三列的建表语句 | 保证基础列一定存在 |
| `_connect` | 建目录 → `sqlite3.connect` → 设 `row_factory` → `conn.execute(SCHEMA)` → PRAGMA → 逐列补齐 → `commit` | 所有连接的路径入口 |
| `insert_download` | 把 `**fields` 按 `_COLUMNS` 对齐，未出现键回退 `_DEFAULTS` 再回退 `""`，最后 INSERT 并返回 lastrowid | 统一的记录写入点 |
| `update_download` | 只写 `_COLUMNS` 中存在的键 | 幂等字段更新 |
| `fetch_downloads` | 可选按 `statuses` 过滤，按主键升序 | `snapshot`、`retry_failed`、`fix_names` 等消费 |
| `clear_finished_downloads` | 删除所有非 `ACTIVE_STATUSES` 记录 | `clear_finished` 的默认分支 |
| `clear_completed_downloads` | 只删 `COMPLETED_STATUSES` 记录 | 失败项保留以便重试 |
| `reset_name_marks` | `UPDATE ... SET name_fixed = '', error = '' WHERE name_fixed != ''` | 重置改名判定 |
| `count_active_downloads` | `SELECT COUNT(*) FROM downloads WHERE status IN (active)` | 统计并发中数量 |

关键点在于 `_connect` 的“基础 schema + PRAGMA 增量补齐”模式：

1. `conn.execute(SCHEMA)` 只保证旧版固定列存在；DDL 中确实没有 `book_id`、`title`、`authors`。
2. `PRAGMA table_info(downloads)` 拿到的 `name` 集合是**当前磁盘表的真实列名**，与 `SCHEMA` 字符串保持独立演化。
3. 对 `_ADDED_COLUMNS` 中尚未出现的列依次 `ALTER TABLE ... ADD COLUMN name type`。
4. `INSERT INTO downloads (%s) VALUES (%s)` 用的是 `_COLUMNS` 生成的完整列清单，所以**新增列必须有默认值才能插回旧行**——这正是 `_ADDED_COLUMNS` 必须带 `NOT NULL DEFAULT ''` 的原因。
5. `UPDATE downloads SET ... WHERE id = :id` 只接受 `_COLUMNS` 中存在的字段名，多余键会被静默丢弃，因此写入端可以自由扩写字段而不破坏兼容。

`_ADDED_COLUMNS` 的顺序体现了演进历史：`book_url`、`name_fixed` 最先补齐，`book_id`、`title`、`authors` 紧随其后。三列的类型与默认值严格取自该元组，不接受外部输入，防止通过 PRAGMA 篡改默认行为。

```mermaid
flowchart TD
    Connect["_connect(db_path)"] --> MkDir["path.mkdir(parents=True, exist_ok=True)"]
    MkDir --> Conn["sqlite3.connect(path)"]
    Conn --> RowFactory["conn.row_factory = sqlite3.Row"]
    RowFactory --> BaseSchema["conn.execute(SCHEMA)"]
    BaseSchema --> Pragma["PRAGMA table_info(downloads)"]
    Pragma --> Present{"name ∈ _ADDED_COLUMNS ?"}
    Present -->|否| AddCol["ADD COLUMN name TEXT NOT NULL DEFAULT ''"]
    AddCol --> Present
    Present -->|是| Done["所有列齐全"]
    Done --> Commit["conn.commit()"]
    Commit --> Return["return conn"]
```

**图表来源**
- [zlibrary_download_store.py:14-74](file://zlibrary_download_store.py#L14-L74)

**小节来源**
- [zlibrary_download_store.py:14-74](file://zlibrary_download_store.py#L14-L74)
- [tests/test_zlibrary_download_manager.py:1105-1132](file://tests/test_zlibrary_download_manager.py#L1105-1132)

### fix_names 与 name_fixed 列

下载表新增了 `name_fixed` 文本字段（默认空字符串），作为记录级别的改名状态标识。`zlibrary_download_store` 在 `DOWNLOADS_COLS`、`COLNAMES`、`CREATE TABLE` 语句中都加入了它，并在 `reset_name_marks(db_path)` 中把 `name_fixed != ''` 的所有行一起清空。

`fix_names()` 的筛选条件是 `status in ("done", "reused") and name_fixed != 'ok'`，因此：

- `queued`、`downloading`、`failed` 记录不参与。
- `name_fixed` 不为空的 `done` / `reused` 记录虽然也会进入检查，但其最终判定结果仍会覆盖旧字段——不过 `already` 分支只写 `ok` 且不改名，`unknown` 分支把 `name_fixed` 置回空字符串，从而允许用户再次重试。
- `already`、`renamed` 分支会把 `name_fixed` 设为 `ok`，此后再次调用 `fix_names()` 会被筛除。

`_mark_rows` 是唯一写入 `name_fixed` 的路径，同时还会覆盖 `error`。成功分支可以选择只写 `name_fixed=ok`，失败分支则必须附带 `error` 文案。

```mermaid
stateDiagram-v2
    [*] --> 未设置 : "name_fixed = ''"
    未设置 --> 已修正 : "already / renamed"
    未设置 --> 未知 : "unknown"
    未设置 --> 跳过 : "skipped"
    未设置 --> 失败 : "failed"
    已修正 --> 未设置 : "reset_name_marks()"
    未知 --> 未设置 : "reset_name_marks()"
    跳过 --> 未设置 : "reset_name_marks()"
    失败 --> 未设置 : "reset_name_marks()"
```

**图表来源**
- [zlibrary_download_manager.py:224-250](file://zlibrary_download_manager.py#L224-L250)
- [zlibrary_download_manager.py:365-380](file://zlibrary_download_manager.py#L365-L380)
- [zlibrary_download_store.py:34-60](file://zlibrary_download_store.py#L34-L60)
- [tests/test_zlibrary_download_manager.py:831-858](file://tests/test_zlibrary_download_manager.py#L831-L858)

**小节来源**
- [zlibrary_download_manager.py:224-380](file://zlibrary_download_manager.py#L224-L380)
- [zlibrary_download_store.py:34-60](file://zlibrary_download_store.py#L34-L60)
- [tests/test_zlibrary_download_manager.py:669-858](file://tests/test_zlibrary_download_manager.py#L669-L858)

### _free_name 与 _file_digest：去重尾缀、自增序号与 md5 分块

这两个静态方法补全了本轮语义变化的另一半：去重序号如何追加、以及如何用分块 md5 区分同名多本。

`_free_name(source, wanted)`：

- 初始目标为 `source.with_name(wanted + source.suffix)`。
- 当目标已存在且不等于源文件时，`index += 1` 后改写为 `source.with_name("%s_%d%s" % (wanted, index, source.suffix))`。
- 计数**只跟随当前书名**：`a.pdf` 撞名得到 `a_1.pdf`、`a_2.pdf`……与 `b.epub` 的序号互不影响。
- 返回找到的空目标；循环结束后若不等于源文件，调用方才真正执行 `replace`。
- 若目标一直不存在且等于源文件（即源名本身就符合规则），返回原路径，调用方由此走 `already` 分支。

`_file_digest(path)`：

- 使用 `hashlib.md5()` 构建摘要。
- 以 `1 << 20`（1MB）为 chunk 大小循环 `handle.read(chunk)`，把每个 chunk 喂给 `digest.update`。
- 遇到 `OSError` 返回空字符串，避免单个损坏文件阻断整轮 `fix_names`。
- 返回 `digest.hexdigest()` 的小写十六进制字符串，可直接与站点条目中的 `md5` 字段做大小写不敏感的比较。
- 调用方 `_resolve_candidate` 用 `str(entry.get("md5") or "").lower() == digest` 做比较，因此站点返回的空 `md5` 不会被误匹配。

两者的协作顺序是：先在候选列表中按 filesize + extension 筛一遍；若仍有多于一个候选，再对源文件做完整 md5 比对；md5 也无法区分时返回 `None`。

```mermaid
flowchart TD
    FreeStart(["_free_name(source, wanted)"]) --> Target["target = source.with_name(wanted + suffix)"]
    Target --> Exists{"target.exists() 且 ≠ source ?"}
    Exists -->|否| ReturnOriginal["return target"]
    Exists -->|是| Inc["index += 1"]
    Inc --> Rewrite["target = source.with_name('%s_%d%s' % (wanted, index, suffix))"]
    Rewrite --> Exists
    DigestStart(["_file_digest(path)"]) --> MakeMD5["hashlib.md5()"]
    MakeMD5 --> ReadLoop["iter(lambda: handle.read(1<<20))"]
    ReadLoop --> Update["digest.update(chunk)"]
    ReadLoop --> DoneChunks{"读完 ?"}
    DoneChunks -->|否| Update
    DoneChunks -->|是| TryExcept{"是否 OSError ?"}
    TryExcept -->|是| EmptyDigest["return ''"]
    TryExcept -->|否| Hex["return digest.hexdigest()"]
```

**图表来源**
- [zlibrary_download_manager.py:60-70](file://zlibrary_download_manager.py#L60-L70)
- [zlibrary_download_manager.py:366-385](file://zlibrary_download_manager.py#L366-L385)

**小节来源**
- [zlibrary_download_manager.py:60-70](file://zlibrary_download_manager.py#L60-L70)
- [zlibrary_download_manager.py:366-385](file://zlibrary_download_manager.py#L366-L385)

### _apply_name 与 naming 冲突处理的变化

`_apply_name` 是本轮改动中与“命名失败”语义相关最集中的方法。

| 输入情况 | 旧行为 | 当前行为 |
|---|---|---|
| `source.stem == wanted` 且非 placeholder | `already`，不改名 | 相同：`already`，只写 `name_fixed=ok` |
| `source.stem == wanted` 且是 placeholder | `renamed` 或 `failed` 分支的某种结果 | 直接返回 `unknown`，并把 `name_fixed` 置为空，以便下次重新判定 |
| 目标名被占用 | 直接 `OSError` → `failed` | 改调 `_free_name` 追加 `_1`、`_2`……直到空位 |
| 追加后仍等于源路径（上一轮已经加过序号） | — | 直接用原 stem 写入 `unknown`，本轮不再动 |
| `source.replace(target)` 抛 `OSError` | `failed` | 仍是 `failed`，但只有 OS 拒绝时才会走到这里 |
| 正常完成 | `renamed` | 正常完成，placeholder 情况下返回 `unknown` |

**关键点**：`fix_names` **不再把“目标名被占用”视为失败**。目标名被占用时，它在扩展名前追加 `_N` 递增序号，直到找到空位；`_1` 到 `_N` 各自的计数互不影响，因此同一个源文件名即使出现多个副本也不会互相跳号。只有真的被操作系统拒绝（例如权限不足、路径过长）才会落 `failed`。

对于 placeholder 名称（即以 `(%s)` 结尾的形式，参见 `UNKNOWN_AUTHOR`），方法总是返回 `unknown`。这包括三种情形：源名本就符合预期但属于占位形式；目标名经 `_free_name` 调整；以及最终因 `_resolve_candidate` 返回 `None` 而由 `_fix_group` 用 `source.stem` 走 `book_filename(stem, [])` 生成的 `标题 (Unknown)`。

**W016 对 `IndexedFileRecord` 与 `files` 表的核查结论**：

- `zlibrary_download_manager.py` 通过 `zlibrary_download_store.update_download` 的 `**fields` 机制按需写入 `name_fixed`、`error`、`name`、`path`、`book_url` 五个字段。
- 这些字段落在 `downloads` 表中，与 `IndexedFileRecord`、`files` 表无关；`DownloadManager` 不会向这两个对象或表写任何数据。
- `_apply_name` 与 `_fix_group` 只通过 `store.update_download(self.db_path, row["id"], **fields)` 修改下载记录，不触碰 `IndexedFileRecord` 实例。
- 因此 `IndexedFileRecord` 的字段与 `files` 表在 `fix_names` 流程中**不受影响**。若要追踪改名效果，应查看 `downloads` 表的 `name`、`path`、`book_url` 与 `name_fixed`、`error` 列。

```mermaid
flowchart TD
    Apply(["_apply_name(rows, source, wanted, state, error, book_url)"]) --> Placeholder{"wanted 以 (%s) 结尾 ?"}
    Placeholder -->|是| SameStem["source.stem == wanted ?"]
    Placeholder -->|否| SameStem
    SameStem -->|是| MarkUnknownOrAlready["标记 unknown 或 already"]
    SameStem -->|否| Free["target = _free_name(source, wanted)"]
    Free --> StillSame{"target == source ?"}
    StillSame -->|是| UseOldStem["用原 stem 写 name，返回 unknown 或 already"]
    StillSame -->|否| Replace["try: source.replace(target)"]
    Replace --> OsErr{"OSError ?"}
    OsErr -->|是| MarkFailed["标记 failed，保留原文件"]
    OsErr -->|否| MarkUpdated["标记 original state，写入新 name/path/book_url"]
    MarkUpdated --> ResultUnknown{"is placeholder ?"}
    ResultUnknown -->|是| Unknown["返回 unknown"]
    ResultUnknown -->|否| Renamed["返回 renamed"]
```

**图表来源**
- [zlibrary_download_manager.py:366-385](file://zlibrary_download_manager.py#L366-L385)

**小节来源**
- [zlibrary_download_manager.py:366-385](file://zlibrary_download_manager.py#L366-L385)
- [zlibrary_download_store.py:34-60](file://zlibrary_download_store.py#L34-L60)
- [tests/test_zlibrary_download_manager.py:831-858](file://tests/test_zlibrary_download_manager.py#L831-L858)

### local_matches 与 local_stems 的行为要点

`local_matches(items, root=None)` 与 `local_stems(root=None)` 是静态友好的轻量匹配工具，不应把它们当成下载器：

| 关注点 | 行为 |
|---|---|
| 输入形态 | `{key, title, authors}` 列表；缺字段项直接跳过 |
| 命名规则 | `book_filename(title, authors)` 生成的 stem |
| 目录定位 | root 为 None 时通过 `ZlibClient.resolve_download_dir(None)` 解析 |
| 扫描范围 | `rglob("*")` 递归所有文件，只取 `stem`，不关心扩展名 |
| 未命中语义 | 不命中旧文件名的书籍不视为已本地下载，返回空 key |
| 空目录语义 | 目录不存在时返回空 `set`，进而返回空 key 列表 |
| 返回值 | 匹配条目的 key 字符串列表，去重由各 stem 的自然顺序决定 |
| 用途 | 站点书单下载时的“已本地”判定，不是下载结果统计 |

测试覆盖了关键边界：中文作者数组、作者数组为空、嵌套子目录、文件名未按「标题 (作者)」规则、文件完全不存在、key 或 title 缺失、空目录。这些用例共同证明：**命名规约是匹配的唯一依据**，旧的裸书名文件不会触发匹配。

**小节来源**
- [zlibrary_download_manager.py:491-517](file://zlibrary_download_manager.py#L491-L517)
- [tests/test_zlibrary_download_manager.py:881-909](file://tests/test_zlibrary_download_manager.py#L881-L909)

### 前端轮询与错误处理建议

`api.ts` 中的 `zlibRequest` 会把非 2xx 响应转换为统一信封。下载控制台应按以下顺序处理：

1. 先判断 `ok` 是否为假，并展示 `error.code` 与 `error.http_status`。
2. 再对 `failed` 状态项展示持久化的 `error.message`。
3. 对 `done` 和 `reused` 展示 `path`、`bytes_done`、`bytes_total`。
4. 对 `downloading` 动态渲染进度与 `formatSpeed` 计算的 `bytes_per_second`。
5. 对 `queued` 保留排队指示器。
6. 重试成功后根据 `payload.retried` 更新状态提示；停止成功后根据 `payload.stopped` 展示已停止编号，而不是仅显示成功。
7. `intervalText` 的合法性检查只在前端进行，服务端不提供“自动间隔参数”；`retryDownloads()` 仍是无参或带 `id` 的重试端点。
8. “停止定时重试”仅清除浏览器定时器，不会向后端发送额外的 stop 请求。

`DownloadsPage.tsx` 当前还满足两个交互约定：无失败项时禁用重试按钮，按钮文案在存在失败项时为“重新下载失败项（N）”，否则为“重新下载失败项”；当有任务处于活跃状态时自动以 1 秒间隔轮询，空闲后停止后台轮询。

**小节来源**
- [frontend/src/DownloadsPage.tsx:1-314](file://frontend/src/DownloadsPage.tsx#L1-L314)
- [frontend/src/api.ts:180-209](file://frontend/src/api.ts#L180-L209)
- [web_api.py:43-73](file://web_api.py#L43-L73)

## 依赖关系分析

| 上游符号 | 提供方 | 用途 |
|---|---|---|
| `store.fetch_downloads` | zlibrary_download_store | 查询下载记录，支持按状态过滤 |
| `store.insert_download` | zlibrary_download_store | 插入 `queued` 记录，支持 `book_url`、`name_fixed`、`book_id`、`title`、`authors` |
| `store.update_download` | zlibrary_download_store | 更新状态、路径、字节数、错误信息与 `name_fixed` |
| `store.clear_finished_downloads` | zlibrary_download_store | 清空非活跃记录 |
| `store.clear_completed_downloads` | zlibrary_download_store | 仅清成功记录 |
| `store.get_download_db_path` | zlibrary_download_store | 定位 SQLite 数据库路径 |
| `store.count_active_downloads` | zlibrary_download_store | 按活跃状态集合计数 |
| `store.ACTIVE_STATUSES` | zlibrary_download_store | 定义活跃状态集合 |
| `store.reset_name_marks` | zlibrary_download_store | 清空所有 `name_fixed != ''` 的记录 |
| `env_config.clamp_concurrency` | env_config | 限制最大并发值 |
| `env_config.load_zlibrary_env` | env_config | 读取 `download_concurrency` 等 |
| `zlibrary_async_const.ZlibConfigError` | zlibrary_async_const | 配置或参数校验失败 |
| `zlibrary_async_const.DOMAIN_CHOICES` | zlibrary_async_const | 域名白名单 |
| `zlibrary_async_const.EAPI_DOWNLOADED_PATH` | zlibrary_async_const | 站点已下载书目 EAPI 路径常量 |
| `zlibrary_async_const.book_filename` | zlibrary_async_const | 生成「标题 (作者)」名称 |
| `zlibrary_async_const.NAME_TAIL` | zlibrary_async_const | 允许一层嵌套括号的标题尾缀正则 |
| `zlibrary_download_manager.resolve_download_target` | zlibrary_download_manager | 供 web_api 做预校验 |
| `zlibrary_download_manager.sanitize_subdir` | zlibrary_download_manager | 供 web_api 做预净化 |
| `ZlibClient.download_book` | zlibrary_async | 实际下载书籍 |
| `ZlibClient.get_limits` | zlibrary_async | 查询剩余下载配额 |
| `ZlibClient.downloaded_books` | zlibrary_async | `fix_names` 的书目回退来源 |
| `ZlibClient.get_by_id` | zlibrary_async | `fix_names` 的书站元信息来源 |
| `ZlibClient.resolve_download_dir` | zlibrary_async | `local_stems` 的默认目录位置 |

```mermaid
graph LR
    Downloader["zlibrary_download_manager"] --> Store["zlibrary_download_store"]
    Downloader --> Config["env_config"]
    Downloader --> Const["zlibrary_async_const"]
    Downloader --> Booklist["zlibrary_booklist_workflow.safe_filename"]
    Downloader --> Async["zlibrary_async.ZlibClient"]
    Async --> Transport["zlibrary_transport.Transport"]
    Async --> EapiPath["EAPI_DOWNLOADED_PATH"]
    Transport --> Curl["CurlTransport"]
    Curl --> Identity["IDENTITY_HEADERS<br/>Accept-Encoding: identity"]
    Api["web_api"] --> Downloader
    Frontend["frontend/src/DownloadsPage"] --> ApiModule["frontend/src/api"]
    Frontend --> Retry["POST /api/zlib/downloads/retry"]
    Frontend --> Stop["POST /api/zlib/downloads/stop"]
    Frontend --> Local["POST /api/zlib/local-downloads"]
    Frontend --> FixName["POST /api/zlib/downloads/fix-names"]
    Frontend --> AutoRetry["intervalText / autoRetry<br/>定时器与 toggleAutoRetry"]
```

**图表来源**
- [web_api.py:1-73](file://web_api.py#L1-L73)
- [web_api.py:577-617](file://web_api.py#L577-L617)
- [zlibrary_download_manager.py:1-20](file://zlibrary_download_manager.py#L1-L20)
- [zlibrary_async_const.py:11-24](file://zlibrary_async_const.py#L11-L24)
- [zlibrary_transport.py:1-46](file://zlibrary_transport.py#L1-L46)
- [frontend/src/DownloadsPage.tsx:1-10](file://frontend/src/DownloadsPage.tsx#L1-L10)

**小节来源**
- [web_api.py:1-73](file://web_api.py#L1-L73)
- [zlibrary_download_manager.py:1-20](file://zlibrary_download_manager.py#L1-L20)
- [zlibrary_async_const.py:11-24](file://zlibrary_async_const.py#L11-L24)

## 性能考量

- **并发粒度仍由信号量控制**：只有进入信号量后的任务才会持有客户端、准备路径并发起下载。大量排队项不会同时创建大量任务。
- **每个信号量槽位只有一个下载连接**：`limit` 已是完整的连接规模估算。不要把过去“`limit × threads`”的计算方式误用到当前版本。
- **`set_limit` 会重建信号量**：频繁调用会造成原有信号量被丢弃，但没有即时回收正在运行的通道。建议只在明确需要变更并发度时调用。
- **`set_threads` 不再存在**：如需调整连接规模，直接改用 `set_limit(new_value)`。
- **配额检查具备 60 秒缓存**：`_quota_exhausted` 把 `get_limits()` 的结果保存到 `self._quota`，窗口内不再重复发起远程账户查询。
- **配额扣减仅针对实际写入**：只有 `reused=false` 的真实写入才调用 `_spend_quota()`。
- **快照的复杂度接近 O(N)**：它必须读取全部历史下载记录并对每条尝试访问 `_live`。长期累积大量已完成且未清理的记录会影响读取性能。
- **`clear_finished` 可降低快照成本**：它删除不在活跃状态的记录，但保留活跃项。适合定期清理，不应与长时间运行的下载窗口冲突。
- **内存记录以主键字典形式存在**：`_live` 与 `_tasks` 都按 `record_id` 索引，查找时间复杂度约为常数。
- **任务集合保证去重回调**：`add_done_callback(task.discard)` 能避免任务结束后重复清理；`_tasks.pop(key, None)` 在无记录时也不抛错。
- **速度窗口降低采样开销**： `_progress` 只对每 0.5 秒以上的增量做一次浮点除法。
- **重试操作不直接重新执行下载**：`retry_failed()` 只是删除残留 `.part` 文件、重置记录并重入队列。
- **`stop` 的 gather 会阻塞当前处理器直到目标任务结束**：对长事务进行逐条停止时，连续调用的 stop 之间会依次等待，因此更适合单次调用全停或指定单个 id。
- **Identity 响应可能提高缓存命中率**：固定 `Accept-Encoding: identity` 的请求通常不会被二次压缩，便于中间代理和 CDN 共享相同下载令牌的响应体。
- **`Content-Length` 缺失会降低进度体验**：没有 `Content-Range` 或 `Content-Length` 时，`total` 可能为 0；前端仍可依赖最后一次 `on_progress(total)` 提供近似总数，但不能假定它来自分段总长度推断。
- **失败响应不会留下半成品**：`BaseException` 分支会在退出前删除 `dest.name.part`。
- **`local_matches` 的时间成本约为 O(S + F log F)**：S 是条目数，F 是下载目录下的文件数。`rglob` 一次遍历所有文件，匹配阶段使用集合查找，是线性扫描。
- **`local_matches` 不做网络请求**：它只依赖本地磁盘，因此可用于频繁调用。
- **`fix_names()` 的文件组数是实际站点请求的上限**：同一目录下的多文件会分别请求站点，同路径的重复记录只共享一个 `group`，因此同一文件不会产生多余的站点查询。
- **站点书目索引一轮只请求一次**：`_index()` 用 `_author_index_task` 缓存 Future，因此一批书籍的批量检查只会调用一次 `client.downloaded_books()`。
- **元信息查询共享下载信号量**：`_metadata_name` 使用 `async with self._semaphore`，避免因改名阶段的并发请求突破配置的并发上限。
- **`already` 分支不触碰文件时间戳**：`already` 只写 `name_fixed=ok`，不调用 `source.replace`，因此不会改变 mtime。
- **`fix_names()` 的分组与 `gather` 意味着目录越多，潜在并发越高**：如果每个文件都在独立目录，组的数量可能非常大，此时应评估站点接口的 QPS。
- **`_file_digest` 用 1MB 分块读取完整文件**：对大体积电子书做整文件 md5 会有明显 IO 成本，但它只在 filesize + extension 都无法区分候选时才执行，且 `OSError` 会降级为空摘要，不会阻断整轮。
- **`_free_name` 的 while 循环只做路径判断**：`exists()` 是 syscall，序号通常只有 0 或 1 个，极端情况下才会退化到较高计数。
- **`_index()` 一旦失败会传播异常**：若 `author_index` 抛出 `Exception`，Future 会带着异常传递给后续 `await`，因此 `exception` 路径仍会使对应组落到 `unknown`。
- **`downloaded_books()` 默认最多产生约 60 次站点请求**：`max_pages=60` 与 `limit=200` 是容量上限；实际页数由响应中的 `pagination.next` 决定，最后一页返回 0 后即可停止。
- **每次翻页之间都有 pause 休眠**：默认 `pause=0.4` 秒，对大规模目录可换成 `0.0` 以提升吞吐，但要考虑目标站点的频率限制。
- **`downloaded_books()` 不做去重与归一化**：`title`、`author`、`extension`、`filesize` 全部透传；同一本书的不同版本会形成多条记录，消费者需自行决定是否合并。
- **`candidates` 用 `href`/`id` 做整条去重**：同一本书的重复条目不会累加到候选列表，从而避免 md5 与作者比对工作翻倍。
- **`PREFIX_MIN_KEY = 12` 防止短词误命中**：标题 key 长度不足 12 时不走前缀匹配，避免诸如“红”这样的单字命中大量同名条目。
- **`_distinct_authors` 只计数不同作者，不计人数**：一位作者的多种写法仍算 1，多位作者混排只取其 first-listed 值，因此比较稳定。
- **`enqueue` 的新三列写入是纯内存操作**：`book_id`、`title`、`authors` 只在 `insert_download` 时通过 `_COLUMNS` 对齐并一次性插入；后续 `update_download` 不会重复回填。
- **旧库补齐只在 `_connect` 时发生一次**：同一进程内的多次 `insert_download` / `fetch_downloads` 会复用同一个 connection 对象，因此 `ALTER TABLE ... ADD COLUMN` 只真正执行一次。
- **`insert_download` 的 values 推导是 O(C)**：`_COLUMNS` 有 16 列，逐 key 推导默认值的时间成本很小，可忽略。
- **入队阶段的一次性命名使下载阶段减少计算**：`book_filename(hint, authors)` 与 `final_name` 只计算一次；重试失败项时不再重新调用命名函数。
- **`downloaded_by_id(domain)` 使用 AUTHOR 缓存**：同一批次内只有“缺少作者但有书号”的条目才会触发站点书目请求，命中后结果按 `domain` 与 TTL 复用。
- **前端定时器按毫秒计时**：`setInterval(seconds * 1000, ...)` 对浮点秒数同样生效，但 JavaScript 定时器分辨率有限，实际间隔可能存在少量偏差。
- **关闭定时器不会取消正在执行的 HTTP 重试**：`autoRetry` 变为 `false` 后，正在 `retryDownloads` 内部的 `setBusy`、`setStatus`、`await load()` 仍会正常运行；这只是阻止下一次调度。
- **`autoRetry` 为 `false` 时 `intervalText` 才启用**：输入框被禁用后，用户不能再修改间隔，直到再次点击“停止定时重试”或页面重新挂载。

## 故障排查指南

| 现象 | 可能原因 | 诊断要点 | 修复方向 |
|---|---|---|---|
| 入队后立即失败，错误为“缺少下载入口” | `link` 为空或已被空格过滤 | 检查请求 payload 的 `link` 是否为空对象 | 补齐有效链接 |
| 错误提示“下载入口域名不在白名单内” | 完整 URL 的主机名不在 `DOMAIN_CHOICES` | 确认 `zlibrary_async_const.DOMAIN_CHOICES` 与当前站点 | 修正域名或使用镜像前缀 |
| 错误提示“只允许 /dl/ 形式的下载入口” | 完整 URL 路径不以 `/dl/` 开始 | 检查完整下载链接的 path 段 | 使用符合规则的镜像前缀 |
| 错误提示“下载 token 不能包含路径分隔符” | token 中出现 `/`、`\` 或 `..` | 检查 `link` 是否混入了路径 | 使用裸 token |
| 下载很快失败，日志包含“当日下载配额已用尽” | 缓存窗口的 `daily_remaining <= 0` | 查看账户日配额与 `_quota` 缓存 | 等待配额刷新或更换账号 |
| 配额查询失败但下载仍继续 | `_quota_exhausted` 抛错时返回 `False` | 查看账户接口可用性 | 修复账户网络或重试 |
| 服务重启后残留下载记录 | 上一次崩溃或未关闭服务 | 首次启动会把这些记录改为 `failed` | 检查 `mark_interrupted` 执行结果 |
| 停止服务后记录变为“任务已取消” | `shutdown()` 取消了待处理任务 | 正常关闭流程会触发此状态 | 属于预期行为 |
| 停止后记录变为“已停止下载（不保留进度）” | `stop()` 触发了 `CancelledError` 分支 | 状态应为 `failed` 且 `bytes_done=0` | 属预期行为 |
| 停止指定编号失败，报错“编号 … 已经不在下载队列里” | 该 id 当前不在 `self._tasks` 中 | 检查记录是否仍在 `downloading` 且未被任务结束清理 | 使用无参的全局停止端点 |
| 重试指定编号失败，报错“只有失败的记录可以重试” | 目标记录状态已是 `done` 或 `reused` | 检查失败项数量 | 先让任务失败再重试 |
| 快照中正在下载的字节数为零 | 记录未完成 `_run` 或进程未加载该任务 | 检查状态是否为活跃且 `_live` 是否命中 | 稍后再次轮询 |
| 速度列始终显示 `—` | `record.status !== 'downloading'` | 查看后端返回的 status | 等待任务进入下载中状态 |
| 清理后仍有下载记录 | `clear_finished` 只清理非活跃状态 | 确保无任务处于 `queued` 或 `downloading` | 等待任务结束或排除活跃项 |
| 重试失败项后仍残留 `.part` 文件 | `path` 和 `name` 都不可用，或底层删除抛 OSError | 检查 `_drop_temp_file` 的 `base` 推导 | 手动清理目标目录 |
| 后端实际连接数高于预期 | 当前连接数就是 `limit` | 核对 `DownloadManager.limit` | 降低 `download_concurrency` |
| 调用 `set_threads()` 失败 | 该方法已从 `DownloadManager` 移除 | 改用 `set_limit(...)` | 调整为新的 API |
| 下载失败并提示“DiamWall 挑战后仍无法下载” | 挑战求解成功但未得到 200 | 检查 `_solve_challenge` 与响应状态 | 核查站点防护策略或重试 |
| 下载失败并提示“下载入口返回的是页面而不是文件” | 首个 chunk 以 `<` 开头 | 检查最终链接是否真正指向下载令牌 | 确认 token 与镜像前缀正确 |
| 下载成功但进度条无法到达 100% | 服务端未发送 `Content-Length` | `total` 可能为 0 | 以最后一次 `on_progress(total)` 为准 |
| 速度慢或带宽利用率低 | 当前是单连接顺序写入 | 检查 `limit` 是否过小 | 增大 `download_concurrency`，不要误传不存在的 `threads` |
| `bytes_per_second` 在已完成行上为旧值 | `snapshot()` 只会覆盖 `_live` 中存在的行 | 已完成记录不在 `_live` 中 | 接受数据库中的原始值 |
| 本地匹配结果始终为空 | 文件名未按「标题 (作者)」规则保存 | 核对 `book_filename(title, authors)` 的输出 | 先用 `fix_names()` 还原名称 |
| `local_matches` 返回了意料之外的 key | 同 stem 的所有 key 都会命中 | stem 不含扩展名，同名不同作者仍匹配 | 确保 titles 与作者一致 |
| `local_stems` 返回空集合 | 默认目录不存在 | 检查 `ZlibClient.resolve_download_dir` 的实际位置 | 传入正确的 root 路径 |
| `fix_names().checked` 为零 | 没有 `done`/`reused` 且 `name_fixed != ok` 的记录 | 检查 `name_fixed` 列状态 | 先完成下载或重置标记 |
| `fix_names().skipped` 很高 | 记录 `path` 为空、文件已被删除，或站点下载历史整轮没拉到 | 检查 `path` 是否与磁盘一致 | 清理过期记录、补全路径、或确保 `downloaded_books` 可达 |
| `fix_names().unknown` 很高 | 站点对不上唯一一本、作者为空，或历史没拉到 | 检查 `book_url` 与站点书目响应 | 补充有效 book 链接、修正作者 |
| `fix_names().already` 很高 | 文件名已经是 `标题 (作者)` | 属正常幂等结果 | 忽略 |
| `fix_names().failed` 很高 | 目标名经 `_free_name` 追加序号后仍被 OS 拒绝 | 检查目标文件是否存在、磁盘权限 | 手动处理冲突或重试 |
| 文件名被自动改成 `X (Unknown).ext` | `_resolve_candidate` 全程无法定位唯一一本 | 核对站点书目里同名条目是否作者各异 | 补充作者或提供准确 book 链接后重试 |
| 文件名旁边出现形如 `X_1.ext`、`X_2.ext` | 目标名被占用，`_free_name` 已追加去重序号 | 检查是否存在同名不同作者副本 | 属预期行为；再次运行会沿用原序号 |
| 站点书目索引反复拉取 | `_author_index_task` 没有被复用 | 确认 `fix_names()` 在同一 event loop 内调用 | 不要在每个条目上另起一次管理器 |
| 修复文件名耗时明显 | 每组都要跨组并发、每组内部又要争用信号量 | 观察 `groups` 数量与站点 QPS | 减少高并发目录数量 |
| `downloaded_books()` 只返回第一页 | `page` 被赋值为非数字或非递增值 | 检查站点返回 `pagination.next` 的类型 | 确认 `_json_object` 能解析 pages 字段 |
| `downloaded_books()` 超过 max_pages 提前停止 | 页码一直非零，实际末页返回 0 的条件未满足 | 核对 `page = int((pagination or {}).get("next") or 0)` | 调整 `max_pages` 或检查响应结构 |
| 站点书目翻页过快导致限速 | 调用方使用默认 `pause=0.4` 但在高频循环中仍I will complete the remaining sections of the document, continuing from the truncated `故障排查指南` table.

<docs>
| 站点书目翻页过快导致限速 | 调用方使用默认 `pause=0.4` 但在高频循环中仍显密集 | 对比测试中使用的 `pause=0.0` 模式 | 在大批量场景上调高 pause 或限制并发 |
| `author_index()` 返回 `None`，但账户确实有书 | 客户端未登录、`pagination`/`books` 结构变化或解析抛错 | 检查 `NoProfileError`、`ParseFailed` 与站点响应 | 确保 `login()` 成功；必要时改用 `EAPI_PROFILE_PATH` 路径调试 |
| `_index()` 的 Future 抛出异常 | 首次 `author_index()` 失败后会带着异常广播给后续 await | 观察是否有未处理的 `CancelledError` 或 `ParseFailed` | 包裹调用方，使其回退到 `unknown` |
| `_resolve_candidate` 对同名书迟迟不命中 | 三条路径（作者、filesize+ext、md5）全部无法收敛 | 检查站点 `extension`/`filesize` 是否缺失 | 补齐站点数据后重试 |
| `_file_digest` 返回空字符串 | 文件在遍历时被移走或抛 `OSError` | 观察 `_fix_group` 是否走了 `unknown` | 检查目标目录一致性 |
| owner/IndexefFileRecord 相关日志出现 | 本模块不写 `IndexedFileRecord` 与 `files` 表 | 检查调用栈中是否混入了其他组件 | 改名效果应看 `downloads.name_fixed` |
| 旧库查询返回 None 或 KeyError | 没有用新版本的 `_connect` 打开数据库 | 确认使用的是 `store.get_download_db_path()` 返回的 Path | 不要自行硬编码 SQLite 连接 |
| 老版本 `downloads.sqlite3` 插新列失败 | 旧列没有 NOT NULL DEFAULT 值 | 检查 `_ADDED_COLUMNS` 声明 | 由 `ALTER TABLE ... ADD COLUMN TEXT NOT NULL DEFAULT ''` 补齐 |
| `enqueue` 的 book_id/title/authors 都是空串 | 入队项是普通字符串或未携带字典字段 | 检查调用方 payload 的 `book_id`、`title`、`authors` | 提供含这三个字段的 entry |
| `test_old_database_grows_the_missing_columns` 失败 | `_ADDED_COLUMNS` 与 PRAGMA 行为不一致 | 打印 `PRAGMA table_info(downloads)` | 确认五列都已补齐 |
| 快照里没有 `book_id` / `title` / `authors` | 记录来自老库且从未被 `update_download` 覆盖 | 用 `fetch_downloads` 直查 | 由 `_connect` 补齐；如需填充数据需重新插入 |
| `update_download` 静默丢字段 | 传了 `_COLUMNS` 之外的键 | 检查字段名拼写 | 只写 `status`、`name`、`path`、`book_url`、`name_fixed`、`error`、`book_id`、`title`、`authors` |
| “定时重试”输入非正数时被拒绝 | `intervalText` 不匹配 `^\d+(\.\d+)?$` 或 `seconds <= 0` | 状态栏显示“间隔秒数要填大于 0 的数字…” | 输入 `1` 到 `999999` 之间的整数或浮点数 |
| 点击“停止定时重试”后定时器仍在运行 | effect 的清理函数未被执行 | 检查组件卸载顺序或 `autoRetry` 变为 `false` 的路径 | 刷新页面验证；浏览器开发者工具的 Timers 面板可辅助定位 |
| 定时器间隔和预期不符 | JavaScript 以毫秒为单位 `seconds * 1000` | 检查 `intervalText.trim()` 的最终数值 | 前端不支持负数、小数点以外的字符以及科学计数法 |
| 开启定时重试后立即多请求一次 | `toggleAutoRetry` 在校验通过后直接调用 `void retry()` | 属正常设计：第一次立即生效，而不是再等 N 秒 | 把 N 设为希望的第一次触发时间 |
| 切换路由后定时器仍残留 | `useEffect` 的 cleanup 会在依赖变化时清除上一次的 `setInterval` | 检查 effect 的 `[autoRetry, intervalText]` 依赖数组 | 当前实现通过 `clearInterval` 保证退出时清理；若手动在 effect 外挂定时器，可能泄漏 |
| 长标题在落盘文件名中再次被截断 | `download_book` 的 `final_name` 为空，或下载器没有沿用入队命名 | 核对 `_spawn` 第三个参数是否为记录 `name` | 该逻辑位于 `_run` → `client.download_book(final_name=...)` 的参数传递链 |

**本节来源**
- [zlibrary_download_manager.py:34-55](file://zlibrary_download_manager.py#L34-L55)
- [zlibrary_download_manager.py:157-217](file://zlibrary_download_manager.py#L157-L217)
- [zlibrary_download_manager.py:221-311](file://zlibrary_download_manager.py#L221-L311)
- [zlibrary_download_manager.py:288-400](file://zlibrary_download_manager.py#L288-L400)
- [zlibrary_download_manager.py:491-517](file://zlibrary_download_manager.py#L491-L517)
- [zlibrary_download_manager.py:60-70](file://zlibrary_download_manager.py#L60-L70)
- [zlibrary_async.py:333-353](file://zlibrary_async.py#L333-L353)
- [zlibrary_transport.py:160-272](file://zlibrary_transport.py#L160-L272)
- [frontend/src/DownloadsPage.tsx:1-314](file://frontend/src/DownloadsPage.tsx#L1-L314)
- [zlibrary_download_store.py:14-160](file://zlibrary_download_store.py#L14-L160)

## 结论

`DownloadManager` 实现了清晰的“入队即返回”异步下载队列模型，并在此基础上补充了失败重试、单编号重试、任务停止、并发上限调整、0.5 秒速度快照与轻量配额缓存等多项能力。它把持久化、并发控制、生命周期恢复、失败重试和实例级配额窗口整合为一个自描述性强的管理器，并通过 `lifespan` 与 FastAPI 应用生命周期衔接。

本轮更新主要做了三件事：一是把入队元信息从“只有链接与 hint”扩充为包含 `book_id`、`title`（原始标题）、`authors`（作者数组 JSON）三列；二是对历史库做无侵入的自动补齐，同时收紧作者消歧时唯一性的判断语义；三是把最终文件名在入队阶段一次性计算清楚，通过新签名的 `_spawn` 传入 `_run` → `download_book(..., final_name=...)`，让下载环节不再重复截断标题，并把已成型名称原样复用到失败重试路径。

这些变更配套修改了名字解析策略：`NAME_TAIL` 允许一层嵌套括号，使 `John Langan & Paul Tremblay (ed)` 不被误拆成多个括号块；`shorten_title` 只对截断前的标题主体应用 64 字上限，避免 `X (余华)` 这类合法尾缀再次被识别和替换，从而消除 `… (Ge… (Unknown))` 与 `X (余华) (余华)` 两类旧缺陷。前端则新增 `intervalText` / `autoRetry` 两个状态驱动的定时重试区间控件，按正则校验后每 `seconds * 1000` 毫秒调度一次后端 `POST /api/zlib/downloads/retry`，直到用户点击“停止定时重试”为止。

- `enqueue()` 的字典分支会依次取出 `link`、`filename_hint`、`authors`、`book_ref`、`book_id`、`title`；`authors` 经由 `all_authors(...)` 标准化，三者都随 `insert_download(**fields)` 落到 `downloads` 表。
- 未提供时，`book_id` 与 `title` 为空字符串，`authors` 为 `"[]"`；这些值不会参与 `book_filename` 的命名推导。
- 若条目缺少作者，但有 `book_id` 或书链接，`downloaded_by_id(domain)` 会被本批内共用调用一次以回填作者。
- `_ADDED_COLUMNS` 在 `_connect` 时按 PRAGMA 比对，缺列即 `ALTER TABLE ... ADD COLUMN TEXT NOT NULL DEFAULT ''`，因此任何版本的历史库都能无缝升级到新列。
- `_distinct_authors` 仍以候选列表里的第一位作者数量为判据；≤ 1 时视为确定归属，`_resolve_candidate` 据此跳过 filesize/md5 分支。
- `_free_name` 在目标名被占用时于扩展名前追加 `_1`、`_2`……直到空位，每个书名各自从 1 数起；只有操作系统真正拒绝时才落 `failed`。
- `_apply_name` 对 placeholder 名称返回 `unknown` 而非 `failed` / `renamed`，并把 `name_fixed` 置空保留后续重判机会。
- `name_fixed` 列由 `already` / `renamed` 置为 `ok`；`unknown`、`skipped`、`failed` 置为空字符串，以便用户下次重试。
- 站点书目索引在本轮 `fix_names()` 中只拉取一次；元信息查询共享下载信号量。
- 站点书目回退调用 `ZlibClient.downloaded_books()`，默认 `limit=200`、`max_pages=60`、`pause=0.4`，路径常量是 `EAPI_DOWNLOADED_PATH`。
- `downloaded_books()` 返回原始条目列表，不进行去重、扩写扩展名或改写作者串；消费者可自行按 `title` + `author` 做键值映射。
- 枚举器在 `pagination.next` 归零或达到 `max_pages` 后结束，不会因为 Python 的默认 `bool(int)` 陷阱陷入死循环。
- `first_listed_author` 与 `title_key` 仍把站点侧返回的逗号分隔作者串作为索引值；多作者消歧以不同 `author` 键的数量为判定依据，而非作者人数。
- 所有下载状态与前端交互契约（`queued` / `downloading` / `done` / `reused` / `failed`，`POST /api/zlib/downloads/retry`、`/api/zlib/downloads/stop`、`/api/zlib/local-downloads`、`/api/zlib/downloads/fix-names`）保持不变。
- 本模块通过 `store.update_download(**fields)` 修改 `downloads` 表的 `name`、`path`、`book_url`、`name_fixed`、`error`、`book_id`、`title`、`authors` 列，**不触及 `IndexedFileRecord` 与 `files` 表**。
- 生产环境下如需使用 `book_id` 或 `title` 检索，请依赖 `_connect` 的旧库补齐逻辑；不要在代码路径里直接执行 `SCHEMA` 建表后再写新列，否则这两列会丢失。

在生产使用中，应先确定 `DownloadManager.limit` 的真实连接规模，再进行批量入队；在入队时尽量附上 `book_id`、`title`、`authors`，以便未来对记录做检索与消歧。保持 `clear_finished()` 定期清理，结合前端对 `/api/zlib/downloads` 的轮询实现实时进度与速度显示，并在出现失败时使用重试按钮集中重新入队；对运行中的任务优先使用按编号的 `stop` 精准取消，避免误伤同批的其他任务；如确实要调大连接上限，请调用 `set_limit`，而不要再寻找已经不存在的 `set_threads`。站点书单方面，使用 `POST /api/zlib/local-downloads` 快速判定哪些条目已本地存在，并使用 `POST /api/zlib/downloads/fix-names` 在首次同步时对历史记录统一恢复权威名称；若改名结果显示大量 `unknown` 或 `skipped`，应手工补充 `book_url` 或作者信息，而不是期待程序自动抉择；若发现文件名旁边出现 `X_1.ext` / `X_2.ext`，说明目标名曾被占用，属预期行为。

对 `downloaded_books()` 的大规模遍历建议固定较小的 `limit` 并配合有意义的 `pause`；若确认站点对页级请求频率宽容，测试场景可传入 `pause=0.0`，生产场景不建议完全取消休眠。对于长标题或带作者括号的记录，可以放心依赖入队时的一次性命名：`Mysterious Creatures A Guide to Cryptozoology, 2 Volume Set (George M. Eberhart)` 与 `Creatures Thirty Years of Monsters (John Langan & Paul Tremblay (ed))` 都会原样进入 `downloads.name`，落盘与重试也复用该成品名。

**本节为总结性内容，不直接分析具体代码行**

## 附录：入队契约、定时重试、重试端点与状态机说明

### 入参契约

前端 `DownloadBar.tsx` 调用 `queueDownloads`，该函数位于 `frontend/src/api.ts`，使用 `zlibRequest` 向 `/api/zlib/download` 发送 JSON。

| 字段 | 后端期望类型 | 是否必填 | 含义 |
|---|---|---|---|
| `link` | 字符串 | 单选模式必填 | 单个下载入口或 token |
| `filename_hint` | 字符串 | 可选 | 作为记录的 `name` |
| `items` | 数组或对象数组 | 多选模式必填 | 批量入队，每项至少含 `link` |
| `subdir` | 字符串 | 可选 | 下载子目录名称 |
| `domain` | 字符串 | 可选 | 指定镜像域，用于生成 Zlib 客户端 |

当未传 `items` 时，后端会把它包装成单条目。此时 `items` 为空数组、`items` 中的某个项缺少 `link`，或 `link` 全为空白，都会抛出配置错误并被 `zlib_failure` 转换为带 `code`、`message`、`http_status` 的错误信封。

入队项的增强字段在当前契约下是非必填的，但强烈建议随卡片一并上传：

| 字段 | 类型 | 空值落库行为 | 典型来源 |
|---|---|---|---|
| `book_id` | 数字或字符串 | 转为 `""`，不触发错误 | 搜索卡片、书目行的 `data-item_id` |
| `title` | 字符串 | 回退到 `filename_hint`；两者都不存在则为 `""` | 站点条目标题 |
| `authors` | 字符串数组或 `{author}` 对象数组 | `all_authors([])` → `"[]"` | 站点作者列表 |
| `book_ref` | 字符串 | `""`，不参与合法性校验 | 站点 `/book/<token>/…` 地址 |
| `filename_hint` | 字符串 | 仅影响 `name` | 前端显示的临时文件名 |

`book_id` 目前不会出现在 `resolve_download_target`、`_spawn`、`_run` 的任何路径上，它的用途是**离线标识**：未来可按它查询站点元信息、去重、导出记录，以及在前端把 `downloads` 表与站点搜索结果串联起来。

### 本地下载检查契约

| 端点 | 入参 | 返回值 |
|---|---|---|
| `POST /api/zlib/local-downloads` | `{ items: [{key, title, authors}] }` | `{ ok: True, keys: [...] }` |

前端 `api.ts.checkLocalDownloads` 负责把 `{ items }` 序列化为 JSON 并交给 `zlibRequest`；`useLocalDownloads` 在收到 `{ ok, keys }` 后转为字符串集合，供站点列表标注“已本地”。

### 重试与停止请求契约

`POST /api/zlib/downloads/retry` 由 `zlib_downloads_retry` 处理：不带 `id` 时调用 `retry_failed()`，带 `id` 时调用 `retry_record(int(id))`；非数字 id 转为 `ZlibConfigError(f"id 需要是编号：{record_id!r}")`。

`POST /api/zlib/downloads/stop` 由 `zlib_downloads_stop` 处理：不带 `id` 时传 `stop(None)`，带 `id` 时传 `stop(int(id))`；非数字 id 同样转换为 `ZlibConfigError(f"id 需要是编号：{record_id!r}")`。

| 字段 | 含义 |
|---|---|
| `ok` | 请求是否被接受 |
| `retried` | 本次真正重新入队的失败记录数量 |
| `ids` | 被重置并重新入队的数据库主键列表 |
| `stopped` | 被取消的目标任务数量 |

前端 `DownloadsPage.tsx` 分别通过 `retryDownloads(id?)` 和 `stopDownloads(id?)` 调用这两个端点，前者以 `status === 'failed'` 的数量作为按钮标题与禁用依据，后者在操作成功后按是否存在 `id` 显示不同的状态文案。

### 修复文件名请求契约

| 端点 | 入参 | 返回值 |
|---|---|---|
| `POST /api/zlib/downloads/fix-names` | 无 | `{ ok: True, checked, renamed, already, failed, skipped, unknown }` |

`web_api.zlib_downloads_fix_names` 通过 `asyncio.to_thread` 把异步的 `manager.fix_names()` 放进线程池执行，以避免长时间占住事件循环。

### 响应契约

| 字段 | 含义 |
|---|---|
| `ok` | 请求是否被接受入队或重试 |
| `ids` | 入队或重试的数据库主键列表 |
| `queued` | 本次成功创建的记录数 |
| `limit` | 当前并发上限 |
| `records` | 下载记录列表 |
| `running` | 当前处于活跃状态的任务数 |
| `download_dir` | 当前目标目录路径 |
| `removed` | `clear_finished` 删除的记录数 |
| `stopped` | `stop` 取消的任务数 |
| `bytes_done` / `bytes_total` | 字节计数器 |
| `bytes_per_second` | 最近 0.5 秒的下载速率 |
| `keys` | `local-downloads` 中本地命中的条目 key 列表 |
| `checked` | `fix_names` 参与的记录总数 |
| `renamed` | 实际重命名的记录数 |
| `already` | 已是正确名称的记录数 |
| `failed` | 重命名被操作系统拒绝的记录数 |
| `skipped` | 无完整路径、文件丢失或站点历史没拉到的记录数 |
| `unknown` | 站点对不上唯一一本、作者为空的历史没拉到所落的占位记录数 |

前端类型定义中已声明 `DownloadStatus`，包括 `queued`、`downloading`、`done`、`reused`、`failed`；`DownloadRecord` 额外声明了可选的 `bytes_per_second?: number`。服务器写入的 `status` 与之一致。

### 前端下载状态机

```mermaid
stateDiagram-v2
    [*] --> Queued : "submit queue 或 retry_failed / retry_record"
    Queued --> Downloading : "server 分配槽位"
    Downloading --> Done : "bytes_done / bytes_total"
    Downloading --> Reused : "reused=true"
    Downloading --> Failed : "配额耗尽 / 网络错误 / 挑战失败"
    Failed --> Failed : "error 字段携带错误码"
    Failed --> Queued : "POST /api/zlib/downloads/retry"
    Downloading --> Stopped : "POST /api/zlib/downloads/stop"
    Stopped --> Failed : "已停止下载（不保留进度）"
    Done --> Done
    Reused --> Reused
```

**图表来源**
- [web_api.py:43-73](file://web_api.py#L43-L73)
- [web_api.py:577-617](file://web_api.py#L577-L617)
- [zlibrary_download_manager.py:157-200](file://zlibrary_download_manager.py#L157-L200)
- [frontend/src/DownloadsPage.tsx:1-314](file://frontend/src/DownloadsPage.tsx#L1-L314)
- [frontend/src/api.ts:180-209](file://frontend/src/api.ts#L180-L209)

### 前端轮询与错误处理建议

`api.ts` 中的 `zlibRequest` 会把非 2xx 响应转换为统一信封。下载控制台应按以下顺序处理：

1. 先判断 `ok` 是否为假，并展示 `error.code` 与 `error.http_status`。
2. 再对 `failed` 状态项展示持久化的 `error.message`。
3. 对 `done` 和 `reused` 展示 `path`、`bytes_done`、`bytes_total`。
4. 对 `downloading` 动态渲染进度与 `formatSpeed` 计算的 `bytes_per_second`。
5. 对 `queued` 保留排队指示器。
6. 重试成功后根据 `payload.retried` 更新状态提示；停止成功后根据 `payload.stopped` 展示已停止编号，而不是仅显示成功。
7. 本地下载检查返回 `{ ok, keys }`，应把 `keys` 转换为字符串集合供站点列表匹配，不要以 `keys` 是否为空作为错误条件。
8. 修复文件名成功后根据 `payload.unknown`、`payload.skipped`、`payload.failed`、`payload.renamed`、`payload.already` 五项分别展示，不再使用 `ambiguous` / `unmatched`。
9. 界面左上角的“定时重试”区间控件属于纯前端逻辑，其 `intervalText` 的正则校验和 `autoRetry` 计时器不会影响后端 API 的 URL 或 POST body。
10. “停止定时重试”只会清空浏览器的 `setInterval` 句柄，不会调用停止下载接口；正在执行的 HTTP 请求仍会完成回调。
11. 关闭定时器前，定时器引用的 `retryRef.current` 始终是最新的 `retry` 引用，因此 `intervalText` 被锁定为 `disabled` 并不影响调度目标。

`DownloadsPage.tsx` 当前还满足两个交互约定：无失败项时禁用重试按钮，按钮文案在存在失败项时为“重新下载失败项（N）”，否则为“重新下载失败项”；当有任务处于活跃状态时自动以 1 秒间隔轮询，空闲后停止后台轮询。

**小节来源**
- [frontend/src/DownloadsPage.tsx:1-314](file://frontend/src/DownloadsPage.tsx#L1-L314)
- [frontend/src/api.ts:180-209](file://frontend/src/api.ts#L180-L209)
- [frontend/src/useLocalDownloads.ts:1-19](file://frontend/src/useLocalDownloads.ts#L1-L19)
- [web_api.py:43-73](file://web_api.py#L43-L73)
- [web_api.py:577-617](file://web_api.py#L577-L617)