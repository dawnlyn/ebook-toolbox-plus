"""HTTP transport for the asynchronous Z-Library client.

The primary path is ``CurlTransport``, which uses ``curl_cffi`` so the TLS and
HTTP/2 fingerprint matches a desktop browser. A DiamWall 503 response is an
in-page SHA-1 proof of work and is solved locally by ``zlibrary_diamwall``.

Responses that stay blocked after the proof of work (HTTP 513/517) are served
by ``BrowserTransport``, which drives a local Chrome through DrissionPage.
DrissionPage and the browser path are synchronous, so every call into them runs
inside ``asyncio.to_thread``.

Proxy URLs are supplied by the caller (from the project ``.env``). No proxy
address is stored in this module, and nothing here writes to the filesystem.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from zlibrary_async_const import (
    IMPERSONATE,
    extension_for_content_type,
    TIMEOUT_TOTAL,
    ParseFailed,
    ZlibConfigError,
    ZlibError,
    ZlibTimeout,
)
import zlibrary_diamwall as diamwall

WAF_RETRY_STATUSES = (503,)
BROWSER_STATUSES = (513, 517)
CHUNK_SIZE = 1 << 16
IDENTITY_HEADERS = {"Accept-Encoding": "identity"}


def build_proxies(proxies) -> dict | None:
    """Fold a list of proxy URLs into the mapping curl_cffi expects."""
    if not proxies:
        return None
    if not isinstance(proxies, (list, tuple)):
        raise ZlibConfigError("proxies must be a list of proxy URLs")
    first = str(proxies[0]).strip()
    if not first:
        return None
    if "://" not in first:
        raise ZlibConfigError("proxy entry must include a scheme, e.g. http:// or socks5://")
    return {"http": first, "https": first}


class CurlTransport:
    """Browser-fingerprinting HTTP transport backed by a reused session."""

    name = "curl"

    def __init__(
        self,
        proxies=None,
        impersonate: str = IMPERSONATE,
        timeout: float = TIMEOUT_TOTAL,
        session_factory=None,
    ):
        self._proxies = build_proxies(proxies)
        self._impersonate = impersonate
        self._timeout = timeout
        self._session_factory = session_factory
        self._session = None
        self.waf_solved = 0
        self.last_status = None
        self.used_browser = False

    async def _ensure_session(self):
        if self._session is not None:
            return self._session
        if self._session_factory:
            self._session = self._session_factory()
            return self._session
        from curl_cffi.requests import AsyncSession

        self._session = await AsyncSession(
            impersonate=self._impersonate,
            proxies=self._proxies,
            timeout=self._timeout,
        ).__aenter__()
        return self._session

    def _cookie_store(self, session):
        return getattr(session, "cookies", None)

    def _absorb(self, session, pairs: dict, host: str) -> None:
        """Write cookies host-only, keeping exactly one entry per name."""
        store = self._cookie_store(session)
        if store is None:
            return
        for name, value in pairs.items():
            try:
                del store[name]
            except Exception:
                pass
            try:
                store.set(name, value, domain=host, path="/")
            except TypeError:
                store.set(name, value)

    async def _request(self, session, url: str, method: str, data, headers, timeout=None, stream=False):
        budget = timeout or self._timeout
        kwargs = {"stream": True} if stream else {}
        if method.upper() == "POST":
            return await session.post(url, data=data, headers=headers, timeout=budget, **kwargs)
        return await session.get(url, headers=headers, timeout=budget, **kwargs)

    async def fetch(self, url: str, *, method: str = "GET", data=None, headers=None) -> dict:
        session = await self._ensure_session()
        host = urlparse(url).netloc
        try:
            response = await self._request(session, url, method, data, headers)
        except asyncio.CancelledError:
            raise ZlibTimeout("请求在完成前被取消: %s" % url)
        except Exception as exc:  # transport-level failure (DNS, TLS, proxy refused)
            raise ParseFailed("请求失败 %s: %s" % (url, exc), http_status=None) from exc

        status = getattr(response, "status_code", None)
        body = getattr(response, "text", "") or ""
        self.last_status = status

        if status in WAF_RETRY_STATUSES and await self._solve_challenge(session, host, body):
            response = await self._request(session, url, method, data, headers)
            status = getattr(response, "status_code", None)
            body = getattr(response, "text", "") or ""
            self.last_status = status

        return {
            "status": status,
            "html": body,
            "cookies": dict(self._cookie_store(session) or {}),
            "transport": self.name,
        }

    async def close(self):
        session, self._session = self._session, None
        if session is not None and hasattr(session, "__aexit__"):
            await session.__aexit__(None, None, None)
        elif session is not None and hasattr(session, "close"):
            session.close()


    async def _solve_challenge(self, session, host: str, body: str) -> bool:
        """Solve an inline 503 proof of work and load the cookies into the session."""
        if not diamwall.is_challenge(body):
            return False
        self.waf_solved += 1
        try:
            spec = diamwall.parse_challenge(body)
            index, elapsed = diamwall.solve(spec)
        except ZlibError:
            raise ParseFailed("DiamWall 503 挑战未能本地求解", http_status=503)
        self._absorb(
            session,
            {
                spec["token_name"].rstrip("="): spec["challenge"] + str(index),
                spec["time_name"].rstrip("="): "%.3f" % max(elapsed, 0.8),
            },
            host,
        )
        await asyncio.sleep(0.2)
        return True

    async def _open(self, session, url: str, host: str, headers, timeout) -> object:
        """GET a streamed response, solving a DiamWall challenge once if it appears."""
        response = None
        for _ in range(2):
            got = await self._request(session, url, "GET", None, headers, timeout=timeout, stream=True)
            status = getattr(got, "status_code", None)
            if status in WAF_RETRY_STATUSES and await self._solve_challenge(session, host, await _read_text(got)):
                continue
            response = got
            break
        if response is None:
            raise ParseFailed("DiamWall 挑战后仍无法下载: %s" % url, http_status=503)
        return response

    async def fetch_binary(
        self, url: str, dest_path, timeout: float | None = None, on_progress=None, threads: int = 1
    ) -> dict:
        """Download a file to ``dest_path``, calling ``on_progress(done, total)`` per chunk.

        ``threads`` above 1 fetches the file over that many parallel ``Range`` connections;
        1 keeps a single streamed request. Nothing reaches the final path until the response
        is a real file: a DiamWall challenge page is read, solved and discarded, and a
        half-written body is dropped instead of left behind as a download.
        """
        dest = Path(dest_path)
        session = await self._ensure_session()
        host = urlparse(url).netloc
        budget = timeout or self._timeout

        if int(threads or 1) > 1:
            return await self._fetch_ranged(session, url, dest, host, budget, int(threads), on_progress)

        response = await self._open(session, url, host, IDENTITY_HEADERS, budget)

        status = getattr(response, "status_code", None)
        self.last_status = status
        headers = getattr(response, "headers", None) or {}
        content_type = headers_get(headers, "content-type")

        if status != 200:
            await _close(response)
            raise ParseFailed("下载失败 HTTP %s: %s" % (status, url), http_status=status)

        suggested = content_disposition_filename(headers)
        if not suffix_of(dest.name):
            # 书名里的点不是扩展名（如 "[发现之旅]14.化石-洪荒世界的印记"），
            # 因此只认真正的扩展名；azw3 的 mime 是 octet-stream，建议文件名优先。
            guess = suffix_of(suggested) or extension_for_content_type(content_type)
            if guess:
                dest = dest.with_name(dest.name + guess)

        total = _content_length(headers)
        written = 0
        temp = dest.with_name(dest.name + ".part")
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            stream = response.aiter_content(chunk_size=CHUNK_SIZE)
            first = await _first_chunk(stream, url, status)
            if first.lstrip().startswith(b"<"):
                raise ParseFailed("下载入口返回的是页面而不是文件: %s" % url, http_status=status)

            with temp.open("wb") as handle:
                handle.write(first)
                written += len(first)
                if on_progress:
                    on_progress(written, total)
                async for chunk in stream:
                    handle.write(chunk)
                    written += len(chunk)
                    if on_progress:
                        on_progress(written, total)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        finally:
            await _close(response)

        temp.replace(dest)
        return {
            "path": str(dest),
            "bytes": written,
            "total": total,
            "content_type": content_type,
            "suggested_filename": content_disposition_filename(headers),
            "transport": self.name,
        }

    async def _fetch_ranged(self, session, url: str, dest: Path, host: str, timeout, threads: int, on_progress) -> dict:
        """Assemble ``dest`` over ``threads`` connections, the way a download manager does.

        The first connection carries no ``Range``: following the entry's redirect is what
        yields the file's real address and size, and its body is kept as the first span.
        The remaining spans are requested against that resolved address, because the entry
        route ignores the header and answers HTTP 416.
        """
        response = await self._open(session, url, host, IDENTITY_HEADERS, timeout)
        opened = True
        state = {"done": 0}
        temp = None
        try:
            status = getattr(response, "status_code", None)
            self.last_status = status
            headers = getattr(response, "headers", None) or {}
            content_type = headers_get(headers, "content-type")
            suggested = content_disposition_filename(headers)
            total = _content_length(headers) or content_range_total(headers_get(headers, "content-range"))
            final = response_url(response) or url
            if status not in (200, 206) or total <= 0:
                raise ParseFailed(
                    "无法取得分块所需的文件大小（HTTP %s，Content-Length=%r，最终地址 %s）: %s"
                    % (status, headers_get(headers, "content-length"), final, url),
                    http_status=status,
                )

            if not suffix_of(dest.name):
                guess = suffix_of(suggested) or extension_for_content_type(content_type)
                if guess:
                    dest = dest.with_name(dest.name + guess)

            parts = plan_ranges(total, threads)
            temp = dest.with_name(dest.name + ".part")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with temp.open("wb") as handle:
                handle.truncate(total)
                await self._copy_head(response, handle, parts[0][1] + 1, state, total, on_progress, url, status)
                await _close(response)
                opened = False

                tasks = [
                    asyncio.create_task(
                        self._fetch_part(
                            session, final, urlparse(final).netloc, handle, start, end, timeout, state, total, on_progress
                        )
                    )
                    for start, end in parts[1:]
                ]
                try:
                    await asyncio.gather(*tasks)
                except BaseException:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    raise
        except BaseException:
            if temp is not None:
                temp.unlink(missing_ok=True)
            raise
        finally:
            if opened:
                await _close(response)

        temp.replace(dest)
        return {
            "path": str(dest),
            "bytes": state["done"],
            "total": total,
            "content_type": content_type,
            "suggested_filename": suggested,
            "transport": self.name,
        }

    async def _copy_head(
        self, response, handle, want: int, state: dict, total: int, on_progress, url: str, status
    ) -> None:
        """Keep the first ``want`` bytes of the opening response as the first span.

        Bytes past ``want`` belong to spans fetched by their own ranged requests, so they
        are dropped rather than written twice.
        """
        position = 0
        stream = response.aiter_content(chunk_size=CHUNK_SIZE)
        while position < want:
            chunk = await _next_chunk(stream)
            if not chunk:
                raise ParseFailed("首段只收到 %d 字节，需要 %d: %s" % (position, want, url), http_status=status)
            room = min(len(chunk), want - position)
            handle.seek(position)
            handle.write(chunk[:room])
            position += room
            state["done"] += room
            if on_progress:
                on_progress(state["done"], total)

    async def _fetch_part(
        self, session, url, host, handle, start: int, end: int, timeout, state: dict, total: int, on_progress
    ) -> None:
        """Fetch one ``bytes=start-end`` span and write it at its own offset."""
        headers = dict(IDENTITY_HEADERS)
        headers["Range"] = "bytes=%d-%d" % (start, end)
        response = await self._open(session, url, host, headers, timeout)
        try:
            status = getattr(response, "status_code", None)
            self.last_status = status
            if status != 206:
                raise ParseFailed(
                    "分块 %d-%d 收到 HTTP %s（最终地址 %s）: %s"
                    % (start, end, status, response_url(response), url),
                    http_status=status,
                )

            position = start
            async for chunk in response.aiter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue
                handle.seek(position)
                handle.write(chunk)
                position += len(chunk)
                state["done"] += len(chunk)
                if on_progress:
                    on_progress(state["done"], total)
                if position > end + 1:
                    raise ParseFailed("分块 %d-%d 收到了超出区间的数据: %s" % (start, end, url), http_status=status)
            if position != end + 1:
                raise ParseFailed(
                    "分块 %d-%d 只收到 %d 字节: %s" % (start, end, position - start, url), http_status=status
                )
        finally:
            await _close(response)


def headers_get(headers, name: str) -> str:
    try:
        return headers.get(name) or ""
    except Exception:
        return ""


def response_url(response) -> str:
    """The address actually served, redirects included — i.e. who answered this request."""
    return str(getattr(response, "url", "") or "")


async def _read_text(response) -> str:
    """Body of a streamed response, used for the small challenge and error pages."""
    reader = getattr(response, "atext", None)
    if reader is not None:
        return await reader() or ""
    return getattr(response, "text", "") or ""


async def _close(response) -> None:
    closer = getattr(response, "aclose", None)
    if closer is not None:
        await closer()
        return
    closer = getattr(response, "close", None)
    if closer is not None:
        closer()


async def _next_chunk(stream):
    """One chunk of a streamed body, or empty bytes once the server stopped sending."""
    try:
        return await stream.__anext__()
    except StopAsyncIteration:
        return b""


async def _first_chunk(stream, url: str, status):
    try:
        return await stream.__anext__()
    except StopAsyncIteration as exc:
        raise ParseFailed("下载入口没有返回内容: %s" % url, http_status=status) from exc


def _content_length(headers) -> int:
    try:
        return int(headers_get(headers, "content-length") or 0)
    except ValueError:
        return 0


def content_range_total(value) -> int:
    """Read the whole-file size out of a ``Content-Range: bytes 0-0/12345`` header."""
    tail = str(value or "").rpartition("/")[2].strip()
    return int(tail) if tail.isdigit() else 0


def plan_ranges(total: int, threads: int) -> list[tuple[int, int]]:
    """Split a file into inclusive ``[start, end]`` byte spans of equal size.

    A file shorter than the thread count yields fewer spans rather than empty ones.
    """
    parts = max(1, min(int(threads) or 1, int(total)))
    size = -(-int(total) // parts)
    spans = []
    start = 0
    while start < total:
        end = min(start + size - 1, total - 1)
        spans.append((start, end))
        start = end + 1
    return spans


def suffix_of(filename: str) -> str:
    """Return a plausible file extension taken from a suggested filename."""
    tail = Path(str(filename or "")).suffix
    return tail if re.fullmatch(r"\.[A-Za-z0-9]{1,6}", tail or "") else ""


def content_disposition_filename(headers) -> str:
    """Pull a filename out of a Content-Disposition header, if the server sent one."""
    raw = headers.get("content-disposition") or ""
    if not raw:
        return ""
    star = re.search(r"filename\*=UTF-8''([^;]+)", raw, re.I)
    if star:
        return unquote(star.group(1).strip().strip('"'))
    plain = re.search(r'filename="?([^";]+)"?', raw)
    return plain.group(1).strip() if plain else ""


class BrowserTransport:
    """Fallback that reads a rendered page from a locally running Chrome."""

    name = "browser"

    def __init__(self, headless: bool = False, timeout: float = TIMEOUT_TOTAL):
        self._headless = headless
        self._timeout = timeout
        self.last_status = None
        self.used_browser = True

    def _read_sync(self, url: str) -> dict:
        from DrissionPage import ChromiumPage, ChromiumOptions

        options = ChromiumOptions()
        if self._headless:
            options.headless(True)
        page = ChromiumPage(addr_or_opts=options)
        try:
            page.get(url, timeout=self._timeout)
            html = page.html or ""
            cookies = {}
            for cookie in page.cookies():
                name = cookie.get("name") if isinstance(cookie, dict) else getattr(cookie, "name", None)
                value = cookie.get("value") if isinstance(cookie, dict) else getattr(cookie, "value", None)
                if name and value:
                    cookies[name] = value
            status = getattr(page, "status", None)
            self.last_status = status
            return {"status": status or 200, "html": html, "cookies": cookies, "transport": self.name}
        finally:
            page.quit()

    async def fetch(self, url: str, *, method: str = "GET", data=None, headers=None) -> dict:
        if method.upper() != "GET":
            raise ZlibConfigError("浏览器通道只用于读取页面，不支持 %s" % method.upper())
        try:
            return await asyncio.to_thread(self._read_sync, url)
        except ZlibError:
            raise
        except Exception as exc:
            raise ParseFailed("浏览器通道取页失败 %s: %s" % (url, exc)) from exc

    async def close(self):
        return None


class Transport:
    """Curl first, browser when the proof of work is not enough."""

    def __init__(self, proxies=None, impersonate=IMPERSONATE, timeout=TIMEOUT_TOTAL,
                 session_factory=None, browser_factory=None):
        self.curl = CurlTransport(
            proxies=proxies, impersonate=impersonate, timeout=timeout,
            session_factory=session_factory,
        )
        self._browser_factory = browser_factory
        self._browser = None
        self.waf_solved = 0
        self.used_browser = False
        self.last_status = None

    @property
    def name(self):
        return "browser" if self.used_browser else "curl"

    async def fetch(self, url: str, *, method: str = "GET", data=None, headers=None) -> dict:
        result = await self.curl.fetch(url, method=method, data=data, headers=headers)
        self.waf_solved = self.curl.waf_solved
        self.last_status = self.curl.last_status
        status = result.get("status")

        if status not in BROWSER_STATUSES:
            if method.upper() == "GET":
                self.used_browser = False
            return result

        if method.upper() != "GET":
            raise ParseFailed("接口被 DiamWall 拦截: %s (HTTP %s)" % (url, status), http_status=status)

        if self._browser is None:
            self._browser = self._browser_factory() if self._browser_factory else BrowserTransport()
        outcome = await self._browser.fetch(url)
        cookies = outcome.get("cookies") or {}
        if cookies:
            await self.curl._ensure_session()
            self.curl._absorb(self.curl._session, cookies, urlparse(url).netloc)
        self.used_browser = True
        self.last_status = outcome.get("status")
        return outcome

    async def fetch_binary(
        self, url: str, dest_path, timeout: float | None = None, on_progress=None, threads: int = 1
    ) -> dict:
        """Write a file to disk; only the curl channel carries raw bytes."""
        result = await self.curl.fetch_binary(
            url, dest_path, timeout=timeout, on_progress=on_progress, threads=threads
        )
        self.last_status = self.curl.last_status
        self.waf_solved = self.curl.waf_solved
        return result

    async def close(self):
        await self.curl.close()
        if self._browser is not None:
            await self._browser.close()
