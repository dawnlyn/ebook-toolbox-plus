# 数据结构与 SQLite Schema（IndexedFileRecord 与 files 表）

<cite>
**本文档引用的文件**
- [library_index.py](file://library_index.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与本模块职责](#项目结构与本模块职责)
3. [核心数据模型：IndexedFileRecord](#核心数据模型indexedfilerecord)
4. [全局常量与设计意图](#全局常量与设计意图)
5. [文本与扩展名标准化工具链](#文本与扩展名标准化工具链)
6. [索引目标判定与数据库路径工具](#索引目标判定与数据库路径工具)
7. [SQLite 数据库 Schema 完整清单](#sqlite-数据库-schema-完整清单)
8. [索引设计与其查询场景对照](#索引设计与其查询场景对照)
9. [记录构造、加载与写入流程](#记录构造加载与写入流程)
10. [ER 图与关系说明](#er-图与关系说明)
11. [常见问题排查](#常见问题排查)
12. [性能考量与扩展建议](#性能考量与扩展建议)

## 引言

Ebook Toolbox Plus 使用一个轻量级 SQLite 数据库，对指定根目录下的电子书资源建立索引。该模块的核心目标是把「磁盘上的电子书文件」映射为 Python 中不可变的 `IndexedFileRecord` 对象，并在 SQLite `files` 表中以统一键空间、明确优先级和三层哈希机制保存元数据。理解这个映射关系后，新增电子书格式、改进搜索精度以及定位索引失效问题都会变得直观。

本文档面向初次接触本项目的读者逐字段说明业务含义，同时也为进阶开发者提供索引列顺序、哈希短路策略及扩展方式的技术细节。

## 项目结构与本模块职责

`library_index.py` 是本仓库中与数据持久化直接相关的单一模块。它同时承担以下职责：

- 定义电子书记录的内存数据模型；
- 定义电子书扩展名集合及其优先级；
- 负责数据库路径定位、Schema 建表与幂等维护；
- 实现磁盘扫描、增量更新、删除清理与提交；
- 提供前缀匹配、精确书号查找、哈希计算与重复判断等上层能力。

```mermaid
graph TB
    Root["根目录<br/>root_dir"] --> Scanner["递归扫描<br/>fast_walk"]
    Scanner --> Candidate["候选文件"]
    Candidate --> Filter["过滤门：<br/>存在性、DB排除、$开头目录、扩展名白名单"]
    Filter --> Record["构造 IndexedFileRecord"]
    Record --> DB[("_file_index.sqlite3<br/>files 表")]
    Loaders["查询器<br/>load_index_records / query_best_prefix_match<br/>query_best_exact_book_match"] --> DB
    Hashers["哈希工具<br/>calculate_quick_hash / calculate_full_hash<br/>files_share_content"] --> DB
```

**图示来源**
- [library_index.py:1-24](file://library_index.py#L1-L24)
- [library_index.py:121-220](file://library_index.py#L121-L220)
- [library_index.py:253-286](file://library_index.py#L253-L286)
- [library_index.py:331-398](file://library_index.py#L331-L398)

**本节来源**
- [library_index.py:1-24](file://library_index.py#L1-L24)
- [library_index.py:121-220](file://library_index.py#L121-L220)

## 核心数据模型：IndexedFileRecord

`IndexedFileRecord` 使用 `@dataclass(frozen=True)` 声明为不可变记录。这一设计保证同一份记录一经创建就不能被原地修改，从而避免读取方误改共享引用导致索引状态不一致。所有字段类型与业务语义如下。

| 字段 | 类型 | 业务含义 |
| --- | --- | --- |
| `path` | `Path` | 文件的绝对或相对路径，对应数据库中主键。它是唯一物理标识。 |
| `name` | `str` | 原始文件名，包含扩展名，用于显示或人类可读对比。 |
| `stem` | `str` | 去掉扩展名前的文件名部分，例如 `ebook.epub` 的 `ebook`。 |
| `stem_norm` | `str` | 经 `normalize_text(stem)` 标准化后的名称，去除非标字符并小写，用于模糊前缀匹配。 |
| `ext` | `str` | 标准化扩展名，始终带点且小写。例如 `.EPUB` 会被归一为 `.epub`。 |
| `ext_priority` | `int` | 基于 `SUPPORTED_EBOOK_EXTENSIONS` 枚举序计算的优先级；越小越优先。 |
| `book_key` | `str` | 由标题与扩展名共同组成的键空间，形式为“标准化标题|标准化扩展名”。 |
| `size` | `int` | 文件字节大小，用于快速短路比较。 |
| `mtime` | `float` | 最后修改时间，用于同键多版本时择优。 |
| `quick_hash` | `str \| None` | 快速哈希摘要；未计算时为 `None`。 |
| `full_hash` | `str \| None` | 完整内容哈希摘要；未计算时为 `None。 |

不可变性的关键收益是：写入路径只生成新 `IndexedFileRecord`，而不会篡改已有记录；SQL 层也通过明确的 `path` 主键进行增量插入或更新，降低并发或多次重建时的污染风险。

**本节来源**
- [library_index.py:16-24](file://library_index.py#L16-L24)
- [library_index.py:253-267](file://library_index.py#L253-L267)

## 全局常量与设计意图

### 索引文件名

索引数据库文件名固定为 `_file_index.sqlite3`，与 `get_index_db_path(root_dir)` 组合后形成每个根目录独立存放的索引库，便于按库隔离管理。

### 受支持电子书扩展名

`SUPPORTED_EBOOK_EXTENSIONS` 定义了当前系统识别的电子图书扩展名集合。当前成员依次为 epub、pdf、txt、mobi、azw3。其枚举序即默认排序依据，新增格式时无需调整其他逻辑，只需追加到该元组。

### 扩展名优先级

`EXTENSION_PRIORITY` 通过 `enumerate` 将扩展名映射为其在元组中的位置，因此靠后的扩展名数值更大、优先级更低。当同一个规范化标题匹配多个扩展名时，较小优先级会胜出。

### 跳过目录

`SKIP_DIRS` 是一个集合类型的跳过目录白名单，包含 `System Volume Information`、`$Recycle.Bin`、`Config.Msi`、`Recovery`、`Documents and Settings`、`PerfLogs`、`Program Files`、`Program Files (x86)`、`Windows` 等目录。配合 `$` 开头的名称检查，可避免扫描系统还原点、回收站、安装缓存等无意义路径。

### 快速哈希块大小

`QUICK_HASH_CHUNK_SIZE = 64 * 1024` 表示单次读写块大小为 64 KiB。快速哈希先读文件头部一段，再根据文件大小决定是否再读取尾部一段，从而在不读取整个大文件的情况下得到较稳定的指纹。

### 扩展一个新电子书格式的落地步骤

新增扩展名时，仅需将新后缀追加到 `SUPPORTED_EBOOK_EXTENSIONS`。此后 `EXTENSION_PRIORITY` 会自动获得新的序号，`is_valid_index_target` 的默认白名单、前缀匹配查询的默认扩展集合都会继承该配置，不需要逐个调用点修改。

| 配置项 | 取值范围或结构 | 影响面 | 扩展方式 |
| --- | --- | --- | --- |
| `INDEX_DB_FILENAME` | 固定字符串 | 索引库文件名 | 一般不修改 |
| `SUPPORTED_EBOOK_EXTENSIONS` | 元组 | 默认白名单、优先级、匹配查询 | 追加即可 |
| `EXTENSION_PRIORITY` | `{扩展名: 整数}` | 同名多格式择优 | 自动派生 |
| `SKIP_DIRS` | 目录名字符串集合 | 跳过目录过滤 | 新增系统目录名 |
| `QUICK_HASH_CHUNK_SIZE` | 正整数字节数 | 快速哈希读取边界 | 按文件大小调整 |

**本节来源**
- [library_index.py:11-20](file://library_index.py#L11-L20)
- [library_index.py:36-44](file://library_index.py#L36-L44)
- [library_index.py:331-345](file://library_index.py#L331-L345)

## 文本与扩展名标准化工具链

### normalize_text

`normalize_text(text)` 首先用正则表达式去除除中文范围与单词字符以外的全部字符，随后执行小写转换。参数为空时使用空字符串兜底，使调用处无需单独判空。这样做的目的是让不同拼写风格、大小写混合或带有标点符号的书名落到同一规范值上，从而提高前缀匹配的召回率。

### normalize_extension

`normalize_extension(extension)` 对空输入返回空字符串；若扩展名不带点则自动补点，并统一转为小写。这使得后续比较无需关心用户传入 `.PDF`、`PDF` 或 `pdf`。

### build_book_key

`build_book_key(title, extension)` 返回由标准化标题与标准化扩展名拼接成的键字符串，中间使用竖线分隔。`book_key` 是整个系统的精确判等键空间，既要求标题规范化一致，又要求扩展名完全一致。

下表展示若干边界输入下键空间的返回值形态：

| 输入标题 | 输入扩展名 | 标准化标题 | 标准化扩展名 | book_key 形态 |
| --- | --- | --- | --- | --- |
| `"A Brief History of Time"` | `"EPUB"` | `"abrieﬂistoryoftime"` | `".epub"` | `"abrieﬂistoryoftime|.epub"` |
| `"《时间简史》(精装)"` | `".txt"` | `"时间简史"` | `".txt"` | `"时间简史|.txt"` |
| `""` | `"mobi"` | `""` | `".mobi"` | `"".|.mobi"` |
| `None` | `"azw3"` | `""` | `".azw3"` | `"".|.azw3"` |

`book_key` 的关键性质在于：只要标题规范化结果相同且扩展名相同，不同物理文件仍可拥有相同的精确键空间值，此时选择依据退化为 `size DESC, mtime DESC`，即体积较大者、或体积相同时修改时间更晚者优先。这也解释了为何同名但不同后缀的文件会产生两条独立记录。

**本节来源**
- [library_index.py:26-44](file://library_index.py#L26-L44)
- [library_index.py:286-297](file://library_index.py#L286-L297)

## 索引目标判定与数据库路径工具

### is_valid_index_target

`is_valid_index_target(path, allowed_extensions=None)` 提供四道过滤门，只有全部通过的候选才会进入索引构建流程：

1. **文件存在性**：仅普通文件进入索引，目录和无效路径直接返回 `False`。
2. **索引自身排除**：文件名等于 `INDEX_DB_FILENAME` 的路径被排除，防止索引库自身被再次扫描进索引。
3. **危险目录排除**：只要路径组成部分以 `$` 开头，或者属于 `SKIP_DIRS` 白名单，就返回 `False`。
4. **扩展名白名单**：当 `allowed_extensions` 为 `None` 时表示放行；否则要求 `path.suffix.lower()` 出现在允许列表中。

### get_index_db_path

`get_index_db_path(root_dir)` 把根目录与 `INDEX_DB_FILENAME` 组合成索引库路径。它与各查询函数共用同一入口，确保同一根目录始终访问同一数据库文件。

```mermaid
flowchart TD
    Start(["is_valid_index_target"]) --> CheckFile["是否普通文件"]
    CheckFile -->|否| FalseOut["返回 False"]
    CheckFile -->|是| CheckDB["是否为索引数据库文件"]
    CheckDB -->|是| FalseOut
    CheckDB -->|否| CheckPrefix["路径段是否以 $ 开头"]
    CheckPrefix -->|是| FalseOut
    CheckPrefix -->|否| CheckSkip["是否属于 SKIP_DIRS"]
    CheckSkip -->|是| FalseOut
    CheckSkip -->|否| Allowed{"是否传入了扩展名列表"}
    Allowed -->|否| TrueOut["返回 True"]
    Allowed -->|是| ExtCheck["路径后缀是否在白名单中"]
    ExtCheck -->|否| FalseOut
    ExtCheck -->|是| TrueOut
```

**图示来源**
- [library_index.py:11-20](file://library_index.py#L11-L20)
- [library_index.py:46-57](file://library_index.py#L46-L57)

**本节来源**
- [library_index.py:11-20](file://library_index.py#L11-L20)
- [library_index.py:46-57](file://library_index.py#L46-L57)

## SQLite 数据库 Schema 完整清单

`ensure_index_schema(conn)` 负责幂等创建表与三个索引。DDL 全文如下。

### 建表语句

```sql
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    stem TEXT NOT NULL,
    stem_norm TEXT NOT NULL,
    ext TEXT NOT NULL,
    ext_priority INTEGER NOT NULL,
    book_key TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    quick_hash TEXT,
    full_hash TEXT
)
```

| 列名 | SQL 类型 | 约束 | 对应 dataclass 字段 |
| --- | --- | --- | --- |
| `path` | `TEXT` | 主键 | `path` |
| `name` | `TEXT` | 非空 | `name` |
| `stem` | `TEXT` | 非空 | `stem` |
| `stem_norm` | `TEXT` | 非空 | `stem_norm` |
| `ext` | `TEXT` | 非空 | `ext` |
| `ext_priority` | `INTEGER` | 非空 | `ext_priority` |
| `book_key` | `TEXT` | 非空 | `book_key` |
| `size` | `INTEGER` | 非空 | `size` |
| `mtime` | `REAL` | 非空 | `mtime` |
| `quick_hash` | `TEXT` | 可选 | `quick_hash` |
| `full_hash` | `TEXT` | 可选 | `full_hash` |

### 索引语句

```sql
CREATE INDEX IF NOT EXISTS idx_files_stem_lookup ON files(stem_norm, ext_priority, size DESC, mtime DESC)
CREATE INDEX IF NOT EXISTS idx_files_book_key ON files(book_key)
CREATE INDEX IF NOT EXISTS idx_files_size_hash ON files(size, quick_hash, full_hash)
```

三处 `IF NOT EXISTS` 保证重复执行也不会报错，这与幂等建表的业务约定一致。

**本节来源**
- [library_index.py:59-91](file://library_index.py#L59-L91)

## 索引设计与其查询场景对照

SQLite 索引遵循最左前缀原则：复合索引 `(a, b, c, d)` 只能有效加速以 `a` 开头的前缀查询。因此列的顺序决定了哪些查询能真正命中索引。

| 索引 | 包含列 | 主要查询场景 | 为什么该列顺序有效 |
| --- | --- | --- | --- |
| `idx_files_stem_lookup` | `stem_norm, ext_priority, size DESC, mtime DESC` | 前缀匹配、扩展名限定、择优取最优一份 | `LIKE` 使用前缀时命中 `stem_norm`；随后可用 `ext_priority ASC` 做格式优先筛选，再结合 `size DESC`、`mtime DESC` 选出最新最大版本。 |
| `idx_files_book_key` | `book_key` | 精确书号查找 | `book_key` 由标题与扩展名共同构成，相等查询可直接走二级索引，避免全表扫描。 |
| `idx_files_size_hash` | `size, quick_hash, full_hash` | 大小比较、快速哈希比较、完整哈希最终确认 | `files_share_content` 与去重判断按大小→快速哈希→完整哈希三段推进，列顺序与短路顺序对齐。 |

值得注意的是 `idx_files_stem_lookup` 中 `size DESC, mtime DESC` 是排序优化列。虽然 `ORDER BY` 不一定总是走索引，但该顺序与 `query_best_prefix_match` 的排序要求更接近，有助于减少额外排序开销。

```mermaid
flowchart LR
    MatchTitle["输入书名 title"] --> Normalize["normalize_text"]
    Normalize --> Prefix["stem_norm LIKE 标题前缀"]
    Prefix --> ExtFilter["ext IN 白名单"]
    ExtFilter --> PrioritySort["ext_priority ASC"]
    PrioritySort --> SizeDesc["size DESC"]
    SizeDesc --> MtimeDesc["mtime DESC"]
    MtimeDesc --> LimitOne["LIMIT 1"]
    LimitOne --> BestPath["返回最佳文件 path"]
```

**图示来源**
- [library_index.py:83-91](file://library_index.py#L83-L91)
- [library_index.py:286-313](file://library_index.py#L286-L313)

**本节来源**
- [library_index.py:83-91](file://library_index.py#L83-L91)
- [library_index.py:286-313](file://library_index.py#L286-L313)

## 记录构造、加载与写入流程

### _record_from_row 反序列化规则

`_record_from_row(row)` 按列位置把 SQLite 返回行转换为 `IndexedFileRecord`：

- 第 0 列作为 `Path`；
- 第 1 至第 6 列为字符串字段；
- 第 5 列 `ext_priority`、第 7 列 `size` 显式转为整数；
- 第 8 列 `mtime` 显式转为浮点数；
- 第 9 列和第 10 列为可选哈希值，可能为 `None`。

这种显式类型转换提高了跨平台浮点行为一致性，并保证返回给调用方的 `size`、`mtime` 始终是 Python 原生数值类型。

### ensure_index_schema 幂等建表

每次连接数据库都会调用 `ensure_index_schema(conn)`。由于三处 DDL 都使用了 `IF NOT EXISTS`，即使索引不存在也会创建，已存在则跳过。这意味着：

- 首次运行会一次性创建表和索引；
- 后续重建索引不会因表已存在而失败；
- 如果将来要增加新列，仍需要先变更 `INSERT`/`UPDATE` 语句和 `_record_from_row`，再考虑使用迁移策略。

### 写入与更新契约

扫描阶段会把候选文件分为三类：

| 类别 | 触发条件 | SQL 行为 |
| --- | --- | --- |
| 新增 `to_insert` | 路径不在 `existing_files` 中 | `INSERT` 九个字段 |
| 修改 `to_update` | `mtime` 或 `size` 发生变化 | `UPDATE` 元数据并把 `quick_hash`、`full_hash` 置空 |
| 删除 `to_delete` | 数据库中有但磁盘已不存在 | `DELETE WHERE path = ?` |

`UPDATE` 时把两个哈希置空是有意的降级策略：文件内容变化后无法从旧记录推断哈希，必须重新计算。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Indexer as "generate_file_index"
    participant FS as "文件系统"
    participant Conn as "SQLite 连接"

    Caller->>Indexer: "传入 root_dir 与可选更新目录"
    Indexer->>Conn: "connect + ensure_index_schema"
    Indexer->>Conn: "读取 existing_files"
    Indexer->>FS: "递归扫描候选路径"
    FS-->>Indexer: "文件条目"
    Indexer->>Indexer: "过滤、分类 to_insert / to_update"
    Indexer->>Conn: "executmany DELETE / INSERT / UPDATE"
    Conn-->>Indexer: "commit"
    Indexer-->>Caller: "返回索引库路径"
```

**图示来源**
- [library_index.py:121-220](file://library_index.py#L121-L220)
- [library_index.py:221-251](file://library_index.py#L221-L251)

**本节来源**
- [library_index.py:221-251](file://library_index.py#L221-L251)
- [library_index.py:253-285](file://library_index.py#L253-L285)

## ER 图与关系说明

本模块只有一个业务实体 `files`。其字段集合如下。

| 实体 | 属性 | 主键 | 外键 | 备注 |
| --- | --- | --- | --- | --- |
| `files` | `path`、`name`、`stem`、`stem_norm`、`ext`、`ext_priority`、`book_key`、`size`、`mtime`、`quick_hash`、`full_hash` | `path` | 无 | 每行对应一个被收录的电子书文件 |

索引并非外键约束，而是查询性能支撑：

| 名称 | 作用于列 | 目的 |
| --- | --- | --- |
| `idx_files_stem_lookup` | `stem_norm, ext_priority, size DESC, mtime DESC` | 前缀匹配、格式择优、取最新版本 |
| `idx_files_book_key` | `book_key` | 精确书号查询 |
| `idx_files_size_hash` | `size, quick_hash, full_hash` | 去重与内容等价短路 |

从数据模型角度看，`book_key` 是一种应用层等效键：它并不强制唯一性约束，因此同一 `book_key` 可能出现多条记录，真实取舍由查询的 `ORDER BY size DESC, mtime DESC LIMIT 1` 决定。这一点在排查“同名不同后缀”问题时非常关键。

```mermaid
erDiagram
    FILES {
        text path PK
        text name
        text stem
        text stem_norm
        text ext
        int ext_priority
        text book_key
        int size
        real mtime
        text quick_hash
        text full_hash
    }
```

**图示来源**
- [library_index.py:59-91](file://library_index.py#L59-L91)

**本节来源**
- [library_index.py:59-91](file://library_index.py#L59-L91)

## 常见问题排查

### 为什么新增文件却查不到？

可按以下顺序检查：

1. 文件路径是否通过了 `is_valid_index_target` 的四道门。例如文件名恰好是 `_file_index.sqlite3`，或被放在 `$Recycle.Bin`、`Windows`、`Program Files` 等跳过目录中。
2. 是否调用了索引生成流程。仅写入文件而不调用 `generate_file_index`，自然不会出现在索引中。
3. 扩展名是否被包含在 `allowed_extensions` 中。若调用方显式传了受限扩展元组，不在其中的文件格式会被跳过。
4. 递归标志是否为 `True`。子目录只在 `recursive` 为真时才继续下沉。
5. 权限错误是否被吞掉。`fast_walk` 捕获 `PermissionError` 与 `OSError` 后会静默跳过，不会向上抛出。
6. 数据库是否为空。`load_index_records` 会提前检测数据库不存在或大小为 0，并返回空列表。

### 为什么同名不同后缀会有两条记录？

因为主键是 `path` 而非 `book_key`。`book_key` 由标题与扩展名共同组成，所以 `《某书》.epub` 与 `《某书》.pdf` 的 `book_key` 不同，会各自保留一条记录。当使用 `query_best_exact_book_match` 精确查找时，两者不会互相覆盖；使用 `query_best_prefix_match` 时，扩展名优先级 `ext_priority ASC` 决定哪一个最先胜出。若希望按书名强制去重，需要在应用层选择合适的主键语义或添加唯一约束。

### 为什么哈希查询比预期慢？

- 数据库为空或缺失时，所有加载函数会先做路径存在性检查，返回空而不是崩溃。
- `ensure_hashes_for_paths` 只在缺失时计算哈希；如果文件刚更新，`UPDATE` 分支会把哈希重置为 `None`，下次需要时会重新计算。
- 完整哈希需要遍历整个文件，大电子书不应在每次操作中都无条件计算。
- 快速哈希会读头部和尾部两段；若文件远大于块大小，仍需额外定位偏移，但总体优于全量哈希。

### 为什么修改文件后查询仍返回旧内容或哈希？

`generate_file_index` 只对 `mtime` 或 `size` 变化执行更新，并在更新时对哈希置空。如果外部程序直接改写数据库而未改变磁盘时间戳，则可能错过增量检测。更稳妥的方式是重新运行完整索引，或通过接口触发热计算。

**本节来源**
- [library_index.py:46-57](file://library_index.py#L46-L57)
- [library_index.py:121-220](file://library_index.py#L121-L220)
- [library_index.py:253-285](file://library_index.py#L253-L285)
- [library_index.py:331-398](file://library_index.py#L331-L398)

## 性能考量与扩展建议

### 哈希短路的三级判定

`files_share_content` 采用“大小 → 快速哈希 → 完整哈希”三段策略：

1. 若任一文件不存在，直接返回 `False`；
2. 文件体积不等，直接视为不同内容；
3. 快速哈希不等，直接视为不同内容；
4. 只有前三步都通过才进行全量哈希比较。

这种结构把最常见的差异放在最小代价的判断位，从而显著减少大文件的全盘读取次数。

### 索引列顺序与查询成本

- 前缀查询依赖 `stem_norm`；若实际改为非前缀的 `=` 匹配，应评估是否需要单独的 `stem` 索引。
- 扩展名过滤使用 `IN (...)`，命中 `ext` 列。虽然 `idx_files_stem_lookup` 不包含 `ext`，多数场景仍可借助 `stem_norm` 快速缩小范围后再过滤。
- 精确书号查询命中 `idx_files_book_key`，适合大量同名多格式书库。
- 去重比较命中 `idx_files_size_hash`，列顺序与代码短路顺序保持一致。

### 扩展新格式的建议

| 改动点 | 建议做法 |
| --- | --- |
| 新增支持格式 | 将后缀追加到 `SUPPORTED_EBOOK_EXTENSIONS` |
| 调整优先顺序 | 调整元组顺序即可改变 `ext_priority` |
| 调整跳过目录 | 向 `SKIP_DIRS` 集合追加目录名 |
| 调整快速哈希粒度 | 调整 `QUICK_HASH_CHUNK_SIZE` 或在调用处传入自定义块大小 |
| 新增字段 | 修改表 DDL、`_record_from_row`、`INSERT`、`UPDATE`、查询列清单及迁移策略 |

### 注意事项

- 不可变 dataclass 提升了数据安全，但字段变更后必须保持 `insert/update/select` 三者列序一致。
- 不要假设 `book_key` 天然唯一；它只表达“按标题加扩展名精确查找”的应用语义。
- 索引本身不能防止脏数据；外部直连修改 SQLite 时要同步维护所有相关列。
- 扫描阶段忽略权限异常是实用设计，但若大量文件被跳过，应在上层日志或统计中暴露扫描范围信息。

**本节来源**
- [library_index.py:20-24](file://library_index.py#L20-L24)
- [library_index.py:347-398](file://library_index.py#L347-L398)