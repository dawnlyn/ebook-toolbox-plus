# Web 可视化控制台

<cite>
**本文引用的文件**
- [web_server.py](file://web_server.py)
- [web_api.py](file://web_api.py)
- [env_config.py](file://env_config.py)
- [frontend/src/App.tsx](file://frontend/src/App.tsx)
- [frontend/src/App.css](file://frontend/src/App.css)
- [frontend/src/AccountBar.tsx](file://frontend/src/AccountBar.tsx)
- [frontend/src/HomePage.tsx](file://frontend/src/HomePage.tsx)
- [frontend/src/BookDetailPage.tsx](file://frontend/src/BookDetailPage.tsx)
- [frontend/src/BooklistDetailPage.tsx](file://frontend/src/BooklistDetailPage.tsx)
- [frontend/src/BooklistsPage.tsx](file://frontend/src/BooklistsPage.tsx)
- [frontend/src/HistoryPage.tsx](file://frontend/src/HistoryPage.tsx)
- [frontend/src/PlaceholderPage.tsx](file://frontend/src/PlaceholderPage.tsx)
- [frontend/src/ToolsPage.tsx](file://frontend/src/ToolsPage.tsx)
- [frontend/src/ScriptRunner.tsx](file://frontend/src/ScriptRunner.tsx)
- [frontend/src/ZlibApiTester.tsx](file://frontend/src/ZlibApiTester.tsx)
- [frontend/src/api.ts](file://frontend/src/api.ts)
- [frontend/src/main.tsx](file://frontend/src/main.tsx)
- [frontend/package.json](file://frontend/package.json)
- [frontend/vite.config.ts](file://frontend/vite.config.ts)
- [frontend/eslint.config.js](file://frontend/eslint.config.js)
</cite>

## 目录

1. [引言](#引言)
2. [工作台布局与导航结构](#工作台布局与导航结构)
3. [后端服务与 API](#后端服务与-api)
4. [架构总览](#架构总览)
5. [API 参考](#api-参考)
6. [前端组件详解](#前端组件详解)
7. [页面职责划分](#页面职责划分)
8. [依赖、构建与排错](#依赖构建与排错)
9. [结论](#结论)

## 引言

Ebook Toolbox Plus 的 Web 可视化控制台在“环境配置 + 脚本执行”的基础上，演进为左右双栏工作台的完整本地控制台：左侧是固定导航，右侧上方是账户栏（邮箱、密码掩码切换、站点下拉、登录/登出、保存设置），下方是可滚动的多页面内容区。后端沿用 FastAPI 轻量服务模型，负责加载 `.env`、注册 Z-Library 读取端点、提供静态前端资源以及通过 WebSocket 动态执行 Python 工作流脚本；前端使用 React + TypeScript + Vite，通过 `App.tsx` 中的路由状态把各个子页面串联成统一的界面。

本说明既给出整体架构视角，也逐个记录接口契约、数据流向和实现细节。关键逻辑一律以“文件路径加行号”的形式定位，不再直接粘贴代码片段。

## 工作台布局与导航结构

### 布局骨架

应用根节点由一个 `div.shell` 包裹，内部分为两个并列区域：

| 区块 | CSS class | 行为 |
|---|---|---|
| 顶部标题与导航 | `nav.glass-panel.side-nav` | 左侧固定列，包含标题和六个菜单按钮 |
| 主体右栏 | `div.main-col` | 纵向排列账号栏与可滚动内容区 |

左侧导航通过 `NAV: Array<[PageKey, string]>` 声明固定顺序：首页、书单、下载历史、个人信息、设置、工具。每个菜单项渲染为带 `nav-item` 的按钮，当前选中页附加 `active`。左下角显示连接状态提示：已登录时显示“已连接 \<domain\>”，否则显示“未登录 · \<domain\>”。这个提示跟随全局 `logged` 与 `domain` 状态同步。

右侧主内容区由 `AccountBar` 与 `div.page-scroll` 组成。`page-scroll` 是滚动容器，所有具体页面的 `<section>` 都放置在其中，因此切换页面时只有右侧内容滚动，左侧导航始终可见。这种设计让长列表（例如书单或下载历史）与顶部操作条保持相对位置稳定。

**章节来源**
- [frontend/src/App.tsx:10-156](file://frontend/src/App.tsx#L10-L156)
- [frontend/src/App.css:1-200](file://frontend/src/App.css#L1-L200)

### 路由状态 PageKey 与 route 对象

路由采用精简的状态模型，而非真正的 URL 路由库：

```mermaid
flowchart TD
    Start["用户点击导航或交互函数"] --> Go["go(page)"]
    Go --> SetRoute["setRoute({ page })"]
    SetRoute --> SetOrigin["setOrigin(page)"]
    SetOrigin --> Active["activeKey = detail ? origin : route.page"]
```

`PageKey` 的取值集合为 `'home' | 'booklists' | 'history' | 'profile' | 'settings' | 'tools' | 'book' | 'booklist'`。常量 `route` 的类型 `Route` 只保留最必要的辅助字段：

- `page`：必选，决定渲染哪个页面。
- `token`：`book` 详情页所需的图书 token。
- `listUrl`：`booklist` 详情页需要的书单 URL。

`origin` 表示进入详情页前的上一级页，默认值为 `'home'`。这样从“主页搜索 → 打开图书详情”后，“← 返回上一页”可以回到正确的栏目。`activeKey` 的计算规则是：若当前处于详情页（`book` 或 `booklist`），高亮的是原始栏目 `origin`；否则高亮当前的 `route.page`，保证导航栏反馈一致。

**章节来源**
- [frontend/src/App.tsx:11-28](file://frontend/src/App.tsx#L11-L28)
- [frontend/src/App.tsx:36-60](file://frontend/src/App.tsx#L36-L60)

### 顶层交互函数

| 函数名 | 触发位置 | 作用 |
|---|---|---|
| `go(page)` | 所有 `nav-item` 按钮 | 更新 `route` 与 `origin` |
| `openBook(url)` | 各书封面 / 结果行 | 从 URL 中提取 `/book/{token}` 并跳转到 `book` 页 |
| `openBooklist(url)` | 书单列表 | 跳转到 `booklist` 页并携带书单地址 |
| `searchAuthor(name)` | 搜索框或作者链接 | 清空 query、跳转首页并把 `author:` 前缀拼进 `seed.query` |
| `changeDomain(next)` | `AccountBar` 站点下拉 | 更新域名并写入 `localStorage` |

`searchAuthor()` 会把输入去掉首尾空白后，重置到首页模式，同时递增 `seed.nonce`。`HomePage` 监听 `seed.nonce` 变化自动发起搜索，从而让同一查询不会复用缓存结果。

**章节来源**
- [frontend/src/App.tsx:36-55](file://frontend/src/App.tsx#L36-L55)
- [frontend/src/HomePage.tsx:146-155](file://frontend/src/HomePage.tsx#L146-L155)

### 详情页返回提示

当 `detail = route.page === 'book' || route.page === 'booklist'` 为真时，`page-scroll` 顶部会渲染一个 `← 返回{上一个栏目}` 按钮。文案的后半部分来自 `NAV` 中 `origin` 对应的中文标签，如果找不到则降级为“上一页”。点击后立即调用 `go(origin)`，恢复原栏目的选中态。

```mermaid
graph LR
    Detail["详情页<br/>book / booklist"] --> Back["← 返回上一页"]
    Back --> OriginGo["go(origin)"]
    OriginGo --> Restore["恢复 side-nav 选中态"]
```

**章节来源**
- [frontend/src/App.tsx:110-118](file://frontend/src/App.tsx#L110-L118)

### AccountBar 账户栏

`AccountBar` 位于 `main-col` 顶部，是设置面板与登录控制的集中入口。它的 props 包括 `domain`、`onDomainChange`、`onLoginState` 和 `logged`。

| 交互 | 实现要点 |
|---|---|
| 邮箱 | 普通文本输入，直接写入 `settings.zlibrary_email` |
| 密码 | 默认 `password` 类型，点击眼睛图标切换为明文，图标随 `reveal` 状态在“睁眼/闭眼” SVG 之间切换 |
| 站点 | `select` 下拉，选项来自 `ZLIB_DOMAINS`（`z-library.sk`、`z-lib.sk`、`1lib.sk`） |
| Remix User ID / Key | 当前禁用，占位符提示“由登录自动获取” |
| 登录 | 调 `POST /api/zlib/login`，成功回调 `onLoginState(true, payload)`，失败则清 `logged` 并显示错误 |
| 登出 | 调 `POST /api/zlib/logout`，成功后强制把 `logged` 置为 false |
| 保存设置 | `POST /api/settings`，成功提示“已写入 .env”，失败提示具体 HTTP 错误 |

所有状态通过 `flash(text, bad?)` 统一呈现 4 秒的通知，成功信息用 `--success-color`，失败用 `--danger-color`。按钮在 `busy` 不为空时禁用，避免重复提交。`.env` 初次加载在 `useEffect` 内完成，若请求失败则显示“读取本地配置失败”。

需要注意：保存的是明文 JSON，生产环境必须启用 HTTPS；`remix_userkey` 属于敏感字段，不应被转发到浏览器端，后端应当做脱敏处理。

**章节来源**
- [frontend/src/AccountBar.tsx:1-177](file://frontend/src/AccountBar.tsx#L1-L177)

## 后端服务与 API

### Uvicorn 启动流程与自动浏览器弹窗

`web_server.py` 是统一进程入口。它导入 uvicorn、FastAPI 实例以及浏览器模块，然后在 `__main__` 分支中打印启动提示、延迟 1.5 秒调用 `webbrowser.open_new("http://127.0.0.1:8000")`，最后以 `host="127.0.0.1"`、`port=8000` 启动 Uvicorn。定时器线程与 Uvicorn 事件循环独立，只要端口在 1.5 秒内可用，浏览器弹窗通常能命中地址；若操作系统拦截了弹出窗口，用户需要手动访问该地址。

**章节来源**
- [web_server.py:1-13](file://web_server.py#L1-L13)

### FastAPI 生命周期、CORS 与静态资源

`web_api.py` 通过 `@asynccontextmanager lifespan` 管理生命周期：应用关闭时尝试关闭共享的 `ZlibClient`，并把 `state.zlib_client` 置回 `None`。共享状态还持有 `zlib_fingerprint`、`eapi_client`、`eapi_fingerprint`，用于判断凭据或代理变化是否需要重建客户端。

跨域中间件允许任意来源、凭参与请求头，方法为 `*`，适合本机开发环境，但生产部署应收敛到指定域名。文件末尾检查是否存在构建产物并把 `/` 挂载为 HTML 静态站点，使开发期的 `/api` 走 FastAPI 路由、生产期 `GET /` 返回前端入口。

**章节来源**
- [web_api.py:1-45](file://web_api.py#L1-L45)
- [web_api.py:250-256](file://web_api.py#L250-L256)

### EnvConfigModel 与环境变量模型

`EnvConfigModel` 是 Pydantic BaseModel，声明四个必填字符串字段 `zlibrary_email`、`zlibrary_password`、`zlibrary_remix_userid`、`zlibrary_remix_userkey`，非字符串或缺失字段会在 FastAPI 层拒绝请求。模型名与属性名是小写驼峰，而底层 `.env` 文件的键名为大写常量；写入时由路由内部映射到大写前缀。

`load_zlibrary_env()` 的读取能力已经扩展，除邮件与密码外还支持：

- `ZLIBRARY_REMIX_USERID`
- `ZLIBRARY_REMIX_USERKEY`
- `ZLIBRARY_PROXIES`：按逗号切分为字符串数组
- `ZLIBRARY_DOMAIN`
- `ZLIBRARY_DOWNLOAD_DIR`：反斜杠转为正斜杠

返回值是包含 `email`、`password`、`remix_userid`、`remix_userkey`、`proxies`、`domain`、`download_dir` 的对象。任何不认识的键会被忽略，未知键也不报错，便于渐进迁移新配置项。

**章节来源**
- [web_api.py:15-20](file://web_api.py#L15-L20)
- [env_config.py:1-65](file://env_config.py#L1-L65)

### 环境变量回写约定

`POST /api/settings` 的写入过程仍按“读全部行 → 替换匹配行 → 追加缺失行 → 重写全文”的方式完成。它要求传入字段符合 `EnvConfigModel` 校验，并把四个小写字段映射到对应的大写键前缀。当 `.env` 出现大量无关内容、重复键或多值行时，建议改用基于完整解析再序列化的方案；当前实现适合字段数量少的配置文件。

生产环境下应对 `.env` 的磁盘路径施加最小权限，避免任意用户修改凭据。

**章节来源**
- [web_api.py:15-45](file://web_api.py#L15-L45)
- [web_api.py:21-45](file://web_api.py#L21-L45)

### 运行时安全策略

为了不让原始凭证泄露到浏览器端，`redact_secrets()` 会在响应体序列化时对 `SECRET_FIELDS`（`remix_userkey`、`password`）进行 `***` 掩码，并对嵌套字典和数组递归处理。此外，只读的 eAPI 白名单 `EAPI_READ_ONLY` 显式排除 save、delete、send-to、update、registration、banner 等变更类名称，仅暴露 profile、downloads_left、most_popular、recently、recommended、downloaded、saved、info、extensions、domains、languages、plans、donations、search、book_info、book_formats、similar 等查询接口。

客户端请求由 `get_zlib_client()` 根据 `load_zlibrary_env()` 的结果重建 `ZlibClient`；当主机、邮箱、密码、代理元组发生变化时，旧客户端先关闭后再创建新的实例。异常统一经 `zlib_failure()` 归一化为 `{ ok: false, error: { code, message, http_status } }`，常见错误码包括 `login_failed`、`waf_blocked`、`no_profile`、`parse_failed`、`config_error`、`timeout`。超时时间为 90 秒，下载为 900 秒。

**章节来源**
- [web_api.py:27-42](file://web_api.py#L27-L42)
- [web_api.py:66-155](file://web_api.py#L66-L155)

## 架构总览

```mermaid
graph TB
    Browser["浏览器前端<br/>App.tsx + 各 Page 组件"] --> Nav["左侧固定导航"]
    Browser --> TopBar["AccountBar 账户栏"]
    Browser --> Scroll["page-scroll 滚动内容区"]
    Nav --> Pages["home / booklists / history / profile / settings / tools"]
    TopBar --> Settings["GET/POST /api/settings"]
    TopBar --> ZLogin["POST /api/zlib/login"]
    Pages --> Scripts["GET /api/scripts"]
    Pages --> WS["WebSocket /api/ws/run/script_id"]
    Settings --> Env[".env 读写<br/>env_config.py"]
    Scripts --> StaticSchema["Pydantic 模型校验"]
    WS --> CodeGen["拼接临时脚本源码"]
    CodeGen --> Subprocess["异步子进程执行 Python"]
    Subprocess --> Logs["stdout/stderr 重定向推送"]
```

**图表来源**
- [frontend/src/App.tsx:10-156](file://frontend/src/App.tsx#L10-L156)
- [frontend/src/AccountBar.tsx:1-177](file://frontend/src/AccountBar.tsx#L1-L177)
- [frontend/src/ToolsPage.tsx:1-16](file://frontend/src/ToolsPage.tsx#L1-L16)
- [web_api.py:1-155](file://web_api.py#L1-L155)
- [web_api.py:156-256](file://web_api.py#L156-L256)

## API 参考

### GET /api/settings

| 属性 | 说明 |
|---|---|
| 请求方法 | `GET` |
| URL | `/api/settings` |
| 认证 | 无 |
| 响应正文 | JSON 对象，包含 `email`、`password`、`remix_userid`、`remix_userkey` |

行为要点：调用 `load_zlibrary_env()`；即使 `.env` 不存在，也会返回空值字典；前端将上述四个键填入表单。

**章节来源**
- [web_api.py:21-26](file://web_api.py#L21-L26)
- [frontend/src/AccountBar.tsx:38-51](file://frontend/src/AccountBar.tsx#L38-L51)

### POST /api/settings

| 属性 | 说明 |
|---|---|
| 请求方法 | `POST` |
| URL | `/api/settings` |
| Content-Type | `application/json` |
| 请求体 | `EnvConfigModel` |
| 成功响应 | `{ "status": "ok" }` |
| 失败行为 | 字段缺失或非字符串时返回 Pydantic 校验错误 |

请求体字段语义：

| 字段 | 类型 | 是否必须 | 含义 |
|---|---|---:|---|
| `zlibrary_email` | `string` | 是 | 邮箱账号 |
| `zlibrary_password` | `string` | 是 | 密码 |
| `zlibrary_remix_userid` | `string` | 是 | Remix 备用 ID |
| `zlibrary_remix_userkey` | `string` | 是 | Remix 备用 Key |

写入约定：

- 匹配行首为 `ZLIBRARY_EMAIL=`、`ZLIBRARY_PASSWORD=`、`ZLIBRARY_REMIX_USERID=`、`ZLIBRARY_REMIX_USERKEY=` 的行。
- 键前缀直接使用大写常量匹配，不做大小写不敏感比较。
- 键不存在则追加一行。
- 整文件重写，未匹配行的原始空白格式可能丢失。

**章节来源**
- [web_api.py:15-45](file://web_api.py#L15-L45)
- [web_api.py:21-45](file://web_api.py#L21-L45)

### GET /api/scripts

| 属性 | 说明 |
|---|---|
| 请求方法 | `GET` |
| URL | `/api/scripts` |
| 认证 | 无 |
| 响应正文 | 脚本定义数组 |

每元素结构：`id`、`name`、`description`、`params[]`。`ParamDef` 支持 `key`、`label`、`default`、`tooltip`，可选 `type` 取 `text` 或 `checkbox`。当前内置两个脚本：`collect_local_ebooks` 与 `collect_ebooks_with_booklists`，均含书单目录、剪贴板开关、搜索目录、索引开关、输出目录等参数。schema 是静态的，新增脚本无需改动版本控制逻辑。

**章节来源**
- [web_api.py:46-155](file://web_api.py#L46-L155)

### WebSocket /api/ws/run/{script_id}

| 属性 | 说明 |
|---|---|
| 协议 | WebSocket |
| URL 模板 | `/api/ws/run/{script_id}` |
| 连接建立 | FastAPI 自动解析 `script_id` 路径参数 |
| 客户端首条消息 | JSON 文本 `{ "params": {...} }` |
| 服务端推送 | UTF-8 文本行 |
| 关闭条件 | 子进程结束并完成清理 |

#### 参数校验与代码注入流程

```mermaid
flowchart TD
    Msg["接收 { params }"] --> Mode{"clipboard_content 是否为 true"}
    Mode -->|"是"| HasText{"clipboard_text 非空？"}
    HasText -->|"否"| ErrClip["推送剪贴板为空错误并关闭"]
    HasText -->|"是"| BuildCode["拼接脚本代码"]
    Mode -->|"否"| ListDir{"list_dir 非空？"}
    ListDir -->|"否"| ErrListDir["推送缺少书单目录错误并关闭"]
    ListDir -->|"是"| BuildCode
    BuildCode --> ValidateId{"script_id 是否在已知白名单？"}
    ValidateId -->|"否"| ErrUnknown["推送未知脚本错误并关闭"]
    ValidateId -->|"是"| WriteTemp["写入 temp_run_script_id.py"]
    WriteTemp --> Run["异步运行 Python 子进程"]
    Run --> ReadLine["readline 逐行读取"]
    ReadLine --> More{"还有输出？"}
    More -->|"是"| Push["推送到 WebSocket"]
    More -->|"否"| ExitCode["推送退出码并关闭"]
```

**图表来源**
- [web_api.py:156-256](file://web_api.py#L156-L256)

关键机制：

- 通过 `preamble` 重定向 `sys.stdout` 与 `sys.stderr` 到 `io.TextIOWrapper`，并以 UTF-8 编码输出。
- 针对 `collect_local_ebooks`、`collect_ebooks_with_booklists` 分别生成剪贴板模式和普通目录模式代码。
- 其余 `script_id` 视为未知脚本。
- 代码写入 `temp_run_{script_id}.py`，使用 `sys.executable` 执行。
- 子进程的 `stdout` 与 `stderr` 合并，逐行解码后推送，最后推送 `[进程结束，退出码：...]`。
- `finally` 删除临时脚本并关闭连接。

由于 `script_id` 参与源码生成上下文，建议严格限制白名单，禁止任意字符串进入执行语句；当前注释已明确建议把 `script_id` 纳入集中白名单，而不是分散 if-elif。

**章节来源**
- [web_api.py:156-256](file://web_api.py#L156-L256)

### Z-Library 读取端点（控制台主要数据源）

控制台通过 `zlib_view()` 统一包装请求：先按域名和当前 `.env` 取出或重建 `ZlibClient`，然后调用目标 handler，再把 `domain`、`client.diagnostics` 和 `ok: true` 并入响应；捕获异常后统一交给 `zlib_failure()`。相关端点包括但不限于：

| 端点 | 用途 |
|---|---|
| `POST /api/zlib/login` | 用当前 `.env` 凭据登录 |
| `GET /api/zlib/search` | 书名、作者、格式、语言、年份过滤检索 |
| `GET /api/zlib/recommended` | 推荐书列表 |
| `GET /api/zlib/downloaded` | 已下载清单 |
| `GET /api/zlib/saved` | 收藏清单 |
| `GET /api/zlib/book_info` | 书籍信息与格式 |
| `GET /api/zlib/book_formats` | 格式下载链接 |
| `GET /api/zlib/similar` | 相似书籍 |
| `GET /api/zlib/domains` | 可用站点列表 |
| `GET /api/zlib/languages` | 语言列表 |
| `GET /api/zlib/limits` | 剩余下载次数等信息 |

`INT_QUERY_PARAMS` 白名单确保 `page`、`limit`、`yearFrom`、`yearTo`、`count` 作为整数解析，其余参数字符串化后追加到查询字符串。

**章节来源**
- [web_api.py:46-155](file://web_api.py#L46-L155)

## 前端组件详解

### 根组件 App.tsx 的结构转变

相比“仅组合设置面板与工作流卡片”的初始版本，现在的 `App.tsx` 承担了整个工作台的编排职责：

1. 维护 `domain`（持久化到 `localStorage`）、`route`、`logged`、`seed`、`origin` 五个核心状态。
2. 提供 `go`、`openBook`、`openBooklist`、`searchAuthor`、`changeDomain` 五个顶层函数。
3. 计算 `detail` 与 `activeKey`，并渲染左侧导航。
4. 在右侧 `main-col` 中渲染 `AccountBar` 与 `page-scroll`。
5. 根据 `route.page` 逐一渲染 `HomePage`、`BooklistsPage`、`HistoryPage`、`BookDetailPage`、`BooklistDetailPage`、`PlaceholderPage`、`ToolsPage`。

其中 `HomePage`、`BooklistsPage`、`HistoryPage`、`BookDetailPage`、`BooklistDetailPage` 接收 `domain`、`logged` 以及导航回调；`ToolsPage` 再向下组合 `ZlibApiTester` 与 `ScriptRunner`。

**章节来源**
- [frontend/src/App.tsx:1-156](file://frontend/src/App.tsx#L1-L156)

### ScriptRunner：脚本卡片、参数表单与实时日志

`ScriptRunner` 仍是工具页面的核心交互组件。

| 状态 | 类型 | 用途 |
|---|---|---|
| `scripts` | `ScriptDef[]` | 从 `/api/scripts` 拉取的元数据 |
| `paramValues` | `Record<string, Record<string, string>>` | 每个脚本的参数字典 |
| `clipboardTexts` | `Record<string, string>` | 各脚本的剪贴板内容 |
| `terminalOpen` | `boolean` | 控制终端遮罩层显隐 |
| `TerminalLogs` | `string` | 累积日志文本 |
| `wsRef` | `WebSocket \| null` | 当前连接引用 |

参数持久化键形式为 `param_${scriptId}_${key}`，复选框勾选时立即写入 localStorage；若勾选“从剪贴板读取书单”还会尝试自动读取。`navigator.clipboard.readText()` 失败属于浏览器安全限制的正常情况，组件捕获异常后继续执行，仅在“剪贴板模式且内容为空”时才中断。

WebSocket 侧：`onopen` 构造 `params`，若启用剪贴板则加入 `clipboard_text` 并移除 `list_dir`；`onmessage` 追加日志并滚动到底部；`onclose` 追加断开提示。每次“执行脚本”会新建连接，`wsRef.current` 覆盖旧引用；前一次连接未完全关闭时可能出现多个活动连接并存，建议在关闭旧连接后再建立新连接。

**章节来源**
- [frontend/src/ScriptRunner.tsx:1-271](file://frontend/src/ScriptRunner.tsx#L1-L271)
- [web_api.py:156-256](file://web_api.py#L156-L256)

### ZlibApiTester：调试用的只读测试面板

`ZlibApiTester` 通过 `ZLIB_DOMAINS` 选择站点，并向只读 eAPI 白名单发送请求，用于快速验证当前 `.env`、网络、WAF、IP 封禁等问题。由于后端 `EAPI_READ_ONLY` 已排除变更类动作，它是安全的诊断入口，但仍应避免在生产环境向不可信来源开放。

**章节来源**
- [web_api.py:66-96](file://web_api.py#L66-L96)
- [frontend/src/ZlibApiTester.tsx](file://frontend/src/ZlibApiTester.tsx)

## 页面职责划分

| 页面组件 | `PageKey` | 主要内容 |
|---|---|---|
| `HomePage` | `home` | 普通搜索与全文搜索、推荐书列表、作者搜索联动 |
| `BooklistsPage` | `booklists` | 书单列表与打开书单详情 |
| `HistoryPage` | `history` | 下载历史记录 |
| `PlaceholderPage` | `profile`、`settings` | 占位页面，标题分别为“个人信息”和“设置” |
| `BookDetailPage` | `book` | 按 `route.token` 展示单本书信息与格式 |
| `BooklistDetailPage` | `booklist` | 按 `route.listUrl` 展示书单详情 |
| `ToolsPage` | `tools` | 组合 `ZlibApiTester` 与 `ScriptRunner` |

`ToolsPage` 目前是一个简洁的垂直容器，依次渲染 `ZlibApiTester` 和 `ScriptRunner`。未来需要把原来的 `SettingsPanel` 整合回“设置”页时，可直接替换 `PlaceholderPage` 的实现。

**章节来源**
- [frontend/src/ToolsPage.tsx:1-16](file://frontend/src/ToolsPage.tsx#L1-L16)
- [frontend/src/App.tsx:119-156](file://frontend/src/App.tsx#L119-L156)

## 依赖、构建与排错

### npm scripts

| 命令 | 作用 | 底层工具 |
|---|---|---|
| `npm run dev` | 启动 Vite 开发服务器，开启热更新 | `vite` |
| `npm run build` | 先编译 TypeScript，再构建静态资源 | `tsc -b && vite build` |
| `npm run lint` | 执行 ESLint 检查 | `eslint .` |
| `npm run preview` | 预览构建后的 dist 目录 | `vite preview` |

开发命令借助 Vite 内置 React 插件渲染 `.tsx`；生产构建产物放在 `frontend/dist`，由 FastAPI 的静态文件挂载点对外暴露。

**章节来源**
- [frontend/package.json:1-30](file://frontend/package.json#L1-L30)

### Vite 配置

`vite.config.ts` 当前仅注册 `@vitejs/plugin-react`，没有额外的代理或静态路径重写。因此：

- 开发模式下前端由 Vite 开发服务器托管，后端由 `web_server.py` 提供 API。
- 生产模式下 FastAPI 用 `StaticFiles` 挂载 `frontend/dist` 到 `/`，使 `GET /` 返回前端入口。

部署 CI 应确保构建产物落到位，或把反向代理配置的静态根指向正确目录。

**章节来源**
- [frontend/vite.config.ts:1-7](file://frontend/vite.config.ts#L1-L7)
- [web_api.py:250-256](file://web_api.py#L250-L256)

### ESLint 规则

`eslint.config.js` 使用 flat config：忽略 `dist` 目录，对 `**/*.{ts,tsx}` 应用 JavaScript recommended、TypeScript ESLint recommended、React Hooks recommended、Vite Refresh，语言选项为 ECMAScript 2020 并启用浏览器全局变量。执行命令为 `npm run lint`，对应 `eslint .`。

**章节来源**
- [frontend/eslint.config.js:1-23](file://frontend/eslint.config.js#L1-L23)

### 样式与主题基础

`App.css` 定义了深色系 `:root` 变量，包括背景色、玻璃态半透明背景与边框、主次文本颜色、强调色、成功色与危险色，并提供 `glass-panel`、`settings-form`、`form-group`、`scripts-grid`、`script-card`、`param-input-group`、`param-checkbox-group`、`clipboard-textarea`、`btn`、`link`、`field`、`fields`、`actions`、`top-bar`、`side-nav`、`shell`、`main-col`、`page-scroll`、`page-head`、`search-row`、`filters` 等通用类。根文档使用 Inter 字体与径向渐变背景，`body` 设置 `overflow: hidden`，整体滚动由内部的 `page-scroll` 承担。

**章节来源**
- [frontend/src/App.css:1-200](file://frontend/src/App.css#L1-L200)

### 常见问题速查

| 现象 | 原因与建议 |
|---|---|
| 无法打开浏览器 | 系统拦截自动弹出，手动访问 `http://127.0.0.1:8000`；Windows 权限不足时以提升权限启动或直接双击脚本 |
| 端口冲突 | Uvicorn 固定 `127.0.0.1:8000`，检查残留 Python Web 进程后重启，必要时调整 host/port 并保持前后端一致 |
| WebSocket 跨域或连接失败 | 开发前端的 Vite 端口与后端不同源；生产需反向代理统一 `/api` 并开启 Upgrade 头，关闭 `allow_origins=["*"]`，使用 HTTPS 避免混合内容拦截 |
| 剪贴板读取失败 | 浏览器未授权剪贴板权限，需在安全信息中恢复网站权限；非 HTTPS 下可能被阻止；组件已容错，仍可手工粘贴 |
| 后端返回参数校验错误 | 确认字段名是小写驼峰、四个字段齐全、值为字符串、`Content-Type` 为 `application/json` |
| 日志中出现“未知脚本” | `script_id` 不在后端已知脚本分支中，检查 `/api/scripts` 的 `id`，不要手动修改 URL 中的 `script_id` |
| 详情页无法返回上一页 | 确认路由中的 `origin` 已被 `go()` 正常设置；默认回退为 “首页” |
| 登录后搜索结果不刷新 | `searchAuthor()` 递增 `seed.nonce`，若 `HomePage` 监听不到请检查 `nonce` 与 `lastSeed` 的比较逻辑 |

**章节来源**
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:10-16](file://web_api.py#L10-L16)
- [web_api.py:234-240](file://web_api.py#L234-L240)
- [frontend/src/App.tsx:36-60](file://frontend/src/App.tsx#L36-L60)
- [frontend/src/ScriptRunner.tsx:77-140](file://frontend/src/ScriptRunner.tsx#L77-L140)
- [frontend/src/AccountBar.tsx:52-135](file://frontend/src/AccountBar.tsx#L52-L135)

## 结论

Web 可视化控制台已从“设置面板 + 工作流卡片”的简易形态，发展为左右双栏、具备完整路由状态与账户状态的本地工作台：左侧导航聚焦于首页、书单、下载历史、个人信息、设置、工具六大功能区，右侧上部集中管理与 Z-Library 相关的邮箱、密码、站点及登录登出状态，下部通过 `page-scroll` 承载多页业务内容。

后端继续使用 FastAPI 提供轻量读写端点：`/api/settings` 负责 `.env` 的最小化读写，`/api/scripts` 暴露静态 schema，`/api/ws/run/{script_id}` 以白名单约束 + 临时脚本 + 逐行输出的方式执行 Python 工作流；`/api/zlib/*` 系列读取端点则统一封装凭据、代理、重试与错误归一化。

后续演进建议优先推进三项工作：一是把 `script_id`、输入路径、前后端基础地址收敛到单一可信来源，减少硬编码造成的部署摩擦；二是收紧 CORS 并启用 HTTPS，对 `.env` 所在目录施加最小权限；三是把现有的 `SettingsPanel` 能力重新整合进“设置”页，使账户栏的 `.env` 保存与页面级设置集中在同一位置，避免重复表单与状态不一致。这些改动都能在不破坏现有 API 的前提下平滑完成。