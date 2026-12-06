## 1. 采用的体系/方案

- **无 UI 组件库、无 CSS-in-JS**：`frontend/package.json` 的 `dependencies` 仅声明 `react` / `react-dom`，未引入 ant-design、tailwind、styled-components 等第三方样式库。
- **Vite + React (TSX) 构建**，样式以**原生 `.css` 文件 + 全局 `:root` CSS 自定义属性**管理，整体为深色背景 + 毛玻璃面板（`backdrop-filter: blur(16px)` + 半透明边框）的 Glassmorphism 风格。
- 主题集中在 `frontend/src/App.css`；字体 `Inter` 通过 Google Fonts CDN (`@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap')`) 在 `App.css` 顶部加载。项目中不存在 tailwind 配置，`vite.config.ts` 仅启用 `@vitejs/plugin-react`，无任何 postcss/tailwind/sass 插件。
- 与旧模板主题共存：`frontend/src/index.css` 是 Vite React TSX 模板自带的示例样式，定义自己的 `--text` / `--bg` / `--accent` 等浅色+暗色系统变量（含 `color-scheme: light dark`），由 `frontend/src/main.tsx` 导入；两套根变量互不覆盖、各自生效。

## 2. 关键文件

| 路径 | 作用 |
| --- | --- |
| `frontend/src/App.css` | 应用主样式表：CSS 变量令牌、body 渐变背景、`.glass-panel`、`.shell` 左右双栏、侧边导航、`top-bar`/`field`/`eye`（账户栏）、封面网格 `.book-wall`、列表行 `.list-item`/`.row`、配额条 `.quota`、详情页 `.detail-top`/`.detail-grid`、通知 `.notice`、空态 `.empty`、下载历史表格 `.dl-table`、进度 `.meter`、工具栏 `.toolbar`、筛选区 `.filters`/`.page-head`、设置表单 `.settings-form` 与表单控件 `.form-group` 以及全部响应式规则 |
| `frontend/src/index.css` | Vite 模板基础样式 + 系统级 light/dark 配色开关 |
| `frontend/src/main.tsx` | 入口，导入 `./index.css` 并挂载 `<App />` |
| `frontend/index.html` | HTML 骨架，`#root` 挂载点 + SVG favicon |
| `frontend/src/App.tsx` | 顶层布局：`.shell` + 固定左侧 `.side-nav` + 右侧 `.main-col`，按 `PageKey` 分发到 HomePage / BooklistsPage / BooklistDetailPage / HistoryPage / **DownloadsPage** / **SettingsPage** / ToolsPage / PlaceholderPage / BookDetailPage，并使用 AccountBar 显示邮箱/密码掩码/站点下拉/登录状态 |
| `frontend/src/CoverTile.tsx` | 封面卡片渲染（配套 `.cover-card` / `.cover-frame` / `.cover-check` / `.cover-flag` / `.cover-name` / `.cover-sub` 样式） |
| `frontend/src/DownloadBar.tsx` | 批量入队工具栏，使用全局 `button` 样式与内联 flex 排版，通过 className="toolbar" 复用 `.App.css` 中的 `.toolbar` 布局 |
| `frontend/src/HistoryPage.tsx` | 下载历史页：复用 `.glass-panel` + `.page-head` + `.quota` + `.filters`/`.field` + `.dl-table` 数据表 |
| `frontend/src/DownloadsPage.tsx` | 新增下载列表页：使用 `.glass-panel` + `.page-head` + `.dl-table`（含 `tr.bad`/`.err`/`.path`）+ `.meter` 进度条 + `.notice` + `.empty` 空态，结合轮询定时器实现任务运行期每秒刷新 |
| `frontend/src/SettingsPage.tsx` | 新增设置页：使用 `.glass-panel` + `.page-head` + `.settings-form` + `.form-group` + 全局 `button`，经 GET/POST `/api/settings` 校验并发 1-100 并写入 `ZLIBRARY_DOWNLOAD_DIR` 与 `ZLIBRARY_DOWNLOAD_CONCURRENCY` |
| `frontend/src/useSelection.ts` / `useDownloadedTokens.ts` | 辅助 hooks，不引入额外样式依赖 |
| `frontend/src/api.ts` | 类型与请求封装，包含 `DownloadRecord` / `DownloadList` / `STATUS_LABELS` / `formatBytes` / `formatStamp` / `progressPercent` / `clearDownloads` / `fetchDownloads` 等扩展 |

## 3. 架构与约定

- **全局样式组织**：所有样式在 `.css` 文件中，按“`@import url(...)` + `:root` 变量 → 全局重置 (`*`, `body`) → 语义化容器 (.app-container, .header) → 功能模块块 (.settings-form, .scripts-grid, .script-card) → 工作台壳层 (.shell, .side-nav, .page-scroll)”的顺序书写。
- **设计令牌集中在 `:root`**：
  - 背景与文字：`--bg-color: #0f172a` / `--text-primary: #f8fafc` / `--text-secondary: #94a3b8`
  - 品牌强调：`--accent-color: #3b82f6` / `--accent-hover: #2563eb` / `--success-color: #10b981` / `--danger-color: #ef4444`
  - 玻璃效果：`--glass-bg: rgba(30, 41, 59, 0.7)` / `--glass-border: rgba(255, 255, 255, 0.1)` / `--glass-shadow: 0 8px 32px 0 rgba(0, 0, 0, 0.37)`
- **工作台的布局结构**：`App.tsx` 将外层包裹为 `<div className="shell">`，左侧 `<nav className="glass-panel side-nav">` 含 `h1` + 导航按钮（`.nav-item`，`.active` 时高亮选中项），右侧 `<div className="main-col">` 内含 `<AccountBar>` + 滚动内容区 `<div className="page-scroll">`，并通过 `{renderPane}` switch 分发所有页面（home/booklists/history/downloads/profile/settings/tools/book/booklist）；详情页在内容区顶部额外渲染 `← 返回…` 链接（`.link`）。
- **账号栏与表单控件样式**：`.top-bar` + `.fields` / `.actions` 实现 flex-wrap 排列，`.field` / `.field input` / `.field select` 统一 `rgba(15, 23, 42, 0.6)` 背景 + `var(--glass-border)` 边框 + 聚焦 `border-color: var(--accent-color)`；`.field.pw` 用相对定位包裹 `.eye` 图标按钮做密码可见性切换。设置表单 `.settings-form` 使用 `grid-template-columns: repeat(auto-fit, minmax(280px, 1fr))` 自适应栅格，每个 `.form-group` 为纵向 flex 列，内部 label 走 `var(--text-secondary)`，input 走 `rgba(15, 23, 42, 0.6)` + `var(--glass-border)`，focus 时 `outline: none` + `box-shadow: 0 0 0 2px rgba(59, 130, 246, 0.2)`。
- **通用按钮**：`button` 标签选择器全局定义，`background: var(--accent-color)`，`border-radius: 8px`，`padding: 0.75rem 1.5rem`，hover 切 `--accent-hover`，`:active` 带 `transform: scale(0.98)`，`:disabled` 为 `opacity: 0.6; cursor: not-allowed`；`tools` 分段控件额外定义 `.seg button` 与 `.seg button.on` 覆写。
- **封面/图书墙**：`.book-wall` 使用 `grid-template-columns: repeat(auto-fill, minmax(148px, 1fr))` 自适应列数；.cover-card/.cover-frame 组合展示封面图或空白占位（`.cover-blank`），支持 `.known` 高亮边框、绝对定位的勾选框 (`.cover-check`) 与标签角标 (`.cover-flag`)；尺寸修饰类 `.md` / `.lg` / `.sm` 通过 `aspect-ratio: 3 / 4` 统一宽高比。
- **列表/行模式**：`.list-block` + `.list-item` 作为通用区块，`.row` 提供带底边框、hover 高亮、`idx`/`when`/`label` 三列的表格化条目，常用于下载历史与清单场景。
- **配额进度条**：`.quota .bar > i` 以 `width`（新版 `width` 百分比填充表示配额使用量，旧版 `height` 亦存在）填充，背景采用 `var(--accent-color)`，外环 `background: rgba(255, 255, 255, 0.1)` + `border-radius: 999px`。
- **详情视图**：`.detail-top { grid-template-columns: 220px 1fr }` 配合 `.detail-lines` + `.detail-line` 左键右值两列展示元信息；`.detail-grid` 使用 `repeat(2, minmax(0, 1fr))` 做多字段区域，并以 `border-top` 分隔。
- **下载列表与下载历史表格**：`HistoryPage.tsx` 与 `DownloadsPage.tsx` 共用 `.dl-table`——`border-collapse: collapse` + 底部行线；`.dl-table th` 加 `position: sticky; top: 0` 置顶表头 + `rgba(15, 23, 42, 0.92)` 背底；`.dl-table td.path` 使用 `word-break: break-all` + 较小的字号；失败态通过 `record.status === 'failed' ? 'bad' : ''` 施加 `tr.bad td { color: var(--danger-color) }`，错误消息用 `.dl-table td .err` 渲染。下载列表的进度条 `.meter` 高度 6px、`border-radius: 999px`、灰色轨道 `rgba(148, 163, 184, 0.25)`，子元素 `i` 以 `width` 百分比（`progressPercent(record)`）着色为 `--accent-color`，同时展示百分比与 `formatBytes` 后的已下载体积。
- **工具栏与筛选区**：`.toolbar` 提供 `display: flex; flex-wrap: wrap; gap: 0.6rem; align-items: center` 的横排操作区；`.filters` 承载筛选字段集合；`.page-head` 放置页面标题（`h2`）与配额来源小字说明。
- **空态与反馈**：`.empty` 居中大段提示，用于「还没有下载记录」的引导文案；`.notice` 带 `--glass-border` 左边框（默认 accent 色，`.notice.bad` 改用 danger 色）。
- **响应式策略**：未依赖媒体查询框架，全部使用 Flexbox/Grid + `auto-fit` / `auto-fill` / `minmax(...)` 实现自适应列数；仅在 `App.css` 底部保留一条 `@media (max-width: 900px)`，将 `.shell` 切换为单列堆叠、`.side-nav` 横排可滚动、`.page-scroll` 变为 `overflow: visible`、`.detail-top`/`.detail-grid` 切单列，以及缩小 `.book-wall.single-row` 的列数；同时修正 `body` 在窄屏下 `overflow: auto` 以解除桌面端固定的 `overflow: hidden`；`index.css` 中使用 `@media (max-width: 1024px)` 调整字号。

## 4. 观察到的约定与约束

- **颜色/背景统一走 CSS 变量**：正文颜色使用 `var(--text-primary)` / `var(--text-secondary)`，强调色使用 `var(--accent-color)` / `--accent-hover`，输入框背景使用 `rgba(15, 23, 42, 0.6)` + `var(--glass-border)` 边框。
- **Glass Panel 为通用容器**：`.glass-panel` 统一 `backdrop-filter: blur(16px)`、`border-radius: 16px`、`--glass-shadow`，被侧边导航、设置面板、列表项、下载历史页、下载列表页（如 `section.glass-panel` + `padding: '1.4rem'`）等复用。
- **交互状态通过附加类驱动**：导航 `.nav-item.active`、封面 `.cover-frame.known`、分段 `.seg button.on`、通知 `.notice.bad`、行 `.dl-table tr.bad` 等均用 class 切换显隐态。
- **Grid + auto-fit/minmax 为跨模块统一的自适应手段**：`#scripts-grid`、`.scripts-grid`、`.settings-form`、`.book-wall`、`.detail-grid` 均采用此模式。
- **字体统一**：`font-family: 'Inter', sans-serif`，所有输入控件 `font-family: inherit`。
- **组件间样式耦合以 `.css` 为唯一边界**：新页面（SettingsPage、DownloadsPage）不创建独立样式文件，而是复用 App.css 中已有的全局类（`.glass-panel`、`.page-head`、`.settings-form`、`.form-group`、`.dl-table`、`.meter`、`.notice`、`.empty`）并通过内联 style 传递紧凑间距（如 `style={{ padding: '1.4rem' }}`）；这符合项目当前“单文件主题”的实现方式。
- **规则来源**：以上为代码实际使用的模式，未在文档中声明为强制规范；唯一可视为构建期约束的是 `package.json` 中未声明任何 UI 样式依赖（npm install / eslint 间接保证）。