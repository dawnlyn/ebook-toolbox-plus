# 下载记录存储（downloads.sqlite3）

<cite>
**本文引用的文件**
- [zlibrary_download_store.py](file://zlibrary_download_store.py)
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
- [tests/test_zlibrary_download_manager.py](file://tests/test_zlibrary_download_manager.py)
- [docs/project-structure.md](file://docs/project-structure.md)
</cite>

## 目录

1. [概述](#概述)
2. [项目结构中的位置](#项目结构中的位置)
3. [存储 Schema 与列语义](#存储-schema-与列语义)
4. [持久化层 API 行为](#持久化层-api-行为)
5. [与 DownloadManager 的分层职责](#与-downloadmanager-的分层职责)
6. [典型数据流](#典型数据流)
7. [状态机与过滤规则](#状态机与过滤规则)
8. [清理策略](#清理策略)
9. [测试覆盖验证](#测试覆盖验证)
10. [已知限制与排查建议](#已知限制与排查建议)
11. [结论](#结论)

## 概述

`downloads.sqlite3` 用于在本地磁盘上保存当前下载工具创建的每条下载任务记录。每条记录对应一次队列项：包括来源链接、域名提示、文件名、实际路径、字节计数器、错误信息和创建/结束时间戳。

本持久化层只负责把**行级信息**写入 SQLite；并发调度、配额检查、客户端回调以及内存中的进度聚合由 `DownloadManager` 完成。活跃任务的字节进度不随每个数据块落盘，仅在状态发生变化时合并最新值并执行更新，因此大量并行任务仍能保持较低的事务写入压力。

默认数据库位于模块所在目录的 `output/downloads.sqlite3`，也可通过调用参数传入任意路径供单元测试使用。

**本节来源**
- [zlibrary_download_store.py:1-15](file://zlibrary_download_store.py#L1-L15)

## 项目结构中的位置

当前仓库主要按入口脚本、共享工作流模块、测试和运行产物组织。该下载记录存储属于新增的运行期持久化层，与已有的统一索引表 `library_index.py` 分开设计：

| 维度 | library_index.py | downloads.sqlite3 |
| --- | --- | --- |
| 核心用途 | 已有电子书目录索引、书名标准化、哈希计算与查询 | 本次工具发起的下载任务及最终输出定位 |
| 是否随进程重启保留 | 是，描述项目既有的索引表 | 是，提供下载历史、失败原因与恢复线索 |
| 典型消费者 | 本地书单整理、重复文件查找等入口 | 下载管理器快照、Web 控制台历史页、失败恢复 |
| 更新频率 | 索引构建或刷新时批量写入 | 每条任务生命周期内多次增量更新 |
| 并发访问模型 | 顺序构建与同步查询为主 | 协程任务并发插入、按 id 增量更新、按状态过滤 |

```mermaid
graph TB
    Entry["入口脚本<br/>批量下载或 Web 控制"] --> Manager["DownloadManager"]
    Manager --> Store["下载记录存储<br/>downloads.sqlite3"]
    Manager --> Client["Z-Library 客户端"]
    Store --> History["下载历史查询"]
    Store --> Cleanup["完成记录清理"]
    Manager --> Snapshot["内存进度与持久化记录合并"]
```

[该图为分层关系示意，未直接映射单一函数实现，无需图示来源]

**本节来源**
- [docs/project-structure.md:16-33](file://docs/project-structure.md#L16-L33)
- [zlibrary_download_manager.py:1-13](file://zlibrary_download_manager.py#L1-L13)

## 存储 Schema 与列语义

### 表定义

表名为 `downloads`，主键为自增 `id`，其余字段均为 `NOT NULL` 并带有显式默认值。这种写法使“只写入部分字段”成为可靠操作，而不是依赖 SQL 默认行为带来的隐式结果。

| 列名 | 类型 | 默认值 | 作用 |
| --- | --- | --- | --- |
| `id` | INTEGER | 自增主键 | 下载任务标识 |
| `name` | TEXT | 空字符串 | 用户提供的文件名提示 |
| `link` | TEXT | 空字符串 | 可解析为下载入口的原始值 |
| `path` | TEXT | 空字符串 | 成功落盘时的绝对或相对路径 |
| `domain` | TEXT | 空字符串 | 域名提示，可用于恢复时指定站点 |
| `status` | TEXT | queued | 任务生命周期状态 |
| `bytes_done` | INTEGER | 0 | 已完成的字节数 |
| `bytes_total` | INTEGER | 0 | 总大小；无总大小时通常等于已完成值 |
| `error` | TEXT | 空字符串 | 最终失败原因 |
| `created_at` | TEXT | 空字符串 | 入队时间 |
| `finished_at` | TEXT | 空字符串 | 完成或失败时间 |

其中 `bytes_done` 和 `bytes_total` 必须带数字默认值：如果某条记录从未上报过任何进度，SQLite 不会自动把它们写成 `NULL`，而是会落到空字符串。显式默认 `0` 可以避免下游整数比较出现字符串比较问题。

### 状态常量

代码使用两个元组划分活跃任务与最终态：

| 常量 | 内容 | 含义 |
| --- | --- | --- |
| `ACTIVE_STATUSES` | `queued`、`downloading` | 仍应被视为进行中 |
| `FINISHED_STATUSES` | `done`、`reused`、`failed` | 不再继续处理 |

注意 `clean_finished_downloads` 的实际删除条件是 `status NOT IN (ACTIVE_STATUSES)`，因此清理范围并不完全等同 `FINISHED_STATUSES`。若未来新增中间态，应同时检查该清理逻辑而非只维护 `FINISHED_STATUSES`。

```mermaid
stateDiagram-v2
    [*] --> Queued : "insert_download"
    Queued --> Downloading : "update_download(status=downloading)"
    Downloading --> Done : "正常写入文件"
    Downloading --> Reused : "目标文件已存在并复用"
    Downloading --> Failed : "异常或取消"
    Queued --> Failed : "启动阶段中断"
    Done --> [*]
    Reused --> [*]
    Failed --> [*]
```

**图示来源**
- [zlibrary_download_store.py:20-21](file://zlibrary_download_store.py#L20-L21)
- [zlibrary_download_manager.py:59-149](file://zlibrary_download_manager.py#L59-L149)

**本节来源**
- [zlibrary_download_store.py:20-57](file://zlibrary_download_store.py#L20-L57)

## 持久化层 API 行为

### 获取数据库路径

`get_download_db_path(root_dir)` 接受可选根目录；未提供时使用 `DOWNLOAD_DB_ROOT`，即模块所在目录下的 `output` 子目录，再拼接固定文件名 `downloads.sqlite3`。测试则可以直接构造一个临时目录中的路径，从而避免读写真实输出目录。

### 插入记录

`insert_download(db_path, **fields)` 从 `_COLUMNS` 中挑选键，缺失值依次回退到 `_DEFAULTS` 和空字符串，然后写入整张记录。它返回新行的 `id`，调用方据此做后续唯一更新。

对于调用方而言，最少需要 `link`；状态默认进入 `queued`，字节列默认进入 `0`。`DownloadManager.enqueue` 还额外提交 `name`、`domain` 和 `created_at`。

### 增量更新

`update_download(db_path, record_id, **fields)` 只允许更新 `_COLUMNS` 中存在的列；未知键被静默忽略。这是“每轮下载回调只传必要字段”的设计前提：调用处可以反复设置 `status`、`bytes_done`、`finished_at` 而不担心拼写错误或多余参数污染数据。

### 查询

`fetch_downloads(db_path, statuses=None)` 返回字典列表，按 `id DESC` 排序。如果传入 `statuses`，会在 `WHERE status IN (...)` 中使用参数占位，避免把 Python 序列直接拼进 SQL。

### 完成记录清理

`clear_finished_downloads(db_path)` 删除所有非活跃状态的记录，并返回受影响行数。由于条件基于 `ACTIVE_STATUSES`，只有仍在 `queued` 或 `downloading` 的行会被保留。

### 活跃记录计数

`count_active_downloads(db_path)` 返回 `ACTIVE_STATUSES` 中的记录数量。该方法适合快速暴露给健康检查或监控，但当前模块并未对外封装导出；现有业务侧主要使用 `DownloadManager.count_active_downloads` 或通过快照统计活跃任务。

**本节来源**
- [zlibrary_download_store.py:38-119](file://zlibrary_download_store.py#L38-L119)

## 与 DownloadManager 的分层职责

### 持久化层职责

持久化层只关注数据契约：**建表、插入、增量更新、状态过滤和完成清理**。它不承担以下职责：

- 决定哪个下载任务应该被调度
- 校验 Z-Library 镜像域名或 `/dl/` 前缀
- 处理并发令牌或配额
- 把客户端回调字节数翻译成业务状态
- 维护跨请求的运行任务集

### DownloadManager 职责

`DownloadManager` 承担异步调度、资源隔离和进程恢复：

| 环节 | 责任 |
| --- | --- |
| 入队 | 输入校验、生成 `queued` 记录、返回 id 集合、创建协程任务 |
| 启动 | 进入信号量、将状态改为 `downloading`、填充内存进度对象 |
| 网络 | 解析下载入口、确定输出目录、调用客户端下载 |
| 完成 | 根据返回值选择 `done` 或 `reused`，写入 `path`、字节数和结束时间 |
| 失败 | 将错误消息截断后写入 `failed` |
| 取消 | 捕获 `CancelledError` 并写回失败记录 |
| 快照 | 合并内存进度与 SQLite 记录，返回历史记录和活跃任务数量 |
| 恢复 | 服务重新运行时把残留的活跃状态改为失败 |

```mermaid
flowchart TD
    Start(["调用 enqueue"]) --> Validate["校验 items 是否为列表"]
    Validate --> Loop{"逐项处理"}
    Loop --> Insert["插入 queued 记录"]
    Insert --> QueueTask["创建协程任务"]
    QueueTask --> Next{"还有条目?"}
    Next -->|是| Loop
    Next -->|否| Run["等待信号量并运行 _run"]
    Run --> Progress["更新内存进度"]
    Run --> UpdateStatus{"下载结果如何"}
    UpdateStatus -->|成功| Done["done 或 reused"]
    UpdateStatus -->|异常| Failed["failed 并保存 error"]
    UpdateStatus -->|取消| Cancelled["failed 并标记已取消"]
    Done --> Merge["snapshot 时合并内存进度"]
    Failed --> Merge
    Cancelled --> Merge
```

**图示来源**
- [zlibrary_download_manager.py:59-182](file://zlibrary_download_manager.py#L59-L182)
- [zlibrary_download_store.py:59-106](file://zlibrary_download_store.py#L59-L106)

**本节来源**
- [zlibrary_download_manager.py:59-230](file://zlibrary_download_manager.py#L59-L230)
- [zlibrary_download_store.py:59-119](file://zlibrary_download_store.py#L59-L119)

## 典型数据流

一条完整下载任务的数据库交互次序如下：

1. `enqueue` 调用 `insert_download`，获得 `record_id`。
2. `_run` 取得信号量后，先写 `status=downloading`。
3. 下载过程中通过 `on_progress` 回调只更新 `DownloadManager` 内部字典。
4. 成功时按 `outcome.reused` 写出 `reused` 或 `done`，同时回填路径、字节数和结束时间。
5. 异常时写出 `failed`，并把错误消息截断到最多 300 个字符。
6. Web 前端或其他消费者通过 `snapshot` 或 `store.fetch_downloads` 拉取记录，并按需执行 `clear_finished_downloads`。

```mermaid
sequenceDiagram
    participant Caller as "调用方或 Web 接口"
    participant Manager as "DownloadManager"
    participant Store as "下载记录存储"
    participant Client as "Z-Library 客户端"

    Caller->>Manager: "enqueue(items, subdir, domain)"
    Manager->>Store: "insert_download(name, link, domain, status, created_at)"
    Store-->>Manager: "返回 record_id"
    Manager->>Manager: "创建协程任务"
    Manager->>Store: "update_download(record_id, downloading)"
    Manager->>Client: "download_book(target, dest_dir, on_progress)"
    Client-->>Manager: "on_progress(done, total)"
    Manager->>Manager: "更新内存进度字典"
    Manager->>Store: "update_download(reused 或 done, path, bytes_done, bytes_total, finished_at)"
    Note over Manager,Client: "异常时写出 failed 与错误消息"
    Caller->>Manager: "snapshot()"
    Manager->>Store: "fetch_downloads()"
    Store-->>Manager: "返回记录列表"
    Manager-->>Caller: "合并内存进度后的快照"
```

**图示来源**
- [zlibrary_download_manager.py:87-182](file://zlibrary_download_manager.py#L87-L182)
- [zlibrary_download_store.py:59-106](file://zlibrary_download_store.py#L59-L106)

**本节来源**
- [zlibrary_download_manager.py:87-205](file://zlibrary_download_manager.py#L87-L205)
- [tests/test_zlibrary_download_manager.py:102-200](file://tests/test_zlibrary_download_manager.py#L102-L200)

## 状态机与过滤规则

`queue` 代表刚入队。只有在协程真正获得并发许可并开始下载时才变为 `downloading`。因此，如果后台因容量不足而未激活信号量，记录可能停留在 `queued` 直到任务开始运行。

活跃状态集合被用于两类关键查询：

| 查询点 | 使用条件 |
| --- | --- |
| `fetch_downloads(statuses=ACTIVE_STATUSES)` | 查找仍应被视为进行中的任务 |
| `clear_finished_downloads` | 删除所有不属于活跃状态的记录 |
| `count_active_downloads` | 统计活动任务数量 |
| `mark_interrupted` | 启动时把残留活跃记录改为 `failed` |

由于 `fetch_downloads` 本身按 `id DESC` 排序，快照天然返回最近的任务优先。这个排序也意味着“最早记录”不在结果末尾，不能假定尾部是最旧项。

**本节来源**
- [zlibrary_download_store.py:20-21](file://zlibrary_download_store.py#L20-L21)
- [zlibrary_download_store.py:107-119](file://zlibrary_download_store.py#L107-L119)
- [zlibrary_download_manager.py:59-102](file://zlibrary_download_manager.py#L59-L102)

## 清理策略

`clear_finished_downloads` 的行为可以用一句话概括：**只要不是 `queued` 或 `downloading`，就认为可以移除**。

这意味着：

- `done` 记录会被删除。
- `reused` 记录也会被删除，即使它表示真实落盘。
- `failed` 记录会被删除，但错误发生在清理之前。
- 长时间失败的长尾记录可在重启、健康检查或前端清空按钮触发后清理。

需要特别注意：清理只删除数据库行，不会触碰已经写入的真实文件。如果需要回收无用下载文件，应由上层流程依据 `path`、`filename_hint` 或应用规则另行决策。

```mermaid
flowchart TD
    Call(["clear_finished_downloads"]) --> Check["计算 ACTIVE_STATUSES"]
    Check --> Delete["删除 status 不在活跃集中的行"]
    Delete --> Return["返回受影响行数"]
    Return --> KeepActive{"剩余记录是否仍活跃?"}
    KeepActive -->|是| Preserve["保留正在进行的任务"]
    KeepActive -->|否| Empty["数据库不再包含下载记录"]
```

**图示来源**
- [zlibrary_download_store.py:107-111](file://zlibrary_download_store.py#L107-L111)

**本节来源**
- [zlibrary_download_store.py:107-111](file://zlibrary_download_store.py#L107-L111)
- [tests/test_zlibrary_download_manager.py:133-154](file://tests/test_zlibrary_download_manager.py#L133-L154)

## 测试覆盖验证

测试文件对持久化层提供了最直接的约束说明，目前可确认以下行为：

| 测试场景 | 验证重点 |
| --- | --- |
| 插入与更新往返 | `insert_download` 返回的 id 可被 `update_download` 精确命中 |
| 未知列过滤 | 更新时传入未声明列不应改变数据库状态 |
| 数值列默认值 | 未设置进度时 `bytes_done` 和 `bytes_total` 为 `0` |
| 查询顺序 | 后插入的记录排在前面 |
| 清理保留运行项 | `clear_finished_downloads` 不删除 `downloading` 记录 |
| 活跃任务计数 | 仅统计 `queued` 和 `downloading` |
| 并发门限 | 最大同时进行数不超过配置上限 |
| 成功任务落盘 | `status`、`bytes_done`、`path` 均可由 snapshot 反查 |
| 重用任务 | 返回 `reused` 时写入 `reused` 状态且仍然正确统计字节 |
| 失败任务 | `boom` 行为应写入 `failed` |
| 目标地址限制 | 非法域名和非 `/dl/` 路径会抛出 `ZlibConfigError` |
| 下载 token 安全 | 禁止路径分隔符、父目录引用和空入口 |

这些用例共同证明：持久化层不是“尽力而为”，而是在明确字段范围内提供稳定的事务式写入、只写列更新和受控清理。

**本节来源**
- [tests/test_zlibrary_download_manager.py:94-200](file://tests/test_zlibrary_download_manager.py#L94-L200)
- [tests/test_zlibrary_download_manager.py:200-243](file://tests/test_zlibrary_download_manager.py#L200-L243)

## 已知限制与排查建议

### 连接模式

每次公开方法都会新建连接，并在使用 `contextlib.closing` 关闭。对于单条读取或单条更新，这种设计简单可靠。高吞吐读多写少场景下，连接开销是可接受的权衡，但不应假设同一进程中连接被缓存。

### 并发安全性

SQLite 不支持高频并发写入而不加锁。由于写入点是按任务 id 隔离的，且每行更新通常在同一个协程上下文中串行发生，常见任务不会产生写冲突。不过，多个进程同时写入同一条记录的 id，仍可能受到 SQLite 写入锁影响。生产部署时应保证只有一个写入者。

### 错误消息长度

下载失败时错误消息会被截断到 `MAX_ERROR_LENGTH`，当前值为 300。超过长度的堆栈详情会在日志之外丢失。若需长期保留长错误上下文，应在日志系统或外部诊断通道中补充。

### 未完成进度的列类型

尽管有默认值，`update_download` 不会验证列类型。若上游传入字符串 `"hello"` 给 `bytes_done`，SQLite 可能接受它，而下游整数比较就可能产生意外结果。调用方应当始终写入整数或省略该列。

### 清理风险

`clear_finished_downloads` 不清理 `reused`。虽然底层确有复用文件，但历史消费端无法仅凭此表区分“刚完成的可清理下载”和“重要复用文件”。清理前应先确认是否需要保留历史证据。

### 常见排查路径

| 现象 | 建议检查 |
| --- | --- |
| 前端看不到任务 | 确认读取的是 `DOWNLOAD_DB_ROOT/output/downloads.sqlite3` 还是自定义 `db_path` |
| 任务显示下载中但磁盘无文件 | 查看 `status` 是否为 `downloading` 并检查 `error` |
| 任务结束后没有 path | 确认 `DownloadManager._run` 是否进入成功分支 |
| 清理后仍有下载记录 | 检查是否有记录仍处于 `queued` 或 `downloading` |
| 重启后出现失败任务 | 属于 `mark_interrupted` 的正常保护行为 |

**本节来源**
- [zlibrary_download_store.py:38-119](file://zlibrary_download_store.py#L38-L119)
- [zlibrary_download_manager.py:15-20](file://zlibrary_download_manager.py#L15-L20)
- [zlibrary_download_manager.py:59-74](file://zlibrary_download_manager.py#L59-L74)
- [zlibrary_download_manager.py:151-182](file://zlibrary_download_manager.py#L151-L182)

## 结论

`downloads.sqlite3` 是一个简洁但边界清晰的下载记录存储层：它以明确命名的 SQLite 表描述下载生命周期，以 `_COLUMNS` 和 `_DEFAULTS` 收敛字段契约，通过只写列更新降低并发写入成本，并由 `DownloadManager` 完成异步调度、内存进度聚合与异常恢复。

与 `library_index.py` 的区别在于：索引表描述**已存在的电子书文件内容**，而本表描述**本次工具发起的下载任务和最终落盘结果**。两者都属于持久化数据结构，但面向不同的消费者和问题空间。文档中尚未收录这套 Schema 时，推荐把它作为下载记录的专用子页，集中说明表结构、行意义、状态过滤条件，以及与 `DownloadManager` 之间的职责边界。