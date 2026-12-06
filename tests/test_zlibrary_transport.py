import asyncio
import os
import tempfile
import unittest
from pathlib import Path

import zlibrary_transport as tr
from zlibrary_async_const import ParseFailed, ZlibConfigError
import tests.test_zlibrary_diamwall as challenge_fixture


CHALLENGE_HTML = challenge_fixture.CHALLENGE_PAGE
REAL_HTML = "<html><body><div id='searchResultBox'>translated classics</div></body></html>"
BLOCKED_HTML = "<html><title>Verifying your browser | DiamWall</title></html>"


class FakeCookies(dict):
    def set(self, name, value, domain=None, path=None):
        self[name] = {"value": value, "domain": domain, "path": path}

    def __getitem__(self, name):
        entry = dict.__getitem__(self, name)
        return entry["value"] if isinstance(entry, dict) else entry

    def meta(self, name):
        return dict.__getitem__(self, name)

    def __delitem__(self, name):
        dict.__delitem__(self, name)


class FakeResponse:
    def __init__(self, status, text):
        self.status_code = status
        self.text = text


class Streamed:
    """A streamed download response: headers first, then the body in chunks."""

    def __init__(self, status=200, chunks=(b"",), headers=None, text=""):
        self.status_code = status
        self.text = text
        self.headers = dict(headers or {})
        self._chunks = list(chunks)
        self.closed = False

    def aiter_content(self, chunk_size=0):
        chunks = list(self._chunks)

        async def gen():
            for chunk in chunks:
                yield chunk

        return gen()

    async def atext(self):
        return self.text

    async def aclose(self):
        self.closed = True


class BrokenStream(Streamed):
    """A body that stops mid-transfer."""

    def aiter_content(self, chunk_size=0):
        chunks = list(self._chunks)

        async def gen():
            yield chunks[0]
            raise OSError("connection reset")

        return gen()


def stream_session(response):
    class _Session(FakeSession):
        async def get(self, url, **kwargs):
            self.calls.append(("GET", url, kwargs.get("stream")))
            return response

    return _Session([])


class FakeSession:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.cookies = FakeCookies()
        self.closed = False

    async def get(self, url, **kwargs):
        self.calls.append(("GET", url))
        return self._next()

    async def post(self, url, **kwargs):
        self.calls.append(("POST", url))
        return self._next()

    def _next(self):
        if not self.script:
            raise AssertionError("transport asked for more responses than scripted")
        status, text = self.script.pop(0)
        return FakeResponse(status, text)

    async def __aexit__(self, *exc):
        self.closed = True


class FakeBrowser:
    name = "browser"

    def __init__(self, html=REAL_HTML, cookies=None, status=200):
        self.html = html
        self.cookies = cookies or {"remix_userid": "42"}
        self.status = status
        self.calls = []

    async def fetch(self, url, **kwargs):
        self.calls.append(url)
        return {"status": self.status, "html": self.html, "cookies": dict(self.cookies), "transport": "browser"}

    async def close(self):
        return None


class BuildProxiesTests(unittest.TestCase):
    def test_empty_values_mean_direct(self):
        self.assertIsNone(tr.build_proxies(None))
        self.assertIsNone(tr.build_proxies([]))
        self.assertIsNone(tr.build_proxies(["   "]))

    def test_scalar_is_rejected(self):
        with self.assertRaises(ZlibConfigError):
            tr.build_proxies("http://127.0.0.1:1")

    def test_scheme_is_required(self):
        with self.assertRaises(ZlibConfigError):
            tr.build_proxies(["127.0.0.1:1"])

    def test_first_entry_folds_into_both_schemes(self):
        self.assertEqual(
            tr.build_proxies(["socks5://host:1080", "http://second:8080"]),
            {"http": "socks5://host:1080", "https": "socks5://host:1080"},
        )


class CurlTransportTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_plain_page_passes_through(self):
        session = FakeSession([(200, REAL_HTML)])
        transport = tr.CurlTransport(session_factory=lambda: session)
        result = self.run_async(transport.fetch("https://z-library.sk/s/biology?"))

        self.assertEqual(result["status"], 200)
        self.assertIn("searchResultBox", result["html"])
        self.assertEqual(result["transport"], "curl")
        self.assertEqual(session.calls, [("GET", "https://z-library.sk/s/biology?")])
        self.assertEqual(transport.waf_solved, 0)
        self.run_async(transport.close())
        self.assertTrue(session.closed)

    def test_challenge_is_solved_then_retried_once(self):
        original = os.getcwd()
        scratch = tempfile.mkdtemp()
        try:
            os.chdir(scratch)
            session = FakeSession([(503, CHALLENGE_HTML), (200, REAL_HTML)])
            session.cookies.set("c_token", "stale-value", domain="z-library.sk", path="/")
            transport = tr.CurlTransport(session_factory=lambda: session)
            result = self.run_async(transport.fetch("https://z-library.sk/"))

            self.assertEqual(result["status"], 200)
            self.assertIn("searchResultBox", result["html"])
            self.assertEqual(len(session.calls), 2)
            self.assertEqual(transport.waf_solved, 1)
            self.run_async(transport.close())

            token = session.cookies["c_token"]
            self.assertNotEqual(token, "stale-value")
            self.assertTrue(token.startswith("0AAA"))
            self.assertIn("c_time", session.cookies)
            self.assertEqual(session.cookies.meta("c_token")["domain"], "z-library.sk")
            self.assertFalse(os.path.exists(os.path.join(scratch, "test.html")))
            self.assertEqual(os.listdir(scratch), [])
        finally:
            os.chdir(original)

    def test_unsolvable_challenge_raises_parse_failed(self):
        session = FakeSession([(503, BLOCKED_HTML)])
        transport = tr.CurlTransport(session_factory=lambda: session)
        with self.assertRaises(ParseFailed) as ctx:
            self.run_async(transport.fetch("https://z-library.sk/"))
        self.assertEqual(ctx.exception.http_status, 503)
        self.run_async(transport.close())

    def test_network_error_becomes_parse_failed(self):
        class BrokenSession(FakeSession):
            async def get(self, url, **kwargs):
                raise OSError("connection refused")

        transport = tr.CurlTransport(session_factory=lambda: BrokenSession([]))
        with self.assertRaises(ParseFailed):
            self.run_async(transport.fetch("https://z-library.sk/"))
        self.run_async(transport.close())


class FetchBinaryTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_html_body_is_rejected_and_no_file_written(self):
        page = Streamed(chunks=(b"<!DOCTYPE html><html>challenge</html>",), headers={"content-type": "text/html"})
        transport = tr.CurlTransport(session_factory=lambda: stream_session(page))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            with self.assertRaises(ParseFailed):
                self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertFalse(target.exists())
            self.assertEqual(list(Path(temp_dir).iterdir()), [])
        self.run_async(transport.close())

    def test_binary_success_writes_file_and_reads_filename(self):
        binary = Streamed(
            chunks=(b"PK03", b"04payload"),
            headers={"content-disposition": 'attachment; filename="outer.pdf"', "content-length": "13"},
        )
        transport = tr.CurlTransport(session_factory=lambda: stream_session(binary))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "out.bin"
            outcome = self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), b"PK0304payload")
            self.assertEqual(outcome["bytes"], 13)
            self.assertEqual(outcome["total"], 13)
            self.assertEqual(outcome["suggested_filename"], "outer.pdf")
            self.assertEqual(list(Path(temp_dir).iterdir()), [target])
        self.assertTrue(binary.closed)
        self.run_async(transport.close())

    def test_stream_is_requested_and_progress_is_reported_per_chunk(self):
        binary = Streamed(chunks=(b"aaaa", b"bbbb", b"cc"), headers={"content-length": "10"})
        session = stream_session(binary)
        transport = tr.CurlTransport(session_factory=lambda: session)
        seen = []
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            outcome = self.run_async(
                transport.fetch_binary("https://z-library.sk/dl/x", target, on_progress=lambda done, total: seen.append((done, total)))
            )
            self.assertEqual(outcome["bytes"], 10)
        self.assertEqual(session.calls[0][2], True)
        self.assertEqual(seen, [(4, 10), (8, 10), (10, 10)])
        self.run_async(transport.close())

    def test_missing_content_length_reports_zero_total(self):
        binary = Streamed(chunks=(b"abcd",))
        transport = tr.CurlTransport(session_factory=lambda: stream_session(binary))
        seen = []
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            self.run_async(
                transport.fetch_binary("https://z-library.sk/dl/x", target, on_progress=lambda done, total: seen.append((done, total)))
            )
        self.assertEqual(seen, [(4, 0)])
        self.run_async(transport.close())

    def test_mid_stream_failure_leaves_no_file_and_no_part(self):
        broken = BrokenStream(chunks=(b"half", b"never"), headers={"content-length": "9"})
        transport = tr.CurlTransport(session_factory=lambda: stream_session(broken))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            with self.assertRaises(OSError):
                self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertFalse(target.exists())
            self.assertEqual(list(Path(temp_dir).iterdir()), [])
        self.run_async(transport.close())

    def test_empty_body_raises_without_writing(self):
        empty = Streamed(chunks=(), headers={"content-length": "0"})
        transport = tr.CurlTransport(session_factory=lambda: stream_session(empty))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            with self.assertRaises(ParseFailed):
                self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertFalse(target.exists())
        self.run_async(transport.close())

    def test_extension_is_added_from_content_type(self):
        binary = Streamed(chunks=(b"%PDF-1.7 body",), headers={"content-type": "application/pdf"})
        transport = tr.CurlTransport(session_factory=lambda: stream_session(binary))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book"
            outcome = self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertTrue(Path(outcome["path"]).exists())
            self.assertEqual(Path(outcome["path"]).name, "book.pdf")
        self.run_async(transport.close())

    def test_unknown_content_type_keeps_the_given_name(self):
        binary = Streamed(chunks=(b"raw bytes",), headers={"content-type": "application/octet-stream"})
        transport = tr.CurlTransport(session_factory=lambda: stream_session(binary))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book"
            outcome = self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertEqual(Path(outcome["path"]).name, "book")
        self.run_async(transport.close())

    def test_non_200_raises_without_writing(self):
        forbidden = Streamed(status=403, chunks=(b"nope",), text="forbidden")
        transport = tr.CurlTransport(session_factory=lambda: stream_session(forbidden))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "x.bin"
            with self.assertRaises(ParseFailed) as ctx:
                self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertEqual(ctx.exception.http_status, 403)
            self.assertFalse(target.exists())
        self.run_async(transport.close())

    def test_octet_stream_uses_the_suggested_filename_extension(self):
        binary = Streamed(
            chunks=(b"AZW3BODY",),
            headers={
                "content-type": "application/octet-stream",
                "content-disposition": 'attachment; filename*=UTF-8\'\'%E6%B4%BB%E7%9D%80.azw3',
            },
        )
        transport = tr.CurlTransport(session_factory=lambda: stream_session(binary))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "活着"
            outcome = self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertEqual(Path(outcome["path"]).name, "活着.azw3")
            self.assertEqual(Path(outcome["path"]).read_bytes(), b"AZW3BODY")
        self.run_async(transport.close())

    def test_suffix_of_rejects_unlikely_extensions(self):
        self.assertEqual(tr.suffix_of("book.pdf"), ".pdf")
        self.assertEqual(tr.suffix_of("book.tar.gz"), ".gz")
        self.assertEqual(tr.suffix_of("no extension"), "")
        self.assertEqual(tr.suffix_of("evil.verylongsuffix"), "")
        self.assertEqual(tr.suffix_of(""), "")

    def test_dotted_book_name_still_gets_the_real_extension(self):
        binary = Streamed(chunks=(b"%PDF-1.7 x",), headers={"content-type": "application/pdf"})
        transport = tr.CurlTransport(session_factory=lambda: stream_session(binary))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "[发现之旅]14.化石-洪荒世界的印记"
            outcome = self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertEqual(Path(outcome["path"]).name, "[发现之旅]14.化石-洪荒世界的印记.pdf")
            self.assertTrue(Path(outcome["path"]).exists())
        self.run_async(transport.close())

    def test_an_existing_extension_is_not_appended_twice(self):
        binary = Streamed(chunks=(b"%PDF-1.7 x",), headers={"content-type": "application/pdf"})
        transport = tr.CurlTransport(session_factory=lambda: stream_session(binary))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "书.pdf"
            outcome = self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertEqual(Path(outcome["path"]).name, "书.pdf")
        self.run_async(transport.close())

    def test_rfc5987_filename_is_percent_decoded(self):
        got = tr.content_disposition_filename(
            {"content-disposition": "attachment; filename*=UTF-8''%E5%B1%80%E5%A4%96%E4%BA%BA.pdf"}
        )
        self.assertEqual(got, "局外人.pdf")

class TransportFallbackTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_ok_response_never_touches_browser(self):
        browser = FakeBrowser()
        session = FakeSession([(200, REAL_HTML)])
        transport = tr.Transport(
            session_factory=lambda: session, browser_factory=lambda: browser
        )
        result = self.run_async(transport.fetch("https://z-library.sk/"))

        self.assertEqual(result["transport"], "curl")
        self.assertEqual(browser.calls, [])
        self.assertFalse(transport.used_browser)
        self.run_async(transport.close())

    def test_blocked_status_falls_back_and_backfills_cookies(self):
        browser = FakeBrowser(html=REAL_HTML, cookies={"remix_userid": "42"})
        session = FakeSession([(517, BLOCKED_HTML)])
        transport = tr.Transport(
            session_factory=lambda: session, browser_factory=lambda: browser
        )
        result = self.run_async(transport.fetch("https://z-library.sk/"))

        self.assertEqual(result["transport"], "browser")
        self.assertIn("searchResultBox", result["html"])
        self.assertEqual(browser.calls, ["https://z-library.sk/"])
        self.assertTrue(transport.used_browser)
        self.assertEqual(session.cookies["remix_userid"], "42")
        self.run_async(transport.close())

    def test_blocked_post_does_not_use_browser(self):
        browser = FakeBrowser()
        session = FakeSession([(513, BLOCKED_HTML)])
        transport = tr.Transport(
            session_factory=lambda: session, browser_factory=lambda: browser
        )
        with self.assertRaises(ParseFailed) as ctx:
            self.run_async(
                transport.fetch("https://z-library.sk/rpc.php", method="POST", data={})
            )
        self.assertEqual(ctx.exception.http_status, 513)
        self.assertEqual(browser.calls, [])
        self.run_async(transport.close())


class BrowserTransportTests(unittest.TestCase):
    def test_post_is_rejected_without_launching_a_browser(self):
        browser = tr.BrowserTransport()
        with self.assertRaises(ZlibConfigError):
            asyncio.run(browser.fetch("https://z-library.sk/rpc.php", method="POST"))


class NoKillSwitchTests(unittest.TestCase):
    def test_bad_configuration_raises_instead_of_terminating(self):
        try:
            tr.CurlTransport(proxies="socks5://host:9050")
        except SystemExit:
            self.fail("configuration errors must raise, never terminate the process")
        except ZlibConfigError:
            return
        self.fail("expected ZlibConfigError")


def _slices(data: bytes, size: int):
    return [data[i : i + size] for i in range(0, len(data), size)] or [b""]


FINAL_URL = "https://cdl.ncdn.ec/books-files/_collection/userbooks/21abea/redirection?filename=b&md5=9&expires=1796385999"


class RangeSession:
    """Serves one payload the way the resolved CDN address does: 200 first, then 206 ranges."""

    def __init__(self, payload: bytes, mode="ok", chunk=4, expose_final_url=True):
        self.payload = payload
        self.mode = mode
        self.chunk = chunk
        self.expose_final_url = expose_final_url
        self.requests = []
        self.cookies = FakeCookies()

    def _record(self, url, headers):
        entry = (url, (headers or {}).get("Range"), (headers or {}).get("Accept-Encoding"))
        self.requests.append(entry)
        return entry

    async def get(self, url, **kwargs):
        headers = kwargs.get("headers") or {}
        span = headers.get("Range")
        self._record(url, headers)

        if span is None or self.mode == "ignore":
            body = self.payload if self.mode != "headshort" else self.payload[: len(self.payload) // 5]
            response = Streamed(200, _slices(body, self.chunk), {"content-length": str(len(self.payload))})
            if self.mode == "no_length":
                response.headers.pop("content-length")
            else:
                response.headers["accept-ranges"] = "bytes"
            if self.expose_final_url and self.mode != "same_url":
                response.url = FINAL_URL
            return response

        start, end = (int(part) for part in span.split("=", 1)[1].split("-"))
        if self.mode in ("short", "extra"):
            end += -1 if self.mode == "short" else 3
        else:
            end = min(end, len(self.payload) - 1)
        if start > len(self.payload) - 1:
            return Streamed(416, [b"Range"], {"content-range": "bytes */%d" % len(self.payload)})
        body = self.payload[start : end + 1]
        headers = {
            "content-length": str(len(body)),
            "content-range": "bytes %d-%d/%d" % (start, end, len(self.payload)),
        }
        response = Streamed(206, _slices(body, self.chunk), headers)
        if self.expose_final_url and self.mode != "same_url":
            response.url = FINAL_URL
        return response

    def spans(self):
        return [span for _url, span, _enc in self.requests if span]

    def urls(self):
        return [url for url, _span, _enc in self.requests]

    async def __aexit__(self, *exc):
        return None


class RangePlanTests(unittest.TestCase):
    def test_spans_cover_the_file_without_gaps(self):
        self.assertEqual(tr.plan_ranges(10, 4), [(0, 2), (3, 5), (6, 8), (9, 9)])
        self.assertEqual(sum(end - start + 1 for start, end in tr.plan_ranges(9997, 16)), 9997)

    def test_a_file_shorter_than_the_thread_count_yields_fewer_spans(self):
        self.assertEqual(tr.plan_ranges(2, 8), [(0, 0), (1, 1)])
        self.assertEqual(tr.plan_ranges(0, 4), [])
        self.assertEqual(tr.plan_ranges(5, 1), [(0, 4)])

    def test_content_range_total(self):
        self.assertEqual(tr.content_range_total("bytes 0-0/12345"), 12345)
        self.assertEqual(tr.content_range_total("bytes */99"), 99)
        self.assertEqual(tr.content_range_total(""), 0)
        self.assertEqual(tr.content_range_total(None), 0)


class RangedDownloadTests(unittest.TestCase):
    def run_binary(self, session, target, **kwargs):
        transport = tr.CurlTransport(session_factory=lambda: session)
        try:
            return asyncio.run(transport.fetch_binary("https://z-library.sk/dl/x", target, **kwargs))
        finally:
            asyncio.run(transport.close())

    def parsed(self, session):
        return [tuple(int(part) for part in span.split("=", 1)[1].split("-")) for span in session.spans()]

    def test_the_opening_connection_carries_no_range(self):
        session = RangeSession(b"0" * 600)
        with tempfile.TemporaryDirectory() as temp_dir:
            self.run_binary(session, Path(temp_dir) / "book.epub", threads=6)
        self.assertIsNone(session.requests[0][1])
        self.assertEqual(session.requests[0][2], "identity")
        self.assertTrue(all(enc == "identity" for _url, _span, enc in session.requests))

    def test_spans_go_to_the_resolved_address(self):
        session = RangeSession(b"0" * 600)
        with tempfile.TemporaryDirectory() as temp_dir:
            self.run_binary(session, Path(temp_dir) / "book.epub", threads=5)
        self.assertEqual(session.urls()[0], "https://z-library.sk/dl/x")
        self.assertEqual(set(session.urls()[1:]), {FINAL_URL})
        self.assertEqual(len(session.requests), 5)

    def test_file_is_assembled_from_parallel_ranges(self):
        payload = bytes(range(256)) * 5 + b"tail"
        session = RangeSession(payload)
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            outcome = self.run_binary(session, target, threads=6)
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(outcome["bytes"], len(payload))
            self.assertEqual(outcome["total"], len(payload))
            self.assertEqual(list(Path(temp_dir).iterdir()), [target])

    def test_the_opening_body_is_not_requested_again(self):
        payload = b"a" * 1200
        session = RangeSession(payload)
        with tempfile.TemporaryDirectory() as temp_dir:
            self.run_binary(session, Path(temp_dir) / "book.epub", threads=6)
        spans = self.parsed(session)
        self.assertEqual(spans, sorted(spans))
        self.assertEqual(spans[0][0], 200)
        self.assertTrue(all(start <= len(payload) - 1 for start, _end in spans))

    def test_no_zero_length_or_degenerate_range_is_sent(self):
        session = RangeSession(b"z" * 900)
        with tempfile.TemporaryDirectory() as temp_dir:
            self.run_binary(session, Path(temp_dir) / "book.epub", threads=9)
        self.assertNotIn("bytes=0-0", session.spans())
        self.assertTrue(all(end > start for start, end in self.parsed(session)))

    def test_missing_content_length_is_rejected(self):
        session = RangeSession(b"0" * 400, mode="no_length")
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            with self.assertRaises(ParseFailed):
                self.run_binary(session, target, threads=4)
            self.assertEqual(list(Path(temp_dir).iterdir()), [])

    def test_server_ignoring_range_is_rejected(self):
        session = RangeSession(b"0123456789" * 40, mode="ignore")
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            with self.assertRaises(ParseFailed):
                self.run_binary(session, target, threads=4)
            self.assertEqual(list(Path(temp_dir).iterdir()), [])

    def test_truncated_opening_body_leaves_no_file(self):
        session = RangeSession(b"0123456789" * 40, mode="headshort")
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            with self.assertRaises(ParseFailed):
                self.run_binary(session, target, threads=4)
            self.assertEqual(list(Path(temp_dir).iterdir()), [])

    def test_truncated_span_leaves_no_file(self):
        session = RangeSession(b"0123456789" * 40, mode="short")
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            with self.assertRaises(ParseFailed):
                self.run_binary(session, target, threads=5)
            self.assertEqual(list(Path(temp_dir).iterdir()), [])

    def test_overlong_span_leaves_no_file(self):
        session = RangeSession(b"0123456789" * 40, mode="extra")
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            with self.assertRaises(ParseFailed):
                self.run_binary(session, target, threads=3)
            self.assertEqual(list(Path(temp_dir).iterdir()), [])

    def test_progress_counts_every_thread_together(self):
        payload = b"a" * 1200
        session = RangeSession(payload)
        seen = []
        with tempfile.TemporaryDirectory() as temp_dir:
            self.run_binary(
                session, Path(temp_dir) / "book.epub", threads=8, on_progress=lambda done, total: seen.append(done)
            )
        self.assertLess(seen[0], 150)
        self.assertIn(150, seen)
        self.assertEqual(seen[-1], 1200)
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(seen.count(1200), 1)

    def test_one_thread_keeps_the_single_stream_path(self):
        payload = b"single-stream-body"
        session = RangeSession(payload)
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            outcome = self.run_binary(session, target, threads=1)
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(outcome["bytes"], len(payload))
        self.assertEqual(len(session.requests), 1)
        self.assertIsNone(session.requests[0][1])

    def test_suffix_still_comes_from_the_opening_response(self):
        payload = b"%PDF-1.4" + b"0" * 400

        class DispositionSession(RangeSession):
            async def get(self, url, **kwargs):
                response = await super().get(url, **kwargs)
                response.headers["content-disposition"] = 'attachment; filename="inner.pdf"'
                return response

        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book"
            outcome = self.run_binary(DispositionSession(payload), target, threads=3)
        self.assertEqual(Path(outcome["path"]).name, "book.pdf")

    def test_the_composite_transport_forwards_the_thread_count(self):
        payload = b"q" * 500
        session = RangeSession(payload)
        transport = tr.Transport(proxies=None, session_factory=lambda: session)
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            outcome = asyncio.run(transport.fetch_binary("https://z-library.sk/dl/x", target, threads=5))
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(outcome["total"], len(payload))
        asyncio.run(transport.close())
        self.assertIsNone(session.requests[0][1])
        self.assertEqual(len(session.requests), 5)

    def test_the_composite_transport_keeps_single_stream_default(self):
        payload = b"z" * 60
        session = RangeSession(payload)
        transport = tr.Transport(proxies=None, session_factory=lambda: session)
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            outcome = asyncio.run(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertEqual(target.read_bytes(), payload)
        asyncio.run(transport.close())
        self.assertEqual(len(session.requests), 1)
        self.assertIsNone(session.requests[0][1])


if __name__ == "__main__":
    unittest.main()
