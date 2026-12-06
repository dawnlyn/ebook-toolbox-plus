import asyncio
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

import zlibrary_download_manager as manager
import zlibrary_download_store as store
from zlibrary_async_const import ZlibConfigError


class FakeClient:
    def __init__(self, root, results=None, limits=None, details=None):
        self.mirror = "https://z-library.sk"
        self.download_dir = Path(root)
        self.results = results or {}
        self.limits = limits if limits is not None else {"daily_remaining": 10}
        self.details = details or {}
        self.calls = []
        self.inflight = 0
        self.peak = 0
        self.limit_calls = 0
        self.meta_calls = 0
        self.meta_peak = 0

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

    async def download_book(self, link, dest_dir=None, filename_hint="", on_progress=None):
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        try:
            await asyncio.sleep(0.01)
            behaviour = self.results.get(link, "ok")
            if behaviour == "boom":
                raise RuntimeError("站点返回 503")
            if behaviour == "reused":
                target = Path(dest_dir) / (filename_hint or "book.epub")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"earlier")
                if on_progress:
                    on_progress(7, 7)
                return {"path": str(target), "bytes": 7, "total": 7, "reused": True}
            target = Path(dest_dir) / (filename_hint or "book.epub")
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
        self.assertTrue(rows["https://z-library.sk/dl/a"]["path"].endswith("a.epub"))
        self.assertEqual(rows["abc"]["link"], "abc")
        self.assertEqual(sorted(p.name for p in self.target_dir.iterdir()), ["a.epub", "b.epub", "c.epub"])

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

        leftover = self.target_dir / "bad.epub.part"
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
        self.assertTrue(rows["https://z-library.sk/dl/bad"]["path"].endswith("bad.epub"))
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
            async def download_book(self, link, dest_dir=None, filename_hint="", on_progress=None):
                self.inflight += 1
                self.peak = max(self.peak, self.inflight)
                on_progress(5, 20)
                self.progressed = True
                await asyncio.sleep(0.2)
                on_progress(20, 20)
                target = Path(dest_dir) / filename_hint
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
        self.assertTrue((self.target_dir / "a.epub").exists())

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

    async def download_book(self, link, dest_dir=None, filename_hint="", on_progress=None):
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        try:
            if on_progress:
                on_progress(1000, 4000)
            await self.gate.wait()
            target = Path(dest_dir) / filename_hint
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
        self.root = Path(self._temp.name)
        self.books = self.root / "books"
        self.books.mkdir()
        self.client = FakeClient(self.books)
        self.tool = build_manager(self.root, self.client, limit=2)

    def tearDown(self):
        self._temp.cleanup()

    def seed(self, name, book_url, status="done"):
        path = self.books / name
        path.write_bytes(b"body")
        record_id = store.insert_download(
            self.tool.db_path,
            name=name.rsplit(".", 1)[0],
            link="https://z-library.sk/dl/x",
            path=str(path).replace("\\", "/"),
            status=status,
            book_url=book_url,
        )
        return record_id, path

    async def test_enqueue_formats_the_name_and_keeps_the_book_reference(self):
        await self.tool.enqueue([
            {
                "link": "https://z-library.sk/dl/a",
                "filename_hint": "活着",
                "authors": ["余华"],
                "book_ref": "https://z-library.sk/book/T1/x.html",
            }
        ])
        await self.tool.wait_all()
        row = store.fetch_downloads(self.tool.db_path)[0]

        self.assertEqual(row["name"], "活着 (余华)")
        self.assertEqual(row["book_url"], "https://z-library.sk/book/T1/x.html")
        self.assertTrue(row["path"].endswith("活着 (余华)"))

    async def test_renames_to_title_with_author_and_remembers_it(self):
        _, path = self.seed("植物知道地球的奥秘.epub", "https://z-library.sk/book/TOK1/x.html")
        self.client.details["TOK1"] = {
            "name": "植物知道地球的奥秘",
            "authors": [{"author": "戴维·比尔林"}],
        }

        summary = await self.tool.fix_names()
        rows = store.fetch_downloads(self.tool.db_path)

        self.assertEqual(summary["renamed"], 1)
        wanted = self.books / "植物知道地球的奥秘 (戴维·比尔林).epub"
        self.assertTrue(wanted.exists())
        self.assertFalse(path.exists())
        self.assertEqual(rows[0]["name_fixed"], "ok")
        self.assertEqual(rows[0]["name"], "植物知道地球的奥秘 (戴维·比尔林)")
        self.assertTrue(rows[0]["path"].endswith("植物知道地球的奥秘 (戴维·比尔林).epub"))

        # 已确认正确的行不再查询接口，避免 5xx 重试时重复请求
        second = await self.tool.fix_names()
        self.assertEqual(second["checked"], 0)
        self.assertEqual(self.client.meta_calls, 1)

    async def test_already_correct_rows_are_marked_without_renaming(self):
        _, path = self.seed("活着 (余华).epub", "https://z-library.sk/book/TOK2/x.html")
        self.client.details["TOK2"] = {"name": "活着", "authors": [{"author": "余华"}]}

        summary = await self.tool.fix_names()
        rows = store.fetch_downloads(self.tool.db_path)

        self.assertEqual(summary["already"], 1)
        self.assertTrue(path.exists())
        self.assertEqual(rows[0]["name_fixed"], "ok")

    def seed_mismatch(self, filename, wanted_name, book_url=""):
        """记录里的名字与磁盘文件不一致，正是旧代码把禁用字符换成下划线留下的那种。"""
        path = self.books / filename
        path.write_bytes(b"body")
        record_id = store.insert_download(
            self.tool.db_path,
            name=wanted_name,
            link="https://z-library.sk/dl/x",
            path=str(path).replace("\\", "/"),
            status="done",
            book_url=book_url,
        )
        return record_id, path

    async def test_lookup_failure_falls_back_to_the_recorded_name(self):
        _, path = self.seed_mismatch("旧名.epub", "活着 (余华)", "https://z-library.sk/book/TOK3/x.html")
        self.client.details["TOK3"] = "boom"

        summary = await self.tool.fix_names()
        rows = store.fetch_downloads(self.tool.db_path)

        self.assertEqual(summary["renamed"], 1)
        self.assertEqual(rows[0]["name_fixed"], "ok")
        self.assertEqual(rows[0]["error"], "")
        self.assertFalse(path.exists())
        self.assertTrue((self.books / "活着 (余华).epub").exists())

    async def test_records_without_a_book_reference_still_rename(self):
        _, path = self.seed_mismatch("Bats_ An Illustrated Guide.pdf", "Bats: An Illustrated Guide")

        summary = await self.tool.fix_names()
        rows = store.fetch_downloads(self.tool.db_path)

        self.assertEqual(summary["renamed"], 1)
        self.assertEqual(self.client.meta_calls, 0)
        self.assertEqual(Path(rows[0]["path"]).name, "Bats An Illustrated Guide.pdf")
        self.assertFalse(path.exists())
        self.assertTrue((self.books / "Bats An Illustrated Guide.pdf").exists())

    async def test_duplicate_records_of_one_file_are_updated_together(self):
        first, path = self.seed_mismatch("活着.epub", "活着 (余华)")
        second = store.insert_download(
            self.tool.db_path,
            name="活着 (余华)",
            link="https://z-library.sk/dl/x",
            path=str(path).replace("\\", "/"),
            status="reused",
        )

        summary = await self.tool.fix_names()
        rows = {row["id"]: row for row in store.fetch_downloads(self.tool.db_path)}

        self.assertEqual(summary["renamed"], 2)
        self.assertEqual(self.client.meta_calls, 0)
        renamed = (self.books / "活着 (余华).epub").resolve()
        self.assertTrue(renamed.exists())
        for record_id in (first, second):
            self.assertEqual(rows[record_id]["name_fixed"], "ok")
            self.assertEqual(Path(rows[record_id]["path"]).resolve(), renamed)

    async def test_rename_refuses_to_overwrite_an_existing_file(self):
        _, path = self.seed("旧名.epub", "https://z-library.sk/book/TOK4/x.html")
        (self.books / "活着 (余华).epub").write_bytes(b"someone else")
        self.client.details["TOK4"] = {"name": "活着", "authors": [{"author": "余华"}]}

        summary = await self.tool.fix_names()
        rows = store.fetch_downloads(self.tool.db_path)

        self.assertEqual(summary["failed"], 1)
        self.assertIn("已存在", rows[0]["error"])
        self.assertTrue(path.exists())
        self.assertEqual((self.books / "活着 (余华).epub").read_bytes(), b"someone else")

    async def test_missing_local_file_is_skipped_and_the_run_continues(self):
        self.seed("将被删除.epub", "https://z-library.sk/book/TOK5/x.html")
        (self.books / "将被删除.epub").unlink()
        self.seed("还在的书.epub", "https://z-library.sk/book/TOK6/x.html")
        self.client.details["TOK5"] = {"name": "活着", "authors": [{"author": "余华"}]}
        self.client.details["TOK6"] = {"name": "还在的书", "authors": [{"author": "某人"}]}

        summary = await self.tool.fix_names()
        rows = {row["book_url"]: row for row in store.fetch_downloads(self.tool.db_path)}

        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(summary["renamed"], 1)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(rows["https://z-library.sk/book/TOK5/x.html"]["name_fixed"], "")
        self.assertEqual(rows["https://z-library.sk/book/TOK6/x.html"]["name_fixed"], "ok")
        self.assertTrue((self.books / "还在的书 (某人).epub").exists())

    async def test_unfinished_rows_are_not_considered(self):
        for status in ("queued", "downloading", "failed"):
            store.insert_download(self.tool.db_path, name="x", status=status, book_url="https://x/book/T/x.html")

        summary = await self.tool.fix_names()

        self.assertEqual(summary["checked"], 0)
        self.assertEqual(self.client.meta_calls, 0)

    async def test_metadata_queries_share_the_download_gate(self):
        self.client.limits = {"daily_remaining": 10}
        self.client.details = {f"T{i}": {"name": f"书{i}", "authors": []} for i in range(8)}
        for i in range(8):
            self.seed(f"old{i}.epub", f"https://z-library.sk/book/T{i}/x.html")

        summary = await self.tool.fix_names()

        self.assertEqual(summary["renamed"], 8)
        self.assertEqual(self.client.meta_peak, 2)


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

    def item(self, key, title, authors=()):
        return {"key": key, "title": title, "authors": list(authors)}

    def test_book_token_helper(self):
        self.assertEqual(manager.book_token("https://z-library.sk/book/OzE23DglqX/some-title.html"), "OzE23DglqX")
        self.assertEqual(manager.book_token("https://z-library.sk/book/OzE23DglqX/?x=1"), "OzE23DglqX")
        self.assertEqual(manager.book_token("https://z-library.sk/users/downloads"), "")
        self.assertEqual(manager.book_token(None), "")

    def test_file_following_the_rule_counts(self):
        (self.books / "植物知道地球的奥秘 (戴维·比尔林).epub").write_bytes(b"x")
        matched = self.tool.local_matches(
            [self.item("K1", "植物知道地球的奥秘", ["戴维·比尔林", "另一人"])], root=self.books
        )
        self.assertEqual(matched, ["K1"])

    def test_subdirectories_count_too(self):
        nested = self.books / "书单A"
        nested.mkdir()
        (nested / "Birding.pdf").write_bytes(b"x")
        self.assertEqual(self.tool.local_matches([self.item("K2", "Birding", ["Mosco, Rosemary"])], root=self.books), [])
        self.assertEqual(self.tool.local_matches([self.item("K3", "Birding", [])], root=self.books), ["K3"])

    def test_name_not_following_the_rule_does_not_count(self):
        (self.books / "植物知道地球的奥秘.epub").write_bytes(b"x")
        self.assertEqual(
            self.tool.local_matches([self.item("K1", "植物知道地球的奥秘", ["戴维·比尔林"])], root=self.books), []
        )

    def test_absent_file_does_not_count(self):
        self.assertEqual(self.tool.local_matches([self.item("K1", "没有这本书", ["某人"])], root=self.books), [])

    def test_missing_key_or_title_is_ignored(self):
        self.assertEqual(self.tool.local_matches([{"key": "", "title": "x"}, {"key": "K1"}], root=self.books), [])

    def test_missing_directory_yields_nothing(self):
        self.assertEqual(manager.DownloadManager.local_stems(self.root / "absent"), set())


if __name__ == "__main__":
    unittest.main()
