## 1. 总体方式
本仓库是「多个独立 Python 脚本 + FastAPI 前端控制台」形态，没有全局 try/except 框架。错误表达沿三条路径汇聚：
- **领域异常族** `ZlibError`（`zlibrary_async_const.py`）及其子类 `LoginFailed`、`NoProfileError`、`ParseFailed`、`EmptyQueryError`、`NoIdError`、`ZlibConfigError`、`ZlibTimeout`；业务层入参/解析失败直接 raise，由 `web_api.py` 的 `zlib_call` / `zlib_view` / `zlib_failure` 统一转为 JSON `{ok:false,error:{code,message,http_status}}`；
- **下载任务级错误**通过 `DownloadManager` 写入 SQLite 记录（`status=failed` + `error` 字段截断到 `MAX_ERROR_LENGTH=300`），不中断批次返回，由 `/api/zlib/downloads` 快照对外暴露；
- **标准异常 + logging** 作为 CLI 脚本的错误表达（`ValueError` / `FileNotFoundError` / `PermissionError` / `OSError` / `KeyboardInterrupt`），配合 `logging.getLogger('zlibrary_downloader')` 输出；WebSocket 子进程通过 `print()` 将异常消息透传到前端。

## 2. 关键文件
- `zlibrary_async_const.py`：定义异常基类 `ZlibError(code, message, http_status)` 及全部子类；提供 `normalize_domain(domain)` 校验域名并抛 `ZlibConfigError`；导出 `DOMAIN_CHOICES`、`DEFAULT_DOMAIN= z-library.sk`、`TIMEOUT_TOTAL=180.0`、`DOWNLOAD_HISTORY_PATH = "/users/downloads"`。
- `Zlibrary.py`：保留旧的 eAPI `Zlibrary` 同步风格客户端；新增 `WafBlocked(RuntimeError)` 子类，携带 `.status`，由 `_json_payload` 在响应非 JSON（DiamWall 拦截页）时 raise；`_fold_proxies` 对非法 proxies 抛 `ValueError`。
- `web_api.py`：集中承载错误策略——
  - `ALLOWED_DL_PREFIX = "/dl/"` 常量；`ZLIB_ERROR_STATUS = {login_failed:401, waf_blocked:502, no_profile:409, parse_failed:502, config_error:400, timeout:504}`；
  - `redact_secrets(value)` 递归掩码 `remix_userkey` / `password` 字段；
  - `lifespan` 钩子在应用关闭时 `await manager.shutdown()` 与 `await client.close()`，避免长连接残留与未完成的下载条目留在活跃态；
  - `zlib_failure(exc)` 先判定 `WafBlocked`（固定返回 502 且沿用 `exc.status`），再走 `ZlibError` 分支取 `exc.code`，兜底 `internal_error` + `type(exc).__name__`；`status_code` 来源改为 `ZLIB_ERROR_STATUS.get(code, 500)`；
  - `zlib_call(coro)` 用 `asyncio.wait_for(coro, timeout=ZLIB_TIMEOUT_SECONDS)`（90s）捕获 `asyncio.TimeoutError` → `ZlibTimeout("请求超时（%.0fs）")`，再分支 `(LoginFailed, NoProfileError, ParseFailed, ZlibConfigError, ZlibError)`；
  - `zlib_view(request, domain, handler)` 内层 `runner()` 调用 `client.login_from_env()`，统一把 payload 补齐 `domain` 和 `client.diagnostics`、`ok=True`；外层 `except Exception` 永不把裸 500 页交给浏览器；
  - 新的 **入队式下载接口**：`POST /api/zlib/download`（payload 支持 `link` 单条或 `items` 批量），仅执行 `manager.enqueue(...)` 后立即返回 `{ok:true, ids, queued, limit}`，不做实际阻塞下载；配套 `GET /api/zlib/downloads` 返回 `{records, running, limit, download_dir}`，`POST /api/zlib/downloads/clear` 仅删除已完成条目；旧版同步 `download/batch` 已被移除，50 项上限与专用下载超时也随之取消；
  - `_download_manager(request)` 惰性创建 `DownloadManager`（以 lambda 形式传入 `get_zlib_client_for_state`，limit 来自 `load_zlibrary_env()["download_concurrency"]`），首次缺失时在 `request.app.state.download_manager` 缓存，保证跨请求复用同一队列实例；
  - `env_config.py` 扩展了 `EnvConfigModel`（`zlibrary_download_dir` 默认 `""`，`zlibrary_download_concurrency` 默认 `5`），`POST /api/settings` 通过 `update_or_append` 写回 `ZLIBRARY_DOWNLOAD_DIR` 与 `ZLIBRARY_DOWNLOAD_CONCURRENCY`，并在写入后即时更新内存中已有 client 的 `download_dir` 与 manager 的并发数。
- `zlibrary_download_manager.py`：下载任务的核心编排器——
  - `resolve_download_target(client, link)`：依次拒绝空值 → 非白名单域名 (`ZlibConfigError`) → 路径不以 `/dl/` 开头 (`ZlibConfigError`)；纯 token 模式额外禁止 `/`、`\\`、`..` (`ZlibConfigError("下载 token 不能包含路径分隔符")`)；返回值经 `ALLOWED_DL_PREFIX` 前缀构造；
  - `sanitize_subdir(raw)`：把 `..` 替换为 `_`，再通过 `safe_filename` 清理 subdir，避免目录穿越；
  - `enqueue(items)`：**无上限排队**——每项都 `store.insert_download(status='queued')` 后立即 `asyncio.create_task(_run(...))`，不再像旧 batch 那样一次性限制数量；若 items 不是 list/tuple 或为空则直接抛 `ZlibConfigError`；
  - `_run(record_id, ...)`：在 semaphore 保护下先把自身加入 `_live` 字典并写入 `downloading`；调用 `resolve_download_target` 后再检查配额（`_quota_exhausted` → `raise ZlibConfigError("当日下载配额已用尽")`），任何下载失败都被 `except Exception` 捕获并写回 `status=failed`，错误信息截断至 `MAX_ERROR_LENGTH=300` 后落盘；`finally` 从 `_live` 摘除；
  - `snapshot()`：合并内存中的进度（`bytes_done` / `bytes_total`）与持久化记录，统计 ACTIVE_STATUSES 作为 `running`；若无法获取 client 则 `download_dir` 返回空串；
  - `clear_finished()`：调用 store 删除所有已完成记录，返回 `{removed, running}`；
  - `shutdown()` / `mark_interrupted()`：进程退出时对仍在 active 的记录置 `status="failed", error="服务停止时中断"`，避免下次启动残留活跃态。
- `frontend/src/api.ts`：定义 `ZlibEnvelope` 类型；`zlibRequest()` 封装 fetch，解析 body 失败时包装为 `{ok:false,error:{code:'bad_response',...}}`，`response.ok === false` 且 payload 未设置 `ok:false` 时补发 `http_error` 信封；`storedParam` / `saveParam` 读写 `localStorage` 键形参为 `param_zlib_{key}`；新增 `QueueItem` / `DownloadRecord` / `DownloadList` / `DownloadStatus` 联合类型与 `queueDownloads`、`fetchDownloads`、`clearDownloads`、`STATUS_LABELS`、`progressPercent` 等队列操作函数，替代旧的同步 batch 接口；`PROGRESS_INTERVAL_MS` 控制轮询频率。
- `frontend/src/HistoryPage.tsx` 消费 `/api/zlib/downloads` 展示 records 列表并提供 clear 按钮。
- `frontend/src/ScriptRunner.tsx`：通过 WebSocket `${WS_BASE}/api/ws/run/${scriptId}` 发送 `{params}` 并累积 `onmessage` 文本到终端区，`onclose` 注入 `[WebSocket 连接已断开]`，并在 close 前检查 readyState 主动关闭连接；剪贴板读取失败处留有 catch 注释说明浏览器安全限制。
- `frontend/src/useDownloadedTokens.ts`：登录成功后只拉一次近期下载历史，使用 `started` ref 标记是否已请求，并通过 `useEffect` 的 cleanup 函数中止未完成的重载。**切换站点不再重复发请求**，只在 `logged` 变真时触发一次。
- `tests/test_env_config.py`：验证 `download_dir` 反斜杠归一化为正斜杠、默认空串、未知 key 静默忽略；新增 `test_download_concurrency_defaults_to_five` 与 `test_download_concurrency_is_read_and_clamped` 覆盖并发数默认值和 clamp 边界。
- `tests/test_zlibrary_download_manager.py`：验证 `set_limit(0)→1`、`set_limit("nope")→5`，以及 `enqueue` / `snapshot` / `clear_finished` 的错误聚合行为。

## 3. 架构与约定
1) **参数校验走标准异常**：入口处 `ValueError`（缺目录 / 剪贴板为空 / 未配置认证字段 / 空 `ZLibraryAuth` / proxies 非 list/tuple）与 `FileNotFoundError`（目录、清单、输入文件不存在）立即失败；下载相关参数校验统一经 `ZlibConfigError` 抛出。
2) **领域异常驱动 HTTP 语义**：`zlibrary_async.py` / `zlibrary_transport.py` / `zlibrary_async_dom.py` 内部对登录失败、解析失败、HTTP 非 200 等场景分别 raise `LoginFailed` / `ParseFailed`（携带 `http_status`） / `ZlibConfigError`；`Zlibrary.py` 的 `_json_payload` 对非 JSON 响应 raise `WafBlocked`；上层 `zlib_failure` 映射到 `ZLIB_ERROR_STATUS` 中的 status_code。
3) **WAF/DiamWall 单独处理**：`WafBlocked` 继承 `RuntimeError` 而非 `ZlibError`，由 `zlib_failure` 第一分支优先匹配，固定 502 并复用 `exc.status`。
4) **网络异常单独捕获**：`curl_cffi.requests.exceptions.RequestException` 被显式 except 并记录 logger.error，再落到外层 `except Exception as e`；transport 层还捕获 `asyncio.CancelledError` → `ZlibTimeout("请求在完成前被取消")`。
5) **用户中断**：多处 `except KeyboardInterrupt` 紧跟 `logger.info('\n用户中断下载')` 后返回或终止循环。
6) **兜底捕获**：业务流程外层保留 `except Exception as e:`，记录 error 日志并按成功/失败计数汇总，避免单条失败中断整个列表。
7) **Web 子进程透传**：`run_script_websocket` 在生成的子脚本代码内包裹 `try/except Exception as e: print(f"发生异常: {e}")`，确保任何未处理异常都经 `print` 进入 WebSocket；进程结束后发送 `[进程结束，退出码：...]`；临时脚本在 `finally` 中 `unlink`；`send_text` 统一用 `errors="replace"`。
8) **Lifespan 自动资源释放**：FastAPI `lifespan` 在应用退出时 `await manager.shutdown()` + `await client.close()`，`application.state.download_manager` 与 `zlib_client` 置 None，防止跨请求泄露 curl_cffi 会话和活跃下载。
9) **无中心化 try/except**：`web_server.py` 仅 `uvicorn.run(app, ...)`，无全局异常处理器 / middleware 格式化未处理异常，FastAPI 默认 JSON 错误体经 Uvicorn 原样下发。
10) **下载入口白名单 + 路径前缀校验**：`resolve_download_target` 是所有下载的强制前置步骤，URL 模式的 host 必须命中 `DOMAIN_CHOICES`、path 必须以 `ALLOWED_DL_PREFIX = "/dl/"` 开头；token 模式禁止任何路径分隔符，保证下载目标无法逃逸到磁盘任意位置。
11) **推荐结果过滤占位数据**：`_book_token` 仅保留合法 10 位 token；`_usable_cover` 主动丢弃 `cover-not-exists` 及形如相对路径（含 `//`）的占位封面，`download_url` 固定为空串，前端不得把推荐条目当作实际下载地址。
12) **前端错误信封单向契约**：后端统一输出 `ZlibEnvelope` 结构（`ok` + 可选 `error`），前端 `zlibRequest` 仅在 `response.json()` 解析失败或 `!response.ok` 时才改写为 `bad_response` / `http_error`，正常响应中的 `domain` / `waf_solved` / `transport` / `last_status` 等诊断字段原样透传，供 AccountBar / 工具页消费。
13) **下载入队/快照分离**：`POST /api/zlib/download` 只做 `enqueue` 并立刻返回 `ids`/`queued`/`limit`，实际下载由后台协程在 semaphore 限流下执行；进度通过 `GET /api/zlib/downloads` 的 `records[*.bytes_done/total]` 与 `running` 拉取，`POST /api/zlib/downloads/clear` 只删已完成记录，不干预进行中的任务。
14) **前端 localStorage 命名空间收敛**：`localStorage` 存取统一通过 `param_zlib_${key}` 前缀（`storedParam` / `saveParam`），旧版 `param_*` 键形参已被弃用。
15) **下载历史查询日期严格校验**：`zlib_history` 的 `parse(raw, label)` 在 `date.fromisoformat` 失败时提升 `ZlibConfigError("%s 应为 YYYY-MM-DD 格式，收到: %s" % (label, raw))` 并 `from exc` 链式传递原始 `ValueError`，使错误上下文可追溯。

## 4. 观察到的约定与约束
- 所有 CLI 工具的错误消息统一使用中文字符串模板（如 `"缺少必要的认证信息：remix_userid 和 remix_userkey"`、`"必须提供目录路径或索引文件路径其中之一"`）。下载参数错误消息也遵循该模板风格（`"缺少下载入口"`、`"下载入口域名不在白名单内: %s"`、`"只允许 /dl/ 形式的下载入口"`、`"下载 token 不能包含路径分隔符"`、`"items 必须是列表"`、`"items 不能为空"`、`"下载入口不能为空"`、`"当日下载配额已用尽"`）。
- 需要区分失败类型的错误优先使用内置语义异常：入参问题用 `ValueError`，路径/文件问题用 `FileNotFoundError`，IO 权限问题用 `PermissionError`/`OSError`，**下载入口合法性问题用 `ZlibConfigError`**。
- 日志必须经由 `logging.getLogger('zlibrary_downloader')` 取得，避免产生孤立打印。
- 涉及外部网络调用的地方必须捕获 `requests.exceptions.RequestException`（或 `curl_cffi` 对应异常），并用 `logger.error` 输出后继续流程。
- `KeyboardInterrupt` 必须被单独捕获并通过 `logger.info` 提示“用户中断下载”，不得让异常冒泡。
- 长时间运行的批量任务在外层保留通用 `except Exception` 分支以隔离单个失败条目。
- 前端通过 WebSocket 消费的是纯文本行，异常必须通过 `print` 透出，禁止直接 raise 出 WebSocket 层（否则连接断开而前端无法获得原因）。
- 错误产物落盘命名保持可读性：`_处理错误.txt`、`rename_log.log`。
- `ZlibError` 是所有客户端异常的公共基类，附带 `to_dict()`（`{code, message, http_status}`）。
- **`ZLIB_ERROR_STATUS` 是白名单映射表**：新增一个错误 code 需要在该 dict 上补充映射，否则 `status_code` 回退为 500；`parse_failed`、`waf_blocked` 同映射 502，`no_profile` 映射 409。**`config_error` 已加入映射为 400**，因此 `resolve_download_target` 抛出的 `ZlibConfigError` 会返回 400 而非 500。
- **`redact_secrets` 保护敏感字段**：响应中包含 `remix_userkey` / `password` 时必须经其递归掩码，禁止明文令牌到达浏览器。
- **只读端点通过 `EAPI_READ_ONLY` 白名单暴露**，写操作（save/delete/send-to/update/registration/banner）有意不暴露。
- **`domain` 查询参数用于区分 .sk / 1lib.sk**，并在 `get_zlib_client` 中参与 fingerprint 计算，fingerprint 变化触发 client 重建与旧连接关闭。
- **`zlib_view` 外层包 `try/except Exception` 兜底**：新增 try/except 把 `zlib_call(runner())` 的全部异常统一转给 `zlib_failure`，注释明确标注「never hand the browser a bare 500 page」。
- **`/api/zlib/download` 做入队、不做阻塞下载**：即使 `set_limit` 或 `enqueue` 抛错，也会落入 `try/except -> zlib_failure`，保证返回统一的 `{ok:false,...}` 错误体；成功时返回的是任务 id 而非下载结果。
- **`/api/zlib/downloads` 快照只读**：不修改 `_live`，仅合并内存进度并计数 ACTIVE_STATUSES；无法获取 client 时 `download_dir` 返回空串，不报错。
- **`/api/zlib/downloads/clear` 不中止进行中任务**：`clear_finished` 只对 `done`/`reused` 生效，`running` 计数原样反映当前活动任务数；`shutdown` 负责清理未完成的活跃记录并标为 `failed`。
- **`POST /api/settings` 同时更新 .env 与运行时对象**：除写 `.env` 外，还调用 `client.set_download_dir(...)` 与 `manager.set_limit(concurrency)`，使在线服务无需重启即可切换下载目录与并发数；`zlibrary_download_dir` 走 `strip()` 去空白，`zlibrary_download_concurrency` 经 `clamp_concurrency` 钳制。
- **`useDownloadedTokens` 单次加载协议**：`useEffect` 在首次 `logged=true` 时通过 `started.current` 防重，并延迟到 `queueMicrotask` 触发，effect 的 cleanup 仅挂旗 `alive=false`，不真正取消 Promise；因此 **切换到其他站点不会重新拉取下载历史**。