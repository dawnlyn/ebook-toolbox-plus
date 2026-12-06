# 文件索引与 SQLite 设计（library_index.py）

<cite>
**本文档引用的文件**
- [library_index.py](file://library_index.py)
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
10. [附录](#附录)

## 简介

`library_index.py` 是 Ebook Toolbox Plus 的「本地电子书仓库索引」核心模块。它负责把磁盘上的电子书扫描进一个轻量级 SQLite 数据库 `_file_index.sqlite3`，提供按书名前缀/精确书名、按扩展名过滤的查询能力，并支持快速判重（quick hash → full hash）。

整个模块由三部分构成：

- **配置层**：全局常量（支持的扩展名、跳过目录、hash 分片大小等）。
- **数据模型层**：`IndexedFileRecord` dataclass 以及 SQLite `files` 表结构。
- **算法层**：增量索引生成、文本标准化、hash 计算、文件内容判定。

该模块被同仓库的其他脚本（如 `local_ebooks_workflow.py`、`duplicate_finder_workflow.py` 等）作为索引后端复用。

[本节为概念性介绍，不直接分析具体源码行，故不提供 "Section sources"]

## 项目结构

本模块是一个纯 Python 单文件模块，无子包依赖。其对外暴露的关键符号如下：

| 类别 | 名称 | 类型 | 用途 |
| --- | --- | --- | --- |
| 常量 | `INDEX_DB_FILENAME` | `str` | 索引数据库文件名 `_file_index.sqlite3` |
| 常量 | `SUPPORTED_EBOOK_EXTENSIONS` | `tuple[str, ...]` | 支持的电子书后缀白名单 |
| 常量 | `EXTENSION_PRIORITY` | `dict[str, int]` | 后缀到优先级的映射 |
| 常量 | `SKIP_DIRS` | `set[str]` | 跳过目录白名单 |
| 常量 | `QUICK_HASH_CHUNK_SIZE` | `int` | quick/full hash 的分片字节数 |
| 数据类 | `IndexedFileRecord` | `dataclass(frozen=True)` | 单条索引记录 |
| 工具函数 | `normalize_text` | `function` | 文本标准化 |
| 工具函数 | `normalize_extension` | `function` | 扩展名标准化 |
| 工具函数 | `build_book_key` | `function` | 生成 book_key |
| 路径工具 | `get_index_db_path` | `function` | 解析索引库路径 |
| 判定工具 | `is_valid_index_target` | `function` | 校验某 path 是否可作为索引目标 |
| 建表 | `ensure_index_schema` | `function` | 确保 files 表及三个索引存在 |
| 索引写入 | `generate_file_index` | `function` | 增量重建索引（入口） |
| 结果转换 | `_record_from_row` | `function` | row → IndexedFileRecord |
| 读取入口 | `load_index_records` | `function` | 加载全部索引记录 |
| 前缀匹配 | `query_best_prefix_match` | `function` | stem_norm 前缀匹配 |
| 精确匹配 | `query_best_exact_book_match` | `function` | book_key 精确匹配 |
| Hash 计算 | `calculate_quick_hash` | `function` | 快速 hash（首尾块） |
| Hash 计算 | `calculate_full_hash` | `function` | 完整流式 hash |
| Hash 懒填充 | `ensure_hashes_for_paths` | `function` | 按需计算并回填 hash |
| 判重 | `files_share_content` | `function` | 三层短路比较 |

```mermaid
graph TB
    subgraph "调用方"
        WF["local_ebooks_workflow<br/>duplicat finder 等"]
    end

    subgraph "library_index.py"
        CFG["常量层<br/>INDEX_DB_FILENAME / SUPPORTED_EBOOK_EXTENSIONS<br/>EXTENSION_PRIORITY / SKIP_DIRS / QUICK_HASH_CHUNK_SIZE"]
        MODEL["数据模型层<br/>IndexedFileRecord"]
        SCHEMA["SQLite Schema<br/>ensure_index_schema"]
        INDEX["索引写入<br/>generate_file_index"]
        QUERY["查询入口<br/>load_index_records<br/>query_best_prefix_match<br/>query_best_exact_book_match"]
        HASH["Hash 计算<br/>calculate_quick_hash<br/>calculate_full_hash<br/>ensure_hashes_for_paths"]
        COMPARE["对比判定<br/>files_share_content"]
    end

    subgraph "存储"
        DB["_file_index.sqlite3<br/>files 表 + 3 个索引"]
    end

    WF --> INDEX
    WF --> QUERY
    WF --> HASH
    WF --> COMPARE
    INDEX --> SCHEMA
    QUERY --> SCHEMA
    HASH --> SCHEMA
    SCHEMA --> DB
    INDEX --> DB
```

**图表来源**
- [library_index.py:1-398](file://library_index.py#L1-L398)

**Section sources**
- [library_index.py:1-398](file://library_index.py#L1-L398)

## 核心组件

### 全局常量与设计意图

| 常量 | 值/形态 | 设计意图 | 扩展方式 |
| --- | --- | --- | --- |
| `INDEX_DB_FILENAME` | `"_file_index.sqlite3"` | 固定根目录下的隐藏索引库文件名，避免误入扫描范围（见 `is_valid_index_target` 中的同名排除） | 修改后需同步影响所有引用处 |
| `SUPPORTED_EBOOK_EXTENSIONS` | `(".epub", ".pdf", ".txt", ".mobi", ".azw3")` | 定义可被纳入索引的电子书格式顺序 | 新增条目即自动获得更低优先级编号 |
| `EXTENSION_PRIORITY` | `{ext: index for index, ext in enumerate(...)} \|>` | 枚举次序即优先级：`.epub`→0 最高，`.azw3`→4 最低；未识别扩展名回退为 `len(EXTENSION_PRIORITY)` | 无需手动维护，由元组推导自动生成 |
| `SKIP_DIRS` | `{"System Volume Information", "$Recycle.Bin", ...}` | 跨平台系统/回收站/Program Files 等目录跳过，降低无用 IO 与权限错误 | 集合字面量，可直接增删 |
| `QUICK_HASH_CHUNK_SIZE` | `64 * 1024` | hash 分片大小，兼顾速度与小文件的完整性；同时用作 `calculate_full_hash` 默认分片 | 调大提升大文件速度、调小提升小文件精度 |

**Section sources**
- [library_index.py:7-17](file://library_index.py#L7-L17)
- [library_index.py:19-20](file://library_index.py#L19-L20)

### 数据模型 `IndexedFileRecord`

`IndexedFileRecord` 使用 `@dataclass(frozen=True)` 定义，表示数据库中一行的不可变视图。

| 字段 | 类型 | 业务含义 |
| --- | --- | --- |
| `path` | `Path` | 文件绝对路径（主键对应列 `path TEXT`） |
| `name` | `str` | 原始文件名（含扩展名，如 `book.epub`） |
| `stem` | `str` | 去扩展名的名字（如 `book`） |
| `stem_norm` | `str` | 对 `stem` 执行 `normalize_text` 后的标准化结果（中文标点/空格/标点全部移除且 lower） |
| `ext` | `str` | 小写扩展名（如 `.epub`） |
| `ext_priority` | `int` | 来自 `EXTENSION_PRIORITY` 的优先级数字 |
| `book_key` | `str` | `标题|后缀` 形式的组合键（见下节） |
| `size` | `int` | 文件大小（字节），写入时取自 `stat().st_size` |
| `mtime` | `float` | 最近修改时间（`stat().st_mtime`），用于增量判断 |
| `quick_hash` | `str \| None` | blake2b digest，仅取文件头部+尾部各 64KB 后与 file_size 拼接计算 |
| `full_hash` | `str \| None` | blake2b digest，整文件流式读取 |

注意：`path` 在数据库中为 `TEXT PRIMARY KEY`，而 dataclass 中为 `Path` 对象，二者通过 `_record_from_row` 双向转换。

```mermaid
classDiagram
    class IndexedFileRecord {
        +Path path
        +str name
        +str stem
        +str stem_norm
        +str ext
        +int ext_priority
        +str book_key
        +int size
        +float mtime
        +str quick_hash
        +str full_hash
    }
    note for IndexedFileRecord "frozen=True，不可变视图\n由 _record_from_row(row) 构造"
```

**图表来源**
- [library_index.py:19-30](file://library_index.py#L19-L30)

**Section sources**
- [library_index.py:19-30](file://library_index.py#L19-L30)
- [library_index.py:202-215](file://library_index.py#L202-L215)

## 架构总览

下图展示索引从磁盘扫描到持久化、再到查询与判重的端到端流程。

```mermaid
flowchart TD
    Start(["调用 generate_file_index"]) --> GetDB["get_index_db_path(root_dir)<br/>返回 root/_file_index.sqlite3"]
    GetDB --> EnsureSchema["ensure_index_schema(conn)"]
    EnsureSchema --> LoadExisting["读取 existing_files = {path:(mtime,size)}"]
    LoadExisting --> DecideScans{"folders_to_update ?"}
    DecideScans -->|否| ScanAll["扫描整个 root_path"]
    DecideScans -->|是| ScanFolders["仅扫描 folders_to_update 各目录"]
    ScanAll --> Walk["fast_walk 递归 scandir<br/>按 allowed_exts 过滤"]
    ScanFolders --> Walk
    Walk --> Branch{"path_str in existing_files ?"}
    Branch -->|否| ToInsert["to_insert.append(...)"]
    Branch -->|是| CompareMtimeSize{"mtime/size 有变化 ?"}
    CompareMtimeSize -->|否| Skip["跳过"]
    CompareMtimeSize -->|是| ToUpdate["to_update.append(...)"]
    ToInsert --> BatchIO["executemany INSERT / UPDATE"]
    ToUpdate --> BatchIO
    Skip --> BatchIO
    BatchIO --> DeleteStale["to_delete = existing - scanned<br/>DELETE WHERE path = ?"]
    DeleteStale --> Commit["commit()"]
    Commit --> ReturnDb(["返回 index_db_path"])
```

**图表来源**
- [library_index.py:88-237](file://library_index.py#L88-L237)

**Section sources**
- [library_index.py:88-237](file://library_index.py#L88-L237)

## 详细组件分析

### 1. 文本标准化工具

`normalize_text(text)` 的实现逻辑为：先用正则 `re.sub(r"[^\u4e00-\u9fff\w]", "", text or "")` 剔除所有非汉字与非 word 字符（包括英文单词内部的 `-`、空格、`.`、`_`、`%`、`&` 等全部被删除），再调用 `lower()`。这使其适合作为前缀匹配的基准。

`normalize_extension(extension)` 保证返回统一格式：空输入返回 `""`；已带 `.` 则整体 lower；否则补前缀后再 lower（例如 `EPUB` → `.epub`）。

`build_book_key(title, extension)` 输出形如 `标准化标题|标准化扩展名` 的字符串。边界情况：

- `title` 为 `""` 或全为非 word/非汉字字符时，`normalize_text` 返回 `""`，得到 `"|.epub"` 这类形式。
- `extension` 为空时得到 `"title|"`。
- 因此 `book_key` 可用于精确匹配，但对空标题的场景属于「合法但语义弱」的 key。

```mermaid
flowchart TD
    A(["normalize_text(text)"]) --> T1{"text 是否为 None？"}
    T1 -->|是| B("") --> C(["返回 ''"])
    T1 -->|否| D(["re.sub 移除非汉字/非\\w"])
    D --> E([".lower()"])
    E --> F(["返回清洗后的小写字符串"])
```

**图表来源**
- [library_index.py:32-52](file://library_index.py#L32-L52)

**Section sources**
- [library_index.py:32-52](file://library_index.py#L32-L52)

### 2. SQLite Schema 与索引场景

`ensure_index_schema` 创建一张 `files` 表（`IF NOT EXISTS`）以及三个辅助索引（均 `IF NOT EXISTS`）。

**tables/files：**

| 列名 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `path` | TEXT | PRIMARY KEY | 文件绝对路径 |
| `name` | TEXT | NOT NULL | 文件名 |
| `stem` | TEXT | NOT NULL | 去扩展名原名 |
| `stem_norm` | TEXT | NOT NULL | 标准化后的 stem |
| `ext` | TEXT | NOT NULL | 小写扩展名 |
| `ext_priority` | INTEGER | NOT NULL | 后缀优先级 |
| `book_key` | TEXT | NOT NULL | 标题\|后缀 组合键 |
| `size` | INTEGER | NOT NULL | 文件大小 |
| `mtime` | REAL | NOT NULL | 修改时间 |
| `quick_hash` | TEXT | — | 快哈希 |
| `full_hash` | TEXT | — | 全哈希 |

**三个索引及其典型查询场景：**

| 索引名 | 定义 | 典型查询场景 |
| --- | --- | --- |
| `idx_files_stem_lookup` | `ON files(stem_norm, ext_priority, size DESC, mtime DESC)` | `query_best_prefix_match` 的 `stem_norm LIKE ?` + `ext IN (?)` 排序 |
| `idx_files_book_key` | `ON files(book_key)` | `query_best_exact_book_match` 的 `WHERE book_key = ?` |
| `idx_files_size_hash` | `ON files(size, quick_hash, full_hash)` | `ensure_hashes_for_paths` 之外的未来判重查询（当前实际用 `path` 定位） |

**Section sources**
- [library_index.py:76-105](file://library_index.py#L76-L105)

### 3. 增量索引算法 `generate_file_index`

该函数是模块的核心写入入口，签名如下：

```
generate_file_index(root_dir, folders_to_update=None, allowed_extensions=SUPPORTED_EBOOK_EXTENSIONS, recursive=True) -> Path
```

**步骤分解：**

1. **解析路径与初始化 schema**：`get_index_db_path` 拼接 `root/_file_index.sqlite3`，随后 `ensure_index_schema` 建表建索引。
2. **提取已有状态**：若传入 `folders_to_update`，对每个 folder 做 `SELECT path, mtime, size FROM files WHERE path = ? OR path LIKE ?`，参数为 `folder_prefix` 与 `folder_prefix + "\\%"`，结果存入 `existing_files[path] = (mtime, size)`；否则扫描整表。这一步形成「mtime+size 快照」，作为后续增量判断依据。
3. **构建候选扫描根**：`candidate_roots` 初始为 `[root_path]`；若指定了 `folders_to_update`，则替换为各 `root_path / folder`。
4. **`fast_walk` 递归扫描**：内部使用 `os.scandir`，对子目录检查 `entry.name not in SKIP_DIRS and not entry.name.startswith("$") and recursive` 决定是否递归；对文件按 `name.lower().endswith(allowed_exts_lower)` 过滤，跳过 `_file_index.sqlite3` 本身。收集到 `scanned_paths`，并通过 `stat()` 获取 `mtime`、`size`。
5. **分支决定 INSERT 或 UPDATE**：若 `path_str in existing_files` 且 mtime/size 任一变化，则追加到 `to_update` 并补全 `(name, stem, stem_norm, ext, ext_priority, book_key, size, mtime, path_str)` 九元组；否则追加到 `to_insert`，补全九元组 `path_str, name, stem, stem_norm, ext, ext_priority, book_key, size, mtime`。**注意两处列顺序不同**：INSERT 以 `path` 开头，UPDATE 以 `path` 结尾。
6. **清理失效项**：`to_delete = [(p,) for p in existing_files if p not in scanned_paths]`，用 `DELETE FROM files WHERE path = ?` 批量删除。
7. **批量写入与提交**：`executemany` 依次处理 delete/insert/update，最后 `conn.commit()`。

**关于 `folders_to_update` 的前缀匹配局限**

当指定某个子目录时，SQL 使用 `LIKE folder_prefix + "\\%"` 进行前缀匹配。由于 `folder_prefix` 是已 resolve 的绝对路径，形如 `/a/b/c`，`LIKE '/a/b/c%'` 可以匹配该目录内的所有子路径。

但**根目录无法被这样匹配**——因为 LIKE 需要 `%` 通配符才能匹配任意后缀，而根目录本身没有 `%`。代码中通过 `path = ? OR path LIKE ?` 双条件兜底，但若只传根路径且不做 LIKE 展开，则仍依赖等值命中；此外 `path_str` 在 Windows 上可能混用反斜杠，`LIKE '\%'` 的转义行为也依赖于数据库驱动实现，这是潜在的兼容注意点。

```mermaid
flowchart TD
    S(["generate_file_index 入口"]) --> L["load existing_files = {path:(mtime,size)}"]
    L --> W["fast_walk 递归扫描"]
    W --> P{"path_str in existing_files?"}
    P -->|否| I["to_insert.append(九元组)"]
    P -->|是| C{"mtime!=old or size!=old?"}
    C -->|是| U["to_update.append(九元组)"]
    C -->|否| X["忽略"]
    I --> B["批量写入"]
    U --> B
    X --> B
    B --> D["to_delete = existing - scanned<br/>DELETE"]
    D --> M["commit()"]
    M --> R(["返回 index_db_path"])
```

**图表来源**
- [library_index.py:88-237](file://library_index.py#L88-L237)

**Section sources**
- [library_index.py:88-237](file://library_index.py#L88-L237)

### 4. 查询入口与 SQL

**`load_index_records(root_dir, allowed_extensions=None)`**

- 若索引库不存在或大小为 0，直接返回 `[]`。
- 基础 SQL 为 `SELECT path, name, stem, stem_norm, ext, ext_priority, book_key, size, mtime, quick_hash, full_hash FROM files`。
- 当 `allowed_extensions` 非空时，动态拼接 `WHERE ext IN (?, ?, ...)` 占位符列表，参数为 `tuple(allowed_extensions)`。
- 末尾追加 `ORDER BY path`，保证稳定顺序。
- 返回值：`[_record_from_row(row) for row in rows]`。

**`query_best_prefix_match(root_dir, title, allowed_extensions=SUPPORTED_EBOOK_EXTENSIONS)`**

- 同样先判空（db 不存在或为空 → `None`；`title` 规范化为空 → `None`）。
- SQL：`SELECT path FROM files WHERE stem_norm LIKE ?`，参数 `[f"{title_norm}%"]`。
- 附加条件 `AND ext IN (...)`（当 `allowed_extensions` 非空）。
- 排序 `ORDER BY ext_priority ASC, size DESC, mtime DESC LIMIT 1`，即用优先级最高、体积最大、最新的那一份。
- 返回值：`Path(row[0])` 或 `None`。

**`query_best_exact_book_match(root_dir, title, extension)`**

- 同样先判空。
- SQL：`SELECT path FROM files WHERE book_key = ? ORDER BY size DESC, mtime DESC LIMIT 1`，参数为 `build_book_key(title, extension)`。
- 返回值：`Path(row[0])` 或 `None`。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Q as "library_index.py 查询函数"
    participant Conn as "sqlite3.Connection"
    participant DB as "files 表"

    Caller->>Q: query_best_prefix_match(root, title)
    Q->>Q: normalize_text(title), 判空
    Q->>Conn: connect(get_index_db_path(root))
    Q->>Conn: ensure_index_schema(conn)
    Q->>DB: SELECT path WHERE stem_norm LIKE ? AND ext IN(?)<br/>ORDER BY ext_priority ASC,size DESC,mtime DESC LIMIT 1
    DB-->>Q: row(path)
    Q-->>Caller: Path(row[0]) 或 None
```

**图表来源**
- [library_index.py:218-310](file://library_index.py#L218-L310)

**Section sources**
- [library_index.py:218-310](file://library_index.py#L218-L310)

### 5. Hash 计算

`calculate_quick_hash(file_path, chunk_size=QUICK_HASH_CHUNK_SIZE)`：

- 读 `stat().st_size` 得到 `file_size`。
- 创建 `hashlib.blake2b(digest_size=16)`，先用 `str(file_size).encode("utf-8")` 做盐（把文件大小也纳入哈希）。
- 顺序更新：头部 64KB → （若 `file_size > chunk_size`，再 seek 到 `max(file_size - chunk_size, 0)` 处读取末尾 64KB）。
- 返回 `hexdigest()`（十六进制字符串）。

`calculate_full_hash(file_path, chunk_size=QUICK_HASH_CHUNK_SIZE)`：

- 相同 blake2b 配置。
- 以 `while chunk := file_handle.read(chunk_size): hasher.update(chunk)` 循环流式更新至文件末尾。

**差异与权衡**：

| 维度 | quick hash | full hash |
| --- | --- | --- |
| 读取量 | 头部 + 尾部 共约 128KB（不含 file_size 编码部分） | 整个文件 |
| 性能 | 极快，适合海量候选集初筛 | 较慢，适合最终确认 |
| 碰撞风险 | 较高（尤其大文件末尾与头部相似时） | 极低（blake2b-128 碰撞概率很小） |
| 写入策略 | 首次缺失即算并写入 | 仅在 `include_full_hash=True` 时计算 |

**`ensure_hashes_for_paths(root_dir, paths, include_full_hash)`** 的懒填充 + COALESCE 策略：

- 遍历 `paths`，逐个 `SELECT quick_hash, full_hash FROM files WHERE path = ?`。
- 若 `quick_hash` 为空，调用 `calculate_quick_hash` 即时补齐。
- 若 `include_full_hash=True` 且 `full_hash` 为空，调用 `calculate_full_hash`。
- 只要数据库中存在该行（`row is not None`），就执行 `UPDATE files SET quick_hash = ?, full_hash = COALESCE(?, full_hash) WHERE path = ?`。
- 关键点：`COALESCE(?, full_hash)` 让「本次不填 full_hash」时保留原有值，从而支持跨次调用的幂等填充。

```mermaid
flowchart TD
    HStart(["ensure_hashes_for_paths"]) --> Prep["path_map = {path.resolve(): None}"]
    Prep --> Loop["for path in path_map"]
    Loop --> Query["SELECT quick_hash, full_hash WHERE path = ?"]
    Query --> HasRow{"找到行？"}
    HasRow -->|否| NeedQ["quick_hash = calculate_quick_hash(path)"]
    HasRow -->|是| HaveQ{"quick_hash 为空？"}
    HaveQ -->|是| NeedQ
    HaveQ -->|否| NeedF{"include_full_hash 且 full_hash 为空？"}
    NeedQ --> NeedF
    NeedF -->|是| CalcFull["full_hash = calculate_full_hash(path)"]
    NeedF -->|否| Upsert{"row 存在？"}
    CalcFull --> Upsert
    Upsert -->|是| Update["UPDATE SET quick_hash=?, full_hash=COALESCE(?, full_hash)"]
    Upsert -->|否| Result
    Update --> Result["result[path]=(quick_hash, full_hash)"]
    Result --> Next{"还有路径？"}
    Next -->|是| Loop
    Next -->|否| Commit["commit()"]
    Commit --> Return(["return result"])
```

**图表来源**
- [library_index.py:312-358](file://library_index.py#L312-L358)

**Section sources**
- [library_index.py:312-358](file://library_index.py#L312-L358)

### 6. 对比判定 `files_share_content`

三层短路流程，逐步收紧判等条件：

1. **存在性校验**：任一文件不存在 → 返回 `False`。
2. **大小比较**：`first.stat().st_size != second.stat().st_size` → `False`（不等则立刻短路）。
3. **quick hash 比较**：分别计算两个文件的 quick hash，不等 → `False`。
4. **full hash 比较**：相等才返回 `True`。

这种设计把最廉价、命中率最高的判断放在前面，避免不必要的完整读取。

```mermaid
flowchart TD
    FStart(["files_share_content(a, b)"]) --> Exists{"a.exists() 且 b.exists() ?"}
    Exists -->|否| FE(False)
    Exists -->|是| Size{"a.size == b.size ?"}
    Size -->|否| FE(False)
    Size -->|是| HQ{"quick_hash(a) == quick_hash(b) ?"}
    HQ -->|否| FE(False)
    HQ -->|是| HF{"full_hash(a) == full_hash(b) ?"}
    HF -->|是| FT(True)
    HF -->|否| FE(False)
```

**图表来源**
- [library_index.py:360-398](file://library_index.py#L360-L398)

**Section sources**
- [library_index.py:360-398](file://library_index.py#L360-L398)

## 依赖关系分析

模块内模块级耦合关系如下：

```mermaid
graph LR
    CONST["常量层<br/>INDEX_DB_FILENAME / EXTENSION_PRIORITY / SKIP_DIRS / QUICK_HASH_CHUNK_SIZE"]
    MODEL["IndexedFileRecord"]
    UTIL["工具函数<br/>normalize_text / normalize_extension / build_book_key<br/>get_index_db_path / is_valid_index_target"]
    SCHEMA["ensure_index_schema"]
    INDEX["generate_file_index"]
    ROW["_record_from_row"]
    LOAD["load_index_records"]
    PREF["query_best_prefix_match"]
    EXACT["query_best_exact_book_match"]
    QHASH["calculate_quick_hash"]
    FHASH["calculate_full_hash"]
    ENSURE["ensure_hashes_for_paths"]
    SHARE["files_share_content"]

    CONST --> MODEL
    CONST --> INDEX
    CONST --> LOAD
    UTIL --> MODEL
    UTIL --> INDEX
    SCHEMA --> LOAD
    SCHEMA --> PREF
    SCHEMA --> EXACT
    MODEL --> LOAD
    MODEL --> ROW
    ROW --> LOAD
    UTIL --> INDEX
    SCHEMA --> INDEX
    UTIL --> QHASH
    UTIL --> FHASH
    QHASH --> ENSURE
    FHASH --> ENSURE
    ENSURE --> SHARE
    QHASH --> SHARE
    FHASH --> SHARE
```

**图表来源**
- [library_index.py:1-398](file://library_index.py#L1-L398)

**Section sources**
- [library_index.py:1-398](file://library_index.py#L1-L398)

## 性能考量

- **索引层避免重复读取**：`generate_file_index` 通过 `existing_files` 快照只在 mtime 或 size 变化时才触发 UPDATE，大幅减少写入。
- **批量操作**：insert/update/delete 全部采用 `executemany`，减少往返次数。
- **分片读取**：hash 计算统一使用 64KB 分片，对小文件保持低开销，对大文件避免一次 mmap。
- **quick hash 短路与 lazy fill**：`ensure_hashes_for_paths` 只在真正缺失时才计算，且 full hash 可完全跳过。
- **查询层利用索引**：`stem_norm LIKE` + `ext IN` + 多列 `ORDER BY` 可命中 `idx_files_stem_lookup`；`book_key` 精确匹配命中 `idx_files_book_key`。
- **潜在瓶颈**：`LIKE '%...'` 前缀查询虽然可用前缀索引，但排序阶段仍需物化结果再取 top-1，数据量大时会有一定压力；`load_index_records` 若无 `allowed_extensions` 会全表扫描并逐条构造 `Path` 对象。

[本节为通用指导，不涉及具体源码行分析，故不提供 "Section sources"]

## 故障排查指南

**问题一：索引损坏导致搜索不到书 / 报 SQLite 语法错**

- 现象：`ensure_index_schema` 抛错，或新建列后旧库缺少列。
- 原因：`CREATE TABLE IF NOT EXISTS` 不会修复既有表的列差异。
- 处理：直接删除根目录下的 `_file_index.sqlite3`，下一次 `generate_file_index` 会从头重建。

**问题二：跳过索引目录导致搜不到书**

- 现象：某些目录的书没有被收录，或增量后消失。
- 原因：`fast_walk` 中对子目录做了 `entry.name not in SKIP_DIRS and not entry.name.startswith("$") and recursive` 过滤，若自定义 `SKIP_DIRS` 扩大了范围，会把真实资源目录一并跳过。另外 `recursive=False` 也会使子目录完全不扫描。
- 处理：核对 `SKIP_DIRS` 和调用方传入的 `recursive` 参数。

**问题三：`folders_to_update` 前缀匹配失败（根目录）**

- 现象：只传根目录时，LIKE 前缀匹配命中不到。
- 原因：LIKE 要求 `%` 通配符，根目录本身无通配符；`path = ? OR path LIKE ?` 虽兜底，但仅对等值命中有效。
- 处理：显式传入根目录并使用 `path = ?` 的等值分支，或在上层展开为包含根的多个候选。

**问题四：quick hash 碰撞导致的误判**

- 现象：`files_share_content` 返回 `True` 但实际内容不同。
- 原因：quick hash 只采样头尾 64KB。
- 处理：该函数最后一层已是 full hash 比较，因此最终不会误判；若发现 false negative，应检查 full hash 路径是否在 `ensure_hashes_for_paths(include_full_hash=True)` 中被填充。

**Section sources**
- [library_index.py:54-74](file://library_index.py#L54-L74)
- [library_index.py:160-237](file://library_index.py#L160-L237)
- [library_index.py:360-398](file://library_index.py#L360-L398)

## 结论

`library_index.py` 以「轻量 SQLite + 增量 mtime/size 快照 + 两级 hash」的组合，实现了一个面向本地电子书仓库的高吞吐索引子系统。其设计亮点在于：

- 通过 `EXTENSION_PRIORITY` 元组自动生成优先级，扩展只需改一处；
- 通过 `normalize_text` / `normalize_extension` 将模糊命名收敛为标准表示；
- 通过 `quick hash → full hash` 的双层短路，在准确性与性能之间取得平衡；
- 通过 COALESCE 的懒填充策略，避免重复 IO。

同时需要注意其对 Windows 路径分隔符、根目录 LIKE 匹配边界、以及 `files` 表结构演进的历史包袱。

[本节为总结性内容，不直接分析具体源码行，故不提供 "Section sources"]

## 附录

### 附A：`files` 表示例（文字表格）

| path (PK) | name | stem | stem_norm | ext | ext_priority | book_key | size | mtime | quick_hash | full_hash |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `/a/b/book.epub` | `book.epub` | `book` | `book` | `.epub` | 0 | `book|.epub` | 12345678 | 1700000000.123 | abc... | def... |
| `/a/b/read.pdf` | `read.pdf` | `read` | `read` | `.pdf` | 1 | `read|.pdf` | 987654 | 1700000001.456 | ghi... | None |

### 附B：SQL 建表语句清单

1. **建表**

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
);
```

2. **索引**

```sql
CREATE INDEX IF NOT EXISTS idx_files_stem_lookup
ON files(stem_norm, ext_priority, size DESC, mtime DESC);

CREATE INDEX IF NOT EXISTS idx_files_book_key
ON files(book_key);

CREATE INDEX IF NOT EXISTS idx_files_size_hash
ON files(size, quick_hash, full_hash);
```

**Section sources**
- [library_index.py:76-105](file://library_index.py#L76-L105)