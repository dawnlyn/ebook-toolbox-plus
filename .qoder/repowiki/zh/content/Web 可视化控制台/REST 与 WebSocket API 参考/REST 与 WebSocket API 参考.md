# REST 与 WebSocket API 参考

<cite>
**本文档引用的文件**
- [web_api.py](file://web_api.py)
- [env_config.py](file://env_config.py)
- [web_server.py](file://web_server.py)
- [Zlibrary.py](file://Zlibrary.py)
- [zlibrary_async.py](file://zlibrary_async.py)
- [zlibrary_async_dom.py](file://zlibrary_async_dom.py)
- [zlibrary_async_const.py](file://zlibrary_async_const.py)
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
- [SettingsPage.tsx](file://frontend/src/SettingsPage.tsx)
- [App.tsx](file://frontend/src/App.tsx)
- [ScriptRunner.tsx](file://frontend/src/ScriptRunner.tsx)
- [DownloadsPage.tsx](file://frontend/src/DownloadsPage.tsx)
- [HistoryPage.tsx](file://frontend/src/HistoryPage.tsx)
- [DownloadBar.tsx](file://frontend/src/DownloadBar.tsx)
- [api.ts](file://frontend/src/api.ts)
- [vite.config.ts](file://frontend/vite.config.ts)
- [package.json](file://frontend/package.json)
- [eslint.config.js](file://frontend/eslint.config.js)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [接口详细说明](#接口详细说明)
6. [依赖关系分析](#依赖关系分析)
7. [性能考虑](#性能考虑)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：前端集成清单](#附录前端集成清单)

## 简介

Ebook Toolbox Plus 的 Web 控制台由两部分组成：后端是一个基于 FastAPI + Uvicorn 的小型 HTTP / WebSocket 服务，前端使用 React + TypeScript + Vite 构建。后端提供四类能力：

- **RESTful 配置接口**：读取与回写项目根目录 `.env` 中的 Z-Library 凭据、下载目录、并发数与每本线程数；同时返回脚本的元数据 schema。
- **异步入队式 Z-Library 下载接口**：通过 `DownloadManager` 对单个 link 或批量 items 立即入队并返回 id 列表，进度统一从 `/api/zlib/downloads` 轮询。
- **WebSocket 脚本执行通道**：根据前端传入的参数动态拼装 Python 脚本代码，通过子进程执行并把标准输出逐行推回浏览器。
- **Z-Library 账户限额查询**：通过 `/api/zlib/limits` 拉取当前账户的日下载配额，供前端配额进度条渲染。
- **静态资源托管**：将构建后的 `frontend/dist` 作为静态站点挂载到 `/`。

本文档面向希望对接或二次开发该 Web API 的读者，重点覆盖接口定义、请求/响应形态、错误处理、以及前端如何消费这些接口。

**Section sources**
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-16](file://web_api.py#L1-L16)

## 项目结构

```mermaid
graph TB
    subgraph "浏览器"
        Browser["浏览器"]
    end

    subgraph "Vite 开发服务器（可选）"
        Vite["vite.devServer.proxy<br/>/api -> 127.0.0.1:8000"]
    end

    subgraph "Python 后端"
        WebServer["web_server.py<br/>uvicorn.run(host=127.0.0.1:8000)"]
        WebAPI["web_api.py<br/>FastAPI app"]
        EnvConfig["env_config.py<br/>load_zlibrary_env() / clamp_threads()"]
        DownloadMgr["zlibrary_download_manager.DownloadManager"]
        AsyncClient["zlibrary_async.ZlibClient.get_limits()"]
    end

    subgraph "文件系统"
        DotEnv[".env 环境变量文件"]
        FrontendDist["frontend/dist"]
        TempScript["temp_run_*.py 临时脚本"]
    end

    Browser -->|HTTP GET/POST| WebAPI
    Browser -->|WebSocket| WebAPI
    Vite -->|proxy| WebAPI
    WebAPI --> EnvConfig
    EnvConfig --> DotEnv
    WebAPI --> DownloadMgr
    WebAPI --> AsyncClient
    WebAPI -->|mount 静态| FrontendDist
    WebAPI -->|创建并执行| TempScript
```

**图示来源**
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-907](file://web_api.py#L1-L907)
- [env_config.py:1-108](file://env_config.py#L1-L108)
- [vite.config.ts:1-7](file://frontend/vite.config.ts#L1-L7)

本节给出的是整体组织方式。实际代码中：

- `web_server.py` 只做启动引导：打印提示、延迟弹出浏览器，并调用 `uvicorn.run(app, host="127.0.0.1", port=8000)`。
- `web_api.py` 是 FastAPI 应用主体：注册设置接口、脚本 schema、Z-Library REST 接口、eAPI 兼容路由、WebSocket 运行端点、CORS 中间件、`StaticFiles` 挂载、以及 `EnvConfigModel` Pydantic 模型。
- `env_config.py` 实现 `.env` 文件的解析逻辑、并发度与线程数的夹取函数（`clamp_concurrency`、`clamp_threads`）、代理校验函数（`validate_proxies`）与 `load_zlibrary_env()`。
- `zlibrary_download_manager.py` 提供 `DownloadManager`，负责按并发上限做任务调度、记录快照（`running`/`limit`/`records`）、清理已完成记录，以及本地文件名匹配与已下载文件重命名汇总。
- `zlibrary_async.py` 的 `ZlibClient.get_limits()` 先尝试 eAPI 个人主页 `/eapi/user/profile`，失败后回退到下载页 HTML 解析。
- 前端在 `frontend/src/` 下以 React 函数式组件组织，`App.tsx` 是入口，组合 `SettingsPage` 与 `ScriptRunner`；`SettingsPage.tsx` 现在承担全部 `.env` 相关配置的表单与保存；`DownloadsPage.tsx` 通过 `api.ts` 暴露的 `fixDownloadNames()` 与 `checkLocalDownloads(items)` 完成“修复文件名”和“本地下载补全”交互。

**Section sources**
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-907](file://web_api.py#L1-L907)
- [env_config.py:1-108](file://env_config.py#L1-L108)
- [zlibrary_async.py:307-328](file://zlibrary_async.py#L307-L328)
- [App.tsx:1-19](file://frontend/src/App.tsx#L1-L19)

## 核心组件

### EnvConfigModel（参数校验模型）

`EnvConfigModel` 是 FastAPI 自动完成请求体验证与 JSON Schema 生成的基础。它声明了八个字段：四个必填字符串（`zlibrary_email`、`zlibrary_password`、`zlibrary_remix_userid`、`zlibrary_remix_userkey`）和四个可选值（`zlibrary_download_dir`、`zlibrary_download_concurrency`、`zlibrary_download_threads`、`zlibrary_proxies`）。未出现在请求体里的可选字段会保持原 Python 默认值（`None`），从而避免只改凭据时把其它配置覆盖成默认——这是设计上的重要约定。当必填字段缺失、类型不匹配时，Pydantic 会由 FastAPI 转换为 422 Unprocessable Entity 响应。

需要注意的是，`zlibrary_download_concurrency` 与 `zlibrary_download_threads` 的类型声明为 `int | None`，但 Pydantic v2 默认允许宽松的数字转换（`float(5.7)` → `5`）；真正的范围归一化由后端显式的 `clamp_concurrency` / `clamp_threads` 在写入前完成，而不是靠模型约束完成。因此“输入类型非法”的 422 主要发生在传非数字、传空对象等情形。

**Section sources**
- [web_api.py:265-276](file://web_api.py#L265-L276)

### load_zlibrary_env（配置读取）

`load_zlibrary_env()` 从 `.env` 文件中逐行解析键值对，忽略注释行与空行，去除可选的 `export ` 前缀，自动解包单双引号包裹的值。除凭据映射为扁平的 `email/password/remix_userid/remix_userkey` 之外，还会解析以下键：

| `.env` 键 | 返回字段 | 说明 |
| --- | --- | --- |
| `ZLIBRARY_DOWNLOAD_DIR` | `download_dir` | 下载落盘目录，不存在时为空串 |
| `ZLIBRARY_DOWNLOAD_CONCURRENCY` | `download_concurrency` | 经 `clamp_concurrency()` 归一到 `[1, 10]` |
| `ZLIBRARY_DOWNLOAD_THREADS` | `download_threads` | 经 `clamp_threads()` 归一到 `[1, 32]` |
| `ZLIBRARY_PROXIES` | `proxies` | 已分割为字符串数组；未配置时为 `[]` |

若 `.env` 不存在则返回全空的初始字典——这意味着“未配置”是一种合法状态，前端不应把它当作错误。

**Section sources**
- [env_config.py:11-56](file://env_config.py#L11-L56)
- [env_config.py:70-108](file://env_config.py#L70-L108)

### run_script_websocket（脚本执行编排）

这是整个系统中最复杂的一段后端逻辑，其职责包括：

1. 接受 WebSocket 连接，读取一条 JSON 消息 `{ "params": {...} }`。
2. 对路径类参数做反斜杠转义，避免格式化时产生非法字面量。
3. 把 checkbox 类型的布尔标记（如 `skip_index_update`、`clipboard_content`）规范化成 Python 表达式需要的 `True/False`。
4. 在剪贴板模式下校验 `list_dir` 是否被跳过；若启用了剪贴板模式却未收到内容，直接回推错误文本并关闭连接。
5. 拼装带有 UTF-8 `stdout`/`stderr` 重定向的前导代码（`preamble`），再按 `script_id` 分派到不同脚本模板（当前仅 `collect_local_ebooks` 与 `collect_ebooks_with_booklists`）。
6. 将拼装的完整脚本写入 `temp_run_{script_id}.py`，用 `asyncio.create_subprocess_exec` 以当前 Python 解释器运行，并把 `stderr` 合并到 `stdout`。
7. 循环读取子进程输出的每一行，通过 `websocket.send_text` 推送；退出后追加退出码行；最终删除临时脚本并关闭连接。

**Section sources**
- [web_api.py:580-690](file://web_api.py#L580-L690)

### zlib_failure 与异常统一包装

所有涉及网络调用的视图均通过 `zlib_view` → `zlib_call` → `zlib_failure` 这条链路统一产出 JSON 响应。其中 `WafBlocked` 会被特殊处理，返回固定 `code=waf_blocked` 且 `http_status` 透传底层状态码；其他 `ZlibError` 子类通过 `ZLIB_ERROR_STATUS` 映射表决定 HTTP 状态码；普通异常则落入 `internal_error`。超时分支单独在 `zlib_call` 内抛出 `ZlibTimeout`，再由 `zlib_failure` 归类为 `timeout: 504`。

**Section sources**
- [web_api.py:28-38](file://web_api.py#L28-L38)
- [web_api.py:100-141](file://web_api.py#L100-L141)

### get_zlib_client_for_state（eAPI 兼容客户端缓存）

`get_zlib_client_for_state` 维护一个与当前 `.env` 绑定的 `ZlibClient` 实例：当 host/email/password/proxies/concurrency/threads/domains 构成的指纹变化时关闭旧连接并重建；同时 `lifespan` 钩子在应用关闭时清理。eAPI 相关的路由共享同一个 `app.state.zlib_client` 与 `app.state.zlib_fingerprint`，保证同一请求上下文内的连接复用。**修改代理后必须重新登录**，因为 `proxies` 是指纹的一部分，指纹变化会销毁旧会话。

**Section sources**
- [web_api.py:14-23](file://web_api.py#L14-L23)
- [web_api.py:118-137](file://web_api.py#L118-L137)

### redact_secrets（敏感字段脱敏）

`redact_secrets` 递归遍历 dict/list，对 `remix_userkey` 与 `password` 两个键名替换为 `***`，其它值原样保留。它在 eAPI 兼容路由中用于包裹远端返回结果，避免凭据泄漏到浏览器。

**Section sources**
- [web_api.py:41-51](file://web_api.py#L41-L51)

### DownloadManager（异步入队、进度快照、本地文件名匹配与名称修复）

`DownloadManager` 位于独立的 `zlibrary_download_manager.py`，在 `web_api.py` 的 `lifespan` 钩子里创建，并以 `lambda domain: get_zlib_client_for_state(request.app.state, domain)` 作为按需解析客户端的工厂，`limit` 与 `threads` 分别来自 `load_zlibrary_env()["download_concurrency"]` 与 `load_zlibrary_env()["download_threads"]`。

关键方法：

- `enqueue(items, *, subdir="", domain="")`：接受 item 列表，逐个入队；返回已分配的整数 id 列表。item 可以是 `{ link, filename_hint[, authors][, book_ref] }`，其中的 `authors` 会在构造最终文件名时使用。
- `set_limit(value)`：调整并发上限，正在运行的任务保持占用自己的槽位。
- `set_threads(value)`：更新每本书的并行连接数；该方法内部会对输入再次调用 `clamp_threads` 确保落在 `[1, 32]` 区间内。
- `snapshot()`：汇总数据库中的所有记录，计算 `running` 数，附加 `limit`、`threads` 与 `download_dir` 返回给上层。
- `clear_finished(scope="")`：移除已完成记录；`scope='completed'` 只删成功记录、失败记录留待重试，返回 `removed` 条数与当前存活任务数 `running`。
- `retry_failed()` / `retry_record(id)`：重失败的全部或指定一条，返回 `{ retried, ids }`。
- `stop(record_id=None)`：停止运行中和排队中的任务，返回 `{ stopped, ids }`。
- `local_matches(items, root=None)`：纯同步方法。按每个 item 的 `title` 与 `authors` 经 `book_filename()` 拼出期望的文件茎（stem），然后扫描下载目录下所有文件的 stem，返回命中的 `key` 数组——**只有严格符合「标题 (作者)」命名规则的条目才算已本地下载**。
- `local_stems(root=None)`：静态方法，返回下载目录（默认即 `ZlibClient.resolve_download_dir(None)`）下的全部文件 stem 集合，供 `local_matches` 复用。
- `fix_names()`：异步方法。筛选状态为 `done`/`reused` 且 `name_fixed != 'ok'` 的记录，分组按完整 path 聚合，每个组串行走 `_fix_group`，最终汇总返回一个含计数字段的摘要（见下文第五组补充）。

注意：队列本身没有容量上限，`limit` 仅限制同时并发运行的数量；`threads` 则控制“每本电子书”的连接数，两者共同影响总连接规模。

**Section sources**
- [web_api.py:42-52](file://web_api.py#L42-L52)
- [zlibrary_download_manager.py:96-120](file://zlibrary_download_manager.py#L96-L120)
- [zlibrary_download_manager.py:224-265](file://zlibrary_download_manager.py#L224-L265)
- [zlibrary_download_manager.py:491-507](file://zlibrary_download_manager.py#L491-L507)

## 架构总览

下面的时序图展示了“发起一个本地电子书搜集任务”从按钮点击到日志落地的完整链路。

```mermaid
sequenceDiagram
    participant 用户 as "浏览器用户"
    participant SettingsPage as "SettingsPage.tsx"
    participant ScriptRunner as "ScriptRunner.tsx"
    participant DownloadsPage as "DownloadsPage.tsx"
    participant WebAPI as "web_api.py"
    participant EnvConfig as "env_config.py"
    participant Subprocess as "Python 子进程"

    Note over 用户,WebAPI: 页面加载阶段
    ScriptRunner->>WebAPI: GET /api/scripts
    WebAPI-->>ScriptRunner: 脚本 schema 数组

    Note over 用户,Subprocess: 保存设置阶段
    SettingsPage->>WebAPI: POST /api/settings (EnvConfigModel)
    WebAPI->>EnvConfig: clamp_concurrency()/clamp_threads()
    WebAPI->>EnvConfig: update_or_append 逐行改写 .env
    WebAPI->>WebAPI: manager.set_limit()/set_threads()
    WebAPI-->>SettingsPage: {"status":"ok","download_concurrency":"download_threads":...}
    SettingsPage->>WebAPI: GET /api/settings（刷新）

    Note over 用户,Subprocess: 执行脚本阶段
    用户->>ScriptRunner: 点击运行
    ScriptRunner->>WebAPI: new WebSocket('/api/ws/run/{id}')
    WebAPI->>WebAPI: send_text('开始执行: ...')
    WebAPI->>Subprocess: asyncio.create_subprocess_exec
    Subprocess-->>WebAPI: print 输出逐行
    WebAPI-->>ScriptRunner: send_text(日志行)
    Subprocess-->>WebAPI: 退出码
    WebAPI-->>ScriptRunner: send_text('[进程结束，退出码：N]')
    WebAPI-->>ScriptRunner: close
```

**图示来源**
- [ScriptRunner.tsx:110-175](file://frontend/src/ScriptRunner.tsx#L110-L175)
- [SettingsPage.tsx:70-110](file://frontend/src/SettingsPage.tsx#L70-L110)
- [web_api.py:280-345](file://web_api.py#L280-L345)
- [web_api.py:580-690](file://web_api.py#L580-L690)
- [env_config.py:24-33](file://env_config.py#L24-L33)

## 接口详细说明

### 第一组：设置接口

#### GET /api/settings

**用途**：拉取当前已解析的 Z-Library 环境配置，供前端表单初始化渲染。

**请求**

无查询参数，无需请求体。

**成功响应 `200 OK`**

响应体为一个对象，包含以下字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `email` | string | 来自 `.env` 中的 `ZLIBRARY_EMAIL` |
| `password` | string | 来自 `.env` 中的 `ZLIBRARY_PASSWORD` |
| `remix_userid` | string | 来自 `.env` 中的 `ZLIBRARY_REMIX_USERID` |
| `remix_userkey` | string | 来自 `.env` 中的 `ZLIBRARY_REMIX_USERKEY` |
| `domain` | string | 当前域名，来自 `.env` 或为空串 |
| `proxies` | array\<string\> | 经逗号切分后的代理列表，未配置时为 `[]` |
| `download_dir` | string | 解析后的下载目录，缺失时为空串 |
| `download_concurrency` | number | 经 `clamp_concurrency()` 归一化后的并发数 |
| `download_threads` | number | 经 `clamp_threads()` 归一化后的每本线程数 |

注意：字段名与 `.env` 中的键名不一致（例如 `ZLIBRARY_EMAIL` → `email`），这是一个易错点。前端在 `useEffect` 中做了显式的映射赋值。

`.env` 不存在时的行为：仍返回 200，但上述各类键均为对应默认值（并发默认为 5、线程默认为 16、代理为空数组、目录为空串），而非 404。

**curl 示例**

```bash
curl http://127.0.0.1:8000/api/settings
```

**fetch 示例（用于初始化表单）**

```js
const res = await fetch(`${API_BASE}/api/settings`);
const data = await res.json();
setConfig({ email: data.email || '', password: data.password || '', remix_userid: data.remix_userid || '', remix_userkey: data.remix_userkey || '', domain: data.domain || '', proxies: data.proxies || [] });
setDirectory(String(data.download_dir ?? ''));
setConcurrency(String(data.download_concurrency ?? 5));
setThreads(String(data.download_threads ?? 16));
setProxies((data.proxies ?? []).join(', '));
```

**Section sources**
- [web_api.py:278-281](file://web_api.py#L278-L281)
- [env_config.py:70-108](file://env_config.py#L70-L108)
- [SettingsPage.tsx:26-52](file://frontend/src/SettingsPage.tsx#L26-L52)

#### POST /api/settings

**用途**：将新设置的凭据、下载目录、并发数、每本线程数与代理回写到项目根目录的 `.env` 文件，并立即应用到仍在驻留的客户端与队列。

**请求体**

必须为 `application/json`，且满足 `EnvConfigModel` 的全部六个字段（两个凭据组合必填，其余可选）：

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `zlibrary_email` | string | 是 | — | Z-Library 登录邮箱 |
| `zlibrary_password` | string | 是 | — | Z-Library 登录密码 |
| `zlibrary_remix_userid` | string | 是 | — | Remix 模式的备用标识 |
| `zlibrary_remix_userkey` | string | 是 | — | Remix 模式的备用密钥 |
| `zlibrary_download_dir` | string \| null | 否 | `null` | 下载落盘目录；为 null 表示不修改该行，否则经 `(val or "").strip()` 处理后写回 |
| `zlibrary_download_concurrency` | int \| null | 否 | `null` | 下载并发数，经 `clamp_concurrency()` 归一到 `[1, 10]` 后再写回 |
| `zlibrary_download_threads` | int \| null | 否 | `null` | 每本多线程数，经 `clamp_threads()` 归一到 `[1, 32]` 后再写回 |
| `zlibrary_proxies` | string \| null | 否 | `null` | 逗号分隔的代理字符串，经 `validate_proxies()` 校验，每项须含协议前缀（`://`）；校验失败返回结构化错误 |

**敏感字段处理**

请求体中携带的是明文密码。后端在 `save_settings` 中以纯文本方式读取 `.env` 的行，再通过 `update_or_append` 按行定位 `KEY=` 前缀进行替换或在末尾追加。这意味着：

- 已有行会被整行覆盖（包括原有换行符）。
- 若 `.env` 中有非 `ZLIBRARY_*` 的其他键，会原样保留。
- 敏感字段不会被脱敏或加密存储。
- **可选字段为 `None` 不会覆盖原值**：由于 `if config.zlibrary_download_dir is not None` 这类判断保护，只提交凭据时不会意外清空目录、并发或线程配置。

**校验与写入顺序**

`save_settings` 内部的执行顺序值得特别注意：

1. 读取现有 `.env` 行。
2. 依次调用 `validate_proxies(...)`（失败即返回 `422 + code=config_error` 结构化错误）、`clamp_concurrency(...)`、`clamp_threads(...)`，**这三个校验都在任何写操作之前完成**。
3. 调用 `update_or_append` 逐项更新 `ZLIBRARY_EMAIL/PASSWORD/REMIX_USERID/REMIX_USERKEY`。
4. 仅对非空值更新 `ZLIBRARY_DOWNLOAD_DIR`、`ZLIBRARY_DOWNLOAD_CONCURRENCY`、`ZLIBRARY_DOWNLOAD_THREADS`、`ZLIBRARY_PROXIES`。
5. `f.writelines(lines)` 原子地覆盖整个 `.env` 文件。
6. 若更新了下载目录，主动调用 `client.set_download_dir(...)`。
7. 若更新了并发或线程，调用 `manager.set_limit(concurrency)` / `manager.set_threads(threads)`。
8. 最终重新 `load_zlibrary_env()` 得到真实落盘值作为响应。

这个顺序意味着：**请求体内的输入形参与校验只要有一个失败，就不会写入 `.env`**——不会出现“部分写入半持久态”。不过第 7 步中的 `set_limit` / `set_threads` 是在 第 5 步文件落盘之后才执行的，正常情况下没问题；如果服务端恰好在 5～7 之间崩溃，文件可能已被写但内存尚未同步，下一次重启会从磁盘恢复一致的状态。

**写入后立即作用于现有客户端与队列**

保存成功后，`save_settings` 会主动操作应用状态上的常驻对象：

- 若 `request.app.state.zlib_client` 存在，调用 `client.set_download_dir(config.zlibrary_download_dir)`，使已经建立的 eAPI/异步客户端立刻切换到新下载目录。
- 若 `request.app.state.download_manager` 存在，调用 `manager.set_limit(concurrency)` 与 `manager.set_threads(threads)`，让正在运行的下载任务继续持原来分配的槽位，但不阻塞新任务的调度上限变更。

需要注意：`concurrency` 与 `threads` 都是 `None` 时这两个调用都不会发生；也就是说**只有显式传入了并发或线程，才会刷新对应的运行时参数**。此外，`proxies` 的变化不会触发客户端重建——因为指纹比对发生在 `get_zlib_client_for_state` 内部，而 `save_settings` 只是更新 `.env`，客户端对象的真正重建要等到下一次使用或登出。

因此修改这两个字段后，前端**无需刷新页面**就能生效。

**成功响应 `200 OK`**

```json
{
  "status": "ok",
  "download_dir": "/tmp/zlib_downloads",
  "download_concurrency": 5,
  "download_threads": 16,
  "proxies": ["http://host:port"]
}
```

新增的 `download_threads`、`download_dir`、`proxies` 三项构成响应的稳定契约，便于前端在保存成功后展示实际采用的值（尤其是当用户输入的线程数被 `clamp_threads` 夹紧时）。

**失败响应形态**

- `422 Unprocessable Entity`：请求体必填字段缺失、`zlibrary_proxies` 中某项不含协议前缀（`validate_proxies` 抛出 `ZlibConfigError`），或 `zlibrary_download_concurrency` / `zlibrary_download_threads` 无法转为数字。
- 写入抛出异常（如 `.env` 被只读或磁盘不可写）时，FastAPI 会转为内部错误响应，前端捕获 catch 分支显示“保存请求失败：...”。
- 校验阶段的 `config_error` 响应体形如 `{"error": {"code": "config_error", "message": "..."}}`，前端会将其拼接为“保存失败：config_error：...”形式展示。

**curl 示例**

```bash
curl -X POST http://127.0.0.1:8000/api/settings \
  -H 'Content-Type: application/json' \
  -d '{
    "zlibrary_email": "you@example.com",
    "zlibrary_password": "your_password",
    "zlibrary_remix_userid": "",
    "zlibrary_remix_userkey": "",
    "zlibrary_download_dir": "/tmp/zlib_downloads",
    "zlibrary_download_concurrency": 5,
    "zlibrary_download_threads": 16
  }'
```

**fetch 示例**

```js
const res = await fetch(`${API_BASE}/api/settings`, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(settingsPayload)
});
// response.ok 且 payload.status === 'ok' 时提示“已保存。并发 X，每本 Y 线程…”
```

**Section sources**
- [web_api.py:265-345](file://web_api.py#L265-L345)
- [env_config.py:24-33](file://env_config.py#L24-L33)
- [env_config.py:58-69](file://env_config.py#L58-L69)
- [SettingsPage.tsx:70-110](file://frontend/src/SettingsPage.tsx#L70-L110)

### 第二组：脚本 Schema 接口

#### GET /api/scripts

**用途**：返回所有可用脚本的元数据 schema，前端据此动态渲染参数表单与 `?` 帮助提示。

**请求**

无参数。

**成功响应 `200 OK`**

响应体为对象数组，每项形如：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 脚本唯一标识，同时作为 WebSocket URL 路径段传参 |
| `name` | string | 人类可读的脚本名称 |
| `description` | string | 脚本功能描述 |
| `params` | array | 参数定义数组 |

每个 `params` 项形如：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `key` | string | 是 | 传给后端的键名，例如 `list_dir`、`search_dir` |
| `label` | string | 是 | 表单标签 |
| `default` | string | 是 | 默认值 |
| `tooltip` | string | 是 | 悬停帮助文案，挂载到 `data-tooltip` |
| `type` | string | 否 | 值为 `"checkbox"` 时渲染复选框；省略时渲染文本输入 |

**典型返回结构**

当前服务端硬编码返回两个脚本：

- `collect_local_ebooks`（本地电子书搜索与整理）：含 `list_dir`、`clipboard_content`、`search_dir`、`skip_index_update`、`output_dir` 五个参数。
- `collect_ebooks_with_booklists`（书单批量下载含 Z-Lib）：含同样五类参数，语义略有差异。

前端会遍历 `script.params`，依据 `type === 'checkbox'` 决定是否渲染复选框，并在 `?` 按钮上把 `tooltip` 赋给 `data-tooltip`。

**curl 示例**

```bash
curl http://127.0.0.1:8000/api/scripts
```

**fetch 示例**

```js
const res = await fetch('http://127.0.0.1:8000/api/scripts');
const data = await res.json();
setScripts(data);
// 同时为每个 script.id 建立 paramValues[id][key] = default 的初始状态
```

**Section sources**
- [web_api.py:347-372](file://web_api.py#L347-L372)
- [ScriptRunner.tsx:1-75](file://frontend/src/ScriptRunner.tsx#L1-L75)

### 第三组：WebSocket 接口

#### WS /api/ws/run/{script_id}

**用途**：以流式方式运行指定脚本，并把执行过程中的标准输出逐行推送回客户端。

**连接建立流程**

1. 客户端打开 `ws://127.0.0.1:8000/api/ws/run/{script_id}`。
2. 服务端 `run_script_websocket` 内先调用 `await websocket.accept()`。
3. 服务端等待第一条 JSON 消息：`await websocket.receive_json()`。
4. 从消息中提取 `params` 对象（`data.get("params", {})`）。
5. 参数预处理：路径型参数里的 `\` 被双写；`skip_index_update` 与 `clipboard_content` 被归一化为布尔标记。
6. 若未启用剪贴板模式且未填写 `list_dir`，服务端立即回推错误文本并关闭连接。
7. 根据 `script_id` 拼装对应的 Python 脚本片段并写入 `temp_run_{script_id}.py`。
8. 通过 `asyncio.create_subprocess_exec` 以当前解释器执行该临时脚本，`stderr` 合并进 `stdout`。
9. 进入循环 `readline()`，逐行 `send_text(line.decode(...))`。
10. 子进程结束后追加 `[进程结束，退出码：N]`，finally 块中删除临时脚本并关闭连接。

**注意事项**

- 当前实现中，`script_id` 作为 WebSocket URL 路径变量充当连接身份标识。文档要求中提到的“client_id 唯一标识”，在当前源码里体现为路径变量命名 `script_id`。同一 `script_id` 若并发建立多条连接，共享同一个文件名，会互相覆盖临时脚本内容——这是潜在竞态风险。
- 当前没有断线重连机制，`onclose` 仅在终端面板追加一句“连接已断开”。
- `error` 异常信息由脚本内部的 `except Exception as e: print(...)` 包装后经 `print` 写出，随后由 `readline()` 循环统一推送，因此异常堆栈与普通日志混在同一管道中，不会走单独的 `error` 事件类型。

**客户端发送消息协议**

```json
{
  "params": {
    "list_dir": "J:\\书单",
    "search_dir": "J:\\",
    "output_dir": "J:\\搜索结果",
    "skip_index_update": "false",
    "clipboard_content": "false"
  }
}
```

前端在 `ws.onopen` 中复制 `paramValues[scriptId]`，并在 `clipboard_content === 'true'` 时额外写入 `clipboard_text` 并删除 `list_dir`。

**服务端回推的数据**

| 类型 | 内容 | 说明 |
| --- | --- | --- |
| 普通日志行 | 脚本 `print(...)` 的内容 | 包括“开始执行: …”这类提示与业务进度 |
| 错误行 | 校验失败时返回的中文错误提示 | 以文本形式回推后立即关闭连接 |
| 完成信号 | `[进程结束，退出码：N]` | 子进程正常退出的终止标志 |
| 异常信息 | `发生异常: ...` | 由脚本 `try/except` 捕获后输出 |

**stdout/stderr 重定向与逐行推送**

前导代码 `preamble` 会把 `sys.stdout` 与 `sys.stderr` 都替换为 UTF-8 解码的包装器；子进程启动时 `stderr=subprocess.STDOUT` 使两者合并。服务端循环 `await process.stdout.readline()` 直到 `line` 为空，每次 `send_text` 一行；最后 `await process.wait()` 保证拿到退出码。

```mermaid
flowchart TD
    Start(["WS 连接建立"]) --> Accept["websocket.accept()"]
    Accept --> Receive["receive_json() 取 params"]
    Receive --> Preprocess["路径转义 + 布尔归一化"]
    Preprocess --> CheckList{"剪贴板模式?"}
    CheckList -->|否| NeedList{"list_dir 有值?"}
    NeedList -->|否| SendErr1["send_text('错误：请填写书单文件目录...')"]
    SendErr1 --> Close1["close()"]
    NeedList -->|是| GenScript["拼装 temp_run_*.py"]
    CheckList -->|是| CheckClip{"clipboard_text 有值?"}
    CheckClip -->|否| SendErr2["send_text('错误：已勾选但未收到剪贴板内容')"]
    SendErr2 --> Close2["close()"]
    CheckClip -->|是| GenScript
    GenScript --> Exec["create_subprocess_exec"]
    Exec --> Loop["readline() 循环"]
    Loop --> HasLine{"读到行?"}
    HasLine -->|是| Push["send_text(日志行)"]
    Push --> Loop
    HasLine -->|否| Wait["wait() 取退出码"]
    Wait --> Final["追加退出码行 + finally 清理临时脚本 + close()"]
```

**图示来源**
- [web_api.py:580-690](file://web_api.py#L580-L690)

**断线重连策略建议**

当前源码没有重试逻辑。生产环境可在 `ws.onclose` 中根据 `reason` 判断是否为网络抖动，并按指数退避间隔重新建立连接；同时应引入真正的 `client_id` 作为连接上下文标识，避免多连接争用同一临时脚本。

**Section sources**
- [web_api.py:580-690](file://web_api.py#L580-L690)
- [ScriptRunner.tsx:110-175](file://frontend/src/ScriptRunner.tsx#L110-L175)

### 第四组：Z-Library 辅助 REST 接口

除设置与脚本之外，`web_api.py` 还提供一组围绕 `ZlibClient`（异步客户端）、`Zlibrary`（旧版同步客户端）以及 `DownloadManager`（异步入队）的 REST 端点。它们共用 CORS 中间件，并通过 `zlib_view` 统一封装成 `{ ok: True/False, error: { code, message, http_status } }` 形式的响应。

#### GET /api/zlib/limits（账户限额）

**用途**：返回当前账户的日下载限额信息，供前端配额进度条渲染。

**请求**

| 查询参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `domain` | string | `None` | 覆盖当前配置的域，传递给 `ZlibClient` 构造函数 |

**成功响应 `200 OK`**

```json
{
  "ok": true,
  "limits": {
    "daily_amount": 3,
    "daily_allowed": 10,
    "daily_remaining": 7,
    "daily_reset": "",
    "source": "eapi"
  }
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `limits.daily_amount` | number | 今日已使用下载次数，即 `downloads_today` 的整数值 |
| `limits.daily_allowed` | number | 今日允许的最大下载次数，即 `downloads_limit` 的整数值 |
| `limits.daily_remaining` | number | `daily_allowed - daily_amount` 的差值 |
| `limits.daily_reset` | string | 重置时间文本，来源于 `user.downloads_reset`，缺失时为 `""` |
| `limits.source` | string | 数据来源，eAPI 返回 `"eapi"`，HTML 回退返回 `"html"` |

**响应形态说明**

该端点通过 `zlib_view` 包裹，因此无论底层调用 `client.get_limits()` 成功还是失败，最终都会落到统一的 `{ ok, error: { code, message, http_status } }` 结构。`get_limits()` 本身的实现是：先请求 eAPI 个人主页 `/eapi/user/profile`，如果解析失败（`KeyError` / `TypeError` / `ValueError` 或任何 `ZlibError`），就回退到下载页面 `/users/downloads` 的 HTML 解析，并通过 `_soup` 查找 `.dstats-info` 与 `.d-count` 节点，取出 `used`、`allowed` 两数后填充同样的字段集合。**注意**：`get_limits()` 并不自行捕获解析失败，而是把 `ParseFailed` 向上传递，因此当下载页也没有配额节点时会最终成为 `internal_error`（500）。

**curl 示例**

```bash
curl "http://127.0.0.1:8000/api/zlib/limits"
curl "http://127.0.0.1:8000/api/zlib/limits?domain=z-library.sk"
```

**fetch 示例（前端配额进度条）**

```js
const res = await fetch('/api/zlib/limits');
const json = await res.json();
if (!json.ok) throw new Error(json.error.message);
return json.limits; // { daily_amount, daily_allowed, daily_remaining, daily_reset, source }
```

**Section sources**
- [web_api.py:217-221](file://web_api.py#L217-L221)
- [zlibrary_async.py:307-328](file://zlibrary_async.py#L307-L328)
- [zlibrary_async_dom.py:332-362](file://zlibrary_async_dom.py#L332-L362)
- [zlibrary_async_const.py:14-20](file://zlibrary_async_const.py#L14-L20)

#### POST /api/zlib/download（异步入队，替代旧的同步下载）

**用途**：立即把一条或一组下载请求加入 `DownloadManager` 队列并返回 id 列表，实际下载在后台异步执行；进度通过 `GET /api/zlib/downloads` 轮询获取。**该接口不再阻塞**，因此移除了原有的固定 50 本上限与专用超时参数。

**请求体**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `link` | string | 二选一 | 单条下载的链接地址；不传时视为 batch 模式 |
| `filename_hint` | string | 否 | 单条下载的文件名提示 |
| `items` | array | 二选一 | 批量入队的条目数组，每项形如 `{ link, filename_hint[, authors][, book_ref] }` |
| `subdir` | string | 否 | 目标子目录，传入后存入下载记录 |
| `domain` | string | 否 | 覆盖当前配置的域 |

**入队行为**

- 当 `items` 为空（或未传）时，服务端会构造 `[{ link: payload.link, filename_hint: payload.filename_hint }]` 作为等价批次。
- 调用 `_download_manager(request)` 取得应用状态上的 `DownloadManager`，并在每次入队前重新读取 `.env` 中的并发数与线程数，依次调用 `manager.set_limit(load_zlibrary_env()["download_concurrency"])` 与 `manager.set_threads(load_zlibrary_env()["download_threads"])`。
- 若入队过程中任何异常（例如解析 link 失败），经由 `zlib_failure(exc)` 返回结构化错误。

`set_threads` 的调用位置位于 `_download_manager` 创建管理器之后、`manager.enqueue(...)` 之前，这意味着**即使队列已在 `lifespan` 中被创建过，每次下载请求也会用最新的 `.env` 线程数刷新运行时的 `threads` 值**。这一点与“线程数只对下一次入队生效”的行为约定是一致的。

**成功响应 `200 OK`**

```json
{
  "ok": true,
  "ids": [1001, 1002],
  "queued": 2,
  "limit": 5
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | bool | 总是 true |
| `ids` | number[] | 本次分配到的记录 id 列表，可用于后续按 id 过滤 |
| `queued` | number | 本次入队条目数，即 `len(ids)` |
| `limit` | number | 当前的下载并发上限，与 `.env` 中 `ZLIBRARY_DOWNLOAD_CONCURRENCY` 一致 |

**失败响应**

- `zlib_failure` 产出的结构化 JSON，`code` 取决于具体异常（例如 `config_error`、`parse_failed` 等），HTTP 状态码取自 `ZLIB_ERROR_STATUS` 或直接使用 500。
- 前端 `queueDownloads` 会在 `payload.ok === false` 时通过 `onResult` 上报 `${error.code ?? 'unknown'}：${error.message ?? '入队失败'}`。

**curl 示例（单条）**

```bash
curl -X POST http://127.0.0.1:8000/api/zlib/download \
  -H 'Content-Type: application/json' \
  -d '{"link":"https://example.com/book/abcdef1234","filename_hint":"书名.pdf","domain":"z-library.sk"}'
```

**curl 示例（批量）**

```bash
curl -X POST http://127.0.0.1:8000/api/zlib/download \
  -H 'Content-Type: application/json' \
  -d '{"items":[{"link":"https://example.com/a"},{"link":"https://example.com/b","filename_hint":"b.epub"}],"domain":"z-library.sk"}'
```

**fetch 示例**

```js
const payload = await queueDownloads(
  [{ link: bookUrl, filename_hint: name.slice(0, 60) }],
  domain
);
// payload.ok ? `已加入下载队列，编号 ${payload.ids.join('、')}` : error 提示
```

**Section sources**
- [web_api.py:535-575](file://web_api.py#L535-L575)
- [zlibrary_download_manager.py:96-120](file://zlibrary_download_manager.py#L96-L120)
- [api.ts:145-150](file://frontend/src/api.ts#L145-L150)

#### GET /api/zlib/downloads（轮询全部下载记录）

**用途**：返回 `DownloadManager` 当前持有的全部记录、运行中的任务数、并发上限与下载目录。前端 `HistoryPage` 通过该接口轮询进度，而不是订阅某条记录的增量。

**请求**

无查询参数。

**成功响应 `200 OK`**

```json
{
  "ok": true,
  "records": [
    {
      "id": 1001,
      "name": "Some Book",
      "link": "https://...",
      "path": "/tmp/zlib_downloads/Some Book.pdf",
      "domain": "z-library.sk",
      "status": "done",
      "bytes_done": 1234567,
      "bytes_total": 1234567,
      "error": "",
      "created_at": "2026-12-05T08:10:00",
      "finished_at": "2026-12-05T08:10:42"
    }
  ],
  "running": 2,
  "limit": 5,
  "download_dir": "/tmp/zlib_downloads"
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | bool | 总是 true |
| `records` | object[] | 底层存储的全部记录；每条记录包含 id/name/link/path/domain/status/bytes_done/bytes_total/error/created_at/finished_at |
| `running` | number | status 属于活跃状态（`active_statuses`）的任务数量 |
| `limit` | number | 当前并发上限 |
| `download_dir` | string | 下载落盘目录 |

**分页行为**：该接口**不支持分页**，一次性返回全部记录。若历史数据量很大，调用方需自行裁剪或只关注 `running > 0` 的场景。

**curl 示例**

```bash
curl http://127.0.0.1:8000/api/zlib/downloads
```

**Section sources**
- [web_api.py:523-526](file://web_api.py#L523-L526)
- [zlibrary_download_manager.py:192-214](file://zlibrary_download_manager.py#L192-L214)
- [api.ts:137-154](file://frontend/src/api.ts#L137-L154)

#### POST /api/zlib/downloads/clear（清理已完成记录）

**用途**：移除已经完成（含失败）的记录，保留仍在运行中的任务。用于批量下载场景下的界面刷新，避免历史记录无限堆积。

**请求**

可选请求体 `scope`：

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `scope` | string | `""` | 填 `completed` 时只清已成功记录，失败记录留待下次重试 |

**成功响应 `200 OK`**

```json
{"ok": true, "removed": 12, "running": 2}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | bool | 总是 true |
| `removed` | number | 被清理掉的记录条数 |
| `running` | number | 清理后仍然存活的任务数 |

**curl 示例**

```bash
curl -X POST http://127.0.0.1:8000/api/zlib/downloads/clear
curl -X POST http://127.0.0.1:8000/api/zlib/downloads/clear -H 'Content-Type: application/json' -d '"completed"'
```

**Section sources**
- [web_api.py:529-533](file://web_api.py#L529-L533)
- [zlibrary_download_manager.py:215-217](file://zlibrary_download_manager.py#L215-L217)
- [api.ts:155-157](file://frontend/src/api.ts#L155-L157)

#### POST /api/zlib/local-downloads（本地下载补全检测）

**用途**：在不发起任何远端请求的前提下，在本机下载目录中判断哪些条目已经按照「标题 (作者)」命名规则落地。前端用它来为批量下载时“已经在本机有了的书”快速打勾，避免重复入队。

**请求体**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `items` | array | 是 | 候选条目数组，每项形如 `{ key: string, title: string, authors: string[] }` |

- `key` 是前端自定义的稳定标识（通常来自书链），命中后会原样回传；若为空则该候选被丢弃。
- `title` 必须非空；`authors` 为空数组时等价于只按标题匹配。
- 服务端在每个候选上用 `book_filename(title, authors)` 生成期望的文件茎（不带扩展名），再以 `root` 参数指向下载目录（缺省时由 `ZlibClient.resolve_download_dir(None)` 解析）扫描全部文件 stem，返回命中的 `key` 列表。**不遵循「标题 (作者)」命名的文件不算已下载**，因此通过其它程序下载的书籍不会误标记。

**成功响应 `200 OK`**

```json
{
  "ok": true,
  "keys": ["K1", "K3"]
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ok` | bool | 总是 true |
| `keys` | string[] | 命中项的 `key` 集合；为空数组表示没有任何条目在本机按命名规则匹配到文件 |

**curl 示例**

```bash
curl -X POST http://127.0.0.1:8000/api/zlib/local-downloads \
  -H 'Content-Type: application/json' \
  -d '{"items":[
    {"key":"K1","title":"植物知道地球的奥秘","authors":["戴维·比尔林"]},
    {"key":"K2","title":"Birding","authors":["Mosco, Rosemary"]},
    {"key":"K3","title":"Birding","authors":[]}
  ]}'
```

**前端接入要点**

`frontend/src/api.ts` 中定义了 `LocalCheckItem` 接口（`key/title/authors`），并通过 `checkLocalDownloads(items)` 统一转发；若响应 `ok !== true` 则降级返回空数组，避免阻断主流程。注意该方法是**同步**的，`local_matches` 只在 `DownloadManager` 上做一次，不会触发任何网络 I/O。

**Section sources**
- [web_api.py:576-579](file://web_api.py#L576-L579)
- [zlibrary_download_manager.py:491-507](file://zlibrary_download_manager.py#L491-L507)
- [api.ts:175-189](file://frontend/src/api.ts#L175-L189)

#### POST /api/zlib/downloads/fix-names（修复已下载文件名为「标题 (作者)」）

**用途**：在记录已经落盘之后，统一把文件名修正为规范格式，并返回详细的分类计数，供前端“修复文件名”按钮直接展示结果。

**请求**

无请求体。

**成功响应 `200 OK`**

```json
{
  "ok": true,
  "checked": 7,
  "renamed": 3,
  "already": 2,
  "failed": 0,
  "skipped": 1,
  "unmatched": 0,
  "ambiguous": 1
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `checked` | number | 本轮纳入检查的记录总数（状态为 `done`/`reused` 且 `name_fixed != 'ok'`） |
| `renamed` | number | 文件已按新名字重命名 |
| `already` | number | 文件名已经是正确形式，只需把 `name_fixed` 置 `ok` 并修正 `path` |
| `failed` | number | 因同名目标已存在、文件系统报错或元信息取不到等原因失败 |
| `skipped` | number | 缺少 `path` 或目标文件不存在，直接跳过不消耗网络请求 |
| `unmatched` | number | 站点书目里没有这本书，无法确定作者 |
| `ambiguous` | number | 站点书目里找到同名但不同作者，未敢擅自改名 |

**判定流程**

1. 只检查状态为 `done`/`reused` 且 `name_fixed` 不等于 `'ok'` 的行；同一行的 `path` 相同的记录被归为一组，每组只处理一次。
2. 没有 `path` 或文件不在本机 → `skipped`。
3. 优先通过记录中 `book_url` 的 `/book/<token>/` 段落向站点请求元信息得到权威 `标题 (作者)`；取不到元信息也不阻塞，回退到 `author_index()`（站点已下载书目索引）按标题匹配作者。
4. 若站点查到多个作者同名冲突 → `ambiguous`。
5. 文件名已是目标名 → `already`。
6. 目标名已存在 → `failed`。
7. 否则 `os.replace` 重命名 → `renamed`。

**幂等性与重试**

已将某组标记为 `ok` 的行不会再进入检查队列（`name_fixed == 'ok'`），因此重复点击不会产生多余的远端请求，也不会重复移动文件。被标记为 `failed` 的行仍然可被下一次点击重试，形成可观察的重试闭环。整个组通过共享的 `_semaphore` 受限于下载并发门限，不会因为候选行数变多而放大接口压力。

**失败形态**

方法内部异常会经由 `zlib_downloads_fix_names` 的 try/except 交给 `zlib_failure`，最终产出 `{ ok: false, error: { code, message, http_status } }` 结构化响应。

**curl 示例**

```bash
curl -X POST http://127.0.0.1:8000/api/zlib/downloads/fix-names
```

**前端交互**

`frontend/src/DownloadsPage.tsx` 中的 `fixNames()` 调用 `api.ts` 暴露的 `fixDownloadNames()`，在 `payload.ok` 分支内对 `renamed/already/failed/skipped/unmatched/ambiguous` 逐一取 `Number(payload[key] ?? 0)` 并拼接为一条自然语言状态；随后调用 `load()` 拉取最新的全量下载快照，刷新列表。按钮文案固定为“修复文件名”，被 `busy` 与之前的操作锁定。

**Section sources**
- [web_api.py:614-622](file://web_api.py#L614-L622)
- [zlibrary_download_manager.py:224-265](file://zlibrary_download_manager.py#L224-L265)
- [zlibrary_download_manager.py:318-382](file://zlibrary_download_manager.py#L318-L382)
- [api.ts:171-173](file://frontend/src/api.ts#L171-L173)
- [DownloadsPage.tsx:152-176](file://frontend/src/DownloadsPage.tsx#L152-L176)

#### GET /api/zlib/history（历史查询，仍保留）

**用途**：分页查询当前账户的下载历史记录。

**入参**

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `page` | int | 1 | 第几页 |
| `date_from` | string | 无 | 起始日期，格式 `YYYY-MM-DD` |
| `date_to` | string | 无 | 截止日期，格式 `YYYY-MM-DD` |
| `domain` | string | 无 | 覆盖当前配置的域 |

`date_from`/`date_to` 由本地 `parse()` 辅助函数经 `datetime.date.fromisoformat` 转换；空值直接返回 `None`，不影响分页。当传入值不符合 ISO 日期格式时会抛出 `ZlibConfigError`，最终经由 `zlib_view` 外层 `try/except` 转为结构化 JSON 响应，HTTP 状态码为 **400**。

**成功响应 `200 OK`**

```json
{
  "ok": true,
  "page": 1,
  "results": [],
  "domain": "z-library.cc",
  "last_status": 200
}
```

**非法日期的响应示例（`400 Bad Request`）**

```json
{
  "ok": false,
  "error": {
    "code": "config_error",
    "message": "date_from 应为 YYYY-MM-DD 格式，收到: abc-def",
    "http_status": 400
  }
}
```

该响应表明服务端已识别“参数格式非法”这一类错误，而不是向上层暴露裸堆栈 HTML 错误页面。浏览器侧可以检查 `error.http_status` 为 400 来区分参数错误与服务端内部错误。

**curl 示例**

```bash
curl "http://127.0.0.1:8000/api/zlib/history?page=1&date_from=2025-01-01&date_to=2025-03-31"
```

**前端交互要点（HistoryPage.tsx）**

- 初次刷新（`refresh`）只取 `page=1`，同时并行调用 `/api/zlib/limits` 获取配额，完成后重置 `page` 与 `exhausted`。
- 页面底部的“加载下一页”按钮调用 `loadMore()`，依次递增 `page` 并把新结果追加到已有 rows 之后；当某次返回少于 `PAGE_SIZE`（50）时置 `exhausted = true`，隐藏该按钮。
- `titleFilter` 只作用于**已加载**的行（`useMemo` 过滤可见数组），切换站点时用 `stale` flag 提示用户重新刷新。
- 单条行的“下载”按钮调用 `queueDownloads([{ link, filename_hint }])`，返回成功时显示“已加入下载队列，编号 xxx”失败时显示 `${error.code}：...`。

**Section sources**
- [web_api.py:347-382](file://web_api.py#L347-L382)
- [web_api.py:142-162](file://web_api.py#L142-L162)
- [HistoryPage.tsx:1-247](file://frontend/src/HistoryPage.tsx#L1-L247)

#### GET /api/zlib/fulltext

**用途**：对已下载条目做全文检索，支持词模式与短语模式两种查询形态。

**入参**

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `q` | string | `""` | 关键词 |
| `phrase` | bool | `False` | 开启短语模式 |
| `words` | bool | `False` | 开启词模式 |
| `exact` | bool | `False` | 精确匹配 |
| `count` | int | 10 | 返回条数上限 |
| `extensions` | string | 无 | 扩展名逗号分隔 |
| `langs` | string | 无 | 语言逗号分隔 |
| `year_from` | int | 无 | 起始年份 |
| `year_to` | int | 无 | 结束年份 |
| `domain` | string | 无 | 覆盖当前配置的域 |

参数经 `_csv` 拆分后转发给 `client.full_text_search`，返回值同样为 `to_dict()` 产物。注意：`phrase` 与 `words` 同时为真时，具体取舍取决于底层客户端实现，建议在客户端侧互斥二者。

**curl 示例**

```bash
curl "http://127.0.0.1:8000/api/zlib/fulltext?q=Python&phrase=true&count=5"
```

**Section sources**
- [web_api.py:384-409](file://web_api.py#L384-L409)

#### GET /api/zlib/book

**用途**：按 book_id 查询书籍详情。

**入参**

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `book_id` | string | `""` | 要查询的书籍标识 |
| `domain` | string | 无 | 覆盖当前配置的域 |

**成功响应 `200 OK`**

```json
{
  "ok": true,
  "book": { "...书籍详情..." },
  "domain": "z-library.cc",
  "last_status": 200
}
```

**curl 示例**

```bash
curl "http://127.0.0.1:8000/api/zlib/book?book_id=123456"
```

**Section sources**
- [web_api.py:411-418](file://web_api.py#L411-L418)

#### POST /api/zlib/logout

**用途**：主动登出当前会话并释放长期驻留的 `ZlibClient`，便于后续切换凭据或域时能重建连接。

**请求**

无请求体。

**成功响应 `200 OK`**

```json
{ "ok": true, "logged_in": false }
```

`logged_in` 反映登出之后 `client.logged_in` 的真实值：若尚未存在客户端对象（从未登录过），也安全地降级为 `False`，不会抛 `AttributeError`。

**curl 示例**

```bash
curl -X POST http://127.0.0.1:8000/api/zlib/logout
```

**Section sources**
- [web_api.py:420-427](file://web_api.py#L420-L427)

### 第五组：Z-Library 下载目录查询

#### GET /api/zlib/download/directory

**用途**：返回解析后的下载目录路径、是否已配置、以及目录下前 200 个文件的名称与字节大小，方便前端展示已下载的清单。

**成功响应 `200 OK`**

```json
{
  "ok": true,
  "directory": "/tmp/zlib_downloads",
  "configured": true,
  "files": [
    {"name": "Some Book.pdf", "bytes": 1234567}
  ]
}
```

**Section sources**
- [web_api.py:690-706](file://web_api.py#L690-L706)

### eAPI 兼容路由

为适配旧版测试面板，项目在 `/api/zlib/eapi` 下暴露了两个兼容端点，它们**不经过 `ZlibClient` 的新建流程**，而是直接使用基于 `Zlibrary` 同步实现的 `get_eapi_client` 获取会话。

#### GET /api/zlib/eapi

**用途**：返回白名单与每个端点可接受的查询参数名，供前端面板动态生成按钮。

**成功响应 `200 OK`**

```json
{
  "ok": true,
  "endpoints": {
    "profile": [],
    "downloads_left": [],
    "most_popular": ["switch_language"],
    "recently": [],
    "recommended": [],
    "downloaded": ["order", "page", "limit"],
    "saved": ["order", "page", "limit"],
    "info": ["switch_language"],
    "extensions": [],
    "domains": [],
    "languages": [],
    "plans": ["switch_language"],
    "donations": [],
    "search": ["message", "yearFrom", "yearTo", "languages", "extensions", "order", "page", "limit"],
    "book_info": ["bookid", "hashid", "switch_language"],
    "book_formats": ["bookid", "hashid"],
    "similar": ["bookid", "hashid"]
  }
}
```

键名即 eAPI 方法名，值为允许的 query parameter 名列表。任何不在 `EAPI_READ_ONLY` 字典中的 endpoint 都不允许被访问。

**Section sources**
- [web_api.py:55-90](file://web_api.py#L55-L90)
- [web_api.py:429-431](file://web_api.py#L429-L431)

#### GET /api/zlib/eapi/{endpoint}

**用途**：以只读方式转发一个已知 eAPI 方法调用到已登录的旧版客户端，并对结果做敏感字段脱敏。

**访问控制**

- 请求的 `endpoint` 必须在 `EAPI_READ_ONLY` 字典中，否则返回 **400** 结构化错误：

```json
{
  "ok": false,
  "error": {
    "code": "config_error",
    "message": "未知的只读接口: xxx",
    "http_status": 400
  }
}
```

- 不允许的方法名（例如 `save`、`delete`、`send-to`、`registration`、`banner`）有意不包含在字典中，从而只能调用“只读”语义的方法。
- 未知 endpoint 也会返回同样的 400。

**参数传递**

URL Query 中的每一个名字都会出现在 `allowed` 列表中才被视为合法参数；空值或 `None` 会被跳过，不参与构造关键字参数。`INT_QUERY_PARAMS` 定义的参数（`page`、`limit`、`yearFrom`、`yearTo`、`count`）会强制转成 `int`，其余保持原始字符串。这保证了 `page` 之类的数值不会被当作字符串传给底层方法。

**请求体中的凭据处理**

由于请求可能通过浏览器直接发起，后端通过 `redact_secrets` 递归遍历返回值：凡 key 等于 `remix_userkey` 或 `password` 的值都会被替换为 `***`。嵌套 dict 与 list 也会被递归处理，确保凭据不会泄漏到浏览器控制台。

**异常与超时**

`/api/zlib/eapi/{endpoint}` 的 `call()` 通过 `asyncio.wait_for(call(), timeout=ZLIB_TIMEOUT_SECONDS)` 兜底；超时直接返回 `code=timeout`、`http_status=504`。`WafBlocked` 与 `ZlibError` 走 `zlib_failure`；其它异常同样经由 `zlib_failure` 转为结构化 JSON，而不会把裸 500 HTML 页面回给浏览器。

**curl 示例**

```bash
curl "http://127.0.0.1:8000/api/zlib/eapi/profile"
curl "http://127.0.0.1:8000/api/zlib/eapi/search?message=Python&yearFrom=2020&count=5"
```

**Section sources**
- [web_api.py:79-90](file://web_api.py#L79-L90)
- [web_api.py:433-498](file://web_api.py#L433-L498)
- [web_api.py:500-498](file://web_api.py#L500-L498)

### 接口详细错误的通用语义小结

`web_api.py` 中涉及网络调用的视图都被 `zlib_view` 用统一的 try/except 包裹：无论 `ZlibClient.search`、`download_history`、`full_text_search`、`get_by_id`，还是 eAPI 的 `call()`，一旦抛出**任何未被显式捕获的异常**，都会落到 `zlib_failure(exc)`，返回带 `code: "internal_error"` 的结构化 JSON，从而避免浏览器收到原始 500 页面。

与之配套的 `/api/zlib/history` 的 `parse()` 在 `ValueError` 发生时主动抛出 `ZlibConfigError`，让“日期格式非法”这一类错误走到更友好的 `config_error: 400` 分支。也就是说：

- `date_from`/`date_to` 非空且不满足 `YYYY-MM-DD` 时，返回 `400` + `code=config_error`。
- eAPI 路由中未预期的异常同样被 `zlib_failure` 收敛为 `500 internal_error`。
- 调用方不应依赖 500 上的 HTML 内容，而应按 `ok` 与 `error.code` 判断失败原因。

**Section sources**
- [web_api.py:142-162](file://web_api.py#L142-L162)
- [web_api.py:384-409](file://web_api.py#L384-L409)
- [web_api.py:433-498](file://web_api.py#L433-L498)

### 接口详细错误的映射汇总

下表汇总 Z-Library 系列接口可能产出的 `code` 及对应 HTTP 状态码。新增的 `waf_blocked` 用于表征 DiamWall/WAF 拦截场景。

| code | http_status | 触发条件 | 典型位置 |
| --- | --- | --- | --- |
| `login_failed` | 401 | 账号登录失败 | `ZlibClient.login_from_env()` |
| `waf_blocked` | 502 | 远端响应无法解析为 JSON（通常是 DiamWall 拦截页） | `Zlibrary._json_payload` 抛出 `WafBlocked`，由 `zlib_failure` 拦截 |
| `no_profile` | 409 | 会话有效但没有个人资料 | `NoProfileError` |
| `parse_failed` | 502 | 解析远端返回失败 | `ParseFailed` |
| `config_error` | 400 | 参数格式非法（如日期不是 `YYYY-MM-DD`）、未知 eAPI endpoint、代理项不含协议前缀 | `ZlibConfigError`、`eapi` 路由 400、`validate_proxies` |
| `timeout` | 504 | 超过 `ZLIB_TIMEOUT_SECONDS`（90s）未完成 | `zlib_call` 的 `asyncio.TimeoutError` |
| 自定义 `ZlibError.code` | 查 `ZLIB_ERROR_STATUS` | 其它已分类错误 | 各 handler |
| `internal_error` | 500 | 未被识别的普通异常 | `zlib_failure` 默认分支 |

`waf_blocked` 的关键特征：它的 `http_status` 是**透传**底层异常的 `status`（默认为 502），而不是硬编码值；调用方应当优先检查 `error.http_status` 以便在 UI 上区分“真实的服务端 5xx”与“只是 401 登录过期”。

**Section sources**
- [web_api.py:28-38](file://web_api.py#L28-L38)
- [web_api.py:100-141](file://web_api.py#L100-L141)
- [env_config.py:58-69](file://env_config.py#L58-L69)
- [Zlibrary.py:1-1](file://Zlibrary.py#L1-L1)

## 依赖关系分析

```mermaid
graph LR
    App_tsx["App.tsx"] --> SettingsPage_tsx["SettingsPage.tsx"]
    App_tsx --> ScriptRunner_tsx["ScriptRunner.tsx"]
    App_tsx --> DownloadsPage_tsx["DownloadsPage.tsx"]
    SettingsPage_tsx --> SettingsREST["GET/POST /api/settings"]
    ScriptRunner_tsx --> ScriptsREST["GET /api/scripts"]
    ScriptRunner_tsx --> WSRun["WS /api/ws/run/{id}"]
    DownloadsPage_tsx --> DLFixNames["POST /api/zlib/downloads/fix-names"]
    DownloadsPage_tsx --> DLClear["POST /api/zlib/downloads/clear"]
    DownloadsPage_tsx --> DLPoll["GET /api/zlib/downloads"]
    HistoryPage_tsx --> HistoryREST["GET /api/zlib/history?page=*"]
    HistoryPage_tsx --> LimitsREST["GET /api/zlib/limits"]
    HistoryPage_tsx --> DLQueue["POST /api/zlib/download"]
    Api_ts["api.ts"] --> LocalDown["POST /api/zlib/local-downloads"]
    LimitsREST --> AsyncClient["ZlibClient.get_limits()"]
    DLQueue --> DownloadMgr["DownloadManager.enqueue()"]
    DLPoll --> DownloadMgr
    DLClear --> DownloadMgr
    DLFixNames --> DownloadMgr
    LocalDown --> DownloadMgr
    DownloadMgr --> Snapshot["snapshot(): running/limit/records"]
    DownloadMgr --> Matches["local_matches(): keys"]
    DownloadMgr --> FixNames["fix_names(): checked/renamed/already/failed/skipped/unmatched/ambiguous"]
    SettingsREST --> EnvMod["env_config.load_zlibrary_env()"]
    SettingsREST --> Clamp["clamp_concurrency()/clamp_threads()"]
    WSRun --> TempScript["temp_run_*.py"]
    TempScript --> CollectLocal["collect_local_ebooks.py"]
    TempScript --> CollectBooklists["collect_ebooks_with_booklists.py"]
    AsyncClient --> EAPI["/eapi/user/profile"]
    AsyncClient --> DOMFB["/users/downloads HTML"]
```

**图示来源**
- [App.tsx:1-19](file://frontend/src/App.tsx#L1-L19)
- [SettingsPage.tsx:1-176](file://frontend/src/SettingsPage.tsx#L1-L176)
- [ScriptRunner.tsx:1-200](file://frontend/src/ScriptRunner.tsx#L1-L200)
- [DownloadsPage.tsx:1-264](file://frontend/src/DownloadsPage.tsx#L1-L264)
- [HistoryPage.tsx:1-247](file://frontend/src/HistoryPage.tsx#L1-L247)
- [api.ts:1-223](file://frontend/src/api.ts#L1-L223)
- [web_api.py:1-907](file://web_api.py#L1-L907)
- [zlibrary_async.py:307-328](file://zlibrary_async.py#L307-L328)
- [zlibrary_async_dom.py:332-362](file://zlibrary_async_dom.py#L332-L362)
- [zlibrary_download_manager.py:1-566](file://zlibrary_download_manager.py#L1-L566)

对外部依赖方面：

- 后端依赖 `fastapi`、`pydantic`、`uvicorn`（经由 `web_server.py`）、`webbrowser`。
- 前端依赖 `react` 与 `react-dom`；开发时新增 `@vitejs/plugin-react`、`eslint` 及 TS/TS-ESLint 生态包。
- 脚本运行时依赖 `pathlib`、`sys`、`asyncio` 等标准库，以及各业务脚本自身的第三方库（`requests`、`pyperclip`、`lxml`、`ebooklib`、`docx2txt`、`send2trash`、`pywin32` 等，见 README 的安装说明）。

**Section sources**
- [package.json:1-30](file://frontend/package.json#L1-L30)
- [web_server.py:1-13](file://web_server.py#L1-L13)

## 性能考虑

- **索引扫描成本**：`collect_local_ebooks` 首次运行时会扫描整个搜索目录并建立 SQLite 索引，耗时随目录规模线性增长。开启 `skip_index_update` 可跳过这一开销。
- **WebSocket 背压**：服务端每读取一行就立即 `send_text`，在高吞吐脚本场景下可能引发阻塞。可通过缓冲合并推送降低消息频率。
- **临时脚本竞争**：同一 `script_id` 的多条 WebSocket 连接会并行写入并执行同一 `temp_run_{script_id}.py`，存在覆盖风险，应在高并发场景改为按连接生成独立文件。
- **静态文件体积**：`vite build` 产物通过 `StaticFiles` 按需 serving，建议在生产环境搭配 Nginx 反向代理以获得更好的 I/O 表现。
- **eAPI 连接生命周期**：旧版 `Zlibrary` 实例通过指纹变更感知凭据变化，但跨请求间始终驻留于 `app.state`，长时间运行的进程中需注意 `proxies` 等变化需重启才会真正重建连接。
- **超时边界**：所有 Z-Library 调用受 `ZLIB_TIMEOUT_SECONDS`（90s）限制，超出部分一律返回 504，适合在上层做重试或降级提示。
- **请求校验提前失败**：`/api/zlib/history` 的日期解析发生在调用远端之前，能够尽早返回 400，避免浪费一次完整的远程交互。
- **下载队列无总量上限**：`POST /api/zlib/download` 不对 `items` 长度做硬性截断，`limit` 只控制并发槽位。大量入队会使进程内存持续增长（`records` 一直留在数据库中），需要配合 `POST /api/zlib/downloads/clear` 定期清理。
- **`snapshot()` 的全量扫描**：`GET /api/zlib/downloads` 每次都会汇总全部记录并计算 `running`，若历史数据量极大，应考虑前端仅关注近 N 条或使用 `clear` 瘦身。
- **`GET /api/zlib/limits` 的 eAPI 优先 + HTML 回退**：每次调用都会至少发起一次 HTTP 请求（eAPI 个人主页），失败时再发一次下载页 HTML 请求。前端应缓存最近一次结果（例如 60 秒），不要在每次轮询下载进度时重复调用。
- **`Get_limits` 的 HTML 回退可能抛 `ParseFailed`**：当下载页也不存在 `.dstats-info` 节点时，`parse_limits_html` 会抛出 `ParseFailed`，最终在 `zlib_view` 外层的 `except ZlibError` 中被转化为 `internal_error`（500）。前端不应把 500 视为“配额耗尽”，而应视为远端结构发生了变化。
- **`clamp_threads` 与 `set_threads` 的重复调用**：`save_settings` 中先对输入值做一次 `clamp_threads`，之后又通过 `load_zlibrary_env()` 第二次读取；两者各自独立调用 `clamp_threads`，因此即使前者抛出异常，也不会污染磁盘。`save_settings` 中 `set_threads` 与 `set_limit` 是两条独立的 `if` 分支，只有显式传入对应字段时才刷新运行时状态。
- **`download_threads` 的生效时机**：线程数只对“下一次入队”生效，已经在 `DownloadManager` 内部排队或运行中的任务不受影响；这一点体现在 `_download_manager` 与 `zlib_download` 两处都会在 enqueue 前重新 `set_threads(load_zlibrary_env()[...])`。
- **`local_matches` 是纯同步文件扫描**：`POST /api/zlib/local-downloads` 不调用任何远端接口，只做 `book_filename` 与 `local_stems()` 的集合求交，适合放在批量入队前的去重路径中。若下载目录非常庞大，`rglob('*')` 仍会遍历子树，需要留意 IO 成本。
- **`fix_names` 的元信息查询受并发门限约束**：虽然整体使用 `asyncio.gather` 并发调度 `_fix_group`，但每个 `_fix_group` 都必须先 `acquire(self._semaphore)`，因此对站点元信息的实际并发上限就是下载并发数，候选行增多不会放大接口压力；并且 `_index()` 会把站点已下载书目索引缓存在实例属性 `_author_index_task` 上，同一次 `fix_names` 调用内只拉取一次。
- **`fix_names` 的已确认行会跳过**：`checked` 只统计 `status` 为 `done`/`reused` 且 `name_fixed != 'ok'` 的记录，因此重复点击不会重复请求站点，也不会重复重命名。被 `failed`/`unmatched`/`ambiguous` 标记的行仍可重试。

本节给出的是通用指导，不绑定具体源码实现细节。

## 故障排查指南

### 常见错误与定位方式

| 现象 | 可能原因 | 排查步骤 |
| --- | --- | --- |
| 保存设置后报 422 | `EnvConfigModel` 字段缺失或类型不对 | 检查请求体 JSON 是否含全部六键；留意并发/线程不能传 `null` 或非整数 |
| 代理配置报 `config_error` | `zlibrary_proxies` 中存在不含 `://` 的条目 | 检查每一项是否带 `http://`/`socks5://` 前缀；空字符串会被忽略 |
| 保存后页面无提示 | CORS 拦截或端口不一致 | 确认页面来源与 `API_BASE` 一致；后端已允许 `*` origin |
| WebSocket 连接后立即断开 | 参数校验失败（缺 `list_dir` 或未收到剪贴板内容） | 查看终端面板首行错误文本；确认剪贴板权限 |
| 终端日志只有“开始执行” | 子进程崩溃且未 `print` 任何内容 | 临时把 `temp_run_*.py` 留在磁盘手动 `python xxx` 复现 |
| 退出码非 0 | 脚本内抛异常或外部工具失败 | 阅读日志中的 `发生异常:` 行，定位具体函数 |
| 配额不足（Z-Library） | 普通账号每日下载限 10 本 | 升级 VIP 账号或改用本地检索结果 |
| 网络超时 | 远端接口或磁盘慢 | 增大脚本内 `timeout`（若有），或切换到更可靠的节点 |
| 返回 `waf_blocked: 502` | 远端返回非 JSON 响应（常见于 DiamWall 拦截页） | 检查域名/DNS 解析与当前 DNS 是否被拦截，或暂时切换到可用域 |
| eAPI 端点返回 400 | endpoint 不在 `EAPI_READ_ONLY` 白名单或拼写错误 | 先用 `GET /api/zlib/eapi` 核对允许的方法名与入参名 |
| 结果中密码/用户密钥被替换成 `***` | `redact_secrets` 已对 `remix_userkey`、`password` 脱敏 | 属预期安全行为，如需诊断请查服务端日志而非浏览器 |
| `/api/zlib/history` 返回 400 | `date_from`/`date_to` 不是 `YYYY-MM-DD` | 参照 400 响应中的 `error.message` 修正日期；不要期望 500 裸堆栈 |
| 入队后看不到下载记录 | 轮询未到或队列刚创建 | 轮询 `GET /api/zlib/downloads`，确认 `running` 和 `records.length` 非零 |
| 多次修改下载目录无效 | 客户端未在 `lifespan` 中重建 | 已支持 `save_settings` 内 `client.set_download_dir(...)` 即时生效；未启动的应用需重启 |
| 队列不断增大 | 未调用 clear | 定时或手动调 `POST /api/zlib/downloads/clear` |
| `/api/zlib/limits` 返回 500 且 `code=internal_error` | 远端下载页 HTML 结构变化，`.dstats-info` 节点缺失 | 抓包看 `/users/downloads` 原始 HTML；该错误由 `parse_limits_html` 抛出的 `ParseFailed` 经 `zlib_view` 转化而来 |
| `/api/zlib/limits` 的 `daily_remaining` 与实际行为不一致 | 结果被 eAPI 之外的下游缓存 | 前端应将配额结果缓存一段时间，避免每次下拉下载都发两次网络请求 |
| 线程数变更后下载未见效果 | 线程数只对下次入队生效 | 重新发起入队请求；或通过 `GET /api/zlib/downloads` 验证 `limit` 变化 |
| `POST /api/zlib/local-downloads` 的 `keys` 为空 | 文件未按「标题 (作者)」命名 | 检查文件名是否符合 `book_filename(title, authors)` 输出；空 `authors` 时仅按标题匹配 |
| `POST /api/zlib/downloads/fix-names` 返回大量 `skipped` | 记录缺少 `path` 或文件已不在本机 | 检查入队时是否保留了 `path` 与 `book_ref`，以及下载目录是否正确 |
| `fix-names` 某行 `failed` 且 `目标文件名已存在` | 同名目标被其它文件或另一条记录创建 | 检查是否有两份记录指向同一文件名 |
| `fix-names` 某行 `unmatched` | 站点书目里没有这本书 | 核对 `book_url` 是否可被解析为 token 并返回 `name` |
| `fix-names` 某行 `ambiguous` | 站点书目里同名但不同作者 | 属预期保护行为，需人工确认后重跑 |
| `fix-names` 重复点击 `already` 增加 | 上一轮没有把行 `name_fixed` 置 `ok` | 核对 `_mark_rows` 在 `already` 分支是否带 `name=path` 写入 |

**调试技巧**

- **浏览器 Network 面板**：观察 `GET /api/settings`、`GET /api/scripts`、`GET /api/zlib/limits`、`GET /api/zlib/downloads` 等的实际响应体，确认字段映射是否符合预期；对于非法日期，重点看 `error.http_status` 是否为 400。
- **WebSocket 面板**：按帧查看 `send` 的 `params` 与收到的每条日志行。
- **TerminalLogs 滚动**：前端在 `terminalOpen` 和日志变更时自动把滚动条置底，便于实时跟踪。
- **服务端 stdout 输出**：Windows 下命令行直接运行 `python web_server.py`，能看到 uvicorn 启动日志与子进程的 `print` 输出。
- **WAF 场景**：如果返回 `code: "waf_blocked"` 且 `http_status` 为 502，优先检查浏览器是否能直接访问目标域（可能是 DNS 污染或反爬拦截），再尝试更换 `domain`。
- **配额排障**：先用合法的 session 调一次 `/api/zlib/limits`，确认返回的 `daily_amount` / `daily_allowed` / `daily_remaining` / `daily_reset` / `source` 五个字段都存在，再把 `domain` 参数加上对比差异。
- **本地下载补全**：`POST /api/zlib/local-downloads` 可直接用 curl 验证书名规则，观察返回 `keys` 是否包含预期编号；同时确认下载目录是否已通过 `GET /api/zlib/download/directory` 正确解析。
- **文件名修复**：先 `curl` 调一次 `/api/zlib/downloads/fix-names`，对照返回的 `checked/renamed/already/failed/skipped/unmatched/ambiguous` 七个计数字段，再结合 `GET /api/zlib/downloads` 看记录 `name` 与 `path` 是否变化；反复调用应使 `checked` 降到 0（已全部确认），`already` 累计上升。

**Section sources**
- [SettingsPage.tsx:70-110](file://frontend/src/SettingsPage.tsx#L70-L110)
- [ScriptRunner.tsx:110-175](file://frontend/src/ScriptRunner.tsx#L110-L175)
- [DownloadsPage.tsx:152-176](file://frontend/src/DownloadsPage.tsx#L152-L176)
- [web_api.py:100-162](file://web_api.py#L100-L162)
- [web_api.py:217-221](file://web_api.py#L217-L221)
- [web_api.py:384-409](file://web_api.py#L384-L409)
- [web_api.py:433-498](file://web_api.py#L433-L498)
- [web_api.py:576-579](file://web_api.py#L576-L579)
- [web_api.py:614-622](file://web_api.py#L614-L622)
- [env_config.py:58-69](file://env_config.py#L58-L69)
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [zlibrary_async_dom.py:332-362](file://zlibrary_async_dom.py#L332-L362)
- [HistoryPage.tsx:1-247](file://frontend/src/HistoryPage.tsx#L1-L247)

## 结论

本项目的 Web API 以极简的后端承担了几件事：暴露配置读写（新增下载目录、并发数、每本线程数与代理字段）与脚本 schema 的 REST 接口、提供一个能动态拼装并执行任意 Python 脚本的 WebSocket 通道、提供一组基于 `ZlibClient` 与 `Zlibrary` 的 Z-Library 辅助接口（下载历史、全文检索、书籍详情、登出）、一个独立的账户日下载限额查询端点、托管前端静态资源，并通过 `DownloadManager` 实现了对下载任务的异步入队与进度快照轮询。

最近的一次改造是把同步下载端点改为立即返回 id 列表、并提供 `GET /api/zlib/downloads`（全量记录 + `running`/`limit`）与 `POST /api/zlib/downloads/clear` 三个配套接口；同时 `POST /api/settings` 新增了 `zlibrary_download_threads` 与 `zlibrary_proxies` 字段，`EnvConfigModel` 相应扩充，请求校验先在写入前完成（`clamp_threads`/`clamp_concurrency`/`validate_proxies`），写完后才通过 `manager.set_limit` 与 `manager.set_threads` 同步应用运行时参数；响应体也一并增加 `download_threads`、`download_dir`、`proxies`。前端侧 `SettingsPage.tsx` 承担了全部设置项的表单：并发限制在 1–10、线程数限制在 1–32，保存成功后回拉最新配置并展示实际采用的值，代理项为空串时表示直连。`_download_manager` 与 `zlib_download` 在每次入队前都会重新读取 `.env` 中的并发与线程值并调用 `set_threads`，保证“线程数只对下一次入队生效”的一致性。`GET /api/zlib/limits` 通过 `ZlibClient.get_limits()` 先走 eAPI 个人主页再回退到下载页 HTML 解析，返回 `{ limits: { daily_amount, daily_allowed, daily_remaining, daily_reset, source } }`，专为前端配额进度条设计；历史接口 `GET /api/zlib/history`（分页 + `date_from`/`date_to`）保持不变。

本次还补齐了下载流程的两条补充接口：`POST /api/zlib/local-downloads` 接收 `{ items: [{ key, title, authors[] }] }`，在服务端以 `DownloadManager.local_matches` 同步枚举下载目录下的文件茎，只返回符合「标题 (作者)」命名规则的 `key` 数组，不发起任何远端请求，便于前端在批量入队前快速去重；`POST /api/zlib/downloads/fix-names` 则将原本简单的计数升级为含 `checked/renamed/already/failed/skipped/unmatched/ambiguous` 七个字段的汇总响应，并由 `DownloadManager.fix_names` 基于站点元信息与作者索引完成重命名、冲突保护与 `name_fixed` 状态标注，前端 `DownloadsPage` 通过 `fixDownloadNames()` 展示一条包含这七个计数的状态行。

二次开发时建议延续 `zlib_view` 的统一 try/except 风格，让 HTTP 状态码、`code` 与 `http_status` 保持契约一致。此外，`script_id` 作为连接标识时仍存在并发覆盖风险，异常未区分为结构化事件类型，且 WebSocket 缺少断线重连；下载队列没有总量上限，全量 snapshot 也可能成为大事务瓶颈，需要按需裁剪；`local_matches` 虽无网络开销但仍会递归扫描目录，大批量下载目录场景下仍需留意 IO 成本；`fix_names` 的元信息查询由共享 semaphore 封顶，`author_index` 结果在单次调用内缓存，整体压力可控但仍有优化空间。

[本节为总结性内容，不分析具体源码文件]

## 附录：前端集成清单

### App.tsx 状态管理

`App.tsx` 本身只负责布局：渲染 header 与 `SettingsPage`、`ScriptRunner`、`DownloadsPage` 等子组件。真正的全局状态各自存在于组件内部：

- `settings` / `config`、`directory`、`concurrency`、`threads`、`proxies`、`status`、`busy`：`SettingsPage` 内的 Z-Library 凭据与下载参数对象。
- `scripts`、`paramValues`、`clipboardTexts`、`TerminalLogs`：`ScriptRunner` 内的脚本 schema、参数取值缓存、剪贴板内容缓存与终端日志。
- `activeScript`：当前选择执行的脚本标识，来源于所选卡片，用于拼接 WebSocket 地址。
- `records`、`running`、`limit`、`directory`、`status`、`busy`：`DownloadsPage` 内的下载快照、轮询开关与操作反馈。

**Section sources**
- [App.tsx:1-19](file://frontend/src/App.tsx#L1-L19)
- [ScriptRunner.tsx:18-30](file://frontend/src/ScriptRunner.tsx#L18-L30)
- [SettingsPage.tsx:20-52](file://frontend/src/SettingsPage.tsx#L20-L52)
- [DownloadsPage.tsx:20-42](file://frontend/src/DownloadsPage.tsx#L20-L42)

### SettingsPage 双向绑定与保存流程

`SettingsPage` 在 `useEffect` 中 `fetch(\`${API_BASE}/api/settings`)`，并把响应的 `email/password/remix_userid/remix_userkey/domain/proxies/download_dir/download_concurrency/download_threads` 映射到本地 state。保存时 `POST` 相同 JSON，并在 `response.ok && payload.status === 'ok'` 分支里提示“已保存。并发 X，每本 Y 线程；目录…；代理…”，随后调用 `await load()` 重新拉取真实落盘值。`number` 与 `threadNumber` 在前端侧先做 `Number.isFinite` 与范围检查（并发 1–10、线程 1–32），再用 `Math.trunc` 取整后发出。

表单输入通过 `onChange` 就地更新 state，构成双向绑定；`password` 输入框使用 `type="password"` 以隐藏明文。状态反馈通过 `setStatus(message)` 呈现，保存请求过程中把按钮置 `disabled={busy}`。

**Section sources**
- [SettingsPage.tsx:20-176](file://frontend/src/SettingsPage.tsx#L20-L176)

### ScriptRunner 参数表单动态生成与 ? 帮助弹窗

`ScriptRunner` 读取 `GET /api/scripts` 的结果，逐项渲染卡片：标题为 `name`，副标题为 `description`，参数区根据 `params` 数组动态生成。`type === 'checkbox'` 渲染复选框，否则渲染文本输入；输入框 `placeholder` 显示 `默认值: ${p.default}`。帮助按钮通过 `?` 图标与 `data-tooltip={p.tooltip}` 呈现说明文案。

**Section sources**
- [ScriptRunner.tsx:75-160](file://frontend/src/ScriptRunner.tsx#L75-L160)

### ScriptRunner 实时日志渲染

执行时先清空并打开终端面板，然后 `new WebSocket(`${WS_BASE}/api/ws/run/${scriptId}`)`，在 `onmessage` 中把 `event.data` 追加到 `TerminalLogs`；在 `onclose` 中追加断开提示；在 `onopen` 内构建 `params` 对象并发送。由于日志追加后触发重渲染，配合 `useEffect` 监听 `TerminalLogs` 把滚动条滚到底部。

**Section sources**
- [ScriptRunner.tsx:110-175](file://frontend/src/ScriptRunner.tsx#L110-L175)

### DownloadsPage 的“修复文件名”与下载列表刷新

`DownloadsPage` 通过 `api.ts` 暴露的 `fetchDownloads` / `clearDownloads` / `retryDownloads` / `stopDownloads` / `fixDownloadNames` 调用全部下载相关接口。其中：

- `clear(scope?)` 根据 `scope === 'completed'` 决定是否传 `{ scope }`，并提示“已清除 N 条记录……；本地文件不受影响”。
- `fixNames()` 调用 `fixDownloadNames()`，在 `payload.ok` 分支内用 `count(key) => Number(payload[key] ?? 0)` 把 `renamed`、`already`、`failed`、`skipped`、`unmatched`、`ambiguous` 六个计数读出来，拼接为一条完整的状态行，最后调用 `load()` 刷新快照。
- `actOn(record)` 按记录的 `status` 决定调 `stopDownloads(id)` 还是 `retryDownloads(id)`，成功时提示“已停止编号 N，未保留进度”或“已重新入队编号 N。”。
- 组件自带轻量轮询：首次进入时 `load()` 一次；只要 `running > 0` 就以 1 秒为周期轮询，空闲后停止，之后靠刷新按钮拉动。

**Section sources**
- [DownloadsPage.tsx:1-264](file://frontend/src/DownloadsPage.tsx#L1-L264)
- [api.ts:155-173](file://frontend/src/api.ts#L155-L173)

### api.ts 的下载增强接口

`api.ts` 在原有的 `fetchDownloads` / `clearDownloads` / `retryDownloads` / `stopDownloads` 基础上，新增：

- `fixDownloadNames()` → `POST /api/zlib/downloads/fix-names`，返回 `ZlibEnvelope`（`ok` + `error`）。
- `LocalCheckItem` 接口：`key` / `title` / `authors`。
- `checkLocalDownloads(items)` → `POST /api/zlib/local-downloads`，响应成功时返回 `keys: string[]`，失败或 `ok !== true` 时返回空数组。

**Section sources**
- [api.ts:155-189](file://frontend/src/api.ts#L155-L189)

### Vite proxy 与静态资源代理

`vite.config.ts` 当前只注册 `@vitejs/plugin-react`，并未配置 `devServer.proxy`。这意味着在 Vite 开发模式下，前端代码中的硬编码地址指向同机 Python 服务（由 `SettingsPage` 通过 `${API_BASE}/api/settings` 拼接而成）。构建产物（`vite build`）是纯静态 HTML/CSS/JS，部署时由 `web_server.py` 中的 `StaticFiles(directory=str(frontend_dist), html=True)` 挂载到根路径。

**Section sources**
- [vite.config.ts:1-7](file://frontend/vite.config.ts#L1-L7)
- [web_api.py:814-815](file://web_api.py#L814-L815)

### npm scripts 与 ESLint 规则要点

`package.json` 定义了四个脚本：

| 脚本 | 命令 | 作用 |
| --- | --- | --- |
| `dev` | `vite` | 启动 Vite 开发服务器 |
| `build` | `tsc -b && vite build` | 先用 TypeScript 构建再打包静态资源 |
| `lint` | `eslint .` | 全量 ESLint 检查 |
| `preview` | `vite preview` | 预览构建产物 |

`eslint.config.js` 继承 `@eslint/js` recommended、`typescript-eslint` recommended、`react-hooks` flat recommended 与 `react-refresh` vite preset，语言选项设定 ECMA 2020 与浏览器全局变量，并忽略 `dist` 目录。

**Section sources**
- [package.json:1-30](file://frontend/package.json#L1-L30)
- [eslint.config.js:1-23](file://frontend/eslint.config.js#L1-L23)

### 端到端请求链路示意

下面给出三种常见使用模式的前端到端链路。

#### 本地搜书

```mermaid
flowchart LR
    A["用户在 ScriptRunner 填写 list_dir / search_dir / output_dir"] --> B["GET /api/scripts 取得 schema"]
    B --> C["点击运行，打开 WS /api/ws/run/collect_local_ebooks"]
    C --> D["发送 { params }"]
    D --> E["后端拼装 temp_run_collect_local_ebooks.py"]
    E --> F["子进程执行 collect_local_ebooks.py"]
    F --> G["逐行 print 日志回推"]
    G --> H["浏览器终端面板实时渲染"]
```

**图示来源**
- [ScriptRunner.tsx:110-175](file://frontend/src/ScriptRunner.tsx#L110-L175)
- [web_api.py:580-690](file://web_api.py#L580-L690)

#### 保存下载并发与线程设置

```mermaid
flowchart TD
    A["用户在 SettingsPage 修改 并发/线程/代理/目录"] --> B["前端校验 1≤并发≤10，1≤线程≤32"]
    B --> C["POST /api/settings"]
    C --> D["save_settings: validate_proxies / clamp_concurrency / clamp_threads"]
    D --> E{"全部校验通过?"}
    E -->|否| F["返回 422 结构化错误，不写 .env"]
    E -->|是| G["update_or_append 逐行写入 .env"]
    G --> H["f.writelines(lines) 原子覆盖"]
    H --> I["client.set_download_dir(...)"]
    H --> J["manager.set_limit()/set_threads(...)"]
    J --> K["load_zlibrary_env() 取真实值返回"]
    K --> L["前端 setStatus 提示，并 load() 刷新表单"]
    F --> L
```

**图示来源**
- [web_api.py:280-345](file://web_api.py#L280-L345)
- [SettingsPage.tsx:70-110](file://frontend/src/SettingsPage.tsx#L70-L110)

#### Z-Library 补全与异步入队

```mermaid
flowchart LR
    A["用户在 HistoryPage 选择条目/点击批量下载"] --> B["POST /api/zlib/download<br/>{items:[{link,filename_hint}], domain, subdir}"]
    B --> C["_download_manager(request)"]
    C --> D["manager.set_limit(...)<br/>manager.set_threads(...)"]
    D --> E["manager.enqueue()<br/>返回 ids + queued"]
    E --> F["GET /api/zlib/downloads<br/>records + running + limit"]
    F --> G["轮询直至 records 中出现 done/reused"]
    G --> H["终端面板展示累计行数与完成提示"]
    B -.并行.-> I["GET /api/zlib/limits<br/>daily_amount / daily_allowed / daily_remaining / source"]
```

**图示来源**
- [web_api.py:217-221](file://web_api.py#L217-L221)
- [web_api.py:535-575](file://web_api.py#L535-L575)
- [HistoryPage.tsx:160-247](file://frontend/src/HistoryPage.tsx#L160-L247)
- [api.ts:145-157](file://frontend/src/api.ts#L145-L157)

#### 本地下载补全检测

```mermaid
flowchart LR
    A["前端收集候选 items: key/title/authors[]"] --> B["POST /api/zlib/local-downloads"]
    B --> C["DownloadManager.local_matches(items)"]
    C --> D["对每项 book_filename(title, authors) 生成 stem"]
    D --> E["local_stems() 扫描下载目录 rglob('*')"]
    E --> F["交集取出的 key 数组"]
    F --> G["checkLocalDownloads() 返回 [] 或 keys"]
```

**图示来源**
- [web_api.py:576-579](file://web_api.py#L576-L579)
- [zlibrary_download_manager.py:491-507](file://zlibrary_download_manager.py#L491-L507)
- [api.ts:175-189](file://frontend/src/api.ts#L175-L189)

#### 修复已下载文件名为「标题 (作者)」

```mermaid
flowchart TD
    A["点击下载页 修复文件名"] --> B["POST /api/zlib/downloads/fix-names"]
    B --> C["DownloadManager.fix_names()"]
    C --> D["筛选 status∈done/reused 且 name_fixed!='ok'"]
    D --> E["按 path 分组，gather(_fix_group)"]
    E --> F{"path 存在且文件在本地?"}
    F -->|否| S["skipped"]
    F -->|是| M["_metadata_name: book_url→/book/token→站点详情"]
    M --> T{"有权威 name?"}
    T -->|否| IDX["_index: 站点已下载书目按标题匹配作者"]
    IDX --> AMB{"作者冲突?"}
    AMB -->|是| U["ambiguous"]
    AMB -->|否| Q{"已按目标名?"}
    T -->|是| Q
    Q -->|是| AL["already"]
    Q -->|否| EX{"目标已存在?"}
    EX -->|是| FL["failed"]
    EX -->|否| RN["renamed"]
    RN --> O["已确认，下次检查跳过"]
    AL --> O
    S --> P["返回 checked/renamed/already/failed/skipped/unmatched/ambiguous"]
    U --> P
    FL --> P
    O --> P
```

**图示来源**
- [web_api.py:614-622](file://web_api.py#L614-L622)
- [zlibrary_download_manager.py:224-265](file://zlibrary_download_manager.py#L224-L265)
- [zlibrary_download_manager.py:267-382](file://zlibrary_download_manager.py#L267-L382)
- [DownloadsPage.tsx:152-176](file://frontend/src/DownloadsPage.tsx#L152-L176)

### 错误处理清单汇总

| 层级 | 错误来源 | 推荐处理方式 |
| --- | --- | --- |
| 网络层 | 前端 fetch 请求失败 | `catch` 后显示“保存请求失败：...”并保留表单原值 |
| 校验层 | Pydantic 422 / `validate_proxies` | 显示 `config_error` 提示；检查代理项是否带协议前缀 |
| 参数层 | WS 校验失败 | 提示用户补充 `list_dir` 或授权剪贴板读取 |
| 执行层 | 子进程抛出异常 | 日志中显示 `发生异常: ...`，终端面板保留可见 |
| 资源层 | 磁盘不可写/配额不足 | 记录退出码与诊断信息，必要时降级为只读模式 |
| Z-Library 层 | `waf_blocked` / 超时 / 无资格 | 检查域名与网络可达性；对超时做指数退避重试 |
| eAPI 层 | 400 config_error | 调用前用 `GET /api/zlib/eapi` 校验 endpoint 合法性 |
| 日期参数层 | `date_from`/`date_to` 非 `YYYY-MM-DD` | 读取 `error.message` 中服务端给出的原始输入，提示用户重新输入；不要期待 500 裸堆栈 |
| 入队层 | `POST /api/zlib/download` 入队失败 | 显示 `${error.code}：${error.message}`，并提示用户检查 `domain`/`link` |
| 轮询层 | `GET /api/zlib/downloads` 长时间无记录 | 确认任务确实 `enqueue` 成功（`ids` 非空）；必要时手动 `clear` 后重试 |
| 限额层 | `/api/zlib/limits` 返回 500 | 此时并非“配额用完”，而是远端 HTML 结构变化，应提示“远端接口结构异常”并跳过配额进度条 |
| 配额层 | `daily_remaining <= 0` | 前端可据此禁用下载入口；但注意该数值仅表示 eAPI 统计口径，实际配额窗口由 `DownloadManager` 内部缓存控制 |
| 本地补全层 | `POST /api/zlib/local-downloads` 返回空 `keys` | 确认候选的 `title` 与 `authors` 能拼出正确的文件名茎；下载目录是否已配置 |
| 名称修复层 | `POST /api/zlib/downloads/fix-names` 的 `failed/unmatched/ambiguous/skipped` | 分别按“同名目标已存在 / 站点书目无此书 / 作者冲突 / 路径缺失或文件不存在”四类处理，失败行仍可重试 |

### 调试技巧汇总

- **浏览器**：Network 面板抓包看 JSON；WebSocket 面板逐帧核对 `params` 与日志行；Console 面板捕获剪贴板 API 抛出的安全限制错误。
- **后端**：在终端运行 `python web_server.py`，可同时看到 uvicorn 日志与子进程的标准输出。
- **脚本排查**：把 `temp_run_{script_id}.py` 保留下来单独用 `python` 执行，可得到完整的 Python 堆栈。
- **eAPI 排障**：先拿 `GET /api/zlib/eapi` 枚举可用的 endpoint，再用 `GET /api/zlib/eapi/{endpoint}` 逐个验证，注意 `page`、`limit` 等参数必须是整数。
- **WAF 场景**：返回 `code: "waf_blocked"` 时重点检查 DNS 与域连通性，必要时通过 `domain` 参数切到其他可用域。
- **参数错误排查**：对 `/api/zlib/history`，先用合法日期验证 200 分支，再把 `date_from`/`date_to` 替换为 `abc`、`2025-13-01` 等非法值，确认返回 `400` 且 `error.code === "config_error"`，以此确认本次“不暴露 500 裸堆栈”的行为确实生效。
- **下载链路排查**：先 `curl` 验证 `POST /api/zlib/download` 返回的 `ids` 与 `queued`，再 `curl` 验证 `GET /api/zlib/downloads` 中 `records` 与 `running` 是否在推进；若 `running` 长期为 0 却仍有 `ids`，说明任务未入队或入队时已失败，需检查 `zlib_failure` 的 `code`。
- **并发/线程调整排查**：修改并发或线程后，再次 `GET /api/zlib/downloads` 应能看到 `limit` 变化，而不需要重启后端；线程数是“每本”连接数，总连接数近似为并发数 × 线程数。
- **配额排障**：直接 `curl /api/zlib/limits` 对比返回的 `daily_amount`、`daily_allowed`、`daily_remaining`、`daily_reset`、`source`；若 `source` 为 `html`，说明 eAPI 个人主页未返回可用数据，已进入 HTML 回退分支，此时需检查下载页的 `.dstats-info` 与 `.d-count` 节点是否仍然存在。
- **本地补全排障**：`POST /api/zlib/local-downloads` 的 `keys` 与期望不一致时，确认候选的 `title`/`authors` 能经 `book_filename` 生成目标 stem，且下载目录与 `GET /api/zlib/download/directory` 返回一致。
- **名称修复排障**：对比 `fix-names` 返回的七项计数与下载列表记录状态；`already` 不变但 `checked` 下降说明上一轮已成功写入 `name_fixed='ok'`；`failed` 持续存在时需要检查是否存在同名目标文件或目录权限问题。