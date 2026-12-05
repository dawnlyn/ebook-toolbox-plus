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
        class HtmlOnly:
            status_code = 200
            content = b"<!DOCTYPE html><html>challenge</html>"
            headers = {}

        class HtmlSession(FakeSession):
            async def get(self, url, **kwargs):
                self.calls.append(("GET", url))
                return HtmlOnly()

        transport = tr.CurlTransport(session_factory=lambda: HtmlSession([]))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book.epub"
            with self.assertRaises(ParseFailed):
                self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertFalse(target.exists())
        self.run_async(transport.close())

    def test_binary_success_writes_file_and_reads_filename(self):
        class OkBinary:
            status_code = 200
            content = b"PK0304payload"
            headers = {"content-disposition": 'attachment; filename="outer.pdf"'}

        class OkSession(FakeSession):
            async def get(self, url, **kwargs):
                self.calls.append(("GET", url))
                return OkBinary()

        transport = tr.CurlTransport(session_factory=lambda: OkSession([]))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "out.bin"
            outcome = self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), b"PK0304payload")
            self.assertEqual(outcome["bytes"], 13)
            self.assertEqual(outcome["suggested_filename"], "outer.pdf")
        self.run_async(transport.close())

    def test_extension_is_added_from_content_type(self):
        class PdfBinary:
            status_code = 200
            content = b"%PDF-1.7 body"
            headers = {"content-type": "application/pdf"}

        class PdfSession(FakeSession):
            async def get(self, url, **kwargs):
                return PdfBinary()

        transport = tr.CurlTransport(session_factory=lambda: PdfSession([]))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book"
            outcome = self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertTrue(Path(outcome["path"]).exists())
            self.assertEqual(Path(outcome["path"]).name, "book.pdf")
        self.run_async(transport.close())

    def test_unknown_content_type_keeps_the_given_name(self):
        class Opaque:
            status_code = 200
            content = b"raw bytes"
            headers = {"content-type": "application/octet-stream"}

        class OpaqueSession(FakeSession):
            async def get(self, url, **kwargs):
                return Opaque()

        transport = tr.CurlTransport(session_factory=lambda: OpaqueSession([]))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "book"
            outcome = self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertEqual(Path(outcome["path"]).name, "book")
        self.run_async(transport.close())

    def test_non_200_raises_without_writing(self):
        class Forbidden:
            status_code = 403
            content = b""
            headers = {}

        class BadSession(FakeSession):
            async def get(self, url, **kwargs):
                return Forbidden()

        transport = tr.CurlTransport(session_factory=lambda: BadSession([]))
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "x.bin"
            with self.assertRaises(ParseFailed) as ctx:
                self.run_async(transport.fetch_binary("https://z-library.sk/dl/x", target))
            self.assertEqual(ctx.exception.http_status, 403)
            self.assertFalse(target.exists())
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


if __name__ == "__main__":
    unittest.main()
