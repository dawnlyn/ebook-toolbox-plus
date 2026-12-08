## 整体结论

本仓库为「脚本库 + Web API + React 前端」混合形态，依赖管理分为两条互不相干的链路。本轮对 `frontend/src/AccountBar.tsx` 与 `frontend/src/App.css` 的改动聚焦于登录成功后的提示分支（依据 `payload.remix_userkey_present` 显示「已存到本地/这次存不住」）、按钮左侧的 `.login-state` 文本标签及其 ok/off 圆角边框样式；未新增任何前端依赖，`frontend/package.json`、`package-lock.json`、`pnpm-lock.yaml` 均未变动。

- **根级 Python 层**：不声明任何依赖清单，运行时直接 import 已安装到环境的第三方库。
- **frontend/ 子项目**：独立的 Node 应用，用 npm（`package.json`）声明依赖，并同时提交 `package-lock.json` 与 `pnpm-lock.yaml` 两份锁文件；`node_modules` 被 `.gitignore` 忽略。
- **tests/**：纯 unittest，不引入任何第三方测试包。

## 关键文件

| 文件 | 角色 |
| --- | --- |
| `frontend/package.json` | 前端唯一依赖来源，`"private": true`, `"type": "module"` |
| `frontend/package-lock.json` | npm 安装的完整解析树锁 |
| `frontend/pnpm-lock.yaml` | pnpm 安装的完整解析树锁 |
| `frontend/.gitignore` | 忽略 `node_modules` |
| `README.md` | 顶层 pip install 流程的对外文档 |
| `zlibrary_async.py` | 定义 `SESSION_FILE = Path(...)/output/zlib_session.json`，`login()` 持久化 `remix_userid`/`remix_userkey`，`restore_session()` 重启灌回并校验，`logout()` 清理，`close()` 保留 |
| `web_api.py` | GET `/api/zlib/session` 返回 `{logged_in, profile}` 供前端挂载时无感恢复 |
| `frontend/src/AccountBar.tsx` | 挂载时用 `queueMicrotask` 静默请求 `/api/zlib/session`，`payload.logged_in` 时回填登录态并加载配额；`login()` 分支以 `payload.remix_userkey_present` 区分「身份已存到本地」/「这次登录态存不住」提示；以 `login-state ok/off` 文本渲染左侧登录状态标签，`title` 附带凭据来源说明 |
| `frontend/src/App.css` | 含全局变量、glass-panel、表单以及 `.login-state` / `.login-state.ok` / `.login-state.off` 三类登录态样式规则（基础圆角边框 + 内边距 + 浅色字体，ok 叠加绿色主题色，off 叠加灰色主题色） |
| `frontend/src/api.ts` | 定义 `LocalCheckItem`（`key` + 可选 `id`/`ref`）、`QueueItem.book_id`/`title`、`authorNames` 等契约 |
| `zlibrary_async_const.py` | 文件名规则常量：`NAME_TAIL` 正则匹配「标题(作者)」尾缀，`shorten_title` 仅对标题 base 截断至 `MAX_TITLE_CHARS=64`，`shorten_author(limit=MAX_AUTHOR_CHARS=32)` 独立截断作者括号部分，`book_filename` 从名字尾提取作者后用 `(stem, author)` 拼名 |

## Python 层依赖策略

根目录不存在 `requirements.txt`、`requirements*.txt`、`pyproject.toml`、`setup.py`、`setup.cfg`、`Pipfile`、`Poetry.lock`、`uv.lock` 等任一依赖声明或 lockfile 文件。脚本通过相对导入互相引用并 import 第三方包（如 `requests`、`zlibrary_*`、`curl_cffi`、`fastapi`），版本由调用方运行环境决定。

受此影响的约定（基于现有实现推导出的行为模式）：
- 新增 Python 三方包时只需 `pip install` 后在代码中 import 即可，但需要手动同步更新 `README.md` 的安装说明——该文档是唯一的对外安装入口。
- `.env` 中的环境变量（`ZLIBRARY_EMAIL/PASSWORD/REMIX_USERID/REMIX_USERKEY/PROXIES/DOMAIN/DOWNLOAD_DIR/DOWNLOAD_CONCURRENCY`）通过 `load_zlibrary_env` 读取为固定 dict，未知键静默丢弃，作为配置注入而非依赖解析。
- 会话凭据走 `output/zlib_session.json` 文件路径常量 `SESSION_FILE = Path(__file__).resolve().parent / "output" / "zlib_session.json"`，属于运行期状态而非依赖配置；`login()` 以 `json.dumps(pairs, ensure_ascii=False, indent=2)` 写入，`OSError` 被吞掉以保证登录成功优先；`logout()` 删除该文件，`close()` 不做操作。
- 入队作者补全使用 `DownloadManager._author_cache: (stamp, domain, index, ok)` + `AUTHOR_CACHE_SECONDS = 900.0` / `AUTHOR_RETRY_SECONDS = 120.0`，全部缓存在进程内存，不引入持久化文件或额外依赖。

## 前端层依赖策略

`frontend/package.json` 是本项目前端的**唯一权威依赖来源**：
- 运行时仅两个生产依赖 `react`（`^19.2.4`）与 `react-dom`（`^19.2.4`）；其余均为 devDependencies（Vite 8、TypeScript ~6.0.2、ESLint 9 生态、`@vitejs/plugin-react`、`typescript-eslint`、`globals`、`eslint-plugin-react-*`）。
- scripts 暴露 `dev/build/lint/preview` 四命令。
- 未引入任何额外 runtime dependency；本轮新增的登录提示逻辑仅通过已有 `zlibRequest` 复用既有网络栈，`package.json` 未被修改。

锁文件方面，同时存在 `frontend/package-lock.json` 与 `frontend/pnpm-lock.yaml`，均由 git 追踪。`node_modules` 被 `.gitignore` 忽略。这意味着同一份源码可由 npm 或 pnpm 安装器解析，两者的锁定树共同被纳入版本控制。

## 测试依赖约束

`tests/` 全部使用标准库 `unittest`（`test_book_filename.py`、`test_local_ebooks_workflow.py`、`test_small_tool_entrypoints.py`、`test_env_config.py`、`test_zlibrary_download_manager.py`、`test_zlibrary_async.py` 等），没有 `pytest`、`mock` 以外的其他第三方测试框架（`unittest.mock` 为标准库模块）。被测模块本身作为直接 import 的目标进入测试进程。

## 关键约束与约定

1. **Python 依赖未在仓库中登记**——不存在 `requirements*.txt`、`pyproject.toml`、`setup.py`、`setup.cfg`、`Pipfile` 或任何 Python lockfile；新增 Python 三方包通过 pip 安装后再 import，并由 `README.md` 承载对外安装说明。
2. **前端依赖必须经 npm 安装**——`frontend/package.json` 是唯一来源，生成 `package-lock.json`（另有 `pnpm-lock.yaml`），`node_modules` 被忽略。
3. **脚本间共享代码以同目录相对导入形式组织**——形成隐式的「脚本即包」约定，没有包元数据。
4. **网络与下载配置倾向通过 .env 注入**——`load_zlibrary_env` 读取为固定 dict，未知键静默丢弃。
5. **Web 端点权限采用白名单策略**——只有 `EAPI_READ_ONLY` 中显式列出的方法才暴露给前端。
6. **错误响应走 ZLIB_ERROR_STATUS**——`zlib_failure` 依据 `code` 映射 401/400/409/502/504/500，未知 code 降级为 500。
7. **下载列表页仅在活动状态时轮询**——`DownloadsPage` 以 `POLL_MS=1000` 间隔轮询，`running` 变为 0 时清除定时器。
8. **设置页对并发做前端前置校验**——`CONMIN=1`、`CONMAX=10`，`Number.isFinite` + 范围校验 + `Math.trunc` 提交；后端 `clamp_concurrency` 同样钳制到 `[1, 10]`。
9. **`useDownloadedTokens` 只按 `logged` 触发一次**——`useEffect deps=[logged]`，内部用 `started` 标记防止重查，`reload` 暴露供外部刷新。
10. **`App.tsx` 的新页面通过 `active` 标志决定加载时机**——各页面都不主动后台轮询。
11. **`api.ts` 是前端对外 API 契约的唯一入口**——`API_BASE`、`WS_BASE`、`ZLIB_DOMAINS`、`ZlibDomain`、`Book`、`ZlibEnvelope`、前缀 `param_zlib_`、`formatBytes`、`formatStamp`、`DownloadRecord`/`DownloadList`/`progressPercent` 等均集中定义；当前 `LocalCheckItem` 为 `{ key, id?, ref? }` 形式，不再携带 title/authors。
12. **下载入口强制白名单**——`link` 经 `resolve_download_target` 校验：host ∈ `DOMAIN_CHOICES` 且 path 以 `/dl/` 起头；裸 token 禁止出现 `/`、`\`、`..`。
13. **凭据不得原样返回前端**——`redact_secrets` 对 `remix_userkey`、`password` 替换为 `***`。
14. **失败重试语义**——`POST /api/zlib/downloads/retry` 先 `reset_records` 清除残留 `.part` 并重置状态与字节，再重新入队。
15. **配额检查改为 60s 窗口缓存 + 本地扣减**——下载成功时才在缓存值上扣减，复用已有文件时不扣减。
16. **`/api/zlib/local-downloads` 的双端点契约**——`GET` 仍返回 `tokens` 字段（兼容旧逻辑）；新增 `POST` 接收 `items: LocalCheckItem[]`，后端按标题 (作者) 匹配规则在下书目录里找文件并返回命中的 key 集合。
17. **`clear_completed` 的语义契约**——`scope='completed'` 仅删除成功完成记录，运行中与失败的记录不受影响。
18. **测试无需额外依赖包**——整个 `tests/` 目录仅使用 Python 标准库 `unittest`（含 `unittest.mock`）与被测模块自身。
19. **新增脚本复用既有 Web 执行模型**——`azw3_to_image_epub.py` 在 `web_api.py` 中以 `id="azw3_to_image_epub"` 注册，CLI 接口 `--target-dir` (`nargs='+')` 与 `--recursive`，通过 ScriptRunner 按钮触发。
20. **`zlibrary_transport.py` 的流式下载契约**——`CurlTransport.fetch_binary` 通过 `IDENTITY_HEADERS = {"Accept-Encoding": "identity"}` 与 `stream=True` 分块写出；DiamWall 挑战页在下载前先求解 discard，避免写入不完整体。
21. **入队记录的数据库持久化扩展**——`enqueue()` 解析入队项的 `book_id`/`title` 写入 SQLite，并把全部作者数组经 `json.dumps(authors, ensure_ascii=False)` 存入 `authors` 列；`first_author` 仍用于文件名提取，新增 `all_authors()` 清洗并去重全部作者。
22. **前端本地下载标记从 `{key,title,authors}` 演进为 `{key,id?,ref?}`**——`LocalCheckItem.key` 保持为书名，`id`/`ref` 为可空扩展字段，`DownloadsPage` 通过 `SHOW_FIX_NAMES = false` 隐藏修复按钮，所有消费端（`HomePage`、`BookDetailPage`、`BooklistDetailPage`、`HistoryPage`）一律传入 `entry.id`、`entry.ref`，由 `useLocalDownloads.ts` 与 `api.ts` 共同维护这一契约。
23. **会话凭据本地缓存**——`ZlibClient.login()` 把 `remix_userid`/`remix_userkey` 写入 `output/zlib_session.json`；`restore_session()` 在客户端新建时尝试读回并 `adopt_cookies`，再用 GET EAPI_PROFILE_PATH 校验：有效则复用、`session_alive()` 返回 `False` 时调 `logout()` 删档、返回 `None`（网络故障）时清空 cookies 但**保留文件**，`logout()` 删档而 `close()` 保留。
24. **`/api/zlib/session` 暴露登录态**——GET 路由直接返回 `{"logged_in": bool(client.logged_in), "profile": client.profile}`，由 `AccountBar.tsx` 挂载时在 `queueMicrotask` 中静默拉取一次，成功时回设 `onLoginState(true, profile)` 并加载配额。
25. **入队按书号批量补齐作者**——`enqueue()` 先用 `_needs_author()` 判断是否至少有一条“有 `book_id` 或 `book_ref` 但无 authors”的条目，若是则一次性调 `downloaded_by_id(domain)` 拿到站点已下载书目并按数字书号及 `/book/<token>/` token 建索引；`downloaded_by_id()` 带 TTL：命中缓存且 `(domain, now-stamp) < AUTHOR_CACHE_SECONDS(=900s)` 直接返回，失败分支走更短的 `AUTHOR_RETRY_SECONDS(=120s)` 冷却，`_author_loading` 防并发重复请求；未命中留 `Unknown` 占位。
26. **下载文件名取值与作者独立截断**——`zlibrary_async_const.py` 中 `NAME_TAIL` 正则匹配「标题 (作者)」尾缀；`shorten_title(limit=MAX_TITLE_CHARS=64)` 仅对去掉尾缀后的**标题 base** 截断，`shorten_author(limit=MAX_AUTHOR_CHARS=32)` 独立对作者括号内容截断；`book_filename()` 先截取作者括号、再处理标题 base 截断，最后拼装为 `"%s (%s)" % (stem, author or UNKNOWN_AUTHOR)`。因此长书名截成 `…` 时不会波及作者括号，也不会产生 `Ge…` 这类被截断的作者后被补回 `Unknown` 的情况；`strip_forbidden()` 负责过滤 Windows 非法字符并剔除控制字符与末尾空格句点，`first_author()` 从 `authors` 列表或名字尾尾缀二选一，多作者场景仍只取第一位用于文件名，`all_authors()`` 则保留全部去重结果用于入库。
27. **测试用例随文件名语义同步演进**——`tests/test_book_filename.py` 新增 `shorten_author` 与 `...` 收尾断言覆盖 `MAX_AUTHOR_CHARS=32`；`tests/test_zlibrary_async.py` / `tests/test_zlibrary_download_manager.py` 增加同名不同书号复用判定、`_reuse_path`、`_pending` 等待门以及 `free_stem` 目录抢占竞态分支用例；原有 `strip_forbidden` / `shorten_title` / `NAME_TAIL` / `fix_names` / `local_matches` 等行为仍被覆盖，测试结构与技术栈（纯 unittest）保持不变。
28. **AccountBar 登录态提示与样式契约**——`AccountBar.tsx` 的 `login()` 分支在 `payload.ok` 后以 `saved = Boolean(payload.remix_userkey_present)` 区分提示文案：`true` → 「登录成功，身份已存到本地，重启后端不用再登录」（`bad=false`），`false` → 「登录成功，但站点没返回 userkey，这次登录态存不住」（`bad=true`）；渲染区 `<span className={\`login-state ${logged ? 'ok' : 'off'}\`}>` 提供「已登录」/「未登录」文本，`title` 属性附带「身份来自上次保存的登录态，重启后端后自动恢复」或「未登录：点「登录」后身份会存到本地，重启不必再登」的说明文字；`App.css` 中 `.login-state` 定义基础圆角边框 + 内边距 + 浅色字体，`.login-state.ok` 叠加绿色主题色，`.login-state.off` 叠加灰色主题色，三者构成登录状态的前端可见标识。