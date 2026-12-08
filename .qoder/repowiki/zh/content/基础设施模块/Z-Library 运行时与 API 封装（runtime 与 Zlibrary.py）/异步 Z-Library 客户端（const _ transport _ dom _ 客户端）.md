# 异步 Z-Library 客户端（const / transport / dom / 客户端）

<cite>
**本文引用的文件**   
- [zlibrary_async_const.py](file://zlibrary_async_const.py)
- [zlibrary_transport.py](file://zlibrary_transport.py)
- [zlibrary_diamwall.py](file://zlibrary_diamwall.py)
- [zlibrary_async_dom.py](file://zlibrary_async_dom.py)
- [zlibrary_async.py](file://zlibrary_async.py)
- [web_api.py](file://web_api.py)
- [env_config.py](file://env_config.py)
- [zlibrary_runtime.py](file://zlibrary_runtime.py)
- [Zlibrary.py](file://Zlibrary.py)
- [tests/test_zlibrary_async.py](file://tests/test_zlibrary_async.py)
- [tests/test_zlibrary_async_dom.py](file://tests/test_zlibrary_async_dom.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [与旧同步栈的职责对照](#与旧同步栈的职责对照)
8. [性能考虑](#性能考虑)
9. [故障排查指南](#故障排查指南)
10. [结论](#结论)
11. [附录：方法参数、返回值与异常对照表](#附录方法参数返回值与异常对照表)

## 引言

本次新增的五个 Python 模块共同构成一个对 Z-Library “未公开 API” 的异步实现。它与仓库现有的 `Zlibrary.py` + `zlibrary_runtime.py` 栈并行存在，两者使用不同的认证模型和页面解析策略：

| 维度 | 新异步客户端 | 旧同步/混合栈 |
|---|---|---|
| 主入口类 | `ZlibClient` | `Zlibrary` |
| 认证输入 | `email` / `password` | `email` + `password`，或直接传入 `remix_userid` + `remix_userkey` |
| 会话载体 | `curl_cffi` `AsyncSession` | `curl_cffi` `AsyncSession` |
| 反爬回退 | DrissionPage + 本机 Chrome | 无浏览器通道 |
| 页面解析 | 基于 BeautifulSoup 的选择器 | 在 `Zlibrary.py` 中完成 JSON 字段映射 |
| 失败语义 | `LoginFailed`、`NoProfileError`、`ParseFailed` 等细粒度异常 | 由调用方自行判断响应键 |
| 下载行为 | 返回磁盘上的绝对路径字典，含 `bytes`、`total`、`content_type`、`reused` 字段 | 由上层脚本控制 |

这两个栈没有互相导入；它们都只通过 `env_config.load_zlibrary_env` 读取 `.env`，并通过调用方把代理列表传给传输层。这样设计的目的，是让新的异步路径可以独立演进，同时保留旧 `Zlibrary` 类的现有调用方。

后端在应用生命周期中维护一个进程内状态的 `ZlibClient`。新建或配置指纹变化时，会先调用 `restore_session()` 复用上次留下的身份 cookie；校验接口成功就把当前身份以匿名化形式暴露给前端 `/api/zlib/session`，从而避免每次刷新都触发登录请求。

## 项目结构

```mermaid
graph TB
    subgraph "配置"
        ENV["env_config<br/>load_zlibrary_env"]
    end

    subgraph "后端会话管理"
        SESSION_FILE["output/zlib_session.json"]
        REST["web_api.py<br/>/api/zlib/session"]
    end

    subgraph "新异步客户端"
        CONST["zlibrary_async_const<br/>常量与异常"]
        CLIENT["zlibrary_async.ZlibClient"]
        DOM["zlibrary_async_dom<br/>分页器与解析函数"]
        DIAMWALL["zlibrary_diamwall<br/>挑战页求解"]
        TRANSPORT["zlibrary_transport.Transport<br/>CurlTransport.fetch_binary"]
    end

    subgraph "外部网络"
        ZL["Z-Library 未公开 API"]
    end

    ENV --> CLIENT
    ENV --> REST
    REST --> CLIENT
    CLIENT --> SESSION_FILE
    CLIENT --> CONST
    CLIENT --> DOM
    CLIENT --> TRANSPORT
    DOM --> CONST
    TRANSPORT --> CONST
    TRANSPORT --> DIAMWALL
    TRANSPORT --> ZL
```

**图源**   
- [zlibrary_async.py:30-50](file://zlibrary_async.py#L30-L50)
- [zlibrary_async.py:210-310](file://zlibrary_async.py#L210-L310)
- [web_api.py:90-130](file://web_api.py#L90-L130)
- [web_api.py:567-575](file://web_api.py#L567-L575)

本项目的职责边界比较清晰：`zlibrary_async_const.py` 只提供常量与异常类型；`zlibrary_transport.py` 负责 HTTP 握手、TLS 指纹、挑战重试以及并发二进制下载；`zlibrary_diamwall.py` 是一个纯 Python 挑战解答器；`zlibrary_async_dom.py` 只操作内存中的 HTML；最终 `ZlibClient` 把它们组合成面向业务的搜索、详情、限额、下载历史与下载入口接口，并负责把登录态写入或恢复本地会话文件。

**小节来源**   
- [zlibrary_async.py:1-45](file://zlibrary_async.py#L1-L45)
- [zlibrary_async.py:30-50](file://zlibrary_async.py#L30-L50)
- [zlibrary_transport.py:1-30](file://zlibrary_transport.py#L1-L30)
- [zlibrary_async_const.py:1-20](file://zlibrary_async_const.py#L1-L20)

## 核心组件

### 会话持久化常量与路径：`SESSION_FILE`、`REMIX_COOKIES`、`FALLBACK_DOWNLOAD_DIR`

会话相关文件位于执行目录下的 `output/zlib_session.json`：

| 符号 | 值 | 用途 |
|---|---|---|
| `SESSION_FILE` | `.../output/zlib_session.json` | 存储 `remix_userid` 与 `remix_userkey` |
| `REMIX_COOKIES` | `("remix_userid", "remix_userkey")` | 需要持久化的两项身份 cookie |
| `FALLBACK_DOWNLOAD_DIR` | `.../output/zlibrary` | 未在 `.env` 中配置 download_dir 时的默认落盘目录 |

这三个值都在模块顶层计算，因此不会因重复导入而产生不同路径。`output` 目录只在 `save_session()` 写入前才通过 `mkdir(parents=True, exist_ok=True)` 创建，不存在也不会影响其他功能。

`save_session()` 会从 `self.cookies` 取出这两项 cookie；只要其中任意一项为空字符串或 `None`，就**不写文件**。这样可以避免留下半套凭据——下次恢复时，`restore_session()` 也会用同样的“全部非空”判定做二次校验。写入本身包在 try/except OSError 里，文件系统不可写只是静默降级，不会阻止后续正常登录。

`session_file()` 暴露为静态属性，对外部测试或诊断代码定位会话文件很有帮助；其返回值就是模块级的 `SESSION_FILE` 实例。

**小节来源**   
- [zlibrary_async.py:30-50](file://zlibrary_async.py#L30-L50)
- [zlibrary_async.py:210-240](file://zlibrary_async.py#L210-L240)

### 会话状态描述与匿名化：`_describe_session`

登录后会把 `_describe_session(response.get("transport"))` 的结果赋值给 `self.profile`。该方法只读取 `self.cookies`，产出结构如下：

| 字段 | 含义 |
|---|---|
| `logged_in` | 固定为 `True` |
| `remix_userid` | 用户 ID 原始值 |
| `remix_userkey_present` | `remix_userkey` 是否为非空字符串 |
| `remix_userkey_masked` | `"前四位…(长度 chars)"`；cookie 缺失时为空串 |
| `transport` | 首次请求所使用的通道名，例如 `"curl"` |

完整的 `remix_userkey` **从不被序列化到 JSON 中**。后端 `SECRET_FIELDS` 中还额外声明了 `password`，但客户端 profile 上并不包含它，因此该字段是兜底保护。

前端消费这个对象即可判断账号是否已经登录，而不会收到任何可重放的敏感 token。

**小节来源**   
- [zlibrary_async.py:201-215](file://zlibrary_async.py#L201-L215)
- [web_api.py:88-90](file://web_api.py#L88-L90)

### 会话有效性与恢复流程：`restore_session` 与 `session_alive`

`restore_session()` 仅在**后端重新建立 `ZlibClient` 时**调用一次，不是通用登录函数。它的决策流程为：

```mermaid
flowchart TD
    Start(["进入 restore_session"]) --> Already{"实例已 logged_in?"}
    Already -->|是| ReturnTrue(["直接返回 True"])
    Already -->|否| Exists{"SESSION_FILE 存在?"}
    Exists -->|否| ReturnFalse(["返回 False"])
    Exists -->|是| Load["读 JSON"]
    Load --> Valid{"合法 dict 且两项 cookie 全非空?"}
    Valid -->|否| Cleanup["不清除文件，返回 False"]
    Valid -->|是| Adopt["adopt_cookies 注入 curl"]
    Adopt --> Alive["session_alive() 打 eAPI 主页"]
    Alive --> Status{"alive 返回值"}
    Status -->|True| Describe["设置 profile = _describe_session('session')"]
    Describe --> ReturnAlive(["返回 True，保持已登录"])
    Status -->|None| KeepFile["清空 cookies/profile，保留文件"]
    KeepFile --> ReturnNetwork(["返回 False，按未登录处理"])
    Status -->|False| Logout["logout() 删除会话文件"]
    Logout --> ReturnInvalid(["返回 False"])
```

**图源**   
- [zlibrary_async.py:215-310](file://zlibrary_async.py#L215-L310)

对三类失效的处理差异很重要：

| 情况 | 条件 | 副作用 | 对外表现 |
|---|---|---|---|
| 无效凭据 | `session_alive()` 返回 `False` | `logout()` 删除 `output/zlib_session.json` | `return False` |
| 未知错误 | `session_alive()` 返回 `None` | 仅重置内存标志，**不清文件** | `return False` |
| 成功恢复 | 站点返回有效 profile | 设置 `profile` 并记 `transport="session"` | `return True` |

把网络层面的 503/513、DNS 错误或连接中断归入 `None`，是为了避免“暂时断网导致本地身份永久作废”。此时调用方仍然会走常规登录流程，但下次成功后又会重新写出 `output/zlib_session.json`。

**小节来源**   
- [zlibrary_async.py:215-310](file://zlibrary_async.py#L215-L310)

### 会话存活检测：`session_alive`

`session_alive()` 发起一次 GET `https://{domain}/eapi/user/profile`。判定规则如下：

1. 抛出任何 `ZlibError` 分支，统一返回 `None`，表示这次根本没有问到场站；
2. 解析响应体为 JSON；解析失败时，如果 HTTP 状态是 `429`、`503`、`513` 或 `517`，同样返回 `None`，其余情况视为 `False`；
3. 状态码为 `401` 或 `403` 时直接返回 `False`；
4. 成功时需从 `document["user"]` 或根对象取出至少 `id` 或 `downloads_limit` 之一。

后端 REST 层只把它用于内部有效性检查，不会把这个方法暴露给前端。

**小节来源**   
- [zlibrary_async.py:310-335](file://zlibrary_async.py#L310-L335)

### 登出语义变更：`logout`

`logout()` 现在同时做三件事：

1. 清空 `cookies`；
2. 置空 `profile`；
3. 删除 `output/zlib_session.json`。

删除动作使用 `Path.unlink(missing_ok=True)`，所以即使会话文件已经被删除或权限受限也不会抛错。后端 `/api/zlib/logout` 会等待这段协程完成后，再向浏览器返回当前 `logged_in` 标志。

这意味着：**不再把“清理凭据”和“退出账户”分开处理**。只要服务端仍持有该 session，清除本地文件并不会让远端立即失效；下次重新启动后端时，若会话有效，又会再次加载这份文件。

**小节来源**   
- [zlibrary_async.py:335-345](file://zlibrary_async.py#L335-L345)
- [web_api.py:576-581](file://web_api.py#L576-L581)

### 后端会话装配：`get_zlib_client_for_state`

`lifespan` 回调中创建的 `DownloadManager` 会通过 lambda 调用 `get_zlib_client_for_state`。该函数的关键点：

1. 从 `load_zlibrary_env()` 读取 `proxies`、`email`、`password` 与域名，组成 `fingerprint = (host, email, password, tuple(proxies))`；
2. 若已有 `app.state.zlib_client` 但指纹不同，则关闭旧实例并丢弃引用；
3. 创建新 `ZlibClient(proxies=..., domain=...)` 后，立即 `await client.restore_session()`；
4. 只有会话恢复成功才会让外层继续使用同一实例。

这一顺序保证了“先复用、再发现失效”的行为发生在第一次实际业务请求之前。`login_from_env()` 仍然是普通登录入口，不会被 `restore_session` 自动间接调用。

**小节来源**   
- [web_api.py:90-130](file://web_api.py#L90-L130)
- [zlibrary_async.py:340-348](file://zlibrary_async.py#L340-L348)

### 会话查询端点：`/api/zlib/session`

```mermaid
sequenceDiagram
    participant Browser as "前端"
    participant REST as "/api/zlib/session"
    participant State as "application.state.zlib_client"
    participant Client as "ZlibClient"

    Browser->>REST: GET /api/zlib/session?domain=...
    REST->>State: get_zlib_client(request, domain)
    State->>Client: restore_session()
    alt 上次凭据有效
        Client-->>State: True，profile 已填充
    else 无效或未知错误
        Client-->>State: False，保持未登录
    end
    REST->>Client: profile
    Client-->>REST: 脱敏后的 profile
    REST-->>Browser: {ok: true, logged_in, profile, domain, diagnostics}
```

**图源**   
- [web_api.py:567-575](file://web_api.py#L567-L575)
- [web_api.py:90-130](file://web_api.py#L90-L130)
- [zlibrary_async.py:201-310](file://zlibrary_async.py#L201-L310)

REST 层返回的是 `{logged_in: bool(client.logged_in), profile: client.profile}`，再由 `zlib_view` 统一附加 `domain`、`diagnostics` 与顶层 `ok=True`。由于 profile 经过 `_describe_session` 处理，`remix_userkey_masked` 只会包含前四位及长度。

**小节来源**   
- [web_api.py:567-575](file://web_api.py#L567-L575)

### 常量与异常层：`zlibrary_async_const`

该模块承担三类职责：域名白名单、请求面常量、以及按错误类别划分的异常族。

域名相关常量为 `DEFAULT_DOMAIN = "z-library.sk"` 以及 `DOMAIN_CHOICES = ("z-library.sk", "z-lib.sk", "1lib.sk")`。`normalize_domain` 会把用户输入的完整 URL 剥离协议前缀和尾部斜杠后归一化为小写主机名；不在白名单内时抛出 `ZlibConfigError`。这一校验发生在客户端初始化阶段，因此错误的域不会进入后续请求。

请求路径常量包括登录 `/rpc.php`、个人主页 `/eapi/user/profile`、搜索结果 `/s/{query}`、全文检索 `/fulltext/{query}`、书籍详情 `/book/{id}`、公共书单 `/booklists`、私有书单 `/booklists/my`、下载历史 `/users/downloads` 以及书单图书条目 `/papi/booklist/{list_id}/get-books`。其中下载历史统一使用 `DOWNLOADS_PAGE_PATH` 与 `DOWNLOAD_HISTORY_PATH` 两个同名常量，二者均指向站点的 `/users/downloads`，避免调用方再引用旧的 `/users/dstats.php` 形式。

UA 相关常量设定为 `IMPERSONATE = "chrome124"` 与一个 Chrome 131 User-Agent 字符串；全局超时为 `TIMEOUT_TOTAL = 180.0`。空结果提示文本是 `NO_DOWNLOADS_TEXT = "Downloads not found"` 和 `NO_BOOKLISTS_TEXT = "On your request nothing has been found"`。计数范围由 `MIN_COUNT = 1` 与 `MAX_COUNT = 50` 描述，并由 `clamp_count` 进行夹紧。

异常继承自统一基类 `ZlibError`，它记录原始消息、可选的 `code` 和可选的 `http_status`，并提供 `to_dict()` 用于统一错误序列化。派生类包括：

| 异常类 | code | 典型触发位置 |
|---|---|---|
| `LoginFailed` | `login_failed` | 登录体不是合法 JSON、响应存在 `validationError`、或状态码非 200 |
| `NoProfileError` | `no_profile` | 未先调用 `login` 就调用受保护接口 |
| `ParseFailed` | `parse_failed` | HTML 选择器缺失、JSON 不合法、DOM 字段格式异常、Range 响应越界 |
| `EmptyQueryError` | `empty_query` | `search` 或 `full_text_search` 未提供查询 |
| `NoIdError` | `no_id` | `get_by_id` 缺少书籍 ID、`booklist_books` 缺少书单引用，或缺少下载链接 |
| `ZlibConfigError` | `config_error` | 非法域名、`proxies` 类型、日期类型非法、`page` 类型错误、传输层不支持下载 |
| `ZlibTimeout` | `timeout` | 底层异步任务被取消 |
| `ZlibError` | `zlib_error` | 其他未在子类覆盖的失败 |

此外还定义了 `Extension`、`OrderOptions`、`Language` 三个枚举，用于表示扩展名、排序方式及语言代码。枚举值的字符串形式才是实际拼接到请求上的内容。

**小节来源**   
- [zlibrary_async_const.py:1-100](file://zlibrary_async_const.py#L1-L100)
- [zlibrary_async_const.py:100-200](file://zlibrary_async_const.py#L100-L200)

### 传输层：`zlibrary_transport`

`zlibrary_transport` 暴露了三层协作结构。

`build_proxies` 接收调用方传入的 `proxies`，如果不是 `list` 或 `tuple` 则抛出 `ZlibConfigError`；若第一个元素不带协议前缀也会抛出 `ZlibConfigError`。正常分支以 `{http, https}: first_proxy_url` 的形式交给 curl 会话。模块本身不保存代理地址以外的任何配置。

`CurlTransport` 通过 `AsyncSession(impersonate=..., proxies=..., timeout=...)` 建立带浏览器指纹的长连接。会话懒加载，并支持外部注入 `session_factory`，这有利于测试注入模拟对象。`fetch` 返回统一的字典，包含 `status`、`html`、`cookies` 和 `transport="curl"`。内部 `_absorb` 会把新 cookie 先删除同名项再写入，并以 `domain=host`、`path="/"` 作为 host-only 单条持久化；如果目标存储不支持 `set` 签名，还会回退到无参 `set`。这使得同一 cookie 名称不会被叠加，也避免污染跨域 Cookie 库。

HTTP 503 且页面是挑战页时会走“本地解题 + 最多一次重试”的流程：

1. 通过 `diamwall.is_challenge` 判定；
2. `waf_solved` 计数器递增；
3. 从页面解析出 challenge、cookie 命名与算法；
4. 计算证明并把 token、time cookie 写回会话；
5. 短暂休眠后仅重新发一次同一请求；
6. 无论第二次是否成功，都返回当前状态和 body。

只有状态处于 `(513, 517)` 时才进入浏览器回退。对于非 GET 请求，这类请求直接返回解析错误；`BrowserTransport` 也会显式拒绝非 GET 调用。

`BrowserTransport._read_sync` 是同步实现，通过 `DrissionPage.ChromiumPage` 访问本机 Chrome。所有浏览器调用都由 `asyncio.to_thread` 执行，避免阻塞事件循环。浏览器返回的 cookie 会经过名称与值校验后才合并进结果。

顶层 `Transport` 把两种实现桥接为一个统一接口：默认先用 curl；遇到 513/517 时创建浏览器通道，并且如果浏览器响应附带 cookie，立即把这些 cookie 吸收到 curl 会话中，让后续 curl 调用继续使用这份身份。`name` 属性在从未使用浏览器时返回 `"curl"`，否则返回 `"browser"`。其 `fetch_binary` 只是把调用转发给底层 curl 通道，并在完成后回填 `last_status` 和 `waf_solved`。

#### `CurlTransport.fetch_binary` 的单线程流式下载

`threads=1` 是最小调用路径，保持原有的单一 TCP 连接语义。它会先通过 `_open` 发起 GET 并自动处理可能出现的一次 DiamWall 挑战；拿到响应后检查状态码是否为 200——若不是 200 则释放响应并抛出 `ParseFailed("下载失败 HTTP %s: ...")`，同时携带真实的状态码以便上层定位。随后按 Content-Disposition 与 MIME 推断可能的扩展名，并把后缀附加到临时文件名上。此时仍不知道总字节数，于是从流中取出第一个 chunk 做防护性检查：chunk 以 `<` 开头即认为服务器返回的是 HTML 页面而不是文件，抛出 `ParseFailed("下载入口返回的是页面而不是文件: ...")`，并把已经部分写入的 `.part` 文件丢弃。

真正的落盘使用 `dest.with_name(dest.name + ".part")` 写入临时文件，直到 `finally` 块里关闭响应后，才用 `temp.replace(dest)` 原子替换目标路径。整个流程中任何异常都会通过 `except BaseException` 分支先 `unlink(missing_ok=True)` 清理 `.part` 文件。进度回调 `on_progress(done, total)` 以已写字节数为 `done`、头部 `Content-Length` 为 `total` 反复调用；若服务端不发送长度头，`_content_length(headers)` 返回 0，此时进度信息可用于估算而非精确度量。

#### 多分块下载分支：`_fetch_ranged`、`_fetch_head`、`_fetch_part`、`plan_ranges`、`content_range_total`

当 `threads > 1` 时，`fetch_binary` 转调 `_fetch_ranged(session, url, dest, host, budget, int(threads), on_progress)`，而不再执行上述流式分支。整体流程如下：

1. 调用 `_fetch_head` 发起首段 `Range: bytes=0-1048575` 请求，并同时把首段数据当作文件头部写出。`RANGE_HEAD_WINDOW` 常量取值 `1 << 20`，即 1 MiB，保证 HEAD 窗口足够大以同时探测文件大小和预取可用内容。
2. 期望响应为 `206 Partial Content`，`Content-Range` 形如 `bytes 0-1048575/...`。`content_range_total(span)` 提取尾部的总字节数，若是非数字或 0 则视为无效。
3. 三种失败情形都会抛出带有最终地址的 `ParseFailed`：
   - 状态码不是 206：错误消息包含 `"下载入口不支持分块请求（HTTP %s，Content-Range=%r，最终地址 %s）"`，`response_url(response)` 输出重定向后的真实地址。
   - 首段数据超过 `min(window, total)` 个字节：抛出 `"首段收到了超过请求区间的数据 (%d 字节)"`。
   - 实际收到的字节数不等于 `expected = min(window, total)`：抛出 `"首段只收到 %d 字节，请求区间为 %d"`。
4. 规划剩余区间：把 `total` 交给 `plan_ranges(total, threads)`，得到若干闭区间 `[start, end]`；每个区间先以 `begin = max(start, len(head))` 排除已经被首段覆盖的部分；`begin > end` 的区间被直接跳过，因此短文件不会产生空子任务。
5. 并发派发：对每个待下载区间创建 `asyncio.create_task(self._fetch_part(...))`，再用 `asyncio.gather(*tasks)` 等待。任一任务抛错时，会遍历 `tasks` 取消其余任务，再用 `gather(..., return_exceptions=True)` 汇总失败原因，从而避免僵尸协程持有 socket。
6. 全部成功后 `temp.replace(dest)` 原子落盘。由于 `handle.truncate(total)` 提前占满目标体积，`handle.seek(position)` 可以直接写任意偏移而不产生空洞。

`_fetch_part(session, url, host, handle, start, end, timeout, state, total, on_progress)` 负责单个区间的获取：以 `Range: bytes=start-end` 发起请求；`status != 206` 时报错，消息形如 `"分块 %d-%d 收到 HTTP %s（最终地址 %s）"`；写入过程中每次 `position > end + 1` 即判为超界并抛出 `"分块 %d-%d 收到了超出区间的数据"`；循环结束后要求 `position == end + 1`，不足时抛出 `"分块 %d-%d 只收到 %d 字节"`。每写入一个 chunk 就更新 `state["done"]` 并调用 `on_progress(state["done"], total)`，因此进度回调在多分块模式下会由多个协程并行推进。

**辅助函数说明：**

| 函数/常量 | 签名 | 作用 | 注意事项 |
|---|---|---|---|
| `content_range_total` | `(value) -> int` | 从 `Content-Range` 尾部切分出总字节数，非十进制返回 0 | 用于首段验证总大小，但 0 会被视为非法 |
| `plan_ranges` | `(total, threads) -> list[(int,int)]` | 把文件大小均分成 thread 个闭区间 | `parts = max(1, min(threads, total))`，比线程数多的文件少于分区 |
| `response_url` | `(response) -> str` | 读取 `response.url` 或回退空串 | 供 Range 错误消息报告真实被服务地址 |
| `_fetch_head` | 协程 | 发出首段 Range 并返回 `(bytes, total, headers)` | 本身就是首段下载的等价写法 |
| `_fetch_ranged` | 协程 | 写入 `.part` 并发拼装文件 | 失败时清理 `.part` |
| `_fetch_part` | 协程 | 下载 `bytes=start-end` 并按偏移写入 | 校验 206、上限与下限，并更新共享进度状态 |
| `RANGE_HEAD_WINDOW` | `1 << 20`（1 MiB） | HEAD 窗口大小，兼顾探测与预取 | 不能省略，因为 `bytes=0-0` 会得到 416 |
| `CHUNK_SIZE` | `1 << 16`（64 KiB） | 迭代 chunk 大小 | 同时作用于流式与分块路径 |

分块路径在遇到 200 时不会静默工作：`_fetch_head` 在接收到 `Content-Range` 之前已经做了 206 校验，因此服务器忽略 `Range` 头而返回整个文件的 200 响应同样会抛出 `ParseFailed("下载入口不支持分块请求 …")`。这是有意的设计——如果把整份内容写成不同偏移，只会生成损坏的二进制，所以宁可中断也不产生误导性输出。

#### `fetch_binary` 返回值

| 字段 | 含义 |
|---|---|
| `path` | 最终的磁盘路径（不含 `.part`） |
| `bytes` | 实际写下的字节数；单线程路径来自 `written`，分块路径来自 `state["done"]` |
| `total` | 首次响应的 `Content-Length` 或 `Content-Range` 中的总大小 |
| `content_type` | 首个响应的 `content-type` 首部 |
| `suggested_filename` | 从 `Content-Disposition` 解析出的建议名称 |
| `transport` | `"curl"` |

**小节来源**   
- [zlibrary_transport.py:1-60](file://zlibrary_transport.py#L1-L60)
- [zlibrary_transport.py:60-200](file://zlibrary_transport.py#L60-L200)
- [zlibrary_transport.py:200-430](file://zlibrary_transport.py#L200-L430)
- [zlibrary_transport.py:430-576](file://zlibrary_transport.py#L430-L576)

### 挑战解答：`zlibrary_diamwall`

该模块假设 Z-Library 对受限请求返回 HTML 标题包含 “Checking your browser” 或 “Verifying your browser” 的内容，然后内嵌一段 JavaScript 证明-of-work 脚本。

`is_challenge` 只检查响应头部的较短片段，避免整段解析带来额外开销。

`parse_challenge` 采用“以形状为主”的解析策略：

- 用正则提取长度介于 32~64 位之间的十六进制字符串作为 challenge；
- 首次匹配以 `token=` 结尾的引号串作为 token cookie 名；
- 首次匹配以 `time=` 结尾的引号串作为 time cookie 名；
- 尝试从验证条件 `s[n1] === ... && s[n1 + 0x1] === ...` 中提取目标字节；
- 若源码中存在 SHA-256 标记常量但没有 SHA-1 标记常量，才认定为 SHA-256，其余情况一律按 SHA-1 处理；
- `index` 取 challenge 第一个字符的十六进制数值。

若找不到十六进制 challenge，直接抛出 `ParseFailed`。

`solve` 按选择的哈希算法逐次计算 `challenge + i`，找到符合目标字节的位置即停止。由于浏览器的循环从 0 开始并在命中后立即退出，这个算法返回的 `i` 与浏览器计算结果一致。上限为 4_000_000 次迭代；超出或到达 deadline 时抛出 `ZlibError`。

`solve_page` 把解析、求解、冷却时间补齐和 cookie 生成封装为一步调用，其中 `extra_wait` 会把极短的 PoW 耗时垫高到人可观察的级别，保证 `c_time` 与实际往返时间自洽。

cookie 生成规则固定为两个 host-only 项：`Path=/; Max-Age=600`。

**小节来源**   
- [zlibrary_diamwall.py:1-40](file://zlibrary_diamwall.py#L1-L40)
- [zlibrary_diamwall.py:40-90](file://zlibrary_diamwall.py#L40-L90)
- [zlibrary_diamwall.py:90-141](file://zlibrary_diamwall.py#L90-L141)

### DOM 与分页：`zlibrary_async_dom`

该模块明确声明“所有选择器镜像站点服务器渲染后的标记”，并且“从不打开文件或向工作目录写入”。它主要维护四类数据：

#### 普通书籍词条 `BookItem`

它继承自 `dict`，持有 `mirror`、可选 `transport`、`parsed` 和惰性载入标志。`set_transport` 挂载请求能力；`fetch` 先获取详情页 HTML 再调用 `parse_book_detail`。

#### 基础分页器 `Paginator`

实例字段包括：

| 字段 | 含义 |
|---|---|
| `storage` | 以页码索引每页已装载的结果列表 |
| `page` | 当前页码，从 1 开始 |
| `total` | 服务端返回的总页数；为空时为 0 |
| `result` | 最近一次 `next` / `prev` 切出的结果窗口 |
| `_pos` | 当前窗口起始偏移 |
| `count` | 每次滑动取得的条目数，已由 `clamp_count` 夹紧 |

分页逻辑遵循“延迟加载、按需翻页”的模式：

- `init` 先拉第 1 页；
- `next` 在当前页末尾溢出时才拉下一页，返回 `[pos : pos+count]` 并推进下标；
- `prev` 反向移动下标；回到第 1 页且越界时复位到第 1 页末尾；
- `next_page` 与 `prev_page` 分别负责递增、递减页码并缓存；
- `to_dict` 只复制当前 `result`，不会把整个内存视图导出。

这种设计使两个并发分页器各自维护独立的 `storage`、`page`、`total` 与 `_pos`，互不可见；但同一个分页器实例也不具备多线程安全假设，文档建议每个分页任务使用独立实例。

#### 三种专用分页器

- `SearchPaginator`：按 `_pages_total` 得到的页数维护搜索结果；
- `BooklistPaginator`：按书单卡片列表维护总数；
- `DownloadsPaginator`：下载历史表格不提供总页数，因此 `total` 保持初始值，其 `result` 始终等于整页解析结果。

#### DOM 解析函数

| 函数 | 输入 | 输出 | 关键行为 |
|---|---|---|---|
| `page_html(response, url)` | 传输结果与请求 URL | HTML 字符串 | 状态码不是 200 或 None 时抛 `ParseFailed` |
| `_pages_total(soup)` | BeautifulSoup | 页码整数 | 扫描含 `var pagerOptions` 的 `<script>`，读取 `pagesTotal:` |
| `parse_search_page(html, mirror)` | 结果页 HTML | `{"items": [], "total": int}` | 无 `searchResultBox` 抛错；`notFound` 时仍回填 `total` |
| `parse_book_detail(html, mirror, url)` | 详情页 HTML | 书籍详情字典 | 缺失 `cardBooks` 或 `z-cover` 抛错；不存在下载按钮时不下发 `download_url` |
| `parse_limits_html(html, url)` | 限额页 HTML | 日下载计数 | 缺失 `dstats-info` 或 `d-count` 抛错 |
| `parse_download_history_page(html, mirror)` | 下载历史 HTML | 记录列表 | 包含 `Downloads not found` 时返回空列表 |
| `parse_booklist_page(html, mirror)` | 书单搜索 HTML | `{"items": [], "total": int}` | 包含 `On your request nothing has been found` 时返回空列表 |
| `parse_booklist_books_json(payload, mirror)` | 书单图书 JSON | `{"items": [], "total": int}` | 解析失败抛 `ParseFailed` |

注意 `parse_book_detail` 与 `parse_booklist_books_json` 的返回值均包含 `items` 数组；前者在详情页上额外产出 `url`、`authors`、`description`、`categories`、`categories_url`、`extension`、`size`、`rating` 与可能的 `download_url`。当详情页出现“Unavailable (use tor to download)”字样时，`download_url` 是一个提示字符串而非真实地址。

作者字段的收集发生在 `parse_book_detail` 的定位分支中：先选取 `col-sm-9` 包裹元素，若该容器不存在则回退查找 `class="authors"` 的图标标签；在这两个备选容器中依次遍历所有 `<a>`，把每个作者链接组装为 `{"author": anchor.get_text(strip=True), "author_url": _abs(mirror, anchor.get("href") or "")}` 形式的字典并追加到 `authors` 列表。只有列表非空时才写回 `parsed["authors"]`，因此作者节点缺失的页面不会多出空字段。相对作者路径通过 `_abs` 相对于 `mirror` 补全，绝对 URL（例如 `https://reader.z-library.sk/...``）原样保留。作者在详情页上的顺序与站点标记顺序一致，例如第二个作者的 `author_url` 会是 `%s/authors/%d/<slug>` 形式。

测试 `test_detail_fields_and_download_url` 对上述行为做了断言：`authors[0]["author"]` 为 `"Albert Camus"`，`authors[1]["author_url"]` 为拼接了镜像的 `/authors/2/rogue`，`len(authors)` 为 2。另一个 fixture 中 `col-sm-9` 内只有一个作者 `<a href="/authors/9/yu-hua">余华</a>`，用于覆盖作者数量为 1 的情况。这两处断言共同确认作者链接解析既能产出名称，也能正确填充绝对化的 `author_url`，并且在作者数量变化时保持稳定。

**小节来源**   
- [zlibrary_async_dom.py:1-45](file://zlibrary_async_dom.py#L1-L45)
- [zlibrary_async_dom.py:45-160](file://zlibrary_async_dom.py#L45-L160)
- [zlibrary_async_dom.py:160-260](file://zlibrary_async_dom.py#L160-L260)
- [zlibrary_async_dom.py:260-370](file://zlibrary_async_dom.py#L260-L370)
- [zlibrary_async_dom.py:370-562](file://zlibrary_async_dom.py#L370-L562)
- [tests/test_zlibrary_async_dom.py:201-270](file://tests/test_zlibrary_async_dom.py#L201-L270)

### 业务客户端：`zlibrary_async.ZlibClient`

`ZlibClient` 是异步上下文管理器，构造函数接受 `proxies`、`domain`、`impersonate`、`timeout`、可直接传入的 `transport` 以及 `transport_factory`。`from_env` 动态导入 `env_config.load_zlibrary_env`，并把 `proxies` 和 `domain` 注入到客户端。凭据 **不** 存储在实例上，实例只保留 `cookies`、`profile` 和 `logged_in` 标志。

`diagnostics` 暴露传输类型、是否启用过浏览器、DiamWall 本地解题次数和最后一次状态码。它属于只读观测属性，不产生网络请求。

登录流程如下：

```mermaid
sequenceDiagram
    participant Call as "调用方"
    participant Client as "ZlibClient"
    participant Trans as "Transport"
    participant Curl as "CurlTransport"
    participant Diam as "zlibrary_diamwall"
    participant Site as "Z-Library"

    Call->>Client: await login(email, password)
    Client->>Trans: fetch("/rpc.php", POST)
    Trans->>Curl: _request
    Curl->>Site: 表单登录
    Site-->>Curl: JSON 响应
    Curl-->>Trans: status / html / cookies
    Trans-->>Client: {"status", "html", "cookies"}
    Client->>Client: 解析响应并校验 validationError
    Client->>Client: _describe_session 构建匿名化 profile
    Client->>Client: save_session 写入 output/zlib_session.json
    Client-->>Call: profile
```

**图源**   
- [zlibrary_async.py:201-240](file://zlibrary_async.py#L201-L240)
- [zlibrary_transport.py:100-175](file://zlibrary_transport.py#L100-L175)
- [zlibrary_diamwall.py:40-90](file://zlibrary_diamwall.py#L40-L90)

受保护的 API 通过 `_require_profile` 守卫。具体方法语义如下：

| 方法 | 必需前置 | 主要输入 | 返回值 | 可能抛出的异常 |
|---|------|---|---|---|
| `login(email, password)` | 无 | 邮箱和密码 | 登录后 profile 字典 | `LoginFailed` |
| `login_from_env(env_path)` | `.env` 中存在 email/password | `.env` 路径 | profile 字典 | `LoginFailed`、配置解析异常 |
| `logout()` | 无 | 无 | 无 | 无 |
| `search(q, exact, from_year, to_year, lang, extensions, count)` | 已登录 | 查询串、过滤条件、页大小 | `SearchPaginator` | `NoProfileError`、`EmptyQueryError`、`ZlibConfigError` |
| `full_text_search(q, exact, phrase, words, ...)` | 已登录 | 全文查询模式、过滤条件、页大小 | `SearchPaginator` | `NoProfileError`、`EmptyQueryError`、`ZlibConfigError` |
| `get_by_id(book_id)` | 无 | 书籍 ID | 详情字典 | `NoIdError`、`ParseFailed` |
| `get_limits()` | 已登录 | 无 | 日下载限制字典 | `ParseFailed` |
| `download_history(page, date_from, date_to)` | 已登录 | 页码与可选区间 | `DownloadsPaginator` | `NoProfileError`、`ZlibConfigError` |
| `search_public_booklists(q, count, order)` | 已登录 | 搜索词、页大小、排序 | `BooklistPaginator` | `NoProfileError`、`ZlibConfigError` |
| `search_private_booklists(q, count, order)` | 已登录 | 同上 | `BooklistPaginator` | `NoProfileError`、`ZlibConfigError` |
| `booklist_books(list_ref, page)` | 已登录 | 书单引用与页码 | `{"items", "total", "page"}` | `NoProfileError`、`NoIdError`、`ParseFailed` |
| `download_book(link, dest_dir=None, filename_hint="", authors=None, on_progress=None, threads=1)` | 已登录 | 下载链接或令牌 | 下载结果字典 | `NoProfileError`、`NoIdError`、`ZlibConfigError` |
| `set_download_dir(directory)` | 无 | `str` 或 `Path` | 无 | 无 |
| `restore_session()` | 无 | 无 | `bool`，true 表示会话恢复成功 | `OSError`、`ValueError`（只发生在会话文件读写阶段） |
| `session_alive()` | 无 | 无 | `True` / `False` / `None` | 只包装 `ZlibError` 返回 `None` |
| `save_session()` | 无 | 无 | 无 | `OSError`（被忽略） |

`search` 会先把 `q` 进行 URL 编码，再通过 `_append_filters` 拼接 `&yearFrom=`、`&yearTo=`、`&languages[]=` 和 `&extensions[]=` 参数。`from_year` / `to_year` 必须完全由数字组成，否则抛 `ZlibConfigError`；`lang` 和 `extensions` 必须是序列，否则抛 `ZlibConfigError`。

`full_text_search` 要求 `words` 或 `phrase` 至少指定一个，短语模式还要求查询串至少拆出两个单词；违反任一条都会抛 `ZlibConfigError`。

`get_limits` 优先调用 eAPI 个人主页端点。如果 eAPI 返回的不是合法 JSON 或关键字段缺失，会回退到下载页面的 HTML 解析，并在结果中附加 `"source": "html"`；eAPI 路径成功时会携带 `"source": "eapi"`。

`booklist_books` 直接从引用中取出最后一个路径段的倒数第二段作为 list_id，构造 `/papi/booklist/{id}/get-books/{page}`。该方法只返回带绝对地址的下载链接字符串，不会对这些地址发起下载请求。

下载历史方法 `download_history` 目前的行为要点：

1. 入参类型为 `page: int = 1`、`date_from: date = None`、`date_to: date = None`。非 `int` 的 `page` 会抛 `ZlibConfigError("page must be an int")`；`date_from` / `date_to` 若不是 `datetime.date` 也不是 `None` 时会抛 `ZlibConfigError("date_from/date_to must be datetime.date")`。
2. 日期仅当 **两端都存在** 时才拼接区间；任一端的 `YYYY-MM-DD` 字符串都会被当作无效输入直接报错，不会回退到两位年份形式。
3. 未同时提供两端时，URL 会带上 `&date_from=&date_to=` 占位参数，而不是省略参数或拼接单边值。这一语义由测试 `test_single_date_is_treated_as_no_range` 保证：传单个 `date_from` 后 URL 不含该日期，且不改变分页结果集。
4. 拼接后使用的路径是常量 `DOWNLOAD_HISTORY_PATH`，其值为 `/users/downloads`，与站点当前提供的页面一致；`DOWNLOADS_PAGE_PATH` 也复用相同值，保证限额回退与历史查询访问同一宿主页面。
5. 页码通过 `max(1, page)` 归一化，然后交给 `DownloadsPaginator` 并调用 `paginator.init()` 完成第 1 页加载（即使调用方已经指明 `page=2`，也会由分页器自身发起第一页请求后再切换到目标页）。

上述断言覆盖了：

| 测试方法 | 断言目标 |
|---|---|
| `test_download_history_parses_rows` | 以 fixture 的 `HISTORY_HTML` 挂到 `/users/downloads`，`page=2` 时 `paginator.result` 得到 `["局外人", "鼠疫"]` |
| `test_download_history_validates_arguments` | `page` 传字符串、`date_from` 传字符串、`date_to` 传布尔均抛 `ZlibConfigError` |
| `test_download_history_accepts_dates` | 两端日期同时传入时 URL 包含 `date_from=2026-01-02` 与 `date_to=2026-02-03`，且路径为 `/users/downloads` |
| `test_single_date_is_treated_as_no_range` | 只传 `date_from` 或只传 `date_to` 时 URL 形如 `date_from=&date_to=`，且原日期不出现在 URL 中 |

#### `download_book` 行为

`download_book(link, dest_dir=None, filename_hint="", authors=None, on_progress=None, threads=1)` 负责把书的实际文件下载到磁盘，与 `booklist_books` 仅返回地址字符串有本质区别。其行为要点如下：

1. `link` 可以是完整的 `/dl/...` 地址，也可以是裸下载令牌；后者会被拼接为 `{self.mirror}/dl/{link}`。空的 `link` 抛 `NoIdError("No download link provided.")`。
2. 目标是 `{dest_dir}/{book_filename(title, authors)}`；`title` 来自 `filename_hint` 或 URL 最后一段的 `unquote` 结果。
3. 若同名文件已存在，直接返回复用结果：`{"path": ..., "bytes": size, "total": size, "reused": True, "transport": None, "content_type": ""}`，并只调用一次 `on_progress(size, size)`，不重复请求网络。
4. 若底层传输没有 `fetch_binary` 方法，立即抛 `ZlibConfigError("当前传输层不支持文件下载")`。这是新增 API 时的防护钩子。
5. 真正下载时使用 `timeout=max(self.timeout, 600.0)`，保证下载不会因搜索/解析阶段的短时间超时而中断。
6. 下载完成时把 `reused` 置为 `False` 并与传输层结果一起返回。

`set_download_dir(directory)` 设置默认落盘目录，供 `download_book` 在 `dest_dir=None` 时使用。测试 `test_download_writes_into_the_configured_directory` 以 fixture 的 `BinaryTransport.fetch_binary` 验证：最终 `outcome["path"]` 以令牌名 `abc123` 结尾，`bytes` 为 15，且 `reused` 为 `False`。

线程参数经由 `transport.fetch_binary(url, target, timeout=..., on_progress=on_progress, threads=threads)` 透传到传输层。测试 `test_thread_count_is_forwarded_to_the_transport` 断言：默认 `threads=1`；显式传入 `threads=9` 时，fixture 记录的 `transport.threads` 为 9；两次调用的 BIN 请求 URL 都与预期一致。

```mermaid
flowchart TD
    Entry(["download_book"]) --> CheckLink{"link 为空?"}
    CheckLink -->|是| Error1["抛出 NoIdError"]
    CheckLink -->|否| Normalize["规范化 URL，补全 mirror/dl/ 前缀"]
    Normalize --> BuildTarget["构建 book_filename(title, authors) 目标"]
    BuildTarget --> Exists{"同名文件已存在?"}
    Exists -->|是| Reuse["on_progress(size, size) 并返回 reused=True"]
    Exists -->|否| HasBinary{"传输层含 fetch_binary?"}
    HasBinary -->|否| Error2["抛出 ZlibConfigError('当前传输层不支持文件下载')"]
    HasBinary -->|是| Fetch["await fetch_binary(timeout=max(timeout,600), on_progress, threads)"]
    Fetch --> Branch{"threads > 1?"}
    Branch -->|否| Stream["单连接流式下载"]
    Branch -->|是| Ranged["head 探窗 + plan_ranges 并发下载 + .part 合并"]
    Stream --> Done(["返回 path/bytes/total/content_type"])
    Ranged --> Done
    Reuse --> Done
    Error1 --> Done
    Error2 --> Done
```

**图源**   
- [zlibrary_async.py:348-395](file://zlibrary_async.py#L348-L395)
- [zlibrary_transport.py:200-330](file://zlibrary_transport.py#L200-L330)

**小节来源**   
- [zlibrary_async.py:201-395](file://zlibrary_async.py#L201-L395)
- [tests/test_zlibrary_async.py:391-445](file://tests/test_zlibrary_async.py#L391-L445)
- [tests/test_zlibrary_async.py:272-306](file://tests/test_zlibrary_async.py#L272-306)

## 架构总览

下图展示一个典型的端到端请求流：环境变量经 `load_zlibrary_env` 进入 `ZlibClient`，随后交给 `Transport`，再由 curl 或本地浏览器完成实际网络访问。后端会话在应用启动时重建并尝试恢复。

```mermaid
graph LR
    ENV[".env<br/>env_config.load_zlibrary_env"]
    STATE["FastAPI application.state"]
    CLIENT["ZlibClient"]
    TRANS["Transport"]
    CURL["CurlTransport"]
    BROWSE["BrowserTransport"]
    WALL["zlibrary_diamwall"]
    SITE["Z-Library"]
    SESSION["output/zlib_session.json"]

    ENV --> STATE
    STATE --> CLIENT
    CLIENT --> SESSION
    CLIENT --> TRANS
    TRANS --> CURL
    TRANS --> BROWSE
    CURL --> WALL
    WALL --> CURL
    CURL --> SITE
    BROWSE --> SITE
```

**图源**   
- [zlibrary_async.py:30-50](file://zlibrary_async.py#L30-L50)
- [zlibrary_async.py:215-310](file://zlibrary_async.py#L215-L310)
- [web_api.py:90-130](file://web_api.py#L90-L130)
- [zlibrary_transport.py:220-256](file://zlibrary_transport.py#L220-L256)
- [zlibrary_diamwall.py:40-90](file://zlibrary_diamwall.py#L40-L90)

### 后端会话装配时序

```mermaid
sequenceDiagram
    participant App as "应用 lifespan / 请求"
    participant Factory as "get_zlib_client_for_state"
    participant Client as "ZlibClient"
    participant Session as "output/zlib_session.json"
    participant Site as "Z-Library /eapi/user/profile"

    App->>Factory: 创建或复用 ZlibClient
    alt 已有实例且配置指纹变化
        Factory->>Client: close()
    end
    Factory->>Client: new ZlibClient(proxies, domain)
    Factory->>Client: restore_session()
    Client->>Session: read if exists
    alt 文件不成套
        Client-->>Factory: False
    else 凭据完整
        Client->>Site: eAPI 个人主页
        Site-->>Client: user 或非 4xx 响应
        alt 有效
            Client->>Client: profile = _describe_session("session")
            Client-->>Factory: True
        else 明确过期
            Client->>Client: logout() 删除会话文件
            Client-->>Factory: False
        else 网络/5xx
            Client->>Client: 仅清空内存标志
            Client-->>Factory: False
    end
```

**图源**   
- [web_api.py:90-130](file://web_api.py#L90-L130)
- [zlibrary_async.py:215-335](file://zlibrary_async.py#L215-L335)

### 下载防护处理流程图

```mermaid
flowchart TD
    Start["发出 HTTP 请求"] --> Status["读取状态码与响应体"]
    Status --> Challenge{"状态为 503<br/>且是挑战页?"}
    Challenge -->|否| ReturnCurl["返回 curl 响应"]
    Challenge -->|是| Solve["解析挑战并计算证明"]
    Solved{"本地求解成功?"}
    Solved -->|否| Fail["抛出 ParseFailed"]
    Solved -->|是| Retry["写入 host-only cookie 后重试一次"]
    Retry --> ReturnRetry["返回重试后的状态与正文"]
    ReturnCurl --> End(["结束"])
    Fail --> End
    ReturnRetry --> End
```

**图源**   
- [zlibrary_transport.py:100-175](file://zlibrary_transport.py#L100-L175)
- [zlibrary_diamwall.py:40-115](file://zlibrary_diamwall.py#L40-L115)

### 浏览器回退流程图

```mermaid
flowchart TD
    CurlFetch["CurlTransport.fetch"] --> CurlStatus{"状态为 513 或 517?"}
    CurlStatus -->|否| CurlDone["返回 curl 结果"]
    CurlStatus -->|是| Method{"是否为 GET?"}
    Method -->|否| Block["抛出 ParseFailed"]
    Method -->|是| Create["创建 BrowserTransport"]
    Create --> Read["同步请求本机 Chrome"]
    Read --> Cookies{"浏览器返回 cookie?"}
    Cookies -->|是| Absorb["吸收到 curl 会话"]
    Cookies -->|否| UseBrowser["直接使用浏览器响应"]
    Absorb --> Done["返回结果"]
    UseBrowser --> Done
    CurlDone --> End(["结束"])
    Block --> End
    Done --> End
```

**图源**   
- [zlibrary_transport.py:220-256](file://zlibrary_transport.py#L220-L256)

### 多分块下载时序

```mermaid
sequenceDiagram
    participant Client as "ZlibClient.download_book"
    participant T as "Transport/CurlTransport"
    participant H as "_fetch_head"
    participant P as "plan_ranges"
    participant F as "_fetch_part × N"
    participant Site as "Z-Library"

    Client->>T: fetch_binary(url, dest, timeout=..., on_progress, threads)
    T->>T: 检查 threads > 1
    T->>H: 发起 Range: bytes=0-1048575
    H->>Site: GET + Range
    Site-->>H: 206 Partial Content + Content-Range
    H->>H: content_range_total() 校验总量
    H->>H: 校验首段越界与长度
    H-->>T: head_bytes, total, headers
    T->>P: plan_ranges(total, threads)
    P-->>T: [(start,end), ...]
    loop 对每个 begin ≤ end 的区间
        T->>F: asyncio.create_task(_fetch_part)
        F->>Site: GET + Range: bytes=begin-end
        Site-->>F: 206 + body
        F->>T: 更新 state["done"] 并 on_progress
    end
    T->>T: temp.replace(dest)
    T-->>Client: {path, bytes, total, ...}
```

**图源**   
- [zlibrary_transport.py:200-330](file://zlibrary_transport.py#L200-L330)
- [zlibrary_transport.py:330-430](file://zlibrary_transport.py#L330-L430)

## 详细组件分析

### 模块依赖方向

```mermaid
graph LR
    CONST["zlibrary_async_const"]
    DIAMWALL["zlibrary_diamwall"]
    DOM["zlibrary_async_dom"]
    TRANSPORT["zlibrary_transport"]
    CLIENT["zlibrary_async"]

    CONST --> TRANSPORT
    CONST --> DOM
    CONST --> CLIENT
    CONST --> DIAMWALL
    DIAMWALL --> TRANSPORT
    DOM --> CONST
    TRANSPORT --> CONST
    TRANSPORT --> DIAMWALL
    CLIENT --> CONST
    CLIENT --> DOM
    CLIENT --> TRANSPORT
```

**图源**   
- [zlibrary_async_const.py:1-20](file://zlibrary_async_const.py#L1-L20)
- [zlibrary_transport.py:1-30](file://zlibrary_transport.py#L1-L30)
- [zlibrary_async_dom.py:1-30](file://zlibrary_async_dom.py#L1-L30)
- [zlibrary_async.py:1-45](file://zlibrary_async.py#L1-L45)

依赖层次很浅：`zlibrary_async_const.py` 是叶子节点；`zlibrary_diamwall.py` 只依赖常量；`zlibrary_transport.py` 在运行时动态导入 `curl_cffi` 和 `DrissionPage`；`zlibrary_async_dom.py` 只依赖 BeautifulSoup 和常量；`zlibrary_async.py` 聚合全部功能，但仍通过局部导入解析 `json`。

### `ZlibClient` 与分页对象的关系

```mermaid
classDiagram
    class ZlibClient {
        +str domain
        +str mirror
        +float timeout
        +dict cookies
        +dict profile
        +bool logged_in
        +from_env(env_path)
        +diagnostics dict
        +transport Transport
        +session_file Path
        +login(email, password)
        +logout()
        +restore_session bool
        +session_alive bool|int
        +save_session void
        +search(q, ...)
        +full_text_search(q, ...)
        +get_by_id(book_id)
        +get_limits()
        +download_history(page, ...)
        +search_public_booklists(q, ...)
        +search_private_booklists(q, ...)
        +booklist_books(list_ref, page)
        +download_book(link, dest_dir, filename_hint, authors, on_progress, threads)
        +set_download_dir(dir)
    }

    class Paginator {
        +str url
        +int count
        +dict storage
        +int page
        +int total
        +list result
        +int _pos
        +init()
        +fetch_page() str
        +next() list
        +prev() list
        +next_page()
        +prev_page()
        +to_dict() dict
    }

    class SearchPaginator
    class BooklistPaginator
    class DownloadsPaginator
    class BookItem {
        +dict parsed
        +set_transport(transport)
        +fetch() dict
    }
    class BooklistItem {
        +str _feed_url
        +dict parsed
        +set_transport(transport)
        +fetch() dict
        +fetch_page() str
        +next() list
        +next_page()
        +to_dict() dict
    }

    class Transport {
        +str name
        +int last_status
        +int waf_solved
        +bool used_browser
        +fetch(url, method, data, headers)
        +fetch_binary(url, dest, timeout, on_progress, threads)
        +close()
    }
    class CurlTransport {
        +str name
        +fetch(...)
        +fetch_binary(...)
        +_fetch_ranged(...)
        +_fetch_head(...)
        +_fetch_part(...)
        +close()
    }
    class BrowserTransport {
        +str name
        +fetch(...)
        +_read_sync(...)
        +close()
    }

    Paginator <|-- SearchPaginator
    Paginator <|-- BooklistPaginator
    Paginator <|-- DownloadsPaginator
    ZlibClient --> Transport : "持有"
    ZlibClient --> Paginator : "创建并缓存"
    Transport --> CurlTransport : "封装"
    Transport --> BrowserTransport : "按需创建"
    CurlTransport --|> Transport
    BrowserTransport --|> Transport
    SearchPaginator --> BookItem : "解析"
    BooklistPaginator --> BooklistItem : "解析"
    BooklistItem --> BookItem : "预载预览"
```

**图源**   
- [zlibrary_async.py:60-160](file://zlibrary_async.py#L60-L160)
- [zlibrary_async.py:201-310](file://zlibrary_async.py#L201-L310)
- [zlibrary_async_dom.py:370-562](file://zlibrary_async_dom.py#L370-L562)
- [zlibrary_transport.py:60-180](file://zlibrary_transport.py#L60-L180)

### 搜索与详情页解析时序

```mermaid
sequenceDiagram
    participant Call as "调用方"
    participant Client as "ZlibClient"
    participant Page as "SearchPaginator"
    participant Dom as "DOM 解析"
    participant Trans as "Transport"
    participant Site as "Z-Library"

    Call->>Client: search(q, count)
    Client->>Client: _require_profile
    Client->>Page: __init__(url, count, transport, mirror)
    Client->>Page: init()
    Page->>Trans: fetch(".../s/q?page=1")
    Trans->>Site: 搜索结果
    Site-->>Trans: HTML
    Trans-->>Page: 结果
    Page->>Dom: parse_search_page(html, mirror)
    Dom-->>Page: items + total
    Client->>Page: next()
    Page-->>Call: 第一页结果
    Call->>Page: next()/prev()
    Page-->>Call: 窗口结果
```

**图源**   
- [zlibrary_async.py:201-240](file://zlibrary_async.py#L201-L240)
- [zlibrary_async_dom.py:80-160](file://zlibrary_async_dom.py#L80-L160)
- [zlibrary_async_dom.py:370-460](file://zlibrary_async_dom.py#L370-L460)

### 详情页解析流程

```mermaid
flowchart TD
    Entry(["parse_book_detail"]) --> FindWrap["定位 cardBooks 包裹"]
    FindWrap --> WrapOK{"包裹存在?"}
    WrapOK -->|否| Error1["抛出 ParseFailed"]
    WrapOK -->|是| FindCover["定位 z-cover"]
    FindCover --> CoverOK{"封面标签存在?"}
    CoverOK -->|否| Error2["抛出 ParseFailed"]
    CoverOK -->|是| Authors["扫描作者链接"]
    Authors --> Title["读取 title 字段"]
    Title --> Image["抓取 image 类图片"]
    Image --> Desc["定位 bookDescriptionBox"]
    Desc --> Details["解析 year/edition/publisher/language/ISBN/categories/file/rating"]
    Details --> Button{"是否存在下载按钮?"}
    Button -->|是| SetUrl["生成绝对 download_url"]
    Button -->|否| Skip["不包含 download_url"]
    SetUrl --> Exit(["返回详情字典"])
    Skip --> Exit
    Error1 --> Exit
    Error2 --> Exit
```

**图源**   
- [zlibrary_async_dom.py:140-210](file://zlibrary_async_dom.py#L140-L210)

### 作者链接解析分支

详情页的作者区域原本依赖固定的 `col-sm-9` 布局容器。变更之后，解析函数改为“优先取 `col-sm-9`，失败时回退到 `class="authors"` 的 `<i>` 标签”，并对两种容器内的全部 `<a>` 逐个构造 `{"author": "...", "author_url": _abs(mirror, href)}` 对象。作者对象以数组形式写入 `parsed["authors"]`，因此上层只需消费列表，无需关心站点改用哪种容器。

| 容器形态 | 选择表达式 | 产出 | 用例 |
|---|---|---|---|
| `col-sm-9` 存在 | `wrap.find("div", {"class":"col-sm-9"})` | 按标记序产出的作者对象数组 | 常规详情页 |
| `col-sm-9` 缺失、`i.authors` 存在 | `soup.find("i", {"class":"authors"})` | 同样形式，但通常只有一个作者 | 布局变化场景 |
| 两者都不存在 | — | `parsed` 不设置 `authors` 键 | 作者被隐去的页面 |
| 存在但无 `<a>` | — | `authors` 列表为空，同样不写入 `authors` | 防冗余字段 |

`_abs` 会检测 `href` 是否已是绝对 URL；像读者跳转链接这类 `https://reader.z-library.sk/read/xyz` 会原样保留，不以 `mirror` 前缀再次修饰。作者名通过 `get_text(strip=True)` 取得，`author_url` 中的 slug 使用 `unquote` 后的值，例如 fixture 里的 `%20Rogue%20Name` 在链接层面保持原样。

测试 `test_detail_fields_and_download_url` 对双作者分支断言了名称与第二条作者的 `author_url`，另一处 fixture 对单作者分支断言了 `name` 与 `download_url`。两者结合确认了 `col-sm-9` 路径在作者数量为 1 与 2 时都能产出正确的 `author` / `author_url` 数组。

### 下载历史的 URL 构建与时序

```mermaid
sequenceDiagram
    participant Call as "调用方"
    participant Client as "ZlibClient"
    participant Range as "区间判断"
    participant Page as "DownloadsPaginator"
    participant Trans as "Transport"
    participant Site as "Z-Library"

    Call->>Client: download_history(page, date_from?, date_to?)
    Client->>Client: _require_profile
    Client->>Client: 校验 page 为 int
    Client->>Client: 校验 date_from/date_to 为 date 或 None
    alt 两端都已提供
        Range->>Range: span = "&date_from=YYYY-MM-DD&date_to=YYYY-MM-DD"
    else 仅一端或均未提供
        Range->>Range: span = "&date_from=&date_to="
    end
    Client->>Page: new(url + span.lstrip("&"), 10)
    Client->>Page: paginator.page = max(1, page)
    Client->>Page: await init()
    Page->>Trans: fetch(DOWNLOAD_HISTORY_PATH + "?" + span)
    Trans->>Site: 下载历史页面
    Site-->>Trans: HTML
    Trans-->>Page: 结果
    Client->>Client: _attach(paginator) 绑定 transport
    Client-->>Call: DownloadsPaginator
```

**图源**   
- [zlibrary_async.py:395-430](file://zlibrary_async.py#L395-L430)
- [zlibrary_async_const.py:20-30](file://zlibrary_async_const.py#L20-L30)
- [tests/test_zlibrary_async.py:272-306](file://tests/test_zlibrary_async.py#L272-306)

### 后端会话查询路由

```mermaid
flowchart TD
    GET["GET /api/zlib/session"] --> View["zlib_view"]
    View --> Runner["获取 ZlibClient"]
    Runner --> Restore{"配置指纹与新实例?"}
    Restore -->|是| Rebuild["close + new + restore_session"]
    Restore -->|否| Share["复用 app.state 中的实例"]
    Rebuild --> Profile["读取 client.profile"]
    Share --> Profile
    Profile --> Envelope["附加 domain 与 diagnostics"]
    Envelope --> JSON["返回 {ok: true, logged_in, profile}"]
```

**图源**   
- [web_api.py:90-130](file://web_api.py#L90-L130)
- [web_api.py:567-575](file://web_api.py#L567-L575)

## 依赖关系分析

| 模块 | 直接外部依赖 | 本仓库间接依赖 |
|---|---|---|
| `zlibrary_async_const` | `enum.Enum` | 无 |
| `zlibrary_diamwall` | `hashlib`、`re`、`time` | `zlibrary_async_const.ParseFailed`、`ZlibError` |
| `zlibrary_transport` | `asyncio`、`pathlib.Path`、`urllib.parse.{unquote,urlparse}`、`re` | `zlibrary_async_const`、`zlibrary_diamwall`、`curl_cffi.requests`、`DrissionPage` |
| `zlibrary_async_dom` | `bs4.BeautifulSoup`、`urllib.parse.quote` | `zlibrary_async_const.clamp_count`、`ParseFailed` |
| `zlibrary_async` | `datetime.date`、`urllib.parse.quote`、`pathlib.Path`、`json` | `env_config`（运行时）、`zlibrary_async_const`、`zlibrary_async_dom`、`zlibrary_transport` |
| `web_api` | `fastapi`、`pydantic`、`contextlib.asynccontextmanager` | `zlibrary_async.ZlibClient`、`Zlibrary`、`zlibrary_download_manager`、`env_config` |

`curl_cffi` 和 `DrissionPage` 均在运行时才真正 import，这意味着导入这两个模块并不必然导致浏览器组件可用。`Transport.close()` 会对 curl 会话安全关闭，而对浏览器通道调用 `close`，而 `BrowserTransport.close` 返回 `None`；`ChromiumPage.quit()` 则在 `_read_sync` 的 `finally` 块中确保释放。

`Proxy` 配置由外层 `.env` 决定，经过 `env_config.load_zlibrary_env` 后变成 `proxies` 列表，再由 `build_proxies` 转换为 curl 所需的 `{http, https}` 字典。传输层不持久化代理地址。

**小节来源**   
- [zlibrary_transport.py:1-40](file://zlibrary_transport.py#L1-L40)
- [zlibrary_async.py:120-160](file://zlibrary_async.py#L120-L160)
- [web_api.py:1-40](file://web_api.py#L1-L40)

## 与旧同步栈的职责对照

`Zlibrary.py` 提供以 `Zlibrary` 为名的异步类，但它的认证模型允许直接传入 `remix_userid` 和 `remix_userkey`，并把凭据存放在实例属性上。`zlibrary_runtime.py` 的 `load_zlibrary_auth` 先用临时客户端登录取得令牌，再由 `create_zlibrary_client` 用令牌重建客户端。

| 职责 | 新异步客户端 | 旧栈 |
|---|---|---|
| 常量与 URI | `zlibrary_async_const` 集中管理路径与 UA | 分散在 `Zlibrary.py` 与各脚本中 |
| 认证模型 | 仅 `email` / `password`；凭据不存实例 | 支持 `email` + `password` 与显式 `remix_userkey` |
| TLS 指纹 | curl_cffi，默认 `chrome124` | 同样使用 curl_cffi `AsyncSession` |
| 503 挑战 | 自动本地求解并重试 | 由上层重试策略控制 |
| 513/517 拦截 | 通过 DrissionPage 回退到本机 Chrome | 无对应回退 |
| DOM 解析 | `zlibrary_async_dom`，仅操作内存 HTML | `Zlibrary.py` 中做 JSON/HTML 字段映射 |
| 分页 | 三种分页器 + `storage/page/total/_pos` | 由调用方手动拼装 `?page=` |
| 限额 | eAPI 优先、HTML 回退 | 需查阅旧端点返回值 |
| 清单 | 公共/私有清单 + 图书 JSON 流 | 通常通过其他脚本与 API |
| 下载行为 | `download_book` 落盘并返回 `{path, bytes, total, content_type, suggested_filename, reuse, transport}` | 由 `zlibrary_runtime` 调用方的下载流程决定 |
| 下载 API | `download_book(link, dest_dir, filename_hint, authors, on_progress, threads)` | 无等效方法 |
| 配置读取 | `from_env` 调用 `load_zlibrary_env` | `zlibrary_runtime` 也调用 `load_zlibrary_env` |
| 下载历史路径 | `/users/downloads` | 曾通过 `/users/dstats.php` 等旧形态 |
| 下载历史日期格式 | ISO `YYYY-MM-DD` | 旧实现使用两位年份 `YY-MM-DD` |
| 作者解析 | `col-sm-9` 优先、`i.authors` 回退，`authors` 为对象数组 | 详情页中按 JSON 字段映射 |
| 会话持久化 | `output/zlib_session.json`，仅存两项身份 cookie | 无等价机制，依赖 `.env` 中的明文凭据 |

重要区别在于：新客户端的 `login` 只从登录响应里读取 cookie，不保存 `email` / `password`；旧的 `Zlibrary` 会把 `email`、`name`、`kindle_email`、`remix_userid`、`remix_userkey` 直接写在实例上。因此两套栈不能通过共享实例互相复用身份。

此外，`Zlibrary` 的 `_fold_proxies` 会在非 `list` / `tuple` 时抛出 `ValueError`，而新栈的 `build_proxies` 抛出 `ZlibConfigError`。这是调用方在迁移时需要特别注意的类型差异。

**小节来源**   
- [Zlibrary.py:1-120](file://Zlibrary.py#L1-L120)
- [zlibrary_runtime.py:1-58](file://zlibrary_runtime.py#L1-L58)
- [zlibrary_async.py:60-150](file://zlibrary_async.py#L60-L150)

## 性能考虑

1. **会话复用**。`CurlTransport` 创建一次性 `AsyncSession`，同一客户端内的多次请求复用 TCP 和协商过的 TLS。频繁创建/销毁会话会增加握手成本。
2. **懒加载**。curl 会话、浏览器实例、`Json.loads` 都在首次使用时才加载。这对单元测试友好，也能避免无关依赖占用启动时间。
3. **分页窗口**。分页器不会一次性把所有页塞进内存，而是用 `storage[page]` 做单页缓存，并用 `_pos` 做滑动窗口。多页并发翻页时，只要分页器实例不同，`storage` 就互不可见。
4. **单次重试**。503 挑战成功后只重放一次请求，不再递归探测。PoW 上限为 4_000_000 次哈希，极端情况下可能占用较长 CPU 时间。
5. **浏览器回退代价**。DrissionPage 启动本机 Chrome 属于同步阻塞 I/O，会通过 `to_thread` 隔离事件循环，但不应在高并发场景串行化。需要频繁遇到 513/517 时应优先解决 curl 层的挑战。
6. **超时粒度**。全局超时来自 `TIMEOUT_TOTAL`，既作用于 curl 的 socket-level timeout，也传给浏览器页面加载等待；`download_book` 强制至少 600 秒，避免因搜索阶段的短超时中断长连接。
7. **内存边界**。DOM 解析只处理 `response["html"]` 字符串；分页器也不会批量拉取所有页。大规模批量拉取应控制 `count`，避免 `result` 切片和 `to_dict` 拷贝放大内存。
8. **分块下载的并发度**。**`plan_ranges(total, threads)` 的实际线程数上限受文件大小约束**：`parts = max(1, min(threads, total))`，小于 `threads` 的文件会产生更少的分区。超大文件按 `ceil(total / parts)` 近似均分，尾部区间可能略短。
9. **IO 竞争**。多个 `_fetch_part` 并发写入同一个已 truncate 的目标文件，靠 `handle.seek(position)` 精确定位偏移，因此不会出现交错覆盖问题；但它们共享一个 socket 池，过多分区可能造成连接风暴。建议在调用方根据带宽与后端能力调节 `threads`，而不是盲目设为很大。
10. **`.part` 文件与原子替换**。两种路径都先写 `dest.name + ".part"`，成功后才 `replace` 目标文件。单线程分支会在任何异常后卸载 `.part`，分块分支在全部收集到异常后一并清理，因此失败时不会留下半成品。
11. **进度精度**。单线程路径用 `Content-Length` 作为 `total`，分块路径用 `Content-Range` 中的总大小；若服务器都不发这两项头部，`total` 为 0，进度回调仍可反映 `done` 累积量。
12. **取消安全性**。`asyncio.gather(*tasks)` 抛错后会逐个 `task.cancel()` 其余任务，再用 `return_exceptions=True` 汇总结果，防止僵尸协程继续持有 Range 连接。
13. **作者节点遍历成本**。详情页作者分支只扫描一层容器下的 `<a>` 标签，复杂度与作者个数线性相关，不涉及深层 DOM 递归，在绝大多数详情页上是常数级开销。
14. **会话文件 I/O 成本**。`save_session()` 只在**登录成功时**写入一次，`restore_session()` 只在后端创建客户端时调用一次；两者都不属于热路径，而且写操作会先 `mkdir(parents=True, exist_ok=True)` 再 `write_text`，失败也被静吞掉。
15. **`/api/zlib/session` 的额外请求**。该端点在 `zlib_view` 的 runner 中拿到的客户端已经由 `get_zlib_client_for_state` 完成 `restore_session()`，因此请求体只会产生一次 eAPI 探测，不会因前端轮询造成指数级登录尝试。

目前没有针对单个请求的连接池参数或最大重试次数可调项；如需精细控制，应在应用层包装 `Transport`。

## 故障排查指南

### 会话文件写入失败

`output/zlib_session.json` 不存在、父目录没有写权限、或者上层进程无法打开该路径时，`save_session()` 会捕获 `OSError` 并静默返回。这意味着**下一次 `restore_session()` 会表现得如同从未登录一样**，但不影响正常登录。排查重点应是运行账户对当前工作目录下 `output/` 目录的写权限，而不是 `zlib_session.json` 的内部格式。

**小节来源**   
- [zlibrary_async.py:210-240](file://zlibrary_async.py#L210-L240)

### 登录失败

`LoginFailed` 可能在三种情况下抛出：

| 情形 | 诊断要点 | 建议修复 |
|---|---|---|
| 登录响应不是合法 JSON | `message` 中带有 HTTP 状态和响应前 200 字符 | 确认 `.env` 中的域名与账号能访问 `/rpc.php` |
| 响应体含有 `validationError` | message 中包含服务端校验信息 | 核对邮箱、密码或账号可用性 |
| 状态码非 200 | message 直接携带状态码 | 结合 `diagnostics.last_status` 判断是否为 503/513/517 |

登录成功后 `self.profile` 一定已经赋值为 `_describe_session(...)` 的返回值，且 `save_session()` 已经尝试落盘。如果前端看到的是 `logged_in: false`，应优先检查 `/api/zlib/session` 返回的 profile 是否被空字符串覆盖。

### 后端总是按未登录处理

请按照以下顺序检查 `restore_session()` 返回 `False` 的原因：

| 现象 | 触发分支 | 特征 |
|---|---|---|
| `output/zlib_session.json` 不存在 | 文件判定失败 | 日志或监控中看不到 eAPI 请求 |
| 会话文件格式不是 dict | `isinstance(payload, dict)` 失败 | 常见于旧版手动编辑内容 |
| `remix_userid` 或 `remix_userkey` 为空字符串 | `all(pairs.values())` 失败 | 通常是半套凭据文件 |
| eAPI 报 401/403 | `session_alive()` 返回 `False` | 会打印 `logout()` 并删文件 |
| 网络异常或 DNS 不可达 | `session_alive()` 抛出 `ZlibError` | 返回 `None`，仅清空内存标志 |
| eAPI 返回非 4xx、但 `user.id` 与 `user.downloads_limit` 都缺省 | 返回 `False` | 站点版本可能发生变化 |

**关键设计点**：只有明确的 `False` 分支才会删除 `output/zlib_session.json`。网络故障、DNS 超时、503 挑战页、浏览器回退等非确定性错误都会返回 `None`，从而保留会话文件，等待下一轮重启后再试。如果确实在某次重启后长期看到“明明凭据存在却总是未登录”，应当检查 `/eapi/user/profile` 的返回体结构和状态码。

**小节来源**   
- [zlibrary_async.py:215-335](file://zlibrary_async.py#L215-L335)
- [web_api.py:90-130](file://web_api.py#L90-L130)

### 前端看到的 profile 不含完整 userkey

这是预期行为。`_describe_session` 只会放入：

- `logged_in`
- `remix_userid`
- `remix_userkey_present`
- `remix_userkey_masked`
- `transport`

即使把 `client.profile` 直接 `json.dumps` 发给前端，也不可能拿到完整 `remix_userkey`。如果调试时需要原始 cookie，应查看 `client.cookies`；不要在浏览器面板里寻找掩码字段对应的明文。

**小节来源**   
- [zlibrary_async.py:201-215](file://zlibrary_async.py#L201-L215)
- [web_api.py:567-575](file://web_api.py#L567-L575)

### 调用 `logout()` 后重启又自动登录

`logout()` 会删除 `output/zlib_session.json`，因此正常情况下不应该再恢复。若仍出现这种情况，需要确认：

1. 是否在同一进程中调用了别的仍持有旧 `ZlibClient` 引用、未经过 `lifespan` 清理的方法；
2. 部署是否以“热重启”方式重启后端，使旧的进程仍在写会话文件；
3. `ZLIBRARY_EMAIL`、`ZLIBRARY_PASSWORD` 是否被其它面板设置接口覆盖，造成 `restore_session` 被错误地跳过——实际上 `restore_session` 不依赖邮箱或密码，只看 cookie，所以这点不会误恢复；
4. 是否在别处手工改写了 `output/zlib_session.json`，绕过 `ZlibClient.save_session` 的控制逻辑。

**小节来源**   
- [zlibrary_async.py:215-240](file://zlibrary_async.py#L215-L240)
- [zlibrary_async.py:335-345](file://zlibrary_async.py#L335-L345)

### 未登录访问

调用搜索、详情、限额、清单等方法前先调用 `login` 或 `login_from_env`；否则会抛出 `NoProfileError`，其 `code` 为 `no_profile`。

### 查询为空

`search` 与 `full_text_search` 在未传入 `q` 时抛出 `EmptyQueryError`。全文搜索还需至少设置 `words=True` 或 `phrase=True`；短语模式需要至少两个单词，否则抛出 `ZlibConfigError`。

### 参数类型错误

| 参数 | 期望类型 | 失败异常 |
|---|---|---|
| `proxies` | `list` / `tuple` | `ZlibConfigError` |
| `proxies[0]` | 含协议的 URL | `ZlibConfigError` |
| `from_year` / `to_year` | 十进制数字字符串 | `ZlibConfigError` |
| `lang` / `extensions` | 序列 | `ZlibConfigError` |
| `download_history.page` | `int`，排除 `bool` | `ZlibConfigError` |
| `date_from` / `date_to` | `datetime.date` 或 `None` | `ZlibConfigError` |
| `booklist_books(list_ref)` | 有效引用 | `NoIdError` |
| 域名 | `DOMAIN_CHOICES` 之一 | `ZlibConfigError` |
| `download_book.link` | 非空字符串 | `NoIdError` |
| `download_book` 传输层 | 含 `fetch_binary` | `ZlibConfigError("当前传输层不支持文件下载")` |

**下载历史日期特殊约束**：`date_from` 与 `date_to` 必须为 `datetime.date`，传递字符串形式的日期（例如 `"2026-01-01"`）同样抛出 `ZlibConfigError`；客户端不在此处解析日期字符串，更不兼容两位年份的 `YY-MM-DD` 形式。只有两个日期都已提供时才会拼接区间，此时 `strftime("%Y-%m-%d")` 输出 ISO 八位年份；若只提供了一个端，URL 会发送 `&date_from=&date_to=` 而不包含任何日期值，因此调用方无法通过“单端传值 + 服务端忽略另一端”的方式缩小区间。

### DOM 解析失败

常见原因包括页面结构变更、IP 触发的验证码页、或者使用了错误的镜像地址。此时应：

1. 查看 `diagnostics.last_status` 与 `diagnostics.transport`；
2. 确认 `Transport` 是否在 curl 阶段经历了 503 挑战；
3. 如果状态是 513 或 517，确认本机 Chrome 和 DrissionPage 安装正确；
4. 打印或记录 `page_html` 收到的 HTML 前几百字符，再比对 DOM 选择器。

### 作者字段缺失或结构变化

新版解析同时接受 `col-sm-9` 与 `class="authors"` 两种容器。若详情页既没有 `col-sm-9` 也没有 `authors`，或者容器内确实不含任何 `<a>`，那么结果中就不会出现 `authors` 键——这是预期行为，而不是错误。排查时请按以下顺序检查：

1. 确认 HTML 中是否出现了 `cardBooks` 与 `z-cover` 两个根容器，缺失任一都会直接抛 `ParseFailed`；
2. 确认作者列表所在的容器能被 `find("div", {"class":"col-sm-9"})` 命中；若站点改成了 `<i class="authors">`，则回退分支会兜住；
3. 确认 `<a>` 标签上存在 `href`；空的 `href` 会落到空字符串，再由 `_abs` 拼接为 `"{mirror}/"`，这在极少数情况下会产生看起来异常的链接；
4. 若作者名需要参与文件名生成，请确认上层使用的是 `authors[0]["author"]` 这类对象形式，而不是旧版按分隔符拆分字符串的做法。

作者字段采用数组对象形式的另一个保障是：即使站点某页暂时去掉作者标签，也不会把 `authors: []` 写入结果，调用方可用 `if "authors" in detail` 做防御性判断。

### DiamWall 挑战无法本地求解

当 `solve` 超过 4_000_000 次尝试仍未命中目标字节时会抛出 `ZlibError`。日志消息包含所选算法、尝试次数和目标字节位置。这种情况通常意味着挑战页中的变量名顺序或目标值发生变化；此时应立即改用浏览器通道，因为浏览器会自行执行 JavaScript。

### 下载入口返回的是页面而非文件

单线程分支中，`_first_chunk(stream, url, status)` 抛出的 `ParseFailed` 会把 `status` 一并带入。若响应确实是 HTML（比如登录失败跳转），错误消息形如 `"下载入口返回的是页面而不是文件: %s"`。请检查：

1. `link` 是有效的 `/dl/...` 链接还是已被污染的令牌；
2. `download_book` 是否因 `logged_in=False` 而提前走到服务端跳转；
3. 下载目录是否已有同名 `.pdf`/`.epub` 文件导致误复用。

### Range 请求不被服务端支持

当 `threads > 1` 时，`_fetch_head` 会以 `Range: bytes=0-1048575` 探测服务器能力。以下三种校验失败都会抛出 `ParseFailed("下载入口不支持分块请求 …")`，并把最终地址一并带上：

| 失败条件 | 校验位置 | 错误提示关键点 |
|---|---|---|
| 状态码不是 206 | `_fetch_head` | `"Content-Range=%r，最终地址 %s"` |
| `Content-Range` 尾部不是非零数字 | `_fetch_head` | 同上，`total <= 0` 也会落入此分支 |
| 首段数据多于 `min(window, total)` | `_fetch_head` | `"首段收到了超过请求区间的数据 (%d 字节)"` |
| 首段数据少于 `min(window, total)` | `_fetch_head` | `"首段只收到 %d 字节，请求区间为 %d"` |
| 子区间请求不是 206 | `_fetch_part` | `"分块 %d-%d 收到 HTTP %s（最终地址 %s）"` |
| 子区间写入超界 | `_fetch_part` | `"分块 %d-%d 收到了超出区间的数据"` |
| 子区间收尾长度不符 | `_fetch_part` | `"分块 %d-%d 只收到 %d 字节"` |

`response_url(response)` 会从响应对象的 `url` 属性读取最终地址，因此这条消息中的“最终地址”是重定向之后的真实 URL，而不是调用方传人的初始 `url`。这一点有助于区分“目标地址被 CDN 路由到了不支持 Range 的后端”和“上游网关返回错误页”。

分块失败的典型根因还包括：服务端只对单个 Range 连接放行，多个并发请求被降级为 200 或其他状态；此时 `_fetch_part` 会报非 206，而由于 `asyncio.gather` 的错误传播，第一个失败的分区足以让整个下载中断。调试时可先从 `threads=1` 开始，确认基础链接可用，再逐步增加线程数。

### 分块下载进度异常

多分块模式下 `state["done"]` 被多个协程并发修改，因此进度回调的调用频次高于单连接分支。进度值单调递增但不保证严格有序，`on_progress` 应当容忍重复 `done` 值。`on_progress` 的 `total` 来自 `Content-Range` 尾部，若该字段缺失则为 0，此时只能依据 `done` 做出估计。

### 下载链接无效

`booklist_books` 和 `parse_booklist_books_json` 会尽量把相对地址补全为绝对地址。若服务器返回的是不可用的占位符，详情页可能给出 “Unavailable (use tor to download)” 等提示字符串。客户端不判断这些地址是否能真正下载，调用方应在拿到 `download_url` 后再自行校验。

### 下载历史查询不符合预期

排查时应依次确认：

1. 请求 URL 是否确实使用 `/users/downloads`，而非旧的 `/users/dstats.php`。可通过 `transport.calls[-1][1]` 核查。
2. 日期是否是 `datetime.date` 实例而非字符串。字符串会触发 `date_from/date_to must be datetime.date`。
3. 如果只需按单一日期筛选，请先确认服务端是否支持单边区间；新客户端在只传入一端时会发送空的占位参数，不会缩小结果集。
4. 若历史记录为空字符串占位结果，请检查 fixture 中 `HISTORY_HTML` 与 `parse_download_history_page` 的选择器是否仍能命中。

**小节来源**   
- [zlibrary_async_const.py:40-120](file://zlibrary_async_const.py#L40-L120)
- [zlibrary_transport.py:40-70](file://zlibrary_transport.py#L40-L70)
- [zlibrary_transport.py:100-175](file://zlibrary_transport.py#L100-L175)
- [zlibrary_transport.py:200-430](file://zlibrary_transport.py#L200-L430)
- [zlibrary_diamwall.py:90-115](file://zlibrary_diamwall.py#L90-L115)
- [zlibrary_async_dom.py:140-210](file://zlibrary_async_dom.py#L140-L210)
- [zlibrary_async.py:395-430](file://zlibrary_async.py#L395-L430)
- [tests/test_zlibrary_async.py:272-306](file://tests/test_zlibrary_async.py#L272-306)

## 结论

这六个模块（加上承载 REST 层与进程状态管理的 `web_api.py`）共同构成了一个有明确边界、带会话持久化能力的新异步 Z-Library 栈。相比现有 `Zlibrary` 栈，新客户端更强调：

1. **凭据不留实例**：`login` 只保存 cookie 和匿名化的 profile，避免敏感信息长期驻留。
2. **会话可持久化**：`output/zlib_session.json` 只存 `remix_userid` 与 `remix_userkey`；`save_session` 在两项齐全时才写文件，`restore_session` 在文件缺失、内容不完整或站点明确拒识时才清空。
3. **失效语义分层**：`session_alive()` 返回 `True`、`False` 或 `None`，分别表示会话有效、会话明确失效和本次完全没有问到场站。只有 `False` 删除本地会话，`None` 保留本地文件。
4. **profile 只暴露掩码**：`remix_userkey_masked` 的形式是 `"前四位…(N chars)"`，永远不把完整 `remix_userkey` 序列化到 JSON。
5. **后端启动即复用**：`get_zlib_client_for_state` 在新建客户端时立刻尝试 `restore_session()`，只在配置指纹变化时重建实例。
6. **登出同时清理本地凭据**：`logout()` 清 `cookies`、`profile`，并删除 `output/zlib_session.json`。
7. **分层降级**：curl 优先，503 本地解题，仍被阻挡时再用 DrissionPage 读取渲染页面，并将浏览器 cookie 回灌 curl。
8. **DOM 与业务分离**：解析函数不持有网络状态，分页器通过 `storage`、`page`、`total`、`_pos` 维护进程内游标。
9. **明确的失败契约**：七种子类把网络、配置、登录、查询、ID 与解析失败分类表达，便于上层区分处理。
10. **落盘型下载 API**：`download_book` 返回 `{path, bytes, total, content_type, suggested_filename, reused, transport}`，并把 `threads` 传递给 `Transport.fetch_binary`；已存在同名文件时无损复用。
11. **安全的并发下载**：`threads > 1` 走 `Range` 分支，先用 `bytes=0-1048575` 探窗取总大小，再用 `plan_ranges(total, threads)` 分割区间并发抓取，最终通过 `.part` 合并与 `replace` 原子落盘。
12. **严格的 Range 契约**：非 206 响应、首段越界与长度不符都会立即中止，且错误信息附带最终地址，避免调用方误把 HTML 当成电子书。
13. **下载历史与站点保持一致**：路径统一为 `/users/downloads`，日期采用 ISO 八位年份；单端日期不会拼接为区间，而是发送空占位参数，由调用方显式控制查询范围。
14. **作者解析具备结构弹性**：详情页作者节点优先从 `col-sm-9` 容器抽取，回退到 `class="authors"`；无论站点采用哪种容器，上层拿到的始终是 `{"author": ..., "author_url": ...}` 对象组成的列表，作者顺序与页面标记顺序保持一致。
15. **稳定的前后端会话接口**：`/api/zlib/session` 统一暴露 `logged_in` 与脱敏 `profile`，使前端不再直接触碰 `remix_userkey`。

在迁移旧代码时，重点注意认证模型变化、`proxies` 的异常类型、`get_by_id` 和 `booklist_books` 的参数形式、`download_book` 的返回值变化、下载历史路径与日期格式的变更、详情页作者字段的对象化结构、`ZlibClient.logout()` 新增的会话文件删除行为，以及分页对象需要独立实例才可并发使用。

[本节不分析具体源文件，无需列出来源]

## 附录：方法参数、返回值与异常对照表

### `ZlibClient`

| 方法 | 参数 | 返回值 | 异常 |
|---|---|---|---|
| `__init__` | `proxies`、`domain`、`impersonate`、`timeout`、`transport`、`transport_factory` | `ZlibClient` | `ZlibConfigError` |
| `from_env` | `env_path=None`、`**kwargs` | `ZlibClient` | 由 `load_zlibrary_env` 决定 |
| `login` | `email`、`password` | `dict` | `LoginFailed` |
| `login_from_env` | `env_path=None` | `dict` | `LoginFailed` |
| `logout` | 无 | 无 | 无（`OSError` 被忽略） |
| `restore_session` | 无 | `bool` | `OSError`、`ValueError`（只来自会话文件 I/O） |
| `session_alive` | 无 | `bool` 或 `None` | 只返回 `None`，不向外暴露 `ZlibError` |
| `save_session` | 无 | 无 | `OSError`（被忽略） |
| `session_file` | 无 | `Path` | 无 |
| `search` | `q`、`exact`、`from_year`、`to_year`、`lang`、`extensions`、`count` | `SearchPaginator` | `NoProfileError`、`EmptyQueryError`、`ZlibConfigError` |
| `full_text_search` | `q`、`exact`、`phrase`、`words`、`from_year`、`to_year`、`lang`、`extensions`、`count` | `SearchPaginator` | `NoProfileError`、`EmptyQueryError`、`ZlibConfigError` |
| `get_by_id` | `book_id` | `dict` | `NoIdError`、`ParseFailed` |
| `get_limits` | 无 | `dict` | `ParseFailed` |
| `download_history` | `page`、`date_from`、`date_to` | `DownloadsPaginator` | `NoProfileError`、`ZlibConfigError` |
| `search_public_booklists` | `q`、`count`、`order` | `BooklistPaginator` | `NoProfileError`、`ZlibConfigError` |
| `search_private_booklists` | `q`、`count`、`order` | `BooklistPaginator` | `NoProfileError`、`ZlibConfigError` |
| `booklist_books` | `list_ref`、`page` | `{"items","total","page"}` | `NoProfileError`、`NoIdError`、`ParseFailed` |
| `download_book` | `link`、`dest_dir`、`filename_hint`、`authors`、`on_progress`、`threads` | `{path, bytes, total, content_type, suggested_filename, reused, transport}` | `NoProfileError`、`NoIdError`、`ZlibConfigError` |
| `set_download_dir` | `directory` | 无 | 无 |
| `close` | 无 | 协程 | 无 |

### `ZlibClient` 会话相关返回值

| 方法 | 返回值语义 |
|---|---|
| `restore_session()` | `True`：凭据完整且 eAPI 已验证；`False`：文件缺失、内容不成套、会话明确过期、eAPI 返回 401/403 或 profile 字段缺失；I/O 异常不向上抛出 |
| `session_alive()` | `True`：`user.id` 或 `user.downloads_limit` 至少有一个；`False`：401/403、或成功拿到非 JSON 且状态不是 4xx；`None`：底层抛出 `ZlibError`，或状态为 429/503/513/517 |
| `save_session()` | 无返回值；仅当 `remix_userid` 与 `remix_userkey` 都为真值时才写文件 |
| `logout()` | 清空 `cookies` / `profile` / `logged_in` 并删除会话文件 |
| `session_file()` | 返回模块级 `SESSION_FILE`，即 `.../output/zlib_session.json` |

### `login` 流程与 `profile` 结构

| 阶段 | 输出 |
|---|---|
| 请求体 | `{isModal: True, site_mode: books, action: login, isSingleLogin: 1, redirectUrl: "", gg_json_mode: 1, email, password}` |
| 失败 | `LoginFailed`（消息包含 HTTP 状态与响应前 200 字符） |
| 成功 | `self.cookies`、`self.logged_in = True`、`self.profile = _describe_session(transport)`、会话写入 `output/zlib_session.json` |
| `profile.remix_userkey_masked` | `"前4位…(长度 chars)"`，cookie 缺失时为空串 |

**小节来源**   
- [zlibrary_async.py:30-50](file://zlibrary_async.py#L30-L50)
- [zlibrary_async.py:201-240](file://zlibrary_async.py#L201-L240)

### `download_book` 参数细节

| 参数 | 默认值 | 约束 | 效果 |
|---|---|---|---|
| `link` | — | 非空；可为裸令牌 | 缺失抛 `NoIdError`；不以 `http` 开头时拼成 `{mirror}/dl/{link}` |
| `dest_dir` | `self.download_dir` | `str` 或 `Path` | 与 `book_filename(title, authors)` 拼接出目标路径 |
| `filename_hint` | `""` | 任意字符串 | 作为文件名主体；URL 末段作回退 |
| `authors` | `None` | 字符串或 `dict` 列表 | 参与 `book_filename` 生成 `(作者)` 后缀 |
| `on_progress` | `None` | `(done, total) -> None` | 单连接或单 chunk 调用一次；分块由各协程推进 |
| `threads` | `1` | `int` | 大于 1 时走 `_fetch_ranged`，否则走单连接流式 |

### `download_history` 参数细节

| 参数 | 默认值 | 约束 | 拼接效果 |
|---|---|---|---|
| `page` | `1` | 必须是 `int` 且非 `bool` | 归一化为 `max(1, page)` 供分页器切换页码 |
| `date_from` | `None` | `datetime.date` 或 `None` | 仅提供时发送 `date_from=&date_to=` |
| `date_to` | `None` | `datetime.date` 或 `None` | 仅提供时发送 `date_from=&date_to=` |
| 两端均有值 | — | 均为 `datetime.date` | 拼接 `&date_from=YYYY-MM-DD&date_to=YYYY-MM-DD` |
| 两端均缺省 | — | — | 拼接 `&date_from=&date_to=` |

### `CurlTransport.fetch_binary` 参数与返回值

| 字段 | 类型 | 说明 |
|---|---|---|
| `url` | `str` | 下载地址，可带 query |
| `dest_path` | `str \| Path` | 目标路径；实际写入 `dest.name + ".part"` 后再替换 |
| `timeout` | `float \| None` | 请求级超时；`None` 回落到 `self._timeout` |
| `on_progress` | `callable` | `(done, total)`，每收到一个 chunk 调用 |
| `threads` | `int` | 大于 1 时分块下载；等于 1 时用单连接 |
| 返回值 `path` | `str` | 原子替换后的目标路径 |
| 返回值 `bytes` | `int` | 实际写入字节数 |
| 返回值 `total` | `int` | 首个响应的 `Content-Length` 或 `Content-Range` 总数 |
| 返回值 `content_type` | `str` | 首个响应的 `content-type` |
| 返回值 `suggested_filename` | `str` | 从 `Content-Disposition` 解析的名称 |
| 返回值 `transport` | `str` | `"curl"` |

### `_fetch_ranged` 与辅助函数

| 符号 | 签名 | 作用 | 备注 |
|---|---|---|---|
| `_fetch_head` | `(session, url, host, timeout) -> (bytes, int, dict)` | 取首段并提取总大小 | 校验 206、范围超限与长度 |
| `_fetch_ranged` | `(session, url, dest, host, timeout, threads, on_progress) -> dict` | 并发下载并合并 | 失败时删 `.part` |
| `_fetch_part` | `(session, url, host, handle, start, end, timeout, state, total, on_progress) -> None` | 下载 `bytes=start-end` | 校验 206、上限与下限 |
| `plan_ranges` | `(total, threads) -> list[tuple[int,int]]` | 均分字节区间 | `parts = max(1, min(threads, total))` |
| `content_range_total` | `(value) -> int` | 从 `Content-Range` 尾部解析总字节 | 非数字返回 0 |
| `response_url` | `(response) -> str` | 读取最终响应地址 | 错误消息用于定位重定向 |
| `suffix_of` | `(filename) -> str` | 提取合法扩展名 | 仅限 1~6 字母数字后缀 |
| `content_disposition_filename` | `(headers) -> str` | 解析 `Content-Disposition` | 同时识别 RFC 5987 `filename*=UTF-8''` |

### DOM 解析函数

| 函数 | 参数 | 返回值 | 异常 |
|---|---|---|---|
| `page_html` | `response`、`url` | `str` | `ParseFailed` |
| `parse_search_page` | `html`、`mirror` | `{"items","total"}` | `ParseFailed` |
| `parse_book_detail` | `html`、`mirror`、`url=""` | `dict` | `ParseFailed` |
| `parse_limits_html` | `html`、`url=""` | `dict` | `ParseFailed` |
| `parse_download_history_page` | `html`、`mirror` | `list` | `ParseFailed` |
| `parse_booklist_page` | `html`、`mirror` | `{"items","total"}` | `ParseFailed` |
| `parse_booklist_books_json` | `payload`、`mirror` | `{"items","total"}` | `ParseFailed` |
| `_pages_total` | `soup` | `int` | 无 |

### 作者对象结构

| 字段 | 类型 | 说明 |
|---|---|---|
| `author` | `str` | 作者名，来源于 `<a>` 文本，已去除首尾空白 |
| `author_url` | `str` | 作者页面链接；相对路径相对于 `mirror` 补全，绝对 URL 原样保留 |

### `Paginator` 公共方法

| 方法 | 返回值 | 说明 |
|---|---|---|
| `init` | `self` | 加载第 1 页 |
| `fetch_page` | `str` | 拉取当前页 HTML |
| `next` | `list` | 向前推进 `count` 项 |
| `prev` | `list` | 向后推进 `count` 项 |
| `next_page` | 无 | 切换到下一页 |
| `prev_page` | 无 | 切换到上一页 |
| `to_dict` | `dict` | 序列化当前窗口 |

### REST 会话端点

| 路由 | 方法 | 输入 | 输出 |
|---|---|---|---|
| `/api/zlib/session` | GET | `domain`（可选） | `{ok: true, logged_in: bool, profile: masked\_dict, domain, diagnostics}` |
| `/api/zlib/login` | POST | `.env` | 交由 `login_from_env()` 处理 |
| `/api/zlib/logout` | POST | 无 | `{ok: true, logged_in: bool}` |

**小节来源**   
- [web_api.py:90-130](file://web_api.py#L90-L130)
- [web_api.py:567-581](file://web_api.py#L567-L581)

### 关联测试覆盖

| 测试方法 | 覆盖行为 |
|---|---|
| `test_download_history_parses_rows` | `HISTORY_HTML` 挂载到 `/users/downloads`；`page=2` 时得到两条记录 |
| `test_download_history_validates_arguments` | `page` 传字符串、`date_from` 传字符串、`date_to` 传布尔抛 `ZlibConfigError` |
| `test_download_history_accepts_dates` | 两端日期以 ISO 格式拼接，路径为 `/users/downloads` |
| `test_single_date_is_treated_as_no_range` | 单端日期不进入 URL，URL 中出现 `date_from=&date_to=` |
| `test_download_writes_into_the_configured_directory` | 落盘路径以令牌结尾，`bytes==15`，`reused==False` |
| `test_thread_count_is_forwarded_to_the_transport` | 默认 `threads=1`，显式 `threads=9` 时 fixture 记录为 9 |
| `test_bare_token_is_expanded_and_hint_is_sanitized` | 裸令牌展开为 `{mirror}/dl/abc/..evil`，最终文件名不含目录分隔符或 `:` |
| `test_existing_file_with_added_extension_is_reused` | 已有同名文件时不走网络并返回 `reused=True` |
| `test_reader_shortcut_is_not_treated_as_download` | 读者跳转链接不参与下载 URL 解析 |
| `test_detail_fields_and_download_url` | 断言 `authors[0]["author"]` 与 `authors[1]["author_url"]` 的值、以及作者数组长度为 2 |
| `test_uncategorised_book_keeps_the_picker_out_of_categories` | 未分类书不会把“添加分类”选项当成分类 |
| `test_only_the_book_own_categories_are_read` | 同类混合标记下只读本书的真实分类 |
| `test_detail_reads_every_property_row_of_the_page` | 从 `DETAIL_FULL_HTML` 读取 content_type、pages、series、ISBN 10/13、IPFS、文件信息等扩展字段 |

**小节来源**   
- [zlibrary_async.py:201-395](file://zlibrary_async.py#L201-L395)
- [web_api.py:90-130](file://web_api.py#L90-L130)
- [web_api.py:567-581](file://web_api.py#L567-L581)
- [tests/test_zlibrary_async.py:272-306](file://tests/test_zlibrary_async.py#L272-306)
- [tests/test_zlibrary_async.py:391-445](file://tests/test_zlibrary_async.py#L391-L445)
- [tests/test_zlibrary_async_dom.py:201-270](file://tests/test_zlibrary_async_dom.py#L201-L270)