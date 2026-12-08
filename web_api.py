import os
import sys
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from textwrap import dedent
from fastapi import FastAPI, WebSocket, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from env_config import clamp_concurrency, load_zlibrary_env, validate_proxies, ENV_FILE
from Zlibrary import WafBlocked, Zlibrary

BS = chr(92)
from zlibrary_async import ZlibClient
from zlibrary_async_const import (
    DEFAULT_DOMAIN,
    LoginFailed,
    NoProfileError,
    ParseFailed,
    ZlibConfigError,
    ZlibError,
    ZlibTimeout,
    normalize_domain,
)
from zlibrary_download_manager import (
    DownloadManager,
    posix_path,
    resolve_download_target,
    sanitize_subdir,
)

ZLIB_TIMEOUT_SECONDS = 90.0
ZLIB_ERROR_STATUS = {
    "login_failed": 401,
    "waf_blocked": 502,
    "no_profile": 409,
    "parse_failed": 502,
    "config_error": 400,
    "timeout": 504,
}


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.download_manager = DownloadManager(
        lambda domain: get_zlib_client_for_state(application.state, domain),
        limit=load_zlibrary_env()["download_concurrency"],
    )
    yield
    manager = getattr(application.state, "download_manager", None)
    if manager is not None:
        await manager.shutdown()
        application.state.download_manager = None
    client = getattr(application.state, "zlib_client", None)
    if client is not None:
        await client.close()
        application.state.zlib_client = None


app = FastAPI(lifespan=lifespan)
app.state.zlib_client = None
app.state.zlib_fingerprint = None
app.state.eapi_client = None
app.state.eapi_fingerprint = None
app.state.download_manager = None

INT_QUERY_PARAMS = {"page", "limit", "yearFrom", "yearTo", "count"}

SECRET_FIELDS = ("remix_userkey", "password")


def redact_secrets(value):
    """Mask credential fields so raw tokens never reach the browser."""
    if isinstance(value, dict):
        return {
            key: ("***" if key in SECRET_FIELDS and val else redact_secrets(val))
            for key, val in value.items()
        }
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    return value

# Read-only legacy eAPI endpoints exposed for the test panel. Names that mutate the
# account (save/delete/send-to/update/registration/banner) are intentionally absent.
EAPI_READ_ONLY = {
    "profile": ("get_profile", ()),
    "downloads_left": ("get_downloads_left", ()),
    "most_popular": ("get_most_popular", ("switch_language",)),
    "recently": ("get_recently", ()),
    "recommended": ("get_user_recommended", ()),
    "downloaded": ("get_user_downloaded", ("order", "page", "limit")),
    "saved": ("get_user_saved", ("order", "page", "limit")),
    "info": ("get_info", ("switch_language",)),
    "extensions": ("get_extensions", ()),
    "domains": ("get_domains", ()),
    "languages": ("get_languages", ()),
    "plans": ("get_plans", ("switch_language",)),
    "donations": ("get_donations", ()),
    "search": ("search", ("message", "yearFrom", "yearTo", "languages", "extensions", "order", "page", "limit")),
    "book_info": ("get_book_info", ("bookid", "hashid", "switch_language")),
    "book_formats": ("get_book_formats", ("bookid", "hashid")),
    "similar": ("get_similar", ("bookid", "hashid")),
}


async def get_zlib_client_for_state(state, domain: str | None = None) -> ZlibClient:
    """Return a client matching the current .env, rebuilding it when they diverge."""
    config = load_zlibrary_env()
    host = normalize_domain(domain or config.get("domain") or DEFAULT_DOMAIN)
    proxies = list(config.get("proxies") or [])
    fingerprint = (host, config["email"], config["password"], tuple(proxies))

    client = state.zlib_client
    if client is not None and state.zlib_fingerprint != fingerprint:
        await client.close()
        client = None
    if client is None:
        client = ZlibClient(proxies=proxies or None, domain=host)
        state.zlib_client = client
        state.zlib_fingerprint = fingerprint
        # 新建客户端时先试上一次留下的身份 cookie，没过期就不用再点登录
        await client.restore_session()
    elif not client.logged_in:
        # 上一次没问到（断网、513）就之后接着试，60 秒内不重复打站点
        await client.maybe_restore()
    return client


async def get_zlib_client(request: Request, domain: str | None = None) -> ZlibClient:
    return await get_zlib_client_for_state(request.app.state, domain)


def zlib_failure(exc: BaseException) -> JSONResponse:
    if isinstance(exc, WafBlocked):
        return JSONResponse(
            status_code=502,
            content={
                "ok": False,
                "error": {
                    "code": "waf_blocked",
                    "message": str(exc),
                    "http_status": exc.status or 502,
                },
            },
        )
    if isinstance(exc, ZlibError):
        code = exc.code
        message = exc.message or str(exc)
    else:
        code = "internal_error"
        message = "%s: %s" % (type(exc).__name__, exc)
    status = ZLIB_ERROR_STATUS.get(code, 500)
    return JSONResponse(
        status_code=status,
        content={"ok": False, "error": {"code": code, "message": message, "http_status": status}},
    )


async def zlib_call(coro, timeout: float = ZLIB_TIMEOUT_SECONDS) -> object:
    try:
        return await asyncio.wait_for(coro, timeout=timeout)
    except asyncio.TimeoutError as exc:
        return zlib_failure(ZlibTimeout("请求超时（%.0fs）" % timeout))
    except (LoginFailed, NoProfileError, ParseFailed, ZlibConfigError, ZlibError) as exc:
        return zlib_failure(exc)


def _csv(value: str | None) -> list:
    return [chunk.strip() for chunk in (value or "").split(",") if chunk.strip()]


async def zlib_view(request: Request, domain: str | None, handler):
    """Run one client call and fold its outcome into a stable JSON envelope."""
    async def runner():
        client = await get_zlib_client(request, domain)
        payload = await handler(client)
        payload.setdefault("domain", client.domain)
        payload.update(client.diagnostics)
        payload["ok"] = True
        return payload

    try:
        return await zlib_call(runner())
    except Exception as exc:  # never hand the browser a bare 500 page
        return zlib_failure(exc)


@app.post("/api/zlib/login")
async def zlib_login(request: Request, domain: str = None):
    return await zlib_view(request, domain, lambda c: c.login_from_env())


@app.get("/api/zlib/search")
async def zlib_search(
    request: Request,
    q: str = "",
    count: int = 10,
    extensions: str = None,
    langs: str = None,
    year_from: int = None,
    year_to: int = None,
    exact: bool = False,
    domain: str = None,
):
    async def handler(client: ZlibClient):
        paginator = await client.search(
            q=q,
            exact=exact,
            from_year=year_from,
            to_year=year_to,
            lang=_csv(langs),
            extensions=_csv(extensions),
            count=count,
        )
        return paginator.to_dict()

    return await zlib_view(request, domain, handler)


@app.get("/api/zlib/limits")
async def zlib_limits(request: Request, domain: str = None):
    async def handler(client: ZlibClient):
        return {"limits": await client.get_limits()}

    return await zlib_view(request, domain, handler)


@app.get("/api/zlib/booklists")
async def zlib_booklists(
    request: Request,
    q: str = "",
    count: int = 10,
    order: str = "",
    scope: str = "public",
    domain: str = None,
):
    async def handler(client: ZlibClient):
        if scope == "private":
            paginator = await client.search_private_booklists(q=q, count=count, order=order)
        else:
            paginator = await client.search_public_booklists(q=q, count=count, order=order)
        return paginator.to_dict()

    return await zlib_view(request, domain, handler)


@app.get("/api/zlib/booklists/books")
async def zlib_booklist_books(
    request: Request, list_url: str = "", page: int = 1, domain: str = None
):
    async def handler(client: ZlibClient):
        return await client.booklist_books(list_url, page=page)

    return await zlib_view(request, domain, handler)



app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

frontend_dist = Path(__file__).parent / "frontend" / "dist"

class EnvConfigModel(BaseModel):
    zlibrary_email: str
    zlibrary_password: str
    zlibrary_remix_userid: str
    zlibrary_remix_userkey: str
    # 未出现在请求体里的字段保持 .env 原值，避免只改凭据时把其他配置写回默认值
    zlibrary_download_dir: str | None = None
    zlibrary_download_concurrency: int | None = None
    zlibrary_proxies: str | None = None

@app.get("/api/settings")
def get_settings():
    config = load_zlibrary_env()
    return config

@app.post("/api/settings")
def save_settings(request: Request, config: EnvConfigModel):
    lines = []
    if ENV_FILE.exists():
        with ENV_FILE.open("r", encoding="utf-8") as f:
            lines = f.readlines()
    
    def update_or_append(lines_arr, key, val):
        found = False
        for i, line in enumerate(lines_arr):
            if line.strip().startswith(f"{key}="):
                lines_arr[i] = f"{key}={val}\n"
                found = True
                break
        if not found:
            lines_arr.append(f"{key}={val}\n")
    
    concurrency = None
    proxies = None
    if config.zlibrary_proxies is not None:
        try:
            proxies = validate_proxies(config.zlibrary_proxies)
        except ZlibConfigError as exc:
            return zlib_failure(exc)
    if config.zlibrary_download_concurrency is not None:
        concurrency = clamp_concurrency(config.zlibrary_download_concurrency)

    update_or_append(lines, "ZLIBRARY_EMAIL", config.zlibrary_email)
    update_or_append(lines, "ZLIBRARY_PASSWORD", config.zlibrary_password)
    update_or_append(lines, "ZLIBRARY_REMIX_USERID", config.zlibrary_remix_userid)
    update_or_append(lines, "ZLIBRARY_REMIX_USERKEY", config.zlibrary_remix_userkey)
    if config.zlibrary_download_dir is not None:
        update_or_append(lines, "ZLIBRARY_DOWNLOAD_DIR", config.zlibrary_download_dir.strip())
    if proxies is not None:
        update_or_append(lines, "ZLIBRARY_PROXIES", ",".join(proxies))
    if concurrency is not None:
        update_or_append(lines, "ZLIBRARY_DOWNLOAD_CONCURRENCY", str(concurrency))

    with ENV_FILE.open("w", encoding="utf-8") as f:
        f.writelines(lines)

    if config.zlibrary_download_dir is not None:
        client = request.app.state.zlib_client
        if client is not None:
            client.set_download_dir(config.zlibrary_download_dir)
    manager = getattr(request.app.state, "download_manager", None)
    if manager is not None and concurrency is not None:
        manager.set_limit(concurrency)

    saved = load_zlibrary_env()
    return {
        "status": "ok",
        "download_dir": saved["download_dir"],
        "download_concurrency": saved["download_concurrency"],
        "proxies": saved["proxies"],
    }

@app.get("/api/scripts")
def get_scripts():
    return [
        {
            "id": "collect_local_ebooks",
            "name": "本地电子书搜索与整理",
            "description": "在指定硬盘中搜索书单中的电子书，并统一归档整理。",
            "params": [
                {"key": "list_dir", "label": "书单文件目录", "default": "", "tooltip": "包含书单TXT或MD的目录路径。脚本会自动读取该目录下的所有文本并提取其中带有《》的书名。必填。"},
                {"key": "clipboard_content", "label": "从剪贴板读取书单", "type": "checkbox", "default": "false", "tooltip": "勾选后从浏览器剪贴板读取书单内容（含《》标记的书名），不再需要指定书单文件目录。"},
                {"key": "search_dir", "label": "本地搜索盘符/目录", "default": "J:\\", "tooltip": "脚本将在此目录及其子孙目录中搜索找到的书名的电子书。耗时受目录总文件数影响。"},
                {"key": "skip_index_update", "label": "不更新索引", "type": "checkbox", "default": "false", "tooltip": "勾选后跳过文件索引的刷新检查，直接使用已有索引。适用于索引已是最新的情况，可节省等待时间。"},
                {"key": "output_dir", "label": "收集输出目录", "default": "J:\\书单", "tooltip": "找到的电子书统一存放位置，会自动为每个书单建子文件夹。"},
            ]
        },
        {
            "id": "collect_ebooks_with_booklists",
            "name": "书单批量下载 (含Z-Lib)",
            "description": "先在本地搜索匹配书单电子书，缺失的部分尝试通过Z-Library网络接口补充下载。",
            "params": [
                {"key": "list_dir", "label": "书单文件目录", "default": "", "tooltip": "包含待搜集书单文件的目录，必须确保内容已被《》包围。必填。"},
                {"key": "clipboard_content", "label": "从剪贴板读取书单", "type": "checkbox", "default": "false", "tooltip": "勾选后从浏览器剪贴板读取书单内容（含《》标记的书名），不再需要指定书单文件目录。"},
                {"key": "search_dir", "label": "本地搜索基目录", "default": "J:\\", "tooltip": "本地搜索的扫描起点目录。"},
                {"key": "skip_index_update", "label": "不更新索引", "type": "checkbox", "default": "false", "tooltip": "勾选后跳过文件索引的刷新检查，直接使用已有索引。适用于索引已是最新的情况，可节省等待时间。"},
                {"key": "output_dir", "label": "输出目录", "default": "J:\\2024年豆瓣读书榜单", "tooltip": "最终电子书的保存和合并输出位置。"},
            ]
        },
        {
            "id": "fix_image_epub",
            "name": "纯图片 EPUB 版式修复",
            "description": "修复 Epubor/KFX 转出的扫描页 EPUB：固定 800px 盒子与绝对定位导致图片不缩放、跨页显示。追加覆盖样式并去掉错误的宽高属性，输出 .fixed.epub 新文件，原文件不改动。",
            "params": [
                {"key": "target_dir", "label": "EPUB 所在目录", "default": "K:\\Downloads", "tooltip": "扫描该目录下的 .epub 文件。只处理样式表里带 img.singlePage 固定像素盒子的书，普通文字 EPUB 会自动跳过。"},
                {"key": "recursive", "label": "包含子目录", "type": "checkbox", "default": "false", "tooltip": "勾选后连同子目录一起扫描。已存在同名 .fixed.epub 的文件会被跳过。"},
            ]
        },
        {
            "id": "azw3_to_image_epub",
            "name": "AZW3 整页图片转 EPUB",
            "description": "处理文本记录解压失败、书页只以整页 JPEG 存在的 Kindle AZW3/MOBI：按 PalmDB 记录表取出页图，重建每页一图的 EPUB 3（含封面与目录），输出「标题 (作者).epub」，源文件不改动。",
            "params": [
                {"key": "target_dir", "label": "AZW3 所在目录", "default": "K:\\Downloads", "tooltip": "扫描该目录下的 .azw3/.mobi/.prc 文件。文本能正常解压或没有图片记录的书会跳过并说明原因。"},
                {"key": "recursive", "label": "包含子目录", "type": "checkbox", "default": "false", "tooltip": "勾选后连同子目录一起扫描。已存在同名输出文件的书会被跳过。"},
            ]
        }
    ]

@app.get("/api/zlib/history")
async def zlib_history(request: Request, page: int = 1, date_from: str = None, date_to: str = None, domain: str = None):
    async def handler(client: ZlibClient):
        from datetime import date as date_type

        def parse(raw: str, label: str):
            if not raw:
                return None
            try:
                return date_type.fromisoformat(raw)
            except ValueError as exc:
                raise ZlibConfigError(
                    "%s 应为 YYYY-MM-DD 格式，收到: %s" % (label, raw)
                ) from exc

        paginator = await client.download_history(
            page=page,
            date_from=parse(date_from, "date_from"),
            date_to=parse(date_to, "date_to"),
        )
        return paginator.to_dict()

    return await zlib_view(request, domain, handler)


@app.get("/api/zlib/fulltext")
async def zlib_fulltext(
    request: Request,
    q: str = "",
    phrase: bool = False,
    words: bool = False,
    exact: bool = False,
    count: int = 10,
    extensions: str = None,
    langs: str = None,
    year_from: int = None,
    year_to: int = None,
    domain: str = None,
):
    async def handler(client: ZlibClient):
        paginator = await client.full_text_search(
            q,
            exact=exact,
            phrase=phrase,
            words=words,
            from_year=year_from,
            to_year=year_to,
            lang=_csv(langs),
            extensions=_csv(extensions),
            count=count,
        )
        return paginator.to_dict()

    return await zlib_view(request, domain, handler)


@app.get("/api/zlib/book")
async def zlib_book(request: Request, book_id: str = "", domain: str = None):
    async def handler(client: ZlibClient):
        return {"book": await client.get_by_id(book_id)}

    return await zlib_view(request, domain, handler)


@app.get("/api/zlib/session")
async def zlib_session(request: Request, domain: str = None):
    """当前登录态：后端会先试上一次存下的身份 cookie，没过期就无需再点登录。"""

    async def handler(client: ZlibClient):
        return {"logged_in": bool(client.logged_in), "profile": client.profile}

    return await zlib_view(request, domain, handler)


@app.post("/api/zlib/logout")
async def zlib_logout(request: Request):
    client = request.app.state.zlib_client
    if client is not None:
        await client.logout()
    return {"ok": True, "logged_in": bool(client and client.logged_in)}


async def get_eapi_client(request: Request, domain: str | None = None) -> Zlibrary:
    """Reuse a logged-in legacy client, rebuilt when the configuration changes."""
    config = load_zlibrary_env()
    proxies = list(config.get("proxies") or [])
    host = (domain or "").strip() or None
    fingerprint = (host, config["email"], config["password"], tuple(proxies))

    client = request.app.state.eapi_client
    if client is not None and request.app.state.eapi_fingerprint != fingerprint:
        await client.close()
        client = None
    if client is None:
        client = Zlibrary(proxies=proxies or None, **({"domain": host} if host else {}))
        await client.login(config["email"], config["password"])
        request.app.state.eapi_client = client
        request.app.state.eapi_fingerprint = fingerprint
    return client


@app.get("/api/zlib/eapi")
async def zlib_eapi_catalog():
    return {"ok": True, "endpoints": {name: list(params) for name, (_, params) in EAPI_READ_ONLY.items()}}


@app.get("/api/zlib/eapi/{endpoint}")
async def zlib_eapi(endpoint: str, request: Request, domain: str = None):
    if endpoint not in EAPI_READ_ONLY:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": {
                    "code": "config_error",
                    "message": "未知的只读接口: %s" % endpoint,
                    "http_status": 400,
                },
            },
        )

    method_name, allowed = EAPI_READ_ONLY[endpoint]
    kwargs = {}
    for name in allowed:
        raw = request.query_params.get(name)
        if raw is None or raw == "":
            continue
        kwargs[name] = int(raw) if name in INT_QUERY_PARAMS else raw

    async def call():
        client = await get_eapi_client(request, domain)
        result = await getattr(client, method_name)(**kwargs)
        return {
            "ok": True,
            "endpoint": endpoint,
            "domain": client.domain,
            "last_status": client.last_status,
            "result": redact_secrets(
                result if isinstance(result, (dict, list, int, str, type(None))) else str(result)
            ),
        }

    try:
        return await asyncio.wait_for(call(), timeout=ZLIB_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        return zlib_failure(ZlibTimeout("请求超时（%.0fs）" % ZLIB_TIMEOUT_SECONDS))
    except (WafBlocked, ZlibError) as exc:
        return zlib_failure(exc)
    except Exception as exc:
        return zlib_failure(exc)



def _download_manager(request: Request) -> DownloadManager:
    """The queue lives on app state; the lifespan handler creates it at startup."""
    manager = getattr(request.app.state, "download_manager", None)
    if manager is None:
        manager = DownloadManager(
            lambda domain: get_zlib_client_for_state(request.app.state, domain),
            limit=load_zlibrary_env()["download_concurrency"],
        )
        request.app.state.download_manager = manager
    return manager


@app.post("/api/zlib/download")
async def zlib_download(request: Request, payload: dict):
    """Queue downloads and return at once; progress comes from /api/zlib/downloads.

    One entry uses ``link``, a batch uses ``items``. The queue is not capped: the
    configured concurrency decides how many of them run at the same time.
    """
    items = payload.get("items")
    if items is None:
        items = [{"link": payload.get("link"), "filename_hint": payload.get("filename_hint")}]

    manager = _download_manager(request)
    manager.set_limit(load_zlibrary_env()["download_concurrency"])
    try:
        ids = await manager.enqueue(
            items,
            subdir=str(payload.get("subdir") or ""),
            domain=str(payload.get("domain") or ""),
        )
    except Exception as exc:
        return zlib_failure(exc)
    return {"ok": True, "ids": ids, "queued": len(ids), "limit": manager.limit}


@app.get("/api/zlib/downloads")
async def zlib_downloads(request: Request):
    snapshot = await _download_manager(request).snapshot()
    return {"ok": True, **snapshot}


@app.post("/api/zlib/downloads/clear")
async def zlib_downloads_clear(request: Request, payload: dict = None):
    """``scope=completed`` 只清掉成功记录，失败记录留着以便重试。"""
    scope = (payload or {}).get("scope") or ""
    result = await _download_manager(request).clear_finished(scope=scope)
    return {"ok": True, **result}


@app.post("/api/zlib/local-downloads")
async def zlib_local_downloads(request: Request, payload: dict = None):
    """按「标题 (作者)」命名规则在本机下载目录里查文件，命中即视为已本地下载。"""
    keys = _download_manager(request).local_matches((payload or {}).get("items") or [])
    return {"ok": True, "keys": keys}


@app.post("/api/zlib/downloads/retry")
async def zlib_downloads_retry(request: Request, payload: dict = None):
    record_id = (payload or {}).get("id")
    manager = _download_manager(request)
    try:
        if record_id:
            result = await manager.retry_record(int(record_id))
        else:
            result = await manager.retry_failed()
    except (TypeError, ValueError):
        return zlib_failure(ZlibConfigError(f"id 需要是编号：{record_id!r}"))
    except Exception as exc:
        return zlib_failure(exc)
    return {"ok": True, **result}


@app.post("/api/zlib/downloads/stop")
async def zlib_downloads_stop(request: Request, payload: dict = None):
    record_id = (payload or {}).get("id")
    manager = _download_manager(request)
    try:
        result = await manager.stop(None if not record_id else int(record_id))
    except (TypeError, ValueError):
        return zlib_failure(ZlibConfigError(f"id 需要是编号：{record_id!r}"))
    except Exception as exc:
        return zlib_failure(exc)
    return {"ok": True, **result}


@app.post("/api/zlib/downloads/fix-names")
async def zlib_downloads_fix_names(request: Request):
    try:
        result = await _download_manager(request).fix_names()
    except Exception as exc:
        return zlib_failure(exc)
    return {"ok": True, **result}


def _book_token(href: str) -> str:
    """Take the canonical 10-char book token out of any /book/<token>/ url."""
    if "/book/" not in (href or ""):
        return ""
    tail = href.split("/book/")[-1].split("/")[0]
    return tail if tail and "/" not in tail and ".." not in tail else ""


def _usable_cover(cover: str | None) -> str:
    """Drop placeholder and empty-path cover urls so the wall never renders a broken tile."""
    value = (cover or "").strip()
    if not value or "cover-not-exists" in value or "//" in value.split("covers")[-1][:16]:
        return ""
    if value.startswith("/"):
        return "https://z-library.sk" + value
    return value


@app.get("/api/zlib/recommended")
async def zlib_recommended(request: Request, limit: int = 24, domain: str = None):
    """Books the account is recommended; the only working recommendation source."""
    mirror_base = "https://%s" % normalize_domain(domain or load_zlibrary_env().get("domain") or "z-library.sk")

    async def call():
        client = await get_eapi_client(request, domain)
        payload = await client.get_user_recommended()
        books = payload.get("books") if isinstance(payload, dict) else None
        items = []
        for book in (books or [])[: max(1, min(limit, 100))]:
            href = book.get("url") or ""
            token = _book_token(href)
            items.append({
                "id": book.get("id"),
                "hash": book.get("hash"),
                "name": book.get("title"),
                "authors": [a for a in [book.get("author")] if a],
                "cover": _usable_cover(book.get("cover")),
                "url": "%s/book/%s" % (mirror_base, token) if token else "",
                "extension": book.get("extension") or "",
                "size": book.get("filesizeString") or "",
                "language": book.get("language") or "",
                "download_url": "",
            })
        return {
            "ok": True,
            "items": items,
            "total": len(books or []),
            "domain": mirror_base.split("://", 1)[-1],
            "source_domain": client.domain,
            "transport": "eapi",
            "last_status": client.last_status,
        }

    try:
        return await asyncio.wait_for(call(), timeout=ZLIB_TIMEOUT_SECONDS)
    except (WafBlocked, ZlibError) as exc:
        return zlib_failure(exc)
    except Exception as exc:
        return zlib_failure(exc)


@app.get("/api/zlib/download/directory")
async def zlib_download_directory(request: Request):
    from env_config import load_zlibrary_env

    config = load_zlibrary_env()
    client_dir = ZlibClient.resolve_download_dir(config.get("download_dir") or None)
    listed = []
    if client_dir.exists():
        for entry in sorted(client_dir.iterdir(), key=lambda item: item.name)[:200]:
            if entry.is_file():
                listed.append({"name": entry.name, "bytes": entry.stat().st_size})
    return {
        "ok": True,
        "directory": posix_path(client_dir),
        "configured": bool(config.get("download_dir")),
        "files": listed,
    }

@app.websocket("/api/ws/run/{script_id}")
async def run_script_websocket(websocket: WebSocket, script_id: str):
    await websocket.accept()
    # receive params
    data = await websocket.receive_json()
    params = data.get("params", {})

    list_dir = params.get("list_dir", "").replace("\\", "\\\\")
    search_dir = params.get("search_dir", "J:\\").replace("\\", "\\\\")
    output_dir = params.get("output_dir", "J:\\书单").replace("\\", "\\\\")

    skip_index_update = params.get("skip_index_update", "false") == "true"
    use_clipboard = params.get("clipboard_content", "false") == "true"
    clipboard_text = params.get("clipboard_text", "") if use_clipboard else ""

    # 验证：剪贴板模式下不要求 list_dir
    if not use_clipboard and not list_dir:
        await websocket.send_text("错误：请填写书单文件目录(list_dir)或勾选'从剪贴板读取书单'！\n")
        await websocket.close()
        return

    if use_clipboard and not clipboard_text:
        await websocket.send_text("错误：已勾选'从剪贴板读取书单'，但未收到剪贴板内容！请先点击'读取剪贴板'或手动粘贴书单文本。\n")
        await websocket.close()
        return

    temp_script = Path(__file__).parent / f"temp_run_{script_id}.py"

    # 通用前导代码
    preamble = (
        "import sys\n"
        "import io\n"
        "sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')\n"
        "sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')\n"
    )

    if script_id == "collect_local_ebooks":
        if use_clipboard and clipboard_text:
            clipboard_repr = repr(clipboard_text)
            script_code = preamble + dedent(f"""\
                from pathlib import Path
                from collect_local_ebooks import (
                    check_file_list_update, generate_file_list,
                    extract_book_names, clean_dirname, process_book_list,
                )

                search_dir = r"{search_dir}"
                output_dir = Path(r"{output_dir}")

                clipboard_text = {clipboard_repr}

                print("开始执行: 本地电子书搜集（剪贴板模式）...")
                try:
                    if not {skip_index_update}:
                        if check_file_list_update(search_dir):
                            generate_file_list(search_dir)
                    else:
                        print("已跳过索引更新（使用历史索引）")

                    book_names = extract_book_names(clipboard_text)
                    if book_names:
                        lines = clipboard_text.splitlines()
                        dir_name = clean_dirname(lines[0].strip()) if lines else "新建书单"
                        print(f"从剪贴板提取到 {{len(book_names)}} 本书，目录名：{{dir_name}}")
                        output_dir.mkdir(parents=True, exist_ok=True)
                        process_book_list(
                            output_dir / "书单", search_dir,
                            from_clipboard=True, output_dir=output_dir,
                            clipboard_content=clipboard_text,
                        )
                    else:
                        print("剪贴板中未找到《》标记的书名")
                except Exception as e:
                    print(f"发生异常: {{e}}")
            """)
        else:
            script_code = preamble + dedent(f"""\
                from pathlib import Path
                from collect_local_ebooks import process_book_list_directory, check_file_list_update, generate_file_list

                list_dir = r"{list_dir}"
                search_dir = r"{search_dir}"
                output_dir = Path(r"{output_dir}")

                print("开始执行: 本地电子书搜集...")
                try:
                    if not {skip_index_update}:
                        if check_file_list_update(search_dir):
                            generate_file_list(search_dir)
                    else:
                        print("已跳过索引更新（使用历史索引）")
                    process_book_list_directory(list_dir, search_dir, output_dir=output_dir)
                except Exception as e:
                    print(f"发生异常: {{e}}")
            """)

    elif script_id == "collect_ebooks_with_booklists":
        if use_clipboard:
            clipboard_repr = repr(clipboard_text)
            script_code = preamble + dedent(f"""\
                import asyncio
                from collect_ebooks_with_booklists import process_ebooks

                search_dir = r"{search_dir}"
                output_dir = r"{output_dir}"
                clipboard_text = {clipboard_repr}

                print("开始执行: 批量查缺补漏与下载流程（剪贴板模式）...")
                try:
                    asyncio.run(process_ebooks("", search_dir, output_dir,
                                               skip_index_update={skip_index_update},
                                               clipboard_content=clipboard_text))
                except Exception as e:
                    print(f"发生异常: {{e}}")
            """)
        else:
            script_code = preamble + dedent(f"""\
                import asyncio
                from collect_ebooks_with_booklists import process_ebooks

                list_dir = r"{list_dir}"
                search_dir = r"{search_dir}"
                output_dir = r"{output_dir}"

                print("开始执行: 批量查缺补漏与下载流程...")
                try:
                    asyncio.run(process_ebooks(list_dir, search_dir, output_dir,
                                               skip_index_update={skip_index_update}))
                except Exception as e:
                    print(f"发生异常: {{e}}")
            """)
    elif script_id == "fix_image_epub":
        target_dir = params.get("target_dir", "").replace("\\", "\\\\")
        recursive = params.get("recursive", "false") == "true"
        if not target_dir:
            await websocket.send_text("错误：请填写 EPUB 所在目录(target_dir)！\n")
            await websocket.close()
            return

        script_code = preamble + dedent(f"""\
            from pathlib import Path
            from fix_image_epub import fix_image_epubs

            target_dir = r"{target_dir}"

            print("开始执行: 纯图片 EPUB 版式修复...")
            try:
                fix_image_epubs(target_dirs=[Path(target_dir)], recursive={recursive})
            except Exception as e:
                print(f"发生异常: {{e}}")
        """)
    elif script_id == "azw3_to_image_epub":
        target_dir = params.get("target_dir", "").replace("\\", "\\\\")
        recursive = params.get("recursive", "false") == "true"
        if not target_dir:
            await websocket.send_text("错误：请填写 AZW3 所在目录(target_dir)！\n")
            await websocket.close()
            return

        script_code = preamble + dedent(f"""\
            from pathlib import Path
            from azw3_to_image_epub import azw3_to_image_epubs

            target_dir = r"{target_dir}"

            print("开始执行: AZW3 整页图片转 EPUB...")
            try:
                azw3_to_image_epubs(target_dirs=[Path(target_dir)], recursive={recursive})
            except Exception as e:
                print(f"发生异常: {{e}}")
        """)
    else:
        await websocket.send_text("未知的脚本运行请求")
        await websocket.close()
        return

    with temp_script.open("w", encoding="utf-8") as f:
        f.write(script_code)

    process = await asyncio.create_subprocess_exec(
        sys.executable, str(temp_script),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        cwd=str(Path(__file__).parent)
    )

    try:
        while True:
            line = await process.stdout.readline()
            if not line:
                break
            await websocket.send_text(line.decode("utf-8", errors="replace"))

        await process.wait()
        await websocket.send_text(f"\n[进程结束，退出码：{process.returncode}]")
    except Exception as e:
        await websocket.send_text(f"错误: {str(e)}")
    finally:
        if temp_script.exists():
            try:
                temp_script.unlink()
            except:
                pass
        await websocket.close()

if frontend_dist.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
