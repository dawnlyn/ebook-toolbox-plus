# 并发下载队列与任务管理器（DownloadManager）

<cite>
**本文引用的文件**
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
- [web_api.py](file://web_api.py)
- [api.ts](file://frontend/src/api.ts)
- [DownloadBar.tsx](file://frontend/src/DownloadBar.tsx)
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
10. [附录：前端入队契约与状态机说明](#附录前端入队契约与状态机说明)

## 简介

`zlibrary_download_manager.py` 是新增的核心编排模块，用于把前端提交的单个或批量“下载入口”放入异步下载队列。它的设计目标是把 HTTP 请求处理与真正的书籍下载解耦：提交请求只负责把条目持久化为 `queued` 记录并创建协程任务，进度则通过 SQLite 和内存快照对外暴露。

该模块提供的关键能力包括：

- 单链接或批量 `items` 入队。
- 在 SQLite 中维护 `queued → downloading → done / reused / failed` 状态流。
- 使用 `asyncio.Semaphore` 限制并发数量，默认值来自运行时的并发配置。
- 白名单域名与 `/dl/` 路径前缀校验。
- 子目录名净化。
- 配额耗尽时直接失败，不阻塞剩余排队项。
- `snapshot()` 合并内存进度与持久记录，返回可序列化数据。
- 服务启动时恢复上次中断的活跃记录，关闭时取消待处理任务并标记为已取消。
- 通过 FastAPI `lifespan` 注入到 `app.state.download_manager`。

**本节为概念性概述**，不涉及具体文件行引用。

## 项目结构

与下载队列相关的主要实现由三个层次组成：

| 层级 | 主要职责 | 相关文件 |
|---|---|---|
| Web API 层 | 接收下载请求、解析参数、返回 ID 列表与快照、清理已完成记录 | [web_api.py](file://web_api.py) |
| 下载编排层 | 创建任务、限制并发、校验目标、更新进度、处理异常、管理生命周期 | [zlibrary_download_manager.py](file://zlibrary_download_manager.py) |
| 前端页面层 | 调用后端下载接口，并在下载页轮询显示进度 | [frontend/src/api.ts](file://frontend/src/api.ts)、[frontend/src/DownloadBar.tsx](file://frontend/src/DownloadBar.tsx) |

```mermaid
graph TB
    Browser["浏览器"] --> DownloadBar["DownloadBar<br/>提交入队请求"]
    DownloadBar --> Api["FastAPI<br/>/api/zlib/download"]
    Api --> Manager["DownloadManager<br/>enqueue + _run"]
    Manager --> Store["SQLite downloads 表"]
    Manager --> Semaphore["asyncio.Semaphore<br/>limit"]
    Manager --> Client["ZlibClient<br/>download_book / get_limits"]
    Browser --> Downloads["/api/zlib/downloads"]
    Downloads --> Snapshot["snapshot<br/>合并内存与数据库"]
```

**图表来源**
- [web_api.py:487-520](file://web_api.py#L487-L520)
- [zlibrary_download_manager.py:92-230](file://zlibrary_download_manager.py#L92-L230)

本仓库尚未提供独立下载 UI 页面；当前对下载队列的外部可见入口集中在后端 API，而前端目前已有类型定义和下载栏组件。

**小节来源**
- [web_api.py:1-67](file://web_api.py#L1-L67)
- [web_api.py:487-520](file://web_api.py#L487-L520)
- [web_api.py:523-531](file://web_api.py#L523-L531)
- [web_api.py:596-610](file://web_api.py#L596-L610)

## 核心组件

### DownloadManager

`DownloadManager` 是一个基于异步信号量的并发任务管理器。它的核心行为包括：

- **初始化**：根据传入 limit 构建信号量，初始化内存 `_live` 记录映射，注册全部已创建任务，并立即执行 `mark_interrupted()` 以恢复上次未正常结束的任务。
- **`mark_interrupted()`**：查询当前数据库中仍处于活跃状态的记录，将其改为 `failed`，错误消息为“服务停止时中断”，并写入完成时间。
- **`set_limit(value)`**：重新约束并发数量。若新值小于当前活动数，已进入信号量的任务不受影响，仅后续等待者受新阈值限制。
- **`enqueue(items, *, subdir, domain)`**：逐个校验条目，先插入 `queued` 记录，再用 `asyncio.create_task(self._run(...))` 调度执行。每条任务的完成回调从任务集合中移除自身。
- **`_run(record_id, link, hint, subdir, domain)`**：进入信号量后把状态切换到 `downloading`，解析客户端和绝对下载地址，计算最终输出目录，检查配额，然后发起真正下载；成功后按 `reused` 标志区分已完成和复用结果，失败时捕获异常并写回数据库。
- **`_quota_exhausted(client)`**：查询 `daily_remaining`，若不可用或为零则返回 `True`。异常时返回 `False`，避免配额探测失败拖住整体队列。
- **`snapshot()`**：读取数据库中的全部记录，并用 `_live` 中正在运行的进度覆盖字节计数器，最后统计处于活跃状态的总数。
- **`clear_finished()`**：删除不在活跃状态中的历史记录，同时返回当前仍在内存中的活跃记录数。
- **`wait_all()`**：通过 `asyncio.gather` 等待所有任务，主要用于测试与服务关闭。
- **`shutdown()`**：遍历并取消待处理任务，然后等待这些任务结束。每个被取消的任务会捕获 `CancelledError`，并把状态更新为 `failed`，错误字段为“任务已取消”。

#### 类视图

```mermaid
classDiagram
    class DownloadManager {
        -_resolve_client
        -db_path
        -limit
        -_semaphore
        -_live
        -_tasks
        +__init__(resolve_client, db_path, limit)
        +mark_interrupted() int
        +set_limit(value) int
        +enqueue(items, subdir, domain) list
        +_run(record_id, link, hint, subdir, domain)
        +_progress(state, done, total) void
        +_quota_exhausted(client) bool
        +snapshot() dict
        +_download_dir() str
        +clear_finished() dict
        +wait_all() void
        +shutdown() void
    }

    class DownloadRecord {
        +int id
        +string name
        +string link
        +string domain
        +string status
        +string path
        +int bytes_done
        +int bytes_total
        +string created_at
        +string finished_at
        +string error
    }

    DownloadManager --> DownloadRecord : "读写"
```

**图表来源**
- [zlibrary_download_manager.py:92-230](file://zlibrary_download_manager.py#L92-L230)

**小节来源**
- [zlibrary_download_manager.py:92-230](file://zlibrary_download_manager.py#L92-L230)

### 入队端点与快照端点

Web API 层通过两个接口暴露下载队列：

| 路由 | 方法 | 作用 |
|---|---|---|
| `/api/zlib/download` | POST | 接收 `link` 或 `items`，返回 `ok`、`ids`、`queued` 数量与当前并发上限。 |
| `/api/zlib/downloads` | GET | 调用 `snapshot()` 并封装为 `{ ok: True, ... }` 响应体。 |

`/api/zlib/download` 的处理逻辑如下：

1. 若未传 `items`，则把 `link` 和 `filename_hint` 包装成单元素列表。
2. 从应用状态获取 `DownloadManager`，若不存在则创建一个副本，从而支持旧状态兼容。
3. 用环境中的 `download_concurrency` 重新设置并发上限。
4. 调用 `enqueue()`，并透传 `subdir` 与 `domain`。
5. 入队过程中抛出异常时，统一转为标准失败信封。
6. 成功返回记录的 ID 列表和队列长度。

```mermaid
sequenceDiagram
    participant Browser as "浏览器"
    participant API as "FastAPI zlib_download"
    participant Manager as "DownloadManager.enqueue"
    participant DB as "SQLite downloads"
    participant Task as "DownloadManager._run"

    Browser->>API: "POST /api/zlib/download"
    API->>Manager: "enqueue(items, subdir, domain)"
    loop "逐条"
        Manager->>DB: "insert_download(queued)"
        Manager-->>API: "record_id"
    end
    API-->>Browser: "{ ok, ids, queued, limit }"
    par "异步执行"
        Task->>DB: "update_download(downloading)"
        Task->>Task: "_quota_exhausted(client)"
        Task->>Task: "client.download_book(target)"
        Task->>DB: "update_download(done / reused)"
    and "继续排队项"
        Note over Task: "Semaphore 控制最多 limit 个同时运行"
    end
```

**图表来源**
- [web_api.py:487-520](file://web_api.py#L487-L520)
- [zlibrary_download_manager.py:124-183](file://zlibrary_download_manager.py#L124-L183)

**小节来源**
- [web_api.py:487-531](file://web_api.py#L487-L531)

### 生命周期与管理对象注入

`lifespan` 在应用启动时构造一个 `DownloadManager`，其运行时客户端解析函数绑定到应用状态下的 `get_zlib_client_for_state`，并发上限取自环境变量 `download_concurrency`。

在服务退出阶段，`lifespan` 会调用 `manager.shutdown()`，再清理全局 Zlib 客户端句柄。`shutdown()` 并不改变已就绪的任务数量语义，而是取消仍然处于 `self._tasks` 集合中的协程；每个 `_run` 收到 `CancelledError` 后会主动把对应记录的状态记为 `failed`、错误信息为“任务已取消”。

```mermaid
stateDiagram-v2
    [*] --> 已创建
    已创建 --> mark_interrupted : "服务启动"
    mark_interrupted --> 等待入队 : "活跃记录改 failed"
    等待入队 --> 入队成功 : "enqueue 插入 queued 并创建任务"
    入队成功 --> 下载中 : "进入信号量"
    下载中 --> 已完成 : "下载成功"
    下载中 --> 已复用 : "结果 reused=true"
    下载中 --> 下载失败 : "配额耗尽或网络异常"
    下载中 --> 任务取消 : "shutdown 触发 CancelledError"
    已完成 --> 可清除 : "下次 clear_finished"
    已复用 --> 可清除
    下载失败 --> 可清除
    任务取消 --> 可清除
```

**图表来源**
- [web_api.py:40-60](file://web_api.py#L40-L60)
- [zlibrary_download_manager.py:107-230](file://zlibrary_download_manager.py#L107-L230)

**小节来源**
- [web_api.py:40-67](file://web_api.py#L40-L67)
- [zlibrary_download_manager.py:107-230](file://zlibrary_download_manager.py#L107-L230)

## 架构总览

下载任务的生命周期可分为五个阶段：排队、验证、配额检查、实际下载、结果写入。

```mermaid
flowchart TD
    Start(["enqueue 入口"]) --> ValidateItem["校验 entries"]
    ValidateItem --> Insert["插入 queued 记录"]
    Insert --> CreateTask["asyncio.create_task(_run)"]
    CreateTask --> SemaphoreCheck{"是否获得信号量"}
    SemaphoreCheck -->|否| Wait["继续排队，不占用资源"]
    SemaphoreCheck -->|是| MarkDownloading["状态改为 downloading<br/>写入内存 _live"]
    MarkDownloading --> Resolve["解析客户端与下载目标"]
    Resolve --> Sanitize["sanitize_subdir 净化子目录"]
    Sanitize --> QuotaCheck{"配额充足?"}
    QuotaCheck -->|否| FailQuota["状态改为 failed<br/>错误=当日下载配额已用尽"]
    QuotaCheck -->|是| Download["client.download_book"]
    Download --> WriteResult{"结果 reused ?"}
    WriteResult -->|是| WriteReused["status=reused"]
    WriteResult -->|否| WriteDone["status=done"]
    WriteReused --> End(["清理 _live 并结束"])
    WriteDone --> End
    FailQuota --> End
    Wait --> Continue["等待下一个可用槽位"]
```

**图表来源**
- [zlibrary_download_manager.py:124-183](file://zlibrary_download_manager.py#L124-L183)
- [zlibrary_download_manager.py:92-105](file://zlibrary_download_manager.py#L92-L105)

**本节来源**
- [zlibrary_download_manager.py:92-183](file://zlibrary_download_manager.py#L92-L183)

## 详细组件分析

### resolve_download_target：域名白名单与下载前缀校验

`resolve_download_target` 承担入口合法性校验。其行为边界值得特别注意。

| 输入场景 | 处理规则 | 异常情况 |
|---|---|---|
| 空字符串 | 直接拒绝 | 抛出配置错误，提示缺少下载入口 |
| 完整 URL，含协议 | 提取主机名并加入域名白名单 | 不在白名单内时报错 |
| 完整 URL，不在允许的下载前缀下 | 被拒绝 | 报错只允许 `/dl/` 形式 |
| 纯相对 token，以 `/` 开头 | 去除首个斜杠 | 不含路径分隔符时拼接镜像地址 |
| 纯相对 token，以 `dl/` 开头 | 去除前缀后再拼接 | 其余判断同上 |
| 其他非完整 URL | 若包含路径分隔符或点号点转义序列 | 提示下载 token 不能包含路径分隔符 |
| 合法 token | 返回 `mirror/dl/{token}` | 无错误 |

需要注意两点：

1. 规范文档要求“解析为绝对 URL”，因此合法相对 token 会被组合为镜像域名加 `/dl/` 前缀的绝对路径。
2. 对于已经带有协议头的完整 URL，函数只做主机名与 `/dl/` 前缀检查，不再附加镜像前缀，这与相对 token 的拼装行为不同。

#### 下载目标解析流程

```mermaid
flowchart TD
    Entry(["resolve_download_target(link)"]) --> HasProtocol{"含协议头 ?"}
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
- [zlibrary_download_manager.py:46-71](file://zlibrary_download_manager.py#L46-L71)

**小节来源**
- [zlibrary_download_manager.py:46-71](file://zlibrary_download_manager.py#L46-L71)

### sanitize_subdir：子目录名净化策略

`sanitize_subdir` 的职责是把前端传来的 `subdir` 转化为安全目录名。当前实现顺序是：

1. 将空值归一为空字符串。
2. 去掉两端空白。
3. 把 `..` 整体替换为下划线。
4. 交给 `zlibrary_booklist_workflow.safe_filename` 做进一步净化。

这意味着文件名可能仍保留字母、数字、常见分隔符等被 `safe_filename` 接受的字符；但显式出现的 `..` 不会变成目录穿越所需的父级路径。由于替换发生在外部净化之前，后续净化函数应被视为第二道防线。

**本节来源**
- [zlibrary_download_manager.py:25-31](file://zlibrary_download_manager.py#L25-L31)

### 并发控制与配额检查

并发上限由构造函数中的 `clamp_concurrency(limit)` 决定，随后用于实例化信号量。用户可通过 `set_limit()` 调整，但该调整只影响新建的 `asyncio.Semaphore`；已在执行中的任务会继续运行直至释放信号量，这是有意设计而非同步缺陷。

配额检查放在真正的 `download_book` 调用之前，使用轻量化的 `get_limits()` 返回值中的 `daily_remaining`。如果该远程调用抛错，配额检查会静默放行，即失败时不会阻止本次下载。

```mermaid
flowchart TD
    Enter["_run 取得信号量"] --> Active["加入 _live 并写 downloading"]
    Active --> Resolve["resolve_download_target"]
    Resolve --> Directory["sanitize_subdir + download_dir"]
    Directory --> Limits{"get_limits 成功?"}
    Limits -->|否| Proceed["假设仍可下载"]
    Limits -->|是| Remaining{"daily_remaining > 0 ?"}
    Remaining -->|否| Fail["抛配额耗尽错误"]
    Remaining -->|是| Download["download_book"]
    Proceed --> Download
    Download --> Done{"outcome.reused?"}
    Done -->|是| Reused["status = reused"]
    Done -->|否| Finished["status = done"]
    Reused --> Pop["_live 移除"]
    Finished --> Pop
    Pop --> Exit(["任务结束"])
    Fail --> Failed["status = failed<br/>error = 当日下载配额已用尽"]
    Failed --> Pop
```

**图表来源**
- [zlibrary_download_manager.py:137-183](file://zlibrary_download_manager.py#L137-L183)

**小节来源**
- [zlibrary_download_manager.py:107-145](file://zlibrary_download_manager.py#L107-L145)
- [zlibrary_download_manager.py:185-191](file://zlibrary_download_manager.py#L185-L191)

### snapshot：内存与持久记录的合并

`snapshot()` 的行为与规范描述略有差异，应以下面实现为准：

- 先从数据库取出全部记录。
- 对每条记录的 `bytes_done` 与 `bytes_total` 进行覆写，仅在 `_live` 中存在相同 `id` 时才覆盖。
- `running` 通过统计数据库中状态位于活跃状态集合的记录数量得到，而不是直接统计 `_live`。
- 返回字段包括 `records`、`running`、`limit` 以及当前 `download_dir`。
- `_download_dir()` 解析客户端并返回规范化路径；解析失败时返回空字符串，而不是让快照崩溃。

这意味着即使记录仍停留在数据库的活跃状态，只要其未被当前进程加载到 `_live`，`snapshot()` 中的字节计数仍保持数据库版本。反之，正在下载的记录会得到更精确的内存计数。

**小节来源**
- [zlibrary_download_manager.py:193-219](file://zlibrary_download_manager.py#L193-L219)

## 依赖关系分析

| 上游符号 | 提供方 | 用途 |
|---|---|---|
| `store.fetch_downloads` | zlibrary_download_store | 查询下载记录，支持按状态过滤 |
| `store.insert_download` | zlibrary_download_store | 插入 `queued` 记录 |
| `store.update_download` | zlibrary_download_store | 更新状态、路径、字节数和错误信息 |
| `store.clear_finished_downloads` | zlibrary_download_store | 清空非活跃记录 |
| `store.get_download_db_path` | zlibrary_download_store | 定位 SQLite 数据库路径 |
| `store.ACTIVE_STATUSES` | zlibrary_download_store | 定义活跃状态集合 |
| `env_config.clamp_concurrency` | env_config | 限制最大并发值 |
| `zlibrary_async_const.ZlibConfigError` | zlibrary_async_const | 配置或参数校验失败 |
| `zlibrary_async_const.DOMAIN_CHOICES` | zlibrary_async_const | 域名白名单 |
| `ZlibClient.download_book` | zlibrary_async | 实际下载书籍 |
| `ZlibClient.get_limits` | zlibrary_async | 查询剩余下载配额 |

```mermaid
graph LR
    Downloader["zlibrary_download_manager"] --> Store["zlibrary_download_store"]
    Downloader --> Config["env_config.clamp_concurrency"]
    Downloader --> Const["zlibrary_async_const"]
    Downloader --> Async["zlibrary_async.ZlibClient"]
    API["web_api"] --> Downloader
    Frontend["frontend/api.ts"] --> API
```

**图表来源**
- [web_api.py:1-60](file://web_api.py#L1-L60)
- [web_api.py:487-520](file://web_api.py#L487-L520)
- [zlibrary_download_manager.py:12-20](file://zlibrary_download_manager.py#L12-L20)

**小节来源**
- [web_api.py:1-60](file://web_api.py#L1-L60)
- [zlibrary_download_manager.py:12-20](file://zlibrary_download_manager.py#L12-L20)

## 性能考量

- **并发粒度由信号量控制**：只有进入信号量后的任务才会持有客户端、准备路径并发起网络请求。大量排队项不会同时创建大量下载会话。
- **`set_limit` 会重建信号量**：频繁调用会造成原有信号量被丢弃，但没有即时回收正在运行的通道。建议只在明确需要变更并发度时调用。
- **配额检查开销较低**：每次下载前调用一次 `get_limits`，但它在调用失败时不会中断下载。如果下游接口缓慢，这部分会构成固定的前置延迟。
- **snapshot 的复杂度接近 O(N)**：它必须读取全部历史下载记录。长期累积大量已完成后未清理的记录会影响读取性能。
- **clear_finished 可降低快照成本**：它删除不在活跃状态的记录，但保留活跃项。适合定期清理，不应与长时间运行的下载窗口冲突。
- **内存记录以主键字典形式存在**：`_live` 查找的时间复杂度约为常数，适合在线进度覆盖。
- **任务集合保证去重回调**：`add_done_callback(task.discard)` 能避免任务结束后重复清理。

[本节提供通用性能指导，不直接分析具体代码行]

## 故障排查指南

| 现象 | 可能原因 | 诊断要点 | 修复方向 |
|---|---|---|---|
| 入队后立即失败，错误为“缺少下载入口” | `link` 为空或已被空格过滤 | 检查请求 payload 的 `link` 是否为空对象 | 补齐有效链接 |
| 错误提示“下载入口域名不在白名单内” | 完整 URL 的主机名不在 `DOMAIN_CHOICES` | 确认 `zlibrary_async_const.DOMAIN_CHOICES` 与当前站点 | 修正域名或使用镜像前缀 |
| 错误提示“只允许 /dl/ 形式的下载入口” | 完整 URL 路径不以 `/dl/` 开始 | 检查完整下载链接的 path 段 | 使用符合规则的镜像前缀 |
| 错误提示“下载 token 不能包含路径分隔符” | token 中出现 `/`、`\` 或 `..` | 检查 `link` 是否混入了路径 | 使用裸 token |
| 下载很快失败，日志包含“当日下载配额已用尽” | `daily_remaining <= 0` | 查看账户日配额 | 等待配额刷新或更换账号 |
| 配额查询失败但下载仍继续 | `get_limits` 抛错时返回 `False` | 查看账户接口可用性 | 修复账户网络或重试 |
| 服务重启后残留下载记录 | 上一次崩溃或未关闭服务 | 首次启动会把这些记录改为 `failed` | 检查 `mark_interrupted` 执行结果 |
| 停止服务后记录变为“任务已取消” | `shutdown()` 取消了待处理任务 | 正常关闭流程会触发此状态 | 属于预期行为 |
| 快照中正在下载的字节数为零 | 记录未完成 `_run` 或进程未加载该任务 | 检查状态是否为活跃且 `_live` 是否命中 | 稍后再次轮询 |
| 清理后仍有下载记录 | `clear_finished` 只清理非活跃状态 | 确保无任务处于 `queued` 或 `downloading` | 等待任务结束或排除活跃项 |

**本节来源**
- [zlibrary_download_manager.py:46-71](file://zlibrary_download_manager.py#L46-L71)
- [zlibrary_download_manager.py:137-207](file://zlibrary_download_manager.py#L137-L207)
- [web_api.py:499-531](file://web_api.py#L499-L531)

## 结论

`DownloadManager` 实现了清晰的“入队即返回”异步下载队列模型。它把持久化、并发控制和生命周期恢复整合为一个自描述性强的管理器，并通过 `lifespan` 与 FastAPI 应用生命周期衔接。

需要特别强调的是规范与实现的三点区别：

1. 配额耗尽时并不是“忽略而不阻塞”，而是直接抛出异常并把记录标记为 `failed`。
2. `snapshot()` 返回的是数据库查询结果，并按 `id` 合并内存进度；`running` 也来自数据库中的活跃状态，而不完全等价于 `_live` 长度。
3. 子目录净化由 `sanitize_subdir` 的 `..` 替换与 `safe_filename` 两层共同完成，但不能假设任意输入都被彻底路径安全化。

在生产使用中，建议定期调用 `clear_finished()`，保持下载列表不过度增长，并结合前端对 `/api/zlib/downloads` 的轮询实现实时进度条。

[本节为总结性内容，不直接分析具体代码行]

## 附录：前端入队契约与状态机说明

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

### 响应契约

| 字段 | 含义 |
|---|---|
| `ok` | 请求是否被接受入队 |
| `ids` | 入队的数据库主键列表 |
| `queued` | 本次成功创建的记录数 |
| `limit` | 当前并发上限 |

前端类型定义中已声明 `DownloadStatus`，包括 `queued`、`downloading`、`done`、`reused`、`failed`。服务器写入的 `status` 与之一致。

### 前端下载状态机

```mermaid
stateDiagram-v2
    [*] --> Queued : "submit queue"
    Queued --> Downloading : "server 分配槽位"
    Downloading --> Done : "bytes_done / bytes_total"
    Downloading --> Reused : "reused=true"
    Downloading --> Failed : "配额耗尽 / 网络错误"
    Failed --> Failed : "error 字段携带错误码"
    Done --> Done
    Reused --> Reused
```

**图表来源**
- [web_api.py:499-520](file://web_api.py#L499-L520)
- [zlibrary_download_manager.py:137-207](file://zlibrary_download_manager.py#L137-L207)
- [frontend/src/api.ts:107-116](file://frontend/src/api.ts#L107-L116)

### 前端轮询与错误处理建议

`api.ts` 中的 `zlibRequest` 会把非 2xx 响应转换为统一信封。下载控制台应按以下顺序处理：

1. 先判断 `ok` 是否为假，并展示 `error.code` 与 `error.http_status`。
2. 再对 `failed` 状态项展示持久化的 `error.message`。
3. 对 `done` 和 `reused` 展示 `path`、`bytes_done`、`bytes_total`。
4. 对 `downloading` 动态渲染进度。
5. 对 `queued` 保留排队指示器。

[本节面向前端集成人员，结合现有文件给出可执行的集成建议]

**小节来源**
- [frontend/src/api.ts:63-116](file://frontend/src/api.ts#L63-L116)
- [frontend/src/DownloadBar.tsx:1-40](file://frontend/src/DownloadBar.tsx#L1-L40)
- [web_api.py:499-520](file://web_api.py#L499-L520)
- [web_api.py:523-531](file://web_api.py#L523-L531)