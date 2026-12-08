import asyncio
import hashlib
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import zlibrary_download_manager as manager
import zlibrary_download_store as store
from zlibrary_async_const import ZlibConfigError, book_filename, free_stem, strip_forbidden


class FakeClient:
    def __init__(self, root, results=None, limits=None, details=None, downloaded=None):
        self.mirror = "https://z-library.sk"
        self.download_dir = Path(root)
        self.results = results or {}
        self.limits = limits if limits is not None else {"daily_remaining": 10}
        self.details = details or {}
        self.downloaded = downloaded if downloaded is not None else []
        self.calls = []
        self.inflight = 0
        self.peak = 0
        self.limit_calls = 0
        self.meta_calls = 0
        self.meta_peak = 0
        self.downloaded_calls = 0

    async def downloaded_books(self, *, limit=200, max_pages=60, pause=0.0):
        self.downloaded_calls += 1
        return list(self.downloaded)

    async def get_limits(self):
        self.limit_calls += 1
        return dict(self.limits)

    async def get_by_id(self, book_id: str = "") -> dict:
        self.meta_calls += 1
        self.inflight += 1
        self.meta_peak = max(self.meta_peak, self.inflight)
        try:
            await asyncio.sleep(0.01)
            entry = self.details.get(book_id)
            if entry == "boom":
                raise RuntimeError("下载失败 HTTP 513")
            if entry is None:
                raise RuntimeError("没有该书籍")
            return dict(entry)
        finally:
            self.inflight -= 1

    @staticmethod
    def _stem(directory, filename_hint, authors, final_name, reuse_path):
        """与真实客户端一致：同书号才复用，同名但是别的书就另存 _1。"""
        if reuse_path:
            return Path(reuse_path)
        if final_name:
            stem = strip_forbidden(final_name)
        elif filename_hint:
            stem = book_filename(filename_hint, authors)
        else:
            stem = "book.epub"
        return Path(directory) / free_stem(Path(directory), stem)

    async def download_book(self, link, dest_dir=None, filename_hint="", authors=None,
                            final_name="", reuse_path="", on_progress=None):
        target = self._stem(dest_dir, filename_hint, authors, final_name, reuse_path)
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        try:
            await asyncio.sleep(0.01)
            if reuse_path and Path(reuse_path).is_file():
                # 与真实客户端一致：只有同书号才复用，复用不写盘也不下载
                size = Path(reuse_path).stat().st_size
                if on_progress:
                    on_progress(size, size)
                return {"path": str(reuse_path), "bytes": size, "total": size, "reused": True}
            behaviour = self.results.get(link, "ok")
            if behaviour == "boom":
                raise RuntimeError("站点返回 503")
            if behaviour == "reused":
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"earlier")
                if on_progress:
                    on_progress(7, 7)
                return {"path": str(target), "bytes": 7, "total": 7, "reused": True}
            target.parent.mkdir(parents=True, exist_ok=True)
            if on_progress:
                on_progress(3, 12)
                on_progress(12, 12)
            target.write_bytes(b"0123456789ab")
            return {"path": str(target), "bytes": 12, "total": 12, "reused": False}
        finally:
            self.inflight -= 1


def build_manager(root, client, limit=5):
    return manager.DownloadManager(
        lambda domain: _resolved(client), db_path=Path(root) / "downloads.sqlite3", limit=limit
    )


async def _resolved(client):
    return client


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.db = Path(self._temp.name) / "downloads.sqlite3"

    def tearDown(self):
        self._temp.cleanup()

    def test_insert_update_and_fetch_roundtrip(self):
        record_id = store.insert_download(self.db, name="局外人", link="https://x/dl/a", status="queued", created_at="2026-12-06T10:00:00")

        store.update_download(self.db, record_id, status="done", path="/dl/局外人.epub", bytes_done=12, bytes_total=12, finished_at="2026-12-06T10:01:00")
        rows = store.fetch_downloads(self.db)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], record_id)
        self.assertEqual(rows[0]["status"], "done")
        self.assertEqual(rows[0]["path"], "/dl/局外人.epub")
        self.assertEqual(rows[0]["bytes_done"], 12)

    def test_unknown_columns_are_ignored(self):
        record_id = store.insert_download(self.db, name="a")
        store.update_download(self.db, record_id, status="done", evil_column="x")
        self.assertEqual(store.fetch_downloads(self.db)[0]["status"], "done")

    def test_numeric_columns_default_to_zero(self):
        store.insert_download(self.db, name="a", status="failed", error="未登录")

        row = store.fetch_downloads(self.db)[0]

        self.assertEqual(row["bytes_done"], 0)
        self.assertEqual(row["bytes_total"], 0)
        self.assertEqual(row["error"], "未登录")

    def test_fetch_is_oldest_first(self):
        first = store.insert_download(self.db, name="first")
        second = store.insert_download(self.db, name="second")

        rows = store.fetch_downloads(self.db)

        self.assertEqual([row["id"] for row in rows], [first, second])

    def test_clear_keeps_running_records(self):
        running = store.insert_download(self.db, name="running", status="downloading")
        finished = store.insert_download(self.db, name="finished", status="done")

        removed = store.clear_finished_downloads(self.db)
        rows = store.fetch_downloads(self.db)

        self.assertEqual(removed, 1)
        self.assertEqual([row["id"] for row in rows], [running])
        self.assertEqual(rows[0]["status"], "downloading")

    def test_clear_completed_spares_failures_and_running(self):
        running = store.insert_download(self.db, name="running", status="downloading")
        failed = store.insert_download(self.db, name="failed", status="failed")
        done = store.insert_download(self.db, name="done", status="done")
        reused = store.insert_download(self.db, name="reused", status="reused")

        removed = store.clear_completed_downloads(self.db)
        rows = store.fetch_downloads(self.db)

        self.assertEqual(removed, 2)
        self.assertEqual([row["id"] for row in rows], [running, failed])
        self.assertNotIn(done, [row["id"] for row in rows])
        self.assertNotIn(reused, [row["id"] for row in rows])

    def test_old_databases_gain_the_new_columns(self):
        legacy = (
            "CREATE TABLE downloads (id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " name TEXT NOT NULL DEFAULT '', link TEXT NOT NULL DEFAULT '',"
            " path TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL DEFAULT '',"
            " status TEXT NOT NULL DEFAULT 'queued', bytes_done INTEGER NOT NULL DEFAULT 0,"
            " bytes_total INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',"
            " created_at TEXT NOT NULL DEFAULT '', finished_at TEXT NOT NULL DEFAULT '')"
        )
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute(legacy)
            conn.execute("INSERT INTO downloads (name) VALUES ('旧记录')")
            conn.commit()

        store.insert_download(self.db, name="新记录", book_url="https://x/book/T1/y.html")
        rows = store.fetch_downloads(self.db)

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["name"], "旧记录")
        self.assertEqual(rows[0]["book_url"], "")
        self.assertEqual(rows[0]["name_fixed"], "")
        self.assertEqual(rows[1]["book_url"], "https://x/book/T1/y.html")

    def test_count_active(self):
        store.insert_download(self.db, name="a", status="queued")
        store.insert_download(self.db, name="b", status="downloading")
        store.insert_download(self.db, name="c", status="failed")

        self.assertEqual(store.count_active_downloads(self.db), 2)


class TargetTests(unittest.TestCase):
    class Client:
        mirror = "https://z-library.sk"

    def setUp(self):
        self.client = self.Client()

    def test_bare_token_is_expanded_on_the_current_mirror(self):
        self.assertEqual(
            manager.resolve_download_target(self.client, "abc123"),
            "https://z-library.sk/dl/abc123",
        )
        self.assertEqual(
            manager.resolve_download_target(self.client, "/dl/abc123"),
            "https://z-library.sk/dl/abc123",
        )

    def test_absolute_url_must_be_a_whitelisted_dl_entry(self):
        self.assertEqual(
            manager.resolve_download_target(self.client, "https://z-lib.sk/dl/abc"),
            "https://z-lib.sk/dl/abc",
        )
        for link in ("https://evil.example/dl/abc", "https://z-library.sk/book/abc/x.html"):
            with self.assertRaises(ZlibConfigError):
                manager.resolve_download_target(self.client, link)

    def test_token_cannot_carry_path_separators(self):
        for link in ("a/b", "a\\b", ".."):
            with self.assertRaises(ZlibConfigError):
                manager.resolve_download_target(self.client, link)

    def test_empty_link_raises(self):
        with self.assertRaises(ZlibConfigError):
            manager.resolve_download_target(self.client, "")


class ProgressTests(unittest.TestCase):
    def test_progress_reports_the_recent_byte_rate(self):
        state = {"done": 0, "total": 0, "rate": 0.0, "mark_at": time.monotonic() - 1.0, "mark_done": 0}

        manager.DownloadManager._progress(state, 4000, 10000)

        self.assertEqual(state["done"], 4000)
        self.assertEqual(state["total"], 10000)
        self.assertGreater(state["rate"], 3000)
        self.assertEqual(state["mark_done"], 4000)

    def test_progress_inside_the_window_keeps_the_previous_rate(self):
        state = {"done": 0, "total": 0, "rate": 123.0, "mark_at": time.monotonic(), "mark_done": 0}

        manager.DownloadManager._progress(state, 500, 0)

        self.assertEqual(state["done"], 500)
        self.assertEqual(state["rate"], 123.0)
        self.assertEqual(state["mark_done"], 0)


class ManagerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.target_dir = self.root / "books"
        self.target_dir.mkdir()

    def tearDown(self):
        self._temp.cleanup()

    async def test_enqueue_runs_every_item_and_records_paths(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)

        ids = await tool.enqueue([
            {"link": "https://z-library.sk/dl/a", "filename_hint": "a.epub"},
            {"link": "https://z-library.sk/dl/b", "filename_hint": "b.epub"},
            {"link": "abc", "filename_hint": "c.epub"},
        ])
        await tool.wait_all()
        snapshot = await tool.snapshot()

        self.assertEqual(len(ids), 3)
        self.assertEqual(snapshot["running"], 0)
        rows = {row["link"]: row for row in snapshot["records"]}
        self.assertEqual(rows["https://z-library.sk/dl/a"]["status"], "done")
        self.assertEqual(rows["https://z-library.sk/dl/a"]["bytes_done"], 12)
        self.assertTrue(rows["https://z-library.sk/dl/a"]["path"].endswith("a.epub (Unknown)"))
        self.assertEqual(rows["abc"]["link"], "abc")
        # 提示名没有作者信息，按规则补 (Unknown) 占位
        self.assertEqual(
            sorted(p.name for p in self.target_dir.iterdir()),
            ["a.epub (Unknown)", "b.epub (Unknown)", "c.epub (Unknown)"],
        )

    async def test_enqueue_remembers_id_title_and_every_author(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([
            {
                "link": "https://z-library.sk/dl/a",
                "filename_hint": "植物知道地球的奥秘",
                "title": "植物知道地球的奥秘（讲述植物进化故事的经典博物学著作）",
                "authors": [{"author": "戴维·比尔林"}, {"author": "第二作者"}],
                "book_id": 4968829,
                "book_ref": "https://z-library.sk/book/TOK9/x.html",
            },
            {"link": "https://z-library.sk/dl/b"},
        ])
        await tool.wait_all()
        rows = {row["link"]: row for row in store.fetch_downloads(tool.db_path)}

        kept = rows["https://z-library.sk/dl/a"]
        self.assertEqual(kept["book_id"], "4968829")
        self.assertEqual(kept["title"], "植物知道地球的奥秘（讲述植物进化故事的经典博物学著作）")
        self.assertEqual(json.loads(kept["authors"]), ["戴维·比尔林", "第二作者"])
        # 命名仍按第一位作者，留存字段不参与截断
        self.assertEqual(kept["name"], "植物知道地球的奥秘 (戴维·比尔林)")
        bare = rows["https://z-library.sk/dl/b"]
        self.assertEqual((bare["book_id"], bare["title"], bare["authors"]), ("", "", "[]"))

    async def test_different_books_sharing_a_name_both_get_downloaded(self):
        # 站点上不同书号可能有同一本书名的不同副本；按文件名判"已下过"会把后一本静默吞掉
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/1", "filename_hint": "活着", "authors": ["余华"], "book_id": "16746468"},
            {"link": "https://z-library.sk/dl/2", "filename_hint": "活着", "authors": ["余华"], "book_id": "16231524"},
        ])
        await tool.wait_all()
        rows = {row["link"]: row for row in store.fetch_downloads(tool.db_path)}

        self.assertEqual({row["status"] for row in rows.values()}, {"done"})
        self.assertTrue((self.target_dir / "活着 (余华)").exists())
        self.assertTrue((self.target_dir / "活着 (余华)_1").exists())
        self.assertNotEqual(rows["https://z-library.sk/dl/1"]["path"], rows["https://z-library.sk/dl/2"]["path"])

    async def test_the_same_book_id_reuses_the_file_on_disk(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/1", "filename_hint": "活着", "authors": ["余华"], "book_id": "16746468"}
        ])
        await tool.wait_all()
        first = store.fetch_downloads(tool.db_path)[0]
        (self.target_dir / "活着 (余华)").write_bytes(b"first")

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/2", "filename_hint": "活着", "authors": ["余华"], "book_id": "16746468"}
        ])
        await tool.wait_all()
        rows = {row["link"]: row for row in store.fetch_downloads(tool.db_path)}
        second = rows["https://z-library.sk/dl/2"]

        self.assertEqual(second["status"], "reused")
        self.assertEqual(Path(second["path"]).name, "活着 (余华)")
        self.assertEqual(len(list(self.target_dir.glob("活着 (余华)*"))), 1)
        # 复用没有重写文件，内容还是第一次那份
        self.assertEqual((self.target_dir / "活着 (余华)").read_bytes(), b"first")
        self.assertEqual(first["status"], "done")

    async def test_long_title_still_lands_with_the_author_intact(self):
        # 踩过的坑：入队名字是对的，落盘时被二次截断成 “… (Ge… (Unknown)”
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)
        title = "Mysterious Creatures A Guide to Cryptozoology, 2 Volume Set"

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/a", "filename_hint": title,
             "authors": ["George M. Eberhart"], "title": title}
        ])
        await tool.wait_all()
        row = store.fetch_downloads(tool.db_path)[0]
        wanted = "Mysterious Creatures A Guide to Cryptozoology, 2 Volume Set (George M. Eberhart)"

        self.assertEqual(row["name"], wanted)
        self.assertTrue((self.target_dir / wanted).exists())
        self.assertEqual(Path(row["path"]).name, wanted)

    async def test_retry_uses_the_finished_name_from_the_record(self):
        client = FakeClient(self.target_dir, results={"https://z-library.sk/dl/a": "boom"})
        tool = build_manager(self.root, client, limit=2)
        title = "Creatures Thirty Years of Monsters"

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/a", "filename_hint": title,
             "authors": ["John Langan & Paul Tremblay (ed)"], "title": title}
        ])
        await tool.wait_all()
        client.results.pop("https://z-library.sk/dl/a")

        await tool.retry_failed()
        await tool.wait_all()
        row = store.fetch_downloads(tool.db_path)[0]
        wanted = "Creatures Thirty Years of Monsters (John Langan & Paul Tremblay (ed))"

        self.assertEqual(row["status"], "done")
        self.assertEqual(row["name"], wanted)
        self.assertTrue((self.target_dir / wanted).exists())

    async def test_concurrency_gate_is_respected(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([{"link": "https://z-library.sk/dl/%d" % n, "filename_hint": "n%d.epub" % n} for n in range(6)])
        await tool.wait_all()

        self.assertEqual(client.peak, 2)
        self.assertEqual(len(store.fetch_downloads(tool.db_path)), 6)

    async def test_limit_change_applies_to_new_tasks(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=1)
        self.assertEqual(tool.set_limit(3), 3)
        self.assertEqual(tool.limit, 3)

        await tool.enqueue([{"link": "https://z-library.sk/dl/%d" % n, "filename_hint": "n%d.epub" % n} for n in range(3)])
        await tool.wait_all()

        self.assertEqual(client.peak, 3)

    async def test_limit_is_clamped(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=999)
        self.assertEqual(tool.limit, 10)
        self.assertEqual(tool.set_limit(0), 1)
        self.assertEqual(tool.set_limit("nope"), 5)

    async def test_failure_is_recorded_without_killing_the_queue(self):
        client = FakeClient(self.target_dir, results={"https://z-library.sk/dl/bad": "boom"})
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/bad", "filename_hint": "bad.epub"},
            {"link": "https://z-library.sk/dl/good", "filename_hint": "good.epub"},
        ])
        await tool.wait_all()
        rows = {row["link"]: row for row in store.fetch_downloads(tool.db_path)}

        self.assertEqual(rows["https://z-library.sk/dl/bad"]["status"], "failed")
        self.assertIn("503", rows["https://z-library.sk/dl/bad"]["error"])
        self.assertEqual(rows["https://z-library.sk/dl/good"]["status"], "done")
        self.assertFalse((self.target_dir / "bad.epub").exists())

    async def test_exhausted_quota_fails_the_task(self):
        client = FakeClient(self.target_dir, limits={"daily_remaining": 0})
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([{"link": "https://z-library.sk/dl/a", "filename_hint": "a.epub"}])
        await tool.wait_all()
        rows = store.fetch_downloads(tool.db_path)

        self.assertEqual(rows[0]["status"], "failed")
        self.assertIn("配额", rows[0]["error"])
        self.assertEqual(list(self.target_dir.iterdir()), [])

    async def test_large_batch_checks_the_quota_once_per_window(self):
        client = FakeClient(self.target_dir, limits={"daily_remaining": 500})
        tool = build_manager(self.root, client, limit=4)

        await tool.enqueue([{"link": "https://z-library.sk/dl/%d" % n, "filename_hint": "n%d.epub" % n} for n in range(12)])
        await tool.wait_all()
        rows = store.fetch_downloads(tool.db_path)

        self.assertEqual(client.limit_calls, 1)
        self.assertEqual(len(rows), 12)
        self.assertEqual([row for row in rows if row["status"] != "done"], [])

    async def test_cached_counter_stops_the_queue_when_the_quota_runs_out(self):
        client = FakeClient(self.target_dir, limits={"daily_remaining": 2})
        tool = build_manager(self.root, client, limit=1)

        await tool.enqueue([{"link": "https://z-library.sk/dl/%d" % n, "filename_hint": "n%d.epub" % n} for n in range(4)])
        await tool.wait_all()
        rows = store.fetch_downloads(tool.db_path)

        self.assertEqual(client.limit_calls, 1)
        self.assertEqual([row["status"] for row in rows], ["done", "done", "failed", "failed"])
        self.assertIn("配额", rows[2]["error"])
        self.assertEqual(len(list(self.target_dir.iterdir())), 2)

    async def test_reused_file_does_not_spend_the_quota(self):
        client = FakeClient(self.target_dir, results={"https://z-library.sk/dl/a": "reused"}, limits={"daily_remaining": 1})
        tool = build_manager(self.root, client, limit=1)

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/a", "filename_hint": "a.epub"},
            {"link": "https://z-library.sk/dl/b", "filename_hint": "b.epub"},
        ])
        await tool.wait_all()
        rows = store.fetch_downloads(tool.db_path)

        self.assertEqual(rows[0]["status"], "reused")
        self.assertEqual(rows[1]["status"], "done")
        self.assertEqual(client.limit_calls, 1)

    async def test_reused_download_is_marked_reused(self):
        client = FakeClient(self.target_dir, results={"https://z-library.sk/dl/a": "reused"})
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([{"link": "https://z-library.sk/dl/a", "filename_hint": "a.epub"}])
        await tool.wait_all()
        rows = store.fetch_downloads(tool.db_path)

        self.assertEqual(rows[0]["status"], "reused")
        self.assertEqual(rows[0]["bytes_done"], 7)

    async def test_retry_failed_reruns_and_resets_the_row(self):
        client = FakeClient(self.target_dir, results={"https://z-library.sk/dl/bad": "boom"})
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/bad", "filename_hint": "bad.epub"},
            {"link": "https://z-library.sk/dl/good", "filename_hint": "good.epub"},
        ])
        await tool.wait_all()
        rows = {row["link"]: row for row in store.fetch_downloads(tool.db_path)}
        self.assertEqual(rows["https://z-library.sk/dl/bad"]["status"], "failed")

        leftover = self.target_dir / "bad.epub (Unknown).part"
        leftover.write_bytes(b"half written")
        client.results.pop("https://z-library.sk/dl/bad")

        result = await tool.retry_failed()
        await tool.wait_all()
        rows = {row["link"]: row for row in store.fetch_downloads(tool.db_path)}

        self.assertEqual(result["retried"], 1)
        self.assertEqual(result["ids"], [rows["https://z-library.sk/dl/bad"]["id"]])
        self.assertEqual(rows["https://z-library.sk/dl/bad"]["status"], "done")
        self.assertEqual(rows["https://z-library.sk/dl/bad"]["error"], "")
        self.assertEqual(rows["https://z-library.sk/dl/bad"]["bytes_done"], 12)
        self.assertTrue(rows["https://z-library.sk/dl/bad"]["path"].endswith("bad.epub (Unknown)"))
        self.assertFalse(leftover.exists())
        self.assertEqual(rows["https://z-library.sk/dl/good"]["status"], "done")

    async def test_retry_without_failures_changes_nothing(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)
        await tool.enqueue([{"link": "https://z-library.sk/dl/a", "filename_hint": "a.epub"}])
        await tool.wait_all()
        before = store.fetch_downloads(tool.db_path)

        result = await tool.retry_failed()
        await tool.wait_all()
        after = store.fetch_downloads(tool.db_path)

        self.assertEqual(result, {"retried": 0, "ids": []})
        self.assertEqual(before, after)

    async def test_snapshot_reports_live_progress(self):
        class SlowClient(FakeClient):
            async def download_book(self, link, dest_dir=None, filename_hint="", authors=None,
                                    final_name="", reuse_path="", on_progress=None):
                self.inflight += 1
                self.peak = max(self.peak, self.inflight)
                on_progress(5, 20)
                self.progressed = True
                await asyncio.sleep(0.2)
                on_progress(20, 20)
                target = self._stem(dest_dir, filename_hint, authors, final_name, reuse_path)
                target.write_bytes(b"x" * 20)
                self.inflight -= 1
                return {"path": str(target), "bytes": 20, "total": 20, "reused": False}

        client = SlowClient(self.target_dir)
        tool = build_manager(self.root, client, limit=1)

        await tool.enqueue([{"link": "https://z-library.sk/dl/a", "filename_hint": "slow.epub"}])
        while not getattr(client, "progressed", False):
            await asyncio.sleep(0.01)
        snapshot = await tool.snapshot()

        self.assertEqual(snapshot["running"], 1)
        self.assertEqual(snapshot["records"][0]["status"], "downloading")
        self.assertEqual(snapshot["records"][0]["bytes_done"], 5)
        self.assertEqual(snapshot["records"][0]["bytes_total"], 20)
        self.assertIn("bytes_per_second", snapshot["records"][0])
        await tool.wait_all()

    async def test_clear_removes_finished_records_only(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)
        await tool.enqueue([{"link": "https://z-library.sk/dl/a", "filename_hint": "a.epub"}])
        await tool.wait_all()

        result = await tool.clear_finished()

        self.assertEqual(result["removed"], 1)
        self.assertEqual(store.fetch_downloads(tool.db_path), [])
        self.assertTrue((self.target_dir / "a.epub (Unknown)").exists())

    async def test_clear_completed_scope_spares_failures(self):
        client = FakeClient(self.target_dir, results={"https://z-library.sk/dl/bad": "boom"})
        tool = build_manager(self.root, client, limit=2)
        await tool.enqueue([
            {"link": "https://z-library.sk/dl/a", "filename_hint": "a.epub"},
            {"link": "https://z-library.sk/dl/bad", "filename_hint": "bad.epub"},
        ])
        await tool.wait_all()

        result = await tool.clear_finished(scope="completed")
        rows = store.fetch_downloads(tool.db_path)

        self.assertEqual(result["removed"], 1)
        self.assertEqual([row["status"] for row in rows], ["failed"])
        self.assertEqual(result["running"], 0)

    async def test_empty_items_are_rejected(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)

        with self.assertRaises(ZlibConfigError):
            await tool.enqueue([])
        with self.assertRaises(ZlibConfigError):
            await tool.enqueue("https://z-library.sk/dl/a")
        with self.assertRaises(ZlibConfigError):
            await tool.enqueue([{"link": ""}])
        self.assertEqual(store.fetch_downloads(tool.db_path), [])

    async def test_snapshot_works_without_a_client(self):
        tool = manager.DownloadManager(_failing_resolver, db_path=self.root / "downloads.sqlite3", limit=2)

        snapshot = await tool.snapshot()

        self.assertEqual(snapshot["records"], [])
        self.assertEqual(snapshot["download_dir"], "")
        self.assertEqual(snapshot["running"], 0)


async def _failing_resolver(domain):
    raise RuntimeError("未登录")


class HangingClient(FakeClient):
    """下载卡在传输中，直到测试放行或取消。"""

    def __init__(self, root):
        super().__init__(root)
        self.gate = asyncio.Event()
        self.cancelled = []

    async def download_book(self, link, dest_dir=None, filename_hint="", authors=None,
                            final_name="", reuse_path="", on_progress=None):
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        try:
            if on_progress:
                on_progress(1000, 4000)
            await self.gate.wait()
            target = self._stem(dest_dir, filename_hint, authors, final_name, reuse_path)
            target.write_bytes(b"x" * 4000)
            return {"path": str(target), "bytes": 4000, "total": 4000, "reused": False}
        except asyncio.CancelledError:
            self.cancelled.append(link)
            raise
        finally:
            self.inflight -= 1


class StopRetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.target_dir = self.root / "books"
        self.target_dir.mkdir()

    def tearDown(self):
        self._temp.cleanup()

    async def wait_for_inflight(self, client, count):
        deadline = time.monotonic() + 5
        while client.inflight < count and time.monotonic() < deadline:
            await asyncio.sleep(0.01)

    async def test_stop_all_cancels_running_and_queued_without_progress(self):
        client = HangingClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/1", "filename_hint": "n1.epub"},
            {"link": "https://z-library.sk/dl/2", "filename_hint": "n2.epub"},
            {"link": "https://z-library.sk/dl/3", "filename_hint": "n3.epub"},
        ])
        await self.wait_for_inflight(client, 2)

        result = await tool.stop()
        rows = store.fetch_downloads(tool.db_path)

        self.assertEqual(result["stopped"], 3)
        self.assertEqual(len(client.cancelled), 2)
        self.assertEqual({row["status"] for row in rows}, {"failed"})
        self.assertEqual({row["bytes_done"] for row in rows}, {0})
        self.assertEqual({row["bytes_total"] for row in rows}, {0})
        self.assertEqual({row["error"] for row in rows}, {"已停止下载（不保留进度）"})
        self.assertEqual((await tool.snapshot())["running"], 0)
        # 半途而废的字节既不留正式文件也不留 .part
        self.assertEqual(list(self.target_dir.iterdir()), [])

    async def test_stop_one_leaves_the_other_tasks_running(self):
        client = HangingClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)

        ids = await tool.enqueue([
            {"link": "https://z-library.sk/dl/1", "filename_hint": "n1.epub"},
            {"link": "https://z-library.sk/dl/2", "filename_hint": "n2.epub"},
        ])
        await self.wait_for_inflight(client, 2)

        result = await tool.stop(ids[0])
        rows = {row["id"]: row for row in store.fetch_downloads(tool.db_path)}

        self.assertEqual(result, {"stopped": 1, "ids": [ids[0]]})
        self.assertEqual(rows[ids[0]]["status"], "failed")
        self.assertEqual(rows[ids[1]]["status"], "downloading")
        self.assertEqual(client.inflight, 1)

        await tool.stop()

    async def test_stop_rejects_an_id_that_is_not_in_the_queue(self):
        client = HangingClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)

        with self.assertRaises(ZlibConfigError):
            await tool.stop(4242)

    async def test_retry_record_reruns_only_the_given_failure(self):
        client = FakeClient(self.target_dir, results={"https://z-library.sk/dl/bad": "boom"})
        tool = build_manager(self.root, client, limit=2)

        await tool.enqueue([
            {"link": "https://z-library.sk/dl/bad", "filename_hint": "bad.epub"},
            {"link": "https://z-library.sk/dl/good", "filename_hint": "good.epub"},
        ])
        await tool.wait_all()
        bad_id = next(row["id"] for row in store.fetch_downloads(tool.db_path) if row["status"] == "failed")
        client.results.pop("https://z-library.sk/dl/bad")

        result = await tool.retry_record(bad_id)
        await tool.wait_all()
        rows = {row["id"]: row for row in store.fetch_downloads(tool.db_path)}

        self.assertEqual(result, {"retried": 1, "ids": [bad_id]})
        self.assertEqual(rows[bad_id]["status"], "done")
        self.assertEqual(rows[bad_id]["error"], "")
        self.assertEqual([row["status"] for row in rows.values()].count("done"), 2)

    async def test_retry_record_refuses_finished_rows_and_unknown_ids(self):
        client = FakeClient(self.target_dir)
        tool = build_manager(self.root, client, limit=2)
        await tool.enqueue([{"link": "https://z-library.sk/dl/a", "filename_hint": "a.epub"}])
        await tool.wait_all()
        done_id = store.fetch_downloads(tool.db_path)[0]["id"]

        with self.assertRaises(ZlibConfigError):
            await tool.retry_record(done_id)
        with self.assertRaises(ZlibConfigError):
            await tool.retry_record(99999)


class FixNamesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.books = self.root / "books"
        self.books.mkdir()
        self.client = FakeClient(self.books)
        self.tool = build_manager(self.root, self.client, limit=2)

    def seed(self, filename, name=None, book_url="", status="done"):
        """按磁盘文件和记录名造一条记录；不传 name 时记录名取文件 stem。"""
        path = self.books / filename
        path.write_bytes(b"body")
        record_id = store.insert_download(
            self.tool.db_path,
            name=name if name is not None else Path(filename).stem,
            link="https://z-library.sk/dl/x",
            path=str(path).replace("\\", "/"),
            status=status,
            book_url=book_url,
        )
        return record_id, path

    def entry(self, title, author, **extra):
        return {"title": title, "author": author, **extra}

    def test_title_key_ignores_replaced_separators(self):
        self.assertEqual(manager.title_key("Bats: An Illustrated Guide"), manager.title_key("Bats_ An Illustrated Guide"))
        self.assertEqual(manager.title_key("常见树木 / 1 北方"), manager.title_key("常见树木1北方"))
        self.assertEqual(manager.title_key(""), "")

    async def test_author_is_taken_from_the_site_list_not_the_record(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        record_id, path = self.seed("活着.epub")

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["renamed"], 1)
        self.assertFalse(path.exists())
        self.assertTrue((self.books / "活着 (余华).epub").exists())
        self.assertEqual(row["name"], "活着 (余华)")
        self.assertEqual(row["path"], str(self.books / "活着 (余华).epub").replace("\\", "/"))
        self.assertEqual(row["name_fixed"], "ok")
        self.assertEqual(row["error"], "")
        self.assertEqual(record_id, row["id"])

    async def test_first_author_wins_when_the_site_lists_several(self):
        self.client.downloaded = [self.entry("哈利波特全集", "Rowling J.K., J.K.罗琳, 马爱农")]
        self.seed("哈利波特全集.epub")

        summary = await self.tool.fix_names()

        self.assertEqual(summary["renamed"], 1)
        self.assertTrue((self.books / "哈利波特全集 (Rowling J.K).epub").exists())

    async def test_same_title_is_split_by_file_size(self):
        self.client.downloaded = [
            self.entry("活着", "余华", href="/book/TOKA/活着.html", filesize=4, extension="epub"),
            self.entry("活着", "牛大春", href="/book/TOKB/活着.html", filesize=999, extension="epub"),
        ]
        record_id, path = self.seed("活着.epub")

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["renamed"], 1)
        self.assertTrue((self.books / "活着 (余华).epub").exists())
        self.assertEqual(row["name_fixed"], "ok")
        self.assertEqual(row["book_url"], "/book/TOKA/活着.html")

    async def test_same_title_is_split_by_md5(self):
        digest = hashlib.md5(b"body").hexdigest()
        self.client.downloaded = [
            self.entry("蚂蚁的世界", "作者甲", md5="0" * 32, filesize=4, extension="epub"),
            self.entry("蚂蚁的世界", "作者乙", md5=digest, filesize=4, extension="epub"),
        ]
        self.seed("蚂蚁的世界.epub")

        summary = await self.tool.fix_names()

        self.assertEqual(summary["renamed"], 1)
        self.assertTrue((self.books / "蚂蚁的世界 (作者乙).epub").exists())

    async def test_same_title_indistinguishable_falls_back_to_unknown(self):
        self.client.downloaded = [self.entry("活着", "余华"), self.entry("活着", "牛大春")]
        _record_id, path = self.seed("活着.epub")

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["unknown"], 1)
        self.assertEqual(summary["renamed"], 0)
        self.assertFalse(path.exists())
        self.assertTrue((self.books / "活着 (Unknown).epub").exists())
        self.assertEqual(row["name"], "活着 (Unknown)")
        # 占位行不标 ok，以后能重新判定
        self.assertEqual(row["name_fixed"], "")
        self.assertIn("Unknown", row["error"])

    async def test_existing_tail_takes_the_author_slot_instead_of_unknown(self):
        self.client.downloaded = [self.entry("别的书", "某人")]
        _record_id, path = self.seed("萨勒姆的女巫(小经典系列).epub")

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        # 名字末尾已有的括号尾缀占住作者位，不会被换成 Unknown；顺式补上站点约定的那个空格
        self.assertEqual(summary["renamed"], 1)
        self.assertEqual(summary["unknown"], 0)
        self.assertFalse(path.exists())
        self.assertTrue((self.books / "萨勒姆的女巫 (小经典系列).epub").exists())
        self.assertEqual(row["name"], "萨勒姆的女巫 (小经典系列)")
        self.assertIn("沿用", row["error"])

    async def test_site_entry_without_author_uses_the_placeholder(self):
        self.client.downloaded = [self.entry("活着", "")]
        self.seed("活着.epub")

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["unknown"], 1)
        self.assertTrue((self.books / "活着 (Unknown).epub").exists())
        self.assertIn("没有作者", row["error"])

    async def test_record_absent_from_the_site_list_is_named_unknown(self):
        self.client.downloaded = [self.entry("别的书", "某人")]
        _record_id, path = self.seed("查不到的书.epub")

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["unknown"], 1)
        self.assertFalse(path.exists())
        self.assertTrue((self.books / "查不到的书 (Unknown).epub").exists())
        self.assertEqual(row["name_fixed"], "")
        self.assertIn("对不上", row["error"])

    async def test_book_link_metadata_wins_over_the_list(self):
        self.client.downloaded = [self.entry("活着", "错误作者")]
        self.client.details["TOK1"] = {"name": "活着", "authors": [{"author": "余华"}]}
        self.seed("活着.epub", book_url="https://z-library.sk/book/TOK1/x.html")

        summary = await self.tool.fix_names()

        self.assertEqual(summary["renamed"], 1)
        self.assertTrue((self.books / "活着 (余华).epub").exists())
        self.assertEqual(self.client.meta_calls, 1)

    async def test_metadata_failure_falls_back_to_the_site_list(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        self.client.results = {}
        self.client.details["TOK2"] = "boom"
        _record_id, path = self.seed("活着.epub", book_url="https://z-library.sk/book/TOK2/x.html")

        summary = await self.tool.fix_names()

        self.assertEqual(summary["renamed"], 1)
        self.assertEqual(summary["failed"], 0)
        self.assertTrue((self.books / "活着 (余华).epub").exists())

    async def test_site_list_is_walked_once_per_run(self):
        self.client.downloaded = [self.entry("甲", "作者甲"), self.entry("乙", "作者乙")]
        self.seed("甲.epub")
        self.seed("乙.epub")
        self.seed("丙.epub")

        summary = await self.tool.fix_names()

        self.assertEqual(self.client.downloaded_calls, 1)
        self.assertEqual(summary["renamed"], 2)
        self.assertEqual(summary["unknown"], 1)

    async def test_duplicate_records_of_one_file_are_updated_together(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        first, path = self.seed("活着.epub")
        second = store.insert_download(
            self.tool.db_path,
            name="活着",
            link="https://z-library.sk/dl/x",
            path=str(path).replace("\\", "/"),
            status="reused",
        )

        summary = await self.tool.fix_names()
        rows = {row["id"]: row for row in store.fetch_downloads(self.tool.db_path)}

        self.assertEqual(summary["renamed"], 2)
        renamed = (self.books / "活着 (余华).epub").resolve()
        self.assertTrue(renamed.exists())
        for record_id in (first, second):
            self.assertEqual(rows[record_id]["name_fixed"], "ok")
            self.assertEqual(Path(rows[record_id]["path"]).resolve(), renamed)

    def test_first_listed_author_handles_site_separators(self):
        self.assertEqual(manager.first_listed_author("黄年来 / Huang Nianlai"), "黄年来")
        self.assertEqual(manager.first_listed_author("珍妮佛·杜德娜 & 塞缪尔·斯滕伯格"), "珍妮佛·杜德娜")
        self.assertEqual(manager.first_listed_author("李可,王雅婷(译者)"), "李可")
        self.assertEqual(manager.first_listed_author("Qian Yi"), "Qian Yi")
        self.assertEqual(manager.first_listed_author(""), "")

    def test_author_is_kept_verbatim_apart_from_separators(self):
        # 国籍括号与著/译尾巴都不清理，作者原样落名
        self.assertEqual(manager.first_listed_author("[日]今泉忠明"), "[日]今泉忠明")
        self.assertEqual(manager.first_listed_author("(英)艾比盖尔·塔克 [(英)艾比盖尔·塔克"), "(英)艾比盖尔·塔克 [(英)艾比盖尔·塔克")
        self.assertEqual(manager.first_listed_author("  彼得 · 柏克 (Peter Burke) 著 ; 赖盈满 译  "), "彼得 · 柏克 (Peter Burke) 著")

    async def test_hard_truncated_name_matches_without_ellipsis(self):
        title = "中国大型真菌原色图鉴 Colored Illustration Of Macrofungi Mushrooms of China"
        self.client.downloaded = [self.entry(title, "黄年来 / Huang Nianlai")]
        cut = title[:40]
        _record_id, path = self.seed("真菌图鉴.epub", name=cut)

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["renamed"], 1)
        self.assertEqual(row["name"], f"{title[:63]}… (黄年来)" if len(title) > 64 else f"{title} (黄年来)")
        self.assertFalse(path.exists())
        self.assertTrue(any(f.startswith("中国大型真菌原色图鉴") and f.endswith(".epub") for f in [q.name for q in self.books.iterdir()]))

    async def test_truncated_record_name_matches_by_prefix(self):
        title = "马" * 70
        self.client.downloaded = [self.entry(title, "某作者")]
        truncated = title[:63] + "…"
        _record_id, path = self.seed("长书名.epub", name=truncated)

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["renamed"], 1)
        self.assertEqual(row["name"], title[:63] + "… (某作者)")
        self.assertTrue((self.books / f"{title[:63]}… (某作者).epub").exists())

    async def test_correct_name_is_marked_without_touching_the_file(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        _record_id, path = self.seed("活着 (余华).epub")
        before = path.stat().st_mtime_ns

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["already"], 1)
        self.assertEqual(summary["renamed"], 0)
        self.assertEqual(row["name_fixed"], "ok")
        self.assertEqual(path.stat().st_mtime_ns, before)

    async def test_missing_file_is_skipped_without_any_request(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        record_id, path = self.seed("活着.epub")
        path.unlink()

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(self.client.downloaded_calls, 0)
        self.assertEqual(row["name_fixed"], "")
        self.assertEqual(row["error"], "")

    async def test_occupied_target_gets_a_sequence_suffix(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        _record_id, path = self.seed("活着.epub")
        other = self.books / "活着 (余华).epub"
        other.write_bytes(b"someone else")

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["renamed"], 1)
        self.assertEqual(summary["failed"], 0)
        self.assertFalse(path.exists())
        self.assertEqual((self.books / "活着 (余华)_1.epub").read_bytes(), b"body")
        self.assertEqual(other.read_bytes(), b"someone else")
        self.assertEqual(row["name"], "活着 (余华)_1")
        self.assertEqual(row["path"], str(self.books / "活着 (余华)_1.epub").replace("\\", "/"))

    async def test_each_title_starts_its_own_sequence(self):
        # a.pdf 撞名得 a_1.pdf，b.epub 撞名得 b_1.epub；不会因为 a 已经编到 1 就跳去 2
        self.client.downloaded = [self.entry("a", "作者甲"), self.entry("b", "作者乙")]
        self.seed("a.pdf")
        self.seed("b.epub")
        (self.books / "a (作者甲).pdf").write_bytes(b"x")
        (self.books / "b (作者乙).epub").write_bytes(b"x")

        summary = await self.tool.fix_names()

        self.assertEqual(summary["renamed"], 2)
        self.assertEqual((self.books / "a (作者甲)_1.pdf").read_bytes(), b"body")
        self.assertEqual((self.books / "b (作者乙)_1.epub").read_bytes(), b"body")

    async def test_sequence_suffix_is_not_bumped_again_on_the_next_run(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        _record_id, path = self.seed("活着.epub")
        (self.books / "活着 (余华).epub").write_bytes(b"someone else")
        await self.tool.fix_names()
        renamed = self.books / "活着 (余华)_1.epub"
        self.assertTrue(renamed.exists())

        store.reset_name_marks(self.tool.db_path)
        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["already"], 1)
        self.assertEqual(summary["renamed"], 0)
        self.assertTrue(renamed.exists())
        self.assertFalse((self.books / "活着 (余华)_2.epub").exists())
        self.assertEqual(row["name"], "活着 (余华)_1")

    async def test_duplicate_records_share_one_sequence_suffix(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        first, path = self.seed("活着.epub")
        second = store.insert_download(
            self.tool.db_path,
            name="活着",
            link="https://z-library.sk/dl/x",
            path=str(path).replace("\\", "/"),
            status="reused",
        )
        (self.books / "活着 (余华).epub").write_bytes(b"someone else")

        summary = await self.tool.fix_names()
        rows = {row["id"]: row for row in store.fetch_downloads(self.tool.db_path)}

        self.assertEqual(summary["renamed"], 2)
        self.assertEqual(len(list(self.books.glob("活着 (余华)_*.epub"))), 1)
        for record_id in (first, second):
            self.assertEqual(Path(rows[record_id]["path"]).name, "活着 (余华)_1.epub")

    async def test_rename_failure_on_an_unmovable_file_is_reported(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        _record_id, path = self.seed("活着.epub")

        with mock.patch.object(Path, "replace", side_effect=PermissionError("被其他程序占用")):
            summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(summary["failed"], 1)
        self.assertTrue(path.exists())
        self.assertIn("占用", row["error"])

    async def test_unfinished_rows_are_not_considered(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        for status in ("queued", "downloading", "failed"):
            store.insert_download(self.tool.db_path, name="x", status=status)

        summary = await self.tool.fix_names()

        self.assertEqual(summary["checked"], 0)
        self.assertEqual(self.client.downloaded_calls, 0)

    async def test_index_failure_leaves_rows_open(self):
        async def explode():
            raise RuntimeError("接口 503")

        self.client.downloaded_books = explode
        _record_id, path = self.seed("活着.epub")

        summary = await self.tool.fix_names()
        row = store.fetch_downloads(self.tool.db_path)[0]

        # 历史没拉到不等于「没有作者」，不能据此把真实作者冲掉
        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(summary["unknown"], 0)
        self.assertTrue(path.exists())
        self.assertEqual(row["name_fixed"], "")
        self.assertIn("没拉到", row["error"])

    async def test_reset_name_marks_reopens_every_verdict(self):
        self.client.downloaded = [self.entry("活着", "余华")]
        self.seed("活着.epub")
        await self.tool.fix_names()
        self.assertEqual(store.fetch_downloads(self.tool.db_path)[0]["name_fixed"], "ok")

        reset = store.reset_name_marks(self.tool.db_path)
        rows = store.fetch_downloads(self.tool.db_path)

        self.assertEqual(reset, 1)
        self.assertEqual(rows[0]["name_fixed"], "")
        self.assertEqual(rows[0]["error"], "")


class LocalMatchTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.books = self.root / "books"
        self.books.mkdir()
        self.tool = manager.DownloadManager(
            lambda domain: _resolved(FakeClient(self.books)), db_path=self.root / "dl.sqlite3"
        )

    def record(self, book_id="", book_url="", path=None, status="done"):
        """造一条下载记录；不传 path 时给一个真实存在的文件。"""
        target = path if path is not None else self.books / "book.epub"
        if path is not None or not target.exists():
            target.write_bytes(b"x")
        return store.insert_download(
            self.tool.db_path,
            name="x",
            link="https://z-library.sk/dl/x",
            status=status,
            book_id=book_id,
            book_url=book_url,
            path=str(target).replace("\\", "/"),
        )

    def test_book_token_helper(self):
        self.assertEqual(manager.book_token("https://z-library.sk/book/OzE23DglqX/some-title.html"), "OzE23DglqX")
        self.assertEqual(manager.book_token("https://z-library.sk/book/OzE23DglqX/?x=1"), "OzE23DglqX")
        self.assertEqual(manager.book_token("https://z-library.sk/users/downloads"), "")
        self.assertEqual(manager.book_token(None), "")

    def test_matching_book_id_counts(self):
        self.record(book_id="4968829", path=self.books / "活着 (余华).epub")
        self.assertEqual(self.tool.local_matches([{"key": "K1", "id": "4968829"}]), ["K1"])

    def test_number_and_string_ids_match_the_same(self):
        self.record(book_id="4968829", path=self.books / "活着 (余华).epub")
        self.assertEqual(self.tool.local_matches([{"key": "K1", "id": 4968829}]), ["K1"])

    def test_token_is_the_fallback_when_the_record_has_no_id(self):
        self.record(book_url="https://z-library.sk/book/TOK9/x.html", path=self.books / "书.epub")
        self.assertEqual(self.tool.local_matches([{"key": "K2", "ref": "https://z-library.sk/book/TOK9/x.html"}]), ["K2"])

    def test_removed_record_stops_counting(self):
        record_id = self.record(book_id="4968829", path=self.books / "活着 (余华).epub")
        self.assertEqual(self.tool.local_matches([{"key": "K1", "id": "4968829"}]), ["K1"])

        with closing(sqlite3.connect(self.tool.db_path)) as conn:
            conn.execute("DELETE FROM downloads WHERE id = ?", (record_id,))
            conn.commit()

        self.assertEqual(self.tool.local_matches([{"key": "K1", "id": "4968829"}]), [])

    def test_missing_file_stops_counting(self):
        path = self.books / "活着 (余华).epub"
        self.record(book_id="4968829", path=path)
        path.unlink()
        self.assertEqual(self.tool.local_matches([{"key": "K1", "id": "4968829"}]), [])

    def test_unfinished_records_do_not_count(self):
        self.record(book_id="111", path=self.books / "a.epub", status="failed")
        self.record(book_id="222", path=self.books / "b.epub", status="downloading")
        self.assertEqual(self.tool.local_matches([{"key": "K1", "id": "111"}, {"key": "K2", "id": "222"}]), [])

    def test_reused_records_count(self):
        self.record(book_id="333", path=self.books / "c.epub", status="reused")
        self.assertEqual(self.tool.local_matches([{"key": "K1", "id": "333"}]), ["K1"])

    def test_different_id_is_not_a_match(self):
        self.record(book_id="4968829", path=self.books / "活着 (余华).epub")
        self.assertEqual(self.tool.local_matches([{"key": "K1", "id": "7", "ref": "/book/other/x.html"}]), [])

    def test_missing_key_or_no_marker_is_ignored(self):
        self.record(book_id="4968829", path=self.books / "活着 (余华).epub")
        self.assertEqual(self.tool.local_matches([{"key": "", "id": "4968829"}, {"key": "K1"}]), [])

    def test_no_records_at_all_matches_nothing(self):
        self.assertEqual(self.tool.local_matches([{"key": "K1", "id": "1", "ref": "/book/x/y.html"}]), [])


class EnqueueAuthorFillTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.books = self.root / "books"
        self.books.mkdir()
        self.client = FakeClient(
            self.books,
            downloaded=[
                {"id": 16231524, "title": "活着", "author": "余华", "href": "/book/3RkpeyWmjX/活着.html"},
                {"id": 28410184, "title": "猫语大辞典", "author": "[日]今泉忠明", "href": "/book/9vq6Y871OA/猫语大辞典.html"},
            ],
        )
        self.tool = build_manager(self.root, self.client, limit=2)

    def rows(self):
        return {row["link"]: row for row in store.fetch_downloads(self.tool.db_path)}

    async def test_missing_author_is_filled_from_the_site_list(self):
        await self.tool.enqueue([
            {"link": "https://z-library.sk/dl/a", "filename_hint": "活着", "authors": [], "book_id": "16231524"}
        ])
        await self.tool.wait_all()
        row = self.rows()["https://z-library.sk/dl/a"]

        self.assertEqual(row["name"], "活着 (余华)")
        self.assertEqual(json.loads(row["authors"]), ["余华"])
        self.assertEqual(row["title"], "活着")
        # 命中的那条书目顺手把链接也补上，以后按 id 精准查
        self.assertEqual(row["book_url"], "/book/3RkpeyWmjX/活着.html")
        self.assertEqual(self.client.downloaded_calls, 1)

    async def test_token_alone_is_enough_to_find_the_book(self):
        await self.tool.enqueue([
            {"link": "https://z-library.sk/dl/b", "filename_hint": "猫语大辞典", "authors": [],
             "book_ref": "https://z-library.sk/book/9vq6Y871OA/猫语大辞典.html"}
        ])
        await self.tool.wait_all()
        row = self.rows()["https://z-library.sk/dl/b"]

        self.assertEqual(row["name"], "猫语大辞典 ([日]今泉忠明)")
        self.assertEqual(row["book_id"], "28410184")
        self.assertEqual(json.loads(row["authors"]), ["[日]今泉忠明"])

    async def test_whole_batch_shares_one_walk(self):
        await self.tool.enqueue([
            {"link": "https://z-library.sk/dl/%d" % n, "filename_hint": "活着", "authors": [], "book_id": "16231524"}
            for n in range(5)
        ])
        await self.tool.wait_all()

        self.assertEqual(self.client.downloaded_calls, 1)
        self.assertTrue(all(row["name"] == "活着 (余华)" for row in self.rows().values()))
        # 同一个书号被并发入队五次也只下一次，不会写出五份
        self.assertEqual(len(list(self.books.glob("活着 (余华)*"))), 1)

    async def test_second_enqueue_within_the_window_reuses_the_cache(self):
        item = {"link": "https://z-library.sk/dl/a", "filename_hint": "活着", "authors": [], "book_id": "16231524"}
        await self.tool.enqueue([item])
        await self.tool.wait_all()
        await self.tool.enqueue([dict(item, link="https://z-library.sk/dl/c")])
        await self.tool.wait_all()

        self.assertEqual(self.client.downloaded_calls, 1)

    async def test_items_that_already_carry_authors_need_no_request(self):
        await self.tool.enqueue([
            {"link": "https://z-library.sk/dl/a", "filename_hint": "植物知道地球的奥秘",
             "authors": ["戴维·比尔林"], "book_id": "1"}
        ])
        await self.tool.wait_all()

        self.assertEqual(self.client.downloaded_calls, 0)
        self.assertEqual(self.rows()["https://z-library.sk/dl/a"]["name"], "植物知道地球的奥秘 (戴维·比尔林)")

    async def test_items_without_any_id_are_left_alone(self):
        await self.tool.enqueue([{"link": "https://z-library.sk/dl/a", "filename_hint": "某本书", "authors": []}])
        await self.tool.wait_all()

        self.assertEqual(self.client.downloaded_calls, 0)
        self.assertEqual(self.rows()["https://z-library.sk/dl/a"]["name"], "某本书 (Unknown)")

    async def test_book_absent_from_the_site_list_keeps_the_placeholder(self):
        await self.tool.enqueue([
            {"link": "https://z-library.sk/dl/a", "filename_hint": "没下过的书", "authors": [], "book_id": "999"}
        ])
        await self.tool.wait_all()

        self.assertEqual(self.rows()["https://z-library.sk/dl/a"]["name"], "没下过的书 (Unknown)")

    async def test_failed_walk_does_not_block_enqueue_or_retry_every_time(self):
        attempts = []

        async def explode(*args, **kwargs):
            attempts.append(1)
            raise RuntimeError("接口 513")

        self.client.downloaded_books = explode
        item = {"link": "https://z-library.sk/dl/a", "filename_hint": "活着", "authors": [], "book_id": "16231524"}

        ids = await self.tool.enqueue([item])
        await self.tool.wait_all()
        await self.tool.enqueue([dict(item, link="https://z-library.sk/dl/b")])
        await self.tool.wait_all()

        self.assertEqual(len(ids), 1)
        rows = self.rows()
        self.assertEqual(rows["https://z-library.sk/dl/a"]["name"], "活着 (Unknown)")
        self.assertEqual(rows["https://z-library.sk/dl/b"]["name"], "活着 (Unknown)")
        # 失败只按更短的冷却窗口重试，不是每次入队都打一遍
        self.assertEqual(len(attempts), 1)


class StoreSchemaTests(unittest.TestCase):
    LEGACY_TABLE = """
        CREATE TABLE downloads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            link TEXT NOT NULL DEFAULT '',
            path TEXT NOT NULL DEFAULT '',
            domain TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued',
            bytes_done INTEGER NOT NULL DEFAULT 0,
            bytes_total INTEGER NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT '',
            finished_at TEXT NOT NULL DEFAULT ''
        );
    """

    def test_old_database_grows_the_missing_columns(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "downloads.sqlite3"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute(self.LEGACY_TABLE)
                conn.commit()

            store.insert_download(db, name="x", link="l", book_id="25019004", title="标题", authors='["甲","乙"]')
            row = store.fetch_downloads(db)[0]

            self.assertEqual(row["book_id"], "25019004")
            self.assertEqual(row["title"], "标题")
            self.assertEqual(row["authors"], '["甲","乙"]')
            self.assertEqual(row["book_url"], "")
            self.assertEqual(row["name_fixed"], "")
            with closing(sqlite3.connect(db)) as conn:
                columns = {info[1] for info in conn.execute("PRAGMA table_info(downloads)")}
            self.assertTrue({"book_url", "name_fixed", "book_id", "title", "authors"} <= columns)


if __name__ == "__main__":
    unittest.main()
