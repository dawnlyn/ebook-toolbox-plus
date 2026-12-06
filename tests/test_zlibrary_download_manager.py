import asyncio
import tempfile
import time
import unittest
from pathlib import Path

import zlibrary_download_manager as manager
import zlibrary_download_store as store
from zlibrary_async_const import ZlibConfigError


class FakeClient:
    def __init__(self, root, results=None, limits=None):
        self.mirror = "https://z-library.sk"
        self.download_dir = Path(root)
        self.results = results or {}
        self.limits = limits if limits is not None else {"daily_remaining": 10}
        self.calls = []
        self.inflight = 0
        self.peak = 0
        self.limit_calls = 0

    async def get_limits(self):
        self.limit_calls += 1
        return dict(self.limits)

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
        self.assertEqual(tool.limit, 100)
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


if __name__ == "__main__":
    unittest.main()
