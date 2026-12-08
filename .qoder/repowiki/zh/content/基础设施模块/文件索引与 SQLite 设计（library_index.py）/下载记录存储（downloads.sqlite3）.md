# 下载记录存储（downloads.sqlite3）

<cite>
**本文引用的文件**
- [zlibrary_download_store.py](file://zlibrary_download_store.py)
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
- [tests/test_zlibrary_download_manager.py](file://tests/test_zlibrary_download_manager.py)
- [frontend/src/HistoryPage.tsx](file://frontend/src/HistoryPage.tsx)
- [frontend/src/HomePage.tsx](file://frontend/src/HomePage.tsx)
- [frontend/src/BooklistDetailPage.tsx](file://frontend/src/BooklistDetailPage.tsx)
- [frontend/src/BookDetailPage.tsx](file://frontend/src/BookDetailPage.tsx)
- [docs/project-structure.md](file://docs/project-structure.md)
</cite>

## 目录

1. [概述](#概述)
2. [项目结构中的位置](#项目结构中的位置)
3. [存储 Schema 与列语义](#存储-schema-与列语义)
4. [旧库列补齐机制](#旧库列补齐机制)
5. [持久化层 API 行为](#持久化层-api-行为)
6. [与 DownloadManager 的分层职责](#与-downloadmanager-的分层职责)
7. [入口记录的 book_id / title / authors 来源](#入口记录的-book_id--title--authors-来源)
8. [前端本地标记的反写链路](#前端本地标记的反写链路)
9. [典型数据流](#典型数据流)
10. [状态机与过滤规则](#状态机与过滤规则)
11. [清理策略](#清理策略)
12. [测试覆盖验证](#测试覆盖验证)
13. [已知限制与排查建议](#已知限制与排查建议)
14. [结论](#结论)

## 概述

`downloads.sqlite3` 用于在本地磁盘上保存当前下载工具创建的每条下载任务记录。每条记录对应一次队列项：包括来源链接、域名提示、书名、作者、书籍编号、实际输出路径、字节计数器、错误信息和创建/结束时间戳。

本持久化层只负责把**行级信息**写入 SQLite；并发调度、配额检查、客户端回调以及内存中的进度聚合由 `DownloadManager` 完成。活跃任务的字节进度不随每个数据块落盘，仅在状态发生变化时合并最新值并执行更新，因此大量并行任务仍能保持较低的事务写入压力。

默认数据库位于模块所在目录的 `output/downloads.sqlite3`，也可通过调用参数传入任意路径供单元测试使用。除基础下载记录外，`book_url`、`name_fixed`、`book_id`、`title`、`authors` 五列用于在“下载历史 → 文件命名 → 历史记录展示”之间关联同一本书的多个来源。

**本节来源**
- [zlibrary_download_store.py:1-14](file://zlibrary_download_store.py#L1-L14)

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
    History --> Frontend["前端下载历史页面"]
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
| `name` | TEXT | 空字符串 | 由 `filename_hint` 与作者生成的目标文件名 |
| `link` | TEXT | 空字符串 | 可解析为下载入口的原始值 |
| `path` | TEXT | 空字符串 | 成功落盘时的绝对或相对路径 |
| `domain` | TEXT | 空字符串 | 域名提示，可用于恢复时指定站点 |
| `status` | TEXT | queued | 任务生命周期状态 |
| `bytes_done` | INTEGER | 0 | 已完成的字节数 |
| `bytes_total` | INTEGER | 0 | 总大小；无总大小时通常等于已完成值 |
| `error` | TEXT | 空字符串 | 最终失败原因 |
| `created_at` | TEXT | 空字符串 | 入队时间 |
| `finished_at` | TEXT | 空字符串 | 完成或失败时间 |
| `book_url` | TEXT | 空字符串 | 从站点对应书页面提取的 `/book/<token>` 参考链接 |
| `name_fixed` | TEXT | 空字符串 | 命名修复判定标记，值为 `ok` 时表示已由 `fix_names` 处理 |
| `book_id` | TEXT | 空字符串 | 入口中携带的 Z-Library 数字书号，优先于模糊搜索 |
| `title` | TEXT | 空字符串 | 入口标题原值，不参与 64 字符截断 |
| `authors` | TEXT | 空字符串 | JSON 序列化的作者列表 |

其中 `bytes_done` 和 `bytes_total` 必须带数字默认值：如果某条记录从未上报过任何进度，SQLite 不会自动把它们写成 `NULL`，而是会落到空字符串。显式默认 `0` 可以避免下游整数比较出现字符串比较问题。

注意当前 `SCHEMA` 字面量中并未包含 `book_id`、`title`、`authors` 三个列；它们由 `_ADDED_COLUMNS` 在首次连接时通过 `ALTER TABLE ADD COLUMN` 追加到既有表。这一差异由第 4 节说明。

### 状态常量

代码使用多个元组划分任务阶段：

| 常量 | 内容 | 含义 |
| --- | --- | --- |
| `ACTIVE_STATUSES` | `queued`、`downloading` | 仍应被视为进行中 |
| `COMPLETED_STATUSES` | `done`、`reused` | 已成功结束的两种形式 |
| `FINISHED_STATUSES` | `done`、`reused`、`failed` | 不再继续处理的集合 |

`clear_finished_downloads` 的实际删除条件是 `status NOT IN (ACTIVE_STATUSES)`，因此删除范围并不完全等同 `FINISHED_STATUSES`；而 `clear_completed_downloads` 只删除成功完成的任务。若未来新增中间态，应同时检查两类清理逻辑。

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

## 旧库列补齐机制

新引入的 `book_url`、`name_fixed`、`book_id`、`title`、`authors` 不能假设所有历史库都已包含这些列。为此 `_connect` 在创建连接后读取 `PRAGMA table_info(downloads)`，并把现有列名收集到集合中，然后逐项比对 `_ADDED_COLUMNS`；缺失列才执行 `ALTER TABLE ADD COLUMN name declaration`，最后提交一次变更。

| 列名 | 补齐声明 | 默认值策略 |
| --- | --- | --- |
| `book_url` | `TEXT NOT NULL DEFAULT ''` | 新入库记录留空，后续从下载历史回填 |
| `name_fixed` | `TEXT NOT NULL DEFAULT ''` | 未判定时留空，命名修复成功后置 `ok` |
| `book_id` | `TEXT NOT NULL DEFAULT ''` | 入口没有数字编号时留空 |
| `title` | `TEXT NOT NULL DEFAULT ''` | 入口没有标题时使用 `filename_hint` 兜底 |
| `authors` | `TEXT NOT NULL DEFAULT ''` | JSON 序列化的空列表，避免下游解码异常 |

声明语句集中写在常量里且不接受外部输入，因此补齐流程本身不存在从用户请求拼装 SQL 的风险。对于全新数据库，`CREATE TABLE IF NOT EXISTS` 中的 `SCHEMA` 仍是建表依据；补齐逻辑只在 PRAGMA 发现已有表且缺少列时触发。

**本节来源**
- [zlibrary_download_store.py:33-57](file://zlibrary_download_store.py#L33-L57)
- [zlibrary_download_store.py:59-73](file://zlibrary_download_store.py#L59-L73)

## 持久化层 API 行为

### 获取数据库路径

`get_download_db_path(root_dir)` 接受可选根目录；未提供时使用 `DOWNLOAD_DB_ROOT`，即模块所在目录下的 `output` 子目录，再拼接固定文件名 `downloads.sqlite3`。测试则可以直接构造一个临时目录中的路径，从而避免读写真实输出目录。

### 插入记录

`insert_download(db_path, **fields)` 从 `_COLUMNS` 中挑选键，缺失值依次回退到 `_DEFAULTS` 和空字符串，然后写入整张记录。它返回新行的 `id`，调用方据此做后续唯一更新。

对于调用方而言，最少需要 `link`；状态默认进入 `queued`，字节列默认进入 `0`。`DownloadManager.enqueue` 还额外提交 `name`、`domain`、`book_url`、`book_id`、`title`、`authors` 和 `created_at`。

### 增量更新

`update_download(db_path, record_id, **fields)` 只允许更新 `_COLUMNS` 中存在的列；未知键被静默忽略。这是“每轮下载回调只传必要字段”的设计前提：调用处可以反复设置 `status`、`bytes_done`、`finished_at` 而不担心拼写错误或多余参数污染数据。

### 查询

`fetch_downloads(db_path, statuses=None)` 使用 `ORDER BY id` 返回字典列表，顺序为最旧记录在前。如果传入 `statuses`，会在 `WHERE status IN (...)` 中使用参数占位，避免把 Python 序列直接拼进 SQL。

### 完成记录清理

有两套清理方法：

| 方法 | 删除条件 | 适用场景 |
| --- | --- | --- |
| `clear_finished_downloads` | `status NOT IN (ACTIVE_STATUSES)` | 快速释放磁盘与显示空间，失败记录也会清掉 |
| `clear_completed_downloads` | `status IN (COMPLETED_STATUSES)` | 清除已确认成功的记录，保留失败行方便重试 |

### 重置命名标记

`reset_name_marks(db_path)` 把 `name_fixed` 不为空的行清空，并附带重置其 `error`。这会令下一次 `fix_names` 重新检查所有曾被改名的记录。返回值是被影响的行数。

### 活跃记录计数

`count_active_downloads(db_path)` 返回 `ACTIVE_STATUSES` 中的记录数量。该方法适合暴露给健康检查或监控；现有业务侧主要使用 `DownloadManager.count_active_downloads` 或通过快照统计活跃任务。

**本节来源**
- [zlibrary_download_store.py:59-160](file://zlibrary_download_store.py#L59-L160)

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
| 命名修复 | 扫描已完成但未打标记的行，反向解析作者并把正确文件名写回 `path` 与 `name_fixed` |

```mermaid
flowchart TD
    Start(["调用 enqueue"]) --> Validate["校验 items 是否为列表"]
    Validate --> Loop{"逐项处理"}
    Loop --> Insert["插入 queued 记录<br/>含 link/name/domain/<br/>book_url/book_id/title/authors"]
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

## 入口记录的 book_id / title / authors 来源

新版下载的识别维度不再只有 `link`。`enqueue` 在把条目放进队列之前，会从入口字典中提取并清洗这些字段：

| 入口键 | 读取方式 | 写入记录列 | 处理规则 |
| --- | --- | --- | --- |
| `link` | `str(entry.get("link") or "")` | `link` | 必须非空白，否则抛出 `ZlibConfigError` |
| `filename_hint` | `str(entry.get("filename_hint") or "")` | `name` | 交给 `book_filename(hint, authors)` 生成目标文件名 |
| `authors` | `all_authors(entry.get("authors") or [])` | `authors` | 用 JSON 写入，保证下游可用 `json.loads` 反序列化 |
| `book_ref` | `str(entry.get("book_ref") or "")` | `book_url` | 保留为 `/book/<token>` 风格的精确引用 |
| `book_id` | `str(entry.get("book_id") or "")` | `book_id` | 数字书号，参与站点精准匹配 |
| `title` | `str(entry.get("title") or "")` | `title` | 原文留存，空值时回退到 `filename_hint`，不参与 64 字符截断 |

`DownloadManager.enqueue` 把这些字段一同传入 `store.insert_download`，由持久化层以 `_COLUMNS` 约束落盘，并立即返回 `record_id`，随后由 `_spawn` 启动真正的工作协程。因此即使后续发生失败与重试，`book_id`、`title` 与 `authors` 也能随着记录一并保留，不会因临时状态丢失。

```mermaid
flowchart LR
    Entry["下载入口字典"] --> Extract["enqueue 逐项提取<br/>link/filename_hint/authors/<br/>book_ref/book_id/title"]
    Extract --> Sanitize["空值清洗与安全校验"]
    Sanitize --> NameGen["book_filename(hint, authors)"]
    Sanitize --> JSON["json.dumps(authors)"]
    NameGen --> Insert["insert_download"]
    JSON --> Insert
    Sanitize --> Insert
    Insert --> Persist["downloads 表一行"]
```

**图示来源**
- [zlibrary_download_manager.py:160-198](file://zlibrary_download_manager.py#L160-L198)
- [zlibrary_download_store.py:22-38](file://zlibrary_download_store.py#L22-L38)

**本节来源**
- [zlibrary_download_manager.py:160-198](file://zlibrary_download_manager.py#L160-L198)
- [zlibrary_download_store.py:22-38](file://zlibrary_download_store.py#L22-L38)

## 前端本地标记的反写链路

前端不是简单地把一条 URL 放入本地标记集合；每次渲染时会把 `key`、`title`、`authors` 一并传给 `useLocalDownloads.mark`，由后端据此反写对应的历史行。涉及的相关页面行为如下：

| 页面 | key 取值 | title 取值 | authors 取值 | 触发时机 |
| --- | --- | --- | --- | --- |
| `HistoryPage` | `row.download_url ?? row.url ?? \`row-{index}\`` | `row.name` | `authorNames(row)` | 本页行集合稳定后，在 `useEffect` 的微任务中标记 |
| `BookDetailPage` | `token` | `book.name ?? book.title` | `authorNames(book)` | 组件挂载后，`token` 或 `book` 变化时标记 |
| `BooklistDetailPage` | 书目行对应的引用键 | 行中的书名 | 作者列表 | 打开书单详情后标记该行所属书籍 |
| `HomePage` | 首页卡片键值 | 卡片书名 | 作者列表 | 首页列表加载完成后 |

`HistoryPage` 的行为尤其重要：它从 `authorNames(row)` 得到规范化后的作者字符串，并在微任务中统一写入 `{ key, title, authors }`。这样当用户查看历史行、点击“加入下载队列”时，同一个 `download_url` 已经能在后端按 `link` 精确找到对应行，从而用正确的 `title` 和 `authors` 去修正缺失的历史字段，避免 `name` 仅由提示词生成的偏差。

```mermaid
sequenceDiagram
    participant Page as "前端历史页面"
    participant Local as "useLocalDownloads"
    participant Backend as "本地下载接口"
    participant Store as "downloads 表"

    Page->>Local: "mark([{key, title, authors}])"
    Local->>Backend: "提交 key/title/authors"
    Backend->>Store: "按 link 或 book_url 匹配行"
    Store-->>Backend: "返回命中行"
    Backend->>Store: "update_download(title, authors)"
    Store-->>Local: "受影响行数"
    Note over Page: "本地标记集合与标题作者现在与持久记录一致"
```

**图示来源**
- [frontend/src/HistoryPage.tsx:130-190](file://frontend/src/HistoryPage.tsx#L130-L190)
- [frontend/src/BookDetailPage.tsx:70-90](file://frontend/src/BookDetailPage.tsx#L70-L90)
- [zlibrary_download_manager.py:160-198](file://zlibrary_download_manager.py#L160-L198)

**本节来源**
- [frontend/src/HistoryPage.tsx:130-190](file://frontend/src/HistoryPage.tsx#L130-L190)
- [frontend/src/BookDetailPage.tsx:70-90](file://frontend/src/BookDetailPage.tsx#L70-L90)
- [zlibrary_download_manager.py:160-198](file://zlibrary_download_manager.py#L160-L198)

## 典型数据流

一条完整下载任务的数据库交互次序如下：

1. `enqueue` 调用 `insert_download`，返回 `record_id`。
2. `_spawn` 创建协程任务并登记到 `_tasks`。
3. `_run` 取得信号量后，先写 `status=downloading`。
4. 下载过程中通过 `on_progress` 回调只更新 `DownloadManager` 内部字典。
5. 成功时按 `outcome.reused` 写出 `reused` 或 `done`，同时回填路径、字节数和结束时间。
6. 异常时写出 `failed`，并把错误消息截断到最多 300 个字符。
7. `fix_names` 从已完成但 `name_fixed != ok` 的记录出发，按 `link`、`book_url` 或下载历史反查作者，改写 `path` 与 `name_fixed`，必要时回填 `book_url`。
8. Web 前端或其他消费者通过 `snapshot` 或 `store.fetch_downloads` 拉取记录，并按需执行 `clear_finished_downloads` 或 `clear_completed_downloads`。

```mermaid
sequenceDiagram
    participant Caller as "调用方或 Web 接口"
    participant Manager as "DownloadManager"
    participant Store as "下载记录存储"
    participant Client as "Z-Library 客户端"

    Caller->>Manager: "enqueue(items, subdir, domain)"
    Manager->>Store: "insert_download(name, link, domain,<br/>book_url, book_id, title, authors)"
    Store-->>Manager: "返回 record_id"
    Manager->>Manager: "创建协程任务"
    Manager->>Store: "update_download(record_id, downloading)"
    Manager->>Client: "download_book(target, dest_dir, on_progress)"
    Client-->>Manager: "on_progress(done, total)"
    Manager->>Manager: "更新内存进度字典"
    Manager->>Store: "update_download(done/reused,<br/>path, bytes_done, bytes_total, finished_at)"
    Note over Manager,Client: "异常时写出 failed 与错误消息"
    Manager->>Store: "fix_names 按 link/book_url 反查作者"
    Store-->>Manager: "返回记录列表"
    Caller->>Manager: "snapshot()"
    Manager->>Store: "fetch_downloads()"
    Store-->>Manager: "返回记录列表"
    Manager-->>Caller: "合并内存进度后的快照"
```

**图示来源**
- [zlibrary_download_manager.py:87-182](file://zlibrary_download_manager.py#L87-L182)
- [zlibrary_download_manager.py:230-300](file://zlibrary_download_manager.py#L230-L300)
- [zlibrary_download_store.py:59-106](file://zlibrary_download_store.py#L59-L106)

**本节来源**
- [zlibrary_download_manager.py:87-300](file://zlibrary_download_manager.py#L87-L300)
- [tests/test_zlibrary_download_manager.py:102-200](file://tests/test_zlibrary_download_manager.py#L102-L200)

## 状态机与过滤规则

`queue` 代表刚入队。只有在协程真正获得并发许可并开始下载时才变为 `downloading`。因此，如果后台因容量不足而未激活信号量，记录可能停留在 `queued` 直到任务开始运行。

活跃状态集合被用于两类关键查询：

| 查询点 | 使用条件 |
| --- | --- |
| `fetch_downloads(statuses=ACTIVE_STATUSES)` | 查找仍应被视为进行中的任务 |
| `clear_finished_downloads` | 删除所有不属于活跃状态的记录 |
| `clear_completed_downloads` | 仅删除 `done`、`reused` |
| `count_active_downloads` | 统计活动任务数量 |
| `mark_interrupted` | 启动时把残留活跃记录改为 `failed` |
| `fix_names` | 对 `done`、`reused` 且 `name_fixed != ok` 的行重新解析作者 |

由于 `fetch_downloads` 使用 `ORDER BY id` 升序，快照默认返回最早任务优先；这与某些期望“最近任务靠前”的消费端不同，调用者应按实际需求排序。`count_active_downloads` 只统计 `queued` 和 `downloading`。

**本节来源**
- [zlibrary_download_store.py:20-21](file://zlibrary_download_store.py#L20-L21)
- [zlibrary_download_store.py:97-160](file://zlibrary_download_store.py#L97-L160)
- [zlibrary_download_manager.py:59-102](file://zlibrary_download_manager.py#L59-L102)

## 清理策略

两套清理方法的行为差异如下：

| 方法 | 保留 | 删除 |
| --- | --- | --- |
| `clear_finished_downloads` | `queued`、`downloading` | `done`、`reused`、`failed` |
| `clear_completed_downloads` | `queued`、`downloading`、`failed` | `done`、`reused` |

前者可以用一句话概括：**只要不是 `queued` 或 `downloading`，就认为可以移除**，包括已经真实落盘的 `reused` 记录。后者更适合“完成后可归档，但失败记录需长期保留以支持重试”的场景。

无论哪种清理，都只删除数据库行，不会触碰已经写入的真实文件。如果需要回收无用下载文件，应由上层流程依据 `path`、`filename_hint` 或应用规则另行决策。命名修复的 `reset_name_marks` 也只做行内标记清零，不会删除任务行。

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
- [zlibrary_download_store.py:112-131](file://zlibrary_download_store.py#L112-L131)

**本节来源**
- [zlibrary_download_store.py:112-131](file://zlibrary_download_store.py#L112-L131)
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

此外，`_ADDED_COLUMNS` 与 `_DEFAULTS` 的契约同样受测试约束：缺失字段必须能走默认值分支，且补齐逻辑不得修改已有列的定义。

**本节来源**
- [tests/test_zlibrary_download_manager.py:94-200](file://tests/test_zlibrary_download_manager.py#L94-L200)
- [tests/test_zlibrary_download_manager.py:200-243](file://tests/test_zlibrary_download_manager.py#L200-L243)

## 已知限制与排查建议

### 连接模式

每次公开方法都会新建连接，并在使用 `contextlib.closing` 关闭。对于单条读取或单条更新，这种设计简单可靠。高吞吐读多写少场景下，连接开销是可接受的权衡，但不应假设同一进程中连接被缓存。`_connect` 内部确实只做一次性 `PRAGMA` 检查并提交补齐结果，但该状态随连接关闭而丢失。

### 并发安全性

SQLite 不支持高频并发写入而不加锁。由于写入点是按任务 id 隔离的，且每行更新通常在同一个协程上下文中串行发生，常见任务不会产生写冲突。不过，多个进程同时写入同一条记录的 id，仍可能受到 SQLite 写入锁影响。生产部署时应保证只有一个写入者。

### 错误消息长度

下载失败时错误消息会被截断到 `MAX_ERROR_LENGTH`，当前值为 300。超过长度的堆栈详情会在日志之外丢失。若需长期保留长错误上下文，应在日志系统或外部诊断通道中补充。

### 未完成进度的列类型

尽管有默认值，`update_download` 不会验证列类型。若上游传入字符串 `"hello"` 给 `bytes_done`，SQLite 可能接受它，而下游整数比较就可能产生意外结果。调用方应当始终写入整数或省略该列。

### 新旧列混用的风险

`SCHEMA` 字面量与 `_COLUMNS`、`_ADDED_COLUMNS` 之间存在事实上的不一致：`book_id`、`title`、`authors` 不在 `CREATE TABLE` 字面量中，但在 `_COLUMNS` 与补齐列表中都存在。这不会影响初次建表，也不会阻止补齐；不过对“通过 SQL 文本推断列集合”的工具会产生误导。新增列时必须同步更新三处：`_COLUMNS`、`_ADDED_COLUMNS`、`SCHEMA` 字面量。

### 清理风险

`clear_finished_downloads` 不清理 `failed` 之外的长尾数据，也不区分 `reused` 与 `done`。虽然底层确有复用文件，但历史消费端无法仅凭此表区分“刚完成的可清理下载”和“重要复用文件”。清理前应结合业务需求选择 `clear_completed_downloads`，或先在查询层按 `book_id`、`book_url` 做去重后再决定是否删除。

### 常见排查路径

| 现象 | 建议检查 |
| --- | --- |
| 前端看不到任务 | 确认读取的是 `DOWNLOAD_DB_ROOT/output/downloads.sqlite3` 还是自定义 `db_path` |
| 任务显示下载中但磁盘无文件 | 查看 `status` 是否为 `downloading` 并检查 `error` |
| 任务结束后没有 path | 确认 `DownloadManager._run` 是否进入成功分支 |
| 清理后仍有下载记录 | 检查是否有记录仍处于 `queued` 或 `downloading` |
| 重启后出现失败任务 | 属于 `mark_interrupted` 的正常保护行为 |
| 历史行没有作者或书名 | 检查前端是否正确调用 `local.mark`，以及 `enqueue` 是否收到 `authors`、`title`、`book_id` |
| 已有库报错找不到新增列 | 确认 `_connect` 的补齐逻辑是否在连接建立时被执行 |
| `fetch_downloads` 结果顺序不符合预期 | 注意它是 `ORDER BY id` 升序，如需最近优先应显式反转 |

**本节来源**
- [zlibrary_download_store.py:59-160](file://zlibrary_download_store.py#L59-L160)
- [zlibrary_download_manager.py:59-74](file://zlibrary_download_manager.py#L59-L74)
- [zlibrary_download_manager.py:151-182](file://zlibrary_download_manager.py#L151-L182)
- [zlibrary_download_manager.py:230-300](file://zlibrary_download_manager.py#L230-L300)

## 结论

`downloads.sqlite3` 是一个简洁但边界清晰的下载记录存储层：它以明确命名的 SQLite 表描述下载生命周期，以 `_COLUMNS`、`_DEFAULTS` 和 `_ADDED_COLUMNS` 收敛字段契约，通过只写列更新降低并发写入成本，并通过 `ALTER TABLE ADD COLUMN` 在不破坏既有库的前提下补齐 `book_url`、`name_fixed`、`book_id`、`title`、`authors`。

它的角色可以从两个方向理解：

- **向下**：只承诺行级写入、列存在性过滤、基于 `ACTIVE_STATUSES` 与 `COMPLETED_STATUSES` 的幂等清理。
- **向上**：由 `DownloadManager.enqueue` 注入 `book_id`、`title`、`authors` 等入口元数据，由前端页面把 `key/title/authors` 反写到历史行，再由 `fix_names` 借助 `link`、`book_url` 或站点下载历史进一步收敛作者和文件名。

与 `library_index.py` 的区别在于：索引表描述**已存在的电子书文件内容**，而本表描述**本次工具发起的下载任务和最终落盘结果**。两者都属于持久化数据结构，但面向不同的消费者和问题空间。文档中尚未收录这套 Schema 时，推荐把它作为下载记录的专用子页，集中说明表结构、行意义、状态过滤条件，以及与 `DownloadManager` 之间的职责边界。