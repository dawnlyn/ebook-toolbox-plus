# 文件名格式化工具函数（book_filename / strip_forbidden / shorten_title）

<cite>

**本文档引用的文件**
- [zlibrary_async_const.py](file://zlibrary_async_const.py)
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
- [frontend/src/DownloadsPage.tsx](file://frontend/src/DownloadsPage.tsx)
- [zlibrary_download_store.py](file://zlibrary_download_store.py)
- [tests/test_book_filename.py](file://tests/test_book_filename.py)
- [azw3_to_image_epub.py](file://azw3_to_image_epub.py)

</cite>

## 目录

1. [引言](#引言)
2. [项目结构定位](#项目结构定位)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考虑](#性能考虑)
8. [常见问题排查](#常见问题排查)
9. [结论](#结论)
10. [附录：测试用例与未决结果说明](#附录：测试用例与未决结果说明)

## 引言

本模块围绕 Z-Library 站点风格的无扩展名文件约定，提供两层协作能力：

- **基础命名函数**位于异步常量文件中，负责删除 Windows 文件名禁止字符、控制字符和截断标题。它输出 `标题 (作者)` 片段，不包含扩展名；当站点未能提供任何有效作者时，自动使用占位符 `Unknown`，确保每一条记录都符合同一固定格式。除只取第一位作者的 `first_author` 外，还额外暴露按站点顺序返回去重列表的 `all_authors`，便于把完整作者序列一并写入数据库列。
- **下载管理器中的 fix_names()** 不再以本地记录中的原始 name 作为权威起点，而是把站点书目作为最终依据，生成并应用正确文件名；未能匹配或存在歧义的结果由 `unknown` 与 `already` 标记保留到下次重试。无法确定作者时用 `Unknown` 占位，但行不标记为 `ok`，仍允许下一轮重新判定。
- **存储层暴露 reset_name_marks(db_path)**，清空全部 `name_fixed` 判定，使整批记录重新接受一次站点校验。
- **独立工具 azw3_to_image_epub.py** 对 MOBI/EPUB 等容器的 EXTH 字段调用同一个 `book_filename(title, authors)` 生成目标 stem，因此同样受益于“无作者时使用 Unknown”的规则。

三者共同保证：历史文件名、旧规则截断的 title 键、站点全角标点标题，都能在幂等流程中收敛为同一个确定名称，而不会反复改写已经正确的文件。

## 项目结构定位

```mermaid
graph TB
    A["Z-Library 常量<br/>zlibrary_async_const.py"] --> B["strip_forbidden"]
    A --> C["shorten_title"]
    A --> D["first_author"]
    A --> E["all_authors"]
    A --> F["book_filename"]
    G["下载管理器<br/>zlibrary_download_manager.py"] --> H["fix_names"]
    G --> I["_metadata_name"]
    G --> J["_candidates_for"]
    G --> K["first_listed_author"]
    G --> L["title_key"]
    M["存储层<br/>zlibrary_download_store.py"] --> N["reset_name_marks"]
    O["前端页面<br/>frontend/src/DownloadsPage.tsx"] --> P["修复按钮与统计消息"]
    Q["MOBI 图片提取器<br/>azw3_to_image_epub.py"] --> R["info['stem']"]
    F --> B
    F --> C
    F --> D
    E --> B
    C --> B
    I --> F
    H --> I
    H --> J
    J --> K
    J --> L
    Q --> F
    N --> H
    H --> M
```

| 层级 | 文件 | 职责 |
|---|---|---|
| 基础工具 | `zlibrary_async_const.py` | 清理、截断、取首位作者、取全部去重作者、拼接 `标题 (作者)` |
| 业务规则 | `zlibrary_download_manager.py` | 按站点书目校验、归一化标题键、解析混合分隔作者、生成未决结论 |
| 持久层 | `zlibrary_download_store.py` | 增加 `authors` 与 `name_fixed` 列、提供 `reset_name_marks()` 触发重新校验 |
| 前端表现 | `frontend/src/DownloadsPage.tsx` | 显示 `renamed`、`already`、`failed`、`unknown`、`skipped` 等操作统计 |
| 独立工具 | `azw3_to_image_epub.py` | 读取容器元数据后以 `book_filename(info['title'], info['authors'])` 生成目标 stem |
| 行为契约 | `tests/test_book_filename.py` | 固定 `strip_forbidden`、`shorten_title`、`book_filename`、`all_authors` 的期望输出 |

**章节来源**
- [zlibrary_download_manager.py:268-467](file://zlibrary_download_manager.py#L268-L467)
- [zlibrary_download_store.py:20-60](file://zlibrary_download_store.py#L20-L60)
- [frontend/src/DownloadsPage.tsx:124-141](file://frontend/src/DownloadsPage.tsx#L124-L141)
- [azw3_to_image_epub.py:186-187](file://azw3_to_image_epub.py#L186-L187)

## 核心组件

| 符号 | 所属文件 | 职责 | 输入边界 | 是否含扩展名 |
|---|---|---|---|---|
| `strip_forbidden` | `zlibrary_async_const.py` | 删除 Windows 禁止字符及码位小于 32 的控制字符，并去掉首尾空白与尾部点号 | 空值返回空字符串；不做翻译 | 否 |
| `shorten_title` | `zlibrary_async_const.py` | 在 `MAX_TITLE_CHARS` 限制内截断标题并追加省略号 | 超出长度才执行复制和裁剪 | 否 |
| `first_author` | `zlibrary_async_const.py` | 从字符串或含 `author` 字段的字典列表中取第一位有效作者 | 空列表、`None`、无效字段都返回空串 | 否 |
| `all_authors` | `zlibrary_async_const.py` | 按站点给出的顺序取出全部作者名，去重且保留站点顺序，供入库留存 | `None`、空列表返回 `[]`；空字符串元素跳过 | 否 |
| `book_filename` | `zlibrary_async_const.py` | 拼接 `标题 (作者)`，空标题回退到 `FALLBACK_STEM`；无作者时用 `Unknown` 占位 | 已格式化输入应保持幂等 | 否 |
| `first_listed_author` | `zlibrary_download_manager.py` | 从逗号、分号、中文逗号、斜杠、`&`、竖线等混合分隔符中提取第一位作者 | 去除两侧括号与 `[`、`]`、空格后仍为空则跳过 | 否 |
| `title_key` | `zlibrary_download_manager.py` | 将旧下划线标题、已净化标题与站点全角标题统一为字母数字小写序列 | 完全不含可识别字符时返回空串 | 否 |
| `AUTHOR_TAIL` | `zlibrary_download_manager.py` | 剥离形如 `(作者)` 的尾随括号后缀，用于比较同一书名下的不同写法 | 不是行尾括号则不改变原文 | 否 |
| `_candidates_for` | `zlibrary_download_manager.py` | 从下载历史里按 name 与源文件词干找候选条目，支持前缀匹配与去重序号剥除 | 索引为空或无命中时返回 `[]` | 否 |
| `_distinct_authors` | `zlibrary_download_manager.py` | 统计候选条目中出现了几位不同的第一位作者 | 无条目返回 `0` | 否 |
| `fix_names` | `zlibrary_download_manager.py` | 用站点书目重排完成记录的文件名，产出 `checked`、`renamed`、`already`、`failed`、`skipped`、`unknown` 统计 | 只处理 `done`、`reused` 且 `name_fixed != ok` 的记录 | 否 |
| `_apply_name` | `zlibrary_download_manager.py` | 按结论改名并写回每条记录；目标名已被占用时在扩展名前追加 `_1`、`_2` 递增 | 重命名失败记入 `failed` | 否 |
| `_metadata_name` | `zlibrary_download_manager.py` | 通过记录里的 `book_url` token 精准获取站点详情 | 没有 token 或查询异常时返回空串 | 否 |
| `reset_name_marks` | `zlibrary_download_store.py` | 清空所有非空的 `name_fixed` 和对应错误信息 | 不影响已经标记为空的行 | 否 |

关键实现常量如下。

| 常量 | 取值或类型 | 作用 |
|---|---:|---|
| `WINDOWS_FORBIDDEN` | `< > : " / \ | ? *` | Windows 文件名禁止字符集合 |
| `MAX_TITLE_CHARS` | `64` | 标题部分最大显示宽度 |
| `FALLBACK_STEM` | `book` | 标题为空时的后备词根 |
| `UNKNOWN_AUTHOR` | `Unknown` | 站点没有作者信息时的占位符，保证每个文件都符合 `标题 (作者)` 规则 |
| `PREFIX_MIN_KEY` | `12` | 短标题也按前缀尝试匹配站点书名 |
| `AUTHOR_SPLIT` | `,;，；/&|\` | 支持中英文混排的多作者分隔符 |
| `COMPLETED_STATUSES` | `done, reused` | 允许再次进入 name 校验的状态 |
| `DEDUP_TAIL` | `\s*_\d+$` | 自身追加的去重序号后缀，比对站点对前应剥掉 |

**章节来源**
- [zlibrary_async_const.py:60-62](file://zlibrary_async_const.py#L60-L62)
- [zlibrary_async_const.py:110-172](file://zlibrary_async_const.py#L110-L172)
- [zlibrary_download_manager.py:36-55](file://zlibrary_download_manager.py#L36-L55)
- [zlibrary_download_store.py:12-27](file://zlibrary_download_store.py#L12-L27)

## 架构总览

新版命名的权威性来自站点元数据，而不是用户最初提交给队列的 hint。`book_filename` 仍是唯一合法拼接器，但它在 `fix_names()` 内部接收的是站点返回的真实标题和作者数组；同时任何直接调用该函数的路径（包括 MOBI/EPUB 图片提取流程）也都受到同一“无作者占位”语义保护。`all_authors` 在同一模块暴露完整的去重作者序列，供需要把作者元数据落库的路径使用。

```mermaid
flowchart LR
    Record["下载记录<br/>link / book_url / path / name_fixed"] --> Query["_metadata_name<br/>按 book_url 拉站点详情"]
    Query --> SiteName{"站点返回标题？"}
    SiteName -->|是| Build["book_filename(title, authors)"]
    SiteName -->|否| Index["_index<br/>一轮下载的 downloaded_books"]
    Index --> Candidates["_candidates_for<br/>按 name 与词干匹配"]
    Distinct["_distinct_authors<br/>唯一作者？"] --> Resolve["_resolve_candidate<br/>大小/扩展名/md5"]
    Candidates --> Resolve
    Resolve --> Ambiguous{"同名多本且分不出？"}
    Ambiguous -->|是| MarkUnknown["name_fixed 留空<br/>error 记录原因"]
    Ambiguous -->|否| Author["提取第一位站点作者"]
    Author --> Build
    Build --> Compare{"与源文件词干相同？"}
    Compare -->|是| Already["name_fixed = ok"]
    Compare -->|否| Rename["source.replace 并更新 name"]
    MOBI["MOBI / EPUB 元数据<br/>info['title'], info['authors']"] --> Build
    AllAuth["all_authors(authors)<br/>去重 + 保留站点顺序"] --> DBCol["downloads.authors TEXT"]
```

这条链的关键变更是：

1. `fix_names()` 不再拿记录里的旧 name 做第一次禁用字符替换。
2. 站点书目是唯一权威来源；只有 `book_url` 成功解析时才能直接拿到站点详情。
3. 若记录没有可用的 `book_url`，再退回当前轮次的站点下载清单，并用 `title_key` 比较原记录名与源文件词干。
4. 同名多本时先用 `first_listed_author` 统计不同作者数，再比文件大小、扩展名和 md5；最终仍分不清则视为 `unknown`，不主动覆盖本地文件。
5. 无法确认作者时返回 `unknown`，保持 `name_fixed` 为空以便下次重试；同时把错误原因写入 `error`。
6. `reset_name_marks()` 会清空所有已有判定，使整批记录重新进入这条判断链。
7. **无论调用方是谁，只要 `authors` 为空、`None` 或全部作者的 `author` 字段被净化后为空（例如纯空白字符串），`book_filename` 都会输出 `标题 (Unknown)`**，从而让下载重命名、MOBI 图片导出、残卷清理等流程共享同一确定性命名策略。

[本节图说明整体流向，具体分支见后续源码节]

## 详细组件分析

### strip_forbidden：Windows 禁止字符与控制字符过滤

`strip_forbidden` 不接受任何业务语义输入，只做文件名字符安全清洗：

1. 把输入转为字符串；真正的空值被转为空字符串。
2. 删除 `WINDOWS_FORBIDDEN` 中的字符。
3. 删除码位小于 `32` 的控制字符。
4. 依次保留其余字符。
5. 去掉首尾空白。
6. 重复移除尾部点和空格。

它不做翻译，因此 `/`、`:`、`\` 等字符会被丢弃，而中文、日文、半角版本号和中间空格完整保留。`shorten_title`、`first_author` 与 `all_authors` 都在各自输出前调用它，保证最终传入 `book_filename` 的标题和作者都已具备文件名安全性。

**章节来源**
- [zlibrary_async_const.py:110-140](file://zlibrary_async_const.py#L110-L140)
- [tests/test_book_filename.py:5-15](file://tests/test_book_filename.py#L5-L15)

### shorten_title：标题截断与省略号标记

`shorten_title` 的阈值是 `MAX_TITLE_CHARS = 64`：

1. 先用 `strip_forbidden` 清理。
2. 长度不超过 64 时原样返回。
3. 否则截取前 63 个字符。
4. 去掉截断位置右侧空白。
5. 追加单个省略号。

因此“长标题 + 作者”的结果总长度大于 64；截断只是标题词干的上限，末尾的 ` (作者)` 会在作者可用时继续拼接。多字节语言、希腊文和中文按 Python 字符串长度计算，每个书写符号计为一个字符。

**章节来源**
- [zlibrary_async_const.py:112-140](file://zlibrary_async_const.py#L112-L140)
- [tests/test_book_filename.py:17-32](file://tests/test_book_filename.py#L17-L32)

### first_author：兼容字符串和作者对象两种卡片形态

这是旧命名路径的直接依赖：

1. `None` 或空列表直接返回空串。
2. 遍历作者序列。
3. 字符串元素直接使用。
4. 字典元素读取 `author` 字段；字段不存在、为 `None`、为空字符串时跳过。
5. 对候选名称再次调用 `strip_forbidden`。
6. 返回首个合法作者，无合法作者时返回空串。

这套逻辑服务于初始入队时的轻量命名，也是 `book_filename` 在历史数据上保持幂等的必要条件。**需要注意，`first_author` 自身从不产生 `Unknown`；占位行为集中在 `book_filename` 一层处理**，这样既让空列表、`None`、`[{'author': ''}]` 三种情形都能走通同一条回退分支，也不污染其他调用者。

**章节来源**
- [zlibrary_async_const.py:142-155](file://zlibrary_async_const.py#L142-L155)
- [tests/test_book_filename.py:34-56](file://tests/test_book_filename.py#L34-L56)

### all_authors：按站点顺序收集全部去重作者

新增于 `zlibrary_async_const.py`，配合 `first_author` 使用：

| 输入形态 | 说明 |
|---|---|
| `None` | 直接返回空列表 `[]`，不发生 `TypeError` |
| `[]` | 直接返回空列表 |
| `['余华', '牛大春']` | 原样保留，返回 `['余华', '牛大春']` |
| `[{'author': '戴维·比尔林'}, {'author': '   '} , '第二人']` | 字典的 `author` 字段提取、`'   '` 被净化为空后跳过，返回 `['戴维·比尔林', '第二人']` |
| `['a/b', 'a/b', '']` | 重复项只留一项，禁止字符被删除，返回 `['ab']` |

实现步骤：

1. `authors or []` 保证空值短路。
2. 逐项判别字符串与字典两类卡片。
3. 字典项取 `entry.get("author") or ""`，再转字符串并调用 `strip_forbidden`。
4. 纯净后的非空名且不在结果列表中时才 append。
5. 返回 `out`，即**保持站点返回的顺序**。

这个工具面向“入库留存”这一场景：命名只需要一位作者，但下游希望把完整作者序列写入 `downloads.authors` 文本列，方便日后调试、检索与重建索引。单元测试覆盖了四项事实：**顺序保留、字典形状与空白条目归一化、重复与禁止字符清洗、`None`/空列表返回空列表**。

**章节来源**
- [zlibrary_async_const.py:103-122](file://zlibrary_async_const.py#L103-L122)
- [tests/test_book_filename.py:80-94](file://tests/test_book_filename.py#L80-L94)

### first_listed_author：从混合分隔符抽取第一位作者

新规则的核心之一是理解站点 `author` 字段的不同排版形式：

| 示例输入 | 期望输出 |
|---|---|
| `黄年来 / Huang Nianlai` | `黄年来` |
| `珍妮佛·杜德娜 & 塞缪尔·斯滕伯格` | `珍妮佛·杜德娜` |
| `李可,王雅婷(译者)` | `李可` |
| `张明;刘洋` | `张明` |

实现步骤：

1. 把空输入安全转成字符串。
2. 使用 `[,;，；/&|]+` 切分多个候选。
3. 对每一块去除前后空格、方括号及全角方括号。
4. 去掉右侧常见著者自称“著”“译”。
5. 第一个非空块成为首位作者。
6. 全部非法或为空时返回空串。

这个函数只在站点侧找到同名条目后调用，避免对本地未知作者字符串进行误判。

**章节来源**
- [zlibrary_download_manager.py:51-64](file://zlibrary_download_manager.py#L51-L64)

### _candidates_for：从下载历史按 name 与词干匹配候选

`_candidates_for(index, name, stem)` 承担站点书单回溯的主要匹配逻辑：

1. 索引为空返回 `[]`。
2. 分别对 `name` 与 `stem` 各做一次探测，形成探测序列 `probes`。
3. 对每个值先加入原值，再去除去重序号后缀（`DEDUP_TAIL`）后的值，两者均去重入表。
4. 对每个 probe 再用 `AUTHOR_TAIL` 去掉结尾括号作者，再去重入表。
5. 对每个 probe 求 `title_key`，先在 `index` 中精确命中；不够短时且键长度至少为 `PREFIX_MIN_KEY`（12），则对全索引做 `startswith` 前缀搜索。
6. 对命中的条目按 `href`/`id` 组合 `(title, author)` 做去重，防止同一站点的重复条目产生多个候选。
7. 返回候选列表。

`_distinct_authors` 随后统计这些候选的第一位作者种数：≤ 1 位即认为作者唯一，直接进入 `_resolve_candidate` 的尺寸、扩展名与 md5 对比；多种作者且无法区分时，最终仍视为 `unknown`。

**章节来源**
- [zlibrary_download_manager.py:302-335](file://zlibrary_download_manager.py#L302-L335)
- [zlibrary_download_manager.py:356-366](file://zlibrary_download_manager.py#L356-L366)

### title_key：归一化标题键，匹配新旧标题形式

旧版磁盘文件名可能包含下划线，新版记录中的 name 经过禁止字符清理和截断，站点的原始标题还有全角标点、弯引号、直引号和大小写差异。`title_key` 把这些文本统一为一段连续的小写字母、数字以及中日韩文字序列：

1. 空输入返回空串。
2. 转换为小写。
3. 仅保留 `str.isalnum()` 为真的字符。
4. 直接拼接，不做反向查找或复杂词典转换。

该键同时作为站点书目索引的主键，也用于比对 `_fix_group` 中尚未能从 `book_url` 精确解析到的记录。如果实际书目标题过短，则回退到 `PREFIX_MIN_KEY = 12` 的前缀搜索策略。

**章节来源**
- [zlibrary_download_manager.py:64-70](file://zlibrary_download_manager.py#L64-L70)

### AUTHOR_TAIL：剥离尾随“(作者)”后缀

同一本书可能被站点返回为多种形式：`书名`、`书名 (作者)`。`_candidates_for` 先把记录中的 name 与源文件 stem 分别用于检索站点索引；找不到结果时，再用正则剥离结尾 `\s*\([^()]*\)$` 形式的作者括注，再试一次：

1. 收集原始值和去掉尾括号后缀后的值。
2. 用 `title_key` 分别求键。
3. 命中后立即合并该作者映射。
4. 若仍然为空，且键长度达到至少 12，则对索引全部键做 `startswith` 前缀搜索。
5. 最终命中多项，返回候选集合；由外层 `_distinct_authors` 判断是否需要进一步分流。
6. 命中一项且作者唯一，返回对应站点条目。
7. 全部失败返回 `None`。

这样既尊重站点已确认的作者串，又避免因尾标注释造成二次重试。

**章节来源**
- [zlibrary_download_manager.py:314-335](file://zlibrary_download_manager.py#L314-L335)

### book_filename：生成幂等的 `标题 (作者)` 文件名

主入口行为保持向后兼容，但作者缺失时采用统一的占位符策略：

1. 调用 `shorten_title` 处理标题。
2. 结果为空时回退到 `FALLBACK_STEM = book`。
3. 如果得到的 `stem` 已经以 `)` 结尾，说明输入已经是完整的 `标题 (作者)` 形式，直接原样返回，不再重复拼接。
4. 调用 `first_author` 取得首位作者。
5. **当 `first_author` 返回空串时（即 `authors` 为 `None`、空列表，或者所有作者对象的 `author` 字段经净化后为空）**，使用常量 `UNKNOWN_AUTHOR = "Unknown"` 作为占位；否则使用该作者。
6. 输出 `标题 (作者)`，不包含扩展名。

这一占位规则的意义在于：**下游任何只检查文件名是否形如 `标题 (作者)` 的逻辑，都不需要单独处理“无作者”的边界**。对于 `azw3_to_image_epub.py`，它把 MOBI/EPUB 容器中读取到的 `title` 与 `authors` 原样交给 `book_filename`，因此当电子书缺少作者字段时，生成的目标 stem 也不会退化为裸标题——而是稳定落到 `book (Unknown)` 或 `书名 (Unknown)`，从而与下载命名、残留清理、`local_matches` 扫描保持一致性。

单元测试覆盖了九个事实，其中新增的三类缺失作者情形明确要求返回带 `Unknown` 的括号后缀；另有一项专门验证**已知作者仍应补在带括号的丛书名之后**：

| 测试目标 | 断言要点 |
|---|---|
| 标准站点卡片 | `标题 (第一位作者)`，作者对象 `author` 字段被提取 |
| 字符串作者 | `['活着', ['余华']]` → `'活着 (余华)'` |
| 空作者、`None`、空白作者字段 | 均返回 `'活着 (Unknown)'` |
| 两端净化 | 标题与作者分别通过 `strip_forbidden` |
| 超长标题仍含作者 | 标题词干被截断到 64 字符，末尾仍接 `(作者)` |
| 幂等 | `活着 (余华)` 再入参不得被改写；`活着 (Unknown)` 也不再变化 |
| 空标题回退 | 有作者时 `book (作者)`，无作者时 `book (Unknown)` |
| 已有括号尾缀 | 不以 `)` 结尾时才拼接，避免产生 `标题 (作者) (...)` |
| 已知作者仍拼接到括号标题后 | `'萨勒姆的女巫(小经典系列)', ['阿瑟·米勒']` → `'萨勒姆的女巫(小经典系列) (阿瑟·米勒)'` |

这些断言是基础工具层的稳定契约，不应因上层引入站点校验而被修改。

**章节来源**
- [zlibrary_async_const.py:60-62](file://zlibrary_async_const.py#L60-L62)
- [zlibrary_async_const.py:156-172](file://zlibrary_async_const.py#L156-L172)
- [tests/test_book_filename.py:34-78](file://tests/test_book_filename.py#L34-L78)

### fix_names：以站点书目为权威的文件名校正入口

`fix_names()` 是整个规则的调度中心，它的输入不是原始用户提示，而是“已完成但尚未获得 `ok` 判定的下载记录”：

1. 查询状态为 `done` 或 `reused` 且 `name_fixed != ok` 的行。
2. 初始化 `checked`、`renamed`、`already`、`failed`、`skipped`、`unknown`。
3. 按 `path` 分组；同一物理文件的每份记录共享一个校验批次。
4. 对每组并行调用 `_fix_group`。
5. 汇总各组结果。

`_fix_group` 的主要分支：

- 没有 `path` → `skipped`。
- 源文件不存在 → `skipped`。
- 通过 `_metadata_name` 直接从 `book_url` 的站点详情获得名称。
- 站点元信息缺失或未返回标题 → 退回 `_index()` 拉取的 `downloaded_books`，由 `_candidates_for` / `_resolve_candidate` 判定作者与书名。
- 无法区分或根本没有匹配 → 使用 `book_filename(DEDUP_TAIL.sub("", source.stem).strip(), [])` 得到 `标题 (Unknown)`，写入 `error` 描述原因。
- 源文件词干已经等于目标 → `already`（带 `Unknown` 占位的算 `unknown`）。
- 目标文件已存在 → `failed`。
- `source.replace` 成功 → `renamed`。

注意：**作者永远不来自记录本身**。记录可以因为早期 hint 与站点书目不一致而被认为不可信，所以只能借助 `book_url` 或全站已下载列表恢复作者；若两者都无法给出作者，最终仍由 `book_filename` 落回 `Unknown` 占位，而该记录不会被标记为 `ok`。

**章节来源**
- [zlibrary_download_manager.py:268-305](file://zlibrary_download_manager.py#L268-L305)
- [zlibrary_download_manager.py:410-467](file://zlibrary_download_manager.py#L410-L467)

### _resolve_candidate：同名多本时的分辨率

同名多条时，`_resolve_candidate` 依次尝试缩小范围：

1. 若候选集非空且不同作者数 ≤ 1，直接返回第一条。
2. 用 `source.stat().st_size` 读文件大小，失败时为 `None`。
3. 读取源文件扩展名，以小写去掉前置点号。
4. 筛选出文件大小相等（尺寸可读时）、扩展名一致（扩展名存在时）的候选。
5. 再要求这些候选的第一位作者唯一。
6. 若仍未分出，用 `_file_digest` 计算 md5 后筛选匹配的条目。
7. 仍无法确定则返回 `None`，交由外层写成 `unknown`。

**章节来源**
- [zlibrary_download_manager.py:368-396](file://zlibrary_download_manager.py#L368-L396)

### _metadata_name：通过 book_url 获取站点详情

这是第一顺位的权威来源：

1. 从记录的 `book_url` 提取 `/book/<token>/...` 中的 10 字符 token。
2. 没有 token 时立即返回空串。
3. 复用下载信号量，避免 metadata 请求击穿并发门控。
4. 用记录携带的 `domain` 解析客户端并调用 `get_by_id(token)`。
5. 任何异常不阻断改名，改走 `author_index` 兜底。
6. 成功时把站点 `name` 和 `authors` 交给 `book_filename`。

该设计意味着：`book_url` 优先级高于全站列表，全站列表只对缺少可靠链接的记录起作用。

**章节来源**
- [zlibrary_download_manager.py:485-496](file://zlibrary_download_manager.py#L485-L496)
- [zlibrary_download_manager.py:30-40](file://zlibrary_download_manager.py#L30-L40)

### _index 与 author_index：一轮会话内共享的站点书目缓存

`_index()` 惰性启动协程，把 `author_index()` 的结果缓存在实例字段上；`author_index()` 首次需要时才调用 `client.downloaded_books()`：

1. 失败时返回 `None`；调用方据此提前 `skipped`，不做任何占位改名。
2. 以站点原始标题为外层键，维护 `{归一化标题: [条目...]}` 映射。
3. 空标题直接跳过。
4. 后续 `_candidates_for` 通过 `title_key` 查找这一缓存。

**章节来源**
- [zlibrary_download_manager.py:398-408](file://zlibrary_download_manager.py#L398-L408)
- [zlibrary_download_manager.py:307-322](file://zlibrary_download_manager.py#L307-L322)

### _apply_name：根据结论改名并落盘

`_apply_name(rows, source, wanted, state, error, book_url)` 把一条结论应用到整个组：

1. 判定 `wanted` 是否以 `(%s)` 结尾且填入 `UNKNOWN_AUTHOR`，得到 `placeholder`。
2. 若词干已相等，只打标记；占位返回 `unknown`，其余返回 `already`。
3. 调用 `_free_name` 寻找可用目标名，冲突时追加 `_1`、`_2`……
4. 目标即源时视为上一轮已加过序号，只打标记并返回 `unknown` / `already`。
5. `source.replace(target)` 失败则写 `failed`。
6. 成功则更新全部行的 `name_fixed`、`error`、`name`、`path`、`book_url`。

**章节来源**
- [zlibrary_download_manager.py:469-520](file://zlibrary_download_manager.py#L469-L520)

### reset_name_marks：清空全部 name_fixed 触发重新校验

`zlibrary_download_store.reset_name_marks(db_path)` 的行为是：

1. 打开数据库连接。
2. 把 `name_fixed != ''` 的所有行更新为 `name_fixed = ''` 且 `error = ''`。
3. 返回受影响的行数。
4. 不再写入默认值；只有已有标记的行才被清理。

调用后可以再次运行 `fix_names()`，让每条记录重新走站点校验链，尤其适合迁移旧库、站点数据结构变更或用户发现大量 `unknown` 之后的集中修复场景。

需要注意，这个函数属于数据修正入口，应当由后端 API 封装后显式调用，而不应该在常规刷新中被后台自动循环触发。

**章节来源**
- [zlibrary_download_store.py:139-148](file://zlibrary_download_store.py#L139-L148)

### 前端 DownloadsPage：显示 renamed / unknown / skipped 计数

前端并不直接理解这些术语的内部语义，而是把 `fixDownloadNames()` 响应中的计数字段拼成一句操作反馈：

- `renamed`：成功移动后的数量。
- `already`：文件词干已正确，无需移动的数量。
- `failed`：目标文件或系统调用失败的数量。
- `skipped`：没有路径、本地文件已不在或本轮下载历史没拉到。
- `unknown`：站点对不上唯一一本，最终用 `Unknown` 占位但未标记 `ok` 的数量。

关键变化是：反馈文本现在明确包含 `unknown`，而不是只显示“重命名 X / 失败 Y”。这使“是否需要补充 `book_url`、能否等待作者补全、是否要人工介入”变得可见。`payload[key] ?? 0` 的数值转换保证了后端没有某类计数键时也不会抛错。

页面上的交互顺序是：

1. 点击“修复文件名”。
2. 调用 `fixDownloadNames()`。
3. 根据 `count('renamed')`、`count('already')`、`count('failed')`、`count('unknown')`、`count('skipped')` 得到每项计数。
4. 显示一句话结果。
5. 重新拉取列表，观察对应记录的 `name_fixed`、`name`、`error` 变化。

**章节来源**
- [frontend/src/DownloadsPage.tsx:124-141](file://frontend/src/DownloadsPage.tsx#L124-L141)

## 依赖关系分析

| 依赖方 | 提供方 | 依赖性质 |
|---|---|---|
| `book_filename` | `strip_forbidden`, `shorten_title`, `first_author` | 纯函数组合 |
| `book_filename` | `UNKNOWN_AUTHOR` | 作者缺失时的占位常量 |
| `all_authors` | `strip_forbidden` | 单次清理 + 去重收集 |
| `shorten_title` | `strip_forbidden`, `MAX_TITLE_CHARS` | 单一前置函数 |
| `fix_names` | `store.fetch_downloads`, `store.update_download` | 持久层读写 |
| `fix_names` | `zlibrary_async_const.book_filename` | 站点级名称生成 |
| `_candidates_for` | `title_key`, `AUTHOR_TAIL`, `DEDUP_TAIL` | 标题键与后缀处理 |
| `_apply_name` | `_free_name`, `posix_path` | 文件系统与命名拼接 |
| `azw3_to_image_epub.convert_file` | `zlibrary_async_const.book_filename` | 容器元数据到目标 stem |
| `author_index` | `client.downloaded_books()` | 外部站点 API，失败返回 `None` |
| `DownloadsPage.fixNames` | `api.fixDownloadNames` | HTTP API 展示 |

```mermaid
graph LR
    Test["单元测试"] --> Book["book_filename"]
    Test --> AuthAll["all_authors"]
    Short["shorten_title"] --> Strip["strip_forbidden"]
    Book --> Short
    Book --> Author["first_author"]
    Book --> Placeholder["UNKNOWN_AUTHOR"]
    AuthAll --> Strip
    Manager["fix_names"] --> Meta["_metadata_name"]
    Meta --> Client["站点 get_by_id"]
    Meta --> Book
    Manager --> Candidates["_candidates_for"]
    Manager --> Distinct["_distinct_authors"]
    Manager --> Resolve["_resolve_candidate"]
    Candidate["author_index"] --> Site["站点 downloaded_books"]
    Candidate --> Key["title_key"]
    FromIdx["_candidates_for"] --> Key
    FromIdx --> Tail["AUTHOR_TAIL / DEDUP_TAIL"]
    FromIdx --> List["first_listed_author"]
    Store["reset_name_marks"] --> DB["downloads.name_fixed"]
    UI["DownloadsPage"] --> Manager
    Store --> Manager
    Mobi["azw3_to_image_epub"] --> Book
```

**图表来源**
- [zlibrary_download_manager.py:36-55](file://zlibrary_download_manager.py#L36-L55)
- [zlibrary_download_manager.py:302-496](file://zlibrary_download_manager.py#L302-L496)
- [zlibrary_download_store.py:139-148](file://zlibrary_download_store.py#L139-L148)
- [frontend/src/DownloadsPage.tsx:124-141](file://frontend/src/DownloadsPage.tsx#L124-L141)
- [tests/test_book_filename.py:1-98](file://tests/test_book_filename.py#L1-L98)
- [azw3_to_image_epub.py:186-187](file://azw3_to_image_epub.py#L186-L187)

`fix_names()` 在元信息查询时复用自身的 semaphore；因此大规模 metadata 抓取不会绕过全局并发上限。站点书目缓存放在实例字段上，单次管理器生命周期内共享；不同进程或不同管理器实例不会互相影响。`book_filename` 作为顶层入口被下载管理器与 `azw3_to_image_epub` 两类调用方共用，后者也因此天然享受“无作者时使用 Unknown”的一致性。`all_authors` 则只在本模块内导出，当前被下载任务用于落库。

## 性能考虑

| 维度 | 特征 | 建议 |
|---|---|---|
| `strip_forbidden` | 逐字符判断禁止字符和控制字符 | 禁止集很小，哈希判定的收益不如简单删除 |
| `shorten_title` | 仅超限分支做切片和省略号插入 | 正常长度输入只做一次清理 |
| `title_key` | 对小写字符串做一次 `isalnum` 扫描 | 可作为高频归一化工具保留，不要额外加繁复规范化 |
| `_candidates_for` | 短键时额外前缀匹配全索引 | 索引体积受站点书目数量限制，仍是线性扫描 |
| `_distinct_authors` | 对候选集一次性 `first_listed_author` 去重 | 候选通常只有几条 |
| `author_index` | 每轮任务共享一次 `downloaded_books()` | 大书库也不要逐条再发清单请求 |
| `_fix_group` | 先按 path 分组，每个物理文件只处理一次 | 同一文件被多个记录引用会产生多次行更新 |
| `reset_name_marks` | 一次性 `UPDATE` 清理整个表 | 只在需要重构验证时使用 |
| 网络失败 | metadata 和站点清单失败都转为宽松降级 | 避免把瞬时错误变成整批失败 |
| `book_filename` 占位分支 | 空作者走短路 `or UNKNOWN_AUTHOR` | 常量访问开销可忽略 |
| `all_authors` | 逐项 `strip_forbidden` + 链表 `in out` 查重 | 作者规模通常 < 10，列表查重成本可忽略 |

如果站点书目非常大，应优先确保 `title_key` 能尽早命中完整站点标题；只有在短键或历史下划线标题场景才使用前缀扫描。前端刷新频率应保持自然间隔，不要因为 `unknown` 计数存在而高频循环触发修复按钮。

## 常见问题排查

| 现象 | 可能原因 | 排查方法 |
|---|---|---|
| 文件名总是 `标题 (Unknown)` | `authors` 为 `None`、空列表，或所有作者 `author` 字段经净化后为空 | 检查来源站点返回的 authors 数组；确认记录是否通过 `_metadata_name` 取得真实作者 |
| 记录始终显示 `unknown` | 没有 `book_url`，或站点列表里确实没有对应标题 | 检查 `book_url` 是否包含 `/book/<token>/`；确认站点书目包含该书 |
| 同一本书总是 `unknown` | 站点书目中存在同一标题、多位不同作者且无法用 size/ext/md5 区分 | 人工核对；`_distinct_authors` > 1 且无法用资源属性区分时就停留此状态 |
| `already` 很多但未重命名 | 源文件词干已与 `book_filename` 输出一致 | 属预期，表示现有名称已通过站点校验 |
| 重命名后仍报错 `failed` | 目标文件名已存在或 `os.replace` 抛出 OS 错误 | 查看对应行的 `error` 字段是否包含目标名 |
| 大量 `skipped` | 记录缺少 `path`，或磁盘文件已被删除；或本轮下载历史没拉到 | 检查完整路径；必要时清除陈旧记录或调大站点名单分页 |
| 历史文件名没有被修正 | `name_fixed` 已经是 `ok` | 如需强制重来，调用 `reset_name_marks()` |
| 短标题无法匹配站点 | `title_key` 不够唯一 | 依靠 `PREFIX_MIN_KEY` 前缀匹配；仍失败则视为 `unknown` |
| 多作者只取到了第一位 | `first_listed_author` 设计就是取第一项 | 完整序列请查 `downloads.authors` 或 `all_authors()` 的输出 |
| 旧下划线标题能匹配 | `title_key` 统一为字母数字小写序列 | 这是预期行为，不要求还原原有标点 |
| 中文标题被意外缩短 | `shorten_title` 按 Python 字符长度而非字节长度计算 | 检查原始标题长度是否已经超过 `MAX_TITLE_CHARS` |
| MOBI/EPUB 导出文件名是 `book (Unknown)` | 容器 EXTH 字段缺少作者 | 属预期；由 `book_filename(info['title'], info['authors'])` 统一落入占位分支 |
| 浏览器提示的计数与后端不一致 | 前端用 `payload[key] ?? 0` 做数值转换 | 查看后端 JSON 是否存在对应 key，或使用开发者工具确认请求体 |

关于幂等性，`book_filename` 针对自身输入稳定，但 `fix_names()` 的整体判定还受磁盘文件和站点书目变化影响。已标记 `ok` 的记录不会再次进入校验链，因此对同一批记录重复点击“修复文件名”不会产生副作用。`Unknown` 占位同样是幂等的：`book_filename('活着 (Unknown)', [])` 会检测到 `stem.endswith(")")` 并原样返回，不会因为重新清洗就变成 `活着 (Unknown) (Unknown)`。

**章节来源**
- [zlibrary_download_manager.py:268-496](file://zlibrary_download_manager.py#L268-L496)
- [zlibrary_download_store.py:139-148](file://zlibrary_download_store.py#L139-L148)
- [frontend/src/DownloadsPage.tsx:124-141](file://frontend/src/DownloadsPage.tsx#L124-L141)
- [azw3_to_image_epub.py:186-187](file://azw3_to_image_epub.py#L186-L187)

## 结论

`strip_forbidden`、`shorten_title`、`first_author`、`all_authors` 和 `book_filename` 仍然是稳定的基础命名设施，而 `fix_names()` 引入了新的权威来源与未决结论体系：

1. 站点书目取代本地记录中的原始 name，成为生成 `标题 (作者)` 的最终依据。
2. `book_url` 优先于全站已下载列表；后者是 `downloader` 无法直接解析时的兜底。
3. 混合分隔符、全角与半角标题、旧下划线文件名通过 `title_key` 收敛为同一段归一化键。
4. 尾随 `(作者)` 在后缀阶段剥离，避免同名条目被误判为多本书。
5. **`authors` 为空、`None`，或所有作者对象的 `author` 字段净化后为空（例如纯空白字符串）时，`book_filename` 回退到常量 `UNKNOWN_AUTHOR = "Unknown"`；输入若已是 `标题 (…)` 形式则原样返回，绝不重复拼接。** 这使得下载重命名、MOBI/EPUB 图片导出、残卷清理与 `local_matches` 扫描共享同一确定性约定。
6. `all_authors` 提供同一输入形态的完整去重序列，供 `downloads.authors` 落库使用，且不破坏 `first_author` 的幂等语义。
7. `unknown` 表示站点书目里没有足够信息确认作者，不修改 `name_fixed`，留待下次重试；无法区分同名多本时也走 `unknown` 分支。
8. `reset_name_marks()` 提供一次性回滚机制，让所有已验证记录重新接受站点校验。
9. `DownloadsPage` 把六类结果统一显示，其中 `unknown` 是最核心的新增反馈项。
10. 基础工具层继续保持幂等、无扩展名、只做删除与截断的小函数特性，避免业务层对它的副作用扩散。

未来若引入更完善的多作者连接规则，应当先在 `first_listed_author` 之外扩展可读格式，而不要破坏 `strip_forbidden`、`shorten_title`、`all_authors` 与 `book_filename` 的可预测语义。

## 附录：测试用例与未决结果说明

### strip_forbidden 测试

| 测试目标 | 断言要点 |
|---|---|
| 禁止字符删除而非替换 | `< > : " / \ | ? *` 被完全移除，其余原位保留 |
| 控制字符与尾部句点 | 控制字符被丢弃；末尾句点和空格移除；版本号中间点保留 |

相关实现位于 `zlibrary_async_const.strip_forbidden`。

**章节来源**
- [tests/test_book_filename.py:5-15](file://tests/test_book_filename.py#L5-L15)
- [zlibrary_async_const.py:110-140](file://zlibrary_async_const.py#L110-L140)

### shorten_title 测试

| 测试目标 | 断言要点 |
|---|---|
| 长度不超过上限 | 恰好 64 个汉字不变 |
| 超限行为 | 结果长度为 64，末尾是省略号，前面保留 63 个原始字符 |
| 多字节计数 | 中文与希腊字母均按单字符计长 |

**章节来源**
- [tests/test_book_filename.py:17-32](file://tests/test_book_filename.py#L17-L32)
- [zlibrary_async_const.py:112-140](file://zlibrary_async_const.py#L112-L140)

### book_filename 测试

| 测试目标 | 断言要点 |
|---|---|
| 站点约定输出 | `标题 (第一位作者)`，作者对象 `author` 字段被提取 |
| 字符串作者 | `['活着', ['余华']]` → `'活着 (余华)'` |
| 缺失作者使用占位符 | `book_filename('活着', [])`、`book_filename('活着', None)`、`book_filename('活着', [{'author': '   '}])` 都返回 `'活着 (Unknown)'` |
| 两端净化 | 标题与作者分别通过 `strip_forbidden` |
| 长标题仍含作者 | 标题词干被截断到 64 字符，末尾仍接 `(作者)` |
| 幂等 | `活着 (余华)` 再入参不得被改写；`活着 (Unknown)` 也不再变化 |
| 空标题回退 | 有作者时 `book (作者)`，无作者时 `book (Unknown)` |
| 标题已有括号 | `Death on the Nile (Agatha Christie)`、`活着 (Unknown)` 作为标题原样返回，不产生双重括号 |
| 已知作者仍拼接到括号标题后 | `'萨勒姆的女巫(小经典系列)', ['阿瑟·米勒']` → `'萨勒姆的女巫(小经典系列) (阿瑟·米勒)'` |

**章节来源**
- [tests/test_book_filename.py:34-78](file://tests/test_book_filename.py#L34-L78)
- [zlibrary_async_const.py:142-172](file://zlibrary_async_const.py#L142-L172)

### all_authors 测试

| 测试目标 | 断言要点 |
|---|---|
| 顺序保留 | `['余华', '牛大春']` → `['余华', '牛大春']` |
| 字典形状与空白条目 | `[['戴维·比尔林'], ['   '], '第二人']` → `['戴维·比尔林', '第二人']` |
| 重复与禁止字符清洗 | `['a/b', 'a/b', '']` → `['ab']` |
| 空作者返回空列表 | `all_authors(None)` 与 `all_authors([])` 均返回 `[]` |

**章节来源**
- [tests/test_book_filename.py:80-94](file://tests/test_book_filename.py#L80-L94)
- [zlibrary_async_const.py:103-122](file://zlibrary_async_const.py#L103-L122)

### fix_names 未决结果与前端统计

| 结果键 | 含义 | 前端行为 |
|---|---|---|
| `unknown` | 站点对不上唯一一本，或站点历史整轮没拉到 | 计入统计，行不标记 `ok`，仍可再次重试 |
| `renamed` | 成功重命名并更新路径 | 列表同步新 `name` 和 `path` |
| `already` | 文件词干已经正确 | 记入 `name_fixed = ok`，不移动文件 |
| `failed` | 目标文件名冲突或文件系统调用异常 | 写入错误信息 |
| `skipped` | 缺少路径、源文件不存在或本轮下载历史没拉到 | 不发起额外请求 |

注意：当前实现中不存在名为 `ambiguous` 的计数器；同名多本分不出时统一计入 `unknown`，并通过 `error` 字段写明“站点下载历史里对不上唯一一本，按 Unknown 占位”或“站点下载历史里这本书没有作者，按 Unknown 占位”。

**章节来源**
- [zlibrary_download_manager.py:268-305](file://zlibrary_download_manager.py#L268-L305)
- [zlibrary_download_manager.py:410-467](file://zlibrary_download_manager.py#L410-L467)
- [frontend/src/DownloadsPage.tsx:124-141](file://frontend/src/DownloadsPage.tsx#L124-L141)

### 与 azw3_to_image_epub 的关系

`azw3_to_image_epub.py` 在读取 MOBI/EPUB 容器元数据后，把 `info['title']` 与 `info['authors']` 一并传给 `book_filename`，并将结果存入 `info['stem']`。这意味着：

- 当电子书含有作者时，输出为 `标题 (作者)`。
- 当电子书缺少作者字段时，输出为 `书名 (Unknown)`。
- 当 EXTH 中也没有标题时，会回退到 `_pdb_name(data)` 解析出的 PalmDB 文件名，再由 `book_filename` 按上述规则处理。

该分支与下载命名、残卷清理、`local_matches` 严格对齐，因此即使外部程序产生的电子书缺少作者元数据，也不会破坏整个系统的命名一致性。

**章节来源**
- [azw3_to_image_epub.py:186-187](file://azw3_to_image_epub.py#L186-L187)
- [azw3_to_image_epub.py:195-210](file://azw3_to_image_epub.py#L195-L210)