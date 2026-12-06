# 增量索引算法与查询 API（generate_file_index / load_index_records / query_best_*）

<cite>
**本文档引用的文件**
- [library_index.py](file://library_index.py)
- [collect_local_ebooks.py](file://collect_local_ebooks.py)
- [find_duplicated_files.py](file://find_duplicated_files.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能注意事项](#性能注意事项)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言
本文件面向 Ebook Toolbox Plus 的电子书索引子系统，核心目标是解释 `library_index.py` 中三类能力的实现机理：增量索引构建、索引记录加载，以及两类查询入口。文档以函数级粒度给出“概念流程 + 代码依据”，帮助读者理解行为细节、参数约定、返回语义与边界条件。

## 项目结构
索引逻辑集中在单一模块 `library_index.py`，由外部工作流脚本按需导入调用：

- `library_index.py`：提供 `IndexedFileRecord` 数据模型、索引数据库创建/建索引、`generate_file_index`、`load_index_records`、`query_best_prefix_match`、`query_best_exact_book_match`、快速/全量哈希计算及相关工具。
- `collect_local_ebooks.py`：演示 `generate_file_index`、`load_index_records`、`query_best_prefix_match` 的端到端使用，包括增量更新、索引重建与匹配失败的回退。
- `find_duplicated_files.py`：在重复文件检测流程中先建索引再全量加载，展示典型工作组合。

```mermaid
graph TB
    A["外部工作流<br/>collect_local_ebooks.py"] --> B["索引API层<br/>library_index.py"]
    C["重复文件检查流程<br/>find_duplicated_files.py"] --> B
    B --> D["SQLite 索引库<br/>_file_index.sqlite3"]
    E["磁盘扫描"] --> B
```

**图示来源**
- [library_index.py:114-209](file://library_index.py#L114-L209)
- [library_index.py:250-334](file://library_index.py#L250-L334)
- [collect_local_ebooks.py:1-90](file://collect_local_ebooks.py#L1-L90)
- [find_duplicated_files.py:22-50](file://find_duplicated_files.py#L22-L50)

**小节来源**
- [library_index.py:1-398](file://library_index.py#L1-L398)
- [collect_local_ebooks.py:1-90](file://collect_local_ebooks.py#L1-L90)
- [find_duplicated_files.py:22-50](file://find_duplicated_files.py#L22-L50)

## 核心组件
- `IndexedFileRecord`：只读数据类，封装一行索引记录的字段，如 `path`、`name`、`stem`、`stem_norm`、`ext`、`ext_priority`、`book_key`、`size`、`mtime`，以及可选的 `quick_hash`、`full_hash`。
- `normalize_text` / `normalize_extension` / `build_book_key`：归一化文本、扩展名并构造“标题|扩展”复合键，用于前缀匹配与精确匹配。
- `ensure_index_schema`：保证 `files` 表及三个辅助索引存在，是各查询函数的兜底保护。
- `generate_file_index`：增量索引构建主入口。
- `load_index_records`：按扩展过滤器导出全部索引记录。
- `query_best_prefix_match` / `query_best_exact_book_match`：两条查询路径，分别基于书名前缀和精确书键查找最佳候选。
- `calculate_quick_hash` / `calculate_full_hash` / `ensure_hashes_for_paths` / `files_share_content`：哈希工具链，供去重等上层能力使用（本节聚焦索引/查询）。

**小节来源**
- [library_index.py:18-113](file://library_index.py#L18-L113)

## 架构总览
索引子系统采用“单表 SQLite + Python 扫描对比”的轻量方案：构建阶段通过 `existing_files` 快照与磁盘扫描差量生成 `to_delete` / `to_insert` / `to_update` 三组变更集；查询阶段通过 `stem_norm` LIKE 或 `book_key` 相等过滤后按优先级排序取最优值。

```mermaid
flowchart TD
    Start(["进入 generate_file_index"]) --> ReadDB["读取现有 files 快照<br/>existing_files[path]=(mtime,size)"]
    ReadDB --> PickRoots{"folders_to_update 是否提供?"}
    PickRoots -->|否| AllRoot["candidate_roots = [root]"]
    PickRoots -->|是| FolderRoots["candidate_roots = [root/folder...]"]
    AllRoot --> Scan["fast_walk 递归扫描<br/>剪枝 SKIP_DIRS 与 $ 前缀<br/>裁剪 allowed_exts_lower"]
    FolderRoots --> Scan
    Scan --> Classify{"path 是否已存在于 existing_files?"}
    Classify -->|是且(mtime/size变化)| ToUpdate["入 to_update<br/>name,...,mtime,path_str"]
    Classify -->|是但未变| Ignore["忽略"]
    Classify -->|否| ToInsert["入 to_insert<br/>9列 INSERT"]
    Scan --> Delete["to_delete = existing_files - scanned_paths"]
    ToInsert --> Exec["批量执行 DELETE/INSERT/UPDATE"]
    ToUpdate --> Exec
    Delete --> Exec
    Exec --> Commit["conn.commit()"]
    Commit --> ReturnIndex["返回 index_db_path"]
```

**图示来源**
- [library_index.py:114-209](file://library_index.py#L114-L209)

**小节来源**
- [library_index.py:114-209](file://library_index.py#L114-L209)

## 详细组件分析

### 1. `generate_file_index(root_dir, folders_to_update=None, allowed_extensions=SUPPORTED_EBOOK_EXTENSIONS, recursive=True)`
该函数完成“读取快照 → 扫描差异 → 删除丢失 → 批量写回”的完整增量同步流程，最终返回生成的索引数据库路径。

- Step 1：提取现有快照
  - 初始化空的 `existing_files` 字典。
  - 当 `folders_to_update` 非空时，遍历传入子目录列表，把每个元素与 `root_path` 拼接后进行 `resolve()` 转绝对路径作为 `folder_prefix`；执行 `SELECT path, mtime, size FROM files WHERE path = ? OR path LIKE ?`，参数为 `(folder_prefix, folder_prefix + "\\%")`。
  - 关键点：LIKE `\%` 只在 `path` 包含目录分隔符 `\` 时才成立，因此根目录本身无法被该模式匹配到；必须同时提供显式的 `path = ?` 条件来覆盖根目录自身。Linux/macOS 上通常用 `/`，而当前实现固定拼接 `\\`，跨平台需注意该细节（见第 8 节）。
  - 若未指定更新范围，则无条件 `SELECT path, mtime, size FROM files` 拉全量快照。

- Step 2：fast_walk 递归扫描
  - `candidate_roots` 默认 `[root_path]`；当 `folders_to_update` 提供时为对应的子目录集合。
  - 仅当 `root.exists()` 时才真正发起扫描，避免不存在目录产生无意义错误。
  - 内部闭包 `fast_walk(current_dir)`：
    - 使用 `os.scandir` 逐条枚举条目。
    - 如果是目录：跳过 `entry.name in SKIP_DIRS` 或 `entry.name.startswith("$")` 的情况；仅在 `recursive=True` 时才深入下一层，否则实现“单层目录”扫描语义。
    - 如果是文件：将文件名小写后做后缀裁剪——若 `allowed_exts_lower` 非空且不以允许的后缀结尾则跳过；随后跳过 `_file_index.sqlite3` 自身，以免递归索引文件导致重复索引。
    - 统计 `scanned_paths`；读取 `stat()` 得到 `mtime` 与 `size`。
    - 比较策略：若 `path_str` 已在 `existing_files` 中且 `old_mtime != mtime or old_size != size`，认为该文件内容可能改变，归入 `to_update`；否则视为不变，不再写入。
    - 若不在 `existing_files` 中，归入 `to_insert`。
    - `to_update` 元组顺序严格对应 SQL 中的 `name, stem, stem_norm, ext, ext_priority, book_key, size, mtime, path`，尾部为 `path`；`to_insert` 按 `path, name, stem, stem_norm, ext, ext_priority, book_key, size, mtime` 九列顺序拼装。
  - 异常处理：每层 `fast_walk` 的捕获 `(PermissionError, OSError)` 后直接跳过；这保证了单个无权目录或不可访问节点不会中断整轮扫描，是一种“可用优先”的设计权衡，代价是权限缺失的文件会静默地不进入索引。

- Step 3：删除
  - `to_delete = [(p,) for p in existing_files if p not in scanned_paths]`，即用“快照 − 扫描”得出需要清理的记录，统一使用 `DELETE FROM files WHERE path = ?`。

- Step 4：批量执行并提交
  - 分别对 `to_delete`、`to_insert`、`to_update` 使用 `executemany` 执行。
  - `UPDATE` 语句中除覆盖业务列外，会把 `quick_hash=NULL` 和 `full_hash=NULL` 清空，因为重新构建索引后哈希失效，需在上层按需重建。
  - 最后 `conn.commit()`，确保三组操作原子性提交，再返回 `index_db_path`。

- 额外语义
  - 路径解析：`root_path = Path(root_dir)` 可接受字符串或 `Path`；后续 `root_path / folder` 拼接后再 `resolve()` 绝对化，从而支持根目录与更新子目录跨盘符（例如 `C:\Library` 下更新 `D:\Temp\Sub` 形式的子路径语义在真实环境中仍会被当作相对 root 的子段处理，但代码实际是 `Path.resolve()` 后直接拼接，需要注意传参必须是 root 下的相对片段）。
  - `recursive=False` 使 `fast_walk` 只在顶层目录扫描，不做递归，适合只想索引某一层文件的场景。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Index as "generate_file_index"
    participant Conn as "SQLite 连接"
    participant Disk as "文件系统"
    Caller->>Index: 传入 root_dir, folders_to_update, allowed_extensions, recursive
    Index->>Conn: ensure_index_schema(conn)
    alt folders_to_update 非空
        Index->>Conn: SELECT path,mtime,size WHERE path=? OR path LIKE ?
    else 全量
        Index->>Conn: SELECT path,mtime,size FROM files
    end
    Index->>Disk: fast_walk(candidate_roots)
    Disk-->>Index: 文件 mtime/size/大小
    Index->>Index: 生成 to_insert / to_update / scanned_paths
    Index->>Index: to_delete = existing_files - scanned_paths
    Index->>Conn: executemany(DELETE)
    Index->>Conn: executemany(INSERT 9列)
    Index->>Conn: executemany(UPDATE 9列+清哈希)
    Index->>Conn: commit()
    Index-->>Caller: 返回 index_db_path
```

**图示来源**
- [library_index.py:114-209](file://library_index.py#L114-L209)

**小节来源**
- [library_index.py:114-209](file://library_index.py#L114-L209)

### 2. `load_index_records(root_dir, allowed_extensions=None) -> list[IndexedFileRecord]`
- 空库快速返回：若索引数据库不存在或其文件大小为 0，直接返回 `[]`，避免无效连接开销。
- 动态占位符：当 `allowed_extensions` 非空时，使用 `",".join("?" for _ in allowed_extensions)` 拼接占位符形成 `WHERE ext IN (?,?)`，并把 `allowed_extensions` 原样作为参数元组。这种写法对数量可变的支持很简洁，但要求调用方确保扩展列表不含单引号等特殊字符。
- 稳定顺序：始终追加 `ORDER BY path`，使返回值顺序确定，便于上层进行确定性比较与断言。
- 行映射：通过 `_record_from_row(row)` 转换为 `IndexedFileRecord`，注意 `ext_priority` 强制转为 `int`、`size` 转为 `int`、`mtime` 转为 `float`。

```mermaid
flowchart TD
    Start(["load_index_records"]) --> Exists{"索引库存在且非空?"}
    Exists -->|否| EmptyReturn["返回 []"]
    Exists -->|是| BuildQuery["构造 SELECT FROM files"]
    BuildQuery --> HasExt{"allowed_extensions 非空?"}
    HasExt -->|是| AddIn["追加 WHERE ext IN (?,?...) 并准备参数"]
    HasExt -->|否| Sort["追加 ORDER BY path"]
    AddIn --> Sort
    Sort --> Fetch["execute + fetchall"]
    Fetch --> Map["逐行转换为 IndexedFileRecord"]
    Map --> End(["返回记录列表"])
    EmptyReturn --> End
```

**图示来源**
- [library_index.py:242-271](file://library_index.py#L242-L271)

**小节来源**
- [library_index.py:242-271](file://library_index.py#L242-L271)

### 3. `query_best_prefix_match(root_dir, title, allowed_extensions) -> Path | None`
- 前置判断：若索引库不存在或为空，直接返回 `None`。
- 归一化与空值短路：`title_norm = normalize_text(title)`；如果归一化结果为空（例如输入仅含标点），直接返回 `None`，避免生成 `LIKE '' %` 这类低效/误匹配。
- SQL 构造：`WHERE stem_norm LIKE ?`，参数为 `f"{title_norm}%"`；当 `allowed_extensions` 非空时追加 `AND ext IN (?,?)`，把参数列表合并。
- 排序策略：`ORDER BY ext_priority ASC, size DESC, mtime DESC LIMIT 1`，含义为“优先高优先级扩展 → 更大的文件 → 更晚修改的版本”。这意味着在同前缀下，系统倾向于返回扩展优先级更高、体积更大、最近编辑过的文件。
- 返回值：若命中返回 `Path(row[0])`，否则返回 `None`。
- 兜底建表：查询前执行 `ensure_index_schema(conn)`，避免独立调用该函数时因缺少 `files` 表而抛出错误。

**小节来源**
- [library_index.py:276-302](file://library_index.py#L276-L302)
- [library_index.py:18-113](file://library_index.py#L18-L113)

### 4. `query_best_exact_book_match(root_dir, title, extension) -> Path | None`
- 前置判断同样为空库快速返回 `None`。
- 精确匹配键：使用 `build_book_key(title, extension)`，其值为 `normalize_text(title)` 与 `normalize_extension(extension)` 的组合。SQL 用 `WHERE book_key = ?` 精确过滤。
- 排序策略：`ORDER BY size DESC, mtime DESC LIMIT 1`。这里**不参与 ext 排序的原因是** `book_key` 已通过 `extension` 精确定位了扩展名，进一步按扩展分组没有区分度，因此仅需在相同书键下选择较大、较新的一个即可。
- 返回值同样是 `Path | None`，并在查询前使用 `ensure_index_schema(conn)` 兜底。

**小节来源**
- [library_index.py:305-334](file://library_index.py#L305-L334)
- [library_index.py:44-60](file://library_index.py#L44-L60)

### 5. 真实调用示例（来自仓库内真实用法）
- 工作流首先生成索引、然后全量加载，或在搜索前先判断是否需要重建索引并做回退匹配。
- 推荐的最小调用骨架如下（仅描述步骤，避免粘贴代码）：
  1. 导入 `SUPPORTED_EBOOK_EXTENSIONS`、`generate_file_index`、`load_index_records`、`query_best_prefix_match`。
  2. 调用 `generate_file_index(search_path, allowed_extensions=SUPPORTED_EBOOK_EXTENSIONS)`，接收返回的 `index_db_path`。
  3. 调用 `load_index_records(search_dir, SUPPORTED_EBOOK_EXTENSIONS)`，断言返回的是 `list` 且每个元素的 `type(record.path) is Path`、`record.ext` 属于允许的扩展集合。
  4. 调用 `query_best_prefix_match(search_path, normalized_title, SUPPORTED_EBOOK_EXTENSIONS)`，断言返回类型为 `Path | None`。
  5. 如需精确匹配，调用 `query_best_exact_book_match(search_path, title, ".epub")` 并断言返回 `Path | None`。

**小节来源**
- [collect_local_ebooks.py:1-90](file://collect_local_ebooks.py#L1-L90)
- [find_duplicated_files.py:22-50](file://find_duplicated_files.py#L22-L50)

### 6. 数据结构与复杂度要点
- 时间成本集中在 `fast_walk` 的磁盘枚举与 `stat` 调用；SQLite 侧均为批量 `executemany`，总体开销与变更集规模线性相关。
- 空间成本主要来自 `existing_files` 快照、`scanned_paths` 集合以及 `to_insert` / `to_update` / `to_delete` 三组变更队列。
- 索引键建议保持短小而稳定，`book_key` 和 `stem_norm` 上均有相应索引或排序依赖。

[本节为通用讨论，无需列出具体文件来源]

## 依赖关系分析
- `generate_file_index` 依赖：
  - `get_index_db_path`：定位索引库位置。
  - `ensure_index_schema`：保证表与索引结构。
  - `normalize_text` / `build_book_key` / `EXTENSION_PRIORITY` / `SUPPORTED_EBOOK_EXTENSIONS` / `SKIP_DIRS`：构建索引列与裁剪规则。
- `load_index_records` 依赖：
  - `get_index_db_path`、`ensure_index_schema`、`_record_from_row`。
- 查询函数依赖：
  - `get_index_db_path`、`ensure_index_schema`、`normalize_text`、`build_book_key`。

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
    class LibraryIndex {
        +generate_file_index(root_dir, folders_to_update, allowed_extensions, recursive) Path
        +load_index_records(root_dir, allowed_extensions) list~IndexedFileRecord~
        +query_best_prefix_match(root_dir, title, allowed_extensions) Path
        +query_best_exact_book_match(root_dir, title, extension) Path
    }
    LibraryIndex --> IndexedFileRecord : "产出"
```

**图示来源**
- [library_index.py:18-60](file://library_index.py#L18-L60)
- [library_index.py:114-334](file://library_index.py#L114-L334)

## 性能注意事项
- `load_index_records` 在不带过滤器时会 `SELECT * FROM files` 并返回全部记录，在大数据集上会导致内存与序列化开销放大。建议在可能时始终携带 `allowed_extensions` 缩小结果集。
- `query_best_prefix_match` 的 LIKE 前缀查询可以借助 `idx_files_stem_lookup` 减少扫描面；但仍应避免过于短的前缀以减少匹配集合。
- `generate_file_index` 的 `executemany` 批量写能显著降低单次提交开销；但在超大规模增量情况下仍应考虑分批落库或关闭事务内的自动提交频率优化。
- `fast_walk` 的 `skip_dirs` 与 `$` 前缀剪枝能有效降低无关 I/O。

[本节为通用讨论，无需列出具体文件来源]

## 故障排查指南
- `folders_to_update` 传错路径导致全库重建
  - 现象：日志显示更新了“所有目录”，或者大量 UPDATE 发生。
  - 原因：`folder_prefix` 基于 `root_path / folder` 拼接后再 `resolve()`；若传入的不是根目录下有效片段，`path = ? OR path LIKE ?` 将无法命中，因而回退到其他逻辑或直接清空待更新范围。修复方式：保证传入值为相对于 `root_dir` 的子目录名称或路径片段，而非绝对路径。
- Linux/macOS 上 `LIKE '\\%'` 的分隔符差异
  - 当前实现在 Windows 风格的路径上通过 `folder_prefix + "\\\\"` 附加 LIKE 前缀模式；在非 Windows 系统中路径分隔符通常是 `/`，可能导致该 LIKE 匹配不到任何记录，表现为增量扫描退化为全量行为。建议在跨平台环境传入明确的全量刷新，或根据 `os.sep` 动态拼接分隔符。
- 索引过慢排查
  - 最稳妥的起点是删除已有的 `_file_index.sqlite3` 后重新生成一次完整索引，排除中间态脏数据。
  - 同时确认 `recursive=True` 是否为预期；对于大目录，必要时切换到单层扫描或缩小 `allowed_extensions` 范围。
- 查询找不到结果
  - 若 `title` 经 `normalize_text` 后为空，`query_best_prefix_match` 会直接返回 `None`；此时应检查输入清洗逻辑是否正确保留了汉字/字母数字。
  - 若精确匹配失败，核对传入的 `extension` 是否已规范化（例如传入 `.EPUB` 会被转换为 `.epub`，最终参与 `book_key` 比较）。
- 权限/IO 异常被吞掉
  - `fast_walk` 中对 `PermissionError`/`OSError` 采用“跳过”策略，这是为了避免个别坏节点拖垮整轮扫描。若在监控日志中发现“看似丢失”的文件，请单独校验目标节点的权限与可读性。

**小节来源**
- [library_index.py:114-209](file://library_index.py#L114-L209)
- [library_index.py:276-334](file://library_index.py#L276-L334)

## 结论
`library_index.py` 以最小依赖实现了可扩展、幂等且容错的电子书索引体系：增量比对保证常见场景下的低成本同步；三条查询路径分别满足前缀模糊匹配、精确书键匹配与全量导出需求；`ensure_index_schema` 在各查询入口的兜底保障了模块可独立复用。针对跨平台与超大库场景，建议在调用侧配合合理的 `allowed_extensions`、谨慎的 `folders_to_update` 拼写，以及在性能瓶颈出现时优先删除旧索引重建。