# REST 与 WebSocket API 参考

<cite>
**本文档引用的文件**   
- [web_api.py](file://web_api.py)
- [zlibrary_download_manager.py](file://zlibrary_download_manager.py)
- [env_config.py](file://env_config.py)
- [web_server.py](file://web_server.py)
- [Zlibrary.py](file://Zlibrary.py)
- [app.tsx](file://frontend/src/App.tsx)
- [SettingsPanel.tsx](file://frontend/src/SettingsPanel.tsx)
- [ScriptRunner.tsx](file://frontend/src/ScriptRunner.tsx)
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

- **RESTful 配置接口**：读取与回写项目根目录 `.env` 中的 Z-Library 凭据、下载目录与并发数；同时返回脚本的元数据 schema。
- **异步入队式 Z-Library 下载接口**：通过 `DownloadManager` 对单个 link 或批量 items 立即入队并返回 id 列表，进度统一从 `/api/zlib/downloads` 轮询。
- **WebSocket 脚本执行通道**：根据前端传入的参数动态拼装 Python 脚本代码，通过子进程执行并把标准输出逐行推回浏览器。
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
        EnvConfig["env_config.py<br/>load_zlibrary_env()"]
        DownloadMgr["zlibrary_download_manager.DownloadManager"]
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
    WebAPI -->|mount 静态| FrontendDist
    WebAPI -->|创建并执行| TempScript
```

**图示来源**
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-780](file://web_api.py#L1-L780)
- [env_config.py:1-10](file://env_config.py#L1-L10)
- [vite.config.ts:1-7](file://frontend/vite.config.ts#L1-L7)

本节给出的是整体组织方式。实际代码中：

- `web_server.py` 只做启动引导：打印提示、延迟弹出浏览器，并调用 `uvicorn.run(app, host="127.0.0.1", port=8000)`。
- `web_api.py` 是 FastAPI 应用主体：注册设置接口、脚本 schema、Z-Library REST 接口、eAPI 兼容路由、WebSocket 运行端点、CORS 中间件、`StaticFiles` 挂载、以及 `EnvConfigModel` Pydantic 模型。
- `env_config.py` 实现 `.env` 文件的解析逻辑，暴露 `ENV_FILE` 路径与 `load_zlibrary_env()`。
- `zlibrary_download_manager.py` 提供 `DownloadManager`，负责按并发上限做任务调度、记录快照（`running`/`limit`/`records`）与清理已完成记录。
- 前端在 `frontend/src/` 下以 React 函数式组件组织，`App.tsx` 是入口，组合 `SettingsPanel` 与 `ScriptRunner`。

**Section sources**
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [web_api.py:1-780](file://web_api.py#L1-L780)
- [env_config.py:1-56](file://env_config.py#L1-L56)
- [App.tsx:1-19](file://frontend/src/App.tsx#L1-L19)

## 核心组件

### EnvConfigModel（参数校验模型）

`EnvConfigModel` 是 FastAPI 自动完成请求体验证与 JSON Schema 生成的基础。它声明了六个字符串/整数字段，分别对应 `.env` 中的 Z-Library 邮箱、密码、Remix User ID、Remix User Key、下载目录与下载并发数。当 POST 体缺少必填字段、类型不匹配时，Pydantic 会由 FastAPI 转换为 422 Unprocessable Entity 响应。

**Section sources**
- [web_api.py:270-276](file://web_api.py#L270-L276)

### load_zlibrary_env（配置读取）

`load_zlibrary_env()` 从 `.env` 文件中逐行解析键值对，忽略注释行与空行，去除可选的 `export ` 前缀，自动解包单双引号包裹的值，并把四类键映射为扁平的 `email/password/remix_userid/remix_userkey` 字典。若 `.env` 不存在则返回全空的初始字典——这意味着“未配置”是一种合法状态，前端不应把它当作错误。

**Section sources**
- [env_config.py:11-56](file://env_config.py#L11-L56)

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
- [web_api.py:513-617](file://web_api.py#L513-L617)

### zlib_failure 与异常统一包装

所有涉及网络调用的视图均通过 `zlib_view` → `zlib_call` → `zlib_failure` 这条链路统一产出 JSON 响应。其中 `WafBlocked` 会被特殊处理，返回固定 `code=waf_blocked` 且 `http_status` 透传底层状态码；其他 `ZlibError` 子类通过 `ZLIB_ERROR_STATUS` 映射表决定 HTTP 状态码；普通异常则落入 `internal_error`。超时分支单独在 `zlib_call` 内抛出 `ZlibTimeout`，再由 `zlib_failure` 归类为 `timeout: 504`。

**Section sources**
- [web_api.py:28-38](file://web_api.py#L28-L38)
- [web_api.py:100-141](file://web_api.py#L100-L141)

### get_zlib_client_for_state（eAPI 兼容客户端缓存）

`get_zlib_client_for_state` 维护一个与当前 `.env` 绑定的 `ZlibClient` 实例：当 host/email/password/proxies 构成的指纹变化时关闭旧连接并重建；同时 `lifespan` 钩子在应用关闭时清理。eAPI 相关的路由共享同一个 `app.state.zlib_client` 与 `app.state.zlib_fingerprint`，保证同一请求上下文内的连接复用。

**Section sources**
- [web_api.py:14-23](file://web_api.py#L14-L23)
- [web_api.py:118-137](file://web_api.py#L118-L137)

### redact_secrets（敏感字段脱敏）

`redact_secrets` 递归遍历 dict/list，对 `remix_userkey` 与 `password` 两个键名替换为 `***`，其它值原样保留。它在 eAPI 兼容路由中用于包裹远端返回结果，避免凭据泄漏到浏览器。

**Section sources**
- [web_api.py:41-51](file://web_api.py#L41-L51)

### DownloadManager（异步入队与进度快照）

`DownloadManager` 位于独立的 `zlibrary_download_manager.py`，在 `web_api.py` 的 `lifespan` 钩子里创建，并以 `lambda domain: get_zlib_client_for_state(request.app.state, domain)` 作为按需解析客户端的工厂，`limit` 来自 `load_zlibrary_env()["download_concurrency"]`。

关键方法：

- `enqueue(items, *, subdir="", domain="")`：接受 item 列表，逐个入队；返回已分配的整数 id 列表。
- `set_limit(value)`：调整并发上限，正在运行的任务保持占用自己的槽位。
- `snapshot()`：汇总数据库中的所有记录，计算 `running` 数，附加 `limit` 与 `download_dir` 返回给上层。
- `clear_finished()`：移除已完成记录，返回 `removed` 条数与当前存活任务数 `running`。

注意：队列本身没有容量上限，`limit` 仅限制同时并发运行的数量。

**Section sources**
- [web_api.py:42-52](file://web_api.py#L42-L52)
- [zlibrary_download_manager.py:64-217](file://zlibrary_download_manager.py#L64-L217)

## 架构总览

下面的时序图展示了“发起一个本地电子书搜集任务”从按钮点击到日志落地的完整链路。

```mermaid
sequenceDiagram
    participant 用户 as "浏览器用户"
    participant ScriptRunner as "ScriptRunner.tsx"
    participant SettingsPanel as "SettingsPanel.tsx"
    participant WebAPI as "web_api.py"
    participant EnvConfig as "env_config.py"
    participant Subprocess as "Python 子进程"

    Note over 用户,WebAPI: 页面加载阶段
    ScriptRunner->>WebAPI: GET /api/scripts
    WebAPI-->>ScriptRunner: 脚本 schema 数组

    Note over 用户,Subprocess: 保存设置阶段
    SettingsPanel->>WebAPI: POST /api/settings (EnvConfigModel)
    WebAPI->>WebAPI: update_or_append 逐行改写 .env
    WebAPI-->>SettingsPanel: {"status":"ok","download_concurrency":N}
    SettingsPanel->>EnvConfig: load_zlibrary_env()（下次加载或重启后生效）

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
- [ScriptRunner.tsx:45-150](file://frontend/src/ScriptRunner.tsx#L45-L150)
- [SettingsPanel.tsx:20-60](file://frontend/src/SettingsPanel.tsx#L20-L60)
- [web_api.py:241-262](file://web_api.py#L241-L262)
- [web_api.py:513-617](file://web_api.py#L513-L617)
- [env_config.py:11-56](file://env_config.py#L11-L56)

## 接口详细说明

### 第一组：设置接口

#### GET /api/settings

**用途**：拉取当前已解析的 Z-Library 环境配置，供 `SettingsPanel` 初始化渲染表单。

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

注意：字段名与 `.env` 中的键名不一致（例如 `ZLIBRARY_EMAIL` → `email`），这是一个易错点。前端在 `useEffect` 中做了显式的映射赋值。

**.env 不存在时的行为**：仍返回 200，但四个字段均为空串，而非 404。

**curl 示例**

```bash
curl http://127.0.0.1:8000/api/settings
```

**fetch 示例（用于初始化表单）**

```js
const res = await fetch('http://127.0.0.1:8000/api/settings');
const data = await res.json();
setSettings({
  zlibrary_email: data.email || '',
  zlibrary_password: data.password || '',
  zlibrary_remix_userid: data.remix_userid || '',
  zlibrary_remix_userkey: data.remix_userkey || ''
});
```

**Section sources**
- [web_api.py:278-281](file://web_api.py#L278-L281)
- [env_config.py:20-56](file://env_config.py#L20-L56)
- [SettingsPanel.tsx:10-38](file://frontend/src/SettingsPanel.tsx#L10-L38)

#### POST /api/settings

**用途**：将新设置的凭据、下载目录与并发数回写到项目根目录的 `.env` 文件，并立即应用到仍在驻留的客户端与队列。

**请求体**

必须为 `application/json`，且满足 `EnvConfigModel` 的全部六个字段：

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `zlibrary_email` | string | 是 | — | Z-Library 登录邮箱 |
| `zlibrary_password` | string | 是 | — | Z-Library 登录密码 |
| `zlibrary_remix_userid` | string | 是 | — | Remix 模式的备用标识 |
| `zlibrary_remix_userkey` | string | 是 | — | Remix 模式的备用密钥 |
| `zlibrary_download_dir` | string | 否 | `""` | 下载落盘目录，经 `(val or "").strip()` 处理后写回 |
| `zlibrary_download_concurrency` | int | 否 | `5` | 下载并发数，经 `clamp_concurrency()` 归一化后写回 |

**敏感字段处理**

请求体中携带的是明文密码。后端在 `save_settings` 中以纯文本方式读取 `.env` 的行，再通过 `update_or_append` 按行定位 `KEY=` 前缀进行替换或在末尾追加。这意味着：

- 已有行会被整行覆盖（包括原有换行符）。
- 若 `.env` 中有非 `ZLIBRARY_*` 的其他键，会原样保留。
- 敏感字段不会被脱敏或加密存储。

**写入后立即作用于现有客户端与队列**

保存成功后，`save_settings` 会主动操作应用状态上的常驻对象：

- 若 `request.app.state.zlib_client` 存在，调用 `client.set_download_dir(config.zlibrary_download_dir)`，使已经建立的 eAPI/异步客户端立刻切换到新下载目录。
- 若 `request.app.state.download_manager` 存在，调用 `manager.set_limit(concurrency)`，让正在运行的下载任务继续持原来分配的槽位，但不阻塞新任务的调度上限变更。

因此修改这两个字段后，前端**无需刷新页面**就能生效。

**成功响应 `200 OK`**

```json
{"status": "ok", "download_concurrency": N}
```

**失败响应形态**

- `422 Unprocessable Entity`：请求体字段缺失、类型不符或 `zlibrary_download_concurrency` 不是整数（由 Pydantic 判定）。
- 写入抛出异常（如 `.env` 被只读或磁盘不可写）时，FastAPI 会转为内部错误响应，前端捕获 catch 分支显示“保存失败！”。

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
    "zlibrary_download_concurrency": 5
  }'
```

**fetch 示例**

```js
const res = await fetch('http://127.0.0.1:8000/api/settings', {
  method: 'POST',
  headers: { 'Content-TypeT': 'application/json' },
  body: JSON.stringify(settings)
});
// 成功后显示 "设置已保存"，3 秒后清除提示
```

**Section sources**
- [web_api.py:270-313](file://web_api.py#L270-L313)
- [SettingsPanel.tsx:40-60](file://frontend/src/SettingsPanel.tsx#L40-L60)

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
- [web_api.py:315-345](file://web_api.py#L315-L345)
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
- [web_api.py:513-617](file://web_api.py#L513-L617)

**断线重连策略建议**

当前源码没有重试逻辑。生产环境可在 `ws.onclose` 中根据 `reason` 判断是否为网络抖动，并按指数退避间隔重新建立连接；同时应引入真正的 `client_id` 作为连接上下文标识，避免多连接争用同一临时脚本。

**Section sources**
- [web_api.py:513-617](file://web_api.py#L513-L617)
- [ScriptRunner.tsx:110-175](file://frontend/src/ScriptRunner.tsx#L110-L175)

### 第四组：Z-Library 辅助 REST 接口

除设置与脚本之外，`web_api.py` 还提供一组围绕 `ZlibClient`（异步客户端）、`Zlibrary`（旧版同步客户端）以及 `DownloadManager`（异步入队）的 REST 端点。它们共用 CORS 中间件，并通过 `zlib_view` 统一封装成 `{ ok: True/False, error: { code, message, http_status } }` 形式的响应。

#### POST /api/zlib/download（异步入队，替代旧的同步下载）

**用途**：立即把一条或一组下载请求加入 `DownloadManager` 队列并返回 id 列表，实际下载在后台异步执行；进度通过 `GET /api/zlib/downloads` 轮询获取。**该接口不再阻塞**，因此移除了原有的固定 50 本上限与专用超时参数。

**请求体**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `link` | string | 二选一 | 单条下载的链接地址；不传时视为 batch 模式 |
| `filename_hint` | string | 否 | 单条下载的文件名提示 |
| `items` | array | 二选一 | 批量入队的条目数组，每项形如 `{ link, filename_hint }` |
| `subdir` | string | 否 | 目标子目录，传入后存入下载记录 |
| `domain` | string | 否 | 覆盖当前配置的域 |

**入队行为**

- 当 `items` 为空（或未传）时，服务端会构造 `[{ link: payload.link, filename_hint: payload.filename_hint }]` 作为等价批次。
- 调用 `_download_manager(request)` 取得应用状态上的 `DownloadManager`，并在每次入队前重新读取 `.env` 中的并发数并调用 `manager.set_limit(...)`。
- 若入队过程中任何异常（例如解析 link 失败），经由 `zlib_failure(exc)` 返回结构化错误。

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
- [web_api.py:487-520](file://web_api.py#L487-L520)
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

无请求体。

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
```

**Section sources**
- [web_api.py:529-533](file://web_api.py#L529-L533)
- [zlibrary_download_manager.py:215-217](file://zlibrary_download_manager.py#L215-L217)
- [api.ts:155-157](file://frontend/src/api.ts#L155-L157)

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
- [web_api.py:317-345](file://web_api.py#L317-L345)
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
- [web_api.py:347-373](file://web_api.py#L347-L373)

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
- [web_api.py:375-382](file://web_api.py#L375-L382)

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
- [web_api.py:384-391](file://web_api.py#L384-L391)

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
- [web_api.py:596-610](file://web_api.py#L596-L610)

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
- [web_api.py:405-407](file://web_api.py#L405-L407)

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
- [web_api.py:396-464](file://web_api.py#L396-L464)
- [web_api.py:409-464](file://web_api.py#L409-L464)

### 接口详细错误的通用语义小结

`web_api.py` 中涉及网络调用的视图都被 `zlib_view` 用统一的 try/except 包裹：无论 `ZlibClient.search`、`download_history`、`full_text_search`、`get_by_id`，还是 eAPI 的 `call()`，一旦抛出**任何未被显式捕获的异常**，都会落到 `zlib_failure(exc)`，返回带 `code: "internal_error"` 的结构化 JSON，从而避免浏览器收到原始 500 页面。

与之配套的 `/api/zlib/history` 的 `parse()` 在 `ValueError` 发生时主动抛出 `ZlibConfigError`，让“日期格式非法”这一类错误走到更友好的 `config_error: 400` 分支。也就是说：

- `date_from`/`date_to` 非空且不满足 `YYYY-MM-DD` 时，返回 `400` + `code=config_error`。
- eAPI 路由中未预期的异常同样被 `zlib_failure` 收敛为 `500 internal_error`。
- 调用方不应依赖 500 上的 HTML 内容，而应按 `ok` 与 `error.code` 判断失败原因。

**Section sources**
- [web_api.py:142-162](file://web_api.py#L142-L162)
- [web_api.py:317-345](file://web_api.py#L317-L345)
- [web_api.py:409-464](file://web_api.py#L409-L464)

### 接口详细错误的映射汇总

下表汇总 Z-Library 系列接口可能产出的 `code` 及对应 HTTP 状态码。新增的 `waf_blocked` 用于表征 DiamWall/WAF 拦截场景。

| code | http_status | 触发条件 | 典型位置 |
| --- | --- | --- | --- |
| `login_failed` | 401 | 账号登录失败 | `ZlibClient.login_from_env()` |
| `waf_blocked` | 502 | 远端响应无法解析为 JSON（通常是 DiamWall 拦截页） | `Zlibrary._json_payload` 抛出 `WafBlocked`，由 `zlib_failure` 拦截 |
| `no_profile` | 409 | 会话有效但没有个人资料 | `NoProfileError` |
| `parse_failed` | 502 | 解析远端返回失败 | `ParseFailed` |
| `config_error` | 400 | 参数格式非法（如日期不是 `YYYY-MM-DD`）、或未知 eAPI endpoint | `ZlibConfigError`、`eapi` 路由 400 |
| `timeout` | 504 | 超过 `ZLIB_TIMEOUT_SECONDS`（90s）未完成 | `zlib_call` 的 `asyncio.TimeoutError` |
| 自定义 `ZlibError.code` | 查 `ZLIB_ERROR_STATUS` | 其它已分类错误 | 各 handler |
| `internal_error` | 500 | 未被识别的普通异常 | `zlib_failure` 默认分支 |

`waf_blocked` 的关键特征：它的 `http_status` 是**透传**底层异常的 `status`（默认为 502），而不是硬编码值；调用方应当优先检查 `error.http_status` 以便在 UI 上区分“真实的服务端 5xx”与“只是 401 登录过期”。

**Section sources**
- [web_api.py:28-38](file://web_api.py#L28-L38)
- [web_api.py:100-141](file://web_api.py#L100-L141)
- [Zlibrary.py:1-1](file://Zlibrary.py#L1-L1)

## 依赖关系分析

```mermaid
graph LR
    App_tsx["App.tsx"] --> SettingsPanel_tsx["SettingsPanel.tsx"]
    App_tsx --> ScriptRunner_tsx["ScriptRunner.tsx"]
    SettingsPanel_tsx --> REST["GET/POST /api/settings"]
    ScriptRunner_tsx --> ScriptsREST["GET /api/scripts"]
    ScriptRunner_tsx --> WSRun["WS /api/ws/run/{id}"]
    REST --> EnvMod["env_config.load_zlibrary_env()"]
    WSRun --> TempScript["temp_run_*.py"]
    TempScript --> CollectLocal["collect_local_ebooks.py"]
    TempScript --> CollectBooklists["collect_ebooks_with_booklists.py"]
    HistoryPage_tsx --> HistoryREST["GET /api/zlib/history?page=*"]
    HistoryPage_tsx --> DLQueue["POST /api/zlib/download"]
    HistoryPage_tsx --> DLPoll["GET /api/zlib/downloads"]
    HistoryPage_tsx --> DLClear["POST /api/zlib/downloads/clear"]
    DLQueue --> DownloadMgr["DownloadManager.enqueue()"]
    DLPoll --> DownloadMgr
    DLClear --> DownloadMgr
    DownloadMgr --> Snapshot["snapshot(): running/limit/records"]
```

**图示来源**
- [App.tsx:1-19](file://frontend/src/App.tsx#L1-L19)
- [SettingsPanel.tsx:1-92](file://frontend/src/SettingsPanel.tsx#L1-L92)
- [ScriptRunner.tsx:1-200](file://frontend/src/ScriptRunner.tsx#L1-L200)
- [HistoryPage.tsx:1-247](file://frontend/src/HistoryPage.tsx#L1-L247)
- [web_api.py:1-780](file://web_api.py#L1-L780)
- [zlibrary_download_manager.py:1-217](file://zlibrary_download_manager.py#L1-L217)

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

本节给出的是通用指导，不绑定具体源码实现细节。

## 故障排查指南

### 常见错误与定位方式

| 现象 | 可能原因 | 排查步骤 |
| --- | --- | --- |
| 保存设置后报 422 | `EnvConfigModel` 字段缺失或类型不对 | 检查请求体 JSON 是否含全部六个键；留意 `zlibrary_download_concurrency` 不能传 `null` 或非整数 |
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

**调试技巧**

- **浏览器 Network 面板**：观察 `GET /api/settings`、`GET /api/scripts`、`GET /api/zlib/downloads` 等的实际响应体，确认字段映射是否符合预期；对于非法日期，重点看 `error.http_status` 是否为 400。
- **WebSocket 面板**：按帧查看 `send` 的 `params` 与收到的每条日志行。
- **TerminalLogs 滚动**：前端在 `terminalOpen` 和日志变更时自动把滚动条置底，便于实时跟踪。
- **服务端 stdout 输出**：Windows 下命令行直接运行 `python web_server.py`，能看到 uvicorn 启动日志与子进程的 `print` 输出。
- **WAF 场景**：如果返回 `code: "waf_blocked"` 且 `http_status` 为 502，优先检查浏览器是否能直接访问目标域（可能是 DNS 污染或反爬拦截），再尝试更换 `domain`。

**Section sources**
- [SettingsPanel.tsx:40-60](file://frontend/src/SettingsPanel.tsx#L40-L60)
- [ScriptRunner.tsx:110-175](file://frontend/src/ScriptRunner.tsx#L110-L175)
- [web_api.py:100-162](file://web_api.py#L100-L162)
- [web_api.py:317-382](file://web_api.py#L317-L382)
- [web_api.py:396-464](file://web_api.py#L396-L464)
- [web_server.py:1-13](file://web_server.py#L1-L13)
- [HistoryPage.tsx:1-247](file://frontend/src/HistoryPage.tsx#L1-L247)

## 结论

本项目的 Web API 以极简的后端承担了几件事：暴露配置读写（新增下载目录与并发数字段）与脚本 schema 的 REST 接口、提供一个能动态拼装并执行任意 Python 脚本的 WebSocket 通道、提供一组基于 `ZlibClient` 与 `Zlibrary` 的 Z-Library 辅助接口（下载历史、全文检索、书籍详情、登出）以及 eAPI 兼容路由、托管前端静态资源，并通过 `DownloadManager` 实现了对下载任务的异步入队与进度快照轮询。

最近的一次改造是把同步下载端点改为立即返回 id 列表、并提供 `GET /api/zlib/downloads`（全量记录 + `running`/`limit`）与 `POST /api/zlib/downloads/clear` 三个配套接口；同时 `POST /api/settings` 新增了 `zlibrary_download_dir` 与 `zlibrary_download_concurrency`，写入后会立即作用到驻留的 `zlib_client` 与 `download_manager`，无需刷新即可生效。历史接口 `GET /api/zlib/history`（分页 + `date_from`/`date_to`）保持不变。二次开发时建议延续 `zlib_view` 的统一 try/except 风格，让 HTTP 状态码、`code` 与 `http_status` 保持契约一致。此外，`script_id` 作为连接标识时仍存在并发覆盖风险，异常未区分为结构化事件类型，且 WebSocket 缺少断线重连；下载队列没有总量上限，全量 snapshot 也可能成为大事务瓶颈，需要按需裁剪。

[本节为总结性内容，不分析具体源码文件]

## 附录：前端集成清单

### App.tsx 状态管理

`App.tsx` 本身只负责布局：渲染 header 与两个子组件 `SettingsPanel`、`ScriptRunner`。真正的全局状态各自存在于组件内部：

- `settings`：`SettingsPanel` 内的 Z-Library 凭据对象。
- `scripts`、`paramValues`、`clipboardTexts`、`TerminalLogs`：`ScriptRunner` 内的脚本 schema、参数取值缓存、剪贴板内容缓存与终端日志。
- `activeScript`：当前选择执行的脚本标识，来源于所选卡片，用于拼接 WebSocket 地址。

**Section sources**
- [App.tsx:1-19](file://frontend/src/App.tsx#L1-L19)
- [ScriptRunner.tsx:18-30](file://frontend/src/ScriptRunner.tsx#L18-L30)

### SettingsPanel 剪贴板集成与双向绑定

`SettingsPanel` 在 `useEffect` 中 `fetch('/api/settings')`，并把响应的 `email/password/remix_userid/remix_userkey` 映射到本地的 `zlibrary_email/zlibrary_password/zlibrary_remix_userid/zlibrary_remix_userkey`。保存时 `POST` 相同 JSON，并通过 `setTimeout(() => setMsg(''), 3000)` 自动清除状态反馈。表单输入通过 `onChange` 就地更新 state，构成双向绑定；`password` 输入框使用 `type="password"` 以隐藏明文。

剪贴板相关能力位于 `ScriptRunner` 中（`navigator.clipboard.readText()`），`SettingsPanel` 当前不做剪贴板读写；若未来需要扩展，可直接复用同一浏览器 API。

**Section sources**
- [SettingsPanel.tsx:1-92](file://frontend/src/SettingsPanel.tsx#L1-L92)

### ScriptRunner 参数表单动态生成与 ? 帮助弹窗

`ScriptRunner` 读取 `GET /api/scripts` 的结果，逐项渲染卡片：标题为 `name`，副标题为 `description`，参数区根据 `params` 数组动态生成。`type === 'checkbox'` 渲染复选框，否则渲染文本输入；输入框 `placeholder` 显示 `默认值: ${p.default}`。帮助按钮通过 `?` 图标与 `data-tooltip={p.tooltip}` 呈现说明文案。

**Section sources**
- [ScriptRunner.tsx:75-160](file://frontend/src/ScriptRunner.tsx#L75-L160)

### ScriptRunner 实时日志渲染

执行时先清空并打开终端面板，然后 `new WebSocket(`${WS_BASE}/api/ws/run/${scriptId}`)`，在 `onmessage` 中把 `event.data` 追加到 `TerminalLogs`；`onclose` 追加断开提示；`onopen` 内构建 `params` 对象并发送。由于日志追加后触发重渲染，配合 `useEffect` 监听 `TerminalLogs` 把滚动条滚到底部。

**Section sources**
- [ScriptRunner.tsx:110-175](file://frontend/src/ScriptRunner.tsx#L110-L175)

### Vite proxy 与静态资源代理

`vite.config.ts` 当前只注册 `@vitejs/plugin-react`，并未配置 `devServer.proxy`。这意味着在 Vite 开发模式下，前端代码中的硬编码地址 `http://127.0.0.1:8000` 指向同机 Python 服务。构建产物（`vite build`）是纯静态 HTML/CSS/JS，部署时由 `web_server.py` 中的 `StaticFiles(directory=str(frontend_dist), html=True)` 挂载到根路径。

**Section sources**
- [vite.config.ts:1-7](file://frontend/vite.config.ts#L1-L7)
- [web_api.py:618-619](file://web_api.py#L618-L619)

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
- [web_api.py:513-617](file://web_api.py#L513-L617)
- [collect_local_ebooks.py:1-30](file://collect_local_ebooks.py#L1-L30)

#### Z-Library 补全与异步入队

```mermaid
flowchart LR
    A["用户在 HistoryPage 选择条目/点击批量下载"] --> B["POST /api/zlib/download<br/>{items:[{link,filename_hint}], domain, subdir}"]
    B --> C["DownloadManager.enqueue()<br/>返回 ids + queued + limit"]
    C --> D["GET /api/zlib/downloads<br/>records + running + limit"]
    D --> E["轮询直至 records 中出现 done/reused"]
    E --> F["终端面板展示累计行数与完成提示"]
```

**图示来源**
- [web_api.py:487-533](file://web_api.py#L487-L533)
- [HistoryPage.tsx:160-247](file://frontend/src/HistoryPage.tsx#L160-L247)
- [api.ts:145-157](file://frontend/src/api.ts#L145-L157)

#### 重复文件检测

```mermaid
flowchart LR
    A["find_duplicated_files.py 主流程"] --> B["DuplicateFinder.find_duplicates(...)"]
    B --> C{"compare_content?"}
    C -->|是| D["按 size -> quick hash -> full hash 三层分组"]
    C -->|否| E["按 name + size 分组"]
    D --> F["select_preferred_file 选出保留文件"]
    E --> F
    F --> G["export_to_markdown 导出报告"]
```

**图示来源**
- [find_duplicated_files.py:100-160](file://find_duplicated_files.py#L100-L160)
- [find_duplicated_files.py:160-191](file://find_duplicated_files.py#L160-L191)

### 错误处理清单汇总

| 层级 | 错误来源 | 推荐处理方式 |
| --- | --- | --- |
| 网络层 | 前端 fetch 请求失败 | `catch` 后显示“保存失败！”并保留表单原值 |
| 校验层 | Pydantic 422 | 把字段级错误提示回填到对应表单控件 |
| 参数层 | WS 校验失败 | 提示用户补充 `list_dir` 或授权剪贴板读取 |
| 执行层 | 子进程抛出异常 | 日志中显示 `发生异常: ...`，终端面板保留可见 |
| 资源层 | 磁盘不可写/配额不足 | 记录退出码与诊断信息，必要时降级为只读模式 |
| Z-Library 层 | `waf_blocked` / 超时 / 无资格 | 检查域名与网络可达性；对超时做指数退避重试 |
| eAPI 层 | 400 config_error | 调用前用 `GET /api/zlib/eapi` 校验 endpoint 合法性 |
| 日期参数层 | `date_from`/`date_to` 非 `YYYY-MM-DD` | 读取 `error.message` 中服务端给出的原始输入，提示用户重新输入；不要期待 500 裸堆栈 |
| 入队层 | `POST /api/zlib/download` 入队失败 | 显示 `${error.code}：${error.message}`，并提示用户检查 `domain`/`link` |
| 轮询层 | `GET /api/zlib/downloads` 长时间无记录 | 确认任务确实 `enqueue` 成功（`ids` 非空）；必要时手动 `clear` 后重试 |

### 调试技巧汇总

- **浏览器**：Network 面板抓包看 JSON；WebSocket 面板逐帧核对 `params` 与日志行；Console 面板捕获剪贴板 API 抛出的安全限制错误。
- **后端**：在终端运行 `python web_server.py`，可同时看到 uvicorn 日志与子进程的标准输出。
- **脚本排查**：把 `temp_run_{script_id}.py` 保留下来单独用 `python` 执行，可得到完整的 Python 堆栈。
- **eAPI 排障**：先拿 `GET /api/zlib/eapi` 枚举可用的 endpoint，再用 `GET /api/zlib/eapi/{endpoint}` 逐个验证，注意 `page`、`limit` 等参数必须是整数。
- **WAF 场景**：返回 `code: "waf_blocked"` 时重点检查 DNS 与域连通性，必要时通过 `domain` 参数切到其他可用域。
- **参数错误排查**：对 `/api/zlib/history`，先用合法日期验证 200 分支，再把 `date_from`/`date_to` 替换为 `abc`、`2025-13-01` 等非法值，确认返回 `400` 且 `error.code === "config_error"`，以此确认本次“不暴露 500 裸堆栈”的行为确实生效。
- **下载链路排查**：先 `curl` 验证 `POST /api/zlib/download` 返回的 `ids` 与 `queued`，再 `curl` 验证 `GET /api/zlib/downloads` 中 `records` 与 `running` 是否在推进；若 `running` 长期为 0 却仍有 `ids`，说明任务未入队或入队时已失败，需检查 `zlib_failure` 的 `code`。
- **并发调整排查**：修改 `zlibrary_download_concurrency` 后，再次 `GET /api/zlib/downloads` 应能看到 `limit` 变化，而不需要重启后端。