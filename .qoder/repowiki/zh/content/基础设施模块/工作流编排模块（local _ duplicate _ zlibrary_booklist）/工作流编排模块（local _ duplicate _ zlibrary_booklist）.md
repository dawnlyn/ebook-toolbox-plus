# 工作流编排模块（local / duplicate / zlibrary_booklist）

<cite>
**本文档引用的文件**
- [local_ebooks_workflow.py](file://local_ebooks_workflow.py)
- [duplicate_finder_workflow.py](file://duplicate_finder_workflow.py)
- [zlibrary_booklist_workflow.py](file://zlibrary_booklist_workflow.py)
- [library_index.py](file://library_index.py)
- [remove_duplicates_on_report.py](file://remove_duplicates_on_report.py)
- [tests/test_local_ebooks_workflow.py](file://tests/test_local_ebooks_workflow.py)
- [tests/test_duplicate_finder_workflow.py](file://tests/test_duplicate_finder_workflow.py)
- [tests/test_zlibrary_booklist_workflow.py](file://tests/test_zlibrary_booklist_workflow.py)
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

## 项目结构
三份 workflow 脚本位于仓库根目录，彼此不互相 import，而是通过各自的公共函数被上层业务脚本调用。`library_index.py` 提供 `normalize_text`、`build_book_key` 等文本规范化能力供 local 与 zlibrary 两条链路复用。`remove_duplicates_on_report.py` 通过 import `parse_checked_paths_from_report` 消费 `duplicate_finder_workflow` 的报告输出。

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
    RDOR --> DFW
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
本节逐一梳理三份 workflow 暴露的公共接口及其语义。

### local_ebooks_workflow.py
- 常量 `SINGLE_BOOK_DIRNAME = "单本好书"`：当清单仅含一本或零本书时，统一落入该子目录，避免每个书单都创建一个同名文件夹。
- `resolve_output_dir(...)`：三段式决策返回 `Path`——若 `len(book_names) <= 1` 则返回 `base_output_dir / "单本好书"`；否则若 `from_clipboard` 为真且未传 `clipboard_dir_name` 则抛出 `ValueError("剪贴板模式缺少目录名")`，否则返回列表所在目录下的 `list_path.stem` 子目录。
- `extract_previously_copied_books(result_content)`：定位固定小节头 `已找到并复制的文件：`，截取其后首个双换行块，逐行以 `- 《书名》` 形式解析出已复制书名集合；无该小节则返回空集合。
- `extract_existing_copied_section(result_content)`：同样定位小节头，返回该区块原文（strip 后）供增量拼接；无小节则返回空串。
- `classify_list_file(file_path, processed_files, existing_dirs) -> "processed" | "existing_dir" | "pending"`：按精确字符串命中判 `processed`，按 `stem.lower()` 命中判 `existing_dir`，否则为 `pending`。

**章节来源**
- [local_ebooks_workflow.py:1-58](file://local_ebooks_workflow.py#L1-L58)
- [tests/test_local_ebooks_workflow.py:1-200](file://tests/test_local_ebooks_workflow.py#L1-L200)

### duplicate_finder_workflow.py
- `FileInfoRecord(path, size, name)`：基于 dataclass 的轻量记录，承载候选文件的绝对路径、大小与原始名，是后续过滤与选择的载体。
- `generate_index_name(path)`：把 Windows 非法字符 `<>:\"/\|?*` 全替换为下划线；替换后仍超过 100 字符则退化为 MD5 hexdigest。
- `select_preferred_file(files, include_path=None, exclude_path=None, shortest_path=True) -> Path`：先拷贝副本做过滤——`exclude_path` 支持单值或列表，任意匹配则剔除；随后 `include_path` 同理作为保留条件；最终对剩余路径按长度取 min/max。
- `format_duplicate_report(root_dir, duplicates, generated_at=None) -> str`：以 `# 重复文件报告` 开头，写入搜索目录与生成时间戳；对每个 kept 文件输出 `- [ ] path`，其下每个副本输出 `- [x] path`，组间以空行加 `---` 分隔，末尾补一个换行。
- `parse_checked_paths_from_report(report_content) -> list[str]`：读取 `- [x] ` 前缀的行，截去该前缀后返回勾选路径列表，供清理脚本消费。

**章节来源**
- [duplicate_finder_workflow.py:1-89](file://duplicate_finder_workflow.py#L1-L89)
- [tests/test_duplicate_finder_workflow.py:1-90](file://tests/test_duplicate_finder_workflow.py#L1-L90)

### zlibrary_booklist_workflow.py
- `safe_filename(filename) -> str`：替换非法字符为下划线；UTF-8 编码后超过 240 字节则截断为前 200 字符 + `...` + 末尾 10 字节。
- `build_target_file_path(save_dir, file_stem, extension) -> Path`：规范化扩展名（缺失 `.` 则补齐），再拼接到目标目录。
- `parse_booklist_html(page_content, base_url="https://1lib.sk") -> (booklist_title, books)`：用 lxml 解析 `/html/head/title/text()` 得到书单标题，默认 `"未命名书单"`；遍历 `//z-bookcard`，用 `_get_text` 容错抓取 title/author，读取 `id`/`language`/`year`/`extension`，并计算 `download_url = base_url + element.get("download", "")`；缺少 title、author 或 book_id 的卡片直接跳过。
- `find_local_library_match(book, local_files_index) -> Path | None`：三级命中策略——先按 `(title, normalized_extension)` 精确键查找；再按 `(safe_filename(title), normalized_extension)` 回退；最后遍历 `__records__` 中同扩展名且 `stem_norm` 以标准化 title 前缀开头的记录，按 `(size, mtime)` 双关键字取最大者作为最佳匹配。
- `_get_text(element, xpath) -> str`：包装 `element.xpath(xpath)`，遇异常或空结果均返回空串。

**章节来源**
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)
- [tests/test_zlibrary_booklist_workflow.py:1-152](file://tests/test_zlibrary_booklist_workflow.py#L1-L152)

## 架构总览
三者的数据流转围绕“输入 → 解析/归类 → 输出”展开，局部耦合通过 library_index 的文本规范化实现。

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
```

**图表来源**
- [local_ebooks_workflow.py:1-58](file://local_echarts_workflow.py#L1-L58)
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)
- [duplicate_finder_workflow.py:1-89](file://duplicate_finder_workflow.py#L1-L89)
- [library_index.py:1-40](file://library_index.py#L1-L40)
- [remove_duplicates_on_report.py:1-22](file://remove_duplicates_on_report.py#L1-L22)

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
    ClipName -->|是| ClipDir["返回 list_path / clipboard_dir_name"]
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
- [tests/test_duplicate_finder_workflow.py:1-90](file://tests/test_duplicate_finder_workflow.py#L1-L90)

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

## 依赖关系分析
三层 workflow 的耦合面集中在两个方向：横向复用 `library_index` 的文本规范化，纵向把报告写入标准文本协议供下游消费。

```mermaid
graph LR
    LIB["library_index.py<br/>normalize_text / build_book_key"]
    LEW["local_ebooks_workflow.py"]
    ZBW["zlibrary_booklist_workflow.py"]
    DFM["duplicate_finder_workflow.py"]
    RDR["remove_duplicates_on_report.py"]

    LIB --> LEW
    LIB --> ZBW
    RDR --> DFM
```

**图表来源**
- [library_index.py:1-40](file://library_index.py#L1-L40)
- [local_ebooks_workflow.py:1-58](file://local_ebooks_workflow.py#L1-L58)
- [zlibrary_booklist_workflow.py:1-2](file://zlibrary_booklist_workflow.py#L1-L2)
- [duplicate_finder_workflow.py:1-89](file://duplicate_finder_workflow.py#L1-L89)
- [remove_duplicates_on_report.py:1-22](file://remove_duplicates_on_report.py#L1-L22)

- `library_index.normalize_text` 去除非 `\u4e00-\u9fff\w` 字符并转小写，`build_book_key` 把标准化后的标题与扩展名拼接为可索引键。`zlibrary_booklist_workflow.find_local_library_match` 复用了 `normalize_text` 进行前缀匹配，而 `local_ebooks_workflow` 本身通过测试间接依赖该库构建的索引。
- `remove_duplicates_on_report` 只依赖 `parse_checked_paths_from_report`，与 `format_duplicate_report` 保持隐式文本契约，任何格式变更都需要同步更新测试用例。

**章节来源**
- [library_index.py:1-40](file://library_index.py#L1-L40)
- [remove_duplicates_on_report.py:1-22](file://remove_duplicates_on_report.py#L1-L22)
- [tests/test_zlibrary_booklist_workflow.py:1-152](file://tests/test_zlibrary_booklist_workflow.py#L1-L152)

## 性能考量
- **正则与迭代开销**：`extract_previously_copied_books` 与 `classify_list_file` 均为线性扫描，时间复杂度 O(n)，数据量不大时可接受。
- **HTML 解析**：`parse_booklist_html` 使用 lxml 一次性构建 DOM 树，单次解析代价稳定；当书单极大时可考虑分页拉取后再分批解析。
- **索引键生成**：`generate_index_name` 每次都会 `path.resolve()` 并在超长时计算 MD5，高频调用场景建议缓存。
- **匹配回退**：`find_local_library_match` 的第三级遍历 `__records__` 是全表扫描，建议在记录较多时改用前缀索引或字典映射，避免二次匹配退化。
- **报告序列化**：`format_duplicate_report` 逐行拼接字符串，对数千条记录时应考虑流式写出而非内存拼装。

[本节提供通用指导，不直接分析具体源码文件]

## 故障排查指南

| 现象 | 可能原因 | 定位方式 |
| --- | --- | --- |
| 剪贴板模式抛出 `ValueError` | 调用了 `resolve_output_dir(..., from_clipboard=True)` 但未提供 `clipboard_dir_name` | 检查上层调用是否显式传入该参数 |
| 书单解析结果为空 | 目标站点 HTML 结构发生变化，`//z-bookcard` 或 slot 名称不再匹配 | 对比 `temp/译文经典 Booklist _ Z-Library.html` 样例；确认 `parse_booklist_html` 的 XPath 与 slot 属性 |
| 本地匹配总是回退到 `__records__` | 首两级键不存在；或 `format` 未包含点号导致 `normalized_extension` 不一致 | 确认 `book["format"]` 取值；核对 `local_files_index` 的键是否带 `.` |
| 回落到 `__records__` 前提缺失 | `local_files_index` 不含 `__records__` 键 | 检查 `build_local_files_index` 是否成功填充该键 |
| 报告时间戳不可信或格式异常 | 未显式传 `generated_at` 时使用 `datetime.now()` | 生成报告时固定时间戳，便于重放 |
| 中文目录名导致索引键过长 | 目录名超长时被切分为 MD5，丢失可读性 | 缩短目录层级；或在上层做名字裁剪 |
| 文件名超长 | UTF-8 编码超过 240 字节 | `safe_filename` 已自动截断为 200+...+10；必要时在上层进一步限制长度 |

**章节来源**
- [local_ebooks_workflow.py:11-24](file://local_ebooks_workflow.py#L11-L24)
- [zlibrary_booklist_workflow.py:1-86](file://zlibrary_booklist_workflow.py#L1-L86)
- [duplicate_finder_workflow.py:44-89](file://duplicate_finder_workflow.py#L44-L89)
- [tests/test_zlibrary_booklist_workflow.py:1-152](file://tests/test_zlibrary_booklist_workflow.py#L1-L152)

## 结论
三个 workflow 以最小侵入的方式解耦了「目录决策—HTML 解析—报告产出」三条职责链：`local_ebooks_workflow` 用三段式规则统一落盘行为，`zlibrary_booklist_workflow` 用三级匹配消化现实世界中的文件名漂移，`duplicate_finder_workflow` 用稳定文本协议打通生成与删除两端。对外部 HTML 结构的强耦合是当前主要风险点，建议通过快照夹具与自动化测试持续回归，并把 `__records__` 的匹配回退逐步升级为索引友好的结构，以进一步提升大规模书库下的查询性能。

[本节为总结性内容，不直接分析具体源码文件]