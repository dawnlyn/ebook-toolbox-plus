## 整体情况

仓库根目录不存在任何统一构建编排文件（`Makefile`、`Dockerfile`、`docker-compose*`、`.github/workflows`），因此「构建」仍表现为两种完全独立的模式，彼此之间没有任何联合脚本或 CI 串联：

- **Python 侧（后端 + 工具脚本）**：零构建。所有 `.py` 文件通过解释器直接运行；Web 模式统一由 `python web_server.py` 启动 FastAPI，运行时从 `frontend/dist` 挂载静态资源。
- **前端控制台（`frontend/`）**：Vite + React + TypeScript，由 npm scripts 链式调用 `tsc -b` + `vite build` 产出静态产物；该子工程有自己独立的依赖清单与锁文件。

本轮迭代在前端新增了两个页面组件并扩展了路由、状态钩子与 API 契约（详见下文），**没有改动任何构建配置**。`frontend/package.json`、`vite.config.ts`、三个 `tsconfig.*` 均保持原样，`npm run build` 命令语义不变。

## Python 侧约定

- **依赖声明**：集中记录在根级 `README.md` 的「快速开始」章节，安装命令为 `pip install curl_cffi beautifulsoup4 lxml fastapi uvicorn pyperclip selenium docx2txt ebooklib send2trash pywin32`；不存在 `requirements.txt` / `pyproject.toml`。
- **环境变量配置**：共享解析逻辑位于根目录 `env_config.py`（导出 `ENV_FILE`），被下游脚本通过 `load_zlibrary_env(env_path)` 获取配置字典。当前支持的键与默认值约定如下：

| `.env` 键 | 返回字段 | 默认值 | 语义 |
|---|---|---|---|
| `ZLIBRARY_EMAIL` | `email` | `""` | Z-Library 邮箱账号 |
| `ZLIBRARY_PASSWORD` | `password` | `""` | Z-Library 密码 |
| `ZLIBRARY_REMIX_USERID` | `remix_userid` | `""` | Remix 用户 ID |
| `ZLIBRARY_REMIX_USERKEY` | `remix_userkey` | `""` | Remix 用户密钥 |
| `ZLIBRARY_PROXIES` | `proxies` | `[]` | 逗号分隔代理地址列表，逐段去空白后丢弃空串 |
| `ZLIBRARY_DOMAIN` | `domain` | `"z-library.sk"` | z-library 域名字符串 |
| `ZLIBRARY_DOWNLOAD_DIR` | `download_dir` | `""` | 下载基础目录；反斜杠自动替换为正斜杠，未设置时回退到模块目录下 `output/zlibrary` |
| `ZLIBRARY_DOWNLOAD_CONCURRENCY` | `download_concurrency` | `5` | 下载任务并发上限，经 `clamp_concurrency()` 约束后写回 `.env` |

实现要点：未识别的未知键会被静默忽略；缺失文件时直接返回全默认值；支持带 `export ` 前缀和单/双引号包裹值的常见 `.env` 写法。`web_api.py` 通过 `/api/settings` GET/POST 端点可直接读取并写回该 `.env` 文件（键替换顺序：`ZLIBRARY_EMAIL` / `ZLIBRARY_PASSWORD` / `ZLIBRARY_REMIX_USERID` / `ZLIBRARY_REMIX_USERKEY` / `ZLIBRARY_DOWNLOAD_DIR` / `ZLIBRARY_DOWNLOAD_CONCURRENCY`）。模板模板 `.env.example` 已同步包含 `ZLIBRARY_DOWNLOAD_DIR=` 一行及注释说明。

约束（来自 README.md 文档化要求）：Z-Library 账号信息必须从根目录的 `.env.example` 复制为 `.env` 提供（`ZLIBRARY_EMAIL` / `ZLIBRARY_PASSWORD` 或 `ZLIBRARY_REMIX_USERID` / `ZLIBRARY_REMIX_USERKEY`）。网络访问相关说明（503 挑战页求解、513/517 走浏览器、全部 HTTP 走 `curl_cffi` Chrome TLS 指纹）也在此处一并文档化。

## 下载入队与进度（仅运行时影响）

- 应用 lifespan 中初始化 `DownloadManager(limit=load_zlibrary_env()["download_concurrency"])` 存入 `application.state.download_manager`；请求处理中 `_download_manager(request)` 惰性创建并缓存实例，失败时置 `None` 避免崩溃传播。
- `POST /api/zlib/download` 接收 `{ link | items }`，校验后交给 `manager.enqueue(...)` 立即返回，不阻塞等待落盘——进度由 `GET /api/zlib/downloads` 拉取，`POST /api/zlib/downloads/clear` 仅清空已完成条目。
- `set_limit(load_zlibrary_env()["download_concurrency"])` 在每次调用 `POST /api/zlib/download` 时同步最新并发上限，从而在 `/api/settings` 改完 `.env` 后可热生效（得益于 `(host, email, password, tuple(proxies))` 的客户端指纹重建机制）。
- 此前存在的同步版 `POST /api/zlib/download/batch` 已被删除，50 本上限与专用下载超时也已移除。
- `@app.get("/api/zlib/download/directory")` 返回 `ZlibClient.resolve_download_dir(config.get("download_dir") or None)` 的计算结果，增加 `configured: bool` 标识是否显式设置了 `ZLIBRARY_DOWNLOAD_DIR`。

## 前端构建体系（frontend/）

| 项目 | 值 |
|---|---|
| 包管理器 | npm（`package-lock.json` 锁定版本，同时存在 `pnpm-lock.yaml` 但未使用该脚本） |
| 构建配置 | `frontend/vite.config.ts`（仅启用 `@vitejs/plugin-react`，无额外插件） |
| 类型检查 | TypeScript ~6.0.2，三个 tsconfig：`tsconfig.json` → `tsconfig.app.json` + `tsconfig.node.json` |
| Lint | ESLint ^9.39.4 + typescript-eslint |
| 脚本 | `dev`: `vite`；`build`: `tsc -b && vite build`；`lint`: `eslint .`；`preview`: `vite preview` |
| 技术栈 | React ^19.2.4 + react-dom + @types/react@^19 + Vite ^8.0.4（package.json 声明） |

关键行为：
1. `npm run build` 先执行 `tsc -b` 做增量 TS 编译，再交给 `vite build` 输出生产产物；二者顺序耦合，缺少任一步构建都会失败。
2. `package.json` 内 `"type": "module"`，故源码与配置文件均走 ESM。
3. 未设置环境变量（如代理、API 基址等），因此生产构建只使用 Vite 默认输出（`dist`），`web_api.py` 通过 `Path(__file__).parent / "frontend" / "dist"` 挂载静态资源。

本轮新增的两个页面组件均由 Vite 在编译期一并打包进 `frontend/dist`，无需改动 `package.json` 或 `vite.config.ts`：

- **`DownloadsPage.tsx`**：导入 `fetchDownloads`、`formatBytes`、`formatStamp`、`progressPercent`、STATUS_LABELS 与类型 `DownloadList`/`DownloadRecord`（定义于 `api.ts`），首次进入时拉取 `GET /api/zlib/downloads`，渲染编号/状态/文件名/路径/字节进度/时间列；任务列表中任一记录的 `bytes_done !== bytes_total`（任务正在运行）时启动 1000ms 轮询间隔更新显示，空闲后清除定时器。
- **`SettingsPage.tsx`**：GET `/api/settings` 加载保存的 `download_dir`，提交时将 `directory.trim()` 作为 `zlibrary_download_dir` 字段 POST 回去，并在本地校验 `ZLIBRARY_DOWNLOAD_CONCURRENCY ∈ [1..100]`（由服务端断言最终保证合法）。
- **`App.tsx`**：注册 `downloads` / `settings` 两个 `NavKey`，在 `NAV` 数组中以 `['downloads', '下载列表']` 与 `['settings', '设置']` 暴露；在 `case 'downloads'`、`case 'settings'` 分支内以首次进入条件触发异步请求，从而在切换出页面后仍保活页面数据。
- **`useDownloadedTokens.ts`**：`useDownloadedTokens(domain, logged)` 改为登录后只对初始 domain 执行一次 `GET /api/zlib/history` 拉取 token，不再随 domain 变化重查，避免站点切换导致的重复请求（`history` 接口本身仍接受可选的 `domain` 参数用于按域过滤）。

## 前端产物消费约定

`web_api.py` 在应用启动时判定 `frontend/dist` 是否存在，若存在则以 FastAPI `StaticFiles(directory=..., html=True)` 的形式挂载到根路径 `/`。这意味着：**只有手动或独立地在 `frontend/` 下执行过 `npm run build` 之后，`python web_server.py` 才会在端口上直接托管 HTML**。该前置条件目前由 `README.md` 的 Web 控制台说明显式列出（`cd frontend && npm install && npm run build`），仍然没有 shell 脚本或工作流强制保证。

## 测试入口

固定命令 `python -m unittest discover -s tests`（见 `README.md` 快速开始），与构建流程互不耦合；`tests/test_zlibrary_async*`、`tests/test_env_config.py`、`tests/test_small_tool_entrypoints.py`、`tests/test_zlibrary_transport.py` 覆盖异步客户端、`.env` 解析（含 `ZLIBRARY_DOWNLOAD_DIR` 反斜杠归一化断言）、小型 CLI 入口点以及下载传输逻辑。

## 结论（约束条目）

- 本仓库不存在跨层构建编排：没有顶层 `Makefile`/`Dockerfile`/CI YAML，因此不存在统一的 `make release`、`docker build`、`pytest` 等流水线入口。
- Python 依赖的唯一权威声明位置是 `README.md` 中的 `pip install ...` 行（已包含 `curl_cffi`）；不存在 `requirements.txt` 或 `pyproject.toml`。
- 前端构建唯一的官方入口是 `frontend/package.json` 中定义的 `npm run build`（等价于 `tsc -b && vite build`），其产物约定落在 `frontend/dist`。
- Web 服务启动前提：必须先在前端目录完成一次 `npm run build`，否则 `StaticFiles` 挂载分支不会生效。
- 下载相关能力（入队、进度快照、清空已完成）全部基于 `DownloadManager` 在进程内的运行时状态，通过 `/api/zlib/downloads`、`/api/zlib/downloads/clear` 暴露；并发上限 `ZLIBRARY_DOWNLOAD_CONCURRENCY`（默认 5）通过 `POST /api/settings` 回写到 `.env` 后下次入队即刷新，无需重启。
- 前端 `DownloadsPage.tsx` / `SettingsPage.tsx` / `App.tsx` 的新增路由与 `useDownloadedTokens.ts` 的单次登录查询逻辑、`api.ts` 新增的 `DownloadRecord`/`DownloadList`/`bookKey`/`progressPercent`/`formatBytes`/`formatStamp` 与 localStorage 键前缀 `param_zlib_` 均属于运行时/源码层面的变更，不改变 `tsc -b && vite build` 这一构建流程及其产物约定。
