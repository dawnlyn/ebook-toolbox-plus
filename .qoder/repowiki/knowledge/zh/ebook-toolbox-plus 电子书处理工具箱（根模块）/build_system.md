## 整体情况

仓库根目录不存在任何统一构建编排文件（`Makefile`、`Dockerfile`、`docker-compose*`、`.github/workflows`），因此「构建」仍表现为两种完全独立的模式，彼此之间没有任何联合脚本或 CI 串联：

- **Python 侧（后端 + 工具脚本）**：零构建。所有 `.py` 文件通过解释器直接运行；Web 模式统一由 `python web_server.py` 启动 uvicorn 加载 FastAPI 应用（`web_api.py` 中的 `app`），运行时从 `frontend/dist` 挂载静态资源。
- **前端控制台（`frontend/`）**：Vite + React + TypeScript，由 npm scripts 链式调用 `tsc -b` + `vite build` 产出静态产物；该子工程有自己独立的依赖清单与锁文件（`package-lock.json`，同目录存在 `pnpm-lock.yaml` 但未被 scripts 引用）。

本轮新增的三条测试用例覆盖的是**运行时代码行为约束**，不改变构建期输入或产物形状：

1. **作者截断（shorten_author / MAX_AUTHOR_CHARS = 32）**：`zlibrary_async_const.py` 暴露 `MAX_AUTHOR_CHARS = 32` 与 `shorten_author(author) -> shorten_title(author, MAX_AUTHOR_CHARS)`，`book_filename` 用它决定作者区尾部；`tests/test_book_filename.py` 新增 `test_overlong_author_is_capped_at_32_characters` 验证作者区以 `…` 收尾且长度恰为 32，以及 `test_long_title_and_long_author_both_stay_within_their_own_caps` 断言标题主体按 64 字、作者按 32 字各自封顶，总长不超过 `MAX_TITLE_CHARS + MAX_AUTHOR_CHARS + 3`。
2. **同名不同书号判定 / `_reuse_path`**：`zlibrary_download_manager.py` 引入 `_reuse_path(book_id)` 在落盘前用 book_id 回查已完成记录是否指向同一本书，`tests/test_zlibrary_download_manager.py::test_reuse_path_is_taken_without_a_request`、`test_dead_reuse_path_falls_back_to_a_fresh_download`、`test_same_name_without_reuse_path_lands_a_numbered_copy` 分别断言：同书号走 `_reuse_path` 返回已有路径、原文件已不存在则回退全新下载、同名但没传 `reuse_path` 时另存 `_1` 而不是被吞掉。
3. **`_pending` 等待门与 `free_stem` 目录抢占竞态**：管理器维护 `self._pending: dict[str, asyncio.Event]`，当 `reuse_path=False` 时用 `await gate` 阻塞同名条目、计算目标 stem 后释放并通知下一个；`free_stem(directory, stem, suffix, ignore, reserved)` 配合 `ignore=source` 避免把“这本书自己的已有编号名”误判成占用——`tests/test_book_filename.py::FreeStemTests.test_ignore_lets_a_file_keep_its_own_numbered_name` 锁定这一语义（`a_1.pdf` 存在时 `free_stem(a, '.pdf', ignore=a_1)` 仍应返回 `a_1`）。`tests/test_zlibrary_async.py::test_bare_token_is_expanded_on_the_current_mirror`、`test_absolute_url_must_a_whitelisted_dl_entry`、`test_token_cannot_carry_path_separators`、`test_empty_link_raises` 与 `test_snapshot_reports_live_progress` 等既有用例保持不变。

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
| `ZLIBRARY_DOWNLOAD_CONCURRENCY` | `download_concurrency` | `5` | 下载任务并发上限，经 `clamp_concurrency()` 钳制到 1–10 范围后写回 `.env` |

实现要点：未识别的未知键会被静默忽略；缺失文件时直接返回全默认值；支持带 `export ` 前缀和单/双引号包裹值的常见 `.env` 写法。`web_api.py` 通过 `/api/settings` GET/POST 端点可直接读取并写回该 `.env` 文件（键替换顺序：`ZLIBRARY_EMAIL` / `ZLIBRARY_PASSWORD` / `ZLIBRARY_REMIX_USERID` / `ZLIBRARY_REMIX_USERKEY` / `ZLIBRARY_DOWNLOAD_DIR` / `ZLIBRARY_DOWNLOAD_CONCURRENCY`）。模板 .env.example 已同步包含 `ZLIBRARY_DOWNLOAD_DIR=` 一行及注释说明。

约束（来自 README.md 文档化要求）：Z-Library 账号信息必须从根目录的 `.env.example` 复制为 `.env` 提供（`ZLIBRARY_EMAIL` / `ZLIBRARY_PASSWORD` 或 `ZLIBRARY_REMIX_USERID` / `ZLIBRARY_REMIX_USERKEY`）。网络访问相关说明（503 挑战页求解、513/517 走浏览器、全部 HTTP 走 `curl_cffi` Chrome TLS 指纹）也在此处一并文档化。

新增 `validate_proxies(raw)`：先按 `,` 分割并 strip，随后对每条非空条目检查 `://` 是否出现，缺失时抛出 `zlibrary_async_const.ZlibConfigError("代理地址需要带协议前缀（http:// 或 socks5://）：{entry}")`；该校验在 `POST /api/settings` 中 `web_api.update_settings(...)` 写回前执行，不合法的输入不会落盘 `.env`。

并发钳制常量集中在 `env_config.py`：`DOWNLOAD_CONCURRENCY_DEFAULT = 5`、`DOWNLOAD_CONCURRENCY_MIN = 1`、`DOWNLOAD_CONCURRENCY_MAX = 10`，`clamp_concurrency(value)` 尝试 `int(str(value).strip())`，失败时退回默认值 5，再 `max(1, min(10, number))` 钳位，供 `load_zlibrary_env` 写入 `download_concurrency` 以及 `DownloadManager(limit=...)` 使用。`set_limit(...)` 在每次 `POST /api/zlib/download` 调用时重新同步最新值。

## 身份会话本地缓存

`zlibrary_async.py` 定义 `REMIX_COOKIES = ("remix_userid", "remix_userkey")` 与 `SESSION_FILE = Path(__file__).resolve().parent / "output" / "zlib_session.json"`，形成「登录 → 落盘、进程重启 → 恢复 → 校验 → 失效删档」的闭环：

| 方法 | 行为 |
|---|---|
| `login(email, password)` | 调用 EAPI 登录后将 cookies 置入实例，并在成功分支末尾调用 `await self.save_session()` |
| `save_session()` | 仅当 `remix_userid` 与 `remix_userkey` 二者均非空才落盘 JSON；父目录不存在则 `mkdir(parents=True, exist_ok=True)`；`OSError` 被吞掉以免阻塞登录流程 |
| `restore_session()` | 若已登录直接返回 `True`；文件不存在/内容不成套（非 dict 或缺任一键）返回 `False`；否则通过 `transport.adopt_cookies(...)` 灌回 curl 通道并以 GET EAPI_PROFILE_PATH 验证；存活则复用 `profile`，401/403（`alive is False`）调用 `logout()` 删档后返回 `False`，网络故障（`alive is None`）保留文件并按未登录处理 |
| `logout()` | 调用站点注销接口后删除 `SESSION_FILE`（`missing_ok=True`）；`close()` 不清理文件 |

该机制的作用域是**客户端进程内生命周期**：首次登录持久化凭据，后续重启服务端进程可无感复用，避免重复触发站点的登录挑战与 503。前端无感恢复由 `GET /api/zlib/session`（`web_api.py`）承载，返回 `{logged_in, profile}`，前端可在挂载阶段读取并决定显示账户栏状态——`AccountBar.tsx` 消费该端点，`web_api.py` 第 450 行 `@app.get("/api/zlib/session")` 直接透出 `client.logged_in` 与 `client.profile`。

本轮登录成功后的 UI 反馈增强：`AccountBar.tsx::login()` 从响应 payload 中提取 `payload.remix_userkey_present`（布尔），据此弹出两条不同的提示——真值时提示「登录成功，身份已存到本地，重启后端不用再登录」（`saved = True`，正常 success 色调），假值时提示「登录成功，但站点没返回 userkey，这次登录态存不住」（`saved = False`，以 bad=true 传入 `flash()` 渲染为红色危险色）；同时把 `onLoginState(true, payload)` 作为统一登录成功出口（配额加载与状态传播共用）。配套的 `.login-state` 文本在 App.css 中定义三套样式规则（`.login-state` 基类：`border-radius: 999px`、圆角药丸 + 玻璃半透明边框；`.login-state.ok`：success 绿色前景/边框/淡绿背景；`.login-state.off`：次要文字色）；其渲染来源即上次会话文件或 `.env` 兜底的自动恢复结果（`AccountBar` 在 `useEffect` 中于挂载时静默请求 `/api/zlib/session`，命中则 `onLoginState(true, ...)`）。`App.tsx` 中导航底部同样以 `${logged ? '已连接' : '未登录 · '}${domain}` 呈现登录拓扑。

## 入队按书号补齐作者缓存

`zlibrary_download_manager.py` 新增两条窗口常量：

| 常量 | 值 | 语义 |
|---|---|---|
| `AUTHOR_CACHE_SECONDS` | `900.0` | 缓存命中时的保留时长 |
| `AUTHOR_RETRY_SECONDS` | `120.0` | 缓存 miss/fail 后的重试间隔 |

`enqueue()` 的作者在落盘前先走一次批量补全：

1. `_needs_author(entry)` 判断是否需要补作者（基于 `book_id` 与 `book_ref`/`book_url` 是否存在）。
2. `downloaded_by_id(domain)` 只查询一次站点已下载书目，用 `downloaded_by_id()` 的结果以 `book_id` 与 token 为键建索引，并把结果连同 `ok` 标记存入 `self._author_cache = (now, domain, index, ok)`；`window = AUTHOR_CACHE_SECONDS if ok else AUTHOR_RETRY_SECONDS`。
3. 命中项回填 `title` / `href` / `book_url` / `authors`；未命中者保留原值（标题侧在文件名生成处对缺失作者打 `(Unknown)` 占位，`UNKNOWN_AUTHOR` 常量来自 `zlibrary_async_const`）。
4. 底层 `StoreSchemaTests.test_old_database_grows_the_missing_columns` 同时回归旧库兼容——`store.insert_download(db, ..., book_id, title, authors=...)` 后 `PRAGMA table_info(downloads)` 需含 `book_url` / `name_fixed` / `book_id` / `title` / `authors` 五列，旧行读空串。

这一改动让「第一次下载同一本书时，下载队列里立即能看到站点原始标题与作者数组」成为可能，同时把对站点 `EAPI_DOWNLOADED_BY_ID` 的调用限制为**每批入队一次**，不再每条任务单独请求。

## Web API 脚本路由入口（含 azw3_to_image_epub 接入）

- `web_api.get_scripts()` 暴露可执行的脚本元数据列表，`azw3_to_image_epub` 以 `{"id": "azw3_to_image_epub", ...}` 形式登记，供前端 UI 按钮枚举。
- WebSocket 端点 `/api/ws/run/{script_id}` 是通用执行通道：服务端按 `script_id` 分支，用 `textwrap.dedent` 内联生成临时脚本文件 `temp_run_{script_id}.py`（`Path(__file__).parent / f"temp_run_{script_id}.py"`），再 `exec` 执行并通过 WebSocket 把日志/输出推给前端——这意味着新增脚本只需在两个位置加一条分支即可复用整条 Web UI + WebSocket 管道。
- `azw3_to_image_epub` 分支中的调用为 `from azw3_to_image_epub import azw3_to_image_epubs` 并以 `target_dirs=[Path(target_dir)]`、`recursive={recursive}` 入参发起调用，参数来自前端表单（`target_dir` 与 `recursive` 复选框），其结果与日志沿同一管道回显到 Web UI。

## 下载入队、进度、重试与本地文件标记（运行时契约）

- 应用 lifespan 中初始化 `DownloadManager(limit=load_zlibrary_env()["download_concurrency"])` 存入 `application.state.download_manager`；请求处理中 `_download_manager(request)` 惰性创建并缓存实例，失败时置 `None` 避免崩溃传播。
- `POST /api/zlib/download` 接收 `{ link | items }`，校验后交给 `manager.enqueue(...)` 立即返回，不阻塞等待落盘——进度由 `GET /api/zlib/downloads` 拉取。
- `POST /api/zlib/downloads/clear` 新增可选 `scope` 参数：当 `scope="completed"` 时只清除状态为 `done` / `reused` 的成功完成记录，失败记录保留以便重试；默认行为不变（清空全部已完成记录）。`web_api.zlib_downloads_clear` 将 `payload.get("scope")` 透传到 `manager.clear_finished(scope=scope)`。
- `POST /api/zlib/downloads/retry`：捕获异常后以 `zlib_failure(exc)` 返回；成功后返回 `{"ok": True, **result}`（result 来自 `retry_failed()` 的内部统计），用于 UI 刷新失败行数量。
- 底层状态常量集中在 `zlibrary_download_store.py`：`ACTIVE_STATUSES = ("queued", "downloading")`、`FINISHED_STATUSES = ("done", "reused", "failed")`、`COMPLETED_STATUSES = ("done", "reused")`。`get_download_db_path(root_dir=None)` 指向 `<module>/output/downloads.sqlite3`。
- 新增 `/api/zlib/local-downloads` POST 端点（`web_api.zlib_local_downloads`），内部调用 `DownloadManager.local_matches(items)`。**本轮已改为基于站点书号与 token 判定本机已有**：`_local_markers()` 扫描 `COMPLETED_STATUSES` 下的 done/reused 记录，取 `book_id` 或 `book_url` 解析出的 `/book/<token>` 建两套索引，再由 `local_matches()` 匹配传入项的 `item.id` 与 `item.ref`（fallback 到 `item.url`）。此前按标题/作者通过 `book_filename` 做文件名匹配的旧逻辑已被替代，因此「标题 (作者)」命名规则不再参与本地命中判定。
- 并发上限 `ZLIBRARY_DOWNLOAD_CONCURRENCY`（默认 5，有效区间 1–10）通过 `POST /api/settings` 回写到 `.env` 后下次入队即刷新，无需重启；`set_limit(...)` 在每次 `POST /api/zlib/download` 时调用同步最新值。
- 失败重试的核心策略（由 `zlibrary_download_store.py` / `zlibrary_download_manager.py` 实现）：失败任务残留的 `.part` 文件被清理；记录 `status` 与 `bytes_done`/`bytes_total` 被重置到最初值后再按原编号 `enqueue`，保证重试时以全新任务重新参与并发与配额分配。

本轮入队记录扩展（对应改动）：`zlibrary_download_manager.DownloadManager.enqueue()` 现在解析入队项的 `book_id` 与 `title` 并写入 SQLite，并把作者数组经 `json.dumps(authors, ensure_ascii=False)` 持久化；文件名仍只取 `first_author`，但 `all_authors(entry.get("authors" or []))` 会清洗并去重全部作者。新增的 `BookDetailPage.tsx` 在排队体里附加 `book_id: book.id ?? ''` 与 `title: String(book.name ?? book.title ?? '')`，`api.ts` 的 `QueueItem` 接口新增同名字段标注，使前端能直接展示站点原样标题与数字书号。

**流式传输与分块写出**：`zlibrary_transport.py` 定义 `IDENTITY_HEADERS = {"Accept-Encoding": "identity"}`，所有下载请求强制使用该头并传入 `stream=True`，让 `curl_cffi.AsyncSession` 以分块响应体流式回调方式写出磁盘，而非内存读满整个响应。该改动配合后端最终地址解析后的 Range 首段逻辑：首次分段下载只写 Range 首块，后续续传基于已有文件大小定位偏移继续 `stream=True` 追加，从而支持超大电子书的分段断点续传。

**下载文件名取用策略（本轮变更）**：`zlibrary_async.py::download_book()` 增加 `final_name` 参数（默认空串）；当调用方传入非空 `final_name` 时，最终 stem 走 `stem = strip_forbidden(final_name) if final_name else book_filename(title, authors)`，即**客户端只做禁用符清理，不做二次 `shorten_title`**；仅在 `final_name` 为空时才回退到 `book_filename(title, authors)` 现拼。与之配套的 `zlibrary_async_const.py` 中 `book_filename(title, authors=None)` 改用 `shorten_author`（`MAX_AUTHOR_CHARS = 32`）对作者尾部封顶，并对去掉尾巴后的 `base = raw[:match.start()]` 执行 `shorten_title(base)`（`MAX_TITLE_CHARS = 64`），于是「经 × 100 + 余华」变成 `经×63… (余华)`，而不是把 `(余华)` 一起截短再补回 `(Unknown)`。测试 `tests/test_book_filename.py::test_truncation_only_eats_the_title_never_the_author` 与 `test_long_title_is_capped_and_the_author_still_fits` 锁定此行为。

## 本地作者落名约定的既有变更

- `zlibrary_download_manager.first_listed_author(raw)` 仅按 `AUTHOR_SPLIT = re.compile(r"[,;，；/&|]+")` 切出第一段非空片段（`chunk.strip()`），不再 strip `[ ]` 国籍括号，也不再剥掉 `著`/`译` 尾巴。方法 docstring 明确声明「其余内容一律原样保留……Windows 禁用字符由 `strip_forbidden` 逐个删除而不是替换」。
- 测试用例 `test_first_listed_author_handles_site_separators` 与新增的 `test_author_is_kept_verbatim_apart_from_separators` 共同锁定这一行为：`[日]今泉忠明` → `[日]今泉忠明`、`(英)艾比盖尔·塔克 [(英)艾比盖尔·塔克` 原样返回、`彼得 · 柏克 (Peter Burke) 著 ; 赖盈满 译` → `彼得 · 柏克 (Peter Burke) 著`。
- 该函数的影响面：`sanitize_subdir` 以外的作者字段落名均走此函数，且 `fix_names` 中对同名冲突的去重尾缀剥离依赖 `DEDUP_TAIL = re.compile(r"\s*_\d+$")`，不受本条变更影响。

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

SettingsPage 新增下载并发与代理配置区域：使用常量 `CONMIN = 1`、`CONMAX = 10` 渲染输入控件；保存时若 `Number(concurrency)` 非有限数或落在 `[CONMIN, CONMAX]` 之外，则显示中文提示信息并中止提交；通过后以 `zlibrary_download_concurrency: Math.trunc(number)` 写入后端，并从成功响应的 payload 中提取 `payload.download_concurrency ?? number` 报告实际生效值。同时读取并透传 `proxies` 字段，成功后在报告尾部追加“出口代理数量”统计文案（来源于 `payload.proxies.length` 类统计），以便确认 `.env` 中 `ZLIBRARY_PROXIES` 的持久化效果。

## 前端产物消费约定

`web_api.py` 在应用启动时判定 `frontend/dist` 是否存在，若存在则以 FastAPI `StaticFiles(directory=..., html=True)` 的形式挂载到根路径 `/`。这意味着：**只有手动或独立地在 `frontend/` 下执行过 `npm run build` 之后，`python web_server.py` 才会在端口上直接托管 HTML**。该前置条件目前由 `README.md` 的 Web 控制台说明显式列出（`cd frontend && npm install && npm run build`），仍然没有 shell 脚本或工作流强制保证。

## 前端本地下载标记约定的变更

- `api.ts` 中 `LocalCheckItem` 接口已从 `{key, title, authors}` 调整为 `{key, id?, ref?}`，`checkLocalDownloads(items: LocalCheckItem[])` 返回值仍是 `Promise<string[]>`（命中的 key 集合），仅字段结构变化。
- 所有调用方一致改为传入 `entry.key`、`entry.id`（来自 `book.id` / `row.id`）、`entry.ref`（来自 `book.url` / `row.url`）：
  - `HomePage.tsx`：赋 `ref: String(book.url ?? ''), id: book.id ?? ''`，构造 `{ key: entry.key, id: entry.id, ref: entry.ref }`。
  - `BooklistDetailPage.tsx`：赋 `ref`/`id`，映射构造。
  - `HistoryPage.tsx`：赋 `ref`/`id`，`entries.map((entry) => ({ key: entry.key, id: entry.id, ref: entry.ref }))`。
  - `BookDetailPage.tsx`：构造 `{ key: token, id: book?.id ?? '', ref: String(book?.url ?? \`/book/${token}\`) }`。
- `useLocalDownloads.ts` 保持不变地消费 `LocalCheckItem[]` 并调用 `checkLocalDownloads(list)`，新增的 id/ref 字段随入队契约透传到 `/api/zlib/local-downloads`。
- `DownloadsPage.tsx` 引入常量 `SHOW_FIX_NAMES = false`，用于条件渲染「修复名称」按钮，将该功能在默认 UI 中隐藏。

这些变更属于前端源文件的字段契约调整，不增加新的构建期依赖或产物形态变化，`tsc -b && vite build` 的构建流程保持不变。

## 测试入口

固定命令 `python -m unittest discover -s tests`（见 `README.md` 快速开始），与构建流程互不耦合。

本轮新增 `tests/test_azw3_to_image_epub.py`，覆盖：

- `jpeg(size)` 构造最小但可识别的 JPEG 负载（以 `\xff\xd8\xff\xe0` 开头）。
- `palm_doc(records_count)` 构造 16 字节 PalmDoc 头部（压缩码 17480、记录数、大小、encryption=0）。
- `rec0(image_first, title="", authors=(), cover=None, codepage=65001, header_len=264)` 组装 `MOBI` 签名头、`imageFirstRec` 偏移、EXTH_TITLE(EXTH_TITLE=503) / EXTH_AUTHOR(100) / EXTH_COVER(201) 记录；`STUB_COUNT=6` 表示 `rec0` + `文本桩 + FLIS/FCIS，随后才是页图（`IMAGE_FIRST = 1 + STUB_COUNT + 2`），以此断言工具从 `imageFirstRec` 之后正确跳过非图像记录（FLIS/FCIS/FDST/DATP/SRCS/VIDE/RESC）并截取整页 JPEG/PNG/GIF。
- 用例还借助 `zlibrary_async_const.MAX_TITLE_CHARS` 与 `book_filename` 对文件名规范化行为进行交叉验证。

同时 `test_book_filename.py` 覆盖 `strip_forbidden`、`shorten_title`、`book_filename` 三类行为；`test_zlibrary_download_manager.py` 与 `test_zlibrary_async.py` 随入队契约携带 `authors` / `book_url` 的调整，以保证 `book_filename` 能据此生成文件名。

其他既有用例 `test_env_config.py`、`test_small_tool_entrypoints.py`、`test_zlibrary_async*`、`test_zlibrary_transport.py`、`test_zlibrary_runtime.py`、`test_zlibrary_diamwall.py`、`test_zlibrary_booklist_workflow.py`、`test_duplicate_finder_workflow.py`、`test_local_ebooks_workflow.py`、`test_fix_image_epub.py` 保持不变。

本轮针对入队记录的测试补充：`test_enqueue_remembers_id_title_and_every_author` 断言 `enqueue` 落库的 `book_id`、`title`（含原始完整标题，不受 64 字截断影响）、`authors` 的 JSON 序列化结果，同时回归 `name` 仍以首位作者命名；`StoreSchemaTests.test_old_database_grows_the_missing_columns` 用仅含旧列的 SQL 建库，调用 `store.insert_download(db, ..., book_id, title, authors=...)` 后断言 `PRAGMA table_info(downloads)` 已补齐 `book_url` / `name_fixed` / `book_id` / `title` / `authors` 五列，且旧行可读到空串值。

新增会话与作者缓存的验收点：`tests/test_zlibrary_runtime.py` 覆盖 `save_session()` / `restore_session()` 的文件 I/O 与 EAPI PROFILE 校验路径；`tests/test_zlibrary_download_manager.py` 新增 `LocalTokenTests`（book_token 解析、finished+reused 合并 token、缺失文件不报告、failed/downloading 排除、book_url 为空跳过）、`test_enqueue_remembers_id_title_and_every_author`，以及通过 `AUTHOR_CACHE_SECONDS`/`AUTHOR_RETRY_SECONDS` 验证缓存窗口与 `(Unknown)` 占位的测试条目，保证「一次入队只对站点已下载书目发一次请求、命中缓存用 900s、miss/fail 用 120s 间隔重试」的行为约束。

## 结论（约束条目）

- 本仓库不存在跨层构建编排：没有顶层 `Makefile`/`Dockerfile`/CI YAML，因此不存在统一的 `make release`、`docker build`、`pytest` 等流水线入口。
- Python 依赖的唯一权威声明位置是 `README.md` 中的 `pip install ...` 行（已包含 `curl_cffi`）；不存在 `requirements.txt` 或 `pyproject.toml`。
- 前端构建唯一的官方入口是 `frontend/package.json` 中定义的 `npm run build`（等价于 `tsc -b && vite build`），其产物约定落在 `frontend/dist`。
- Web 服务启动前提：必须先在前端目录完成一次 `npm run build`，否则 `StaticFiles` 挂载分支不会生效。
- 下载并发上限的数值范围受三重一致约束：`env_config.DOWNLOAD_CONCURRENCY_MIN/MAX`（1/10）、`clamp_concurrency()` 钳位、`SettingsPage.tsx` 的 `CONMIN`/`CONMAX` 校验；`clamp_concurrency` 非法或越界输入均安全回落至默认值 5，不会导致落盘异常值。
- 代理地址必须在 POST /api/settings 阶段经 `validate_proxies` 校验，缺失 `://` 协议前缀时直接抛出 `ZlibConfigError`，写入 `.env` 之前拦截。
- 下载相关能力（入队、进度快照、清空已完成/已完成片段、重试失败项、停止任务、修复文件名）全部基于 `DownloadManager` 在进程内的运行时状态，通过 `/api/zlib/downloads`、`/api/zlib/downloads/clear`、`/api/zlib/downloads/retry`、`/api/zlib/downloads/stop`、`/api/zlib/downloads/fix-names` 暴露。
- 失败重试遵循「清理 `.part` + 重置状态与字节 + 按原编号重新入队」三件套，并通过 `DOWNLOAD_DB_ROOT`/`output/downloads.sqlite3` 中的 `downloads` 表持久化；`clear_completed_downloads` 依据 `ACTIVE_STATUSES` 筛选删除范围。
- 工具脚本经由 Web API 统一暴露的扩展点：`get_scripts()` 以 `{id: ...}` 形式登记脚本，WebSocket `/api/ws/run/{script_id}` 通过 `dedent` 内联生成 `temp_run_{script_id}.py` 并 `exec` 执行，因此新增工具脚本的构建/部署成本仅为在该端点增加一个 `elif script_id == "...": from <mod> import <entry>; <entry>(...)` 分支——本轮 `azw3_to_image_epub` 即采用该模式接入。
- **身份会话本地缓存约束**：`ZlibClient.session_file()` 固定返回 `output/zlib_session.json`；`save_session()` 仅在 `remix_userid` 与 `remix_userkey` 两者齐全时才落盘（缺任一键不做任何磁盘 IO）；`restore_session()` 只做「文件成套 → adopt_cookies → GET EAPI_PROFILE_PATH 校验」，校验失败时 `logout()` 删档，网络异常时清内存按未登录处理但**保留文件**供下次再试；`logout()` 必删文件，`close()` 不留存。
- **作者补全缓存约束**：`enqueue()` 仅在对任意入队项调用 `_needs_author()` 时才请求 `downloaded_by_id()`；结果按 `domain` 分片缓存于 `self._author_cache = (now, domain, index, ok)`；命中窗 `AUTHOR_CACHE_SECONDS`（900 s）、miss/fail 窗 `AUTHOR_RETRY_SECONDS`（120 s）；未命中项的作者区保持 `Unknown` 占位后缀，不影响 `first_listed_author` 与 `sanitize_subdir` 的既有落名算法。
- **前端挂载时无感恢复约束**：`web_api.py` 的 `@app.get("/api/zlib/session")` 返回 `{logged_in, profile}`，由 `AccountBar.tsx` 在挂载时调用，用以决定初始登录态与账户信息显示；该端点不修改服务器状态。登录后凭 `payload.remix_userkey_present` 区分「已存到本地 / 这次存不住」两条提示，`AccountBar` 左上角的 `.login-state` 文本（`ok`/`off` 两类样式，含圆角药丸边框）亦由同一登录态驱动，反映来源是当前会话文件还是 `.env` 兜底自动恢复。
- 前端 `useLocalDownloads.ts` Hook（由 `api.ts` 暴露的 `checkLocalDownloads` 调用 `/api/zlib/local-downloads`）供 HomePage、BooklistDetailPage、HistoryPage、BookDetailPage、CoverTile.tsx 在已下载徽标旁渲染蓝色「已本地下载」角标，样式为 `.cover-local` 与 `.row-local`；本轮 `LocalCheckItem` 契约已由 `{key,title,authors}` 改为 `{key,id?,ref?}`，各页面统一传 `entry.id` 与 `entry.ref`，`DownloadsPage` 通过 `SHOW_FIX_NAMES = false` 隐藏修复按钮。
- `DownloadsPage` 支持「清除已完成记录」按钮，传入 `scope=completed` 只清 done/reused，失败行保留，并汇总实时总速度（累加各活动行的 `bytes_per_second`）显示在队列标题旁。
- `zlibrary_transport.py` 中 `IDENTITY_HEADERS`（`Accept-Encoding: identity`）与 `stream=True` 分块写出属于运行时代码变更，不影响 `frontend/dist` 产物形状；`tests/test_zlibrary_transport.py` 与之对应断言流式下载行为。
- **下载文件名策略约束**：`download_book(final_name=...)` 优先使用调用方预拼的 `final_name`，仅作 `strip_forbidden` 清理，**不在客户端二次执行 `shorten_title`**；`final_name` 为空时回退 `book_filename(title, authors)`。`book_filename` 内部按 `NAME_TAIL` 正则从 `raw = strip_forbidden(title)` 尾部提取作者括号内容作为 `tail`，用 `first_author(authors) or tail` 定作者，再用 `shorten_author(tail)`（`MAX_AUTHOR_CHARS = 32`）封顶，仅对 `base = raw[:match.start()]` 执行 `shorten_title(base)`（上限 `MAX_TITLE_CHARS = 64`），因此「长书名 + 长作者」被拆成两段各自封顶；`tests/test_book_filename.py::test_truncation_only_eats_the_title_never_the_author` 与 `test_long_title_is_capped_and_the_author_still_fits`、`test_overlong_author_is_capped_at_32_characters` 为该约束的验收口。
- `tests/test_azw3_to_image_epub.py` 对 PalmDB/MOBI 头部、EXTH 记录与非图像记录过滤行为的断言，以及 `test_book_filename.py` / `test_zlibrary_download_manager.py` / `test_zlibrary_async.py` 的既有调整，均只对测试覆盖与数据契约生效，不触及构建系统与产物形状。
- `test_zlibrary_download_manager.py` 新增 `LocalTokenTests` 覆盖：book_token 解析（`/book/<token>/...` 提取、无 book 路径为空）、finished+reused 两条记录合并 token、缺失文件不报告、failed/downloading 被排除、book_url 为空时跳过，以及 `test_clear_completed_scope_spares_failures` 与 `store.clear_completed_downloads` 用例——验证仅删除 done/reused、运行中与失败的记录不受影响。
- 本次入队记录扩展（`enqueue` 写入 `book_id`/`title`/JSON 化的 `authors`，`BookDetailPage.tsx` 传递 `book_id`/`title`，`all_authors()` 清洗去重）同样不改变 `frontend/dist` 产物形状，因为涉及的 TypeScript 类型与运行时字段仅在运行时序列化，不引入新的构建期依赖或产物形态变化。
- **下载复用与等待门约束**：`_reuse_path(book_id)` 通过 book_id 比对已完成记录决定是否走已有文件，`_pending[book_id]` 以 `asyncio.Event` 为门同步同名条目避免目录抢占；`free_stem(directory, stem, suffix, ignore, reserved)` 在目标 stem 被占时生成 `stem_N`，并通过对 `ignore` 传入源文件自身编号来避免自占自。`tests/test_zlibrary_async.py::test_reuse_path_is_taken_without_a_request`、`test_dead_reuse_path_falls_back_to_a_fresh_download`、`test_same_name_without_reuse_path_lands_a_numbered_copy` 与 `tests/test_book_filename.py::FreeStemTests.test_ignore_lets_a_file_keep_its_own_numbered_name` 共同锁定了这三条。
- `first_listed_author` 的作者原样保留约定（不 strip `[ ]`、不剥 `著`/`译`）与 `local_matches` 改用 `id`/ref` + `_local_markers()` 扫描 done/reused 记录判定的新算法，共同构成本轮下载管理的核心行为变更；测试 `test_first_listed_author_handles_site_separators` 与 `test_author_is_kept_verbatim_apart_from_separators` 作为该约定的验收口。
- 本仓库的所有运行时优化（会话缓存、作者缓存、流式分块写出、Range 首段 + 续传）与文件名取用策略调整均不改变构建期输入与 `frontend/dist` 产物，构建系统本身仍维持「无顶层编排、Python 零构建、前端 tsc -b + vite build」的既定形态。
- 本轮新增的测试用例（作者截断 32 字、同名不同书号的复用/另存分支、`_reuse_path`/`_pending` 等待门与 `free_stem` 自占回避）仅覆盖 `zlibrary_async_const.py`、`zlibrary_download_manager.py`、`zlibrary_async.py` 中的运行时路径，**不涉及任何 Makefile/Dockerfile/CircleCI/YAML 的变更**，对 `frontend/dist` 产物形状无影响。登录态提示（`remix_userkey_present` 分支文案）与 `.login-state` CSS（`ok`/`off` 两修饰类）均为前端源内变更，走 `npm run build`（`tsc -b && vite build`）照常产出，不引入新的构建期依赖或产物形态变化。
