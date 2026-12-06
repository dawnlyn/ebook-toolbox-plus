## 总体情况

本仓库由两层技术栈组成，各自使用不同的依赖声明方式：

- **Python 层**：根目录下散落约 20 个 `.py` 脚本与工作流文件（`Zlibrary.py`、`web_api.py`、`web_server.py`、`library_index.py`、`local_ebooks_workflow.py`、`download_from_zlibrary_booklist.py`、`env_config.py`、`zlibrary_runtime.py`、`zlibrary_async*.py` 等），通过相对导入互相引用；顶层 **没有** `requirements.txt`、`pyproject.toml`、`setup.py`、`setup.cfg` 或 `Pipfile`。第三方依赖未集中声明，也没有 lockfile。
- **前端层**：`frontend/` 子项目是独立的 Node 应用，使用 npm（`package.json` + `package-lock.json` + `pnpm-lock.yaml`），构建器为 Vite，语言为 TypeScript。

## Python 层现状

### 第三方依赖来源

Python 代码主要使用三类外部库，均通过 `import` 直接引入，没有集中清单：

| 模块 | 使用位置 | 用途 |
|---|---|---|
| `curl_cffi`（`curl_cffi.requests.AsyncSession`） | `Zlibrary.py`、`download_from_zlibrary_booklist.py` | 以 Chrome 浏览器 TLS 指纹发起 HTTP 请求 |
| `beautifulsoup4`、`lxml` | Z-Library 页面解析相关脚本 | HTML 文档解析 |
| `selenium` | `download_from_zlibrary_booklist.py::_render_page_sync` | 驱动 headless Chrome 渲染书单页 DOM |
| `fastapi`、`uvicorn`、`pydantic` | `web_api.py`、`web_server.py` | Web API 与 WebSocket 服务端 |
| `pyperclip` | `collect_local_ebooks.py`、`download_from_zlibrary_booklist.py` | 系统剪贴板读取 |
| `send2trash` | `remove_duplicates_on_report.py` | 调用系统回收站移动重复文件 |
| `docx2txt`、`ebooklib` | `doc2md.py`、`rename_epub_with_catalog.py` | doc/docx/ePub 处理 |
| `pywin32` | Windows 平台工具脚本 | Windows 特定能力 |
| `sqlite3`、`hashlib`、`pathlib` 等 | `library_index.py` 及多个脚本 | Python 标准库，无需安装 |

**内部模块组织**：根目录下的 `zlibrary_download_manager`、`zlibrary_async`、`zlibrary_async_const`、`zlibrary_async_dom`、`zlibrary_transport`、`zlibrary_diamwall` 等以「脚本即包」的相对导入形式被其他脚本引用，不经过 pip 注册，属于既有约定。

### README.md 中的依赖登记

`README.md` 的「快速开始」章节是唯一面向用户的官方依赖列表，包含如下安装命令与环境变量配置：

```bash
pip install curl_cffi beautifulsoup4 lxml fastapi uvicorn pyperclip selenium docx2txt ebooklib send2trash pywin32
```

环境变量段记录了以下字段（`.env.example` → `.env`），现已扩展第 7 项下载并发配置：

| 字段 | 环境变量键 | 类型 | 默认值 | 说明 |
|---|---|---|---|---|
| `email` | `ZLIBRARY_EMAIL` | `str` | `""` | Z-Library 邮箱 |
| `password` | `ZLIBRARY_PASSWORD` | `str` | `""` | 密码 |
| `remix_userid` | `ZLIBRARY_REMIX_USERID` | `str` | `""` | Remix 用户 ID |
| `remix_userkey` | `ZLIBRARY_REMIX_USERKEY` | `str` | `""` | Remix 用户密钥 |
| `proxies` | `ZLIBRARY_PROXIES` | `list[str]` | `[]` | 逗号分隔的代理 URL 列表（逐项 strip 去空白，支持 http:// 与 socks5://，留空直连） |
| `domain` | `ZLIBRARY_DOMAIN` | `str` | `z-library.sk` | z-library.sk / z-lib.sk / 1lib.sk，默认 z-library.sk |
| `download_dir` | `ZLIBRARY_DOWNLOAD_DIR` | `str` | `""` | 下载落盘目录；值经 `replace("\\", "/")` 统一后传给 `ZlibClient.resolve_download_dir` |
| `download_concurrency` | `ZLIBRARY_DOWNLOAD_CONCURRENCY` | `int` | `5` | 并行下载数，经 `clamp_concurrency` 钳制到 [1, 100] 区间 |

### 版本锁定情况

- **Python**：**无任何 lockfile 或版本锁定文件**。运行环境完全依赖宿主 Python 解释器及其 pip 全局状态，不同机器上安装的 `curl_cffi`、`fastapi`、`requests` 等版本可能不同，从而可能影响行为。
- **前端**：`frontend/package.json` 中大部分依赖使用较宽泛的 `^` 范围（如 `react` `^19.2.4`、`vite` `^8.0.4`、`typescript` `~6.0.2`），而 `frontend/package-lock.json` 记录了确定性的锁版本。因此只有前端的构建产物在相同 Node 环境下可复现。

## 前端层依赖管理

`frontend/package.json` 是关键依赖入口，内容要点：

- `type: "module"`，`private: true`。
- 运行时依赖仅两个：`react`、`react-dom`。
- 开发依赖包括 `@eslint/js`、`@types/node`、`@types/react*`、`@vitejs/plugin-react`、`eslint`、`eslint-plugin-react-hooks`、`eslint-plugin-react-refresh`、`globals`、`typescript`、`typescript-eslint`、`vite`。
- Scripts 提供 `dev` (`vite`)、`build` (`tsc -b && vite build`)、`lint`、`preview`}。
- `frontend/.gitignore` 忽略 `node_modules`，符合 npm 惯例。

Vite + ESLint + TypeScript 的组合全部在 `devDependencies` 中，生产构建只产出静态资源。

### 前端新增组件与路由

本次迭代新增三个前端页面与对应依赖点：

- **`DownloadsPage.tsx`**：拉取 `/api/zlib/downloads`，展示编号/状态/文件名/路径/进度/时间，使用 `progressPercent`/`formatBytes`/`formatStamp`/`STATUS_LABELS` 从 `api.ts` 导出计算显示值；首次进入与每次切回本页都重新读取，当后端返回 `running > 0` 时按 `POLL_MS = 1000ms` 轮询，空闲后停止定时器（依靠刷新按钮）。`clearDownloads()` 清理已完成条目后再次 load() 刷新。
- **`SettingsPage.tsx`**：GET `/api/settings` 加载 `ServerConfig`（含 `email`/`password`/`remix_userid`/`remix_userkey`/`domain`/`download_dir`/`download_concurrency`），POST 写回 `zlibrary_email/password/remix_userid/remix_userkey/download_dir/download_concurrency`；并发输入走前端校验 `CONMIN=1`、`CONMAX=100`，再 `Math.trunc(number)` 提交。
- **`App.tsx`**：注册 `downloads`/`settings` 两个导航项，路由通过 switch 映射到 `DownloadsPage` 和 `SettingsPage`；`downloads` 与 `profile`/`settings` 等主导航页均接受 `active={pane.key === active}` 作为活跃性标志，首页面凭此主动 load 而非后台轮询。`changeDomain` 同时写入 localStorage，避免切换站点时重复请求登录信息。
- **`useDownloadedTokens.ts`**：改为仅按 `logged` 触发一次（内部用 `started.current` 记录已启动，`useEffect` 的 `deps` 仅为 `[logged]`），避免切换站点时重复调用 `/api/zlib/history`；`reload` 显式暴露以便组件手动刷新。
- **`api.ts`**：新增 `DownloadRecord`/`DownloadList extends ZlibEnvelope`/`QueueItem` 接口；新增 `bookKey(book)`（从 `/book/<token>/` 抽 10 位 token）、`formatSize(extension, size)`；下载相关辅助函数 `progressPercent(record)`（done/reused 返回 100）、`formatBytes(value)`、`formatStamp(raw)`；`status_labels` 映射为 `STATUS_LABELS`。

### 前端新增组件不会改变运行时依赖集合

上述新组件全部只 import `react`（`useState`/`useEffect`/`useCallback`/`useRef`）以及同仓库的 `./api` 与兄弟组件，因此 `frontend/package.json` 的运行时依赖集合仍保持 `{"react":"^19.2.4","react-dom":"^19.2.4"}`，开发依赖保持不变。

## 私有源 / 代理配置

当前仓库中没有发现 PyPI 私有源（如 `pip.conf`、`.netrc`、`PIP_TRUSTED_HOST`、GOPRIVATE 之类的等价物）相关配置，也没有私有 registry 设置。

Z-Library 的网络访问可通过两种途径间接控制代理与域名：
- **`.env` 方式**：`env_config.load_zlibrary_env` 解析 `ZLIBRARY_PROXIES`（逗号分割转为 `list[str]`）、`ZLIBRARY_DOMAIN`（字符串）、新增的 `ZLIBRARY_DOWNLOAD_DIR`（转义为 POSIX 路径）与 `ZLIBRARY_DOWNLOAD_CONCURRENCY`（钳制到 [1, 100]），供下游消费；`get_zlib_client_for_state` 会取 `proxies or None` 传给 `ZlibClient`，`download_dir` 则由 `download` / `download/directory` 端点显式传给 `ZlibClient.resolve_download_dir`。
- **域名分流**：`domain` 查询参数经 `normalize_domain` 归一后作为 `.sk` / `1lib.sk` 分流依据，同时 `DEFAULT_DOMAIN = "1lib.sk"` 作为最后兜底默认域；下载入口的 host 必须来自 `DOMAIN_CHOICES` 白名单。

## 关键约束与约定

1. **Python 依赖未在仓库中登记**——不存在 `requirements*.txt`、`pyproject.toml`、`setup.py`、`setup.cfg`、`Pipfile` 或任何 lockfile。新增 Python 第三方包只需 `pip install` 后直接 `import` 即可运行，这是当前实现事实上的规则，但会损害可复现性。`README.md` 是唯一的对外声明的安装入口，需要随实现改动同步更新。
2. **前端依赖必须经 npm 安装**——所有依赖通过 `frontend/package.json` 声明并生成 `package-lock.json`（以及 `pnpm-lock.yaml`），`node_modules` 被 git ignore。新增前端依赖应遵循 `npm i <pkg>` → `frontend/package.json` 变更的方式；新组件不应额外添加 runtime dependency，现有组件均只依赖 `react` 与本仓库内的 `./api`。
3. **脚本间共享代码以同目录相对导入形式组织**——形成一种隐式的「脚本即包」约定，但没有包元数据；新增的 `zlibrary_download_manager`、`zlibrary_async`、`zlibrary_async_const`、`zlibrary_async_dom`、`zlibrary_transport`、`zlibrary_diamwall` 同样属于此类，无需额外 manifest。
4. **网络配置倾向通过 .env 注入**——`ZLIBRARY_EMAIL/PASSWORD/REMIX_USERID/REMIX_USERKEY/PROXIES/DOMAIN/DOWNLOAD_DIR/DOWNLOAD_CONCURRENCY` 全部经由 `load_zlibrary_env` 读取为固定 dict，未知键静默丢弃；缺失文件也安全返回默认值。`POST /api/settings` 会按行写回 `.env`，因此 UI 设置的变更会持久化到同一文件。
5. **依赖更新流程**：Python 工具走 pip + 宿主环境，前端工具走 `npm ci`/`npm install` + `package-lock.json`，两者之间没有统一的刷新脚本。
6. **Web 端点权限采用白名单策略**——只有 `EAPI_READ_ONLY` 中显式列出的方法才暴露给前端，写入类方法不在此表中，因而不可从 API 触发。
7. **错误响应必须走 ZLIB_ERROR_STATUS**——`zlib_failure` 依据 `code` 映射 401/400/409/502/504/500；未知 code 统一降级为 500。
8. **下载任务为入队 + 轮询语义**——`POST /api/zlib/download` 立即返回任务 id，实际执行交给 `DownloadManager`（由 lifespan 初始化，受 `limit=download_concurrency` 控制）；`GET /api/zlib/downloads` 返回记录/运行数/并发上限/下载目录，`POST /api/zlib/downloads/clear` 仅清空已完成条目；旧同步 batch 端点（50 条上限 + 专用超时）已被删除。
9. **下载列表页仅在活动状态时轮询**——`DownloadsPage` 以 `POLL_MS=1000` 间隔轮询，当 `running` 变为 0 时清除定时器；切换到非 active tab 时也不会残留计时器。（`useEffect` 回调中通过 `alive` 标志确保卸载后不再操作）。
10. **设置页对并发做前端前置校验**——`Number.isFinite` 检查加 `CONMIN=1`、`CONMAX=100` 范围校验，再通过 `Math.trunc` 提交；后端侧仍有 `clamp_concurrency` 的 `[1,100]` 钳制，两者共同保证有效范围。
11. **`useDownloadedTokens` 只按 `logged` 触发一次**——用 `useRef` 的 `started.current` 标记，避免切站重复调 `/api/zlib/history`；`reload` 显式暴露供外部按需刷新。
12. **`App.tsx` 的新页面通过 `active` 标志决定自身加载时机**——`DownloadsPage`/`ProfilePage`/`SettingsPage` 都不主动后台轮询，而是由父级传入 `active={pane.key === active}` 表明当前可见，减少不必要的请求。
13. **`api.ts` 是前端对外 API 契约的唯一入口**——`API_BASE`、`WS_BASE`、`ZLIB_DOMAINS`、`ZlibDomain`、`Book`、`ZlibEnvelope`、`StoredParam/saveParam` 前缀 `param_zlib_`、`bookKey`、`formatBytes`、`formatStamp`、`DownloadRecord`/`DownloadList`/`progressPercent` 等均集中定义，各页面组件仅消费这些导出，不得各自维护同名常量。
14. **下载入口强制白名单**——POST `/api/zlib/download` 的 `link` 必须经 `resolve_download_target` 校验：URL 形式要求 host ∈ `DOMAIN_CHOICES` 且 path 以 `/dl/` 起头；裸 token 形式禁止出现 `/`、`\` 或 `..`。
15. **凭据不得原样返回前端**——`redact_secrets` 对 `remix_userkey`、`password` 替换为 `***`，下游 handler 返回的 payload 必须先经过该函数。
