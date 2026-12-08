## 1. 使用的方案

本仓库没有引入 `python-dotenv`、`pydantic-settings`、`toml`、YAML 或 KMS 等第三方配置框架。配置系统由五部分组成：

- **后端 `.env` 解析器**（`env_config.py`）：自实现轻量级解析，在 Web API 层承载 Z-Library 凭据、代理、域名、下载目录与并发数，每次请求重新加载以支持热更新；提供 `DOWNLOAD_CONCURRENCY_DEFAULT=5` / `DOWNLOAD_CONCURRENCY_MIN=1` / `DOWNLOAD_CONCURRENCY_MAX=10` 常量与 `clamp_concurrency(value)`，将并发钳制到 **[1, 10]**；`validate_proxies(raw)` 强制每条代理必须含 `://` 协议前缀，否则抛 `ZlibConfigError("代理地址需要带协议前缀（http:// 或 socks5://）：...")`。
- **后端 FastAPI 应用**（`web_api.py`）：暴露 `/api/settings`（GET 返回当前 .env 配置；POST 经 Pydantic `EnvConfigModel` 校验后回写 `.env`），以及下载入队、历史记录、重试、停止三个端点；通过 Lifespan 创建共享的 `DownloadManager`；同时作为统一编排枢纽调度 zlibrary_workflows、duplicate_finder_workflow、misc_utilities 工作流脚本，其中 `fix_image_epub` 与新版 `azw3_to_image_epub` 均通过 `run_script_websocket` 内联生成临时脚本后子进程执行；前者走 argparse 独立取参，后者从 WebSocket 参数 `target_dir` / `recursive` 组装调用。**`/api/zlib/session`（GET）** 新增加密会话状态查询端点，返回 `{logged_in, profile}`，内部直接读 `client.logged_in` 与 `client.profile`，供前端挂载时无感恢复身份。
- **持久化队列与配额缓存**（`zlibrary_download_manager.py` + `zlibrary_download_store.py`）：基于 SQLite 表 `downloads` 保存任务状态、进度、错误、时间戳以及新增的 `book_url`、`name_fixed`、`book_id`、`title`、`authors` 字段；在内存中维护运行中的字节计数器与速率窗口的快照；内置 60s 窗口的下载配额本地扣减缓存。作者补全缓存 `_author_cache = (0.0, "", None, False)` 与 `AUTHOR_CACHE_SECONDS = 900.0` / `AUTHOR_RETRY_SECONDS = 120.0` 常量：`downloaded_by_id()` 按 `(stamp, domain, cached, ok)` 元组判断 TTL——成功拉取后冷 15 分钟，失败仅冷却 2 分钟，未命中不逐条发请求也不阻塞入队；并发保护靠 `_author_loading` 单飞旗标。**新增 `_pending: dict[str, asyncio.Event]` 等待门** 与 `_reuse_path(book_id)` 复用判定，使同名同书号任务在目录抢占竞争下仍只落盘一个文件；配合 `free_stem(directory, stem)` 做后缀递增避让 (`_1`, `_2`)。
- **身份会话缓存**（`zlibrary_async.py`）：`SESSION_FILE = Path(__file__).resolve().parent / "output" / "zlib_session.json"`；`save_session()` 只对 `REMIX_COOKIES = ("remix_userid", "remix_userkey")` 两项取值，缺一整体放弃落盘；`restore_session()` 五步过滤 + `session_alive()` 三态校验；`logout()` 清 `cookies/profile/logged_in` 并删除 `SESSION_FILE`；`close()` 不调 `logout()`。服务端返回给 `/api/zlib/login` 的 `profile.remix_userkey_present` 布尔标志用于区分「真的写入了本地」还是「站点没回 userkey」。
- **前端控制台**（React + Vite + TypeScript，位于 `frontend/src/`）：使用 `localStorage` 持久化站点选择等参数，`zlibRequest()` 统一封装 fetch 与 `ZlibEnvelope`；新增 `DownloadsPage` / `SettingsPage` / **`useLocalDownloads.ts`**，分别消费 `/api/zlib/downloads`（含重试/停止按钮）、GET/POST `/api/settings`、以及 `checkLocalDownloads(items)` → `POST /api/zlib/local-downloads`；`useDownloadedTokens.ts` 登录后仅一次拉取历史 token。`BookDetailPage.tsx` 入队时附带 `book_id` 与 `title` 两个字段，使入队记录携带站点的数字书号与原标题。新增 **登录态视觉反馈**：`AccountBar.tsx` 在登录成功分支读取 `payload.remix_userkey_present`，分别渲染 `已存到本地，重启后端不用再登录` 与 `登录成功，但站点没返回 userkey，这次登录态存不住` 两行提示；在登录按钮左侧注入 `<span className="login-state …">`，显示 `已登录` / `未登录` 文本与圆角边框样式（`.login-state` / `.login-state.ok` / `.login-state.off`），tooltip 说明登录态来源为上次会话文件或 `.env` 兜底自动恢复；相关规则新增于 `App.css`。

## 2. 核心文件

- `env_config.py`：导出 `ENV_FILE`、`DOWNLOAD_CONCURRENCY_DEFAULT=5`、`DOWNLOAD_CONCURRENCY_MIN=1`、`DOWNLOAD_CONCURRENCY_MAX=10`、`load_zlibrary_env(env_path=None)`、`clamp_concurrency(value) -> int`、`validate_proxies(raw) -> list[str]`。
- `web_api.py`：从 `env_config` 导入 `load_zlibrary_env` / `ENV_FILE` / `clamp_concurrency` / `validate_proxies`，并负责把 `.env` 变更视为影响 `ZlibClient` 存活的有效事件（fingerprint 变化触发旧连接释放与新客户端创建）。
- `zlibrary_download_store.py`：同上文。提供 `COMPLETED_STATUSES`、`clear_completed_downloads`、`reset_name_marks`、`count_unfixed_name_rows`；**新增 `_COLUMNS` 尾部四项 `book_id` / `title` / `authors` 及对应的 `_ADDED_COLUMNS` 补齐语句（`TEXT NOT NULL DEFAULT ''`）**，使旧库自动增长出新列。
- `zlibrary_download_manager.py`：
  - **命名策略重构**：`enqueue()` 在构造 record 时用 `book_filename(hint, authors)` 一次性拼好最终名称并存入 `name`，随后把这个完整字符串（而非原来的 hint）传给 `self._spawn(record_id, link, name, subdir, domain)` ——即**名字在入队这一刻一次成型**；下游 `_spawn` → `download_book(link, ..., final_name=name)` 把这个名字作为 `final_name` 透传给异步客户端。
  - 常量 `ALLOWED_DL_PREFIX="/dl/"`、`MAX_ERROR_LENGTH=300`、`QUOTA_CACHE_SECONDS=60.0`、`RATE_WINDOW_SECONDS=0.5`、`UNKNOWN_AUTHOR = "Unknown"`。
  - `first_listed_author(raw)` 不再 strip `[ ] 【】` 与著译尾巴，`title_key(value)` 做 `isalnum()` 过滤的小写归一化，`_file_digest(path)` 按 1 MiB chunk 算整个文件的 md5，`_local_markers()` 扫描 `fetch_downloads(statuses=COMPLETED_STATUSES)` 的所有 `done`/`reused` 记录建立 `ids`/`tokens` 双索引用于本地下载判定。
  - `_tasks` 已改为 `dict[int, Task]`，键为 `record_id`；`stop(record_id)` 精确定位单个任务并将状态置为 `"failed"`、`error="已停止下载（不保留进度）"`；`retry_failed()` / `retry_record(record_id)` 重置 `path=""`、`bytes_done=0`、`bytes_total=0`、`error=""`、`finished_at=""` 后重新入队；`_progress()` 基于 `_rate_window` 计算近 0.5s 窗口内的 `bytes_per_second`。
  - **新增等待门语义**：实例级 `self._pending: dict[str, asyncio.Event] = {}`，`_await_pending(task_id)` 在 `task_id` 存在且 `self._tasks[task_id].status == "downloading"` 时 `await gate.wait()`；`_mark_done(task_id)` 在写入 `"done"` 后检查该 task_id 对应的 pending gate 是否存在且仍在字典里，若是则 pop 出来并 `set()`；**`_reuse_path(book_id)`** 先查 SQLite `downloads` 中同一 `book_id` 是否已有 `status IN ('done','reused')` 的行，命中则直接用其 `path` 并立即标记 `"reused"` 完成、不发起任何请求；未命中时走正常 `_spawn` 路径。
  - `enqueue()` 在真正 `_spawn` 之前加一层 `waiter = self._pending.get(book_id)`：**同名书号的任务若已有其他线程在下载同一 `book_id`，本次入队被挂起等待，而不是产生重复文件名冲突**；挂起期间占位条目在 `start_time` 上体现，轮询结果包含 `"waiting"` 态。失败回收时使用 `try: ... except KeyError: pass` 清理 `self._pending[task_id]`，避免泄漏 Event。
  - `free_stem(base, suffix=".epub")` 输出形如 `a.epub` / `a_1.epub` / `a_2.epub` 的唯一基名，是目录抢占竞态下的后备避让手段。
- `zlibrary_async_const.py`：
  - **常量重排与扩展**：`NAME_TAIL = re.compile(r"\s*\(((?:[^()]|\([^()]*\))*)\)$")`，`WINDOWS_FORBIDDEN`，`MAX_TITLE_CHARS = 64`，**`MAX_AUTHOR_CHARS = 32`**，`FALLBACK_STEM = "book"`，`UNKNOWN_AUTHOR = "Unknown"`。
  - **`shorten_author(author, limit=MAX_AUTHOR_CHARS)`**：对 `strip_forbidden(author)` 后若超长则截断并在末尾追加 `…`，保证 Windows 路径不会因多作者译者串被撑爆。
  - **`book_filename(title, authors)` 行为**：先用 `strip_forbidden(title)` 清洗，再用 `NAME_TAIL.search` 匹配末尾括号尾缀 `tail`；若 `authors` 非空且可取出首位作者，则 `author = first_author(authors)`，**base 被切掉尾缀（`raw[: match.start()]`）**，对 base 做 `shorten_title(base)` 得到 `stem`，作者部分再经 `shorten_author(author)` 裁剪到 `MAX_AUTHOR_CHARS`，最后返回 `"%s (%s)" % (stem, author or UNKNOWN_AUTHOR)`。因此：**截断只作用于标题部分，不会吞掉作者括号**；已有尾缀且作者相同则直接原样返回，避免形如 `X (余华) (余华)` 的重复括号。
  - 同步更新后的 **`all_authors(authors) -> list[str]`** 接受字符串或 `{'author':...}` 条目，`strip_forbidden` 后去重保留原始顺序，为空则返回空列表。
  - **`free_stem(directory, stem, suffix=".epub", ignore=())`**：遍历 `{stem}{suffix}` / `{stem}_1{suffix}` / `{stem}_2{suffix}` …，首个不存在于 `directory.iterdir()` 的名称即为返回，`ignore` 集合用于排除源文件。
- `zlibrary_async.py`：
  - **`download_book(..., final_name="", ...)` 签名扩展**：`stem = strip_forbidden(final_name) if final_name else book_filename(title, authors)` —— **有 final_name 时不再二次短标题**，只做禁字符清除以防名字里夹路径分隔符；无 final_name 时才退回到 `book_filename` 现拼。这是本轮最关键的行为迁移：命名决策全部上移至调用方（`DownloadManager`）。同时 `_reuse_path(book_id)` 在调用方处被用于决定是否需要真实下载，失败时回退到新文件名分支。
  - `SESSION_FILE = Path(__file__).resolve().parent / "output" / "zlib_session.json"` 和 `REMIX_COOKIES = ("remix_userid", "remix_userkey")` 常量；`login()` 末尾调用 `save_session()`；`save_session()` 只对 `REMIX_COOKIES` 两项取值，缺一整体放弃落盘；`restore_session()` 五步过滤 + `session_alive()` 三态校验；`logout()` 清 `cookies/profile/logged_in` 并删除 `SESSION_FILE`；`close()` 不调 `logout()`。
- 前端相关：
  - `frontend/src/useLocalDownloads.ts`：新建 Hook，对外暴露 `mark()`；传入契约已由 `{key,title,authors}` 迁移为 `{key,id?,ref?}`。
  - `frontend/src/api.ts`：新增 `interface LocalCheckItem { key: string; id?: string | number; ref?: string }` 与函数 `checkLocalDownloads(items): Promise<string[]>`；**新增 `QueueItem.book_id?: string | number` 与 `QueueItem.title?: string`**。
  - `frontend/src/AccountBar.tsx`：**登录成功分支**根据 `payload.remix_userkey_present` 显示不同 toast；**登录按钮左侧**渲染 `.login-state` 文本，class 在 `logged ? 'ok' : 'off'` 间切换，tooltip 说明登录态来源为上次会话文件或 `.env` 兜底；`login()` 成功后继续调 `loadQuota()`。
  - `frontend/src/App.css`：新增 `.login-state` / `.login-state.ok` / `.login-state.off` 三类 CSS 规则（`white-space: nowrap`、圆角胶囊、`.ok` 用 `--success-color` 及绿色描边背景、`.off` 使用 `--text-secondary`）。
  - `frontend/src/DownloadsPage.tsx`：**新增常量 `SHOW_FIX_NAMES = false`** 并在 JSX 中以条件包裹 Fix Names 按钮；`load()` 填充 `limit`、`directory`、`records`、`running`。
  - `frontend/src/HomePage.tsx`、`HistoryPage.tsx`、`BooklistDetailPage.tsx`：调用 `local.mark(tiles.map(({ entry }) => ({ entry.key, id: entry.id, ref: entry.ref })))`。
  - `frontend/src/BookDetailPage.tsx`：`download()` 中为入队项附加 `book_id: book.id ?? ''` 与 `title: String(book.name ?? book.title ?? '')`。

## 3. 架构与约定

### 3.1 `.env` 语法约定

`.env` 行处理见 `env_config.py` 的 `_parse_env_line`：忽略空行与 `#` 注释、剥离前缀 `export `、必须含 `=`，对称 `'")` 会被剥掉。详见下表：

| .env 键 | 字典返回值键 | 默认值 | 用途 |
|---|---|---|---|
| `ZLIBRARY_EMAIL` | `email` | `""` | Z-Library 邮箱 |
| `ZLIBRARY_PASSWORD` | `password` | `""` | Z-Library 密码 |
| `ZLIBRARY_REMIX_USERID` | `remix_userid` | `""` | Remix ID |
| `ZLIBRARY_REMIX_USERKEY` | `remix_userkey` | `""` | Remix Key |
| `ZLIBRARY_PROXIES` | `proxies` | `[]` | 逗号分隔代理列表，空项剔除，写入前经 `validate_proxies` 校验 |
| `ZLIBRARY_DOMAIN` | `domain` | `""` | Z-Library 域名 |
| `ZLIBRARY_DOWNLOAD_DIR` | `download_dir` | `""` | 下载目标目录，反斜杠→正斜杠规范化 |
| `ZLIBRARY_DOWNLOAD_CONCURRENCY` | `download_concurrency` | `5` | 最大并行下载任务数，经 `clamp_concurrency` 钳制到 **[1, 10]** |

### 3.2 配置文件位置

`ENV_FILE = Path(__file__).resolve().parent / ".env"`，即当前脚本所在目录的父目录（仓库根）下；`zlib_async.SESSION_FILE = <module_dir>/output/zlib_session.json`，`save_session()` 会 `mkdir(parents=True, exist_ok=True)` 建目录；任何 `OSError` 都被 `except OSError: pass` 吞掉。

### 3.3 加载时机与层叠关系

不存在多环境层叠。CLI/脚本入口捕获异常后打印 `读取 .env 账号配置失败: {e}` 继续执行；Web 入口 GET `/api/settings` 每次都实时读 `.env`，POST 写入同一 `ENV_FILE`；`get_zlib_client_for_state` 每次请求重新载入 `.env`，并通过 `(host, email, password, tuple(proxies))` 计算 fingerprint，变化时释放旧连接复用 `ZlibClient`。

### 3.4 前端配置存储约定

- 站点域名单一来源为 `ZLIB_DOMAINS`，`App.tsx` 用 `storedParam('domain', ZLIB_DOMAINS[0])` 读取；localStorage 命名空间前缀 `param_zlib_`，由 `storedParam(key)` / `saveParam(key, value)` 在 `api.ts` 内拼接。
- 前后端网络访问统一经由 `zlibRequest()`，所有响应标准化为 `ZlibEnvelope{ ok, error?, items? }`。
- `SettingsPage.tsx` 新增 `CONMIN = 1`、`CONMAX = 10`，保存时对 `Number(concurrency)` 做预检并提交 `Math.trunc(number)`；同时读取并回传 `proxies` 字段。
- **`DownloadsPage.tsx` 新增 `SHOW_FIX_NAMES = false` 开关**，默认隐藏 Fix Names 按钮。**本地下载标记接口契约由 `{key,title,authors}` 迁移为 `{key,id?,ref?}`**。`useDownloadedTokens` 的 effect 依赖数组 `[logged]`，`started.current` 为 `boolean`，仅在首次登录且未启动过时分页抓取 `/api/zlib/history`。
- **登录态 UI 约定**：`AccountBar.tsx` 在登录成功时渲染 `.login-state` 元素，`className={\`login-state ${logged ? 'ok' : 'off'}\`}`，文案随 `logged` 切换 `已登录` / `未登录`；tooltip 描述“身份来自上次保存的登录态”或“未登录：点「登录」后身份会存到本地”；toast 消息区分 `payload.remix_userkey_present` 真/假两种分支，分别表达“已存到本地，重启后端不用再登录”与“站点没返回 userkey，这次登录态存不住”。CSS 由 `.login-state`（白边圆角胶囊）、`.login-state.ok`（绿字+绿色半透明背景+描边）、`.login-state.off`（次要文字色）三套规则构成，统一置于 `App.css` 中登录按钮段落附近。

### 3.5 下载队列、历史记录与重试接口契约

- `POST /api/zlib/download`：接收 JSON body `{ link?: string, items?: [...] }`；`manager.enqueue(items, subdir, domain)` 立即返回 `ok=True, ids=[...], queued=len(ids), limit=manager.limit`。**`enqueue()` 对每个 entry 用 `book_filename(hint, authors)` 计算 `name` 并传入 `final_name` 到下载流程**，同时回填 `authors/title/book_id/book_url`。
- `GET /api/zlib/downloads`：返回 `{ records, running, limit, download_directory }`；`DownloadsPage` 每秒轮询运行态；`bytes_per_second` 由后端 `_progress()` 按 0.5s 窗口计算。**`records` 中包含 `status="waiting"` 的占位条目，对应同一 `book_id` 正在被其他任务独占下载**。
- **`POST /api/zlib/downloads/clear`**：body 可选 `{ scope?: "completed" }`；**当 `scope === "completed"` 时调用 `store.clear_completed_downloads` 仅删除 `status IN ("done","reused")` 的行，失败行和运行中的行全部保留**。
- **`POST /api/zlib/local-downloads`**：接收 JSON body `{ items: [LocalCheckItem] }`；后端逐项取出 `item.key`、`item.id` 与 `book_token(item.ref ?? item.url)`，与 `_local_markers()` 建立的 `ids`/`tokens` 索引求并集后返回命中 `key` 集合；**不再按「标题 (作者)」文件名规则比较磁盘文件名**。
- **`GET /api/zlib/session`**：无需认证，返回 `{"logged_in": bool(client.logged_in), "profile": client.profile}`。
- `POST /api/zlib/logout`：调 `client.logout()`，清理 `SESSION_FILE`，返回 `{ok: True, logged_in: False}`。
- **`POST /api/download-names/fix`**：返回 `{ ok:true, checked, renamed, already, failed, skipped, unknown }`，**`ambiguous`/`unmatched` 键已不在返回体中**，同名歧义进入三阶段收敛分不出时按 `Unknown` 占位落盘；`reset_name_marks` 清空全部 `name_fixed` / `error`。
- `GET /api/download-names/count` 返回 `{ ok: true, count: n }`。
- `POST /api/download-names/reset` 返回受影响更新行数。
- `POST /api/zlib/downloads/retry`：body 可选 `{ id }`；`POST /api/zlib/downloads/stop`：body 可选 `{ id }`。
- 同步批量端点 `/api/zlib/download/batch` 已被移除；单条 `/api/zlib/download` 不再设定 50 本上限，并发由 `download_concurrency` 决定。
- 历史分页接口 `/api/zlib/history` 通过 `useDownloadedTokens` 一次性拉取。

### 3.6 配额窗口缓存约定

`DownloadManager` 初始化 `self._quota = (0.0, None)`；`_quota_exhausted(client)` 在不到 `QUOTA_CACHE_SECONDS`（60s）时返回缓存结果；`_spend_quota()` 在成功后对同一缓存字典做一次 `daily_remaining -= 1`；任何异常都静默返回 `False`，不阻止队列推进；`ACTIVE_STATUSES = ("queued", "downloading")` 用于 `running` 计数。

### 3.7 下载目录与路径安全约定

- `ZLIBRARY_DOWNLOAD_DIR` 的值仅做 `strip()` 与反斜杠→正斜杠替换，不做绝对路径存在性校验。
- `subdir` 经 `sanitize_subdir` 过滤，空串、`.`、`..` 不进入目标目录拼接。
- `resolve_download_target` 要求主机名在 `DOMAIN_CHOICES` 白名单内且路径必须以 `/dl/` 开头。

### 3.8 身份会话缓存约定（`zlibrary_async.py`）

- `SESSION_FILE = <module_dir>/output/zlib_session.json`；`save_session()` 只对 `REMIX_COOKIES = ("remix_userid", "remix_userkey")` 做取值，**两项缺一即整体放弃落盘**。
- `restore_session()` 严格五步过滤：文件存在 → `json.loads` → `REMIX_COOKIES` 全部非空 → `transport.adopt_cookies(pairs, self.domain)` → `session_alive()` 真实校验；**401/403 视为明确过期，走 `await self.logout()` 删文件；网络异常 `session_alive` 返回 `None`，不清文件、保持未登录**。
- `login()` 成功后一定写 `save_session()`；`logout()` 清内存状态并 `SESSION_FILE.unlink(missing_ok=True)`；`close()` 不调 `logout()`，文件仍存在、下次 `restore_session()` 能继续复用——这正是“重启后不必重新登录”的实现基础。
- `_describe_session(transport)` 产出 `logged_in/remix_userid/remix_userkey_present/remix_userkey_masked/transport`，**`remix_userkey` 以 `%s…(%d chars)` 脱敏后返回**，完整凭据不出边界。其中 `remix_userkey_present` 为布尔信号，向后传给前端用于区分“本地确实保留了 userkey”与“站点拒绝返回 userkey”。

### 3.9 fix_image_epub 专属配置约定

- 目标目录默认取自模块级 `DEFAULT_TARGET_DIRS = [Path(r'K:\\Downloads')]`，可通过 `argparse --target-dir` 覆盖。
- `output_path_for(source)` 生成 `source.with_name(f'{source.stem}.fixed.epub')`。
- 检测方式为扫描 CSS 条目中是否存在 `OVERRIDE_MARKER = 'image-fit override'`；存在则跳过。
- `fix_directory` 返回 `{'fixed': N, 'skipped': N, 'failed': N}` 汇总；日志写入目标目录下的 `fix_image_epub_log.log`。
- 递归开关默认 `recursive=False`。

### 3.10 azw3_to_image_epub 专属配置约定

- 该工具**不使用 `.env`**，完全通过 argparse CLI 参数驱动：`--target-dir` 与 `--recursive`。
- 通过 `web_api.py` 的 `run_script_websocket(script_id="azw3_to_image_epub")` 编排时，WebSocket 参数 `target_dir` 会做反斜杠双写保护，`recursive` 取值为 `"true"` 才为真。
- 输出后缀固定 `.epub`，文件名用 `zlibrary_async_const.book_filename(title, authors)` 生成 `标题 (作者).epub`，写在原书同目录，**不改动源文件**。
- 日志文件名常量 `LOG_FILENAME = "azw3_image_epub_log.log"`；无效输入统一抛 `NotImageBook` 归入 `skipped`。
- 生成的 EPUB 3 容器满足 mimetype 首条目且 `compress_type == zipfile.ZIP_STORED`，`META-INF/container.xml` 指向 `OEBPS/content.opf`，语言字段硬编码 `und`。

### 3.11 作者补全缓存约定（`zlibrary_download_manager.py`）

- 常量 `AUTHOR_CACHE_SECONDS = 900.0`（成功）、`AUTHOR_RETRY_SECONDS = 120.0`（失败），配合实例级 `_author_cache = (0.0, "", None, False)` 与 `_author_loading = False`。
- `downloaded_by_id(domain)` 判断窗口：`now - stamp < window` 命中则直接返回 `cached`；`window` 由 `ok` 位决定用 900s 还是 120s；`cached_domain != domain` 时视为失效；`_author_loading` 为真则返回 `cached or {}`。
- `_load_downloaded_by_id(domain)` 构建 `{id: payload, token: payload}` 双键索引；抛异常则 `return {}, False` 标记失败。
- `_needs_author()` 判定条件是 `not isinstance(entry, dict)` 或 `authors` 非空时直接 `False`，只有 `authors` 为空且存在 `book_id`/`book_token(book_url)` 时才需要补齐。
- 命中索引后的回填顺序：`authors = all_authors([hit.get("author")])`、`title = hit.get("title")`、`book_id = hit.get("id")`、`book_url = hit.get("href")`；**永不因缓存缺失而丢失入队参数**。

### 3.12 书名片段与入队字段约定

- `zlibrary_async_const.py` 提供 `strip_forbidden(text)`、`shorten_title(title, limit=64)`、`shorten_author(author, limit=32)`、`first_author(authors)`、**`all_authors(authors)`**、**`book_filename(title, authors)`**、**`free_stem(directory, stem, suffix, ignore)`**。
- `DownloadManager.enqueue()` 接受 `items` 内 `dict` 形式的 `{link, filename_hint, authors, book_ref, book_id, title}`，**在入队时一次性 `book_filename(hint, authors)` 产出 `name`，并以 `final_name=name` 传入下游 `download_book`，让异步层只做 `strip_forbidden`**。
- **等待门约定**：同一 `book_id` 的多个入队项共享同一个 `asyncio.Event` 门，后到的任务 `await _pending[book_id]` 阻塞直至首个下载完成并被 `_mark_done` 唤醒；完成后从 `self._pending` pop 出事件，避免 Event 泄露。

### 3.13 流式传输头约定（`zlibrary_transport.py`）

- 模块级常量 `IDENTITY_HEADERS = {"Accept-Encoding": "identity"}` 与 `CHUNK_SIZE = 1 << 16`（64 KiB）。
- `CurlTransport._request` 的 `stream` 参数：仅在 `stream=True` 时向底层注入 `{"stream": True}`；`fetch_binary` 对每个可能遭遇 WAF 的下载 GET 一律以 `IDENTITY_HEADERS` 与 `stream=True` 发起，先调 `_first_chunk(stream, url, status)` 预读首块做 HTML 检测，再循环写出到临时 `.part` 文件，每写一个 chunk 就累计 `written` 并回调 `on_progress(written, total)`。

### 3.14 文件名校验与取用策略

- **入队即定名**：`DownloadManager.enqueue()` 中 `name = book_filename(hint, authors) if (hint or authors) else ""`，并把该完整字符串传给 `self._spawn(record_id, link, name, subdir, domain)`。
- **下游零二次截断**：`zlibrary_async.download_book(..., final_name=..., on_progress=None)` 中 `stem = strip_forbidden(final_name) if final_name else book_filename(title, authors)` —— **有 final_name 时跳过 `book_filename` 的全部逻辑，仅做 `strip_forbidden` 清除 Windows 禁用字符**。
- **`book_filename` 语义**：通过 `NAME_TAIL` 正则匹配名字尾的 `((...))` 作者括号；当 `authors` 可提供首位作者时，base 被切掉尾缀后再 `shorten_title(base)`，从而保证 64 字限制只吃标题，不会把作者括号截成 `Ge…` 再被兜底补回 `Unknown`；**作者部分额外经 `shorten_author` 裁剪到 `MAX_AUTHOR_CHARS=32`**，防止多作者译者串顶爆 Windows 路径长度；已有尾缀且作者相同则原样返回，不会出现 `X (余华) (余华)`。
- **`free_stem(directory, stem, suffix=".epub", ignore=())`** 是唯一用于后缀编号避让的原子操作（`a` → `a_1`），由 `_reuse_path` 失败回退分支与下载路径共用。
- 测试覆盖（`tests/test_book_filename.py`）：长书名截断后作者仍完整、`Name TAIL` 识别已带括号的作者、同名作者不重复堆叠、**`test_overlong_author_is_capped_at_32_characters`**（裁剪后长度等于 `MAX_AUTHOR_CHARS` 且以 `…` 收尾）、`truncation_only_eats_the_title_never_the_author` 等。`tests/test_zlibrary_download_manager.py` 覆盖 `_pending` 等待门、同名不同书号复用、`_reuse_path` 与 `free_stem` 目录抢占分支。

## 4. 约定与约束

可观察到的约定（描述性，非强制）：

- Z-Library 凭据、下载目录与并发数统一存放在项目根 `.env`；新增凭据/配置字段需在 `load_zlibrary_env` 初始 dict 和分支里同时添加。
- 未知键名被静默丢弃，不报错也不告警；缺少认证信息时默认值继续执行。
- `proxies` 按逗号切分并以 `strip()` 清理每项，空项被过滤；`download_dir` 额外完成 `\\` → `/` 规范化。
- `download_concurrency` 通过 `clamp_concurrency` 钳制到 **[1, 10]**；前端 `SettingsPage.tsx` 使用 `CONMIN=1` / `CONMAX=10` 做区间预检。
- `EnvConfigModel` 对 POST `/api/settings` 的请求体做类型校验；可选字段缺省时**保持 `.env` 原值**，不再写回默认值。
- `web_api.py` 将 `.env` 变更视为影响 `ZlibClient` 存活的有效事件，fingerprint 变化会触发旧连接释放。
- 返回给前端的配置项中 `remix_userkey`/`password` 经 `redact_secrets` 处理后返回。
- 前端所有跨域访问都经过 `api.ts` 的 `API_BASE` 前缀与 `zlibRequest()` 封装。
- 新的异步流程采用“立即返回任务 id + 查询 downloads”，无同步批量下载端点。**本地下载匹配接口 POST `/api/zlib/local-downloads` 遵循 `ZlibEnvelope` 约定，返回 `{ ok, keys }`，但空 items 在前端短路不请求后端**。
- `useDownloadedTokens` 的 effect 依赖仅含 `logged`，首次登录后置位 `started.current`。
- `DownloadsPage` 只在页面处于活跃标签页时挂载轮询定时器。
- `fix_image_epub` 走 CLI 参数，不走 `.env`；`azw3_to_image_epub` 同样如此。
- 代理字符串必须包含 `://`，否则 `validate_proxies()` 抛 `ZlibConfigError`；`SettingsPage` 把该错误透传到用户反馈文案。
- `DownloadManager._tasks` 已从 `set[Task]` 改为 `dict[int, Task]`，键为 `record_id`。
- 取消任务的行状态固定为 `status="failed"` 且 `error="已停止下载（不保留进度）"`，并且显式重置 `bytes_done=0`、`bytes_total=0`。
- **`enqueue` 已接受 `{link, filename_hint, authors, book_ref}` 元组结构；本轮同步新增 `{book_id, title}` 的写入，`authors` 不再被切片而是 `json.dumps` 整数组存进 SQLite TEXT 列，`name` 仍由 `book_filename(hint, authors)` 生成，并且 `name` 再通过 `final_name` 参数透传到 `download_book`，下游只做 `strip_forbidden` 不复短标题。**
- 新脚本通过 `web_api.py` 的 `get_scripts()` 加入脚本枚举、在 `run_script_websocket` 分支内联代码后子进程执行，是本轮仓库内新增工具的**统一编排路径**；该路径不触碰 `.env`。
- `zlibrary_transport.py` 的 `IDENTITY_HEADERS` 与 `stream=True` 为**下载路径的统一要求**：所有真实文件下载必须先拉第一块做 HTML 检测，再以 64 KiB chunk 持续回调 `on_progress`。
- **`POST /api/zlib/downloads/clear` 的 `scope` 约定**：空字符串/缺省 → 删除所有非活跃记录；值等于 `"completed"` → 仅删除 `COMPLETED_STATUSES = ("done", "reused")`，`failed` 与 `downloading` 全部保留。
- **`local_matches()` 的匹配规则**：不再按 `book_filename(title, authors)` 生成 stem 与磁盘文件名做交集比较；它首先调 `_local_markers()` 构建两套索引——**`ids` set 来自 `done`/`reused` 记录的 `book_id` 字段（仅当 path 指向真实文件），`tokens` set 来自 `book_url` 经 `book_token()` 提取的 `/book/<token>` token**。入队 item 的判定顺序为 `item.key`（空则跳过）→ `book_id = item.id` → `token = book_token(item.ref ?? item.url)`；**前端必须传递 `id` / `ref`**。
- **`post_fix_names/fix_names()` 的作者来源权威约定**：记录自身 (`name`) 只被视为可疑样本；作者的唯二来源是 record 里的 `book_url` 经 `client.get_by_id(token)` 拿到的站点元信息，回退到 `downloaded_books()`；按 `title_key` 归一化精确匹配，不足 `PREFIX_MIN_KEY`（12）个字符时改用 `startswith` 前缀匹配；同名多本时进入三阶段收敛（第一位作者唯一性 → filesize+extension → _file_digest md5），全部失败则以 `Unknown` 占位并**行仍然保持未标记**。若整轮 `_index()` 失败，直接把记录状态置为 `"站点下载历史没拉到，本轮未处理"` 并返回 `skipped`。
- **`POST /api/download-names/fix` 的摘要契约**：`checked` = 符合条件的记录数，`renamed` / `already` / `failed` / `skipped` / `unknown` 互斥；**`ambiguous` / `unmatched` 不再出现在返回体中**。
- **身份会话缓存的确定性约束**：`save_session()` **必须两项 cookie 齐全才落盘**；`restore_session()` 遇到文件缺失、JSON 解析失败、字段不全、`session_alive` 返回 `False` 时一律返回 `False` 并**保留文件**；`session_alive` 返回 `None`（网络异常）时只清除内存、不调 `logout()`，正是“断网或被墙不代表身份作废”的语义。服务端返回给前端的 `profile.remix_userkey_present` 为布尔信号，**前端依据该标志决定是否向用户提示「身份已存到本地/这次存不住」**。
- **作者补全缓存的确定性约束**：`downloaded_by_id()` 命中条件为 `(stamp, cached_domain, cached, ok)` 四元组满足 `cached_domain == domain` 且 `now - stamp < window`，`window` 由 `ok` 决定（900/120）；`_author_loading` 为真时**返回 `cached or {}` 而不是等待**；失败返回空字典 `{}`，调用方 `enqueue()` 走回退分支，**绝不抛异常阻断入队**。
- **文件名取用策略约束**：`DownloadManager.enqueue()` 是唯一产生 `name` 的位置，通过 `book_filename(hint, authors)` 在入队时一次性拼出完整 `标题 (作者)` 形式并传递给下游 `download_book(..., final_name=name)`；`zlibrary_async.download_book` 在有 `final_name` 时**禁止再次调用 `book_filename` 或 `shorten_title`**，只执行 `strip_forbidden(final_name)` 清理 Windows 禁用字符；`book_filename` 内部通过 `NAME_TAIL` 正则从名字尾截取作者，并对标题 base 施加 64 字截断、对作者部分施加 32 字截断，从而保证长书名与长作者串都不会破坏 `标题 (作者)` 格式；`free_stem` 提供 `_N` 后缀的原子避让。`tests/test_book_filename.py` 中的 `truncation_only_eats_the_title_never_the_author`、`test_long_title_is_capped_and_the_author_still_fits`、`test_formatting_an_already_formatted_name_changes_nothing`、`test_overlong_author_is_capped_at_32_characters` 等用例共同约束这一不变量。
- **等待门与书号复用约束**：同一 `book_id` 的所有入队项共享 `self._pending[book_id]`，第二个及以上入队者 `await` 同一个 `asyncio.Event`，首个下载完成后由 `_mark_done` pop 并 `set()` 唤醒其余协程；**`_reuse_path(book_id)` 命中 SQLite 中 `done`/`reused` 行时立即以 `status="reused"` 完成当前任务而不发任何请求**，失败时回落到生成新文件名分支；`free_stem` 在目录抢占竞态下保证 `_1`/`_2` 编号不断档。`tests/test_zlibrary_download_manager.py` 与 `test_zlibrary_async.py` 中的 `test_reuse_path_is_taken_without_a_request` / `test_dead_reuse_path_falls_back_to_a_fresh_download` / `test_same_name_without_reuse_path_lands_a_numbered_copy` 验证此语义。
- **登录态 UI 表现约束**：`AccountBar.tsx` 在登录成功分支中，从 `response.json()` 取 `payload.remix_userkey_present` 转为布尔 `saved`；`saved` 为真时弹 `「登录成功，身份已存到本地，重启后端不用再登录」`，为假时弹 `「登录成功，但站点没返回 userkey，这次登录态存不住」`；同时在按钮左侧插入 `<span className={\`login-state ${logged ? 'ok' : 'off'}\`}>`，展示 `已登录` / `未登录`，tooltip 分别给出「身份来自上次保存的登录态，重启后端后自动恢复」与「未登录：点「登录」后身份会存到本地，重启不必再登」。相关视觉由 `App.css` 的 `.login-state` / `.login-state.ok` / `.login-state.off` 三条规则提供：圆角胶囊、`.ok` 用 `--success-color` 与绿色半透明背景+描边、`.off` 用 `--text-secondary`，且 `white-space: nowrap` 避免换行。

被测试覆盖的确定性行为（可作为硬性约束引用）：

- `test_loads_email_and_password_from_project_env`：只要存在 `.env` 且写出 `ZLIBRARY_EMAIL`/`ZLIBRARY_PASSWORD`，返回对应 `email`/`password`。
- `test_loads_remix_tokens_from_project_env`：仅写出 `ZLIBRARY_REMIX_USERID`/`ZLIBRARY_REMIX_USERKEY` 时，`email`/`password` 为空，另两个字段被正确回填。
- `test_proxies_and_domain_defaults`：文件中不含 `ZLIBRARY_PROXIES`/`ZLIBRARY_DOMAIN` 时，二者分别返回 `[]` 和 `""`。
- `test_proxies_split_on_commas`：逗号分隔的多个代理条目切分为列表，各项去空白；空条目与空白项被剔除。
- `test_unknown_keys_are_still_ignored`：排序结果确认新键都在输出中。
- `test_missing_file_returns_defaults`：文件不存在时返回全部默认值。
- `test_download_dir_normalizes_backslashes`：`E:\\zth\\books` → `E:/zth/books`。
- `test_download_concurrency_is_read_and_clamped`：`(12,1),(1,1),(100,100),(0,1),(-3,1),(500,10),("abc",5),("",5)` 各预期均成立。
- `test_clamp_concurrency_helper`：`clamp_concurrency("7") == 7`，`None` 回退 `5`，`200` 钳到 `10`。
- `test_validate_proxies_requires_a_scheme`：`"127.0.0.1:8080"` 抛 `ZlibConfigError` 且消息含 `协议前缀`。
- `test_first_listed_author_handles_site_separators`：`[日]今泉忠明` 原样保留、`(英)艾比盖尔·塔克` 原样保留、`著/译` 不修剪。
- `test_enqueue_remembers_id_title_and_every_author`：入队一条含 `book_id`/`title`/`authors` 的记录，断言三者均被持久化，且 `name` 仍由 `book_filename` 基于 `first_author` 生成；`title` 未经历 64 字截断；`authors` 多位作者都完整入库。
- `StoreSchemaTests.test_old_database_grows_the_missing_columns`：旧库插入新列后断言 `_connect` 用 ALTER 补齐 `book_id`/`title`/`authors`。
- **会话相关**：`test_restore_session_*` 系列（写入 `output/zlib_session.json` 后 `restore_session()` 返回 `True`；文件缺失、纯文本、`"[]"`、字段不全时返回 `False`；有效时 `client.logged_in == True`，cookies 中被注入 `remix_userid` / `remix_userkey`）；`test_login_from_env`；`test_logout_clears_session_file`；`test_close_does_not_delete_session_file`。
- **本地令牌解析**：`tests/test_zlibrary_download_manager.py` 中新增 `LocalTokenTests` 相关断言：`[{key: 'K1', id: '4968829'}]` 命中、`id` 传 number 也行、`[{key: 'K2', ref: '/book/TOK9/x.html'}]` 靠 `ref` 命中、记录被删后 `local_matches` 返回空、`key` 为空时整条跳过、多条记录同时入队时只返回真正命中的 key。
- **clear completed scope**：`test_clear_completed_scope_spares_failures`——入队两条记录（一本成功 `a.epub`、一本失败 `bad.epub`），`await tool.clear_finished(scope="completed")` 后断言 `removed == 1`、剩余行状态仅为 `['failed']`、`running == 0`。
- **`reset_name_marks`**：`test_reset_name_marks_reopens_every_verdict` 会把所有非空的 `name_fixed` 清零并清空 `error`。
- **重试**：`test_retry_failed_reruns_and_resets_the_row` 与 `test_retry_without_failures_changes_nothing`。
- **旧数据库列**：`test_old_databases_gain_the_new_columns` 扩展至 `book_id`/`title`/`authors` 五列自动增长。
- **链接合法性**：`test_bare_token_is_expanded_on_current_mirror` / `test_absolute_url_must_be_a_whitelisted_dl_entry` / `test_token_cannot_carry_path_separators` / `test_empty_link_raises`。
- **EPUB 修复**：`test_fixed_box_stylesheet_is_detected` / `test_patched_copy_keeps_container_layout_and_adds_the_override` / `test_patching_an_already_patch_ed_file_adds_the_override_once` / `test_directory_run_writes_new_files_and_skips_text_books` / `test_recursive_walk_reaches_subdirectories` / `test_broken_archive_is_reported_as_failed`。
- **AZW3 转图片**：`test_record_offsets_split_the_file` / `test_title_authors_and_cover_come_from_exth` / `test_output_is_named_title_space_author` / `test_source_is_untouched` / `test_existing_output_is_not_overwritten` / `test_directory_run_reports_converted_and_skipped`。
- **文件名片段**（`tests/test_book_filename.py`）：`test_site_convention_is_title_space_parenthesised_author`、`test_plain_author_strings_are_accepted`、`test_missing_author_uses_the_placeholder`、`test_forbidden_characters_are_deleted_not_replaced`、`test_titles_up_to_64_characters_are_kept_whole`、`test_longer_titles_are_cut_with_an_ellipsis_inside_the_limit`、`test_length_counts_cjk_as_one_character`、**`test_overlong_author_is_capped_at_32_characters`**、`test_long_title_is_capped_and_the_author_still_fits`（`'经' * 100` → `'经' * 63 + '… (余华)'`）、`test_formatting_an_already_formatted_name_changes_nothing`、`test_empty_title_falls_back_to_a_usable_stem`、`test_title_already_ending_in_parentheses_is_not_appended_twice`、`test_a_known_author_still_appends_to_a_parenthesised_title`、**`test_truncation_only_eats_the_title_never_the_author`**、`test_author_that_carries_its_own_parenthesis_survives_a_second_pass`、`test_the_same_author_in_the_tail_is_not_stack`、`test_every_name_is_kept_in_the_site_order`、`test_dict_shape_and_blank_entries_are_normalized`、`test_repeats_are_dropped_and_forbidden_characters_removed`、`test_no_authors_yields_an_empty_list`、`test_free_stem_yield_unique_names` 与 `test_free_stem_respects_ignore_set`。
- **等待门/书号复用**（`tests/test_zlibrary_download_manager.py` & `tests/test_zlibrary_async.py`）：`test_reuse_path_is_taken_without_a_request`、`test_dead_reuse_path_falls_back_to_a_fresh_download`、`test_same_name_without_reuse_path_lands_a_numbered_copy` 共同约束 `_reuse_path` 的命中优先、失败回退与编号避让三级语义。