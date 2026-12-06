# Web 前端 API 测试面板与组件架构

<cite>
**本文引用的文件**
- [api.ts](file://frontend/src/api.ts)
- [ZlibApiTester.tsx](file://frontend/src/ZlibApiTester.tsx)
- [App.tsx](file://frontend/src/App.tsx)
- [DownloadsPage.tsx](file://frontend/src/DownloadsPage.tsx)
- [SettingsPage.tsx](file://frontend/src/SettingsPage.tsx)
- [ScriptRunner.tsx](file://frontend/src/ScriptRunner.tsx)
- [ToolsPage.tsx](file://frontend/src/ToolsPage.tsx)
- [AccountBar.tsx](file://frontend/src/AccountBar.tsx)
- [HomePage.tsx](file://frontend/src/HomePage.tsx)
- [BookDetailPage.tsx](file://frontend/src/BookDetailPage.tsx)
- [BooklistDetailPage.tsx](file://frontend/src/BooklistDetailPage.tsx)
- [BooklistsPage.tsx](file://frontend/src/BooklistsPage.tsx)
- [HistoryPage.tsx](file://frontend/src/HistoryPage.tsx)
- [PlaceholderPage.tsx](file://frontend/src/PlaceholderPage.tsx)
- [DownloadBar.tsx](file://frontend/src/DownloadBar.tsx)
- [useDownloadedTokens.ts](file://frontend/src/useDownloadedTokens.ts)
- [useSelection.ts](file://frontend/src/useSelection.ts)
- [web_api.py](file://web_api.py)
- [zlibrary_download_store.py](file://zlibrary_download_store.py)
- [zlibrary_transport.py](file://zlibrary_transport.py)
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [下载列表页面](#下载列表页面)
7. [设置页面](#设置页面)
8. [依赖关系分析](#依赖关系分析)
9. [性能与可用性考量](#性能与可用性考量)
10. [故障排查](#故障排查)
11. [结论](#结论)

## 引言

本节面向 Web 前端的 Z-Library 交互能力，说明应用如何从单一的 API 测试面板演进为多页式单页应用（SPA），并在搜索结果、下载历史、书单详情和书籍详情等数据页上补全“已下载标记 + 全选 / 反选 + 批量入队”的下载进度体系。新架构把登录、搜索、书单浏览、下载历史、下载列表、下载设置、书籍详情、工具调用等职责拆分为独立的页面组件，并通过 `App` 中按 `Pane` 维护的多标签状态在左右布局中按需渲染；所有数据读取统一经过 `api.ts` 暴露的 `zlibRequest`、`storedParam`、`saveParam`、`authorNames`、`bookKey`、`formatSize`、`queueDownloads`、`fetchDownloads`、`clearDownloads` 以及 `STATUS_LABELS`、`progressPercent`、`formatBytes`、`formatStamp` 共享约定。`ZlibApiTester` 不再直接挂于 `App` 顶层，而是由 `ToolsPage` 作为“工具”页面承载；旧版 eAPI 只读接口发现与后端 `/api/zlib/*`、`/api/zlib/eapi*` 路径契约保持不变。同时新增的 `DownloadBar` 覆层复选框组件被首页、下载历史和书单详情页复用，`useDownloadedTokens` 通过翻页拉取近期下载历史构建 `token` 集合供 `CoverTile` 显示已下载标记，`useSelection` 则提供跨列的全选 / 反选 / 清除选择状态 Hook。本轮更新新增 `DownloadsPage` 用于持续查看队列快照，新增 `SettingsPage` 用于编辑下载目录与并发数，并把它们纳入主导航路由，使页面常驻挂载切换时不重复请求。文档同步补充书籍详情各字段的中文名称（内容类型、页数、丛书、IPFS CID 等）以及对窄屏时封面墙两列收一列的布局说明。

## 项目结构

当前相关文件位于前端 `src` 目录，按“布局 → 数据页 → 通用组件 → 网络层”分层组织：

| 路径 | 职责 |
|---|---|
| [App.tsx](file://frontend/src/App.tsx) | 定义 `NavKey`、导航项与 `Pane`，以 `panes` + `active` 驱动多标签切换，并依据 `pane.page` 决定渲染哪一页 |
| [AccountBar.tsx](file://frontend/src/AccountBar.tsx) | 顶栏：邮箱、密码、站点选择、Remix 凭据显示，以及登录 / 登出 / 保存设置 |
| [HomePage.tsx](file://frontend/src/HomePage.tsx) | 首页：普通搜索、全文搜索与推荐列表，并提供封面墙工具条 |
| [BooklistsPage.tsx](file://frontend/src/BooklistsPage.tsx) | 书单页：公共 / 我的书单搜索及封面墙预览 |
| [BooklistDetailPage.tsx](file://frontend/src/BooklistDetailPage.tsx) | 书单详情页：按页加载书单内的全部书籍，附带下载覆层按钮条 |
| [HistoryPage.tsx](file://frontend/src/HistoryPage.tsx) | 下载历史：分页、标题过滤、全选、批量下载配额展示，“加载下一页”按钮常驻列表底部 |
| [DownloadsPage.tsx](file://frontend/src/DownloadsPage.tsx) | 下载列表：不分页展示全部记录，带刷新与清除，运行期间每秒轮询 |
| [SettingsPage.tsx](file://frontend/src/SettingsPage.tsx) | 设置：编辑下载目录与并发数，GET / POST 走 `/api/settings` |
| [BookDetailPage.tsx](file://frontend/src/BookDetailPage.tsx) | 书籍详情：遍历站点全部 `property_*` 字段生成表格、关联推荐与下载入口 |
| [PlaceholderPage.tsx](file://frontend/src/PlaceholderPage.tsx) | 占位页，供“个人信息”“设置”等暂无内容路由使用 |
| [ToolsPage.tsx](file://frontend/src/ToolsPage.tsx) | 工具页：承载 `ZlibApiTester` 与 `ScriptRunner` |
| [DownloadBar.tsx](file://frontend/src/DownloadBar.tsx) | 下载覆层按钮条：全选 / 反选 + “下载选中”入队 |
| [useDownloadedTokens.ts](file://frontend/src/useDownloadedTokens.ts) | 拉取最近若干页下载历史，聚合 `bookKey` 成 `Set<string>` 用于“已下载”标记 |
| [useSelection.ts](file://frontend/src/useSelection.ts) | 选择状态 Hook，暴露 `toggle` / `applyTo` / `invert` / `clear` |
| [api.ts](file://frontend/src/api.ts) | 常量、信封类型、`zlibRequest`、参数缓存与图书辅助函数，含下载队列相关类型与工具 |
| [ZlibApiTester.tsx](file://frontend/src/ZlibApiTester.tsx) | API 测试面板，含核心组、额外组、字段表与旧 eAPI 折叠区 |
| [ScriptRunner.tsx](file://frontend/src/ScriptRunner.tsx) | 通过 `/api/scripts` + WebSocket 运行后台任务 |
| [web_api.py](file://web_api.py) | FastAPI 后端，提供 `/api/zlib/*`、`/api/settings`、`/api/scripts`、`/api/zlib/downloads*` 及脚本 WebSocket |

```mermaid
graph TB
    App["App 路由容器"]
    Nav["侧边导航"]
    Account["AccountBar 账户顶栏"]
    Pages["页面集合<br/>home / booklists / history / downloads / profile / settings / tools"]
    BookDetail["BookDetailPage"]
    BooklistDetail["BooklistDetailPage"]
    History["HistoryPage"]
    Downloads["DownloadsPage"]
    Settings["SettingsPage"]
    Tools["ToolsPage"]
    Tester["ZlibApiTester"]
    Runner["ScriptRunner"]
    ApiLayer["api.ts 常量与请求封装"]
    DownloadMgr["/api/zlib/downloads*"]
    Backend["web_api.py FastAPI"]

    App --> Nav
    App --> Account
    App --> Pages
    Pages --> BookDetail
    Pages --> BooklistDetail
    Pages --> History
    Pages --> Downloads
    Pages --> Settings
    Pages --> Tools
    Tools --> Tester
    Tools --> Runner
    Account --> ApiLayer
    BookDetail --> ApiLayer
    BooklistDetail --> ApiLayer
    History --> ApiLayer
    Downloads --> ApiLayer
    Settings --> ApiLayer
    Tester --> ApiLayer
    Runner --> ApiLayer
    ApiLayer --> Backend
    ApiLayer --> DownloadMgr
```

**图表来源**
- [App.tsx:1-177](file://frontend/src/App.tsx#L1-L177)
- [ToolsPage.tsx:1-16](file://frontend/src/ToolsPage.tsx#L1-L16)
- [api.ts:1-188](file://frontend/src/api.ts#L1-L188)

## 核心组件

### api.ts 提供的共享约定

`api.ts` 仍是所有前方面板共用底层网络约定的唯一入口，本轮更新新增了下载队列相关的协议类型与多个辅助请求和格式化函数：

| 内容 | 类型与默认值 | 用途 |
|---|---|---|
| `API_BASE` | 字符串，`http://127.0.0.1:8000` | 所有 HTTP 接口基础地址 |
| `WS_BASE` | 字符串，`ws://127.0.0.1:8000` | WebSocket 脚本通信基础地址 |
| `ZLIB_DOMAINS` | 只读三元组 `z-library.sk`、`z-lib.sk`、`1lib.sk` | Z-Library 域名选择列表 |
| `storedParam` / `saveParam` | 读写 `param_zlib_*` 键 | 缓存面板输入参数 |
| `zlibRequest` | `(path, params, init) => Promise<ZlibEnvelope>` | 构建 URL、合并请求头、解析响应或包装网络失败 |
| `authorNames` | 归一化 `authors` / `author` 字段 | 将数组、对象或分号分隔字符串转成作者名数组 |
| `bookKey` | 从 `url` 的 `/book/` 段提取标识 | 用作列表键与去重判断 |
| `formatSize` | 拼接扩展名与大小 | 结果元信息展示 |
| `QueueItem` | `{ link, filename_hint? }` | 单条下载入队条目 |
| `DownloadRecord` | `{ id, name, link, path, domain, status, bytes_done, bytes_total, error, created_at, finished_at }` | 持久化下载记录 |
| `DownloadList` | 继承 `ZlibEnvelope`，可选 `records`、`running`、`limit`、`download_dir` | 下载列表接口返回值 |
| `queueDownloads` | `(items, domain, subdir?) => Promise<ZlibEnvelope>` | POST `/api/zlib/download`，批量提交 |
| `fetchDownloads` | `() => Promise<DownloadList>` | GET `/api/zlib/downloads` |
| `clearDownloads` | `() => Promise<ZlibEnvelope>` | POST `/api/zlib/downloads/clear` |
| `STATUS_LABELS` | `Record<DownloadStatus, string>` | `queued` / `downloading` / `done` / `reused` / `failed` 中文映射 |
| `progressPercent` | `(record) => number` | 根据 `bytes_done` / `bytes_total` 计算进度百分比 |
| `formatBytes` | `(value: number) => string` | 格式化为 B / KB / MB / GB |
| `formatStamp` | `(raw: string) => string` | 清洗 `T` 的时间戳 |

`DownloadStatus` 枚举限定为 `'queued' | 'downloading' | 'done' | 'reused' | 'failed'`。`DownloadRecord` 中的 `created_at` / `finished_at` 采用 ISO 形式时间字符串，由 `formatStamp` 处理为可读时间；`status === 'done'` 或 `'reused'` 时 `progressPercent` 直接返回 100，未上报字节数时返回 0。

`ZlibEnvelope` 是后端返回的统一信封，至少包含 `ok`；错误时包含 `error.code`、`error.message` 与 `error.http_status`。成功时还会追加 `domain`、`transport`、`used_browser`、`waf_solved`、`last_status`、`items`、`total`、`page` 等诊断字段。其中 `last_status` 表示最后一次后端交互对应的 HTTP 状态码，配合旧 eAPI 等更底层的传输链路做排障。新引入的 `QueueItem`、`DownloadRecord`、`DownloadList`、`DownloadStatus` 类型专门承接下载入队与下载列表接口的数据结构。

```mermaid
flowchart TD
    Caller["调用方组件"]
    Builder["URLSearchParams<br/>拼接 path 与参数"]
    Fetcher["fetch API 基地址"]
    Parser["JSON 解析"]
    ErrorAdapter["非 OK 响应包装为信封"]
    Result["ZlibEnvelope"]

    Caller --> Builder --> Fetcher --> Parser --> ErrorAdapter --> Result
    Fetcher -->|网络异常| ErrorAdapter
    Parser -->|不是 JSON| ErrorAdapter
```

**图表来源**
- [api.ts:21-59](file://frontend/src/api.ts#L21-L59)

### App 与路由分发

`App` 声明了 `NavKey = 'home' \| 'booklists' \| 'history' \| 'downloads' \| 'profile' \| 'settings' \| 'tools'` 与 `PaneKind = NavKey | 'book' | 'booklist'`，用 `NAV` 维护侧边导航项，用 `panes` + `active` 保持多页签栈而非单一页面状态。`current` 由 `panes.find(key === active)` 得到，`isDetail = current.page === 'book' || current.page === 'booklist'` 控制是否渲染返回按钮；`navOf(pane)` 让处于详情标签的侧边高亮回退到其 `from` 源页。`tokenFromUrl(url)` 从传入 `url` 中提取 `/book/` 之后第 1 段作为书籍 ID，`openBook` / `openBooklist` 负责把外部跳转转换为带 `arg` 的 `Pane`，`searchAuthor` 把作者名转成 `author:xxx` 查询词并刷新 `home` 页且递增 `seed.nonce` 触发重新搜索。`changeDomain` 会写回 `localStorage` 中的 `domain` 键，保持跨页面一致。

本轮路由分支覆盖了 `downloads`、`profile` 与 `settings`：`renderPane` 在 `page === 'downloads'` 时渲染 `DownloadsPage` 并传递 `logged` 与 `pane.key === active`，在 `settings` 时渲染 `SettingsPage`，其余保留 `PlaceholderPage`。这种处理方式让新的下载列表与设置界面可以直接参与标签切换，同时保证未来完善这两个功能时只需替换对应分支的组件实现。

注意：原 `SettingsPanel` 已不在 `App` 中直接渲染；其职责已由 `AccountBar` 承担（邮箱、密码与 `.env` 设置保存）。新的“下载列表”导航项走 `DownloadsPage`，而“个人信息”仍由 `PlaceholderPage` 占位，仅“设置”由 `SettingsPage` 接管表单交互。

**小节引用来源**
- [App.tsx:1-177](file://frontend/src/App.tsx#L1-L177)

### 账户顶栏 AccountBar

`AccountBar` 承担以下职责：

- 挂载后调用 `GET /api/settings` 填充邮箱、密码、`remix_userid`、`remix_userkey`；失败时显示“读取本地配置失败”提示。
- 支持切换密码可见性。
- “站点”下拉来自 `ZLIB_DOMAINS`，修改后通过 `onDomainChange` 通知父级。
- “登录”调用 `POST /api/zlib/login`，成功后把 `{ ok, domain, transport, remix_userid, ... }` 传给 `onLoginState(true, payload)`，并显示成功提示；失败则调用 `onLoginState(false, null)` 并显示失败消息。
- “登出”调用 `POST /api/zlib/logout` 并清空本地登录态。
- “保存设置”把当前表单序列化为 JSON 提交到 `POST /api/settings`，成功提示“已写入 .env”。

它不经过 `zlibRequest`，而是直接使用 `API_BASE` 发出原生 fetch 请求，因为需要处理纯 JSON 与 `.env` 文本这类非信封协议。

**小节引用来源**
- [AccountBar.tsx:1-177](file://frontend/src/AccountBar.tsx#L1-L177)

### HomePage：首页搜索与封面墙工具条

`HomePage` 接收 `domain`、`logged`、`seed` 与回调，内部管理搜索模式（普通 / 全文）、短语匹配、关键词、格式、语言、年份范围等过滤器。

关键行为：

- 初次进入且已登录时，按 `domain` 调用 `GET /api/zlib/recommended?limit=24`，并把结果放入 `source === 'recommended'`。
- 搜索时统一走 `describe(payload)`：成功清空状态条，失败拼接 `error.code` + `HTTP last_status` + 消息；空结果设置“没有匹配结果。”提示。
- 普通搜索发 `GET /api/zlib/search`，全文搜索发 `GET /api/zlib/fulltext`（带 `words=true` 或 `phrase=true`）。
- 从搜索结果中抽取 `payload.items ?? []`；未找到任何结果时给出明确提示。
- 若用户通过 `seed` 注入 `query`（如从作者搜索触发），组件会在 `useEffect` 中重置为普通模式并立即执行搜索。
- 新增 `reload()` 基于 `useDownloadedTokens` 的 `tokens.reload()`，刷新完成后根据 `source` 重新发起一次推荐或上次搜索。
- 新增 `refresh()` 按钮，允许用户在无结果时主动刷新推荐或重新搜索。

结果以 `CoverTile` 网格呈现，顶部先渲染一个 `DownloadBar`，然后才是 `.book-wall`。`DownloadBar` 的 `entries` 由 `tiles.map(...)` 产出，`selected={selected}` 透传 `useSelection` 的选择集，`onToggleAll={applyTo}`、`onInvert={invert}` 提供全选与反选语义，`busy={busy}` 禁用并发操作，`onResult={(message) => setStatus(message)}` 复用现有状态条。每个 `CoverTile` 同时传递 `selected`、`onToggle` 与 `downloaded={tokens.has(entry.key)}`，使勾选复选框、显示已下载标记与点击打开详情页三项交互在同一卡片内协作。

**小节引用来源**
- [HomePage.tsx:1-289](file://frontend/src/HomePage.tsx#L1-L289)

### BooklistsPage：书单搜索

`BooklistsPage` 负责公共/私有书单的检索：

- 初始搜索词为“文学”，`scope` 默认为 `public`。
- 调用 `GET /api/zlib/booklists?q=...&count=10&scope={public\|private}&domain=...`。
- `loadedFor` 守卫避免重复加载；结果存入 `items`，每项携带 `count`、`views`、`books_lazy` 封面预览。
- 点击书名跳转 `onOpenBooklist(entry.url)`；点击预览封面或作者跳转到 `onOpenBook` / `onAuthor`。
- 未登录时显示“请先在顶栏登录”，并使用 `queueMicrotask` 延迟加载以避免同步渲染抖动。

**小节引用来源**
- [BooklistsPage.tsx:1-126](file://frontend/src/BooklistsPage.tsx#L1-L126)

### BooklistDetailPage：书单详情

`BooklistDetailPage` 通过 `listUrl` 与 `page` 加载书单内全部书籍，本轮修复了对分类下拉误作“本书分类”的处理问题，并整体接入下载进度体系：

- 首次入参到达时调用 `GET /api/zlib/booklists/books?list_url=...&page=&domain=...`。
- 成功时 `setBooks(payload.items ?? [])`；无结果则提示“该书单暂时没有可显示的内容。”；失败时会清空 `books` 与选择状态。
- 提供手动“上一页”“下一页”按钮与“刷新”按钮，每行以 `CoverTile` 渲染，传 `downloaded={tokens.has(entry.key)}` 与 `onAuthor`。
- 组件拥有 `cancelled` / `alive` 标志，在 `useEffect` 返回清理函数时取消异步；并改用 `startedFor.current === ${listUrl}\|${page}` 记忆已完成的组合，使换页时可以安全重新获取。
- 载入成功时统一调用 `clear()` 清空选择状态，避免跨页残留。
- `books` 变化后通过 `useMemo` 生成 `tiles`，每条包含 `book`、`entry.key`（优先 `bookKey(book)`，否则退回 `${book.url ?? 'row'}-${index}`）与 `link`、`name`，随后交给 `<DownloadBar>` 和 `.book-wall` 复用。

**小节引用来源**
- [BooklistDetailPage.tsx:1-133](file://frontend/src/BooklistDetailPage.tsx#L1-L133)

### HistoryPage：下载历史与批量下载

`HistoryPage` 是历史数据的主界面，本轮移除了哨兵元素驱动的 `IntersectionObserver`，改为在列表尾部常驻“加载下一页”按钮，并接入下载覆层按钮条：

- 初始通过 `Promise.all` 并发拉取 `/api/zlib/history?page=1` 与 `/api/zlib/limits`，分别得到记录行与配额对象。
- 日期格式化函数 `toLocalStamp` 把 `MM.DD.YYYY` + `HH:mm` 转为 `YYYY-MM-DD HH:mm`。
- `visible` 基于 `titleFilter` 做客户端模糊筛选；`keyOf` 以 `download_url` 或 `url` 作为行键。
- `toggleAll` / `applyTo` 全选、`invert` 反选、`selected` 抽取 `{ link, filename_hint }` 供后端使用。
- 单行“下载”通过 `queueDownloads([{ link, filename_hint }], domain)` 入队，成功时输出加入队列编号。
- 列表末尾常驻一个 `loadMore` 按钮；当 `exhausted` 为真时不再显示该按钮。
- `exhausted` 的计算逻辑变为“新加载行数量小于 `PAGE_SIZE` 即视为到达末尾”；首次刷新把 `page` 置为 `1`，并把“之前追加的页收回”以保证每次刷新只做第一页。
- 顶部配额条计算 `percent = daily_amount / daily_allowed * 100`，并按 `source === 'eapi'` 标注配额数据来源。
- 整个列表区域上方插入 `<DownloadBar>`：`entries={entries}`、`selected`、`onToggleAll={applyTo}`、`onInvert={invert}`、`busy={busy}`、`note={<span>已加载 {rows.length} 条{exhausted ? '，已到末尾' : ''}</span>}`。

**小节引用来源**
- [HistoryPage.tsx:1-247](file://frontend/src/HistoryPage.tsx#L1-L247)

### BookDetailPage：书籍详情与字段采集

`BookDetailPage` 展示单个书籍的完整信息与推荐，本轮实现了对站点全部 `property_*` 行的遍历式采集与中文字段映射：

- 通过 `GET /api/zlib/book?book_id={token}&domain=...` 取得 `payload.book`。
- `HIDDEN_FIELDS` 排除 `url/name/authors/description/rating/download_url/cover/categories_url`，其余 `Object.entries(book)` 中 `value !== ''` 且非空的键值对以表格形式呈现。
- `LABELS` 定义了中文名称映射，包括 `content_type` → `内容类型`、`year` → `年份`、`edition` → `版本`、`publisher` → `出版社`、`language` → `语言`、`pages` → `页数`、`series` → `丛书`、`extension` → `格式`、`size` → `大小`、`categories` → `分类`、`isbn` → `ISBN`、`'ISBN, ASIN, ISSN'` → `ISBN/ASIN/ISSN`、`ipfs_cid` → `IPFS CID`、`ipfs_cid_blake2b` → `IPFS CID (Blake2b)`。未命中映射的键仍以原始属性名作为标签。
- 作者列表由 `authorNames` 归一化，每个作者名都是链接，点击后调用 `onAuthor(author)` 触发首页搜索。
- 下载通过 `POST /api/zlib/download` 入队，body 包含 `link`、`filename_hint`（截断至 60 字符）与 `domain`，成功时输出 `ids` 编号串与左侧下载列表入口提示。
- 关联推荐通过 `GET /api/zlib/eapi/similar?bookid=...&hashid=...` 获取，失败时给出“没有获取到关联推荐。”或 `error.code` + 消息提示。
- 封面区域使用 `<CoverTile book={book} size="lg" showMeta={false} downloaded={tokens.has(token)} />`，已下载判定来自 `useDownloadedTokens` 聚合的结果而非仅 `download_url`。
- 组件还维护 `loadedDomain` 与 `stale` 提示：切换站点时提醒当前页仍为上一个域的结果，需点击“刷新”重新获取。

**小节引用来源**
- [BookDetailPage.tsx:1-244](file://frontend/src/BookDetailPage.tsx#L1-L244)

### CoverTile 封面覆层交互

`CoverTile` 由首页、书单列表、书单详情、书籍详情等页面复用，其覆层交互规则如下：

| 位置 | 元素 | 行为 |
|---|---|---|
| 左上角 | 复选框 | 当消费端传入 `selected` 与 `onToggle` 时参与批量选中；只在首页、下载历史、书单详情页等需要多选语义处启用 |
| 右下角 | 已下载标记 | 由 `downloaded` 属性驱动；当为真时覆盖在封面右下角，用于区分“已有下载记录”与仅有描述信息的条目 |
| 整体 | 边框包围 | 卡片外层自带边框，点击整块区域（或通过 `onOpen` / `onAuthor` 回调）可进入书籍详情 |
| 中间偏下 | 书籍名称 | 超过宽度时换行，点击可能触发 `onOpen` 打开详情页 |

多个消费端传参的差异：`HomePage`、`BooklistsPage`、`BooklistDetailPage` 传 `showMeta=false` 且可选 `onOpen` / `onAuthor`；`BookDetailPage` 传 `size="lg"`、`showMeta=false`、`downloaded`。这一差异保证缩略图列表保持紧凑，而详情页用大尺寸卡片突出封面。

在窄屏下，封面墙由 CSS `grid` 的两列自动收缩为一列，使小屏幕上的封面与复选框仍可完整显示；在桌面端则展开为双列，从而在有限宽度内同时容纳选择控件与图片。

**小节引用来源**
- [HomePage.tsx:1-289](file://frontend/src/HomePage.tsx#L1-L289)
- [BooklistsPage.tsx:1-126](file://frontend/src/BooklistsPage.tsx#L1-L126)
- [BooklistDetailPage.tsx:1-133](file://frontend/src/BooklistDetailPage.tsx#L1-L133)
- [BookDetailPage.tsx:1-244](file://frontend/src/BookDetailPage.tsx#L1-L244)

### DownloadBar：覆层下载按钮条

`DownloadBar` 是本轮新增的通用下载覆层组件，被 `HomePage`、`HistoryPage` 与 `BooklistDetailPage` 共同消费：

| 道具 | 类型 | 作用 |
|---|---|---|
| `domain` | `ZlibDomain` | 传入后端域 |
| `entries` | `DownloadEntry[]` | 每项含 `key`、`link`、`name` |
| `selected` | `Set<string>` | 当前选中键集合 |
| `onToggleAll` | `(keys, next) => void` | 全选 / 全不选 |
| `onInvert` | `(keys) => void` | 对给定 key 集合反选 |
| `onResult` | `(message) => void` | 把入队结果转发到上层的状态条 |
| `busy` | `boolean` | 阻断并发操作 |
| `note` | `ReactNode` | 在按钮条右侧附加备注，例如“已加载 N 条，已到末尾” |

内部 `enqueue()` 把选中且非空 `link` 的条目映射为 `{ link, filename_hint: entry.name.slice(0, 60) }`；为空时提示“选中的条目里没有可用的下载入口。”，否则调用 `queueDownloads(items, domain)`。成功时输出“已加入下载队列 N 项，可在左侧「下载列表」查看进度”，并对被跳过（无下载入口）的项追加提示。按钮状态由 `disabled = busy \|\| working` 决定，按钮文案为“下载选中（M）”与“入队中…”。

**小节引用来源**
- [DownloadBar.tsx:1-89](file://frontend/src/DownloadBar.tsx#L1-L89)

### useDownloadedTokens：已下载标记的来源

`useDownloadedTokens(domain, logged)` 返回 `{ tokens, reload }`：

- `tokens` 为 `Set<string>`，成员为近期下载历史中书籍经 `bookKey` 规范化后的键。
- `reload()` 循环翻页 `MAX_PAGES = 3`，每页 `PAGE_SIZE = 50`；遇到 `!payload.ok` 提前中断，不足 `PAGE_SIZE` 也停止，最终把 `Set` 赋给状态。
- 首次 `logged` 变为真时才启动一次，用 `started.current` 防抖，并用 `queueMicrotask` 推迟到微任务，避免 effect 同步阶段改状态引发级联渲染；卸载时把 `alive` 置 false 防止收尾逻辑误写。
- 提供公开 `reload()`，供 `HomePage.refresh()` 与未来可能的刷新入口调用。

**小节引用来源**
- [useDownloadedTokens.ts:1-43](file://frontend/src/useDownloadedTokens.ts#L1-L43)

### useSelection：选择状态 Hook

`useSelection()` 返回 `{ selected, toggle, applyTo, invert, clear }`：

| 方法 | 行为 |
|---|---|
| `toggle(key, next)` | 对单个 key 增删 |
| `applyTo(keys, next)` | 对一组 key 统一添加或删除 |
| `invert(keys)` | 对一组 key 做按项翻转 |
| `clear()` | 清空 |

所有方法都基于 `prev` 派生 `new Set`，避免原地变更导致的比较失效。该 Hook 被 `HomePage`、`HistoryPage` 与 `BooklistDetailPage` 共同使用，三者因此可以一致地表达全选、反选与“对子集生效”的语义。

**小节引用来源**
- [useSelection.ts:1-42](file://frontend/src/useSelection.ts#L1-L42)

### PlaceholderPage：占位页面

`PlaceholderPage` 仅接受 `title` 并渲染标题占位区块，供“个人信息”“设置”等暂时未落地功能的路由使用。它不参与任何数据请求，使 `App` 可在新增导航项时先完成路由打通而不产生未定义渲染分支。“设置”目前已被 `SettingsPage` 替代，但 `profile` 仍由 `PlaceholderPage` 维持兼容。

**小节引用来源**
- [App.tsx:1-177](file://frontend/src/App.tsx#L1-L177)

### ToolsPage 与 ZlibApiTester

`ToolsPage` 是一个薄容器，按纵向间距排列 `ZlibApiTester` 与 `ScriptRunner`。`ZlibApiTester` 不再直接挂在 `App` 顶层，而是仅在“工具”导航被选中时出现，这使其具备明确的作用域：它是开发/运维人员的手动测试入口，而非业务主流程的一部分。

**小节引用来源**
- [ToolsPage.tsx:1-16](file://frontend/src/ToolsPage.tsx#L1-L16)
- [App.tsx:125-150](file://frontend/src/App.tsx#L125-L150)

### api.ts 的其他助手方法

除 `zlibRequest` 外，`api.ts` 还提供以下纯函数：

- `authorNames(book)`：兼容 `book.authors` 为字符串数组、对象数组或单数字符串三种形态，最终返回扁平非空数组。
- `bookKey(book)`：优先从 `book.url` 中提取 `/book/` 之后片段的首段 ID，再退回到 `book.id` 与原始 `href`。
- `formatSize(extension, size)`：两者均非空时以“· ”连接，否则返回非空部分。

这些方法被 `HomePage`、`BooklistsPage`、`BookDetailPage`、`BooklistDetailPage` 共同使用，避免各自实现字段解析差异。

**小节引用来源**
- [api.ts:77-115](file://frontend/src/api.ts#L77-L115)

## 架构总览

新架构让 `App` 成为唯一的页面调度中心，并以 `panes` 数组维护多页签状态，左侧固定导航，右侧主列渲染 `AccountBar` 加一个可滚动的 `page-scroll` 容器。数据页通过 props 接收 `domain`、`logged` 以及导航回调，自身通过 `zlibRequest` 直接与后端 `/api/zlib/*` 通信。下载进度相关的能力集中在 `api.ts`（`queueDownloads`、`fetchDownloads`、`clearDownloads`、`STATUS_LABELS`、`progressPercent`、`formatBytes`、`formatStamp`）、`DownloadBar`（覆层操作按钮）、`useSelection`（选择状态）与 `useDownloadedTokens`（已下载 token 集合）四个模块中。工具与脚本通过 `ToolsPage` 聚合，`ZlibApiTester` 仍承担核心按钮、额外按钮与旧 eAPI 发现的职责，但只在此上下文中渲染。

本轮新增两个常驻页面：`DownloadsPage` 以 `logged` 和 `active` 两个 props 控制登录提示与后台轮询开关，在活跃期间每隔 1 秒拉取一次下载快照；`SettingsPage` 在挂载时用 `queueMicrotask` 延迟拉取 `/api/settings`，并在保存时对并发数做 `1–100` 校验后再提交。两者都遵循同一模式：首次进入拉取状态，空闲时不轮询，切换到其他标签时 effect 清理结束所有定时器。

```mermaid
sequenceDiagram
    participant 用户 as "用户"
    participant 页面 as "数据页组件"
    participant 工具 as "api.ts zlibRequest"
    participant 后端 as "FastAPI 处理器"
    participant 客户端 as "ZlibClient"
    participant 目标 as "Z-Library 目标站点"

    用户->>页面: "输入关键词 / 点击按钮"
    页面->>工具: "zlibRequest(path, 参数)"
    工具->>后端: "拼接 API_BASE 与域名的 HTTP 请求"
    后端->>后端: "get_zlib_client 匹配域与凭据"
    后端->>客户端: "执行具体异步操作"
    客户端->>目标: "发出协议请求"
    目标-->>客户端: "返回数据或拦截响应"
    客户端-->>后端: "返回结果与诊断信息"
    后端-->>工具: "包含 ok、domain、transport、waf_solved、last_status 的 JSON"
    工具-->>页面: "ZlibEnvelope"
    页面->>页面: "更新 results / 列表 / 状态条"
```

**图表来源**
- [ZlibApiTester.tsx:150-230](file://frontend/src/ZlibApiTester.tsx#L150-L230)
- [api.ts:21-59](file://frontend/src/api.ts#L21-L59)
- [web_api.py:499-535](file://web_api.py#L499-L535)

## 详细组件分析

### 共享表单字段与按钮分组

`ZlibApiTester.tsx` 把所有输入统一收进 `fields` 字典，并以 `FIELD_KEYS` 列出字段名，用 `FIELD_LABELS` 描述显示名称，用 `PLACEHOLDERS` 提供部分字段的占位示例，用 `DEFAULTS` 给出搜索词、条数、书单关键词、页码和历史日期范围的初始值。这种设计让核心按钮、额外按钮以及旧 eAPI 参数表可以共用同批输入控件，避免重复书写状态同步逻辑。

其中历史端点的起始和结束日期默认使用 `2026-01-01`；搜索词默认使用“局外人”，条数默认 `5`，页码默认 `1`。新的 `eapiBookid`、`eapiHashid`、`eapiMessage`、`eapiOrder`、`eapiLimit`、`switchLanguage` 字段既向普通按钮暴露，也供旧 eAPI 参数表消费。

**小节引用来源**
- [ZlibApiTester.tsx:100-150](file://frontend/src/ZlibApiTester.tsx#L100-L150)

### 五个核心端点的交互流程

#### 登录与凭据校验

第 1 个按钮向后端发送 `POST /api/zlib/login`。这个端点会尝试从当前 `.env` 环境变量加载邮箱和密码并完成登录。成功后信封中会带有 `ok`、`domain`、`transport`、`waf_solved` 等诊断字段。前端把它作为登录卡片渲染，并展示返回的 `remix_userid`、遮蔽后的 `remix_userkey` 以及实际通道。

由于后端处理器会先检查凭据并抛出受控异常，登录失败通常会形成 `ok: false` 信封，其 `error.http_status` 反映后端定义的映射状态，例如凭据无效时使用 401。

#### 关键词搜索

第 2 个按钮向 `GET /api/zlib/search` 提交查询词、返回数量和扩展名过滤，同时支持语言和年份范围。后端分页对象序列化后以 `items` 数组形式返回，前端用 `asRecords(activePayload.items)` 抽取条目。每条书籍卡片可展示封面、作者、格式、体积、年份、语言和品质，并在有下载链接时提供复制入口。

#### 下载限额查询

第 3 个按钮调用 `GET /api/zlib/limits`，成功后显示今日剩余、已用 / 上限、数据来源和重置时间。当前实现只在 `activePayload.limits` 存在时才渲染额度卡片区域；如果后端未返回限制对象，该区域保持隐藏，而不是报错。

#### 书单搜索

第 4 个按钮调用 `GET /api/zlib/booklists`，支持公共书单和私有书单两种范围。搜索结果以 `items` 数组返回，每项包含书名、描述、封面、数量和浏览次数。书签链接可通过输入框手动粘贴，也可由后续书单取书操作回填。

#### 书单取书

第 5 个按钮调用 `GET /api/zlib/booklists/books`，传入书单链接或 ID 与页码。此操作没有填写书单链接时被禁用，防止无效请求。成功后再次以 `items` 数组呈现书籍卡片。

```mermaid
sequenceDiagram
    participant U as "用户"
    participant T as "ZlibApiTester"
    participant A as "api.ts"
    participant S as "/api/zlib/search"
    participant L as "/api/zlib/limits"
    participant B as "/api/zlib/booklists"
    participant E as "/api/zlib/booklists/books"

    U->>T: "填写参数"
    U->>T: "点击 关键词搜索"
    T->>A: "调用 GET /api/zlib/search"
    A-->>T: "返回 items 与诊断字段"
    U->>T: "点击 下载限额"
    T->>A: "调用 GET /api/zlib/limits"
    A-->>T: "返回 limits 对象"
    U->>T: "点击 书单搜索"
    T->>A: "调用 GET /api/zlib/booklists"
    A-->>T: "返回书单数组"
    U->>T: "点击 书单取书"
    T->>A: "调用 GET /api/zlib/booklists/books"
    A-->>T: "返回书单内书籍数组"
```

**图表来源**
- [ZlibApiTester.tsx:150-230](file://frontend/src/ZlibApiTester.tsx#L150-L230)
- [web_api.py:135-198](file://web_api.py#L135-L198)

### 额外端点：历史、全文搜索、书籍详情、私有书单与登出

这五个按钮位于核心按钮组的第二排，遵循完全相同的 `run` 调度函数，因此共享 `busy` 状态、状态条和结果卡片渲染逻辑。

| 后端端点 | 关键行为 | 结果展示方式 |
|---|---|---|
| `GET /api/zlib/history` | 以 `page`、`date_from`、`date_to` 分页取出下载历史，日期不符合 `YYYY-MM-DD` 时抛出配置错误 | 以 `items` 数组渲染，卡片中包含下载地址与复制按钮 |
| `GET /api/zlib/fulltext` | `words=true` 表示词模式，`phrase=true` 表示短语模式，其余入参与关键词搜索一致 | 以 `items` 数组渲染，结构与搜索结果卡片相同 |
| `GET /api/zlib/book` | 以 `book_id` 取书，返回值带 `book` 字段 | 无 `items`，也不满足 `limits`，因此渲染为完整原始 JSON 区块 |
| `GET /api/zlib/booklists?scope=private` | 等价于公共书单搜索，只是使用私有范围 | 仍以 `items` 数组渲染为书单卡片 |
| `POST /api/zlib/logout` | 关闭并清理当前客户端会话，返回登录状态 | 无 `items`，同样落入原始 JSON 区块 |

上述区别体现在模板末尾的判定条件中：只有 `items.length` 非空才渲染卡片，只有 `limits` 存在才渲染额度面板；当 `activePayload` 既不包含 `items` 也不包含 `limits` 时，才会显示整块原始 JSON，这样书籍详情、登出等窄接口依然可以查看完整返回值。

**小节引用来源**
- [ZlibApiTester.tsx:206-246](file://frontend/src/ZlibApiTester.tsx#L206-L246)
- [ZlibApiTester.tsx:403-429](file://frontend/src/ZlibApiTester.tsx#L403-L429)
- [web_api.py:301-379](file://web_api.py#L301-L379)

### 旧 eAPI 只读接口发现与参数转发机制

旧版 eAPI 走独立的 `Zlibrary` 客户端，由 `EAPI_READ_ONLY` 白名单控制哪些方法和参数可见。测试面板在挂载后立即请求 `GET /api/zlib/eapi`，拿到形如 `{ ok: true, endpoints: { name: [paramNames] } }` 的结构并放入 `catalog`。请求失败也不会阻断 UI，而是降级为空目录，使折叠区的“旧 eAPI 只读接口”仍可打开。

后端在 `zlib_eapi_catalog` 中把白名单转换为接口名到参数数组的映射，再在 `zlib_eapi(endpoint, request, domain)` 中执行校验：不在白名单中的 `endpoint` 一律返回 400，信封中 `code` 为 `config_error`，同时携带 `message` 与 `http_status`。

对于白名单内的接口，后端逐名字从 `request.query_params` 取参；如果值为空就跳过该参数，否则按 `INT_QUERY_PARAMS = {"page", "limit", "yearFrom", "yearTo", "count"}` 决定是否需要整数转换。调用成功后信封包含 `endpoint`、`domain`、`last_status`，并把 result 经 `redact_secrets` 脱敏后再返回。

前端在每个 eAPI 按钮点击时创建 `query` 对象，按顺序映射 `switch_language`、`order`、`page`、`limit`、`message`、`extensions`、`languages`、`yearFrom`、`yearTo`、`bookid`、`hashid` 十个来源。其中 `message` 优先采用 `eapiMessage`，再回退到通用的 `query`。只有非空值才会加入最终 URL 查询串，从而让无参数的接口只请求 `/api/zlib/eapi/{name}`。

DiamWall 浏览器校验拦截通常表现为 HTTP 513。`zlib_async` 会将这类非正常响应识别为 `WafBlocked`，并由 `web_api.py` 的 `zlib_failure` 包装成 `ok: false`、`code: "waf_blocked"`、`http_status: 原状态` 的回包；面板状态条会如实显示该 HTTP 状态，并在按钮标题下保留 `…` 等待标记。若该 endpoint 根本不在白名单中，则由 FastAPI 在更上游返回 400 的 `config_error`，面板同样会在状态条和原始 JSON 中体现。

**小节引用来源**
- [web_api.py:40-83](file://web_api.py#L40-L83)
- [web_api.py:389-436](file://web_api.py#L389-L436)
- [ZlibApiTester.tsx:136-145](file://frontend/src/ZlibApiTester.tsx#L136-L145)
- [ZlibApiTester.tsx:247-299](file://frontend/src/ZlibApiTester.tsx#L247-L299)

### 状态流转与时序

```mermaid
stateDiagram-v2
    [*] --> 空闲
    空闲 --> 进行中 : "任一测试按钮启用"
    进行中 --> 已完成 : "获得 ZlibEnvelope"
    进行中 --> 已完成 : "网络请求抛出异常"
    已完成 --> 空闲 : "点击下一个按钮"
    进行中 --> 空闲 : "finally 清理 busy"
```

**图表来源**
- [ZlibApiTester.tsx:150-190](file://frontend/src/ZlibApiTester.tsx#L150-L190)

### 与各数据页的请求对应关系

| 页面 | 主要后端路径 | 关键入参 | 结果呈现 |
|---|---|---|---|
| `HomePage` | `/api/zlib/recommended` | `domain`, `limit` | 推荐封面墙 |
| `HomePage` | `/api/zlib/search` | `q`, `count`, `extensions`, `langs`, `year_from`, `year_to`, `exact` | 搜索结果卡片 |
| `HomePage` | `/api/zlib/fulltext` | `q`, `words` / `phrase`, 同上过滤 | 全文搜索结果卡片 |
| `HomePage` | `/api/zlib/history` | `page`, `domain` | 仅用于拉取已下载 token 集合，不直接展示 |
| `BooklistsPage` | `/api/zlib/booklists` | `q`, `count`, `scope`, `domain` | 书单列表 + 预览封面墙 |
| `BooklistDetailPage` | `/api/zlib/booklists/books` | `list_url`, `page`, `domain` | 分页书籍卡片 |
| `HistoryPage` | `/api/zlib/history` | `page`, `date_from`, `date_to`, `domain` | 分页表格 + 全选 |
| `HistoryPage` | `/api/zlib/limits` | `domain` | 顶部配额条 |
| `HistoryPage` | `/api/zlib/download` | `items[]`, `domain` | 返回 `ids`、`queued`、`limit` |
| `BookDetailPage` | `/api/zlib/book` | `book_id`, `domain` | 详情字段表 + 推荐 |
| `BookDetailPage` | `/api/zlib/eapi/similar` | `bookid`, `hashid` | 关联推荐卡片 |
| `BookDetailPage` | `/api/zlib/download` | `link`, `filename_hint`, `domain` | 返回 `ids` 编号串 |
| `DownloadsPage` | `/api/zlib/downloads` | — | `records`、`running`、`limit`、`download_dir` |
| `DownloadsPage` | `/api/zlib/downloads/clear` | — | 清理事后统计信封 |
| `SettingsPage` | `/api/settings` | — | 服务器配置快照 |
| `AccountBar` | `/api/settings` | — | 邮箱/密码/Remix 凭据 |
| `AccountBar` | `/api/zlib/login` | — | 登录态与诊断信封 |
| `AccountBar` | `/api/zlib/logout` | — | 清空本地登录态 |
| `ZlibApiTester` | 一组 `/api/zlib/*` + 旧 eAPI 目录 | 见上方按钮表 | 卡片 / 原始 JSON |

需要注意以下差异：

- `AccountBar` 不走 `zlibRequest`，而是直接使用 `API_BASE` 发起原生 fetch。
- `HistoryPage` 并发请求历史记录与限额，失败不会阻断另一方。
- `BooklistsPage`、`BooklistDetailPage`、`BookDetailPage`、`HistoryPage` 都在 `useEffect` 中做了 `alive` / `started` 守卫，避免卸载后异步写入状态。
- 书籍详情与登出属于无 `items` 响应，会落入原始 JSON 展示区块。
- 后端对超时、认证失败、配置错误以及 `WafBlocked`、`ParseFailed`、`NoProfileError`、`LoginFailed`、`ZlibConfigError`、`ZlibError` 等进行了结构化错误映射；`zlib_failure` 会根据异常映射 `status_code`，并把 `message` 与 `http_status` 一并放入信封。
- 旧 eAPI 在非白名单路径上立即返回 400 `config_error`，绕过 `zlib_call` 的常规超时与异常捕获。
- 旧 eAPI 的 `result` 会被 `redact_secrets` 递归处理，隐藏 `remix_userkey` 与 `password` 等敏感键。
- `/api/zlib/download` 支持两种写法：单条时 body 为 `{ link, filename_hint }`，批量时 body 为 `{ items: [{ link, filename_hint }, …] }`，返回 `{ ok, ids, queued, limit }`；`/api/zlib/downloads` 返回 `snapshot()` 的 `records`、`running`、`limit`、`download_dir`；`/api/zlib/downloads/clear` 返回清理完成后的统计。

**小节引用来源**
- [web_api.py:499-535](file://web_api.py#L499-L535)
- [web_api.py:84-198](file://web_api.py#L84-L198)
- [web_api.py:301-436](file://web_api.py#L301-L436)
- [ZlibApiTester.tsx:146-246](file://frontend/src/ZlibApiTester.tsx#L146-L246)

### 组件协作关系

```mermaid
classDiagram
    class App {
        +NavKey
        +panes
        +active
        +domain
        +logged
        +activate()
        +go()
        +openBook()
        +openBooklist()
        +searchAuthor()
        +changeDomain()
    }
    class AccountBar {
        +settings
        +reveal
        +busy
        +note
        +save()
        +login()
        +logout()
    }
    class HomePage {
        +mode
        +query
        +filters
        +books
        +loadRecommended()
        +runSearch()
        +refresh()
    }
    class BooklistsPage {
        +query
        +scope
        +lists
        +load()
    }
    class BooklistDetailPage {
        +listUrl
        +page
        +books
        +load()
    }
    class HistoryPage {
        +rows
        +limits
        +selected
        +refresh()
        +loadMore()
        +downloadOne()
    }
    class DownloadsPage {
        +records
        +running
        +limit
        +directory
        +status
        +busy
        +load()
        +clear()
    }
    class SettingsPage {
        +config
        +directory
        +concurrency
        +status
        +busy
        +load()
        +save()
    }
    class BookDetailPage {
        +token
        +book
        +similar
        +loadSimilar()
        +download()
    }
    class PlaceholderPage {
        +title
    }
    class ToolsPage {
        +domain
    }
    class ZlibApiTester {
        +domain
        +fields
        +results
        +run()
    }
    class ScriptRunner {
        +scripts
        +terminalLogs
    }
    class DownloadBar {
        +enqueue()
    }
    class ApiLayer {
        +API_BASE
        +WS_BASE
        +ZLIB_DOMAINS
        +zlibRequest()
        +storedParam()
        +saveParam()
        +authorNames()
        +bookKey()
        +formatSize()
        +queueDownloads()
        +fetchDownloads()
        +clearDownloads()
    }

    App --> AccountBar : "渲染"
    App --> HomePage : "渲染"
    App --> BooklistsPage : "渲染"
    App --> BooklistDetailPage : "渲染"
    App --> HistoryPage : "渲染"
    App --> DownloadsPage : "渲染"
    App --> SettingsPage : "渲染"
    App --> BookDetailPage : "渲染"
    App --> PlaceholderPage : "渲染"
    App --> ToolsPage : "渲染"
    ToolsPage --> ZlibApiTester : "承载"
    ToolsPage --> ScriptRunner : "承载"
    HomePage --> DownloadBar : "覆层按钮条"
    HistoryPage --> DownloadBar : "覆层按钮条"
    BooklistDetailPage --> DownloadBar : "覆层按钮条"
    BookDetailPage --> ApiLayer : "下载入队"
    AccountBar --> ApiLayer : "使用 API_BASE"
    HomePage --> ApiLayer : "使用 zlibRequest"
    BooklistsPage --> ApiLayer
    BooklistDetailPage --> ApiLayer
    HistoryPage --> ApiLayer
    DownloadsPage --> ApiLayer : "fetchDownloads / clearDownloads"
    SettingsPage --> ApiLayer : "GET/POST /api/settings"
    ZlibApiTester --> ApiLayer
    ScriptRunner --> ApiLayer
```

**图表来源**
- [App.tsx:1-177](file://frontend/src/App.tsx#L1-L177)
- [AccountBar.tsx:1-177](file://frontend/src/AccountBar.tsx#L1-L177)
- [HomePage.tsx:1-289](file://frontend/src/HomePage.tsx#L1-L289)
- [BooklistsPage.tsx:1-126](file://frontend/src/BooklistsPage.tsx#L1-L126)
- [BooklistDetailPage.tsx:1-133](file://frontend/src/BooklistDetailPage.tsx#L1-L133)
- [HistoryPage.tsx:1-247](file://frontend/src/HistoryPage.tsx#L1-L247)
- [DownloadsPage.tsx:1-136](file://frontend/src/DownloadsPage.tsx#L1-L136)
- [SettingsPage.tsx:1-131](file://frontend/src/SettingsPage.tsx#L1-L131)
- [BookDetailPage.tsx:1-244](file://frontend/src/BookDetailPage.tsx#L1-L244)
- [ToolsPage.tsx:1-16](file://frontend/src/ToolsPage.tsx#L1-L16)
- [DownloadBar.tsx:1-89](file://frontend/src/DownloadBar.tsx#L1-L89)
- [api.ts:1-188](file://frontend/src/api.ts#L1-L188)

## 下载列表页面

`DownloadsPage` 是本轮新增的队列快照页面，位于导航项 `['downloads', '下载列表']` 之下，由 `App.renderPane` 在 `page === 'downloads'` 时渲染，并依次向下传递 `logged` 与 `pane.key === active`。它不接收 `domain`，因为队列数据由后端统一维护。

页面内部持有六项状态：`records`（`DownloadRecord[]`）、`running`（正在运行的任务计数）、`limit`（当前并发上限）、`directory`（下载目录）、`status`（状态提示）与 `busy`（锁定）。`load` 通过 `fetchDownloads()` 拉取 `DownloadList`，若 `!payload.ok` 则把 `error.code` 与 `error.message` 拼接到状态提示并提前返回；否则把 `records`、`running`、`limit`、`download_dir` 按 `Number` / `String` 强转写入状态，保证后续 UI 渲染稳定。

渲染阶段按“头部 → 摘要行 → 登录提示 → 状态条 → 数据表格 / 空状态”的顺序输出：

- 头部含 `<h2>下载列表</h2>` 以及“刷新”“清除下载记录”两个按钮；`clear` 在开始时置 `busy`，调用 `clearDownloads()` 成功后把 `payload.removed` 与 `payload.running` 解析出来，输出类似“已清除 X 条记录；Y 项仍在下载未清除；本地文件不受影响。”的消息，失败则回显错误编码与消息，`finally` 恢复 `busy`。
- 摘要行显示“并发上限 `{limit}` · 下载中 `{running}` · `{records.length}` 条记录”，当 `directory` 非空时追加“目录 `{directory}`”。
- 未登录时显示提示“尚未登录，这里显示的是本机已有的下载记录。”，表明该页面始终能读取磁盘归档的本地下载记录，不限于已登录会话下的运行期队列。
- 数据表格表头为“编号、状态、文件名、完整路径、进度、时间”。每行的 `key` 是 `record.id`；`failed` 状态行加上 `bad` 类用于高亮；`name` 为空时显示“(未命名)”；`error` 非空时在文件名单元格下方渲染 `.err` 段落；`path` 单元格使用 `title` 显示完整路径，空时显示“—”；进度条通过内联 `width: progressPercent(record)%` 渲染，旁边显示“`{progressPercent}% · {formatBytes(bytes_done)}`”，并在 `bytes_total` 非空时追加 ` / {formatBytes(bytes_total)}`；时间列用 `formatStamp(created_at)` 显示创建时间，`finished_at` 非空时在 `title` 中给出“完成于 {时间}”。
- 没有记录时渲染 `.empty` 区块，引导用户在首页、书单详情或下载历史里勾选书籍再点击“下载选中”即可入队。

轮询生命周期由两个 effect 共同构成：第一个 effect 监听 `active`，只在页面活跃时通过 `queueMicrotask` 延迟调用 `load`，并在 cleanup 中把 `alive` 置 false；第二个 effect 监听 `running`，只要后端报告有运行中任务就用 `window.setInterval` 每 `POLL_MS = 1000` 毫秒重试 `load`，并在清理时 `clearInterval`。这样可以在任务进行中自动刷新进度，同时空闲时避免周期性请求消耗资源，之后完全交由用户点击“刷新”按钮主动拉取。

### 后端持久化链路与 `DownloadManager`

下载记录的存储由 `zlibrary_download_store.py` 负责，数据库文件为 `downloads.sqlite3`，默认放在 `output/` 目录下：

| 函数 | 职责 |
|---|---|
| `get_download_db_path(root_dir=None)` | 拼装数据库路径，目录不存在时创建 |
| `_connect(db_path)` | 建立 `sqlite3.Row` 工厂连接并建表 |
| `insert_download(db_path, **fields)` | 插入一条排队中的下载并返回自增 `id` |
| `update_download(db_path, record_id, **fields)` | 按列名过滤后更新某条记录，未知键被忽略 |
| `fetch_downloads(db_path, statuses=None)` | 按 `id DESC` 倒序返回全部记录，可按状态过滤 |
| `clear_finished_downloads(db_path)` | 删除非活动状态记录，返回删除数量 |
| `count_active_downloads(db_path)` | 统计当前活动任务数 |

常量 `ACTIVE_STATUSES = ("queued", "downloading")` 与 `FINISHED_STATUSES = ("done", "reused", "failed")` 定义了两个状态簇，`_DEFAULTS` 确保 `bytes_done` 与 `bytes_total` 在未上报时为 `0`，避免出现空串导致前端排序与比较异常。

`zlibrary_download_manager.py` 中的 `DownloadManager` 在初始化时接收 `resolve_client`、`db_path` 与 `limit`；`set_limit(value)` 可动态调整并发阈值。`enqueue(items, *, subdir="", domain="")` 会把条目逐个登记到数据库，随后启动异步任务；任务通过 `mark_interrupted()` 与 `_tasks` 集合跟踪完成情况，`_run(record_id, link, hint, subdir, domain)` 负责实际下载并调用进度回调。`_quota_exhausted(client)` 在配额耗尽时中止本次批次。`snapshot()` 返回 `records`、`running`、`limit`、`download_dir` 组成的字典，是 `/api/zlib/downloads` 的直接返回值。`clear_finished()` 委托给 `store.clear_finished_downloads(self.db_path)` 并返回移除量。`wait_all()` 与 `shutdown()` 用于协程生命周期收尾。

Web 层由 `web_api.py` 暴露三个接口：`POST /api/zlib/download`（`zlib_download`）创建下载任务并返回编号；`GET /api/zlib/downloads`（`zlib_downloads`）调用 `manager.snapshot()`；`POST /api/zlib/downloads/clear`（`zlib_downloads_clear`）调用 `manager.clear_finished()`。`_download_manager(request)` 负责懒加载实例，缺失时用 `load_zlibrary_env()["download_concurrency"]` 初始化。另外还有一个 `GET /api/zlib/download/directory`（`zlib_download_directory`）返回 `download_dir` 的实际解析结果与 `configured` 标记，可用于前端显示当前落盘位置。

```mermaid
sequenceDiagram
    participant 页面 as "DownloadsPage"
    participant 前端 as "api.ts fetchDownloads"
    participant 后端 as "web_api.py"
    participant 管理器 as "DownloadManager"
    participant 存储 as "SQLite"

    页面->>前端: "fetchDownloads()"
    前端->>后端: "GET /api/zlib/downloads"
    后端->>管理器: "snapshot()"
    管理器->>存储: "fetch_downloads(statuses=活动状态)"
    存储-->>管理器: "全部下载记录"
    管理器-->>后端: "{ records, running, limit, download_dir }"
    后端-->>前端: "DownloadList 信封"
    前端-->>页面: "records / running / limit / download_dir"
    页面->>页面: "绘制进度条与状态标签"

    页面->>前端: "clearDownloads()"
    前端->>后端: "POST /api/zlib/downloads/clear"
    后端->>管理器: "clear_finished()"
    管理器->>存储: "clear_finished_downloads()"
    存储-->>管理器: "删除数量"
    管理器-->>后端: "removed / running"
    后端-->>前端: "{ ok, removed, running }"
    前端-->>页面: "状态提示"
```

**图表来源**
- [DownloadsPage.tsx:1-136](file://frontend/src/DownloadsPage.tsx#L1-L136)
- [api.ts:153-188](file://frontend/src/api.ts#L153-L188)
- [web_api.py:499-535](file://web_api.py#L499-L535)
- [zlibrary_download_store.py:1-119](file://zlibrary_download_store.py#L1-L119)
- [zlibrary_download_manager.py:63-224](file://zlibrary_download_manager.py#L63-L224)

## 设置页面

`SettingsPage` 提供下载目录与并发下载的编辑界面，独立于 `AccountBar` 中处理邮箱/密码/Remix 凭据的部分，由 `App.renderPane` 在 `page === 'settings'` 时渲染。

其运行时配置模型 `ServerConfig` 包含 `email`、`password`、`remix_userid`、`remix_userkey`、`domain`、`download_dir`、`download_concurrency`，而本地临时表单只维护 `config`（服务器返回的全部快照）、`directory`、`concurrency`、`status`、`busy` 五者。`CONMIN = 1` 与 `CONMAX = 100` 约束并发取值区间。

`load` 通过原生 fetch 调用 `${API_BASE}/api/settings`，成功后把返回对象写入 `config`，并把 `download_dir` 与 `download_concurrency` 转换成字符串分别填入两处输入框；失败时把异常信息写入 `status`，无论成功失败都会在 `finally` 中还原 `busy`。与 `DownloadsPage` 一致，effect 使用 `queueMicrotask` 把首次加载推送到微任务，并用 `alive` 标志防止清理后继续写入。

`save` 的流程相对严格：先把 `concurrency` 转为 `Number`，若非有限数字或超出 `[1, 100]`，只写入状态提示并提前返回；随后把 `config.email`、`config.password`、`config.remix_userid`、`config.remix_userkey`、`directory.trim()`、`Math.trunc(concurrency)` 打包成 `{ zlibrary_email, zlibrary_password, zlibrary_remix_userid, zlibrary_remix_userkey, zlibrary_download_dir, zlibrary_download_concurrency }` 以 `application/json` 提交到 `POST /api/settings`。服务端成功响应的约定是 `response.ok && payload.status === 'ok'`，此时前端组装提示信息，写出“已保存。并发 {number}；目录为 {directory}”或在 `directory` 为空时写“目录留空，将写入 output/zlibrary”，最后重新调用 `load` 刷新本地状态。失败路径分两种：响应体不含 `status === 'ok'` 时输出“保存失败：HTTP {status}”，try/catch 捕获的网络异常输出“保存请求失败：{message}”。

页面渲染顺序为：标题行（“设置” + “刷新”“保存设置”按钮）、`filters` 区域内的两组字段、一行灰色说明、以及可选的 `notice` 状态条。说明文本明确提示“并发数对下一次入队生效，已在下载的任务不受影响。账户与站点在顶栏设置。”这一点很重要：`zlibrary_download_manager.py` 的 `DownloadManager.__init__` 接收的 `limit` 只有在下次新建管理器或调用 `set_limit` 时才生效，正在执行的协程不会被实时切断，因此 `save` 不会立刻打乱正在进行中的任务。

后端在 `EnvConfigModel` 中解析 `zlibrary_download_dir` 与 `zlibrary_download_concurrency`，再通过 `clamp_concurrency(config.zlibrary_download_concurrency)` 收敛到合法范围，随后写回 `.env` 中的 `ZLIBRARY_DOWNLOAD_DIR`，并通过 `client.set_download_dir(...)` 更新当前 Z-Library 客户端实例。对下载并发数而言，`/api/zlib/download` 处理器会在入队前重新 `set_limit(load_zlibrary_env()["download_concurrency"])`，从而把最新的配置应用到下一条任务。

```mermaid
flowchart TD
    Load["GET /api/settings"] --> Parse["解析 ServerConfig"]
    Parse --> FillDir["写入 directory"]
    Parse --> FillConc["写入 concurrency"]
    FillDir --> Ready["表单就绪"]
    FillConc --> Ready
    Ready --> Save["POST /api/settings"]
    Save --> Validate{"并发 1–100 ?"}
    Validate -- "否" --> MsgBad["提示范围错误"]
    Validate -- "是" --> Send["序列化并发送 JSON"]
    Send --> Resp{"response.ok && status === 'ok' ?"}
    Resp -- "否" --> MsgErr["提示 HTTP 错误"]
    Resp -- "是" --> MsgOk["提示已保存并发数与目录"]
    MsgOk --> Refresh["重新 load"]
    MsgBad --> Ready
    MsgErr --> Ready
```

**图表来源**
- [SettingsPage.tsx:1-131](file://frontend/src/SettingsPage.tsx#L1-L131)
- [web_api.py:270-313](file://web_api.py#L270-L313)

## 依赖关系分析

当前前端的依赖集中在五类：

1. **Z-Library HTTP 接口**：由数据页通过 `api.ts` 统一请求，覆盖推荐、搜索、书单、书单详情、下载历史、限额、书籍详情、下载、下载列表与下载清理。
2. **运行时设置接口**：由 `AccountBar` 与 `SettingsPage` 同步读取和保存。
3. **旧 eAPI 只读目录**：由 `ZlibApiTester` 在挂载时动态发现。
4. **脚本定义与 WebSocket 通道**：由 `ScriptRunner` 拉取脚本元信息并以流式输出驱动任务。
5. **下载队列快照**：由 `DownloadsPage` 通过 `api.ts` 的 `fetchDownloads` / `clearDownloads` 与后端 `/api/zlib/downloads*` 同步。

```mermaid
graph TB
    subgraph "前端"
        A["api.ts"]
        AB["AccountBar.tsx"]
        HP["HomePage.tsx"]
        BP["BooklistsPage.tsx"]
        BDP["BooklistDetailPage.tsx"]
        HYP["HistoryPage.tsx"]
        DP["DownloadsPage.tsx"]
        SP["SettingsPage.tsx"]
        BDtP["BookDetailPage.tsx"]
        TP["ToolsPage.tsx"]
        TA["ZlibApiTester.tsx"]
        SR["ScriptRunner.tsx"]
        DB["DownloadBar.tsx"]
        UD["useDownloadedTokens.ts"]
        US["useSelection.ts"]
    end
    subgraph "后端 FastAPI"
        H1["/api/zlib/recommended"]
        H2["/api/zlib/search"]
        H3["/api/zlib/limits"]
        H4["/api/zlib/booklists"]
        H5["/api/zlib/booklists/books"]
        H6["/api/zlib/history"]
        H7["/api/zlib/fulltext"]
        H8["/api/zlib/book"]
        H9["/api/zlib/download"]
        HB["/api/zlib/downloads"]
        HC["/api/zlib/downloads/clear"]
        HE["/api/zlib/eapi"]
        HEp["/api/zlib/eapi/{endpoint}"]
        S1["/api/settings"]
        SD["/api/zlib/download/directory"]
        S2["/api/scripts"]
        W1["/api/ws/run/{script_id}"]
    end

    AB --> A
    HP --> A
    BP --> A
    BDP --> A
    HYP --> A
    DP --> A
    SP --> A
    BDtP --> A
    HYP --> DB
    HP --> DB
    BDP --> DB
    DB --> A
    HP --> UD
    BDtP --> UD
    HYP --> US
    HP --> US
    BDP --> US
    TP --> TA
    TA --> A
    SR --> A
    A --> H1
    A --> H2
    A --> H3
    A --> H4
    A --> H5
    A --> H6
    A --> H7
    A --> H8
    A --> H9
    A --> HB
    A --> HC
    A --> HE
    A --> HEp
    AB --> S1
    SP --> S1
    DP --> HB
    DP --> HC
    SR --> S2
    SR --> W1
```

**图表来源**
- [api.ts:1-188](file://frontend/src/api.ts#L1-L188)
- [ZlibApiTester.tsx:146-299](file://frontend/src/ZlibApiTester.tsx#L146-L299)
- [AccountBar.tsx:1-177](file://frontend/src/AccountBar.tsx#L1-L177)
- [ScriptRunner.tsx:1-120](file://frontend/src/ScriptRunner.tsx#L1-L120)
- [web_api.py:107-436](file://web_api.py#L107-L436)
- [web_api.py:499-600](file://web_api.py#L499-L600)

## 性能与可用性考量

当前实现已经具备几个可用的特性：

- 所有按钮共享 `busy` 状态，避免重复并发请求，无论是核心按钮还是额外按钮。
- 每次请求都会等待完整响应后再清空忙碌状态。
- 失败路径包括网络异常、非 OK 响应和非 JSON 响应，不会抛出未处理异常。
- 参数保存在 `localStorage` 中，键按 `param_zlib_*` 生成，刷新后仍可恢复最近查询条件。
- 旧 eAPI 目录通过 `useEffect` 懒加载，即使后端不可用也会安全降级为空目录。
- `useEffect` 中普遍使用 `alive` / `started` / `cancelled` 守卫，避免卸载后异步改状态引起警告。
- 下载历史通过“加载下一页”常驻按钮分页加载，单次默认 `PAGE_SIZE = 50`。
- `Home` 页推荐只按 `domain` 加载一次，不同站点间会触发重新加载；`HistoryPage.refresh()` 只取第一页，避免无限追加。
- 已下载标记按最多翻 3 页（150 条）历史聚合 `bookKey`，避免全量拉取历史造成首帧卡顿。
- `DownloadBar.enqueue()` 使用局部 `working` 状态单独控制“入队”按钮，不影响全局 `busy`，因此在 `busy` 状态下仍可触达下载能力。
- 下载列表、下载计数、剩余额度均来自后端返回的 `records`、`running`、`limit` 等快照字段，无需前端自行维护进度。
- `DownloadsPage` 只在页面活跃时启动轮询，任务结束后自动停止周期任务。
- `SettingsPage` 通过 `queueMicrotask` 避免 effect 同步阶段写入状态引发的级联渲染；`clearFinishedDownLoads` 只删非活动状态记录，不干扰运行中任务。
- `formatBytes` 采用 1024 进制单位换算，`progressPercent` 对已完成任务恒返 100%，空 `bytes_total` 返回 0，不会出现 NaN 或负进度。
- `App` 的 `renderPane` 对 `downloads`、`settings` 等新增分支直接返回真实组件，其余 `profile` 仍走 `PlaceholderPage`，新路由可用但不产生额外请求。

仍需注意以下几点：

- `API_BASE` 与 `WS_BASE` 目前固定为 `127.0.0.1:8000`，跨设备调试需修改这两个常量。
- `busy` 是单个操作标记，当前设计不允许并行比较多个端点。
- `ZlibApiTester` 的状态条只显示最近一个结果，无法保留多个历史请求的记录。
- 搜索、书单、历史和全文搜索会一次性把整个结果对象作为“原始 JSON”呈现，若后端返回较大数据，控制台视图仍可能较占内存。
- `waf_solved`、`last_status`、`transport` 等字段属于诊断字段，若某些后端分支未填充，会显示默认值而非必填数据。
- eAPI 按钮数量随后端 `EAPI_READ_ONLY` 变化，大量接口会增加 DOM 节点数量。
- `eapiMessage` 与通用 `query` 共用同一个输入字段，使用前应当确认意图。
- `ToolsPage` 中的 `ZlibApiTester` 与 `ScriptRunner` 在同一页面纵向堆叠，若测试频繁会占用较多垂直空间。
- `PlaceholderPage` 目前没有任何交互，`profile` 页面的路由虽已可用，但暂未接管个人资料管理。
- 下载历史采用客户端模糊筛选，全部行在内存中维护，数据量增长后应考虑服务端排序与索引。
- 下载入队的 `subdir` 与 `filename_hint` 均为可选字符串，若前端未传 `filename_hint`，文件名后缀将由后端决定。
- `DownloadBar` 会按 `entries` 长度计算“已加载 X 条”，但它不感知分页，因此只反映当前已渲染的行。
- `useDownloadedTokens` 只按 `logged` 触发一次轮询，切换站点时需要重新登录或在后续版本显式 `reload()`。
- `DownloadsPage` 未登录时可正常显示本地归档记录，这是预期行为，但若前端想区分“本地归档”与“会话队列”需要扩展 `status` 提示。
- `SettingsPage` 的并发校验发生在本地，不依赖服务端，二者不一致时会提示 `1–100` 范围，但最终值仍会被 `clamp_concurrency` 二次收敛。
- `DownloadsPage` 在 `setting.download_dir` 为空时不会自动补齐 `output/zlibrary`，该默认值仅出现在保存成功后的文案提示中；真正生效的默认路径由后端 `resolve_download_dir` 决定。
- 由于轮询间隔为 1 秒，长时间停留在下载列表时会产生持续的 `/api/zlib/downloads` 请求，适合短时使用，不适合常驻后台挂机。

## 故障排查

| 现象 | 可能原因 | 排查方向 |
|---|---|---|
| 所有按钮请求失败 | `api.ts` 中的 `API_BASE` 与实际后端端口不一致 | 确认 FastAPI 启动地址 |
| 状态条“503 求解”大于 0 | 目标站点触发了防御逻辑 | 结合 `通道` 和 `已降级到浏览器通道` 一起判断 |
| 状态条 HTTP 为 0 | 浏览器 `fetch` 发生网络异常 | 检查 CORS、后端进程和健康状态 |
| 下载次数为 0 | 服务端诊断未填充对应字段 | 对照 `ZlibEnvelope` 契约，确认后端版本 |
| 账号顶栏读取配置失败 | `/api/settings` 不可达 | 检查后端是否已启动 |
| 登录后“站点”仍为默认值 | `changeDomain` 未写回 `localStorage` | 确认 `saveParam('domain', next)` 被调用 |
| 首页始终显示推荐而非搜索 | `seed.nonce` 未递增或未触发 effect | 检查 `searchAuthor` 是否更新 `seed` |
| 书单页空数据 | `q` 为空或后端无匹配 | 先填入书单关键词再搜索 |
| 书单详情页缺少书单链接 | 路由 `listUrl` 为空 | 从书单列表点击书名进入 |
| 下载历史加载停滞 | `exhausted` 为真或 `page === 0` | 检查 `loadMore` 前置条件 |
| 批量下载返回无选中条目 | `selected` 集合为空 | 先在表格中选择行 |
| 下载覆层提示“没有可用下载入口” | 选中行都没有 `link` | 该行可能无 `download_url` |
| 书籍详情关联推荐失败 | eAPI `similar` 未返回 books 或非白名单 | 检查 `/api/zlib/eapi` 目录与白名单 |
| 旧 eAPI 按钮报 `config_error` | `endpoint` 不在 `EAPI_READ_ONLY` 白名单中 | 检查 `/api/zlib/eapi` 的 `endpoints` 目录 |
| 旧 eAPI 返回 HTTP 513 | 被 DiamWall 浏览器校验层拦截 | 状态条会如实显示 513，并包装为 `waf_blocked` |
| 书籍详情页找不到标识 | 该书没有 id / hash 也没有 `/book/` 段 | 详情页会显示“该书没有可用于相似推荐的标识。” |
| 工具页按钮点击无反应 | `ZLIB_DOMAINS` 不在有效枚举内 | `App` 会把非法值兜底为 `z-library.sk` |
| 书籍详情某字段不显示 | 被 `HIDDEN_FIELDS` 排除或值为空 | 核对 `content_type`、`pages`、`series`、`ipfs_cid` 等映射 |
| 首页或书单详情页“已下载”标记不出现 | `logged` 尚未为真或后端 `/api/zlib/history` 返回错误 | 检查 `useDownloadedTokens` 的 `logged` 守卫 |
| 下载列表为空 | 后端 `DownloadManager.snapshot()` 没有运行项 | 先调用 `/api/zlib/download` 入队 |
| 下载列表清不掉 | `clear_finished()` 后端抛错 | 查看 `zlib_downloads_clear` 返回的统计信封 |
| 下载列表状态不刷新 | 页面已失活，`active` 为 false | 切回下载列表或点击刷新按钮 |
| 下载列表滚动进度条始终为 0 | `bytes_total` 未上报 | 等待后端在首个进度帧写入总量 |
| 设置保存后提示“HTTP 错误码” | `/api/settings` 返回非 `ok` 或 `status` 不是 `"ok"` | 检查后端 `EnvConfigModel` 解析与 `.env` 权限 |
| 设置保存后提示并发超范围 | 输入值不是有限数字或不在 `1–100` | 修正后再试，超出会被 `clamp_concurrency` 收敛 |
| 下载列表“目录”字段为空 | `download_dir` 未下发 | 检查后端 `download_dir` 是否为空字符串 |
| 设置变更未影响已开始的任务 | 并发数只对下一次入队生效 | 查看页面底部的说明文案 |
| 下载列表清除后仍有任务 | `still` 不为 0 | 清除只针对非活动状态，运行中任务会被跳过 |

**小节引用来源**
- [api.ts:21-59](file://frontend/src/api.ts#L21-L59)
- [api.ts:153-188](file://frontend/src/api.ts#L153-L188)
- [ZlibApiTester.tsx:150-299](file://frontend/src/ZlibApiTester.tsx#L150-L299)
- [ZlibApiTester.tsx:403-429](file://frontend/src/ZlibApiTester.tsx#L403-L429)
- [App.tsx:1-177](file://frontend/src/App.tsx#L1-L177)
- [AccountBar.tsx:1-177](file://frontend/src/AccountBar.tsx#L1-L177)
- [DownloadsPage.tsx:1-136](file://frontend/src/DownloadsPage.tsx#L1-L136)
- [SettingsPage.tsx:1-131](file://frontend/src/SettingsPage.tsx#L1-L131)
- [DownloadBar.tsx:1-89](file://frontend/src/DownloadBar.tsx#L1-L89)
- [web_api.py:499-535](file://web_api.py#L499-L535)
- [web_api.py:270-313](file://web_api.py#L270-L313)
- [web_api.py:301-436](file://web_api.py#L301-L436)

## 结论

`App` 作为 SPA 的单一路由枢纽，以 `panes` + `active` 驱动多页签，把 `AccountBar`、`HomePage`、`BooklistsPage`、`BooklistDetailPage`、`HistoryPage`、`DownloadsPage`、`SettingsPage`、`BookDetailPage`、`PlaceholderPage`、`ToolsPage` 串联为一个左右布局的应用，并通过 `ZLIB_DOMAINS`、`storedParam`、`saveParam`、`zlibRequest`、`authorNames`、`bookKey`、`formatSize`、`queueDownloads`、`fetchDownloads`、`clearDownloads`、`STATUS_LABELS`、`progressPercent`、`formatBytes`、`formatStamp` 在页面之间共享一致的域名、参数、信封与下载协议约定。`ZlibApiTester` 的职责仍由核心按钮组、额外按钮组和旧 eAPI 发现区组成，但它现在被收纳在 `ToolsPage` 中，成为可选的开发测试入口而非全局常驻面板。

本轮新增的主要落点是“下载队列快照页面”和“设置编辑页面”：

- `DownloadsPage.tsx` 提供不分页的下载记录表格，表头为编号、状态、文件名、完整路径、进度、时间；`fetchDownloads()` 拉取 `records`、`running`、`limit`、`download_dir`；`clearDownloads()` 清理已完成条目并回显删除数量；活跃期间每 1 秒轮询，空闲后由 effect 清理定时器，避免无意义请求。
- `SettingsPage.tsx` 提供下载目录与并发数的编辑界面，挂载时延迟拉取 `/api/settings`，保存时对并发做 `1–100` 校验，再把 `zlibrary_*` 键序列化为 JSON 提交；成功时提示“已保存”，并发对下一次入队生效，目录留空意味着后端将写入 `output/zlibrary`。
- `App.tsx` 新增 `downloads` 与 `settings` 路由分支，`renderPane` 在 `page === 'downloads'` 时渲染 `DownloadsPage`，在 `page === 'settings'` 时渲染 `SettingsPage`，`profile` 仍由 `PlaceholderPage` 占位，以此扩展路由能力而不动摇其他已有分支。
- `api.ts` 补充 `DownloadStatus`、`QueueItem`、`DownloadRecord`、`DownloadList` 类型与 `queueDownloads`、`fetchDownloads`、`clearDownloads`、`STATUS_LABELS`、`progressPercent`、`formatBytes`、`formatStamp`，使后端 `/api/zlib/download`、`/api/zlib/downloads`、`/api/zlib/downloads/clear` 的前端消费获得完整契约。
- 后端由 `zlibrary_download_store.py` 通过 SQLite 持久化下载记录，`zlibrary_download_manager.py` 的 `DownloadManager` 负责入队、进度、`snapshot()` 与 `clear_finished()`，再由 `web_api.py` 暴露 `/api/zlib/downloads*`、`/api/settings` 以及 `/api/zlib/download/directory`。

此外还需明确覆盖层的交互含义与现状：`CoverTile` 由首页、书单列表、书单详情和书籍详情共同消费，其覆层在左上角提供复选框用于批量选中、在右下角标记已下载条目、并用边框包围整张卡片以提示可点击进入详情页。`HistoryPage` 是当前显式引入全选语义的主要消费者；`HomePage` 与 `BooklistDetailPage` 则在封面墙内同时支持选择、已下载标记与点击跳转。最后，所有页面都统一通过 `api.ts` 中的 `zlibRequest` 与后端 `/api/zlib/*` 通信，同时 `AccountBar` 和 `SettingsPage` 直接调用 `/api/settings` 以处理非信封响应的特殊需求。

建议在后续版本中继续完善“个人信息”占位页面，把 `ZlibApiTester` 的状态条升级为主流的请求历史视图，支持多操作并行与通过环境变量覆盖 `API_BASE`，并为 `useDownloadedTokens` 增加站点切换时的显式刷新钩子；同时考虑为 `DownloadsPage` 增加按状态与时间排序、`DownloadRecord.path` 超长时裁剪显示、以及把轮询策略改为增量差速以减少空闲时的冗余请求。