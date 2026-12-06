# Web 服务架构与后端实现

<cite>
**本文档引用的文件**
- [web_server.py](file://web_server.py)
- [web_api.py](file://web_api.py)
- [env_config.py](file://env_config.py)
- [Zlibrary.py](file://Zlibrary.py)
- [local_ebooks_workflow.py](file://local_ebooks_workflow.py)
- [duplicate_finder_workflow.py](file://duplicate_finder_workflow.py)
- [zlibrary_booklist_workflow.py](file://zlibrary_booklist_workflow.py)
- [collect_local_ebooks.py](file://collect_local_ebooks.py)
- [collect_ebooks_with_booklists.py](file://collect_ebooks_with_booklists.py)
- [library_index.py](file://library_index.py)
- [zlibrary_runtime.py](file://zlibrary_runtime.py)
- [frontend/src/api.ts](file://frontend/src/api.ts)
- [frontend/src/App.tsx](file://frontend/src/App.tsx)
- [frontend/src/ScriptRunner.tsx](file://frontend/src/ScriptRunner.tsx)
- [frontend/src/SettingsPanel.tsx](file://frontend/src/SettingsPanel.tsx)
- [frontend/src/ZlibApiTester.tsx](file://frontend/src/ZlibApiTester.tsx)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能注意事项](#性能注意事项)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 简介

本文面向 Ebook Toolbox Plus 的 Web 服务端，系统梳理从进程启动、静态资源托管、配置接口、动态脚本执行，到 Z-Library 异步客户端测试端点与前端之间的整体协作流程。重点涵盖：

- `web_server.py` 的 Uvicorn 启动、自动浏览器打开、监听地址 `127.0.0.1:8000` 的配置；
- `web_api.py` 的路由注册机制，包括 FastAPI 实例化、CORS 中间件、静态资源挂载、配置读写、WebSocket 脚本运行生命周期，以及六个 Z-Library 异步客户端测试端点；
- Pydantic 校验模型 `EnvConfigModel`（字段 `zlibrary_email`、`zlibrary_password`、`zlibrary_remix_userid`、`zlibrary_remix_userkey`）在 POST `/api/settings` 中如何校验并反向回写 `.env` 对应键；
- `run_script_websocket` 的动态代码注入实现细节与安全注意事项；
- Z-Library 异步客户端通过 lifespan 生命周期管理、`get_zlib_client` 指纹缓存与重建、`zlib_view` 统一信封注入、`zlib_call` 超时包装与 `zlib_failure` 错误码映射；
- 凭据与环境依赖、索引层与工作流模块的协作关系；
- 架构图、时序图、流程图与常见问题定位方法。

## 项目结构

从 Web 服务角度看，相关顶层脚本位于仓库根目录，前端构建产物位于 `frontend/dist`，工作流与运行时逻辑分布在各 `*_workflow.py`、`*runtime*.py` 和异步客户端文件中。路由与启动入口集中在 `web_api.py` 与 `web_server.py`，环境变量解析集中在 `env_config.py`，前端连接配置集中在 `frontend/src/api.ts`。

```mermaid
graph TB
    subgraph "Web 入口"
        WS["web_server.py<br/>Uvicorn 启动"]
        API["web_api.py<br/>FastAPI 应用与路由"]
        ENV["env_config.py<br/>.env 解析与凭据加载"]
    end

    subgraph "前端"
        FE["Vite 构建产物 frontend/dist"]
        SR["ScriptRunner.tsx"]
        SP["SettingsPanel.tsx"]
        ZA["ZlibApiTester.tsx"]
        API_TS["api.ts<br/>API_BASE / WS_BASE / zlibRequest"]
    end

    subgraph "异步客户端层"
        CMT["lifespan 生命周期"]
        CLT["get_zlib_client<br/>按指纹复用/重建"]
        VIEW["zlib_view<br/>统一信封注入"]
        CALL["zlib_call<br/>90s 超时包装"]
        FAIL["zlib_failure<br/>错误码映射"]
    end

    subgraph "执行层"
        DYN["动态脚本写入 + asyncio.create_subprocess_exec"]
        IDX["library_index.py<br/>索引管理"]
        ZRUN["zlibrary_runtime.py<br/>网络会话与登录"]
    end

    subgraph "工作流"
        W1["local_ebooks_workflow.py"]
        W2["duplicate_finder_workflow.py"]
        W3["zlibrary_booklist_workflow.py"]
        E1["collect_local_ebooks.py"]
        E2["collect_ebooks_with_booklists.py"]
        ZL["Zlibrary.py<br/>Z-Library SDK"]
    end

    WS --> API
    API --> ENV
    API --> FE
    API --> CMT
    API --> CLT
    API --> VIEW
    API --> CALL
    API --> FAIL
    API --> DYN
    DYN --> IDX
    DYN --> W1
    DYN --> W2
    DYN --> W3
    DYN --> E1
    DYN --> E2
    E2 --> ZRUN
    E2 --> ZL
    ZA --> API_TS
    SR --> API_TS
    SP --> API_TS
```

图示来源
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-260](file://web_api.py#L1-L260)
- [web_api.py:260-420](file://web_api.py#L260-L420)
- [env_config.py:1-62](file://env_config.py#L1-L62)
- [frontend/src/api.ts:1-59](file://frontend/src/api.ts#L1-L59)

章节来源
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-420](file://web_api.py#L1-L420)
- [env_config.py:1-62](file://env_config.py#L1-L62)
- [frontend/src/api.ts:1-59](file://frontend/src/api.ts#L1-L59)

## 核心组件

本节聚焦关键源文件及其职责：

| 组件 | 文件 | 主要职责 |
|---|---|---|
| 服务启动器 | `web_server.py` | 导入 FastAPI 实例、延迟打开浏览器、以 `127.0.0.1:8000` 启动 Uvicorn |
| Web API 控制器 | `web_api.py` | 创建 FastAPI 实例、注册 lifespan 生命周期与 CORS 中间件、挂载前端静态资源、注册环境设置、脚本元数据、WebSocket 及六个 Z-Library 测试端点、动态拼装并调用工作流脚本 |
| 环境配置 | `env_config.py` | 读取 `.env`、解析带 `export` 或引号的键值行、标准化返回 Python 字典供业务使用 |
| 前端连接层 | `frontend/src/api.ts` | 定义 `API_BASE`、`WS_BASE`、`zlibRequest`、`ZlibEnvelope`、`storedParam`/`saveParam` |
| 前端脚本运行器 | `frontend/src/ScriptRunner.tsx` | 拉取 `/api/scripts` 渲染参数表单，通过 `WS_BASE` 建立 WebSocket 推送日志 |
| 前端设置面板 | `frontend/src/SettingsPanel.tsx` | 通过 `GET/POST /api/settings` 同步并保存账户设置 |
| 前端 Z-Library 测试页 | `frontend/src/ZlibApiTester.tsx` | 调用 `/api/zlib/*` 测试端点并渲染统一信封响应 |

章节来源
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-420](file://web_api.py#L1-L420)
- [env_config.py:1-62](file://env_config.py#L1-L62)
- [frontend/src/api.ts:1-59](file://frontend/src/api.ts#L1-L59)
- [frontend/src/ScriptRunner.tsx:1-60](file://frontend/src/ScriptRunner.tsx#L1-L60)
- [frontend/src/SettingsPanel.tsx:1-35](file://frontend/src/SettingsPanel.tsx#L1-L35)
- [frontend/src/ZlibApiTester.tsx:1-40](file://frontend/src/ZlibApiTester.tsx#L1-L40)

## 架构总览

下图描述请求在浏览器与 Python 后端之间的完整链路。浏览器先获取 `frontend/dist` 下的前端资源，随后通过三类路径与服务端交互：

- 设置与脚本：`GET/POST /api/settings`、`GET /api/scripts`；
- 脚本执行：`WebSocket /api/ws/run/{script_id}`；
- Z-Library 异步客户端测试：`GET /api/zlib/login`、`GET /api/zlib/search`、`GET /api/zlib/booklists`、`GET /api/zlib/booklists/books`、`GET /api/zlib/limits`。

所有 Z-Library 请求统一经过 `get_zlib_client`、`zlib_view`、`zlib_call`、`zlib_failure` 处理，最终可能触发 index、工作流与外部 Z-Library。

```mermaid
sequenceDiagram
    participant Browser as "浏览器"
    participant Static as "StaticFiles<br/>frontend/dist"
    participant Settings as "GET/POST /api/settings"
    participant Scripts as "GET /api/scripts"
    participant WS as "WS /api/ws/run/{script_id}"
    participant ZLib as "/api/zlib/* 测试端点"
    participant Client as "get_zlib_client + client"
    participant View as "zlib_view"
    participant Call as "zlib_call (90s)"
    participant Fail as "zlib_failure"
    participant Env as "env_config.load_zlibrary_env"
    participant Index as "library_index"
    participant WF as "工作流模块"
    participant Runtime as "zlibrary_runtime / Zlibrary"

    Browser->>Static: "请求前端资源"
    Static-->>Browser: "HTML/CSS/JS"
    Browser->>Settings: "拉取环境配置"
    Settings->>Env: "load_zlibrary_env()"
    Env-->>Settings: "{ email/password/remix_* }"
    Settings-->>Browser: "JSON 配置"
    Browser->>Settings: "保存新凭据"
    Settings->>Settings: "Pydantic 校验参数"
    Settings->>Env: "ENV_FILE 写入 .env"
    Settings-->>Browser: "{ status: 'ok' }"
    Browser->>Scripts: "查询可用脚本"
    Scripts-->>Browser: "脚本元数据列表"
    Browser->>WS: "建立 WebSocket 连接"
    WS->>WS: "按 script_id 分支拼装代码"
    WS->>Index: "必要时触发展示与生成"
    WS->>WF: "exec 临时脚本 + print 输出"
    WF->>Runtime: "登录、下载、查缺补漏"
    Runtime-->>WS: "stdout/stderr 实时文本"
    WS-->>Browser: "逐行推送日志"
    Browser->>ZLib: "login/search/booklists/limits"
    ZLib->>Client: "get_zlib_client(request, domain)"
    Client->>Env: "load_zlibrary_env() 重新计算指纹"
    Client-->>View: "当前 ZlibClient"
    View->>Call: "await handler(client)"
    Call->>Call: "asyncio.wait_for(..., timeout=90)"
    Call-->>View: "payload"
    View->>View: "domain/diagnostics/ok 注入"
    View-->>Browser: "统一信封 JSON"
```

图示来源
- [web_api.py:1-260](file://web_api.py#L1-L260)
- [web_api.py:260-420](file://web_api.py#L260-L420)
- [env_config.py:1-62](file://env_config.py#L1-L62)
- [frontend/src/api.ts:1-59](file://frontend/src/api.ts#L1-L59)

章节来源
- [web_api.py:1-420](file://web_api.py#L1-L420)
- [env_config.py:1-62](file://env_config.py#L1-L62)

## 详细组件分析

### web_server.py：启动流程、自动浏览器与监听地址

`web_server.py` 是纯启动脚本，行为收敛：

1. 从 `web_api` 导入 FastAPI 应用实例 `app`；
2. 定义 `open_browser()`，通过 `webbrowser.open_new("http://127.0.0.1:8000")` 打开默认浏览器；
3. `__main__` 中打印提示信息、调度一个 `Timer(1.5, open_browser)` 在 1.5 秒后自动打开页面；
4. 调用 `uvicorn.run(app, host="127.0.0.1", port=8000)`，将监听地址固定为本地回环端口 8000。

当前实现没有显式捕获 Uvicorn 的 `KeyboardInterrupt` 或关闭信号钩子；优雅退出应依赖操作系统终止信号传递给 `uvicorn.run` 的主线程。若需改进，可在该脚本中增加信号处理，或利用 FastAPI 的 lifespan 生命周期完成资源释放。

```mermaid
flowchart TD
    Start(["执行 __main__"]) --> Print["打印启动信息"]
    Print --> Timer["调度 Timer(1.5s) 自动打开浏览器"]
    Timer --> Run["uvicorn.run(app, 127.0.0.1:8000)"]
    Run --> Serve["等待 HTTP/WS 请求"]
    Serve --> Stop["操作系统/终端中断或进程结束"]
```

图示来源
- [web_server.py:1-13](file://web_server.py#L1-L13)

章节来源
- [web_server.py:1-13](file://web_server.py#L1-L13)

### web_api.py：FastAPI 实例化、生命周期、中间件与静态资源挂载

`web_api.py` 首先定义常量与模块级状态：

- `ZLIB_TIMEOUT_SECONDS = 90.0` 表示单个 Z-Library 客户端调用最多阻塞 90 秒；
- `ZLIB_ERROR_STATUS` 把错误码映射为 HTTP 状态：`login_failed→401`、`no_profile→409`、`parse_failed→502`、`config_error→400`、`timeout→504`；
- `app.state.zlib_client` 与 `app.state.zlib_fingerprint` 记录当前请求所属进程的已建 `ZlibClient` 及其指纹；
- `lifespan` 生命周期上下文管理器在服务进入 yield 阶段前不介入业务，仅保证在离开 yield 时关闭正在使用的 `zlib_client` 并将其置空。

之后创建 FastAPI 实例并注册 `lifespan`，再追加全局 CORS 中间件，允许任意来源、方法与头部访问。最后根据 `frontend/dist` 是否存在决定是否把 `/` 挂载到 `StaticFiles`，并启用 HTML 模式以便直接返回前端页面。

这意味着：

- 用户只启动后端且不构建前端时，服务仍可正常提供 `/api/*` 接口；
- 构建前端后，浏览器可直接访问站点根路径加载前端。

章节来源
- [web_api.py:1-260](file://web_api.py#L1-L260)
- [web_api.py:416-420](file://web_api.py#L416-L420)

#### Z-Library 异步客户端测试端点

测试端点均基于统一的 `zlib_view`、`zlib_call`、`get_zlib_client` 与 `zlib_failure` 管线，因此输入参数、超时与错误语义保持一致。

| 端点 | 方法 | 入参 | 说明 |
|---|---|---|---|
| `/api/zlib/login` | POST | `domain`（可选，query） | 调用 `client.login_from_env()` 使用当前 `.env` 中的凭据登录 |
| `/api/zlib/search` | GET | `q`、`count`、`extensions`、`langs`、`year_from`、`year_to`、`exact`、`domain` | 执行分页搜索，返回 `paginator.to_dict()` |
| `/api/zlib/limits` | GET | `domain` | 查询 Z-Library 配额上限，返回 `{ limits: ... }` |
| `/api/zlib/booklists` | GET | `q`、`count`、`order`、`scope`、`domain` | `scope=private` 使用 `search_private_booklists`，否则使用 `search_public_booklists` |
| `/api/zlib/booklists/books` | GET | `list_url`、`page`、`domain` | 按书单链接或 id 获取书籍条目，内部调用 `client.booklist_books(list_url, page=page)` |

所有端点的公共行为如下：

- `domain` 是可选 query 参数；未被显式传入时回退到 `load_zlibrary_env().get("domain")`，最后回退到 `DEFAULT_DOMAIN`；
- `_csv(value)` 会把逗号分隔字符串拆成元素并 strip，用于 `extensions` 与 `langs`；
- `get_zlib_client(request, domain)` 会重新读取 `.env`，用 `(host, email, password, tuple(proxies))` 组成指纹；如果指纹变化，则关闭旧客户端并重建；
- `zlib_view(request, domain, handler)` 先取出 client，再执行 `handler(client)`，然后把响应字典合并 `domain`、`client.diagnostics`，并写入 `ok=True`；
- `zlib_call(coro)` 用 `asyncio.wait_for(coro, timeout=ZLIB_TIMEOUT_SECONDS)` 包裹协程；抛出 `TimeoutError` 时转换为 `ZlibTimeout`，其他已知异常也统一转为 JSON 响应；
- `zlib_failure(exc)` 最终返回形如 `{ ok: false, error: { code, message, http_status } }` 的结构。

前端 `ZlibApiTester.tsx` 通过 `zlibRequest(path, params, init)` 发起请求：它把 `params` 转为 URL query，向 `${API_BASE}${path}?...` 发起 `fetch`，然后尝试解析 JSON。若响应非 OK 且 payload 的 `ok !== false`，前端会补充 `code='http_error'` 的 `ZlibEnvelope`。因此测试页既能展示成功结果（含 `domain`、`transport`、`used_browser`、`waf_solved`、`last_status`），也能稳定显示错误对象。

```mermaid
flowchart TD
    Request["HTTP 请求进入 /api/zlib/*"] --> View["zlib_view(handler)"]
    View --> GetClient["get_zlib_client(request, domain)"]
    GetClient --> LoadEnv["load_zlibrary_env() 读取 .env"]
    LoadEnv --> Fingerprint["构造 (host,email,password,proxies) 指纹"]
    Fingerprint --> Cache{"指纹未变?"}
    Cache -->|是| UseOld["复用 request.app.state.zlib_client"]
    Cache -->|否| CloseOld["close 旧客户端并重建"]
    UseOld --> Handler["执行 handler(client)"]
    CloseOld --> Handler
    Handler --> Envelope["合并 domain/diagnostics/ok=true"]
    Envelope --> Call["zlib_call(wait_for(timeout=90s))"]
    Call --> Success["返回成功信封"]
    Call --> Timeout["超时 → code=timeout, http=504"]
    Call --> Known["LoginFailed/NoProfileError/ParseFailed/ZlibConfigError → 对应 http"]
    Known --> Failure["zlib_failure → ok=false+error"]
    Timeout --> Failure
```

图示来源
- [web_api.py:1-260](file://web_api.py#L1-L260)
- [frontend/src/api.ts:1-59](file://frontend/src/api.ts#L1-L59)
- [frontend/src/ZlibApiTester.tsx:1-60](file://frontend/src/ZlibApiTester.tsx#L1-L60)

#### 统一错误信封、超时与诊断信息

统一信封的最小结构为：

| 字段 | 类型 | 说明 |
|---|---|---|
| `ok` | boolean | 业务是否成功；失败时为 `false` |
| `error.code` | string | `login_failed`、`no_profile`、`parse_failed`、`config_error`、`timeout`、`internal_error`、`http_error`、`bad_response` 等 |
| `error.message` | string | 人类可读的错误详情 |
| `error.http_status` | number | 与 `code` 对应的 HTTP 状态码 |
| `domain` | string \| undefined | 当前实际使用的域名 |
| `transport` | string \| null | Z-Library 底层传输方式 |
| `used_browser` | boolean | 是否启用了浏览器辅助操作 |
| `waf_solved` | number \| undefined | WAF 检测状态数值 |
| `last_status` | number \| null | 最后一次 HTTP 状态 |

其中 `domain` 与 `transport`/`used_browser`/`waf_solved`/`last_status` 来自 `client.diagnostics`；后者是在异步客户端执行过程中收集的运行时诊断信息。前端 `ZlibEnvelope` 已经把这些诊断字段声明为可选项，并通过 `[key: string]: unknown` 保留额外属性。

超时方面，只要内部协程超过 `ZLIB_TIMEOUT_SECONDS`（当前为 90 秒），外层就会拦截为 `code=timeout`、`http_status=504`，而不再把原始超时异常透传到前端。这使测试端点对缓慢登录、大清单或网络拥塞具备一致性表现。

#### 配置文件读取、写入与 `.env` 持久化语义

`get_settings()` 调 `env_config.load_zlibrary_env()`，把 `.env` 映射为标准 Python 字典返回。  
`EnvConfigModel` 接收四个必填字符串字段：`zlibrary_email`、`zlibrary_password`、`zlibrary_remix_userid`、`zlibrary_remix_userkey`。只有这四个字段参与 Pydantic 校验；虽然 `env_config.py` 还会识别 `PROXIES` 与 `DOMAIN`，但 `EnvConfigModel` 并未暴露它们，因此前端无法直接通过 `/api/settings` 修改这两个字段。

`save_settings(config)` 的反向持久化步骤如下：

1. 若 `ENV_FILE` 存在则按行读入 `lines`；不存在时从空列表开始；
2. `update_or_append(lines_arr, key, val)` 遍历 `lines_arr`，对首个满足 `line.strip().startswith(f"{key}=")` 的行重写为 `f"{key}={val}\n"`；
3. 未命中时在末尾追加 `f"{key}={val}\n"`；
4. 依次写入 `ZLIBRARY_EMAIL`、`ZLIBRARY_PASSWORD`、`ZLIBRARY_REMIX_USERID`、`ZLIBRARY_REMIX_USERKEY`；
5. 一次性 `writelines(lines)` 写回磁盘；
6. 返回 `{"status": "ok"}`。

该函数没有每次写入后刷新内存变量；同一请求内多次 `update_or_append` 仍然在同一份 `lines` 上生效。需要注意的是，写入的是原始大写键名，不会额外添加换行或注释，因此后续 `_parse_env_line` 能正确匹配同名键。

`.env` 反写时的键与加载时的对应关系为：

| `EnvConfigModel` 字段 | `.env` 大写键 | 内部 dict 键 |
|---|---|---|
| `zlibrary_email` | `ZLIBRARY_EMAIL` | `email` |
| `zlibrary_password` | `ZLIBRARY_PASSWORD` | `password` |
| `zlibrary_remix_userid` | `ZLIBRARY_REMIX_USERID` | `remix_userid` |
| `zlibrary_remix_userkey` | `ZLIBRARY_REMIX_USERKEY` | `remix_userkey` |
| — | `ZLIBRARY_PROXIES` | `proxies`（仅读取） |
| — | `ZLIBRARY_DOMAIN` | `domain`（仅读取） |

`_parse_env_line` 的规则可概括为：

| 输入特征 | 行为 |
|---|---|
| 空白行 | 返回 `None, None` |
| 以 `#` 开头 | 视为注释 |
| 以 `export ` 开头 | 去掉前缀后再解析 |
| 不含 `=` | 非法行 |
| `KEY=VALUE` | 拆分首段 key/value 并 strip |
| 值被相同单双引号包裹 | 去除首尾同向引号 |

当 `.env` 不存在时，`load_zlibrary_env` 返回预置全空值：`{ email: '', password: '', remix_userid: '', remix_userkey: '', proxies: [], domain: '' }`，因此前端仍能加载出干净表单而不报错。

```mermaid
flowchart TD
    Line["读取一行 .env"] --> Strip["strip()"]
    Strip --> Empty{"为空或注释?"}
    Empty -->|是| Ignore["返回 None, None"]
    Empty -->|否| Export{"含 export ?"}
    Export -->|是| DropPrefix["去掉 export 前缀"]
    Export -->|否| Split
    DropPrefix --> Split{"是否含 = ?"}
    Split -->|否| Ignore
    Split -->|是| ParseKeyVal["分割首段 key=value 并 strip"]
    ParseKeyVal --> Quote{"首尾字符是相同引号?"}
    Quote -->|是| Unquote["去掉同向引号"]
    Quote -->|否| Return["返回 key, value"]
    Unquote --> Return
```

图示来源
- [env_config.py:9-26](file://env_config.py#L9-L26)
- [env_config.py:28-62](file://env_config.py#L28-L62)
- [web_api.py:128-160](file://web_api.py#L128-L160)

#### 设置写入与前端 SettingsPanel 的关系

`SettingsPanel.tsx` 在组件初始化时通过 `fetch(`${API_BASE}/api/settings`)` 拉取 `.env` 映射结果，并把 `data.email`、`data.password`、`data.remix_userid`、`data.remix_userkey` 分别填入四个输入框；`handleSave` 再把整个 `settings` 对象作为 JSON 体发送至 `POST /api/settings`。

因此两者形成明确契约：

| 方向 | 协议 | 数据形态 |
|---|---|---|
| 后端 → 前端 | `GET /api/settings` | `{ email, password, remix_userid, remix_userkey, proxies?, domain? }` |
| 前端 → 后端 | `POST /api/settings` | `{ zlibrary_email, zlibrary_password, zlibrary_remix_userid, zlibrary_remix_userkey }` |
| 后端 → 磁盘 | 写入 `.env` | `ZLIBRARY_EMAIL=...\nZLIBRARY_PASSWORD=...` 等四行 |

需要注意，`SettingsPanel.tsx` 目前仅显示邮箱、密码和 Remix ID/Key，没有暴露 `proxies` 与 `domain`；同时保存成功后只显示“设置已保存”消息，不重新拉取服务端最新值，也不把 `proxies`/`domain` 的变更反映到界面。由于 `load_zlibrary_env` 每次调用都重新读取 `.env`，新的凭据对后续请求立即生效。

章节来源
- [web_api.py:128-160](file://web_api.py#L128-L160)
- [env_config.py:1-62](file://env_config.py#L1-L62)
- [frontend/src/SettingsPanel.tsx:1-35](file://frontend/src/SettingsPanel.tsx#L1-L35)
- [frontend/src/SettingsPanel.tsx:35-91](file://frontend/src/SettingsPanel.tsx#L35-L91)

#### 脚本元数据与 ScriptRunner 调用方式

`get_scripts()` 直接返回两个脚本元数据项：

| id | name | description | 关键参数 |
|---|---|---|---|
| `collect_local_ebooks` | 本地电子书搜索与整理 | 在指定硬盘中搜索书单中的电子书，并统一归档整理 | `list_dir`、`clipboard_content`、`search_dir`、`skip_index_update`、`output_dir` |
| `collect_ebooks_with_booklists` | 书单批量下载（含 Z-Lib） | 先在本地搜索匹配书单电子书，缺失的部分尝试通过 Z-Library 网络接口补充下载 | `list_dir`、`clipboard_content`、`search_dir`、`skip_index_update`、`output_dir` |

每个脚本的 `params` 数组携带 `key`、`label`、`default`、`tooltip`，以及可选的 `type: "checkbox"`；`ScriptRunner.tsx` 据此渲染输入框或复选框。前端还会把每个参数持久化到 `localStorage`，键名为 `param_{scriptId}_{key}`。

`handleRun(scriptId)` 的执行过程如下：

1. 重置终端日志并打开虚拟终端；
2. 若是剪贴板模式，则即时调用 `navigator.clipboard.readText()`；
3. 若勾选了剪贴板但未取得内容，推送“剪贴板内容为空”错误；
4. 延时 100ms 后用 `WS_BASE` 拼接 `ws://127.0.0.1:8000/api/ws/run/{scriptId}` 建立连接；
5. `ws.onopen` 时提交 `{ params }`，并在剪贴板模式下设置 `clipboard_text`、删除 `list_dir`；
6. `ws.onmessage` 追加每行推送日志；
7. `ws.onclose` 提示连接断开；
8. `closeTerminal()` 会在 `readyState === WebSocket.OPEN` 时主动关闭连接。

因此前端与后端的关键约定是：**`scripts[].id` 必须等于后端 `preamble + dedent(...)` 分支判定的字符串**。新增脚本时需要同步修改 `get_scripts()`、`run_script_websocket` 的 `if/elif` 分支，以及 `temp_run_{script_id}.py` 文件名中的 `{script_id}` 插值。

章节来源
- [web_api.py:160-220](file://web_api.py#L160-L220)
- [frontend/src/ScriptRunner.tsx:1-60](file://frontend/src/ScriptRunner.tsx#L1-L60)
- [frontend/src/ScriptRunner.tsx:60-120](file://frontend/src/ScriptRunner.tsx#L60-L120)
- [frontend/src/api.ts:1-5](file://frontend/src/api.ts#L1-L5)

#### run_script_websocket：动态代码注入、脚本白名单与日志推送

这是整份文档最敏感的核心流程。其整体步骤如下：

1. `await websocket.accept()` 完成握手；
2. `await websocket.receive_json()` 获取包含 `params` 的请求体；
3. 提取 `list_dir`、`search_dir`、`output_dir`，并对 Windows 风格路径中的反斜杠做二次转义，避免字符串字面量出错；
4. 把 `skip_index_update` 与 `clipboard_content` 从字符串 `'true'`/`'false'` 解释为布尔；
5. 做两类前置校验：
   - 非剪贴板模式时必须提供 `list_dir`；
   - 剪贴板模式时必须收到 `clipboard_text`；
   - 任一失败都会通过 `send_text` 返回错误文本并关闭连接；
6. 在 `temp_run_{script_id}.py` 中写入由 `preamble` 和 `dedent` 拼接出的完整脚本源码；
7. 使用 `asyncio.create_subprocess_exec(sys.executable, temp_script_path, ...)` 启动独立 Python 子进程，把 stdout 与 stderr 合并；
8. 用 `readline()` 循环读取标准输出，通过 `ws.send_text(line.decode("utf-8", errors="replace"))` 实时推送到前端；
9. 结束后推送“进程结束，退出码：N”，删除临时脚本文件，并关闭 WebSocket。

`preamble` 的作用是把 `sys.stdout` 与 `sys.stderr` 包装成 UTF-8 可写封装器，从而避免 Windows 下子进程直接打印 Unicode 时报错。具体脚本分支模板按 `script_id` 选择：

- `collect_local_ebooks`：支持普通模式和剪贴板模式。普通模式调用 `process_book_list_directory`，剪贴板模式先把 `extract_book_names` 抽取书名，再用 `clean_dirname` 生成目录名并调用 `process_book_list(..., from_clipboard=True)`；
- `collect_ebooks_with_booklists`：同样区分普通模式与剪贴板模式，两者均通过 `asyncio.run(process_ebooks(..., skip_index_update, clipboard_content?))` 驱动工作流。

关于安全注意事项，以下几点必须重视：

1. **当前并非严格意义上的“脚本 ID 白名单”**：只对 `collect_local_ebooks` 与 `collect_ebooks_with_booklists` 两个分支进行有效处理，未知 ID 走 `else` 分支并返回“未知的脚本运行请求”。这在行为上接近白名单限制，但建议显式声明合法 ID 集合并进行明确判定，便于审计与维护。
2. **避免任意代码执行**：`preamble` 仅引入 `sys` 与 `io`，并将标准输出与标准错误包装为 UTF-8；实际可执行的 import 语句与业务调用来自 `script_id` 对应的分支模板。由于这些模板内硬编码了具体工作流名称，因此攻击者无法直接通过参数自由注入任意 import；但若未来改为从前端传参与拼接 import 语句，风险会显著上升。
3. **临时文件位置与命名**：临时文件位于 `{Path(__file__).parent}/temp_run_{script_id}.py`，文件名嵌入前端提供的 `script_id`。即使未知 ID 也会先落盘再拒绝，因此在生产环境仍需控制请求来源。
4. **生产环境推荐做法**：不应继续把“WebSocket 参数拼接成临时 Python 文件后 exec”作为通用机制。更安全的实现是维护一个显式 CLI 命令或命令行模块列表，每个命令对应一个真实 Python 模块，并通过 `subprocess`/异步进程队列分发任务，同时将日志通过事件总线返回给前端。

```mermaid
flowchart TD
    Entry(["WebSocket 连接进入"]) --> Accept["accept()"]
    Accept --> Receive["receive_json() 取出 params"]
    Receive --> Normalize["规范化路径与布尔标志"]
    Normalize --> CheckMode{"剪贴板模式?"}
    CheckMode -->|否| ValidateListDir{"是否提供 list_dir ?"}
    CheckMode -->|是| ValidateClipboard{"是否提供 clipboard_text ?"}
    ValidateListDir -->|否| ErrorMissing["发送缺少目录错误并 close"]
    ValidateListDir -->|是| ChooseID{"按 script_id 选择分支"}
    ValidateClipboard -->|否| ErrorClipboard["发送缺少剪贴板错误并 close"]
    ValidateClipboard -->|是| ChooseID
    ChooseID -->|collect_local_ebooks| GenA["拼装 collect_local_ebooks 模板"]
    ChooseID -->|collect_ebooks_with_booklists| GenB["拼装 collect_ebooks_with_booklists 模板"]
    ChooseID -->|其他| Unknown["推送未知脚本消息并 close"]
    GenA --> WriteTemp["写入 temp_run_{id}.py"]
    GenB --> WriteTemp
    WriteTemp --> Exec["create_subprocess_exec 运行 Python 文件"]
    Exec --> Loop["循环 readline 推送日志"]
    Loop --> Wait["wait() 等待退出码"]
    Wait --> Cleanup["删除临时脚本并 close"]
```

图示来源
- [web_api.py:260-420](file://web_api.py#L260-L420)

章节来源
- [web_api.py:260-420](file://web_api.py#L260-L420)

#### Z-Library 异步客户端的生命周期与缓存策略

`get_zlib_client` 在当前请求范围内复用同一个 `ZlibClient`，前提是以下组合未发生变化：

- 域名（经 `normalize_domain` 归一化）；
- `.env` 中的 `email`；
- `.env` 中的 `password`；
- `.env` 中的 `proxies`（转换为元组）。

一旦检测到指纹变化，会先 `await client.close()` 关闭旧连接，再以 `(proxies or None, domain=host)` 重建客户端。这样做的好处是：切换账号或更换代理后立即生效；缺点是每次调用都会重新读取 `.env` 并重算指纹，属于高频小开销读取。

`lifespan` 中只在服务关闭时清理残留客户端：

```python
@asynccontextmanager
async def lifespan(application: FastAPI):
    yield
    client = getattr(application.state, "zlib_client", None)
    if client is not None:
        await client.close()
        application.state.zlib_client = None
```

这意味着开发阶段的热重载不会自动关闭上一个实例的连接；若频繁热重启服务，建议在启动前也显式检查并关闭 `application.state.zlib_client`。

章节来源
- [web_api.py:30-78](file://web_api.py#L30-L78)
- [web_api.py:80-110](file://web_api.py#L80-L110)

### 工作流与运行时模块协作关系

`web_api.py` 通过两种方式与工作流集成：

- 对 `collect_local_ebooks`，动态模板内导入了本地电子书搜集相关文件与工作流函数；
- 对 `collect_ebooks_with_booklists`，动态模板内调用 `collect_ebooks_with_booklists.process_ebooks`，该方法通常还会驱动 `library_index` 与 `zlibrary_runtime`；
- 凭据与环境（`proxies`、`domain`）读取由 `load_zlibrary_env()` 统一完成，再由 Z-Library 相关的客户端或 runtime 类使用；
- Z-Library 测试端点并不经过工作流，而是直接驱动 `zlibrary_async.ZlibClient` 的分页查询、私域/公域书单与限额接口。

因此可以归纳以下调用方向：

| 层级 | 角色 | 相关文件 |
|---|---|---|
| Web 层 | FastAPI 路由、CORS、静态托管 | `web_api.py` |
| 配置层 | 读取 `.env` | `env_config.py` |
| 异步客户端层 | 指纹缓存、90s 超时、统一信封、错误映射 | `web_api.py` 中 `get_zlib_client`/`zlib_view`/`zlib_call`/`zlib_failure` |
| 索引层 | 文件清单与索引比对 | `library_index.py` |
| 工作流层 | 收集、去重、书目整理 | `local_ebooks_workflow.py`、`duplicate_finder_workflow.py`、`zlibrary_booklist_workflow.py` |
| 下载层 | Z-Library 网络会话与凭据 | `zlibrary_runtime.py`、`Zlibrary.py` |
| 执行入口 | 从命令行或前端间接驱动 | `collect_local_ebooks.py`、`collect_ebooks_with_booklists.py` |

```mermaid
graph LR
    API["web_api.run_script_websocket"] --> TEMP["temp_run_{id}.py"]
    API2["/api/zlib/*"] --> CLIENT["ZlibClient"]
    TEMP --> CE["collect_ebooks_with_booklists"]
    TEMP --> CL["collect_local_ebooks"]
    CE --> LI["library_index"]
    CE --> ZR["zlibrary_runtime"]
    CE --> ZL["Zlibrary"]
    CLIENT --> LR["zlibrary_async<br/>login/search/booklists/limits"]
    CL --> LI
```

图示来源
- [web_api.py:260-420](file://web_api.py#L260-L420)
- [web_api.py:80-110](file://web_api.py#L80-L110)
- [zlibrary_booklist_workflow.py](file://zlibrary_booklist_workflow.py)
- [duplicate_finder_workflow.py](file://duplicate_finder_workflow.py)
- [local_ebooks_workflow.py](file://local_ebooks_workflow.py)
- [library_index.py](file://library_index.py)
- [zlibrary_runtime.py](file://zlibrary_runtime.py)
- [Zlibrary.py](file://Zlibrary.py)

章节来源
- [web_api.py:80-220](file://web_api.py#L80-L220)
- [web_api.py:260-420](file://web_api.py#L260-L420)
- [env_config.py:1-62](file://env_config.py#L1-L62)

## 依赖关系分析

| 依赖方 | 依赖项 | 作用 |
|---|---|---|
| `web_server.py` | `web_api.app` | 需要 FastAPI 应用实例 |
| `web_server.py` | `uvicorn` | 提供 ASGI 服务器 |
| `web_server.py` | `webbrowser` | 自动打开本地站点 |
| `web_server.py` | `threading.Timer` | 延迟打开浏览器 |
| `web_api.py` | `fastapi` | 路由、中间件、WebSocket、静态文件 |
| `web_api.py` | `pydantic.BaseModel` | 校验 POST /api/settings 的请求体 |
| `web_api.py` | `env_config.load_zlibrary_env` | 读取并格式化凭据、代理与域名 |
| `web_api.py` | `zlibrary_async.ZlibClient` | 执行登录、搜索、书单、限额等异步请求 |
| `web_api.py` | `zlibrary_async_const.*` | DEFAULT_DOMAIN 与 LoginFailed/NoProfileError/ParseFailed/ZlibConfigError/ZlibTimeout 等错误常量 |
| `web_api.py` | `zlibrary_booklist_workflow` | 动态脚本模板的工作流入口 |
| `web_api.py` | `collect_local_ebooks` | 动态脚本模板的工作流入口 |
| `web_api.py` | `asyncio.create_subprocess_exec` | 启动独立 Python 子进程执行临时脚本 |
| `env_config.py` | `pathlib.Path` | 定位 `.env` 文件 |
| `frontend/src/*.tsx` | `api.ts` | 共用 `API_BASE`/`WS_BASE`、`zlibRequest`、信封类型与参数缓存 |

```mermaid
graph TD
    Server["web_server.py"] --> App["web_api.py app"]
    Server --> Uvicorn["uvicorn.run(...)"]
    App --> Lifespan["lifespan"]
    App --> CORS["CORSMiddleware"]
    App --> Static["StaticFiles frontend/dist"]
    App --> Pydantic["EnvConfigModel"]
    App --> Env["env_config.py"]
    App --> Subprocess["asyncio.create_subprocess_exec"]
    App --> ZClient["zlibrary_async.ZlibClient"]
    Env --> DotEnv[".env"]
    FEApp["frontend/src/*.tsx"] --> APISrc["api.ts"]
    APISrc --> ZLibEndpoints["/api/zlib/*"]
```

图示来源
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-110](file://web_api.py#L1-L110)
- [web_api.py:260-420](file://web_api.py#L260-L420)
- [env_config.py:1-10](file://env_config.py#L1-L10)
- [frontend/src/api.ts:1-59](file://frontend/src/api.ts#L1-L59)

章节来源
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-420](file://web_api.py#L1-L420)
- [env_config.py:1-62](file://env_config.py#L1-L62)

## 性能注意事项

1. **Z-Library 客户端指纹比较成本不高**，但每次调用都会重新读取 `.env`；若并发极高，可考虑缓存最近一次读取结果，并在更新设置后失效缓存。
2. **90 秒超时会占用一个事件循环协程**；长时间搜索、大清单或弱网情况下可能堆积等待任务。生产环境可区分端点的独立超时时间，或在队列层设置取消令牌。
3. **WebSocket 阻塞性**：`while True: readline()` 在主协程内逐个读取，适合低并发场景；高并发时应考虑任务队列、消费者协程池或基于事件的日志管道。
4. **临时脚本 I/O**：每个脚本运行都会写入并删除一个临时文件，频繁调用会产生额外磁盘操作。可改为字符串执行或持久化模板参数化执行。
5. **路径转义成本**：对所有路径反复执行 `replace("\\", "\\\\")` 属于简单线性扫描，开销不高；但若参数数量增大，建议使用正规序列化方式，例如 JSON 传递原始路径、子进程侧统一 decode。
6. **索引刷新**：`skip_index_update` 是重要开关。跳过索引检查可缩短响应时间，但同时可能导致索引陈旧；建议在后台增量刷新索引，而不是让前端长期禁用同步。
7. **CORS 宽放行**：`allow_origins=["*"]` 搭配 `allow_credentials=True` 便于开发调试，但不适合对外暴露的生产环境。生产应限定可信 origin 列表，并根据跨域 Cookie 与敏感头做出显式决策。
8. **lifespan 只清理最后一个活动客户端**：如果请求间出现多实例，需注意 `application.state.zlib_client` 可能被覆盖或残留；当前实现适用于常见单请求生命周期。

[本节为通用性能建议，不直接分析具体代码片段]

## 故障排查指南

### 端口冲突或服务无法打开

症状：终端报端口占用，或点击自动链接失败。

排查要点：

- 确认是否存在其他程序占用了 `127.0.0.1:8000`；
- 关闭已有 Uvicorn 或 FastAPI 进程后重新启动；
- 注意 `web_server.py` 中 `open_browser()` 使用 `open_new`，不同操作系统对多窗口策略存在差异；
- 如果不需要自动打开浏览器，可在 `web_server.py` 的 `__main__` 中移除 `Timer` 调用。

章节来源
- [web_server.py:1-13](file://web_server.py#L1-L13)

### WebSocket 跨域异常

症状：浏览器控制台显示连接被拒绝、跨域拦截或 `WebSocket connection failed`。

排查要点：

- 确认当前请求的 origin 是否在 `allow_origins` 列表中；
- 当前 CORS 使用了 `allow_origins=["*"]` 且 `allow_credentials=True`，这在某些浏览器或代理环境下会被视为不安全配置；
- 检查代理服务器或反向代理是否丢弃 Upgrade 协议头；
- 在本地开发时可保留通配符，在生产中务必缩小 origin 范围并显式列举可信域名。

章节来源
- [web_api.py:1-120](file://web_api.py#L1-L120)

### Z-Library 测试端点返回错误信封

症状：`/api/zlib/*` 返回 `ok=false`，或提示 401、400、409、502、504。

排查要点：

| 现象 | 可能原因 | 处理方式 |
|---|---|---|
| 401 `login_failed` | `.env` 中 `ZLIBRARY_EMAIL` 或 `ZLIBRARY_PASSWORD` 为空或无效 | 先用 `SettingsPanel` 保存凭据，再调用 login |
| 400 `config_error` | 账号配置不符合服务端要求 | 检查账号与权限 |
| 409 `no_profile` | 当前账号尚未绑定可用 Profile | 在服务端完善档案后再试 |
| 502 `parse_failed` | 远端返回页面结构变化导致解析失败 | 核对 `zlibrary_async` 版本或临时降低 count |
| 504 `timeout` | 单个请求超过 90 秒 | 减少 `count`、缩小 `year_from/year_to`、或提升超时 |
| 前端拿到 `http_error`/`bad_response` | 非 JSON 或 Network 层面异常 | 检查本地服务是否仍在运行与反向代理是否正确转发 |

`ZlibApiTester.tsx` 会统一记录 `outcome.login`、`outcome.search`、`outcome.limits`、`outcome.booklists`、`outcome.books`，并可展开查看 `raw` 原始 JSON。若需要验证具体 `domain`、`transport`、`used_browser`、`waf_solved`、`last_status`，请优先从这些原始字段入手。

章节来源
- [web_api.py:30-120](file://web_api.py#L30-L120)
- [frontend/src/ZlibApiTester.tsx:1-120](file://frontend/src/ZlibApiTester.tsx#L1-L120)
- [frontend/src/api.ts:1-59](file://frontend/src/api.ts#L1-L59)

### 脚本执行权限错误或路径失效

症状：WebSocket 推送“发生异常”，或子进程无法启动、导入失败。

排查要点：

- 检查工作流模块所在的父目录是否在 Python 模块搜索路径下；
- `cwd=str(Path(__file__).parent)` 确保子进程相对路径相对于 `web_api.py` 所在目录解析；
- Windows 路径中的反斜杠已在请求参数阶段做二次转义；如果仍存在语法报错，请核对传入的 `list_dir`、`search_dir`、`output_dir`；
- 检查 `.env` 文件是否具有读写权限，因为 `POST /api/settings` 会重写 `.env`；
- 若脚本抛出异常，会被 `try/except` 捕获并通过 `print` 输出，最终经 stdout 推送到前端；
- 临时文件 `temp_run_{script_id}.py` 在执行结束后清理；若因进程被强制中断而残留，手动删除后重试。

章节来源
- [web_api.py:260-420](file://web_api.py#L260-L420)
- [env_config.py:28-62](file://env_config.py#L28-L62)

### 设置保存不生效

症状：界面提交了新邮箱或密码，但工具仍然使用旧值。

排查要点：

- 确认 POST 返回 `{"status": "ok"}`；
- 确认 `.env` 中存在对应的大写键 `ZLIBRARY_EMAIL`、`ZLIBRARY_PASSWORD`、`ZLIBRARY_REMIX_USERID`、`ZLIBRARY_REMIX_USERKEY`；
- 确认目标键不是注释行或 `export` 前缀行导致被忽略；
- `update_or_append` 会替换首个匹配键名开头的行；若自定义了多余空格或大小写不一致的行，可能不会被精确替换；
- `SettingsPanel` 保存后不会重新拉取 `/api/settings`，如需确认应以页面刷新或调用 `GET /api/settings` 为准；
- 若新增行出现在文件末尾，需确认服务重新加载了 `.env`；`load_zlibrary_env` 每次读取新值，但业务模块若在启动期缓存了 `.env`，则需重启或重新加载。

章节来源
- [web_api.py:128-160](file://web_api.py#L128-L160)
- [env_config.py:9-62](file://env_config.py#L9-L62)
- [frontend/src/SettingsPanel.tsx:1-35](file://frontend/src/SettingsPanel.tsx#L1-L35)

### 未知脚本运行请求

症状：WebSocket 推送“未知的脚本运行请求”。

原因：`script_id` 不在已知分支中。

解决办法：

- 在前端只暴露 `get_scripts()` 返回的两个脚本；
- 如需扩展，先在 `get_scripts()` 中添加元数据，再在 `run_script_websocket` 中新增对称分支；
- 建议改用显式合法的脚本 ID 列表，使未知请求直接拒绝而非停留在宽松判断；
- 注意 `temp_run_{script_id}.py` 的名称仍会从 `script_id` 生成，即使进入 else 分支也可能先写盘，因此需控制调用入口。

章节来源
- [web_api.py:160-220](file://web_api.py#L160-L220)
- [web_api.py:260-420](file://web_api.py#L260-L420)

## 结论

Ebook Toolbox Plus 的 Web 端以 `web_server.py` 为轻量入口、`web_api.py` 为功能中枢、`env_config.py` 为凭据载体。它通过 FastAPI 同时提供配置读写、脚本枚举与 WebSocket 驱动的异步执行，并利用静态资源托管为浏览器提供一致的前端体验；新增的 Z-Library 异步客户端测试端点则通过 `lifespan`、`get_zlib_client` 指纹缓存、`zlib_view` 信封注入、`zlib_call` 超时与 `zlib_failure` 错误映射，把登录、搜索、书单与限额能力暴露为结构稳定的 JSON 接口，方便前端 `ZlibApiTester.tsx` 验证连通性与返回结构。

对于现有架构，短期改进优先级建议为：

1. 将 WebSocket 的 `script_id` 处理改造为显式白名单常量与单向判定；
2. 用模块化 CLI 替代“参数拼接生成临时 Python 文件”的方案，并通过进程队列分发任务；
3. 收紧 CORS，并根据业务是否需要凭证调整 `allow_origins` 与 `allow_credentials`；
4. 为 Z-Library 各端点提供独立的超时时间，避免单一 90 秒配置拖累全部接口；
5. 让 `SettingsPanel` 同时暴露 `proxies` 与 `domain`，并在保存后拉取最新配置；
6. 在 `lifespan` 启动时也检查并关闭遗留 `zlib_client`，使热重载更稳健；
7. 为超时、权限、网络错误与索引失败补充结构化错误码，便于前端精准反馈。

这样可以在保持现有简洁性的同时，提升安全性、可维护性与生产可用性。