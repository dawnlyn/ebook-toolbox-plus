# 异步 Z-Library 客户端（const / transport / dom / 客户端）

<cite>
**本文引用的文件**   
- [zlibrary_async_const.py](file://zlibrary_async_const.py)
- [zlibrary_transport.py](file://zlibrary_transport.py)
- [zlibrary_diamwall.py](file://zlibrary_diamwall.py)
- [zlibrary_async_dom.py](file://zlibrary_async_dom.py)
- [zlibrary_async.py](file://zlibrary_async.py)
- [env_config.py](file://env_config.py)
- [zlibrary_runtime.py](file://zlibrary_runtime.py)
- [Zlibrary.py](file://Zlibrary.py)
- [tests/test_zlibrary_async.py](file://tests/test_zlibrary_async.py)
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
| 下载行为 | 仅返回绝对地址字符串，客户端不发起下载 | 由上层脚本控制 |

这两个栈没有互相导入；它们都只通过 `env_config.load_zlibrary_env` 读取 `.env`，并通过调用方把代理列表传给传输层。这样设计的目的，是让新的异步路径可以独立演进，同时保留旧 `Zlibrary` 类的现有调用方。

## 项目结构

```mermaid
graph TB
    subgraph "配置"
        ENV["env_config<br/>load_zlibrary_env"]
    end

    subgraph "新异步客户端"
        CONST["zlibrary_async_const<br/>常量与异常"]
        CLIENT["zlibrary_async.ZlibClient"]
        DOM["zlibrary_async_dom<br/>分页器与解析函数"]
        DIAMWALL["zlibrary_diamwall<br/>挑战页求解"]
        TRANSPORT["zlibrary_transport.Transport<br/>CurlTransport / BrowserTransport"]
    end

    subgraph "外部网络"
        ZL["Z-Library 未公开 API"]
    end

    ENV --> CLIENT
    CLIENT --> CONST
    CLIENT --> DOM
    CLIENT --> TRANSPORT
    DOM --> CONST
    TRANSPORT --> CONST
    TRANSPORT --> DIAMWALL
    TRANSPORT --> ZL
```

**图源**   
- [zlibrary_async.py:1-60](file://zlibrary_async.py#L1-L60)
- [zlibrary_transport.py:1-30](file://zlibrary_transport.py#L1-L30)
- [env_config.py:28](file://env_config.py#L28)

本项目的职责边界比较清晰：`zlibrary_async_const.py` 只提供常量与异常类型；`zlibrary_transport.py` 负责 HTTP 握手、TLS 指纹、挑战重试以及浏览器回退；`zlibrary_diamwall.py` 是一个纯 Python 挑战解答器；`zlibrary_async_dom.py` 只操作内存中的 HTML；最终 `ZlibClient` 把它们组合成面向业务的搜索、详情、限额、下载历史与书单接口。

**小节来源**   
- [zlibrary_async.py:1-45](file://zlibrary_async.py#L1-L45)
- [zlibrary_transport.py:1-30](file://zlibrary_transport.py#L1-L30)
- [zlibrary_async_const.py:1-20](file://zlibrary_async_const.py#L1-L20)

## 核心组件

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
| `ParseFailed` | `parse_failed` | HTML 选择器缺失、JSON 不合法、DOM 字段格式异常 |
| `EmptyQueryError` | `empty_query` | `search` 或 `full_text_search` 未提供查询 |
| `NoIdError` | `no_id` | `get_by_id` 缺少书籍 ID 或 `booklist_books` 缺少书单引用 |
| `ZlibConfigError` | `config_error` | 非法域名、`proxies` 类型、日期类型非法、`page` 类型错误 |
| `ZlibTimeout` | `timeout` | 底层异步任务被取消 |
| `ZlibError` | `zlib_error` | 其他未在子类覆盖的失败 |

此外还定义了 `Extension`、`OrderOptions`、`Language` 三个枚举，用于表示扩展名、排序方式及语言代码。枚举值的字符串形式才是实际拼接到请求上的内容。

**小节来源**   
- [zlibrary_async_const.py:1-100](file://zlibrary_async_const.py#L1-L100)
- [zlibrary_async_const.py:100-200](file://zlibrary_async_const.py#L100-L200)

### 传输层：`zlibrary_transport`

`zlibrary_transport` 暴露了三层协作结构。

`build_proxies` 接收调用方传入的 `proxies`，如果不是 `list` 或 `tuple` 则抛出 `ZlibConfigError`；若第一个元素不带协议前缀也会抛出 `ZlibConfigError`。正常分支以 `{http, https}: first_proxy_url` 的形式交给 curl 会话。模块本身不保存代理字符串以外的任何配置。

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

顶层 `Transport` 把两种实现桥接为一个统一接口：默认先用 curl；遇到 513/517 时创建浏览器通道，并且如果浏览器响应附带 cookie，立即把这些 cookie 吸收到 curl 会话中，让后续 curl 调用继续使用这份身份。`name` 属性在从未使用浏览器时返回 `"curl"`，否则返回 `"browser"`。

**小节来源**   
- [zlibrary_transport.py:1-60](file://zlibrary_transport.py#L1-L60)
- [zlibrary_transport.py:60-160](file://zlibrary_transport.py#L60-L160)
- [zlibrary_transport.py:160-220](file://zlibrary_transport.py#L160-L220)
- [zlibrary_transport.py:220-256](file://zlibrary_transport.py#L220-L256)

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

**小节来源**   
- [zlibrary_async_dom.py:1-45](file://zlibrary_async_dom.py#L1-L45)
- [zlibrary_async_dom.py:45-160](file://zlibrary_async_dom.py#L45-L160)
- [zlibrary_async_dom.py:160-260](file://zlibrary_async_dom.py#L160-L260)
- [zlibrary_async_dom.py:260-370](file://zlibrary_async_dom.py#L260-L370)
- [zlibrary_async_dom.py:370-562](file://zlibrary_async_dom.py#L370-L562)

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
    alt 登录成功
        Client->>Client: 记录 cookies、profile、logged_in
        Client-->>Call: profile
    else 验证失败或状态非 200
        Client->>Client: 抛出 LoginFailed
    end
```

**图源**   
- [zlibrary_async.py:150-225](file://zlibrary_async.py#L150-L225)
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

**小节来源**   
- [zlibrary_async.py:60-150](file://zlibrary_async.py#L60-L150)
- [zlibrary_async.py:201-380](file://zlibrary_async.py#L201-L380)
- [tests/test_zlibrary_async.py:272-306](file://tests/test_zlibrary_async.py#L272-L306)

## 架构总览

下图展示一个典型的端到端请求流：环境变量经 `load_zlibrary_env` 进入 `ZlibClient`，随后交给 `Transport`，再由 curl 或本地浏览器完成实际网络访问。

```mermaid
graph LR
    ENV[".env<br/>env_config.load_zlibrary_env"]
    CLIENT["ZlibClient"]
    TRANS["Transport"]
    CURL["CurlTransport"]
    BROWSE["BrowserTransport"]
    WALL["zlibrary_diamwall"]
    SITE["Z-Library"]

    ENV --> CLIENT
    CLIENT --> TRANS
    TRANS --> CURL
    TRANS --> BROWSE
    CURL --> WALL
    WALL --> CURL
    CURL --> SITE
    BROWSE --> SITE
```

**图源**   
- [zlibrary_async.py:60-150](file://zlibrary_async.py#L60-L150)
- [zlibrary_transport.py:220-256](file://zlibrary_transport.py#L220-L256)
- [zlibrary_diamwall.py:40-90](file://zlibrary_diamwall.py#L40-L90)

### 下载防护处理流程图

```mermaid
flowchart TD
    Start["发出 HTTP 请求"] --> Status["读取状态码与响应体"]
    Status --> Challenge{"状态为 503<br/>且是挑战页?"}
    Challenge -->|否| ReturnCurl["返回 curl 响应"]
    Challenge -->|是| Solve["解析挑战并计算证明"]
    Solve --> Solved{"本地求解成功?"}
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
        +login(email, password)
        +logout()
        +search(q, ...)
        +full_text_search(q, ...)
        +get_by_id(book_id)
        +get_limits()
        +download_history(page, ...)
        +search_public_booklists(q, ...)
        +search_private_booklists(q, ...)
        +booklist_books(list_ref, page)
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

    class Transport
    class CurlTransport
    class BrowserTransport

    Paginator <|-- SearchPaginator
    Paginator <|-- BooklistPaginator
    Paginator <|-- DownloadsPaginator
    ZlibClient --> Transport : "持有"
    ZlibClient --> Paginator : "创建并缓存"
    Transport --> CurlTransport : "封装"
    Transport --> BrowserTransport : "按需创建"
    SearchPaginator --> BookItem : "解析"
    BooklistPaginator --> BooklistItem : "解析"
    BooklistItem --> BookItem : "预载预览"
```

**图源**   
- [zlibrary_async.py:60-160](file://zlibrary_async.py#L60-L160)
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
- [zlibrary_async.py:317-338](file://zlibrary_async.py#L317-L338)
- [zlibrary_async_const.py:20-30](file://zlibrary_async_const.py#L20-L30)
- [tests/test_zlibrary_async.py:272-306](file://tests/test_zlibrary_async.py#L272-L306)

## 依赖关系分析

| 模块 | 直接外部依赖 | 本仓库间接依赖 |
|---|---|---|
| `zlibrary_async_const` | `enum.Enum` | 无 |
| `zlibrary_diamwall` | `hashlib`、`re`、`time` | `zlibrary_async_const.ParseFailed`、`ZlibError` |
| `zlibrary_transport` | `asyncio`、`urllib.parse.urlparse` | `zlibrary_async_const`、`zlibrary_diamwall`、`curl_cffi.requests`、`DrissionPage` |
| `zlibrary_async_dom` | `bs4.BeautifulSoup`、`urllib.parse.quote` | `zlibrary_async_const.clamp_count`、`ParseFailed` |
| `zlibrary_async` | `datetime.date`、`urllib.parse.quote` | `env_config`（运行时）、`zlibrary_async_const`、`zlibrary_async_dom`、`zlibrary_transport` |

`curl_cffi` 和 `DrissionPage` 均在运行时才真正 import，这意味着导入这两个模块并不必然导致浏览器组件可用。`Transport.close()` 会对 curl 会话安全关闭，而对浏览器通道调用 `close`，而 `BrowserTransport.close` 返回 `None`；`ChromiumPage.quit()` 则在 `_read_sync` 的 `finally` 块中确保释放。

`Proxy` 配置由外层 `.env` 决定，经过 `env_config.load_zlibrary_env` 后变成 `proxies` 列表，再由 `build_proxies` 转换为 curl 所需的 `{http, https}` 字典。传输层不持久化代理地址。

**小节来源**   
- [zlibrary_transport.py:1-40](file://zlibrary_transport.py#L1-L40)
- [zlibrary_async.py:120-160](file://zlibrary_async.py#L120-L160)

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
| 下载行为 | 仅返回绝对地址字符串 | 由 `zlibrary_runtime` 调用方的下载流程决定 |
| 配置读取 | `from_env` 调用 `load_zlibrary_env` | `zlibrary_runtime` 也调用 `load_zlibrary_env` |
| 下载历史路径 | `/users/downloads` | 曾通过 `/users/dstats.php` 等旧形态 |
| 下载历史日期格式 | ISO `YYYY-MM-DD` | 旧实现使用两位年份 `YY-MM-DD` |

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
6. **超时粒度**。全局超时来自 `TIMEOUT_TOTAL`，既作用于 curl 的 socket-level timeout，也传给浏览器页面加载等待。若希望区分 DNS/TLS、页面渲染与 HTML 解析，应由调用方自行捕获 `ZlibTimeout` 或 `ParseFailed`。
7. **内存边界**。DOM 解析只处理 `response["html"]` 字符串；分页器也不会批量拉取所有页。大规模批量拉取应控制 `count`，避免 `result` 切片和 `to_dict` 拷贝放大内存。

目前没有针对单个请求的连接池参数或最大重试次数可调项；如需精细控制，应在应用层包装 `Transport`。

## 故障排查指南

### 登录失败

`LoginFailed` 可能在三种情况下抛出：

| 情形 | 诊断要点 | 建议修复 |
|---|---|---|
| 登录响应不是合法 JSON | `message` 中带有 HTTP 状态和响应前 200 字符 | 确认 `.env` 中的域名与账号能访问 `/rpc.php` |
| 响应体含有 `validationError` | message 中包含服务端校验信息 | 核对邮箱、密码或账号可用性 |
| 状态码非 200 | message 直接携带状态码 | 结合 `diagnostics.last_status` 判断是否为 503/513/517 |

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

**下载历史日期特殊约束**：`date_from` 与 `date_to` 必须为 `datetime.date`，传递字符串形式的日期（例如 `"2026-01-01"`）同样抛出 `ZlibConfigError`；客户端不在此处解析日期字符串，更不兼容两位年份的 `YY-MM-DD` 形式。只有两个日期都已提供时才会拼接区间，此时 `strftime("%Y-%m-%d")` 输出 ISO 八位年份；若只提供了一个端，URL 会发送 `&date_from=&date_to=` 而不包含任何日期值，因此调用方无法通过“单端传值 + 服务端忽略另一端”的方式缩小区间。

### DOM 解析失败

常见原因包括页面结构变更、IP 触发的验证码页、或者使用了错误的镜像地址。此时应：

1. 查看 `diagnostics.last_status` 与 `diagnostics.transport`；
2. 确认 `Transport` 是否在 curl 阶段经历了 503 挑战；
3. 如果状态是 513 或 517，确认本机 Chrome 和 DrissionPage 安装正确；
4. 打印或记录 `page_html` 收到的 HTML 前几百字符，再比对 DOM 选择器。

### DiamWall 挑战无法本地求解

当 `solve` 超过 4_000_000 次尝试仍未命中目标字节时会抛出 `ZlibError`。日志消息包含所选算法、尝试次数和目标字节位置。这种情况通常意味着挑战页中的变量名顺序或目标值发生变化；此时应立即改用浏览器通道，因为浏览器会自行执行 JavaScript。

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
- [zlibrary_diamwall.py:90-115](file://zlibrary_diamwall.py#L90-L115)
- [zlibrary_async_dom.py:140-210](file://zlibrary_async_dom.py#L140-L210)
- [zlibrary_async.py:317-338](file://zlibrary_async.py#L317-L338)
- [tests/test_zlibrary_async.py:272-306](file://tests/test_zlibrary_async.py#L272-L306)

## 结论

这五个模块把“常量与异常 → 浏览器指纹传输 → 挑战页求解 → DOM 解析 → 业务客户端”分成清晰的层次。相比现有 `Zlibrary` 栈，新客户端更强调：

1. **凭据不留实例**：`login` 只保存 cookie 和匿名化的 profile，避免敏感信息长期驻留。
2. **分层降级**：curl 优先，503 本地解题，仍被阻挡时再用 DrissionPage 读取渲染页面，并将浏览器 cookie 回灌 curl。
3. **DOM 与业务分离**：解析函数不持有网络状态，分页器通过 `storage`、`page`、`total`、`_pos` 维护进程内游标。
4. **明确的失败契约**：七种子类把网络、配置、登录、查询、ID 与解析失败分类表达，便于上层区分处理。
5. **仅返回下载地址**：`booklist_books` 与详情解析只返回字符串形式的 `download_url`，下载动作由调用方决定。
6. **下载历史与站点保持一致**：路径统一为 `/users/downloads`，日期采用 ISO 八位年份；单端日期不会拼接为区间，而是发送空占位参数，由调用方显式控制查询范围。

在迁移旧代码时，重点注意认证模型变化、`proxies` 的异常类型、`get_by_id` 和 `booklist_books` 的参数形式、下载历史路径与日期格式的变更，以及分页对象需要独立实例才可并发使用。

[本节不分析具体源文件，无需列出来源]

## 附录：方法参数、返回值与异常对照表

### `ZlibClient`

| 方法 | 参数 | 返回值 | 异常 |
|---|---|---|---|
| `__init__` | `proxies`、`domain`、`impersonate`、`timeout`、`transport`、`transport_factory` | `ZlibClient` | `ZlibConfigError` |
| `from_env` | `env_path=None`、`**kwargs` | `ZlibClient` | 由 `load_zlibrary_env` 决定 |
| `login` | `email`、`password` | `dict` | `LoginFailed` |
| `login_from_env` | `env_path=None` | `dict` | `LoginFailed` |
| `logout` | 无 | 无 | 无 |
| `search` | `q`、`exact`、`from_year`、`to_year`、`lang`、`extensions`、`count` | `SearchPaginator` | `NoProfileError`、`EmptyQueryError`、`ZlibConfigError` |
| `full_text_search` | `q`、`exact`、`phrase`、`words`、`from_year`、`to_year`、`lang`、`extensions`、`count` | `SearchPaginator` | `NoProfileError`、`EmptyQueryError`、`ZlibConfigError` |
| `get_by_id` | `book_id` | `dict` | `NoIdError`、`ParseFailed` |
| `get_limits` | 无 | `dict` | `ParseFailed` |
| `download_history` | `page`、`date_from`、`date_to` | `DownloadsPaginator` | `NoProfileError`、`ZlibConfigError` |
| `search_public_booklists` | `q`、`count`、`order` | `BooklistPaginator` | `NoProfileError`、`ZlibConfigError` |
| `search_private_booklists` | `q`、`count`、`order` | `BooklistPaginator` | `NoProfileError`、`ZlibConfigError` |
| `booklist_books` | `list_ref`、`page` | `{"items","total","page"}` | `NoProfileError`、`NoIdError`、`ParseFailed` |
| `close` | 无 | 协程 | 无 |

### `download_history` 参数细节

| 参数 | 默认值 | 约束 | 拼接效果 |
|---|---|---|---|
| `page` | `1` | 必须是 `int` 且非 `bool` | 归一化为 `max(1, page)` 供分页器切换页码 |
| `date_from` | `None` | `datetime.date` 或 `None` | 仅提供时发送 `date_from=&date_to=` |
| `date_to` | `None` | `datetime.date` 或 `None` | 仅提供时发送 `date_from=&date_to=` |
| 两端均有值 | — | 均为 `datetime.date` | 拼接 `&date_from=YYYY-MM-DD&date_to=YYYY-MM-DD` |
| 两端均缺省 | — | — | 拼接 `&date_from=&date_to=` |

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

### 关联测试覆盖

| 测试方法 | 覆盖行为 |
|---|---|
| `test_download_history_parses_rows` | `HISTORY_HTML` 挂载到 `/users/downloads`；`page=2` 时得到两条记录 |
| `test_download_history_validates_arguments` | `page` 传字符串、`date_from` 传字符串、`date_to` 传布尔抛 `ZlibConfigError` |
| `test_download_history_accepts_dates` | 两端日期以 ISO 格式拼接，路径为 `/users/downloads` |
| `test_single_date_is_treated_as_no_range` | 单端日期不进入 URL，URL 中出现 `date_from=&date_to=` |

**小节来源**   
- [zlibrary_async.py:317-338](file://zlibrary_async.py#L317-L338)
- [zlibrary_async_dom.py:45-160](file://zlibrary_async_dom.py#L45-L160)
- [zlibrary_async_dom.py:201-370](file://zlibrary_async_dom.py#L201-L370)
- [zlibrary_async_dom.py:370-562](file://zlibrary_async_dom.py#L370-L562)
- [tests/test_zlibrary_async.py:272-306](file://tests/test_zlibrary_async.py#L272-L306)