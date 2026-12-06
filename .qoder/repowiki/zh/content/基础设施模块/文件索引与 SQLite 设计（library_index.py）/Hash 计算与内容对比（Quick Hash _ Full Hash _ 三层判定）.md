# Hash 计算与内容对比（Quick Hash / Full Hash / 三层判定）

<cite>
**本文档引用的文件**
- [library_index.py](file://library_index.py)
- [find_duplicated_files.py](file://find_duplicated_files.py)
- [duplicate_finder_workflow.py](file://duplicate_finder_workflow.py)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能注意事项](#性能注意事项)
8. [常见问题排查](#常见问题排查)
9. [结论](#结论)

## 简介

本模块为电子书库索引提供哈希工具链，并通过 `files_share_content` 实现三重短路的内容对比逻辑：先判断大小，再比较快速摘要，最后才进行完整一致性校验。重复文件检测工作流依赖这一能力，在相同大小的候选组内按「size → quick_hash → full_hash」逐层收敛，最终通过优选策略选出唯一副本。

## 项目结构

相关实现集中在三个文件中：

- `library_index.py` 定义索引记录、数据库结构与哈希工具函数；
- `find_duplicated_files.py` 封装重复文件查找流程，并调用索引层提供的哈希填充能力；
- `duplicate_finder_workflow.py` 提供副本优选、报告生成等独立算法。

```mermaid
graph TB
    subgraph "哈希与索引层"
        LibraryIndex["library_index.py<br/>calculate_quick_hash / calculate_full_hash / ensure_hashes_for_paths / files_share_content"]
        IndexDb["SQLite 索引<br/>_file_index.sqlite3"]
    end

    subgraph "重复检测层"
        DuplicateFinder["find_duplicated_files.py<br/>DuplicateFinder"]
        Workflow["duplicate_finder_workflow.py<br/>select_preferred_file / format_duplicate_report"]
    end

    subgraph "使用方"
        Caller["外部脚本或 Web API"]
    end

    Caller --> DuplicateFinder
    DuplicateFinder --> LibraryIndex
    LibraryIndex --> IndexDb
    DuplicateFinder --> Workflow
```

**图表来源**
- [library_index.py:1-15](file://library_index.py#L1-L15)
- [library_index.py:305-398](file://library_index.py#L305-L398)
- [find_duplicated_files.py:1-40](file://find_duplicated_files.py#L1-L40)
- [duplicate_finder_workflow.py:1-14](file://duplicate_finder_workflow.py#L1-L14)

**章节来源**
- [library_index.py:1-30](file://library_index.py#L1-L30)
- [find_duplicated_files.py:1-40](file://find_duplicated_files.py#L1-L40)
- [duplicate_finder_workflow.py:1-14](file://duplicate_finder_workflow.py#L1-L14)

## 核心组件

| 组件 | 职责 | 关键行为 |
|---|---|---|
| `QUICK_HASH_CHUNK_SIZE` | 快速哈希默认采样窗口 | 值为 64 × 1024 字节 |
| `IndexedFileRecord` | 索引行到对象映射 | 包含 path、size、mtime、quick_hash、full_hash |
| `calculate_quick_hash` | 头部 + 尾部采样 + 文件大小种子 | blake2b 十六进制摘要，digest_size=16 |
| `calculate_full_hash` | 流式全量哈希 | I/O 密集型，适用于最终确认 |
| `ensure_hashes_for_paths` | 懒填充 + COALESCE 更新 | 仅首次缺省时计算，不覆盖已有 full_hash |
| `files_share_content` | 内容等价性三重判定 | size → quick_hash → full_hash |
| `DuplicateFinder._group_by_content` | 同大小分组中的哈希收敛 | 先用 include_full_hash=False，再对疑似组计算 full_hash |
| `select_preferred_file` | 排除 / 包含过滤后按路径长度选优 | 供保留文件决策使用 |

**章节来源**
- [library_index.py:19-29](file://library_index.py#L19-L29)
- [library_index.py:305-398](file://library_index.py#L305-L398)
- [find_duplicated_files.py:41-121](file://find_duplicated_files.py#L41-L121)
- [duplicate_finder_workflow.py:21-53](file://duplicate_finder_workflow.py#L21-L53)

## 架构总览

重复检测的整体数据流如下：

```mermaid
sequenceDiagram
    participant Client as "调用方"
    participant Finder as "DuplicateFinder"
    participant Index as "library_index.ensure_hashes_for_paths"
    participant Database as "SQLite 索引"
    participant FileSystem as "文件系统"

    Client->>Finder: find_duplicates()
    Finder->>Finder: _group_by_content(existing_files)
    Finder->>Index: ensure_hashes_for_paths(paths, include_full_hash=False)
    Index->>Database: 查询 quick_hash / full_hash
    Database-->>Index: 原始行状态
    Index->>FileSystem: calculate_quick_hash(path)
    FileSystem-->>Index: 采样 blake2b 摘要
    Index->>Database: COALESCE 更新 quick_hash
    Index-->>Finder: quick_hash 字典
    Finder->>Finder: 按 quick_hash 聚疑似重复组
    Finder->>Index: ensure_hashes_for_paths(疑似组, include_full_hash=True)
    Index->>Database: 保留已有 full_hash
    Index->>FileSystem: calculate_full_hash(path)
    FileSystem-->>Index: 全量 blake2b 摘要
    Index-->>Finder: (quick_hash, full_hash) 字典
    Finder->>Finder: 筛选 full_hash 相同的真正重复组
    Finder->>Finder: select_preferred_file()
    Finder-->>Client: 去重结果
```

**图表来源**
- [find_duplicated_files.py:62-121](file://find_duplicated_files.py#L62-L121)
- [library_index.py:345-381](file://library_index.py#L345-L381)

## 详细组件分析

### 快速摘要 `calculate_quick_hash`

该函数以固定两次读为主：首先写入文件大小本身，再读取头部 64 KB；若文件大于块尺寸，则定位到尾部 `max(file_size - chunk_size, 0)` 处读取 64 KB，最后输出 16 字节 blake2b 摘要的十六进制字符串。

将 `str(file_size).encode('utf-8')` 作为初始输入有明确的安全意义：即使文件名、扩展名和头部尾部内容偶然一致，只要文件大小不同，哈希值也不会碰撞。这样可以避免把同名但不同大小的内容误判为等价。

head + tail 采样的性能价值体现在：对于百万级大文件，无需逐块扫描全部磁盘数据即可得到足够区分度的指纹。它不是严格的内容 hash，而是一种低 I/O 的粗筛手段。

典型调用形式参见 `_group_by_content` 中第一次哈希阶段，以及 `files_share_content` 的第三层分支。

```mermaid
flowchart TD
    Start(["进入 calculate_quick_hash"]) --> Stat["stat() 获取 file_size"]
    Stat --> Init["初始化 digest_size=16 的 blake2b"]
    Init --> Seed["写入 str(file_size)"]
    Seed --> Head["读入头部 chunk_size 字节"]
    Head --> CheckSize{"file_size > chunk_size ?"}
    CheckSize -->|是| Seek["seek 到 max(file_size - chunk_size, 0)"]
    CheckSize -->|否| TailSkip["跳过尾部采样"]
    Seek --> TailRead["读取尾部 chunk_size 字节"]
    TailRead --> Digest["返回 hexdigest()"]
    TailSkip --> Digest
    Digest --> End(["退出"])
```

**图表来源**
- [library_index.py:305-322](file://library_index.py#L305-L322)

| 维度 | 说明 |
|---|---|
| 输入种子 | 文件大小的 UTF-8 编码字符串 |
| I/O 次数 | 最多固定两次 read；当文件小于块尺寸时只读一次头部 |
| 时间复杂度 | O(1) 额外计算，I/O 受 head+tail 采样限制 |
| 摘要长度 | 16 字节 blake2b |
| 主要用途 | 快速粗筛 |

**章节来源**
- [library_index.py:19-19](file://library_index.py#L19-L19)
- [library_index.py:305-322](file://library_index.py#L305-L322)

### 完整摘要 `calculate_full_hash`

该函数采用迭代读块模式，直到文件末尾完成所有数据的 `hasher.update`，因此适用于需要最终一致性的场景。它的返回值同样是 16 字节 blake2b 摘要的十六进制表示。

需要注意：此函数每次都会从文件起始位置顺序读取全部字节，属于真正的 I/O 密集操作。在重复检测的热点路径中，应只在怀疑存在重复后才被触发。

**章节来源**
- [library_index.py:324-331](file://library_index.py#L324-L331)

### 快速哈希与完整哈希对照

| 对比项 | `calculate_quick_hash` | `calculate_full_hash` |
|---|---|---|
| 数据来源 | 文件大小种子 + 头部 + 尾部 | 全文顺序分块 |
| 大致 I/O 次数 | 固定 2 次读 | N 次读，N 取决于文件大小 |
| 时间复杂度 | 常量级采样 | 与文件大小成线性关系 |
| 稳定性因素 | 会因同一文件的 metadata 或采样窗口变化而变化 | 基于完整字节序列 |
| 碰撞概率 | 理论上极低，但不能证明内容完全等价 | 作为最终一致性判断更可靠 |
| 适用场景 | 同大小候选的快速分组 | 疑似重复组的精确确认 |
| 调用成本 | 低 | 高，应避免热路径频繁调用 |

**章节来源**
- [library_index.py:305-331](file://library_index.py#L305-L331)

### `ensure_hashes_for_paths` 懒填充与 COALESCE 策略

该函数接收根目录、目标路径列表和 `include_full_hash` 标志，返回 `{Path: (quick_hash, full_hash_or_None)}` 映射。其设计要点包括：

1. **键归一化**：初始 `path_map` 对每条路径执行 `resolve()`，因此返回字典的 key 是被归一化的绝对 Path，而不是原始传入值。
2. **缺省时计算 quick_hash**：数据库中不存在 quick_hash 时才调用 `calculate_quick_hash`。
3. **按需计算 full_hash**：只有 `include_full_hash=True` 且缺失时才调用 `calculate_full_hash`。
4. **COALESCE 保护**：当数据库中存在旧行时，更新语句用 `COALESCE(?, full_hash)` 保证已有的完整摘要不会被 NULL 覆盖。
5. **只更新已存在的记录**：如果 path 不在数据库里，quick_hash 会被计算出来但不会写入，函数仍返回空字符串元组 `(quick_hash, full_hash)`。当前返回元素始终是两个字符串或 None 的组合，其中 full_hash 可能为空，调用方应根据语义判断而非单纯依赖字符串判空。
6. **原子提交**：所有更新在一个连接事务中统一 commit。

```mermaid
flowchart TD
    Start(["进入 ensure_hashes_for_paths"]) --> Resolve["对 paths 做 resolve 形成 path_map"]
    Resolve --> Empty{"path_map 为空 ?"}
    Empty -->|是| ReturnEmpty["返回空字典"]
    Empty -->|否| Connect["连接 SQLite 索引"]
    Connect --> Loop{"遍历每个 path"}
    Loop --> Query["查询 quick_hash / full_hash"]
    Query --> QuickMissing{"quick_hash 为空 ?"}
    QuickMissing -->|是| CalcQuick["calculate_quick_hash"]
    QuickMissing -->|否| UseExistingQuick["使用已有值"]
    CalcQuick --> FullCheck{"include_full_hash 且 full_hash 为空 ?"}
    UseExistingQuick --> FullCheck
    FullCheck -->|是| CalcFull["calculate_full_hash"]
    FullCheck -->|否| DecideUpdate{"数据库中是否已有行？"}
    CalcFull --> DecideUpdate
    DecideUpdate -->|是| Coalesce["COALESCE 更新 quick_hash / full_hash"]
    DecideUpdate -->|否| SkipPersist["跳过持久化，仅填充本地结果"]
    Coalesce --> Commit["commit"]
    SkipPersist --> Commit
    Commit --> Next["处理下一个 path"]
    Next --> Loop
    Loop --> Done["返回归一化 Path 到哈希元的映射"]
```

**图表来源**
- [library_index.py:345-381](file://library_index.py#L345-L381)

| 参数 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| root_dir | Path 或 str | 必填 | 索引数据库所在根目录 |
| paths | list[Path] | 必填 | 需要补齐哈希的目标路径 |
| include_full_hash | bool | 必填 | 是否触发全量哈希及更新 full_hash |
| 返回值 | dict[Path, tuple] | — | key 已被 resolve 归一化；值包含 quick_hash 与可选 full_hash |

**章节来源**
- [library_index.py:345-381](file://library_index.py#L345-L381)

### `files_share_content` 三层短路

该函数的目标是回答“两个文件是否具备等价内容”。它遵循以下顺序：

1. 两个文件都不存在时立即返回 False；
2. `stat().st_size` 不等时立即返回 False；
3. 分别计算 quick_hash，不相等时立即返回 False；
4. 最后比较 full_hash 得出最终结果。

任一条件失败都会短路，从而避免不必要的磁盘全量读取。

```mermaid
flowchart TD
    Entry(["files_share_content(first_path, second_path)"]) --> FirstExists{"first_path 存在？"}
    FirstExists -->|否| ReturnFalse["返回 False"]
    FirstExists -->|是| SecondExists{"second_path 存在？"}
    SecondExists -->|否| ReturnFalse
    SecondExists -->|是| SizeCompare{"st_size 相等？"}
    SizeCompare -->|否| ReturnFalse
    SizeCompare -->|是| QuickFirst["calculate_quick_hash(first)"]
    QuickFirst --> QuickSecond["calculate_quick_hash(second)"]
    QuickSecond --> QuickEqual{"快速摘要相同？"}
    QuickEqual -->|否| ReturnFalse
    QuickEqual -->|是| FullFirst["calculate_full_hash(first)"]
    FullFirst --> FullSecond["calculate_full_hash(second)"]
    FullSecond --> Final{"完整摘要相等？"}
    Final -->|是| ReturnTrue["返回 True"]
    Final -->|否| ReturnFalse
```

**图表来源**
- [library_index.py:383-398](file://library_index.py#L383-L398)

典型用法是从业务侧直接传入两个可解析路径，由函数内部完成 Path 构造、存在性检查与哈希对比。

需要注意的性能细节：

- `first.stat()` 会进行一次系统调用；
- `calculate_quick_hash(first)` 内部又会对 first 再次执行 `stat().st_size`；
- 因此对同一个文件连续发生两次 stat 是有成本的。

优化建议是：在调用前缓存 `first.stat()` 和 `second.stat()`，并把大小预传给后续比较分支，从而把重复统计调用降至最少。不过当前实现已经通过 early-exit 避免了大量不必要的哈希计算，整体性能优于无条件的逐块全读。

**章节来源**
- [library_index.py:383-398](file://library_index.py#L383-L398)
- [library_index.py:305-322](file://library_index.py#L305-L322)

### 与重复文件检测模块的对接

`find_duplicated_files.py` 中的 `DuplicateFinder` 承担具体调度：

- `_rebuild_index` 与 `build_file_index` 会重建或加载全局索引；
- `find_duplicates` 根据 `compare_content` 选择按名称与大小分组，或按内容进行哈希收敛；
- `_group_by_name_and_size` 使用 name 和 size 做初步分组；
- `_group_by_content` 先按 size 分组，再对同大小子组调用 `ensure_hashes_for_paths(..., include_full_hash=False)`，按 quick_hash 聚组；只有疑似重复组才会再次调用 `ensure_hashes_for_paths(..., include_full_hash=True)` 获取 full_hash，并据此筛选长度大于 1 的真正重复组；
- `_select_file` 将 `IndexedFileRecord` 转换为 `FileInfoRecord`，并交给 `duplicate_finder_workflow.select_preferred_file`，按 exclude/include 条件过滤后，以最短路径作为首选保留文件。

```mermaid
sequenceDiagram
    participant Finder as "DuplicateFinder"
    participant Index as "ensure_hashes_for_paths"
    participant Grouping as "同大小分组"
    participant Selector as "select_preferred_file"

    Finder->>Grouping: 按 size 分组
    Grouping->>Index: include_full_hash=False
    Index-->>Grouping: quick_hash 映射
    Grouping->>Grouping: 按 quick_hash 聚疑似重复组
    Grouping->>Index: include_full_hash=True
    Index-->>Grouping: (quick_hash, full_hash) 映射
    Grouping->>Grouping: 筛选 true duplicate 组
    Grouping->>Selector: 构建 FileInfoRecord 列表
    Selector-->>Finder: preferred Path
    Finder-->>Finder: 建立 kept_path -> duplicates 映射
```

**图表来源**
- [find_duplicated_files.py:62-121](file://find_duplicated_files.py#L62-L121)
- [find_duplicated_files.py:122-143](file://find_duplicated_files.py#L122-L143)
- [duplicate_finder_workflow.py:21-53](file://duplicate_finder_workflow.py#L21-L53)

**章节来源**
- [find_duplicated_files.py:62-143](file://find_duplicated_files.py#L62-L143)
- [duplicate_finder_workflow.py:21-53](file://duplicate_finder_workflow.py#L21-L53)

## 依赖关系分析

哈希层对外暴露的能力被重复检测层消费，形成稳定的单向依赖：

```mermaid
graph LR
    LibraryIndex["library_index.py"] --> FindDup["find_duplicated_files.py"]
    FindDup --> Workflow["duplicate_finder_workflow.py"]
    FindDup --> IndexDb[("SQLite 索引")]
    LibraryIndex --> IndexDb
```

**图表来源**
- [library_index.py:1-12](file://library_index.py#L1-L12)
- [find_duplicated_files.py:13-23](file://find_duplicated_files.py#L13-L23)

依赖特点：

- `find_duplicated_files.py` 依赖 `library_index.py` 提供的 `IndexedFileRecord`、`ensure_hashes_for_paths`、`generate_file_index`、`get_index_db_path`、`load_index_records`；
- `find_duplicated_files.py` 同时依赖 `duplicate_finder_workflow.py` 中的 `FileInfoRecord`、`format_duplicate_report`、`select_preferred_file`；
- `duplicate_finder_workflow.py` 不反向依赖 `library_index.py`，耦合方向清晰，便于单独复用优选策略与报告格式。

**章节来源**
- [find_duplicated_files.py:1-23](file://find_duplicated_files.py#L1-L23)
- [duplicate_finder_workflow.py:1-14](file://duplicate_finder_workflow.py#L1-L14)

## 性能注意事项

1. **优先利用快速摘要**：同大小候选进入 quick_hash 阶段后，可以快速剔除绝大多数非重复文件。
2. **全量哈希仅在疑似组中执行**：`_group_by_content` 对 include_full_hash=False 的结果再做二次筛选，可减少最昂贵的 I/O。
3. **避免热路径频繁调用**：`calculate_full_hash` 每次都需要顺序读取整个文件，不应用于无关紧要的循环。
4. **缓存 stat 结果**：`files_share_content` 对第一个文件执行了两次 `stat()`，上层可在已知大小场景下预取并传递。
5. **COALESCE 降低回写开销**：已有 full_hash 不会被新计算的 NULL 替换，有助于长期增量维护。
6. **内存压力可控**：两者都基于 Python 文件的迭代式读取，没有一次性把整个文件加载进内存。
7. **索引表结构支持高效查询**：`idx_files_size_hash` 对 size、quick_hash、full_hash 建立复合索引，有利于后续扩展按哈希检索的查询。

[本节为通用性能指导，不直接分析新增代码段]

## 常见问题排查

| 问题 | 原因与建议 |
|---|---|
| `blake2b` 兼容性报错 | 该 API 自 Python 3.6 起可用；较低版本需升级解释器 |
| 跨平台 quick_hash 不一致 | 快速摘要没有把完整路径写入种子，这是有意为之——同名同体积同内容的文件应该被视为可能重复，与 Windows、Linux 的路径分隔符无关 |
| 大文件导致内存膨胀 | 实现使用 `while chunk := file_handle.read(chunk_size)` 和固定大小的 head/tail 读取，不会整文件占用内存 |
| 数据库中没有某条记录的哈希 | `ensure_hashes_for_paths` 会为不在数据库中的 path 计算 quick_hash 但不写入；如需落盘应先由 `generate_file_index` 建立基本索引 |
| 已有 full_hash 被覆盖 | 更新语句使用 `COALESCE(?, full_hash)`，已有完整摘要不会被 NULL 覆盖 |
| 重复检测只看到同名同大小 | 可能是 `compare_content=False`；需要启用哈希收敛才能按内容合并 |
| 首个文件 stat 耗时偏高 | 上层可缓存 `first.stat()`，减少重复系统调用；也可预先收集所需 Path 后批量调用 `ensure_hashes_for_paths` |

**章节来源**
- [library_index.py:305-398](file://library_index.py#L305-L398)
- [find_duplicated_files.py:62-121](file://find_duplicated_files.py#L62-L121)

## 结论

本模块通过「文件大小 → 快速摘要 → 完整摘要」三级判定，在准确性和效率之间取得平衡：快速摘要负责百万级文件的高效粗筛，完整摘要负责最终一致性确认，`ensure_hashes_for_paths` 则通过懒填充与 COALESCE 策略降低不必要 I/O 并保护已有元数据。`files_share_content` 适合单次双文件比对，而 `find_duplicated_files` 将其接入批量分组流程，最终交由 `select_preferred_file` 输出稳定、可追溯的去重结果。

[本节为总结，不直接分析新增代码段]