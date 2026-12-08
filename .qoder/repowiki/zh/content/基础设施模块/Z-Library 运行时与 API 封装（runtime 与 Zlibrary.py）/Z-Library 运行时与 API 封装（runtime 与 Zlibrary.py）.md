# Z-Library 运行时与 API 封装（runtime 与 Zlibrary.py）

<cite>
**本文引用的文件**
- [zlibrary_runtime.py](file://zlibrary_runtime.py)
- [Zlibrary.py](file://Zlibrary.py)
- [env_config.py](file://env_config.py)
- [zlibrary_async_const.py](file://zlibrary_async_const.py)
- [zlibrary_transport.py](file://zlibrary_transport.py)
- [zlibrary_async.py](file://zlibrary_async.py)
- [web_api.py](file://web_api.py)
- [tests/test_zlibrary_runtime.py](file://tests/test_zlibrary_runtime.py)
- [tests/test_env_config.py](file://tests/test_env_config.py)
- [tests/test_zlibrary_async.py](file://tests/test_zlibrary_async.py)
- [tests/test_zlibrary_transport.py](file://tests/test_zlibrary_transport.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [运行期认证链路：`.env` → `load_zlibrary_env` → `load_zlibrary_auth` → `create_zlibrary_client`](#运行期认证链路线程)
4. [核心组件](#核心组件)
5. [下载与流式落盘](#下载与流式落盘)
6. [依赖关系分析](#依赖关系分析)
7. [性能与可用性考量](#性能与可用性考量)
8. [常见问题排查](#常见问题排查)
9. [结论](#结论)

---

## 引言

本仓库中有两套对 Z-Library eapi 的访问方案：`Zlibrary.py` 是基于 `curl_cffi.requests.AsyncSession` 的单文件异步客户端，`zlibrary_runtime.py` 在其上方提供同步语义的运行装配层，负责从 `.env` 推导 `remix_userid` / `remix_userkey`、拒绝空凭据，并通过 `find_pending_result_files` 为批量处理提供去重入口。与之并存的 `zlibrary_async.*` 以 `ZlibClient.from_env` 为中心，把代理、域名、DOM 解析和浏览器降级收拢进分页器体系；它的 `download_book(link, dest_dir, filename_hint, authors=None, on_progress)` 通过传输层的 `fetch_binary` 完成真正的流式落盘，并使用 `zlibrary_async_const.book_filename(title, authors)` 按“标题 (作者)”规则生成最终文件名。

HTTP 面板位于 `web_api.py`，暴露 `/api/zlib/recommended`、`/api/zlib/booklists/books` 以及旧版的 `/api/zlib/eapi/{endpoint}`。本文按当前实现组织说明，同时保留与 `zlibrary_async.*` 互补关系的对比内容，避免把两者的行为互相移植。

[本节为概览性内容，不分析具体代码行，因此不列出章节来源]

---

## 项目结构

运行时装配相关代码集中在仓库根目录的 `zlibrary_runtime.py` 与 `Zlibrary.py` 两个文件中；环境解析集中在 `env_config.py`；对这两个模块的验证放在 `tests/test_zlibrary_runtime.py` 与 `tests/test_env_config.py`；真实工作流脚本位于同目录下。异步生态则分布在 `zlibrary_async*.py`、`zlibrary_transport.py`、`zlibrary_diamwall.py`、`zlibrary_async_dom.py`、`zlibrary_async_const.py`。

```mermaid
graph TB
    subgraph "配置层"
        EnvFile[".env<br/>email/password/remix_*<br/>PROXIES / DOMAIN<br/>DOWNLOAD_DIR"]
        LoadEnv["env_config.load_zlibrary_env"]
    end

    subgraph "运行时代码库"
        AuthClass["ZLibraryAuth<br/>dataclass"]
        LoadAuth["load_zlibrary_auth"]
        MakeClient["create_zlibrary_client"]
        FindPending["find_pending_result_files"]
        SDK["Zlibrary<br/>AsyncSession + curl_cffi"]
    end

    subgraph "异步辅助栈"
        AsyncClient["zlibrary_async.ZlibClient"]
        Transport["zlibrary_transport.Transport<br/>CurlTransport / BrowserTransport"]
        Const["zlibrary_async_const<br/>book_filename / MIME_EXTENSIONS"]
        Diamwall["zlibrary_diamwall"]
        Dom["zlibrary_async_dom"]
    end

    subgraph "Web 面板"
        WApi["web_api.py<br/>/api/zlib/recommended<br/>/api/zlib/booklists/books"]
    end

    EnvFile --> LoadEnv
    LoadEnv --> LoadAuth
    AuthClass --> MakeClient
    LoadAuth --> MakeClient
    MakeClient --> SDK
    FindPending --> SDK
    Const --> AsyncClient
    AsyncClient --> Transport
    Transport --> Diamwall
    Transport --> Const
    EnvFile --> WApi
    WApi --> AsyncClient
    WApi --> SDK
```

**图示来源**
- [zlibrary_runtime.py:1-58](file://zlibrary_runtime.py#L1-L58)
- [env_config.py:36-65](file://env_config.py#L36-L65)
- [Zlibrary.py:1-57](file://Zlibrary.py#L1-L57)
- [zlibrary_async.py:1-60](file://zlibrary_async.py#L1-L60)
- [zlibrary_transport.py:1-40](file://zlibrary_transport.py#L1-L40)
- [zlibrary_async_const.py:54-96](file://zlibrary_async_const.py#L54-L96)

**章节来源**
- [zlibrary_runtime.py:1-58](file://zlibrary_runtime.py#L1-L58)
- [env_config.py:36-65](file://env_config.py#L36-L65)
- [Zlibrary.py:1-57](file://Zlibrary.py#L1-L57)

---

## 运行期认证链路：`.env` → `load_zlibrary_env` → `load_zlibrary_auth` → `create_zlibrary_client`

### 数据流向图

整个认证链路可归纳为：`.env` 被 `load_zlibrary_env` 解析成配置字典，再由 `load_zlibrary_auth` 决定是执行 email/password 升级流程，还是直接使用已有 remix 凭据；`create_zlibrary_client` 随后进行非空校验并调用 `login_with_token`。工作流脚本只依赖最终返回的 `Zlibrary` 实例。其中 `ZLIBRARY_DOWNLOAD_DIR` 不参与认证分支，但它会被写入 `env_path.resolve().parent / ".env"` 后再次读取时生效，供 `ZlibClient.resolve_download_dir` 决定二进制文件的落盘位置。

```mermaid
flowchart TD
    EnvFile[".env<br/>ZLIBRARY_EMAIL / ZLIBRARY_PASSWORD<br/>ZLIBRARY_REMIX_USERID / ZLIBRARY_REMIX_USERKEY<br/>ZLIBRARY_PROXIES / ZLIBRARY_DOMAIN<br/>ZLIBRARY_DOWNLOAD_DIR"] --> LoadEnv["env_config.load_zlibrary_env"]
    LoadEnv --> EnvDict["代理列表、域名、email、password、remix 字段<br/>以及规范化后的 download_dir"]
    EnvDict --> CheckEmail{"是否存在 email 且 password？"}
    CheckEmail -->|是| TempClient["用 client_factory(proxies=...) 创建临时客户端"]
    TempClient --> LoginTemp["await temp_client.login(email, password)"]
    LoginTemp --> GetProfileTemp["profile = await temp_client.get_profile()"]
    GetProfileTemp --> BuildToken["导出 id 与 remix_userkey"]
    BuildToken --> ReturnAuth["返回 ZLibraryAuth"]
    CheckEmail -->|否| ReadRemix["读取 remix_userid 与 remix_userkey"]
    ReadRemix --> ReturnAuth
    ReturnAuth --> Validate["create_zlibrary_client 校验非空"]
    Validate --> Authenticate["await client.login_with_token(remix_userid, remix_userkey)"]
    Authenticate --> Worker(["各 workflow 模块调用搜索、下载等协程"])
```

**图示来源**
- [zlibrary_runtime.py:14-52](file://zlibrary_runtime.py#L14-L52)
- [env_config.py:36-65](file://env_config.py#L36-L65)

这条链路的关键设计点是：**只有在 `.env` 同时提供 email 与 password 时才会真正发网**。若只提供 `ZLIBRARY_REMIX_USERID` 与 `ZLIBRARY_REMIX_USERKEY`，`load_zlibrary_auth` 直接构造 `ZLibraryAuth` 而不调用 `client_factory`，因此单元测试可以用会立即抛错的 `FailingClient` 验证该分支不会被进入。当 email/password 分支内部出错时，`finally` 中的 `await temp_client.close()` 保证临时会话仍然被关闭，这一属性已被 `test_client_is_closed_even_when_the_profile_call_fails` 明确断言。

**章节来源**
- [zlibrary_runtime.py:14-52](file://zlibrary_runtime.py#L14-L52)
- [tests/test_zlibrary_runtime.py:54-87](file://tests/test_zlibrary_runtime.py#L54-L87)

### `ZLibraryAuth` dataclass 字段语义

`ZLibraryAuth` 只有两个字符串字段，默认值均为空字符串：

| 字段名 | 类型 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `remix_userid` | `str` | `""` | Z-Library 用户在 remix 会话中的身份标识；由 `get_profile()` 返回的 `user["id"]` 转为字符串 |
| `remix_userkey` | `str` | `""` | 与 `remix_userid` 配套的用户密钥；直接取自 `user["remix_userkey"]` |

之所以必须持有 Remix 令牌而不是 email/password，原因在于 `Zlibrary.is_logged_in()` 只看 `self.remix_userid and self.remix_userkey`，而且 `_get` / `_post` 在未登录时会直接返回空结果，不再发送受保护的请求。这意味着：

1. 短期凭据只在首次推导时被消费一次。
2. 长期凭据由服务端 cookie 维护，后续请求无需再传密码。
3. 只要 `remix_userid` 与 `remix_userkey` 都在 `ZLibrary` 实例上，`is_logged_in()` 就返回 True。

**章节来源**
- [zlibrary_runtime.py:7-12](file://zlibrary_runtime.py#L7-L12)
- [Zlibrary.py:338-340](file://Zlibrary.py#L338-L340)

### `load_zlibrary_auth(env_path=None, client_factory=Zlibrary)` 的分支逻辑

这是一个 `async def`，签名中 `client_factory` 保持模块级默认值 `Zlibrary`。执行流程如下：

1. 把 `None` 的 `env_path` 归一化为 `Path(__file__).resolve().parent / ".env"`。
2. 调用 `load_zlibrary_env(env_path)` 取得配置字典，并取出 `proxies` 列表（缺省时为空列表）。
3. 若 `zlibrary_account["email"]` 与 `zlibrary_account["password"]` 都存在：
   - 用 `client_factory(proxies=proxies or None)` 创建临时客户端。
   - `await temp_client.login(email, password)`。
   - `profile = (await temp_client.get_profile())["user"]`。
   - `finally` 中 `await temp_client.close()`。
   - 返回 `ZLibraryAuth(remix_userid=str(profile["id"]), remix_userkey=profile["remix_userkey"])`。
4. 否则返回 `ZLibraryAuth(remix_userid=zlibrary_account.get("remix_userid", ""), remix_userkey=zlibrary_account.get("remix_userkey", ""))`。

这里的 `client_factory` 注入机制正是为了让 `tests/test_zlibrary_runtime.py` 能够把网络替换为纯内存对象。示例 `FakeClient` 捕获构造函数关键字，记录 `login`、`get_profile`、`close` 的调用序列，并返回形如 `{"user": {"id": 42, "remix_userkey": "abc-token"}}` 的响应；测试据此断言：

- 构造函数收到的关键字包含 `proxies`，值为 env 中 `ZLIBRARY_PROXIES=http://proxy.invalid:8080` 切分后的列表。
- 调用序列严格为 `login → get_profile → close`。
- 结果等于 `ZLibraryAuth(remix_userid="42", remix_userkey="abc-token")`。

反过来，当 env 只写有 `ZLIBRARY_REMIX_USERID` 与 `ZLIBRARY_REMIX_USERKEY` 时，`FailingClient.__init__` 会抛出 `AssertionError`，从而证明 `client_factory` 未被调用。

**章节来源**
- [zlibrary_runtime.py:14-35](file://zlibrary_runtime.py#L14-L35)
- [tests/test_zlibrary_runtime.py:16-61](file://tests/test_zlibrary_runtime.py#L16-L61)
- [tests/test_zlibrary_runtime.py:62-87](file://tests/test_zlibrary_runtime.py#L62-L87)

### `create_zlibrary_client(auth, client_factory=Zlibrary, proxies=None)` 的参数校验与会话建立

该函数同样被改为 `async def`，行为分为三步：

1. 若 `auth.remix_userid` 或 `auth.remix_userkey` 任一为空，抛出 `ValueError("缺少必要的认证信息：remix_userid 和 remix_userkey")`。
2. 调用 `client_factory(remix_userid=..., remix_userkey=..., proxies=proxies)` 构造客户端。
3. `await client.login_with_token(auth.remix_userid, auth.remix_userkey)`，然后返回该客户端。

需要注意的新语义：**“任一为空”现在要求 `remix_userkey` 也必须非空**。条件使用短路判断，因此传入空的 `ZLibraryAuth()` 会在检查 `remix_userkey` 时失败；测试 `test_create_zlibrary_client_requires_auth_and_authenticates_tokens` 仅断言异常会被抛出以及正确凭证能通过，并把 `proxies=["socks5://proxy.invalid:1080"]` 转交给工厂，断言最终调用的是 `login_with_token("123", "token")`。

`Zlibrary` 的 `__init__` 并不立即发网，只是缓存凭据：当 `email` 与 `password` 同时非 `None` 时放入 `_pending_credentials`；当 `remix_userid` 与 `remix_userkey` 同时非 `None` 时放入 `_pending_tokens`。真正的登录发生在 `connect()`，即分别 `await self.login(...)` 或 `await self.login_with_token(...)`。由于 `create_zlibrary_client` 已经自行调用 `login_with_token`，此时 `_pending_tokens` 不会再次被使用，也不会产生重复 profile 请求。

`_fold_proxies` 负责把 `proxies` 归一化：空值返回 `None`；非 list/tuple 抛 `ValueError`；取第一个元素并 `strip()`，空白则返回 `None`；否则返回 `{"http": first, "https": first}` 映射。这个映射随后传给 `AsyncSession(..., proxies=self._proxies, ...)`，使 TLS/HTTP/2 握手与后续请求都经过同一个入口。

```mermaid
stateDiagram-v2
    [*] --> 构造 : "__init__(email/password 或 remix_* 或 domain/proxies/timeout)"
    构造 --> 挂起凭据 : "_pending_credentials 或 _pending_tokens"
    挂起凭据 --> 已登录 : "connect() 触发 login 或 login_with_token"
    构造 --> 已登录 : "login_with_token(...) 直接验证"
    已登录 --> 已登录 : "get_profile() / search() / download_book()"
    已登录 --> [*] : "close() 退出 AsyncSession"
```

**图示来源**
- [Zlibrary.py:26-90](file://Zlibrary.py#L26-L90)
- [zlibrary_runtime.py:36-48](file://zlibrary_runtime.py#L36-L48)
- [tests/test_zlibrary_runtime.py:88-115](file://tests/test_zlibrary_runtime.py#L88-L115)

**章节来源**
- [zlibrary_runtime.py:36-48](file://zlibrary_runtime.py#L36-L48)
- [Zlibrary.py:26-90](file://Zlibrary.py#L26-L90)
- [tests/test_zlibrary_runtime.py:88-115](file://tests/test_zlibrary_runtime.py#L88-L115)

### `find_pending_result_files(root_dir, processed_files=None)` 的去重语义

该函数仍是普通函数，职责是找出尚未处理的“处理结果.txt”清单：

1. `root_dir = Path(root_dir)`。
2. `processed_files = set(processed_files or [])`，把传入的集合或字符串列表统一为 set。
3. `result_files = sorted(root_dir.rglob("处理结果.txt"))`。
4. 返回列表中包含那些其字符串表示不在 `processed_files` 中的路径。

注意两个细节：

- `sorted` 会对所有匹配项排序后再过滤，因此结果顺序稳定，适合跨进程增量任务。
- 过滤判断使用的是 `str(result_file) not in processed_files`，即期望调用方提前把已有结果文件的完整路径字符串收集到 `processed_files` 中。测试 `test_find_pending_result_files_filters_processed_entries` 创建两个子目录下的结果文件，以 `{str(first)}` 作为入参，断言返回值仅剩 `second`。

幂等性价值在于：主循环可以把每次成功处理的文件名加入进度集合或持久文件，下次启动时跳过这些条目。由于 `Zlibrary.download_book` 返回 `(filename, content)` 或 `None`，调用方通常以实际文件名与 `description + "." + extension` 做一致性检查，进一步降低网络重试导致的结果污染风险。

**章节来源**
- [zlibrary_runtime.py:50-58](file://zlibrary_runtime.py#L50-L58)
- [tests/test_zlibrary_runtime.py:116-144](file://tests/test_zlibrary_runtime.py#L116-L144)

### `Zlibrary.py` 的对外方法族

当前实现把所有查询与业务请求委托给私有协程 `_get(path, params, cookies=None)` 与 `_post(path, data, override=False)`，并把 `base` 统一拼接在 `self.domain` 之前。当 `self.domain` 不含 `://` 时，`base` 前缀为 `https://` 并去除尾随斜杠，默认值为 `"1lib.sk"`。

| 类别 | 方法 | 主要参数 | 返回值 | URL 或行为要点 |
| --- | --- | --- | --- | --- |
| 认证 | `login(email, password)` | `email`, `password` | `dict` | `_post("/eapi/user/login", override=True)` |
| 认证 | `login_with_token(remix_userid, remix_userkey)` | `remix_userid`, `remix_userkey` | `dict` | `_get("/eapi/user/profile", cookies={siteLanguageV2=en, remix_userid, remix_userkey})` |
| 认证 | `connect()` | 无 | `Zlibrary` | 依次补完构造函数中缓存的凭据 |
| 个人信息 | `get_profile()` | 无 | `dict` | `/eapi/user/profile` |
| 信息查询 | `get_most_popular(switch_language=None)` | 语言标签 | `dict` | `/eapi/book/most-popular?switch-language=...` |
| 信息查询 | `get_recently()` | 无 | `dict` | `/eapi/book/recently` |
| 信息查询 | `get_user_recommended()` | 无 | `dict` | `/eapi/user/book/recommended` |
| 图书操作 | `delete_user_book(bookid)` | `bookid` | `dict` | `/eapi/user/book/{bookid}/delete` |
| 图书操作 | `unsave_user_book(bookid)` | `bookid` | `dict` | `/eapi/user/book/{bookid}/unsave` |
| 格式查询 | `get_book_formats(bookid, hashid)` | `bookid`, `hashid` | `dict` | `/eapi/book/{bookid}/{hashid}/formats` |
| 捐赠 | `get_donations()` | 无 | `dict` | `/eapi/user/donations` |
| 已下载 | `get_user_downloaded(order=None, page=None, limit=None)` | 分页参数 | `dict` | `/eapi/user/book/downloaded` |
| 系统信息 | `get_extensions()` / `get_domains()` / `get_languages()` | 无 | `dict` | `/eapi/info/extensions/domains/languages` |
| 计划 | `get_plans(switch_language=None)` | 语言标签 | `dict` | `/eapi/info/plans?switch-language=...` |
| 收藏 | `get_user_saved(order=None, page=None, limit=None)` | 分页参数 | `dict` | `/eapi/user/book/saved` |
| 系统信息 | `get_info(switch_language=None)` | 语言标签 | `dict` | `/eapi/info?switch-language=...` |
| 界面 | `hide_banner()` | 无 | `dict` | `/eapi/user/hide-banner` |
| 账户 | `recover_password(email)` | `email` | `dict` | `/eapi/user/password-recovery` |
| 注册 | `make_registration(email, password, name)` | 账号信息 | `dict` | `/eapi/user/registration` |
| 注册 | `resend_confirmation()` | 无 | `dict` | `/eapi/user/email/confirmation/resend` |
| 收藏 | `save_book(bookid)` | `bookid` | `dict` | `/eapi/user/book/{bookid}/save` |
| 推送 | `send_to(bookid, hashid, totype)` | ID/hash/类型 | `dict` | `/eapi/book/{bookid}/{hashid}/send-to-{totype}` |
| 详情 | `get_book_info(bookid, hashid, switch_language=None)` | ID/hash/语言 | `dict` | `/eapi/book/{bookid}/{hashid}?switch-language=...` |
| 相似 | `get_similar(bookid, hashid)` | ID/hash | `dict` | `/eapi/book/{bookid}/{hashid}/similar` |
| 账户 | `make_token_signin(name, id_token)` | OAuth token | `dict` | `/eapi/user/token-sign-in` |
| 账户 | `update_info(email=None, password=None, name=None, kindle_email=None)` | 字段选择性设置 | `dict` | `/eapi/user/update` |
| 搜索 | `search(message=None, yearFrom=None, yearTo=None, languages=None, extensions=None, order=None, page=None, limit=None)` | 搜索与分页参数 | `dict` | `_post("/eapi/book/search", extensions[]→extensions[])` |
| 图片 | `get_image(book)` | `book["cover"]` | `bytes` | 直接 GET `book["cover"]` |
| 下载 | `download_book(book)` | `book["id"]`, `book["hash"]` | `(filename, bytes)` 或 `None` | `/eapi/book/{id}/{hash}/file` 后二次 GET `downloadLink` |
| 配额 | `get_downloads_left()` | 无 | `int` | `downloads_limit` − `downloads_today` |

其中三个调用方式值得单独说明：

1. **`search` 是 POST。** 其余多数方法是 GET。`extensions` 列表会被挂到 `extensions[]` 键上，其他值为 `None` 的字段不参与序列化。
2. **`get_image` 不使用 `_get`。** 它直接拿 `_ensure_session()` 获得的 `AsyncSession` 发起 GET，并在 `status_code == 200` 时才返回 `response.content`，否则返回 `None`。封面地址是独立链接，无需参与用户 cookie。
3. **`download_book` 是分两步的协程。** 第一步请求 `/eapi/book/{id}/{hash}/file`，从 `payload["file"]` 读取 `description` 与 `extension` 拼接原始文件名，再读取 `downloadLink`。第二步复制全局 `HEADERS` 并额外写入 `authority = download_link.split("/")[2]`，再对该地址发起 GET；只有状态码为 200 才返回 `(filename, response.content)`，否则返回 `None`。这是“拿到二进制内容”的核心实现点。

```mermaid
flowchart TD
    Call(["await download_book(book)"]) --> FileMeta["GET /eapi/book/id/hash/file"]
    FileMeta --> PayloadOk{"payload.file 存在？"}
    PayloadOk -->|否| Empty(["返回 None"])
    PayloadOk -->|是| Filename["filename = description + '.' + extension"]
    Filename --> DlHeaders["复制 HEADERS 并插入 authority = host"]
    DlHeaders --> DownloadGet["GET downloadLink with timeout"]
    DownloadGet --> Ok{"status_code == 200"}
    Ok -->|是| Result(["返回 (filename, bytes)"])
    Ok -->|否| Empty
```

**图示来源**
- [Zlibrary.py:300-327](file://Zlibrary.py#L300-L327)

**章节来源**
- [Zlibrary.py:26-340](file://Zlibrary.py#L26-L340)

### Cookie 与会话保持细节

当前 `Zlibrary` 的会话不是“手动维护一个 dict 再每次传入”，而是由以下三层共同完成：

- **`_cookies` 属性**始终返回 `{"siteLanguageV2": "en"}`，当实例上存在 `remix_userid` 与 `remix_userkey` 时追加 `remix_userid` 和 `remix_userkey`。这个属性的取值来自 `login_with_token` / `_set_values` 更新的实例属性，而不是构造参数本身。
- **`_get`** 在未登录且没有显式 `cookies` 时直接返回空 dict `{}`；否则把 `cookies or self._cookies` 交给 `AsyncSession.get`。
- **`_post`** 在未登录且 `override=False` 时返回空 dict；登录后把 `self._cookies` 固定传给 `AsyncSession.post`。

也就是说，“是否已登录”的判断依据是 `self.remix_userid and self.remix_userkey`，而非远程 Cookie 有效性。若远程服务器拒绝过期令牌，`login_with_token` 对应的 `/eapi/user/profile` 可能返回失败响应，`_set_values` 因 `response.get("success")` 不为真而原样返回，不会改写邮箱、姓名、kindle_email、id 与 userkey；此后 `is_logged_in()` 仍基于本地字符串判定。上层应避免把“本地已登录”等同于“远端接受 cookie”，必要时在关键流程失败处重新调用 `get_profile()`。

另一个容易忽略的行为是 `_set_values` 的类型转换：`self.remix_userid = str(user["id"])`，因此无论服务端返回的是数字还是字符串，`is_logged_in()` 都会得到正确的 truthy 结果。这一点与 `load_zlibrary_auth` 中 `str(profile["id"])` 保持一致。

```mermaid
sequenceDiagram
    participant Factory as "create_zlibrary_client"
    participant Client as "Zlibrary"
    participant Session as "AsyncSession"
    participant Server as "/eapi/user/profile"

    Factory->>Client: __init__(remix_userid, remix_userkey, proxies)
    Client-->>Factory: 实例，仅缓存凭据
    Factory->>Client: await login_with_token(id, key)
    Client->>Session: await _ensure_session()
    Client->>Server: GET base + /eapi/user/profile
    Server-->>Client: {success:true, user:{id,name,...}}
    Client->>Client: _set_values 刷新 email/name/kindle_email/remix_*
    Client-->>Factory: 认证响应
    Factory->>Client: get_profile() / search() / download_book()
    Client->>Session: 复用同一连接
    Factory-->>Client: await close() 后退出 session
```

**图示来源**
- [Zlibrary.py:37-90](file://Zlibrary.py#L37-L90)
- [Zlibrary.py:90-140](file://Zlibrary.py#L90-L140)
- [Zlibrary.py:150-172](file://Zlibrary.py#L150-L172)

**章节来源**
- [Zlibrary.py:37-90](file://Zlibrary.py#L37-L90)
- [Zlibrary.py:90-140](file://Zlibrary.py#L90-L140)

### 与普通异步栈的关系说明

`Zlibrary.py` 与 `zlibrary_async.ZlibClient`、`zlibrary_transport.py`、`zlibrary_diamwall.py`、`zlibrary_async_dom.py` 是两套可以共存的 Z-Library 访问方案：

| 维度 | `Zlibrary.py` 当前实现 | `zlibrary_async.*` |
| --- | --- | --- |
| 会话实现 | `curl_cffi.requests.AsyncSession` | `CurlTransport` + DrissionPage 降级 |
| 构造参数 | `email/password`、`remix_userid/remix_userkey`、`domain`、`proxies`、`timeout` | `proxies`、`domain`、`impersonate`、`timeout`、`transport`、`transport_factory` |
| 登录方式 | `login` 与 `login_with_token` 两套协程 | 仅 `login(email, password)` |
| 搜索返回形态 | `search(...)` 返回 eapi JSON | `SearchPaginator` 游标 |
| 下载二进制 | `download_book(book)` 真实下载 | `download_book(link, dest_dir, filename_hint, authors, on_progress)` 流式落盘 |
| 下载入参形式 | 书目 `book["id"]` / `book["hash"]` | 完整下载链接或裸下载令牌 |
| 配额 | `get_downloads_left()` | `get_limits()` |
| 命名策略 | `description + "." + extension` | `book_filename(filename_hint, authors)`，生成 `标题 (作者)` |

两者的共同点在于：都调用 `https://{domain}/eapi/*` 或站点镜像形式的基础路径，都由 `headless` 之外的事务决定是否需要浏览器降级，并且都不能由上层直接拼装 URL——应各自暴露的方法完成。选择 `Zlibrary.py` 通常是在希望继承原有“搜书 + 下载”语义、并希望把 `download_book` 的两段网络纳入自己的重试策略时；选择 `zlibrary_async.*` 则更适合需要分页器、DOM 解析、WAF 挑战解析与 HTML 限额页面的场景。

`zlibrary_async.ZlibClient.download_book` 新增的三项行为值得注意：

1. **`link` 既接受完整 `http(s)://` URL，也接受裸令牌。** 以 `link.startswith("http")` 判断，裸令牌会以 `"{mirror}/dl/{token}"` 形式补齐。
2. **同名且已存在的非空文件会被直接复用，不再发起网络请求。** 目标由 `dest_dir` 或 `ZLIBRARY_DOWNLOAD_DIR` 解析出的 `download_dir` 决定；`resolve_download_dir(None)` 优先取配置，否则回退到模块所在目录的 `output/zlibrary`。
3. **实际落盘通过传输层的 `fetch_binary` 完成。** 若当前 `transport` 没有 `fetch_binary` 属性，会抛出 `ZlibConfigError("当前传输层不支持文件下载")`。

**章节来源**
- [zlibrary_async.py:210-276](file://zlibrary_async.py#L210-L276)

---

## 下载与流式落盘

本节集中说明 zlibrary_async 侧的流式落盘行为，以及它与 `Zlibrary.download_book` 的区别。

### 流式响应、总量与首块校验

`CurlTransport.fetch_binary` 先以 `stream=True` 发出 GET，得到带流式响应的对象；随后对每个可能的请求轮次调用 `_first_chunk` 从流中预取第一块字节，用它做两件事：

1. **状态与内容预检。** 先把 `status` 记录到 `last_status`，再从响应头读取 `Content-Type`。如果状态不是 200，则关闭响应并抛 `ParseFailed`，错误信息中携带 HTTP 状态码。
2. **防页面误落盘。** 预取块的前导空白会被剥离后判断是否以 `<` 开头；若是，则抛 `ParseFailed("下载入口返回的是页面而不是文件: %s")`，并且不会打开任何目标文件句柄。这一步防止 DiamWall 挑战页被写成实际电子书。

预取后，循环继续拉取剩余块。每写完一块就会累积 `written` 长度并按需调用 `on_progress(written, total)`。总量 `total` 来自响应头 `Content-Length`，如果该头不存在则回退为 0。

```mermaid
flowchart TD
    Start(["fetch_binary(url, dest, timeout, on_progress)"]) --> Stream["GET stream=True"]
    Stream --> Challenge{"503 且挑战可求解？"}
    Challenge -->|是| Solve["solve_challenge 后重新请求"]
    Solve --> Stream
    Challenge -->|否| Body["预读第一块 first_chunk"]
    Body --> IsHtml{"以 &lt; 开头？"}
    IsHtml -->|是| Reject["抛 ParseFailed，不创建文件"]
    IsHtml -->|否| Size["Content-Length → total"]
    Size --> Part["创建 dest.part，父目录 mkdir"]
    Part --> WriteLoop["遍历 chunk：写入 .part，累计 written，回调 on_progress"]
    WriteLoop --> CloseResp["关闭响应流"]
    CloseResp --> Atomic["temp.replace(dest)"]
    Atomic --> Done(["返回 path, bytes, total, content_type"])
```

**图示来源**
- [zlibrary_transport.py:228-268](file://zlibrary_transport.py#L228-L268)
- [zlibrary_transport.py:290-346](file://zlibrary_transport.py#L290-L346)

**章节来源**
- [zlibrary_transport.py:228-268](file://zlibrary_transport.py#L228-L268)
- [zlibrary_transport.py:290-346](file://zlibrary_transport.py#L290-L346)

### 原子重命名与失败清理

所有字节先落入 `dest.with_name(dest.name + ".part")`，直到响应完全消费完毕、异常路径也确保 `Close` 之后，才调用 `temp.replace(dest)` 做一次覆盖式替换。这样做的好处是：

- 中途崩溃、网络中断或上层取消都不会留下部分完成的书籍文件。
- 只有成功完成的字节序列才被重命名为正式文件名，便于下游以 `stat().st_size` 判定完整性。

若循环过程中抛出异常，`except BaseException` 分支会调用 `temp.unlink(missing_ok=True)` 删掉残留的 `.part`，再通过 `finally` 关闭响应流。测试 `tests/test_zlibrary_transport.py` 中的 `FetchBinaryTests.test_html_body_is_rejected_and_no_file_written` 正好断言了 HTML 正文被拒后目标路径不会被创建。

**章节来源**
- [zlibrary_transport.py:228-268](file://zlibrary_transport.py#L228-L268)

### Content-Type 推断扩展名与后缀缺失保护

完成下载后，返回值里会带上 `content_type`（来源于响应头 `content-type`）以及经 `headers_get` 安全读取的 `suggested_filename`。扩展名的确定规则是：

1. 若目标路径原本没有后缀（`dest.suffix` 为空），尝试从 `Content-Disposition` 的 `filename*=` 或 `filename=` 中取出合法扩展。
2. 只有 `suffix_of` 能匹配 `\.[A-Za-z0-9]{1,6}` 才认为它是合理后缀；例如 azw3 这类由服务端以 `application/octet-stream` 返回的文件，只能靠提示文件名获得扩展。
3. 若提示文件名也没有合法扩展，回退到 `extension_for_content_type(content_type)`，由 `zlibrary_async_const` 中的 MIME → 后缀表给出常用电子书类型。
4. 两者都为空时，文件名保持不变，不会产生假后缀。

**章节来源**
- [zlibrary_transport.py:230-246](file://zlibrary_transport.py#L230-L246)
- [zlibrary_transport.py:350-390](file://zlibrary_transport.py#L350-L390)
- [zlibrary_async_const.py:36-45](file://zlibrary_async_const.py#L36-L45)

### 文件名规则：`标题 (作者)` 与重复调用幂等

`ZlibClient.download_book` 的目标文件由 `book_filename(title, authors)` 计算得出：

1. `title` 优先取 `filename_hint`；若为空则把 `link` 最后一段 URL segment（去掉 query 与尾部 `/`）做 `unquote` 当作标题。
2. 调用 `book_filename(title, authors)`，它先用 `shorten_title` 清洗 Windows 非法字符并按 `MAX_TITLE_CHARS = 64` 截断，再从 `authors` 中取 `first_author`。
3. `first_author` 接受两种输入形状：字符串，或带 `author` 键的 dict；跳过空串。若有作者则拼接为 `f"{stem} ({author})"`，否则只返回 `stem`。
4. 最终目标为 `directory / book_filename(title, authors)`。
5. 因为文件名已经完全规范化且不包含路径分隔符，调用方即使反复传入 `filename_hint` 为同一个值，也不会改名字，从而满足“重复调用不再改名”的幂等需求。

测试用例覆盖了这一行为：

- `test_existing_file_with_added_extension_is_reused` 说明上一次落盘补写的 `.pdf` 会在下一次以相同 hint 命中。
- `test_file_is_named_title_space_author` 传入 `filename_hint="植物知道地球的奥秘"` 与 `authors=[{"author": "戴维·比尔林"}]`，断言输出路径以 `植物知道地球的奥秘 (戴维·比尔林)` 结尾。
- `test_bare_token_is_expanded_and_hint_is_sanitized` 确认 bare token 被展开为 `https://z-library.sk/dl/abc/..evil`，而文件名本身不含 `/`、`\`、`:`，且落在配置的下载目录内。

**章节来源**
- [zlibrary_async.py:210-276](file://zlibrary_async.py#L210-L276)
- [zlibrary_async_const.py:54-96](file://zlibrary_async_const.py#L54-L96)
- [tests/test_zlibrary_async.py:422-484](file://tests/test_zlibrary_async.py#L422-L484)

### 复用分支与 `reused` 契约

`ZlibClient.download_book` 在把请求交给传输层之前，先用 `_match_existing(target)` 查看目标：

- 精确目标存在且大小大于 0，则视为已下载。
- 否则查找同级目录下 `目标名.*` 的非空候选文件。

命中时立刻返回满进度：`size` 作为 `done`、`total` 和 `bytes`，`total` 同时等于 `size`，`reused` 标记为 `True`，并且直接把 `on_progress(size, size)` 调用一次。未命中时才会走传输层 `fetch_binary`，并最终设置 `outcome["reused"] = False`。

因此上层契约是：收到 `reused=True` 意味着零网络开销，但返回结果中不应再有有效 `content` 字节——真正的 `bytes` 来自文件系统。`zlibrary_async.py` 的返回值结构为 `{"path", "bytes", "total", "reused", "transport", "content_type"}`，其中 `content_type` 与 `transport` 仅在非复用路径填充。

**章节来源**
- [zlibrary_async.py:210-276](file://zlibrary_async.py#L210-L276)
- [zlibrary_async.py:430-446](file://zlibrary_async.py#L430-L446)

### `on_progress` 回调契约

| 参数 | 含义 | 单位 |
| --- | --- | --- |
| `done` | 已写入磁盘的累积字节数 | byte |
| `total` | `Content-Length`，无法获取时为 0 | byte |

触发时机：

- 首次块写完后立即回调一次，用于展示初始百分比与预估总时间。
- 每一个 `chunk` 写完后再次回调，`done` 单调递增。
- `reused` 分支中回调一次，且 `done == total`，便于前端显示“已完成”。

若 `on_progress` 抛出异常，会沿传输层 `try/except BaseException` 向外传播，导致本次下载被视为失败、`.part` 被清理。上层建议在该回调中只做轻量赋值或 UI 队列投递，不要阻塞或做重型 I/O。

**章节来源**
- [zlibrary_transport.py:244-257](file://zlibrary_transport.py#L244-L257)
- [zlibrary_async.py:260-270](file://zlibrary_async.py#L260-L270)

### `Zlibrary.download_book` 与流式版本的对比

| 项目 | `Zlibrary.download_book(book)` | `ZlibClient.download_book(link, dest_dir, filename_hint, authors, on_progress)` |
| --- | --- | --- |
| 输入 | 书目字典，需含 `book["id"]` 与 `book["hash"]` | 完整 URL 或裸下载令牌 |
| 第一次请求 | `/eapi/book/{id}/{hash}/file` 取 metadata | 直连最终下载 URL |
| 第二次请求 | 使用 `authority` 头发起 `downloadLink` 的 GET | 交由传输层处理，必要时求解 DiamWall 挑战 |
| 返回值 | `(filename, bytes)` 或 `None` | `{"path","bytes","total","reused","transport","content_type"}` |
| 落盘 | 调用方负责落盘与命名 | 内置流式落盘、`.part` 原子替换 |
| 命名策略 | `description + "." + extension` | `book_filename(title, authors)`，生成 `标题 (作者)` |
| 进度通知 | 无 | 可选 `on_progress(done, total)` |
| 失败表现 | 第二阶段状态非 200 返回 `None` | 抛 `ParseFailed`，附带 `http_status` |

**章节来源**
- [Zlibrary.py:300-327](file://Zlibrary.py#L300-L327)
- [zlibrary_async.py:210-276](file://zlibrary_async.py#L210-L276)

---

## 依赖关系分析

运行时装配模块的导入边界很窄：`zlibrary_runtime.py` 只导入 `dataclasses.dataclass`、`pathlib.Path`、`Zlibrary` 以及 `env_config.load_zlibrary_env`；所有网络替换点都通过函数的默认参数传入。这种写法意味着测试可以在不覆盖顶层 import 的前提下交换 `client_factory`。

```mermaid
graph LR
    Env["env_config.py"] --> Runtime["zlibrary_runtime.py"]
    Runtime --> ZlibraryPy["Zlibrary.py"]
    Tests["tests/test_zlibrary_runtime.py"] --> Runtime
    TestsEnv["tests/test_env_config.py"] --> Env
    DownloadEbooks["download_ebooks_from_zlibrary.py"] --> Runtime
    BooklistDL["download_from_zlibrary_booklist.py"] --> Runtime
    FixQuota["fix_quota.py"] --> ZlibraryPy
    AsyncStack["zlibrary_async.* + zlibrary_transport.py<br/>+ zlibrary_diamwall.py + zlibrary_async_dom.py"] --> Env
    WebApi["web_api.py"] --> Env
    WebApi --> AsyncStack
    WebApi --> ZlibraryPy
```

**图示来源**
- [zlibrary_runtime.py:1-5](file://zlibrary_runtime.py#L1-L5)
- [tests/test_zlibrary_runtime.py:1-14](file://tests/test_zlibrary_runtime.py#L1-L14)
- [tests/test_env_config.py:1-20](file://tests/test_env_config.py#L1-L20)
- [web_api.py:1-30](file://web_api.py#L1-L30)

**章节来源**
- [zlibrary_runtime.py:1-5](file://zlibrary_runtime.py#L1-L5)
- [tests/test_zlibrary_runtime.py:1-14](file://tests/test_zlibrary_runtime.py#L1-L14)

---

## 性能与可用性考量

### 认证阶段的网络成本

`load_zlibrary_auth` 在 email/password 分支中最多发出三次网络往返：登录一次、`get_profile` 一次，而 `create_zlibrary_client` 会在每个创建的客户端上再调用一次 `login_with_token`。因此在频繁调用 `create_zlibrary_client` 的场景下，推荐先获得一份稳定的 remix 凭据并通过 `ZLibraryAuth` 直接复用它，避免每次启动都重新推导。

### `AsyncSession` 的生命周期

`_ensure_session` 仅在 `self._session is None` 时创建一个 `AsyncSession`，随后一直复用；`close()` 会把当前 session 取出并置空，然后调用它的 `__aexit__`。`Zlibrary` 还提供了 `__aenter__` 与 `__aexit__`，使 `async with Zlibrary(...)` 可以安全释放底层资源。对于长任务，应该让多个请求共用同一个实例，而不要在批处理循环内反复 `Zlibrary(...)`；否则每个实例会打开自己的 `AsyncSession`，增加握手开销。

### `domain` 与 `proxies` 的传递路径

`domain` 是普通的字符串属性，不做白名单校验；真正的 baseURL 由 `base` 属性拼出，不含 `://` 时在前面加 `https://` 并去掉尾部 `/`。它不经过 `normalize_domain`，因此传入非法域名的行为由服务端返回 HTTP 错误承担，而不是在本机快速失败。

`proxies` 的校验反而更严格：非 list/tuple 抛 `ValueError`；第一个元素为空则整体视为无代理。`AsyncSession` 接收的是 `{"http": first, "https": first}` 映射，所以同一份 HTTP(S) 流量都会走到同一个入口。`tests/test_zlibrary_runtime.py` 对 `proxies=http://proxy.invalid:8080` 的断言也印证了 env 值会被转换为列表 `["http://proxy.invalid:8080"]` 再交给工厂。

### 下载方法的稳定性

`Zlibrary.download_book` 有两段请求，每段都可能超时会失败：

- 第一段获取 `description` / `extension` / `downloadLink`，若返回体没有 `file` 键会抛 `KeyError`。
- 第二段使用复制后的 `HEADERS`，并补充 `authority` 头来命中下载服务主机；`status_code != 200` 时返回 `None`。

目前模块没有对这两种失败做统一包装，也没有内置超时外的重试。对外建议：

1. 对 `download_book` 的第一段增加较短的网络超时。
2. 对第二段根据文件大小放宽超时，并区分 `None`（远端不可达或 4xx）与网络异常。
3. 若 `payload["file"]` 不存在，应视为“这本书没有可用文件”而非继续重试同名书名。

`zlibrary_async.ZlibClient.download_book` 的稳定性还依赖传输层：

- 它要求 `transport.fetch_binary` 存在，否则立即抛出 `ZlibConfigError`，避免下游误判为“文件为空”。
- 下载前先检查目标文件是否已存在且大小大于 0，满足条件时返回 `{"reused": True, "bytes": ...}`，零成本跳过整次网络往返。
- 目标目录由 `dest_dir` 或 `self.download_dir` 决定；后者优先取 `.env` 中 `ZLIBRARY_DOWNLOAD_DIR`，再回退到 `output/zlibrary`。
- 实际落盘期间使用 64 KiB 的固定 chunk 大小（`CHUNK_SIZE = 1 << 16`），每次写入都会触发一次 `on_progress`。
- 目标目录通过 `directory.mkdir(parents=True, exist_ok=True)` 创建，失败时传播原始 OSError。
- **对没有 `fetch_binary` 的传输层直接报错，而不是静默返回空结果。** 这已在 `tests/test_zlibrary_transport.py` 中作为回归保护：若某传输实现遗漏该方法，会得到明确的 `ZlibConfigError("当前传输层不支持文件下载")`。

`ZLIBRARY_DOWNLOAD_DIR` 的环境解析在 `env_config.load_zlibrary_env` 中完成：匹配 `ZLIBRARY_DOWNLOAD_DIR` 时写入 `config["download_dir"]`，并对值调用 `strip()` 和 `.replace("\\", "/")`。这意味着 Windows 风格的反斜杠路径会被归一化为正斜杠，例如 `E:\zth\books` → `E:/zth/books`。测试 `test_download_dir_normalizes_backslashes` 对此做了明确断言，缺失时 `download_dir` 默认为空字符串，再由 `ZlibClient.resolve_download_dir` 还原为 `output/zlibrary`。

### 配额语义

`get_downloads_left()` 的实现是 `user.get("downloads_limit", 10) - user.get("downloads_today", 0)`。也就是说：

- 普通账号默认的 `downloads_limit` 是 `10`。
- 若服务端未返回 `downloads_today`，默认从 0 开始扣减。
- 结果为负数时表示当日已超额，上游应停止继续提交下载请求。

该调用每次都打一次 `get_profile()`，高频循环中应缓存或合并统计。

`web_api.py` 中的 `/api/zlib/recommended` 端点则展示了另一个常见的配额观察点：它调用 `get_user_recommended()` 后，只截断到 `max(1, min(limit, 100))` 条，默认 `limit=24`；同时在每条返回记录里保留了 `last_status` 与 `source_domain`，便于前端排查是哪一次 `/eapi/user/book/recommended` 返回了空集或失败。

**章节来源**
- [zlibrary_runtime.py:14-58](file://zlibrary_runtime.py#L14-L58)
- [Zlibrary.py:26-57](file://Zlibrary.py#L26-L57)
- [Zlibrary.py:300-327](file://Zlibrary.py#L300-L327)
- [zlibrary_async.py:210-276](file://zlibrary_async.py#L210-L276)
- [env_config.py:54-65](file://env_config.py#L54-L65)
- [web_api.py:606-646](file://web_api.py#L606-L646)

---

## 常见问题排查

### 认证失效：Cookie 过期后需重新走 `login_with_token` 或 `get_profile`

**现象：** `search`、`get_profile` 等方法返回空 dict `{}`，或者返回的 `user` 字段未更新，远程接口返回鉴权失败。

**原因：** `is_logged_in()` 只看 `self.remix_userid` 与 `self.remix_userkey` 是否为真；cookie 是由 `login_with_token` 调用成功后由远端写入的身份，一旦远端撤销或重置，本地字符串仍然存在。此外 `_get` / `_post` 在未登录时直接返回空 dict，不会提示具体的 HTTP 状态。

**处理方法：**

1. 在工作流中对 `get_profile()` 返回值做空检查和 `success` 检查，不要假设总是非空。
2. 若失败，重新 `await client.login_with_token(remix_userid, remix_userkey)` 或 `await client.connect()`，使 `_set_values` 有机会重写实例字段。
3. 如果连 `login_with_token` 也不成功，说明需要重新运行 `load_zlibrary_auth` 获取新的 `remix_userkey`；前提是 `.env` 中存在 email 与 password，否则只能更新 remix 字段。
4. 使用 `async with Zlibrary(...)` 确保最后一次 `close()` 被执行，避免事件循环内残留的 session。

**章节来源**
- [Zlibrary.py:90-140](file://Zlibrary.py#L90-L140)
- [Zlibrary.py:150-172](file://Zlibrary.py#L150-L172)

### 配额不足：`get_downloads_left()` 返回非正数

**现象：** 计算出的当日剩余次数为 0 或更小，下游不再发起下载。

**原因：** 默认 `downloads_limit` 为 10，减去 `downloads_today` 后即为剩余数；超过限制后继续调用 `get_downloads_left()` 会得到负数，而不是由服务端拒绝。

**处理方法：**

1. 优先在每批开始前调用一次 `get_profile()`，缓存 `downloads_limit` 与 `downloads_today`，减少重复请求。
2. 若数值已耗尽，等待次日或通过账号变更提升限额。
3. 在 `web_api.py` 的批量下载流程中，每次下载后还会调用一次 `get_limits()["daily_remaining"] <= 0` 来判断是否继续；超出限制会主动 `break` 中断整轮下载。
4. 观察 `fix_quota.py` 的行为，它把旧脚本中失败的计数逻辑改为集中上报配额超限；新增的批量任务应沿用同样的终止语义，避免把“配额用完”误当作“网络失败”。

**章节来源**
- [Zlibrary.py:383-391](file://Zlibrary.py#L383-L391)
- [web_api.py:560-583](file://web_api.py#L560-L583)

### `remix_userkey` 缺失：`ValueError("缺少必要的认证信息：remix_userid 和 remix_userkey")`

**现象：** 在 `create_zlibrary_client` 处抛出该 `ValueError`。

**定位路径：**

1. 如果是 `load_zlibrary_auth` 在 email/password 分支抛出，应先确认 `temp_client.get_profile()` 的返回值确实含有 `user` 键；否则 `["user"]` 会抛出 `KeyError`，而不是上述 `ValueError`。
2. 如果是 `create_zlibrary_client` 抛出，说明传入的 `ZLibraryAuth` 中 `remix_userid` 或 `remix_userkey` 为空字符串。
3. 最上游原因是 `.env` 中既没有完整的 `ZLIBRARY_EMAIL` 与 `ZLIBRARY_PASSWORD`，也没有完整的 `ZLIBRARY_REMIX_USERID` 与 `ZLIBRARY_REMIX_USERKEY`。

**处理方法：**

1. 先核对 `.env` 中四个键的大小写和前后空格；`load_zlibrary_env` 使用逐行解析，注释与 `export` 前缀之外的脏数据会影响值。
2. 首次启用 email/password 时，确认临时客户端的 `login` 能成功，并且 `get_profile()["user"]` 可读。
3. 用 `tests/test_zlibrary_runtime.py` 中的 `client_factory` 方式在非网络环境下验证分支，避免凭据问题被掩埋成远程错误。

**章节来源**
- [zlibrary_runtime.py:36-48](file://zlibrary_runtime.py#L36-L48)
- [tests/test_zlibrary_runtime.py:88-115](file://tests/test_zlibrary_runtime.py#L88-L115)

### 下载相关常见问题

#### 流式下载未完成时留下半成品

**现象：** 目标路径出现带有 `.part` 后缀的中间文件。

**原因：** 正常情况下 `except BaseException` 分支会删除 `.part`；只有在进程被内核强杀、断电、容器 OOM 杀死，或磁盘空间不足导致 write 直接 SIGKILL 的情况下才会遗留残档。

**处理方法：**

1. 扫描 `dest_dir` 下所有 `.part` 文件并移除后再继续任务。
2. 若 `.part` 大小与 `Content-Length` 相等但文件名未改名，可在上层做一次迁移：移动到目标名。
3. 日志中打印 `on_progress` 的终值与 `total`，以便区分“网络中断”和“服务端返回 0 字节”。

**章节来源**
- [zlibrary_transport.py:244-257](file://zlibrary_transport.py#L244-L257)

#### 服务器只返回 HTML 却生成了空扩展名文件

**现象：** 下载的并非电子书，而是挑战页或 404 页面。

**原因：** 这种情况会被 `ParseFailed` 拦截，正常路径下不会生成目标文件。但如果外层吞掉了该异常并继续处理 `result["path"]`，就可能读到错误内容。

**处理方法：**

1. 不要把 `download_book` 的返回值当作布尔量；失败时应以 `reused` 之外是否出现 `ParseFailed` 异常为准。
2. 若目标是 GUI 或 Web 面板，应在收到响应后检查 `result["bytes"] > 0`。
3. 注意 `Content-Length` 可能为 0：此时 `total` 也是 0，但响应体可能仍有少量校验字符（已由 `<` 前缀检查覆盖）。

**章节来源**
- [zlibrary_transport.py:230-246](file://zlibrary_transport.py#L230-L246)
- [zlibrary_transport.py:248-257](file://zlibrary_transport.py#L248-L257)

#### 复用分支的 `on_progress` 行为不一致

**现象：** 某次下载调用了两次 `on_progress`，另一次只调用了一次。

**原因：** 复用分支只会调用一次 `on_progress(size, size)`；真实流式分支会在首块与每个 chunk 各调一次。这是设计上的差异，上层应保证 `on_progress` 幂等。

**处理方法：** 在 UI 回调中不要用 `done += value` 累加，而应以返回的绝对 `done` 值为准。

**章节来源**
- [zlibrary_async.py:260-270](file://zlibrary_async.py#L260-L270)

#### 传输层没有 `fetch_binary` 时报错路径

**现象：** 调用 `download_book` 时抛出 `ZlibConfigError("当前传输层不支持文件下载")`。

**原因：** 构建 `ZlibClient` 时使用的 `transport` 对象（或 `transport_factory` 返回的对象）没有实现 `fetch_binary` 方法。常见于使用了只支持 `fetch` 的 mock 或极简传输实现，而不是真实的 `CurlTransport`。

**处理方法：**

1. 检查调用处的 `transport` / `transport_factory` 参数是否指向了能实现 `fetch_binary(url, dest, timeout, on_progress)` 的对象。
2. 若在单元测试中替换传输层，需要实现 `fetch_binary` 方法并模拟流式响应体，或直接使用 `CurlTransport(session_factory=lambda: fake_session)`。
3. 断言期望的异常类型为 `ZlibConfigError`，并用 `str(exc)` 校验消息中包含“当前传输层不支持文件下载”。

**章节来源**
- [zlibrary_async.py:238-252](file://zlibrary_async.py#L238-L252)
- [tests/test_zlibrary_transport.py:210-277](file://tests/test_zlibrary_transport.py#L210-L277)

### 网络超时与稳定性建议

当前 `Zlibrary` 所有网络调用都带有 `timeout=self.timeout`，默认 `TIMEOUT_TOTAL = 180.0`；`search`、`get_downloads_left`、`get_profile` 等协程也会传播超时。但仍需注意以下几点：

1. **没有自动重试。** `download_book`、`search`、`get_downloads_left` 都没有重试层，第一次失败就会向上传播。
2. **`download_book` 两段都应该单独重试。** 第一段失败通常是“书目不可下载”，第二段失败更可能是下载主机不可达，两者恢复策略不同。
3. **`get_profile` 失败不应静默吞掉。** `_get` 在未登录且无显式 cookie 时返回空 dict，上层若不检查返回值，会把“未登录”误读为“空搜索结果”。
4. **长时间任务的取消点。** 由于协程都带超时，外层可以用 `asyncio.wait_for` 包裹整个批次，避免单条书目卡死整次扫描。

`zlibrary_async` 侧的风险面则集中在 `fetch` 与 `fetch_binary`：

- `CurlTransport.fetch` 遇到 `503` 会尝试求解 DiamWall 挑战一次，失败时返回 HTML 而非 JSON，最终被上层解析为 `ParseFailed`。
- `CurlTransport.fetch_binary` 在循环里最多重试一次 503 挑战；全部失败后抛 `ParseFailed("DiamWall 挑战后仍无法下载: %s" % url)`，`http_status=503`。
- 即使 HTTP 状态是 200，`fetch_binary` 仍会检查响应体前 20 字节；以 `<` 开头的正文一律被视为页面而不是文件，抛 `ParseFailed("下载入口返回的是页面而不是文件: %s" % url)`。**这一步防止把 DiamWall 挑战页写成实际的书籍文件。**
- `BrowserTransport.fetch` 只允许 GET，POST 会抛 `ZlibConfigError`；它内部委托给 `CurlTransport`，同时把 `waf_solved` 与 `last_status` 同步回传，因此 `dialing_browser` 场景下的诊断字段依然准确。

**章节来源**
- [Zlibrary.py:1-5](file://Zlibrary.py#L1-L5)
- [Zlibrary.py:79-105](file://Zlibrary.py#L79-L105)
- [Zlibrary.py:300-340](file://Zlibrary.py#L300-L340)
- [zlibrary_transport.py:170-206](file://zlibrary_transport.py#L170-L206)
- [zlibrary_transport.py:254-290](file://zlibrary_transport.py#L254-L290)
- [tests/test_zlibrary_transport.py:150-200](file://tests/test_zlibrary_transport.py#L150-200)

### Mock 服务器的下载历史路径

**现象：** 旧的文档把模拟 `download_history` 的服务器路径写作 `/users/dstats.php`，但实际客户端并未使用该端点。

**原因：** 当前 `Zlibrary.get_downloads_left()` 是通过 `get_profile()` 取得用户字段后计算 `downloads_limit - downloads_today`，而历史记录查询走的是 `/eapi/user/book/downloaded`，与 `/rpc.php` 上的验证码流程完全分离。

**处理方式：** 测试中的 mock 服务器应使用 `/users/downloads` 对应下载历史查询，这与实际调用路径一致；这一改动已由 `tests/test_zlibrary_runtime.py` 中的运行时交互用例验证，不影响 `get_downloads_left` 的计算逻辑，也不再需要从 `/users/dstats.php` 派生剩余次数。

**章节来源**
- [Zlibrary.py:200-215](file://Zlibrary.py#L200-L215)
- [Zlibrary.py:357-370](file://Zlibrary.py#L357-L370)
- [tests/test_zlibrary_runtime.py:16-144](file://tests/test_zlibrary_runtime.py#L16-144)

### 书单与推荐页面的适配

当前 Web 面板中 `EAPI_READ_ONLY` 仍声明了 `"recommended": ("get_user_recommended", ())`，但真正对外服务的 `/api/zlib/recommended` 并不走这层反射表——它直接在 `zlib_recommended` 中调用 `get_user_recommended()` 并完成字段清洗。这样做的目的在于：

- **对书籍链接按当前站点归一为 10 位 token。** `_book_token(href)` 只对形如 `/book/<token>/` 的链接做截取；若 `href` 中不含 `/book/`，或提取出的片段自身还含 `/` 与 `..`，则返回空字符串。
- **丢弃占位封面。** `_usable_cover` 在封面为空、命中 `cover-not-exists`，或以非 `http` 协议的形式出现 `//` 时清空返回值，从而避免前端渲染破损的图片卡片。
- **限制返回条数。** 切片上限由 `min(limit, 100)` 控制，最低返回 1 条，`limit` 默认 `24`。
- **返回源站与上次状态。** 除了 `items` 与 `total`，还包含 `source_domain`、`transport="eapi"` 与 `last_status`，便于定位哪一次 eapi 调用失败。

书单取书的路径则是 `booklist_books(list_url, page)`，由 `web_api.py` 的 `/api/zlib/booklists/books` 转发；详情页的作者是/格式/大小来源于 DOM 解析返回的真实标记，而不是旧的 papi BooklistItem 结构，因此不再依赖已移除的 papi 路径。`download_history` 则改用 `date_from` / `date_to` 日期范围参数，并与 `page` 一起封装进 `DownloadsPaginator`，与首页展示的历史记录视图解耦。

**章节来源**
- [web_api.py:72-90](file://web_api.py#L72-L90)
- [web_api.py:225-232](file://web_api.py#L225-L232)
- [web_api.py:346-374](file://web_api.py#L346-L374)
- [web_api.py:588-646](file://web_api.py#L588-L646)

### 测试层面的适配提醒

自全仓库重构为 curl_cffi 异步实现后，`tests/test_zlibrary_runtime.py` 已从同步 `unittest.TestCase` 迁移到 `unittest.IsolatedAsyncioTestCase`，所有用例都使用 `async def test_*`，断言通过 `assertEqual` 检查：

| 用例 | 主要断言 |
| --- | --- |
| `test_load_zlibrary_auth_exchanges_email_password_for_tokens` | 工厂收到 `proxies` 列表；调用顺序为 `login → get_profile → close`；结果为 `ZLibraryAuth(remix_userid="42", remix_userkey="abc-token")` |
| `test_load_zlibrary_auth_uses_existing_tokens_without_login` | env 有 remix 字段时 `client_factory` 不被调用 |
| `test_client_is_closed_even_when_the_profile_call_fails` | `get_profile` 抛异常时仍执行 `close()` |
| `test_create_zlibrary_client_requires_auth_and_authenticates_tokens` | 空 `ZLibraryAuth` 抛 `ValueError`；有效凭证返回注入的 `client_factory` 类型，并调用 `login_with_token(remix_userid, remix_userkey)` |
| `test_find_pending_result_files_filters_processed_entries` | 已存在于 `processed_files` 的路径被过滤 |

`tests/test_env_config.py` 新增了对 `ZLIBRARY_DOWNLOAD_DIR` 的反斜杠归一化断言，并用 `sorted(config)` 校验键集里包含 `download_dir`；`tests/test_zlibrary_transport.py` 的 `FetchBinaryTests.test_html_body_is_rejected_and_no_file_written` 断言 200 响应中的 HTML 正文会抛出 `ParseFailed`，且目标路径不会被创建；`tests/test_zlibrary_async.py` 则新增了 `test_file_is_named_title_space_author` 等用例，用于验证新签名的 `download_book` 使用 `authors` 生成 `标题 (作者)` 风格文件名，以及在传输层缺少 `fetch_binary` 时抛出明确的 `ZlibConfigError`。阅读现有文档或调用示例时应特别留意这些变化：`load_zlibrary_auth` 必须 `await`，不能按同步函数使用；`create_zlibrary_client` 也是协程；返回的客户端是一个支持 `_get` / `_post` / `get_profile` / `search` / `download_book` 等协程的对象，而不是一个已立即登录的阻塞对象。

**章节来源**
- [tests/test_zlibrary_runtime.py:1-144](file://tests/test_zlibrary_runtime.py#L1-L144)
- [tests/test_env_config.py:97-114](file://tests/test_env_config.py#L97-L114)
- [tests/test_zlibrary_transport.py:150-200](file://tests/test_zlibrary_transport.py#L150-200)
- [tests/test_zlibrary_async.py:422-484](file://tests/test_zlibrary_async.py#L422-L484)

---

## 结论

`zlibrary_runtime.py` 目前是 Z-Library 同步语义的异步运行装配层，负责三件事：

1. 把 `.env` 中的短期账号凭据升级为长期 `ZLibraryAuth`。
2. 以 `client_factory` 注入点隔离真实网络，使单元测试只需模拟 `login`、`get_profile`、`login_with_token`、`close` 四个协程。
3. 用 `find_pending_result_files` 配合外部进度集合，为批量去重提供稳定的路径列表。

`Zlibrary.py` 是当前对 eapi 的实际 HTTP 客户端：`domain` 控制基础域名，`proxies` 经 `_fold_proxies` 统一后传入 `AsyncSession`，`HEADERS` 携带 User-Agent 与 Accept，cookie 由 `_cookies` 属性动态组成，而 `login` 与 `login_with_token` 构成两种会话建立路径。对外方法族覆盖了登录、个人资料、搜索、下载、图片、已下载、收藏、计划、注册、验证码与配额查询等能力；`download_book` 是唯一真正发起二次二进制下载的公开方法，`get_downloads_left` 则以 `downloads_limit` 默认 10 表达“普通账号每天 10 本”的配额概念。

在同一仓库中，`zlibrary_async.*` 提供了另一组互补接口：它以 `ZlibClient.from_env` 为中心，把 proxy、domain、browser 降级与 DOM 分页解析收拢进分页器体系，并把下载行为收束到 `download_book(link, dest_dir, filename_hint, authors=None, on_progress)`。这个接口的特点是：

- 入参 `link` 兼容完整 URL 与裸下载令牌。
- 同名非空目标文件命中后直接返回，零网络开销。
- 落盘路径由 `ZLIBRARY_DOWNLOAD_DIR` 或回退到 `output/zlibrary` 决定。
- 实际 I/O 由 `CurlTransport.fetch_binary` 完成，使用 `stream=True` 分块拉取，预读首块做 HTML 检测，全部写入临时 `.part` 后再原子 `replace`，失败时清理残档。
- `Content-Type` 与 `Content-Disposition` 共同决定最终后缀，无后缀时补扩展。
- 对每个 chunk 与首次写入后都调用 `on_progress(done, total)`，复用分支也以 `(size, size)` 跑一次满进度。
- **文件名由 `zlibrary_async_const.book_filename(title, authors)` 计算，生成“标题 (作者)”样式；无作者时只使用标题，且不包含扩展名，因此重复调用同一个 hint 不会改变文件名。**
- **若传输层没有 `fetch_binary`，会立即抛 `ZlibConfigError("当前传输层不支持文件下载")`，避免把缺失能力误报为“文件为空”。**

`web_api.py` 则在此基础上暴露了两个关键的 REST 入口：`/api/zlib/recommended` 调用 `get_user_recommended`，对书籍链接按当前站点归一为 10 位 token 并丢弃占位封面，`limit` 默认 24；`/api/zlib/booklists/books` 调用 `booklist_books(list_url, page)`，以 DOM 中的真实标记解析作者、格式与大小，不再依赖已移除的 papi BooklistItem 路径。旧版的 `/api/zlib/eapi/{endpoint}` 虽然仍保留在 `EAPI_READ_ONLY` 表中，但不再承载书单或推荐的主数据流。

对新的工作流脚本而言，首选做法仍是 `load_zlibrary_auth` + `create_zlibrary_client` 的装配入口，而不是直接拼装 `/eapi/*` URL 或直接读写 `.env` 文本。这样可以同时获得工厂注入带来的可测试性、统一的 timeout 语义、稳定的 Cookie 生命周期，以及对认证失效、配额不足、`remix_userkey` 缺失、DiamWall 挑战失败和网络超时的单一解释面。

[本节为总结性内容，不分析具体代码，因此不列出章节来源]