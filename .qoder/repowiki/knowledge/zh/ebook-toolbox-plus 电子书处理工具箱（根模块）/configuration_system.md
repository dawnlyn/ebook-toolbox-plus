## 1. 使用的方案

本仓库没有引入 `python-dotenv`、`pydantic-settings`、`toml` 或 YAML 等第三方配置框架。配置系统由三部分组成：

- **后端 `.env` 解析器**（`env_config.py`）：自实现轻量级解析，在 Web API 层承载 Z-Library 凭据、代理、域名、下载目录与并发数，每次请求重新加载以支持热更新。
- **后端 FastAPI 应用**（`web_api.py`）：暴露 `/api/settings`（GET 返回当前 .env 配置；POST 按键回写 `.env`），并新增下载入队与历史记录三个端点；通过 Lifespan 创建共享的 `DownloadManager` 实例。
- **前端控制台**（React + Vite + TypeScript，位于 `frontend/src/`）：使用 `localStorage` 持久化站点选择等参数，`zlibRequest()` 统一封装 fetch 与 `ZlibEnvelope` 响应规范化；新增 `DownloadsPage` / `SettingsPage` 两个配置相关页面，分别消费 `/api/zlib/downloads` 与 GET/POST `/api/settings`。

## 2. 核心文件

- `env_config.py`：唯一负责 `.env` 解析的模块，导出 `ENV_FILE`、`load_zlibrary_env(env_path=None)` 与 `clamp_concurrency(value)`；包含 `download_concurrency` 字段（默认值 `DOWNLOAD_CONCURRENCY_DEFAULT = 5`，取值范围 `[DOWNLOAD_CONCURRENCY_MIN=1, DOWNLOAD_CONCURRENCY_MAX=100]`）。
- `web_api.py`：从 `env_config` 导入 `load_zlibrary_env` / `ENV_FILE` / `clamp_concurrency`；
  - `/api/settings`（GET）实时读 `.env`；POST 基于 `EnvConfigModel(BaseModel)` 校验后重建 `.env` 行，同时调用 `client.set_download_dir(...)` 与 `manager.set_limit(concurrency)`。
  - `/api/zlib/download`（POST）接收 `{ link | items[], subdir?, filename_hint? }`，立即返回 `ids`、`queued`、`limit`。
  - `/api/zlib/downloads`（GET）返回 `snapshot()` 得到的记录列表 / 运行数 / 并发上限 / 下载目录。
  - `/api/zlib/downloads/clear`（POST）调用 `clear_finished()` 仅清空已完成条目。
- `frontend/src/App.tsx`：左右双栏工作台，已注册 `downloads` / `settings` 路由并以首次进入异步请求实现页面保活。
- `frontend/src/DownloadsPage.tsx`：消费 `/api/zlib/downloads` 显示编号/状态/文件名/路径/进度/时间；首次进入时拉取一次，当服务端 `running > 0` 时用 `setInterval(POLL_MS = 1000)` 轮询，空闲后清掉定时器改为手动刷新。
- `frontend/src/SettingsPage.tsx`：GET 拉取服务器配置并存为 `directory` / `concurrency`（字符串形式），本地先按 `CONMIN=1` / `CONMAX=100` 做 `Number.isFinite(number) && number < CONMIN || number > CONMAX` 校验，再 POST `{ zlibrary_email, zlibrary_password, zlibrary_remix_userid, zlibrary_remix_userkey, zlibrary_download_dir, zlibrary_download_concurrency }` 写入同一 `.env`；保存成功后重新 `load()`。
- `frontend/src/api.ts`：集中定义 `API_BASE`、`WS_BASE`、`ZLIB_DOMAINS`；`storedParam`/`saveParam` 读写形参键 `param_zlib_{key}`；新增 `DownloadRecord`、`DownloadList`、`queueDownloads`、`fetchDownloads`、`clearDownloads`、`STATUS_LABELS`、`progressPercent`、`bookKey`、`formatSize`、`formatBytes`、`formatStamp`。
- `frontend/src/useDownloadedTokens.ts`：`useEffect` 依赖仅含 `logged`，首次登录后执行一次分页抓取历史，不再对 `domain` 重查，避免切换站点重复请求。
- `Zlibrary.py`、`zlibrary_runtime.py`：eAPI 客户端与运行时包装。
- 下载相关脚本 `download_ebooks_from_zlibrary.py`、`download_from_zlibrary_booklist.py`、`collect_ebooks_with_booklists.py`、`local_ebooks_workflow.py` 直接消费配置（错误提示为 `读取 .env 账号配置失败`）。
- `tests/test_env_config.py`：覆盖新字段的行为断言。

## 3. 架构与约定

### 3.1 `.env` 语法约定

`.env` 行处理逻辑见 `env_config.py` `_parse_env_line`：空行/`#` 注释被忽略；剥离前缀 `export `；必须含 `=`；值两端对称的 `'` / `"` 会被剥掉。

| .env 键 | 字典返回值键 | 默认值 | 用途 |
|---|---|---|---|
| `ZLIBRARY_EMAIL` | `email` | `""` | Z-Library 邮箱 |
| `ZLIBRARY_PASSWORD` | `password` | `""` | Z-Library 密码 |
| `ZLIBRARY_REMIX_USERID` | `remix_userid` | `""` | Remix ID |
| `ZLIBRARY_REMIX_USERKEY` | `remix_userkey` | `""` | Remix Key |
| `ZLIBRARY_PROXIES` | `proxies` | `[]` | 逗号分隔代理列表，空项剔除 |
| `ZLIBRARY_DOMAIN` | `domain` | `""` | Z-Library 域名 |
| `ZLIBRARY_DOWNLOAD_DIR` | `download_dir` | `""` | 下载目标目录，反斜杠→正斜杠规范化 |
| `ZLIBRARY_DOWNLOAD_CONCURRENCY` | `download_concurrency` | `5` | 最大并行下载任务数，经 `clamp_concurrency` 钳制到 [1, 100] |

### 3.2 配置文件位置

`ENV_FILE = Path(__file__).resolve().parent / ".env"`，即当前脚本所在目录的父目录（仓库根）下；调用方可通过 `env_path` 覆盖。

### 3.3 加载时机与层叠关系

目前不存在多环境层叠。CLI/脚本入口捕获异常后打印 `读取 .env 账号配置失败: {e}` 继续执行；Web 入口 GET `/api/settings` 每次都实时读 `.env`，POST 写入同一 `ENV_FILE`；`get_zlib_client` 在每次请求时重新载入 `.env`，并通过 `(host, email, password, tuple(proxies))` 计算 fingerprint，变化时释放旧连接复用 `ZlibClient`，保证修改 `.env` 立即生效。

### 3.4 前端配置存储约定

- 站点域名单一来源为 `ZLIB_DOMAINS`，`App.tsx` 用 `storedParam('domain', ZLIB_DOMAINS[0])` 读取，校验通过后存入，否则回落 `'z-library.sk'`。
- localStorage 命名空间前缀 `param_zlib_`，由 `storedParam(key)` / `saveParam(key, value)` 在 `api.ts` 内拼接。
- 前后端网络访问统一经由 `zlibRequest()`，所有响应标准化为 `ZlibEnvelope{ ok, error?, items? }`。
- 下载列表与下载的持久数据由后端通过 `/api/zlib/downloads` 提供，前端不缓存完整列表，只在页面活跃且存在运行任务时每秒轮询。
- `SettingsPage` 把并发与下载目录提交给后端 `/api/settings`，真正的落盘与类型保障仍由后端 Pydantic `EnvConfigModel` 完成，前端只做 `1–100` 区间预检。

### 3.5 下载队列与历史记录接口契约

- `POST /api/zlib/download`：接收 JSON body `{ link?: string, items?: [{link, filename_hint?}], subdir?, domain? }`；`items` 缺失时把 `link` 单条包装成一条 item；随后 `manager.set_limit(load_zlibrary_env()["download_concurrency"])`，调用 `manager.enqueue(items, subdir, domain)`，立即返回 `ok=True, ids=[...], queued=len(ids), limit=manager.limit`。
- `GET /api/zlib/downloads`：返回 `{ records, running, limit, download_directory }`；前端 `DownloadsPage` 通过 `fetchDownloads()` 拉取并渲染 `id/name/link/path/domain/status/bytes_done/bytes_total/error/created_at/finished_at`，配合 `progressPercent` 计算百分比、`formatBytes` / `formatStamp` 展示。
- `POST /api/zlib/downloads/clear`：返回 `clear_finished()` 结果，仅清空已完成记录；前端据此给出“已清除 N 条记录…仍在下载”的反馈。
- 同步批量端点 `/api/zlib/download/batch` 已被移除；单条 `/api/zlib/download` 不再设定 50 本上限，并发由 `download_concurrency` 决定。

### 3.6 下载目录与路径安全约定

- `ZLIBRARY_DOWNLOAD_DIR` 的值仅做 `strip()` 与反斜杠→正斜杠替换，不做绝对路径存在性校验，最终由 `ZlibClient.resolve_download_dir(...)` 决定。
- `subdir` 经 `sanitize_subdir` 过滤，空串、`.`、`..` 等值不进入目标目录拼接。
- `/api/zlib/download/directory` 列举下载目录内最多 200 个文件的名称与字节大小。

## 4. 约定与约束

可观察到的约定（描述性，非强制）：

- Z-Library 凭据、下载目录与并发数统一存放在项目根 `.env`；新增凭据/配置字段需在 `load_zlibrary_env` 初始 dict 和 `elif key == ...` 分支里同时添加。
- 未知键名被静默丢弃，不报错也不告警。
- 缺少认证信息时不会抛错，而是用默认值继续执行，由上层判断是否发起网络登录。
- 配置文件使用 UTF-8 打开（`open("r", encoding="utf-8")`）。
- `proxies` 按逗号切分并以 `strip()` 清理每项，空项被过滤；`domain`、`download_dir` 均仅做 `strip()`；`download_dir` 额外完成 `\\` → `/` 规范化。
- `download_concurrency` 通过 `clamp_concurrency` 钳制到 `[1, 100]`，非数字值回退为 `5`。
- `web_api.py` 的 `EnvConfigModel` 使用 Pydantic 对 POST `/api/settings` 的请求体做类型校验（必填 `zlibrary_email`、`zlibrary_password`、`zlibrary_remix_userid`、`zlibrary_remix_userkey`；可选 `zlibrary_download_dir` 默认空串、`zlibrary_download_concurrency` 默认 `5`）。`SettingsPage` 在此基础上追加前端 `1–100` 数值校验，并在表单 `min`/`max` 属性限制输入范围。
- `web_api.py` 将 `.env` 变更视为影响 `ZlibClient` 存活的有效事件，fingerprint 变化会触发旧连接释放与新客户端创建。
- 返回给前端的配置项中 `remix_userkey`/`password` 经 `redact_secrets` 处理后再返回。
- 前端所有跨域访问都经过 `api.ts` 的 `API_BASE` 前缀与 `zlibRequest()` 封装。
- 新的异步流程采用“立即返回任务 id + 查询 downloads”，无同步批量下载端点。
- `useDownloadedTokens` 的轮询依赖仅 `[logged]`，首次登录后只发一次历史分页请求，后续不在站点切换时再次拉取。
- `DownloadsPage` 只在页面处于活跃标签页时挂载轮询定时器（`active` 控制），非活跃时不调用后端。

被测试覆盖的确定性行为（可作为硬性约束引用）：

- `test_loads_email_and_password_from_project_env`：只要存在 `.env` 且写出 `ZLIBRARY_EMAIL`/`ZLIBRARY_PASSWORD`，返回对应 `email`/`password`，其余字段保持默认。
- `test_loads_remix_tokens_from_project_env`：仅写出 `ZLIBRARY_REMIX_USERID`/`ZLIBRARY_REMIX_USERKEY` 时，`email`/`password` 为空，另两个字段被正确回填。
- `test_proxies_and_domain_defaults`：文件中不含 `ZLIBRARY_PROXIES`/`ZLIBRARY_DOMAIN` 时，二者分别返回 `[]` 和 `""`。
- `test_proxies_split_on_commas`：逗号分隔的多个代理条目切分为列表，各项去空白；空条目与空白项被剔除；`ZLIBRARY_DOMAIN` 仅保留去空白后的值。
- `test_unknown_keys_are_still_ignored`：排序结果包含 `['domain', 'download_concurrency', 'download_dir', 'email', 'password', 'proxies', 'remix_userid', 'remix_userkey']`，确认两个新键都在输出中。
- `test_missing_file_returns_defaults`：文件不存在时返回全部默认值，包括新键。
- `test_download_dir_normalizes_backslashes`：`E:\\zth\\books` → `E:/zth/books`。
- `test_download_dir_defaults_empty`：未提供时 `download_dir == ""`。
- `test_download_concurrency_defaults_to_five`：未提供时为 `5`。
- `test_download_concurrency_is_read_and_clamped`：`(12,1),(1,1),(100,100),(0,1),(-3,1),(500,100),("abc",5),("",5)` 各预期均成立。
- `test_clamp_concurrency_helper`：`clamp_concurrency("7") == 7`，`None` 回退 `5`，`200` 钳到 `100`。
- 测试通过 `importlib.util.spec_from_file_location` 动态导入 `env_config.py` 并在临时目录下创建 `.env`，说明 `load_zlibrary_env(env_path=...)` 是有意设计的受注入口。

未被当前系统覆盖的领域：

- 没有 secrets manager / KMS / cloud secret provider 集成。
- 只有 Pydantic 的类型校验（BaseModel），没有 `.env` 解析结果的业务语义校验（如下载目录是否为可用路径、并发数是否符合下游支持区间）。
- 没有多环境、按部署区分的前置策略。
- 没有 feature flag 机制。
- `README.md` 中的后端接口清单仍列出了已删除的 `POST /api/zlib/download/batch`，需要补充 `GET /api/zlib/downloads` 与 `POST /api/zlib/downloads/clear`，并删除旧条目。
- 下载队列的生命周期（懒创建的 `DownloadManager` 何时真正 shutdown）、`resolve_download_target` 的白名单判定以及 `sanitize_subdir` 的路径穿越拒绝逻辑暂无对应单元测试覆盖。
