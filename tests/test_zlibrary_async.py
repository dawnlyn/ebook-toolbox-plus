import asyncio
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from zlibrary_async import ZlibClient
import zlibrary_async
from zlibrary_async_const import (
        EmptyQueryError,
    Extension,
    Language,
    LoginFailed,
    NoIdError,
    NoProfileError,
    OrderOptions,
    ParseFailed,
    ZlibConfigError,
)
import tests.test_zlibrary_async_dom as fixtures

BS = chr(92)


LOGIN_OK = json.dumps({"response": {"success": True}})
LOGIN_REJECTED = json.dumps({"response": {"success": False, "validationError": "Wrong password"}})
PROFILE_JSON = json.dumps({
    "success": True,
    "user": {"id": "4242", "remix_userkey": "rk", "email": "a@b.c",
             "downloads_today": 20, "downloads_limit": 999},
})


class FakeTransport:
    def __init__(self, script):
        self.script = dict(script)
        self.calls = []
        self.adopted = {}
        self.name = "fake"
        self.used_browser = False

    async def fetch(self, url, **kwargs):
        self.calls.append((kwargs.get("method", "GET"), url, kwargs.get("data")))
        for pattern, payload in self.script.items():
            if pattern in url:
                if isinstance(payload, tuple):
                    status, html = payload
                else:
                    status, html = 200, payload
                return {"status": status, "html": html,
                        "cookies": {"remix_userid": "4242", "remix_userkey": "rk"},
                        "transport": "fake"}
        raise AssertionError("unscripted url: %s" % url)

    async def adopt_cookies(self, pairs, host):
        self.adopted = dict(pairs)
        self.adopted_host = host

    async def close(self):
        return None


def client_for(script, domain="z-library.sk"):
    transport = FakeTransport(script)
    client = ZlibClient(domain=domain, transport=transport)
    return client, transport


class ConfigTests(unittest.TestCase):
    def test_domain_whitelist(self):
        for good in ("z-library.sk", "z-lib.sk", "1lib.sk", "https://z-lib.sk/"):
            self.assertTrue(ZlibClient(domain=good).mirror.startswith("https://"))

        try:
            ZlibClient(domain="evil.example.com")
        except SystemExit:
            self.fail("bad domain must raise, not terminate")
        except ZlibConfigError as exc:
            self.assertIn("Unsupported domain", str(exc))
            self.assertEqual(exc.code, "config_error")
            return
        self.fail("expected ZlibConfigError")

    def test_credentials_are_never_exposed_by_the_profile(self):
        client, _ = client_for({"rpc.php": LOGIN_OK})
        profile = asyncio.run(client.login("a@b.c", "secret-pw"))
        blob = json.dumps(profile) + json.dumps({k: str(v) for k, v in vars(client).items()}, default=str)
        self.assertNotIn("secret-pw", blob)
        self.assertNotIn("a@b.c", blob)
        # the raw token is kept on the cookie jar, never in the returned profile
        self.assertEqual(profile["remix_userkey_masked"].count("rk"), 1)


class LoginTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_login_posts_form_and_reads_remix(self):
        client, transport = client_for({"rpc.php": LOGIN_OK})
        profile = self.run_async(client.login("a@b.c", "pw"))

        self.assertTrue(profile["logged_in"])
        self.assertEqual(profile["remix_userid"], "4242")
        self.assertTrue(profile["remix_userkey_present"])
        self.assertTrue(profile["remix_userkey_masked"].startswith("rk"))
        blob = json.dumps(profile)
        self.assertNotIn('"remix_userkey": "rk"', blob)
        method, url, data = transport.calls[0]
        self.assertEqual((method, url), ("POST", "https://z-library.sk/rpc.php"))
        self.assertEqual(data["action"], "login")
        self.assertEqual(data["isSingleLogin"], 1)
        self.assertEqual(data["site_mode"], "books")
        self.assertEqual(data["email"], "a@b.c")

    def test_validation_error_raises_login_failed(self):
        client, _ = client_for({"rpc.php": LOGIN_REJECTED})
        with self.assertRaises(LoginFailed) as ctx:
            self.run_async(client.login("a@b.c", "pw"))
        self.assertIn("Wrong password", str(ctx.exception))
        self.assertFalse(client.logged_in)

    def test_html_where_json_expected_raises_login_failed(self):
        client, _ = client_for({"rpc.php": "<html>blocked</html>"})
        with self.assertRaises(LoginFailed):
            self.run_async(client.login("a@b.c", "pw"))

    def test_missing_credentials_raises(self):
        client, _ = client_for({"rpc.php": LOGIN_OK})
        with self.assertRaises(LoginFailed):
            self.run_async(client.login("", ""))

    def test_logout_clears_state(self):
        client, _ = client_for({"rpc.php": LOGIN_OK})
        self.run_async(client.login("a@b.c", "pw"))
        self.run_async(client.logout())
        self.assertFalse(client.logged_in)
        with self.assertRaises(NoProfileError):
            self.run_async(client.search(q="x"))


class SearchTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def logged_in(self, script):
        client, transport = client_for(dict(script, **{"rpc.php": LOGIN_OK}))
        self.run_async(client.login("a@b.c", "pw"))
        transport.calls.clear()
        return client, transport

    def test_requires_login(self):
        client, _ = client_for({"/s/": fixtures.SEARCH_HTML})
        with self.assertRaises(NoProfileError):
            self.run_async(client.search(q="biology"))

    def test_empty_query(self):
        client, _ = self.logged_in({"/s/": fixtures.SEARCH_HTML})
        with self.assertRaises(EmptyQueryError):
            self.run_async(client.search(q=""))

    def test_url_carries_filters(self):
        client, transport = self.logged_in({"/s/": fixtures.SEARCH_HTML})
        paginator = self.run_async(client.search(
            q="The Stranger", exact=True, from_year=1940, to_year=1950,
            lang=[Language.ENGLISH], extensions=[Extension.EPUB, "pdf"], count=999,
        ))

        url = transport.calls[0][1]
        self.assertIn("/s/The%20Stranger?", url)
        self.assertIn("&e=1", url)
        self.assertIn("&yearFrom=1940", url)
        self.assertIn("&yearTo=1950", url)
        self.assertIn("&languages%5B%5D=english", url)
        self.assertIn("&extensions%5B%5D=EPUB", url)
        self.assertIn("&extensions%5B%5D=pdf", url)
        self.assertEqual(paginator.count, 50)
        self.assertEqual(len(paginator.result), 3)

    def test_non_list_filters_rejected(self):
        client, _ = self.logged_in({"/s/": fixtures.SEARCH_HTML})
        with self.assertRaises(ZlibConfigError):
            self.run_async(client.search(q="x", lang="english"))
        with self.assertRaises(ZlibConfigError):
            self.run_async(client.search(q="x", extensions="epub"))

    def test_non_digit_year_rejected(self):
        client, _ = self.logged_in({"/s/": fixtures.SEARCH_HTML})
        with self.assertRaises(ZlibConfigError):
            self.run_async(client.search(q="x", from_year="19xx"))

    def test_result_items_can_fetch_detail(self):
        card = fixtures.SEARCH_HTML.replace('id="111"', 'id="111" download="/dl/zzz111"')
        client, transport = self.logged_in({"/s/": card, "/book/111": fixtures.DETAIL_HTML})
        paginator = self.run_async(client.search(q="camus"))

        first = paginator.result[0]
        self.assertEqual(first["download_url"], "https://z-library.sk/dl/zzz111")

        detail = self.run_async(first.fetch())
        self.assertEqual(detail["name"], "L'Étranger")
        self.assertIn("/dl/abc123", detail["download_url"])

    def test_full_text_search_validation(self):
        client, transport = self.logged_in({"/fulltext/": fixtures.SEARCH_HTML})
        with self.assertRaises(ZlibConfigError):
            self.run_async(client.full_text_search(q="single"))
        with self.assertRaises(ZlibConfigError):
            self.run_async(client.full_text_search(q="two words"))
        with self.assertRaises(ZlibConfigError):
            self.run_async(client.full_text_search(q="one", phrase=True))

        paginator = self.run_async(client.full_text_search(q="two words", phrase=True))
        url = transport.calls[-1][1]
        self.assertIn("/fulltext/two%20words?", url)
        self.assertIn("&type=phrase", url)
        self.assertEqual(len(paginator.result), 3)


class LimitsTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def loggedIn(self, script):
        client, transport = client_for(dict(script, **{"rpc.php": LOGIN_OK}))
        self.run_async(client.login("a@b.c", "pw"))
        return client, transport

    def test_eapi_first(self):
        client, transport = self.loggedIn({"/eapi/user/profile": PROFILE_JSON})
        limits = self.run_async(client.get_limits())

        self.assertEqual(limits["source"], "eapi")
        self.assertEqual(limits["daily_amount"], 20)
        self.assertEqual(limits["daily_allowed"], 999)
        self.assertEqual(limits["daily_remaining"], 979)
        self.assertIn("/eapi/user/profile", transport.calls[-1][1])

    def test_falls_back_to_html(self):
        client, transport = self.loggedIn({
            "/eapi/user/profile": (200, "<html>not json</html>"),
            "/users/downloads": fixtures.LIMITS_HTML,
        })
        limits = self.run_async(client.get_limits())

        self.assertEqual(limits["source"], "html")
        self.assertEqual(limits["daily_allowed"], 999)
        self.assertIn("/users/downloads", transport.calls[-1][1])

    def test_eapi_missing_field_falls_back(self):
        client, transport = self.loggedIn({
            "/eapi/user/profile": json.dumps({"user": {"downloads_limit": 999}}),
            "/users/downloads": fixtures.LIMITS_HTML,
        })
        self.assertEqual(self.run_async(client.get_limits())["source"], "html")


class DetailAndHistoryTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def loggedIn(self, script):
        client, transport = client_for(dict(script, **{"rpc.php": LOGIN_OK}))
        self.run_async(client.login("a@b.c", "pw"))
        return client, transport

    def test_get_by_id(self):
        client, transport = self.loggedIn({"/book/5393918/a28f0c": fixtures.DETAIL_HTML})
        detail = self.run_async(client.get_by_id("5393918/a28f0c"))

        self.assertEqual(detail["name"], "L'Étranger")
        self.assertIn("/dl/abc123", detail["download_url"])
        self.assertIn("/book/5393918/a28f0c", transport.calls[-1][1])

    def test_get_by_id_requires_id(self):
        client, _ = self.loggedIn({})
        with self.assertRaises(NoIdError):
            self.run_async(client.get_by_id(""))

    def test_download_history_parses_rows(self):
        client, _ = self.loggedIn({"/users/downloads": fixtures.HISTORY_HTML})
        paginator = self.run_async(client.download_history(page=2))

        self.assertEqual([i["name"] for i in paginator.result], ["局外人", "鼠疫"])
        self.assertEqual(paginator.page, 2)

    def test_download_history_validates_arguments(self):
        client, _ = self.loggedIn({"/users/downloads": fixtures.HISTORY_HTML})
        with self.assertRaises(ZlibConfigError):
            self.run_async(client.download_history(page="2"))
        with self.assertRaises(ZlibConfigError):
            self.run_async(client.download_history(date_from="2026-01-01"))
        with self.assertRaises(ZlibConfigError):
            self.run_async(client.download_history(date_to=True))

    def test_download_history_accepts_dates(self):
        client, transport = self.loggedIn({"/users/downloads": fixtures.HISTORY_HTML})
        self.run_async(client.download_history(date_from=date(2026, 1, 2), date_to=date(2026, 2, 3)))
        self.assertIn("date_from=2026-01-02", transport.calls[-1][1])
        self.assertIn("date_to=2026-02-03", transport.calls[-1][1])
        self.assertIn("/users/downloads", transport.calls[-1][1])

    def test_single_date_is_treated_as_no_range(self):
        client, transport = self.loggedIn({"/users/downloads": fixtures.HISTORY_HTML})
        paginator = self.run_async(client.download_history(date_from=date(2026, 1, 2)))

        url = transport.calls[-1][1]
        self.assertIn("date_from=&date_to=", url)
        self.assertNotIn("2026-01-02", url)
        self.assertEqual(len(paginator.result), 2)

        client, transport = self.loggedIn({"/users/downloads": fixtures.HISTORY_HTML})
        self.run_async(client.download_history(date_to=date(2026, 2, 3)))
        self.assertIn("date_from=&date_to=", transport.calls[-1][1])
        self.assertNotIn("2026-02-03", transport.calls[-1][1])


class BooklistTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def loggedIn(self, script):
        client, transport = client_for(dict(script, **{"rpc.php": LOGIN_OK}))
        self.run_async(client.login("a@b.c", "pw"))
        transport.calls.clear()
        return client, transport

    def test_public_and_private_urls(self):
        client, transport = self.loggedIn({"/booklists?": fixtures.BOOKLIST_HTML})
        paginator = self.run_async(client.search_public_booklists(q="algo", order=OrderOptions.POPULAR))

        url = transport.calls[0][1]
        self.assertIn("z-library.sk/booklists?", url)
        self.assertNotIn("/booklists/my", url)
        self.assertIn("searchQuery=algo", url)
        self.assertIn("order=popular", url)
        self.assertEqual([i["name"] for i in paginator.result], ["译文经典", "另壹单"])

        client, transport = self.loggedIn({"/booklists/my": fixtures.BOOKLIST_HTML})
        self.run_async(client.search_private_booklists(q="algo"))
        self.assertIn("/booklists/my?", transport.calls[0][1])

    def test_booklist_books_reads_the_detail_page(self):
        client, transport = self.loggedIn({"/booklist/": fixtures.SEARCH_HTML})
        result = self.run_async(client.booklist_books(
            "https://z-library.sk/booklist/9001/abcdef/slug.html", page=2))

        url = transport.calls[-1][1]
        self.assertIn("/booklist/9001/abcdef/slug.html", url)
        self.assertIn("page=2", url)
        self.assertEqual(result["page"], 2)
        self.assertEqual(len(result["items"]), 3)

    def test_booklist_books_accepts_bare_reference(self):
        client, transport = self.loggedIn({"/booklist/": fixtures.SEARCH_HTML})
        self.run_async(client.booklist_books("9001/abcdef/slug.html"))
        self.assertIn("/booklist/9001/abcdef/slug.html?page=1", transport.calls[-1][1])

    def test_booklist_books_requires_reference(self):
        client, _ = self.loggedIn({})
        with self.assertRaises(NoIdError):
            self.run_async(client.booklist_books(""))

    def test_download_urls_are_reported_but_never_fetched(self):
        page = fixtures.SEARCH_HTML.replace('id="111"', 'id="111" download="/dl/secret999"')
        client, transport = self.loggedIn({
            "/booklist/": page,
            "/dl/": "<html>should never be requested</html>",
        })
        result = self.run_async(client.booklist_books("9001/abcdef/slug.html"))

        self.assertEqual(result["items"][0]["download_url"], "https://z-library.sk/dl/secret999")
        self.assertEqual(
            [url for _, url, _ in transport.calls if "/dl/" in url],
            [],
            "the client must never request a download url",
        )


class DownloadedBooksTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def loggedIn(self, script):
        client, transport = client_for(dict(script, **{"rpc.php": LOGIN_OK}))
        self.run_async(client.login("a@b.c", "pw"))
        return client, transport

    def test_follows_pagination_until_there_is_no_next(self):
        page1 = json.dumps({"success": True, "books": [{"title": "甲", "author": "作者甲"}], "pagination": {"next": 2}})
        page2 = json.dumps({"success": True, "books": [{"title": "乙", "author": "作者乙"}], "pagination": {"next": 0}})
        client, transport = self.loggedIn({
            "page=1&limit=200": page1,
            "page=2&limit=200": page2,
        })

        books = self.run_async(client.downloaded_books(limit=200, pause=0))

        self.assertEqual([b["title"] for b in books], ["甲", "乙"])
        asked = [str(call) for call in transport.calls if "downloaded" in str(call)]
        self.assertEqual(len(asked), 2)

    def test_stops_at_max_pages(self):
        endless = json.dumps({"success": True, "books": [{"title": "同一本", "author": "作者"}], "pagination": {"next": 2}})
        looping = json.dumps({"success": True, "books": [{"title": "同一本", "author": "作者"}], "pagination": {"next": 3}})
        client, _transport = self.loggedIn({"page=1&limit=200": endless, "page=2&limit=200": looping})

        books = self.run_async(client.downloaded_books(limit=200, max_pages=2, pause=0))

        self.assertEqual(len(books), 2)


class BinaryDownloadTests(unittest.TestCase):
    """A challenge page must never be persisted in place of a book file."""

    class BinaryTransport:
        name = "fake"
        used_browser = False
        waf_solved = 0
        last_status = 200

        def __init__(self):
            self.urls = []

        async def fetch(self, url, **kwargs):
            self.urls.append(url)
            return {"status": 200, "html": "", "cookies": {}, "transport": "fake"}

        async def fetch_binary(self, url, dest_path, timeout=None, on_progress=None):
            from pathlib import Path

            self.urls.append(("BIN", url))
            target = Path(dest_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"PK0304 book bytes")
            if on_progress:
                on_progress(7, 15)
                on_progress(15, 15)
            return {
                "path": str(target),
                "bytes": 15,
                "total": 15,
                "reused": False,
                "content_type": "application/epub+zip",
                "suggested_filename": "",
                "transport": "fake",
            }

        async def close(self):
            return None

    def run_async(self, coro):
        return asyncio.run(coro)

    def loggedIn(self, transport):
        client = ZlibClient(domain="z-library.sk", transport=transport)
        client.logged_in = True
        return client

    def test_download_writes_into_the_configured_directory(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            outcome = self.run_async(client.download_book("https://z-library.sk/dl/abc123"))

            self.assertEqual(transport.urls, [("BIN", "https://z-library.sk/dl/abc123")])
            self.assertTrue(outcome["path"].replace(BS, "/").endswith("abc123 (Unknown)"))
            self.assertEqual(outcome["bytes"], 15)
            self.assertFalse(outcome["reused"])

    def test_bare_token_is_expanded_and_hint_is_sanitized(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            outcome = self.run_async(
                client.download_book("abc/..evil", filename_hint="sub/dir:name.epub")
            )
            self.assertEqual(transport.urls[0][1], "https://z-library.sk/dl/abc/..evil")
            written = Path(outcome["path"])
            self.assertNotIn("/", written.name)
            self.assertNotIn(BS, written.name)
            self.assertNotIn(":", written.name)
            # 净化后的文件名必须仍落在配置的下载目录里，不能穿越路径
            self.assertEqual(written.parent.resolve(), Path(temp_dir).resolve())

    def test_reuse_path_is_taken_without_a_request(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            # 调用方按书号确认是同一本书，才复用那个文件
            earlier = Path(temp_dir, "keep (Unknown).pdf")
            earlier.write_bytes(b"PK0304 earlier")
            outcome = self.run_async(
                client.download_book("https://x/dl/keep", filename_hint="keep", reuse_path=str(earlier))
            )
            self.assertTrue(outcome["reused"])
            self.assertEqual(Path(outcome["path"]).resolve(), earlier.resolve())
            self.assertEqual(transport.urls, [])

    def test_dead_reuse_path_falls_back_to_a_fresh_download(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            outcome = self.run_async(
                client.download_book("https://x/dl/keep", filename_hint="keep",
                                     reuse_path=str(Path(temp_dir, "没了.pdf")))
            )
            self.assertFalse(outcome["reused"])
            self.assertEqual(len(transport.urls), 1)

    def test_same_name_without_reuse_path_lands_a_numbered_copy(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            # 同名但没给 reuse_path，说明是另一本书：不能被当成"已下载"吞掉
            Path(temp_dir, "keep (Unknown).pdf").write_bytes(b"someone else")
            outcome = self.run_async(client.download_book("https://x/dl/keep", filename_hint="keep"))

            self.assertFalse(outcome["reused"])
            self.assertTrue(outcome["path"].replace(BS, "/").endswith("keep (Unknown)_1"))
            self.assertEqual(len(transport.urls), 1)

    def test_file_is_named_title_space_author(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            outcome = self.run_async(
                client.download_book(
                    "https://x/dl/tok",
                    filename_hint="植物知道地球的奥秘",
                    authors=[{"author": "戴维·比尔林"}],
                )
            )

            self.assertTrue(outcome["path"].replace(BS, "/").endswith("植物知道地球的奥秘 (戴维·比尔林)"))

    def test_final_name_is_used_verbatim(self):
        # 入队已成型的名字直接用，客户端不再二次截断，作者保持完整
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        name = "Mysterious Creatures A Guide to Cryptozoology, 2 Volume Set (George M. Eberhart)"
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            outcome = self.run_async(client.download_book("https://x/dl/tok", final_name=name))

            self.assertTrue(outcome["path"].replace(BS, "/").endswith(name))

    def test_final_name_cannot_escape_the_download_directory(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            outcome = self.run_async(client.download_book("https://x/dl/tok", final_name="..\\..\\evil.epub"))

            written = Path(outcome["path"])
            self.assertNotIn("/", written.name)
            self.assertNotIn(BS, written.name)
            self.assertEqual(written.parent.resolve(), Path(temp_dir).resolve())

    def test_progress_callback_is_forwarded(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        seen = []
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            outcome = self.run_async(
                client.download_book("https://x/dl/a", filename_hint="a.epub", on_progress=lambda done, total: seen.append((done, total)))
            )
            self.assertFalse(outcome["reused"])
            self.assertEqual(seen, [(7, 15), (15, 15)])

    def test_reused_file_reports_full_progress_without_a_request(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        seen = []
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            earlier = Path(temp_dir, "keep (Unknown).epub")
            earlier.write_bytes(b"PK0304 earlier")
            outcome = self.run_async(
                client.download_book("https://x/dl/keep", filename_hint="keep", reuse_path=str(earlier),
                                     on_progress=lambda done, total: seen.append((done, total)))
            )
            self.assertTrue(outcome["reused"])
            self.assertEqual(seen, [(14, 14)])
            self.assertEqual(transport.urls, [])

    def test_second_download_of_the_same_name_is_numbered(self):
        transport = self.BinaryTransport()
        client = self.loggedIn(transport)
        with tempfile.TemporaryDirectory() as temp_dir:
            client.set_download_dir(temp_dir)
            first = self.run_async(client.download_book("https://x/dl/keep", final_name="keep.epub"))
            calls_after_first = len(transport.urls)
            # 没有 reuse_path 就当是另一本书：另存一份，不吞掉
            second = self.run_async(client.download_book("https://x/dl/keep", final_name="keep.epub"))

            self.assertFalse(first["reused"])
            self.assertFalse(second["reused"])
            self.assertEqual(len(transport.urls), calls_after_first + 1)
            self.assertEqual(Path(second["path"]).name, "keep.epub_1")

    def test_transport_without_binary_support_is_reported(self):
        client = ZlibClient(domain="z-library.sk", transport=FakeTransport({"rpc.php": LOGIN_OK}))
        client.logged_in = True
        with tempfile.TemporaryDirectory() as temp_dir:
            # 空目录，避免复用检查命中本机已有文件
            client.set_download_dir(temp_dir)
            with self.assertRaises(ZlibConfigError):
                self.run_async(client.download_book("https://x/dl/a"))

    def test_missing_download_url_raises(self):
        client = ZlibClient(domain="z-library.sk", transport=self.BinaryTransport())
        client.logged_in = True
        with self.assertRaises(NoIdError):
            self.run_async(client.download_book(""))

    def test_logged_out_client_refuses_download(self):
        client = ZlibClient(domain="z-library.sk", transport=self.BinaryTransport())
        with self.assertRaises(NoProfileError):
            self.run_async(client.download_book("https://x/dl/a"))

class HttpFailureTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def loggedIn(self, script):
        client, transport = client_for(dict(script, **{"rpc.php": LOGIN_OK}))
        self.run_async(client.login("a@b.c", "pw"))
        return client, transport

    def test_dead_endpoint_is_reported_as_failure(self):
        client, _ = self.loggedIn({"/booklist/": (404, "<html>no route</html>")})
        with self.assertRaises(ParseFailed) as ctx:
            self.run_async(client.booklist_books("106232/abcdef/x.html"))
        self.assertEqual(ctx.exception.http_status, 404)

    def test_blocked_search_page_is_reported_as_failure(self):
        client, _ = self.loggedIn({"/s/": (403, "<html>forbidden</html>")})
        with self.assertRaises(ParseFailed) as ctx:
            self.run_async(client.search(q="x"))
        self.assertEqual(ctx.exception.http_status, 403)

    def test_eapi_failure_falls_back_even_when_it_404s(self):
        client, _ = self.loggedIn({
            "/eapi/user/profile": (404, "<html>gone</html>"),
            "/users/downloads": fixtures.LIMITS_HTML,
        })
        limits = self.run_async(client.get_limits())
        self.assertEqual(limits["source"], "html")
        self.assertEqual(limits["daily_allowed"], 999)


class NoSideEffectTests(unittest.TestCase):
    def test_full_flow_writes_nothing_to_working_directory(self):
        original = os.getcwd()
        scratch = tempfile.mkdtemp()
        try:
            os.chdir(scratch)
            client, transport = client_for({
                "rpc.php": LOGIN_OK,
                "/s/": fixtures.SEARCH_HTML.replace('id="111"', 'id="111" download="/dl/x1"'),
                "/book/111": fixtures.DETAIL_HTML,
                "/eapi/user/profile": PROFILE_JSON,
            })
            profile = asyncio.run(client.login("a@b.c", "pw"))
            paginator = asyncio.run(client.search(q="camus"))
            detail = asyncio.run(paginator.result[0].fetch())
            limits = asyncio.run(client.get_limits())

            self.assertTrue(profile["logged_in"])
            self.assertEqual(len(paginator.result), 3)
            self.assertEqual(detail["name"], "L'Étranger")
            self.assertEqual(limits["source"], "eapi")
            self.assertEqual(os.listdir(scratch), [])
            asyncio.run(client.close())
        finally:
            os.chdir(original)


class SessionFileTests(unittest.IsolatedAsyncioTestCase):
    PROFILE = json.dumps({"success": 1, "user": {"id": 15607485, "downloads_today": 9, "downloads_limit": 999}})

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.path = Path(self._temp.name) / "zlib_session.json"
        self.default_path = zlibrary_async.SESSION_FILE
        self.addCleanup(setattr, zlibrary_async, "SESSION_FILE", self.default_path)
        zlibrary_async.SESSION_FILE = self.path

    def store(self, pairs=None):
        self.path.write_text(json.dumps(pairs if pairs is not None else {"remix_userid": "4242", "remix_userkey": "rk"}), encoding="utf-8")

    def client(self, script):
        transport = FakeTransport(script)
        return ZlibClient(domain="z-library.sk", transport=transport), transport

    async def test_login_writes_the_identity_to_disk(self):
        client, _transport = self.client({"/rpc.php": json.dumps({"response": {}})})

        await client.login("someone@example.com", "secret")

        self.assertEqual(
            json.loads(self.path.read_text(encoding="utf-8")),
            {"remix_userid": "4242", "remix_userkey": "rk"},
        )

    async def test_restore_reuses_the_stored_identity_without_logging_in(self):
        self.store()
        client, transport = self.client({"/eapi/user/profile": self.PROFILE})

        self.assertTrue(await client.restore_session())
        self.assertTrue(client.logged_in)
        self.assertEqual(client.profile["transport"], "session")
        self.assertEqual(client.profile["remix_userid"], "4242")
        self.assertEqual(transport.adopted, {"remix_userid": "4242", "remix_userkey": "rk"})
        self.assertEqual(transport.adopted_host, "z-library.sk")
        self.assertEqual([call for call in transport.calls if call[0] == "POST"], [])

    async def test_rejected_identity_clears_the_file(self):
        self.store()
        client, transport = self.client({"/eapi/user/profile": (401, '{"success":0}')})

        self.assertFalse(await client.restore_session())
        self.assertFalse(client.logged_in)
        self.assertFalse(self.path.exists())
        self.assertEqual(len(transport.calls), 1)

    async def test_unreachable_site_keeps_the_file(self):
        self.store()
        client, transport = self.client({"/eapi/user/profile": (513, "<html>Verifying your browser</html>")})

        self.assertFalse(await client.restore_session())
        self.assertFalse(client.logged_in)
        self.assertTrue(self.path.exists())

    async def test_half_credentials_are_not_used_at_all(self):
        self.store({"remix_userid": "4242"})
        client, transport = self.client({"/eapi/user/profile": self.PROFILE})

        self.assertFalse(await client.restore_session())
        self.assertEqual(transport.calls, [])
        self.assertEqual(transport.adopted, {})

    async def test_missing_file_needs_no_request(self):
        client, transport = self.client({"/eapi/user/profile": self.PROFILE})

        self.assertFalse(await client.restore_session())
        self.assertEqual(transport.calls, [])

    async def test_already_logged_in_skips_the_probe(self):
        client, transport = self.client({})
        client.logged_in = True

        self.assertTrue(await client.restore_session())
        self.assertEqual(transport.calls, [])

    async def test_logout_removes_the_file(self):
        client, _transport = self.client({"/rpc.php": json.dumps({"response": {}})})
        await client.login("someone@example.com", "secret")
        self.assertTrue(self.path.exists())

        await client.logout()

        self.assertFalse(self.path.exists())
        self.assertFalse(client.logged_in)

    async def test_env_identity_is_used_when_the_file_is_gone(self):
        original = zlibrary_async.load_zlibrary_env
        zlibrary_async.load_zlibrary_env = lambda *args, **kwargs: {
            "remix_userid": "4242", "remix_userkey": "rk", "proxies": [], "domain": "", "download_dir": ""
        }
        self.addCleanup(setattr, zlibrary_async, "load_zlibrary_env", original)
        client, transport = self.client({"/eapi/user/profile": self.PROFILE})

        self.assertTrue(await client.restore_session())
        self.assertEqual(transport.adopted, {"remix_userid": "4242", "remix_userkey": "rk"})
        # 从 .env 恢复成功后补一份会话文件，下次不必再读配置
        self.assertTrue(self.path.is_file())

    async def test_the_file_wins_over_the_env_pair(self):
        self.store({"remix_userid": "文件里的", "remix_userkey": "file-key"})
        original = zlibrary_async.load_zlibrary_env
        zlibrary_async.load_zlibrary_env = lambda *args, **kwargs: {
            "remix_userid": "env-id", "remix_userkey": "env-key", "proxies": [], "domain": "", "download_dir": ""
        }
        self.addCleanup(setattr, zlibrary_async, "load_zlibrary_env", original)
        client, transport = self.client({"/eapi/user/profile": self.PROFILE})

        self.assertTrue(await client.restore_session())
        self.assertEqual(transport.adopted["remix_userid"], "文件里的")

    async def test_maybe_restore_waits_out_the_retry_window(self):
        self.store()
        client, transport = self.client({"/eapi/user/profile": (513, "<html>Verifying</html>")})
        loop = asyncio.get_running_loop()

        self.assertFalse(await client.maybe_restore())
        self.assertEqual(len(transport.calls), 1)
        # 冷却期内再问不会重复打站点
        self.assertFalse(await client.maybe_restore())
        self.assertEqual(len(transport.calls), 1)

        client._restore_at = loop.time() - zlibrary_async.SESSION_RETRY_SECONDS - 1
        self.assertFalse(await client.maybe_restore())
        self.assertEqual(len(transport.calls), 2)

    async def test_close_keeps_the_file_for_the_next_start(self):
        client, _transport = self.client({"/rpc.php": json.dumps({"response": {}})})
        await client.login("someone@example.com", "secret")

        await client.close()

        self.assertTrue(self.path.exists())


if __name__ == "__main__":
    unittest.main()
