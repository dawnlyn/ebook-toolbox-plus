"""Asynchronous Z-Library client for ebook-toolbox.

Login is email/password only; every other call needs a logged-in session.
Request paths, query spelling and returned field names follow the unofficial
Z-Library API surface.

Nothing here writes to disk, and no proxy address is hard-coded: transport
configuration arrives via ``proxies`` or through :meth:`ZlibClient.from_env`.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from urllib.parse import quote, unquote

from zlibrary_async_const import (
    DEFAULT_DOMAIN,
    DOWNLOAD_HISTORY_PATH,
    DOWNLOADS_PAGE_PATH,
    EAPI_PROFILE_PATH,
    EAPI_DOWNLOADED_PATH,
    IMPERSONATE,
    LOGIN_PATH,
    TIMEOUT_TOTAL,
    EmptyQueryError,
    LoginFailed,
    NoIdError,
    NoProfileError,
    ParseFailed,
    ZlibConfigError,
    ZlibError,
    book_filename,
    free_stem,
    normalize_domain,
    strip_forbidden,
)
from env_config import load_zlibrary_env
from zlibrary_async_dom import (
    BooklistPaginator,
    page_html,
    DownloadsPaginator,
    SearchPaginator,
    parse_book_detail,
    parse_booklist_detail,
    parse_limits_html,
)
from zlibrary_transport import Transport

LOGIN_PAYLOAD = {
    "isModal": True,
    "site_mode": "books",
    "action": "login",
    "isSingleLogin": 1,
    "redirectUrl": "",
    "gg_json_mode": 1,
}

REMIX_COOKIES = ("remix_userid", "remix_userkey")
# 恢复登录态的最短重试间隔：未登录时每个请求都会试一次，不加节流就等于反复打站点
SESSION_RETRY_SECONDS = 60.0
FALLBACK_DOWNLOAD_DIR = Path(__file__).resolve().parent / "output" / "zlibrary"
# 身份 cookie 的本地缓存：后端重启后先复用它，不必再打登录接口
SESSION_FILE = Path(__file__).resolve().parent / "output" / "zlib_session.json"


def _as_query_values(values, kind) -> list:
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ZlibConfigError("%s must be a list" % kind)
    out = []
    for value in values:
        out.append(value.value if hasattr(value, "value") else str(value))
    return out


def _append_filters(payload: str, lang, extensions, from_year, to_year) -> str:
    if from_year is not None:
        if not str(from_year).isdigit():
            raise ZlibConfigError("from_year must be digits only")
        payload += "&yearFrom=%s" % from_year
    if to_year is not None:
        if not str(to_year).isdigit():
            raise ZlibConfigError("to_year must be digits only")
        payload += "&yearTo=%s" % to_year
    for value in _as_query_values(lang, "lang"):
        payload += "&languages%%5B%%5D=%s" % quote(value)
    for value in _as_query_values(extensions, "extensions"):
        payload += "&extensions%%5B%%5D=%s" % quote(value)
    return payload


class ZlibClient:
    def __init__(
        self,
        proxies=None,
        domain: str = DEFAULT_DOMAIN,
        impersonate: str = IMPERSONATE,
        timeout: float = TIMEOUT_TOTAL,
        transport=None,
        transport_factory=None,
    ):
        self.domain = normalize_domain(domain)
        self.mirror = "https://%s" % self.domain
        self.timeout = timeout
        self.cookies: dict = {}
        self.profile = None
        self.logged_in = False
        self._restore_at = 0.0
        self.download_dir = self.resolve_download_dir(None)
        self._transport = transport
        self._transport_factory = transport_factory or (
            lambda: Transport(proxies=proxies, impersonate=impersonate, timeout=timeout)
        )

    @staticmethod
    def resolve_download_dir(explicit: str | None = None) -> Path:
        if explicit:
            return Path(explicit)
        configured = load_zlibrary_env().get("download_dir") or ""
        return Path(configured) if configured else FALLBACK_DOWNLOAD_DIR

    def set_download_dir(self, directory: str | Path | None):
        self.download_dir = self.resolve_download_dir(str(directory) if directory else None)

    @classmethod
    def from_env(cls, env_path=None, **kwargs):
        config = load_zlibrary_env(env_path)
        client = cls(
            proxies=config.get("proxies") or None,
            domain=config.get("domain") or DEFAULT_DOMAIN,
            **kwargs,
        )
        client.download_dir = cls.resolve_download_dir(config.get("download_dir") or None)
        return client

    @property
    def diagnostics(self) -> dict:
        transport = self._transport
        return {
            "transport": getattr(transport, "name", None),
            "used_browser": bool(getattr(transport, "used_browser", False)),
            "waf_solved": int(getattr(transport, "waf_solved", 0)),
            "last_status": getattr(transport, "last_status", None),
        }

    @property
    def transport(self):
        if self._transport is None:
            self._transport = self._transport_factory()
        return self._transport

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    async def close(self):
        if self._transport is not None:
            await self._transport.close()
        self.cookies = {}
        self.profile = None
        self.logged_in = False

    def _require_profile(self):
        if not self.logged_in:
            raise NoProfileError(
                "Log in before calling this endpoint. Use login() first."
            )

    async def login(self, email: str, password: str) -> dict:
        if not email or not password:
            raise LoginFailed("email and password are both required")

        response = await self.transport.fetch(
            self.mirror + LOGIN_PATH,
            method="POST",
            data=dict(LOGIN_PAYLOAD, email=email, password=password),
        )
        status = response.get("status")
        body = response.get("html") or ""
        try:
            document = _json_object(body, "login response")
        except ParseFailed as exc:
            raise LoginFailed(
                "Unexpected login response (HTTP %s): %s" % (status, body[:200]),
                http_status=status,
            ) from exc

        payload = document.get("response")
        if not isinstance(payload, dict):
            payload = document
        if payload.get("validationError"):
            raise LoginFailed(
                "Login rejected: %s" % payload.get("validationError"), http_status=status
            )
        if status not in (None, 200):
            raise LoginFailed("Login failed with HTTP %s" % status, http_status=status)

        self.cookies = {k: v for k, v in (response.get("cookies") or {}).items()}
        self.logged_in = True
        self.profile = self._describe_session(response.get("transport"))
        await self.save_session()
        return self.profile

    def _describe_session(self, transport) -> dict:
        """当前身份 cookie 的可展示形态——key 只留前四位与长度，不外传完整凭据。"""
        key = self.cookies.get("remix_userkey", "")
        return {
            "logged_in": True,
            "remix_userid": self.cookies.get("remix_userid", ""),
            "remix_userkey_present": bool(key),
            "remix_userkey_masked": ("%s…(%d chars)" % (key[:4], len(key))) if key else "",
            "transport": transport,
        }

    @staticmethod
    def session_file() -> Path:
        return SESSION_FILE

    async def save_session(self) -> None:
        """把两项身份 cookie 写进会话文件；缺任何一项就不落盘，免得存下半套废凭据。"""
        pairs = {name: str(self.cookies.get(name) or "") for name in REMIX_COOKIES}
        if not all(pairs.values()):
            return
        try:
            SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
            SESSION_FILE.write_text(json.dumps(pairs, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    async def restore_session(self) -> bool:
        """用已保存的身份接着用，不需要再点登录。

        先看会话文件，没有就退到 `.env` 里那对 `ZLIBRARY_REMIX_*`（设置页本来就在写）。
        站点明确不认这套身份时才删掉文件；断网、503/513 这类"没问到"只当本次未登录，
        凭据留着，下次请求再试。
        """
        if self.logged_in:
            return True
        self._restore_at = asyncio.get_running_loop().time()
        pairs = self._read_session_file() or self._env_identity()
        if not pairs:
            return False

        await self.transport.adopt_cookies(pairs, self.domain)
        self.cookies = pairs
        self.logged_in = True
        alive = await self.session_alive()
        if alive:
            self.profile = self._describe_session("session")
            if not SESSION_FILE.is_file():
                await self.save_session()
            return True
        if alive is None:
            self.cookies = {}
            self.profile = None
            self.logged_in = False
            return False
        await self.logout()
        return False

    async def maybe_restore(self) -> bool:
        """未登录时再试一次恢复；两次尝试至少间隔 ``SESSION_RETRY_SECONDS``，不反复打站点。"""
        if self.logged_in:
            return True
        now = asyncio.get_running_loop().time()
        if self._restore_at and now - self._restore_at < SESSION_RETRY_SECONDS:
            return False
        return await self.restore_session()

    @staticmethod
    def _read_session_file() -> dict:
        try:
            payload = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(payload, dict):
            return {}
        pairs = {name: str(payload.get(name) or "").strip() for name in REMIX_COOKIES}
        return pairs if all(pairs.values()) else {}

    @staticmethod
    def _env_identity() -> dict:
        """`.env` 里已有的 `remix_userid`/`remix_userkey`，没有会话文件时也能直接当登录态。"""
        config = load_zlibrary_env()
        pairs = {name: str(config.get(name) or "").strip() for name in REMIX_COOKIES}
        return pairs if all(pairs.values()) else {}

    async def session_alive(self):
        """读一次自己的主页接口验证身份 cookie。

        返回 ``True`` 表示仍有效，``False`` 表示站点明确不认（该清掉废凭据了），
        ``None`` 表示压根没问到（断网、503/513 一类），不能据此判定过期。
        """
        try:
            response = await self.transport.fetch(self.mirror + EAPI_PROFILE_PATH)
        except ZlibError:
            return None

        status = response.get("status")
        try:
            document = _json_object(response.get("html") or "", "profile response")
        except ParseFailed:
            return None if status in (429, 503, 513, 517) else False
        if status in (401, 403):
            return False

        user = document.get("user") or {}
        return bool(user.get("id") or user.get("downloads_limit"))

    async def login_from_env(self, env_path=None) -> dict:
        config = load_zlibrary_env(env_path)
        return await self.login(config["email"], config["password"])

    async def download_book(self, link: str, dest_dir=None, filename_hint: str = "", authors=None,
                            final_name: str = "", reuse_path: str = "", on_progress=None) -> dict:
        """Stream one book file to disk through the challenge-aware transport.

        ``link`` accepts a full ``/dl/...`` url or a bare download token.
        ``on_progress(done, total)`` is called per received chunk.
        名字按站点的 ``标题 (作者)`` 约定来。调用方（下载列表）已经拼好名字时传
        ``final_name``，客户端不再二次截断，只删掉 Windows 禁用字符以防名字里带路径分隔符。
        ``reuse_path`` 是调用方按**书号**确认「同一本书已经在盘上」时给的那个文件；除此之外
        同名一律让位给 ``_1``、``_2``，绝不把别的书的文件当成本本复用。
        """
        self._require_profile()
        if not link:
            raise NoIdError("No download link provided.")

        url = link if link.startswith("http") else "%s/dl/%s" % (self.mirror, link.lstrip("/"))
        directory = Path(dest_dir) if dest_dir else self.download_dir
        directory.mkdir(parents=True, exist_ok=True)

        title = filename_hint or unquote(url.rstrip("/").split("/")[-1])
        stem = strip_forbidden(final_name) if final_name else book_filename(title, authors)

        if reuse_path:
            existing = Path(reuse_path)
            if existing.is_file():
                size = existing.stat().st_size
                if on_progress:
                    on_progress(size, size)
                return {"path": str(existing), "bytes": size, "total": size, "reused": True,
                        "transport": None, "content_type": ""}

        target = directory / free_stem(directory, stem)

        transport = self.transport
        if not hasattr(transport, "fetch_binary"):
            raise ZlibConfigError("当前传输层不支持文件下载")
        outcome = await transport.fetch_binary(
            url, target, timeout=max(self.timeout, 600.0), on_progress=on_progress
        )
        outcome["reused"] = False
        return outcome

    async def logout(self):
        self.cookies = {}
        self.profile = None
        self.logged_in = False
        try:
            SESSION_FILE.unlink(missing_ok=True)
        except OSError:
            pass

    async def search(
        self,
        q: str = "",
        *,
        exact: bool = False,
        from_year=None,
        to_year=None,
        lang=None,
        extensions=None,
        count: int = 10,
    ) -> SearchPaginator:
        self._require_profile()
        if not q:
            raise EmptyQueryError("Search query is empty.")

        payload = "%s/s/%s?" % (self.mirror, quote(q))
        if exact:
            payload += "&e=1"
        payload = _append_filters(payload, lang, extensions, from_year, to_year)
        return await self._paginate(SearchPaginator, payload, count)

    async def full_text_search(
        self,
        q: str = "",
        *,
        exact: bool = False,
        phrase: bool = False,
        words: bool = False,
        from_year=None,
        to_year=None,
        lang=None,
        extensions=None,
        count: int = 10,
    ) -> SearchPaginator:
        self._require_profile()
        if not q:
            raise EmptyQueryError("Search query is empty.")
        if not phrase and not words:
            raise ZlibConfigError(
                "Specify words=True to match words, or phrase=True to match a phrase."
            )
        if phrase and len(q.split(" ")) < 2:
            raise ZlibConfigError(
                "At least 2 words must be provided for phrase search. Use words=True."
            )

        payload = "%s/fulltext/%s?&type=%s" % (self.mirror, quote(q), "phrase" if phrase else "words")
        if exact:
            payload += "&e=1"
        payload = _append_filters(payload, lang, extensions, from_year, to_year)
        return await self._paginate(SearchPaginator, payload, count)

    async def get_by_id(self, book_id: str = "") -> dict:
        if not book_id:
            raise NoIdError("No ID provided for the book lookup.")
        url = "%s/book/%s" % (self.mirror, book_id)
        response = await self.transport.fetch(url)
        return parse_book_detail(page_html(response, url), self.mirror, url)

    async def get_limits(self) -> dict:
        self._require_profile()
        try:
            response = await self.transport.fetch(self.mirror + EAPI_PROFILE_PATH)
            document = _json_object(page_html(response, self.mirror + EAPI_PROFILE_PATH), "profile response")
            user = document.get("user", document)
            used = int(user["downloads_today"])
            allowed = int(user["downloads_limit"])
            return {
                "daily_amount": used,
                "daily_allowed": allowed,
                "daily_remaining": allowed - used,
                "daily_reset": user.get("downloads_reset", "") or "",
                "source": "eapi",
            }
        except (ZlibError, KeyError, TypeError, ValueError):
            url = self.mirror + DOWNLOADS_PAGE_PATH
            response = await self.transport.fetch(url)
            limits = parse_limits_html(page_html(response, url), url)
            limits["source"] = "html"
            return limits

    async def downloaded_books(self, *, limit: int = 200, max_pages: int = 60, pause: float = 0.4) -> list[dict]:
        """Walk the site's own downloaded-book list and return its entries verbatim.

        Each entry carries ``title``, ``author`` (comma separated), ``extension`` and
        ``filesize``. Pages of 200 keep a few thousand books down to a couple of dozen
        requests instead of one query per title.
        """
        self._require_profile()
        entries = []
        page = 1
        while page and page <= max_pages:
            url = "%s%s?page=%d&limit=%d" % (self.mirror, EAPI_DOWNLOADED_PATH, page, int(limit))
            response = await self.transport.fetch(url)
            document = _json_object(page_html(response, url), "downloaded response")
            entries.extend(document.get("books") or [])
            page = int((document.get("pagination") or {}).get("next") or 0)
            if page:
                await asyncio.sleep(pause)
        return entries

    async def download_history(
        self, *, page: int = 1, date_from: date = None, date_to: date = None
    ) -> DownloadsPaginator:
        self._require_profile()
        if not isinstance(page, int) or isinstance(page, bool):
            raise ZlibConfigError("page must be an int")
        for value in (date_from, date_to):
            if value is not None and not isinstance(value, date):
                raise ZlibConfigError("date_from/date_to must be datetime.date")

        # A date range is only meaningful when both ends are present; a single
        # endpoint falls back to an unfiltered query.
        if date_from and date_to:
            span = "&date_from=%s&date_to=%s" % (
                date_from.strftime("%Y-%m-%d"),
                date_to.strftime("%Y-%m-%d"),
            )
        else:
            span = "&date_from=&date_to="

        url = "%s%s?%s" % (self.mirror, DOWNLOAD_HISTORY_PATH, span.lstrip("&"))
        paginator = DownloadsPaginator(url, 10, self.transport, self.mirror)
        paginator.page = max(1, page)
        await paginator.init()
        self._attach(paginator)
        return paginator

    async def search_public_booklists(
        self, q: str = "", *, count: int = 10, order=""
    ) -> BooklistPaginator:
        self._require_profile()
        return await self._booklists("%s/booklists" % self.mirror, q, count, order)

    async def search_private_booklists(
        self, q: str = "", *, count: int = 10, order=""
    ) -> BooklistPaginator:
        self._require_profile()
        return await self._booklists("%s/booklists/my" % self.mirror, q, count, order)

    async def booklist_books(self, list_ref: str, *, page: int = 1) -> dict:
        """Return the books of one booklist plus their ``download_url`` strings.

        No request is ever made to a download url from this client.
        """
        self._require_profile()
        if not list_ref:
            raise NoIdError("No booklist reference provided.")

        url = _booklist_page_url(self.mirror, list_ref, page)
        response = await self.transport.fetch(url)
        parsed = parse_booklist_detail(page_html(response, url), self.mirror)
        return {
            "items": [dict(item) for item in parsed["items"]],
            "total": parsed["total"],
            "page": int(page),
        }

    async def _booklists(self, base: str, q: str, count: int, order) -> BooklistPaginator:
        value = order.value if hasattr(order, "value") else (order or "")
        url = "%s?searchQuery=%s&order=%s&page=1" % (base, quote(q), quote(str(value)))
        paginator = BooklistPaginator(url, count, self.transport, self.mirror)
        await paginator.init()
        await paginator.next()
        self._attach(paginator)
        return paginator

    async def _paginate(self, cls, url: str, count: int):
        paginator = cls(url, count, self.transport, self.mirror)
        await paginator.init()
        await paginator.next()
        self._attach(paginator)
        return paginator

    def _attach(self, paginator):
        for items in paginator.storage.values():
            for item in items:
                setter = getattr(item, "set_transport", None)
                if setter:
                    setter(self.transport)


def _json_object(body: str, what: str) -> dict:
    import json

    try:
        document = json.loads(body)
    except ValueError as exc:
        raise ParseFailed("%s is not valid JSON" % what) from exc
    if not isinstance(document, dict):
        raise ParseFailed("%s is not a JSON object" % what)
    return document


def _booklist_page_url(mirror: str, reference: str, page: int) -> str:
    """Build a booklist page url from a full url or a bare ``id/hash`` pair."""
    page = max(1, int(page))
    reference = (reference or "").strip().split("?")[0]
    if "://" in reference:
        return "%s?page=%d" % (reference, page)
    if reference.startswith("/"):
        return "%s%s?page=%d" % (mirror, reference, page)
    return "%s/booklist/%s?page=%d" % (mirror, reference.strip("/"), page)


__all__ = ["ZlibClient"]
