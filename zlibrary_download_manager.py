"""Parallel download queue with per-task progress.

Every download entry of the web console goes through this manager: the request
only queues work, and the download list page reads progress back from here.
Records live in SQLite so the history survives a restart, while the byte
counters of running tasks stay in memory and are merged into the snapshot.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import zlibrary_download_store as store
from env_config import clamp_concurrency
from zlibrary_async_const import (
    DOMAIN_CHOICES,
    UNKNOWN_AUTHOR,
    ZlibConfigError,
    all_authors,
    book_filename,
    free_stem,
    strip_forbidden,
)

ALLOWED_DL_PREFIX = "/dl/"
MAX_ERROR_LENGTH = 300
QUOTA_CACHE_SECONDS = 60.0
RATE_WINDOW_SECONDS = 0.5
# 入队补作者用的站点书目缓存：整批只走一次分页拉取，成功缓存 15 分钟，
# 拉取失败只冷却 2 分钟就允许再试，避免一次网络抖动把功能锁死半小时
AUTHOR_CACHE_SECONDS = 900.0
AUTHOR_RETRY_SECONDS = 120.0


def book_token(raw) -> str:
    """Take the 10-character book token out of a ``/book/<token>/...`` address."""
    value = str(raw or "").strip()
    if "/book/" not in value:
        return ""
    return value.split("/book/")[1].split("/")[0].split("?")[0]


AUTHOR_TAIL = re.compile(r"\s*\([^()]*\)$")
AUTHOR_SPLIT = re.compile(r"[,;，；/&|]+")
# 改名撞名时由我们自己追加的去重尾缀，比对站点标题前要剥掉，否则下一轮会认成查不到这本书
DEDUP_TAIL = re.compile(r"\s*_\d+$")
PREFIX_MIN_KEY = 12


def first_listed_author(raw) -> str:
    """站点 ``author`` 字段里排在最前的一位作者，其余内容一律原样保留。

    该字段用多种分隔符混排多位作者与译者，例如 ``黄年来 / Huang Nianlai``、
    ``珍妮佛·杜德娜 & 塞缪尔·斯滕伯格``、``李可,王雅婷(译者)``，所以只按分隔符切出第一位。
    国籍括号（``[日]``、``(英)``）和 ``著``/``译`` 尾巴都不清理——作者原样落名，
    Windows 禁用字符由 ``strip_forbidden`` 逐个删除而不是替换。
    """
    for chunk in AUTHOR_SPLIT.split(str(raw or "")):
        name = chunk.strip()
        if name:
            return name
    return ""


def title_key(value) -> str:
    """归一化标题，用于把下载记录和站点的已下载书目对上。

    磁盘上的旧名字是把分隔符换成下划线的版本，记录里的名字是删掉禁用字符并被截断过的版本，
    站点标题里还有全角与半角标点、弯引号与直引号的差别。只保留字母、数字和中日韩文字，
    三者才能相等。
    """
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def posix_path(value) -> str:
    return str(value).replace("\\", "/")


def _file_digest(path: Path) -> str:
    """整个文件的 md5，用来在同名多本之间确认磁盘上这本到底是哪一本。"""
    digest = hashlib.md5()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def sanitize_subdir(raw) -> str:
    from zlibrary_booklist_workflow import safe_filename

    name = (raw or "").strip().replace("..", "_")
    return safe_filename(name) if name else ""


def resolve_download_target(client, link: str) -> str:
    """Turn a download token or url into an absolute url on the current mirror."""
    value = (link or "").strip()
    if not value:
        raise ZlibConfigError("缺少下载入口")

    if "://" in value:
        parsed = urlparse(value)
        host = (parsed.netloc or "").lower()
        if host not in DOMAIN_CHOICES:
            raise ZlibConfigError("下载入口域名不在白名单内: %s" % host)
        if not (parsed.path or "").startswith(ALLOWED_DL_PREFIX):
            raise ZlibConfigError("只允许 /dl/ 形式的下载入口")
        return value

    if value.startswith("/"):
        value = value.lstrip("/")
    if value.startswith("dl/"):
        value = value[len("dl/"):]
    if "/" in value or "\\" in value or ".." in value:
        raise ZlibConfigError("下载 token 不能包含路径分隔符")
    return "%s%s%s" % (client.mirror, ALLOWED_DL_PREFIX, value)


def _stamp() -> str:
    return datetime.now().isoformat(timespec="seconds")


class DownloadManager:
    """Runs download tasks through a semaphore sized by the configured limit."""

    def __init__(self, resolve_client, db_path=None, limit=5):
        self._resolve_client = resolve_client
        self.db_path = Path(db_path) if db_path else store.get_download_db_path()
        self.limit = clamp_concurrency(limit)
        self._semaphore = asyncio.Semaphore(self.limit)
        self._live: dict[int, dict] = {}
        self._tasks: dict[int, asyncio.Task] = {}
        self._quota = (0.0, None)
        self._author_cache = (0.0, "", None, False)
        self._author_loading = False
        self._book_files_cache = None
        # 已占下但还没落盘的目标名：并发任务不能抢同一个名字
        self._reserved: set[str] = set()
        # book_id -> Event：同一批里有任务正在下这本书，别的同书号任务等它下完直接复用
        self._pending: dict[str, asyncio.Event] = {}
        self.mark_interrupted()

    def mark_interrupted(self) -> int:
        """Close records a previous shutdown or crash left in an active state."""
        rows = store.fetch_downloads(self.db_path, statuses=store.ACTIVE_STATUSES)
        for row in rows:
            store.update_download(
                self.db_path,
                row["id"],
                status="failed",
                error="服务停止时中断",
                finished_at=_stamp(),
            )
        return len(rows)

    def set_limit(self, value) -> int:
        """Resize the gate; already running tasks keep their slot."""
        number = clamp_concurrency(value)
        if number != self.limit:
            self.limit = number
            self._semaphore = asyncio.Semaphore(number)
        return self.limit

    async def enqueue(self, items, *, subdir: str = "", domain: str = "") -> list[int]:
        if not isinstance(items, (list, tuple)):
            raise ZlibConfigError("items 必须是列表")
        if not items:
            raise ZlibConfigError("items 不能为空")

        # 下载历史这类条目不带作者，入队前按书号一次性补齐（整批共用一份站点书目）
        index = await self.downloaded_by_id(domain) if any(self._needs_author(e) for e in items) else {}
        # 复用判定要看已有记录，本批开始时重扫一次库
        self._book_files_cache = None

        created = []
        for entry in items:
            if isinstance(entry, dict):
                link = str(entry.get("link") or "").strip()
                hint = str(entry.get("filename_hint") or "").strip()
                authors = all_authors(entry.get("authors") or [])
                book_url = str(entry.get("book_ref") or "").strip()
                # 站点的数字书号（搜索/书单卡片、历史行的 data-item_id），后续取数按它查
                book_id = str(entry.get("book_id") or "").strip()
                # 标题原样留存，不参与 64 字截断，命名之外的场合还能用
                title = str(entry.get("title") or "").strip() or hint

                if not authors:
                    hit = index.get(book_id or book_token(book_url)) or {}
                    authors = all_authors([hit.get("author")])
                    title = title or str(hit.get("title") or "").strip()
                    hint = hint or str(hit.get("title") or "").strip()
                    book_id = book_id or str(hit.get("id") or "").strip()
                    book_url = book_url or str(hit.get("href") or "").strip()
            else:
                link = str(entry or "").strip()
                hint, authors, book_url, book_id, title = "", [], "", "", ""
            if not link:
                raise ZlibConfigError("下载入口不能为空")

            # 记录里存最终命名（标题 (作者)），文件名修复与临时文件清理都按它比对
            name = book_filename(hint, authors) if (hint or authors) else ""
            record_id = store.insert_download(
                self.db_path,
                name=name,
                link=link,
                domain=domain or "",
                book_url=book_url,
                book_id=book_id,
                title=title,
                authors=json.dumps(authors, ensure_ascii=False),
                status="queued",
                created_at=_stamp(),
            )
            created.append(record_id)
            # 名字在入队这一刻一次成型（截断标题 → 取作者 → 拼接），下载环节只用它
            self._spawn(record_id, link, name, subdir, domain, book_id)
        return created

    def _book_files(self) -> dict:
        """``{书号: 已下载文件路径}``，一批任务只扫一次库。

        复用只看书号：同名的另一本书不能冒充"这本已经下过"，否则那本会被静默丢掉。
        """
        if self._book_files_cache is None:
            cache = {}
            for row in store.fetch_downloads(self.db_path, statuses=store.COMPLETED_STATUSES):
                book_id = str(row.get("book_id") or "").strip()
                path = row.get("path") or ""
                if book_id and path and book_id not in cache:
                    cache[book_id] = path
            self._book_files_cache = cache
        return self._book_files_cache

    def _reuse_path(self, book_id: str) -> str:
        """同一书号已经下过且文件还在盘上时返回那个文件，否则返回空。"""
        if not book_id:
            return ""
        path = self._book_files().get(book_id) or ""
        return path if path and Path(path).is_file() else ""

    @staticmethod
    def _needs_author(entry) -> bool:
        """这条入队项是不是「没作者但有书号」——只有这种才需要查站点书目。"""
        if not isinstance(entry, dict) or (entry.get("authors") or []):
            return False
        return bool(str(entry.get("book_id") or "").strip() or book_token(entry.get("book_ref") or ""))

    async def downloaded_by_id(self, domain: str = "") -> dict:
        """``{数字书号或 /book/ token: 站点书目条目}``，带 TTL 缓存与并发单飞。

        请求数只取决于站点书目总量（每页 200 条、页间 0.4 秒走到底），与你一次入队多少条
        无关；命中缓存就一个请求都不发。拉取失败留空表并按更短的冷却期返回，不逐条补请求，
        也不让入队等在网络问题上。
        """
        now = asyncio.get_running_loop().time()
        stamp, cached_domain, cached, ok = self._author_cache
        window = AUTHOR_CACHE_SECONDS if ok else AUTHOR_RETRY_SECONDS
        if cached is not None and cached_domain == domain and now - stamp < window:
            return cached
        if self._author_loading:
            return cached or {}

        self._author_loading = True
        try:
            index, ok = await self._load_downloaded_by_id(domain)
        finally:
            self._author_loading = False
        self._author_cache = (now, domain, index, ok)
        return index

    async def _load_downloaded_by_id(self, domain: str) -> tuple[dict, bool]:
        """走一遍站点已下载书目，同时按数字书号与 token 建键；拉不动返回空表并标记失败。"""
        try:
            client = await self._resolve_client(domain or None)
            entries = await client.downloaded_books()
        except Exception:
            return {}, False

        index = {}
        for entry in entries or []:
            payload = {
                "id": str(entry.get("id") or "").strip(),
                "author": str(entry.get("author") or "").strip(),
                "title": str(entry.get("title") or "").strip(),
                "href": str(entry.get("href") or "").strip(),
            }
            for key in (payload["id"], book_token(payload["href"])):
                if key:
                    index.setdefault(key, payload)
        return index, True

    def _spawn(self, record_id: int, link: str, name: str, subdir: str, domain, book_id: str = "") -> None:
        task = asyncio.create_task(self._run(record_id, link, name, subdir, domain, book_id))
        self._tasks[record_id] = task
        task.add_done_callback(lambda finished, key=record_id: self._tasks.pop(key, None))

    async def retry_failed(self) -> dict:
        """Re-run every failed record: drop its temp file, reset the row, queue it again."""
        rows = store.fetch_downloads(self.db_path, statuses=("failed",))
        if not rows:
            return {"retried": 0, "ids": []}

        ids = []
        self._book_files_cache = None
        for row in rows:
            ids.append(await self._retry_row(row))
        return {"retried": len(ids), "ids": ids}

    async def retry_record(self, record_id: int) -> dict:
        """Re-run one failed record; other rows are untouched."""
        row = next(
            (item for item in store.fetch_downloads(self.db_path) if item["id"] == record_id),
            None,
        )
        if row is None:
            raise ZlibConfigError(f"没有编号为 {record_id} 的下载记录")
        if row["status"] != "failed":
            raise ZlibConfigError(f"编号 {record_id} 当前是 {row['status']}，只有失败的记录可以重试")

        self._book_files_cache = None
        await self._retry_row(row)
        return {"retried": 1, "ids": [record_id]}

    async def _retry_row(self, row: dict) -> int:
        base = None
        try:
            client = await self._resolve_client(row.get("domain") or None)
            base = client.download_dir
        except Exception:
            base = None

        self._drop_temp_file(row, base)
        store.update_download(
            self.db_path,
            row["id"],
            status="queued",
            path="",
            bytes_done=0,
            bytes_total=0,
            error="",
            finished_at="",
        )
        self._spawn(row["id"], row["link"], row["name"], "", row.get("domain") or "", str(row.get("book_id") or ""))
        return row["id"]

    async def stop(self, record_id: int | None = None) -> dict:
        """Cancel running and queued tasks; a cancelled row keeps no progress.

        ``record_id`` narrows the stop to one row, otherwise every live task goes.
        """
        if record_id is not None and record_id not in self._tasks:
            raise ZlibConfigError(f"编号 {record_id} 已经不在下载队列里")

        ids = [key for key in self._tasks.keys() if record_id is None or key == record_id]
        targets = [self._tasks[key] for key in ids]
        for task in targets:
            task.cancel()
        if targets:
            await asyncio.gather(*targets, return_exceptions=True)
        return {"stopped": len(ids), "ids": ids}

    async def fix_names(self) -> dict:
        """把已下载的文件改成 ``标题 (作者)``，作者只认站点自己的数据。

        记录本身不作为作者来源：记录会错，磁盘上的名字也会以同样的方式错。作者依次取自记录里的
        书籍链接（``get_by_id`` 精准查询）、站点下载历史（``downloaded_books``，每轮只走一遍，
        同名多本时按大小、扩展名和 md5 收敛到唯一一本）；两条路都对不上时用 ``Unknown`` 占位，
        保证每个文件都符合命名规则。从下载历史唯一命中时顺带把该书的 ``/book/<token>`` 回填进
        ``book_url``，这条记录以后直接走精准查询。

        记录按完整路径分组，一个文件只改一次，指向它的每条记录都同步新路径——同一文件列出两次
        就是两次操作，但只递增一次序号。目标名已被别的文件占着时不再判失败，而是在扩展名前追加
        ``_1``、``_2`` 直到空位，每个书名各自从 1 数起。作者确定的行标 ``ok``；占位行保持未标，
        之后还能重新判定。下载历史整轮没拉到时不做任何占位改名，留到下次。元信息请求共用下载闸门。
        """
        rows = [
            row
            for row in store.fetch_downloads(self.db_path)
            if row["status"] in ("done", "reused") and row.get("name_fixed") != "ok"
        ]
        summary = {
            "checked": len(rows),
            "renamed": 0,
            "already": 0,
            "failed": 0,
            "skipped": 0,
            "unknown": 0,
        }
        if not rows:
            return summary

        self._author_index_task = None
        groups = {}
        for row in rows:
            groups.setdefault(row.get("path") or f"#row-{row['id']}", []).append(row)

        outcomes = await asyncio.gather(*[self._fix_group(group) for group in groups.values()])
        for outcome, group in zip(outcomes, groups.values()):
            summary[outcome] += len(group)
        return summary

    async def author_index(self):
        """``{归一化标题: [站点下载历史条目, …]}``；整轮拉取失败返回 ``None``。"""
        try:
            client = await self._resolve_client(None)
            entries = await client.downloaded_books()
        except Exception:
            return None
        index = {}
        for entry in entries or []:
            title = str(entry.get("title") or "").strip()
            if not title:
                continue
            index.setdefault(title_key(title), []).append(entry)
        return index

    @staticmethod
    def _candidates_for(index, name, stem) -> list:
        """下载历史里标题对得上的条目，按 ``href``/``id`` 去重。

        记录名可能被旧规则截断过（连省略号都没有），所以精确键找不到时，够长的键改用前缀找；
        作者括号尾缀和我们自己加的去重序号都先剥掉再比。
        """
        if not index:
            return []
        probes = []
        for value in (name, stem):
            raw = str(value or "").strip()
            variants = [raw]
            unduped = DEDUP_TAIL.sub("", raw).strip()
            if unduped and unduped != raw:
                variants.append(unduped)
            for variant in variants:
                if not variant or variant not in probes:
                    probes.append(variant)
                stripped = AUTHOR_TAIL.sub("", variant).strip()
                if stripped and stripped != variant and stripped not in probes:
                    probes.append(stripped)

        found, seen = [], set()
        for raw in probes:
            key = title_key(raw)
            if not key:
                continue
            if key in index:
                buckets = [index[key]]
            elif len(key) >= PREFIX_MIN_KEY:
                buckets = [entries for title, entries in index.items() if title.startswith(key)]
            else:
                buckets = []
            for entries in buckets:
                for entry in entries:
                    marker = str(entry.get("href") or entry.get("id") or "") or (
                        str(entry.get("title") or ""),
                        str(entry.get("author") or ""),
                    )
                    if marker in seen:
                        continue
                    seen.add(marker)
                    found.append(entry)
        return found

    @staticmethod
    def _distinct_authors(entries) -> int:
        """这几条条目里出现了几位不同的第一位作者。"""
        return len({first_listed_author(entry.get("author")) for entry in entries})

    async def _resolve_candidate(self, candidates, source: Path):
        """同名多本时定位到底是哪一本：作者本来就唯一，再比大小与扩展名，最后比 md5；分不出返回 ``None``。"""
        if not candidates:
            return None
        if self._distinct_authors(candidates) <= 1:
            return candidates[0]

        try:
            size = source.stat().st_size
        except OSError:
            size = None
        ext = source.suffix.lstrip(".").lower()
        picks = [
            entry
            for entry in candidates
            if size is not None
            and entry.get("filesize") == size
            and (not ext or str(entry.get("extension") or "").lower() == ext)
        ]
        if picks and self._distinct_authors(picks) == 1:
            return picks[0]

        digest = await asyncio.to_thread(_file_digest, source)
        picks = [entry for entry in candidates if digest and str(entry.get("md5") or "").lower() == digest]
        if picks and self._distinct_authors(picks) == 1:
            return picks[0]
        return None

    async def _index(self):
        """本轮共享的站点下载历史；第一次有人需要时才拉，之后复用同一个结果（失败结果也复用）。"""
        if getattr(self, "_author_index_task", None) is None:
            self._author_index_task = asyncio.ensure_future(self.author_index())
        return await self._author_index_task

    async def _fix_group(self, rows: list[dict]) -> str:
        """Resolve one file against the site and apply the verdict to every record for it."""
        first = rows[0]
        path_text = first.get("path") or ""
        if not path_text:
            return "skipped"

        source = Path(path_text)
        if not source.exists():
            # 完整路径对不上就是不在本机：跳过并继续下一条，不消耗请求
            return "skipped"

        wanted = await self._metadata_name(first, source)
        if wanted:
            return self._apply_name(rows, source, wanted, "ok", "")

        index = await self._index()
        if index is None:
            # 下载历史整轮没拉到，据此判定「没有作者」会把真实作者冲掉，本轮不动
            self._mark_rows(rows, "", "站点下载历史没拉到，本轮未处理")
            return "skipped"

        hit = await self._resolve_candidate(
            self._candidates_for(index, first.get("name") or "", source.stem), source
        )
        if hit is not None:
            author = first_listed_author(hit.get("author"))
            title = str(hit.get("title") or "").strip() or source.stem
            return self._apply_name(
                rows,
                source,
                book_filename(title, [author] if author else []),
                "ok" if author else "",
                "" if author else "站点下载历史里这本书没有作者，按 Unknown 占位",
                book_url=str(hit.get("href") or ""),
            )

        # 同名多本分不出，或历史里根本没有这本书：按 Unknown 落名，行仍留未标以便以后重判。
        # 名字末尾本来就带括号尾缀的（丛书名、年份）会占住作者位，不会被换成 Unknown。
        wanted = book_filename(DEDUP_TAIL.sub("", source.stem).strip(), [])
        note = (
            "站点下载历史里对不上唯一一本，按 Unknown 占位"
            if wanted.endswith("(%s)" % UNKNOWN_AUTHOR)
            else "站点下载历史里对不上唯一一本，沿用名字里已有的括号尾缀"
        )
        return self._apply_name(rows, source, wanted, "", note)

    def _apply_name(self, rows, source: Path, wanted: str, state: str, error: str, book_url: str = "") -> str:
        """按结论改名并写回每条记录；目标名已被占用时在扩展名前追加 ``_1``、``_2`` 递增。"""
        placeholder = wanted.endswith("(%s)" % UNKNOWN_AUTHOR)
        if source.stem == wanted:
            self._mark_rows(rows, state, error, name=wanted, path=posix_path(source), book_url=book_url)
            return "unknown" if placeholder else "already"

        target = self._free_name(source, wanted)
        if target == source:
            # 上一轮已经加过序号（不带序号的名字被别的文件占着），本轮无需再动
            self._mark_rows(rows, state, error, name=source.stem, path=posix_path(source), book_url=book_url)
            return "unknown" if placeholder else "already"
        try:
            source.replace(target)
        except OSError as exc:
            self._mark_rows(rows, "failed", f"重命名失败：{exc}")
            return "failed"

        self._mark_rows(rows, state, error, name=target.stem, path=posix_path(target), book_url=book_url)
        return "unknown" if placeholder else "renamed"

    @staticmethod
    def _free_name(source: Path, wanted: str) -> Path:
        """`wanted` 没被占用就用它，占着则依次试 ``wanted_1``、``wanted_2``……直到空位。

        计数只跟着书名走：``a.pdf`` 撞名得 ``a_1.pdf``，``b.epub`` 撞名得 ``b_1.epub``，
        不会因为 ``a`` 已经编到 1 就跳去 2。改名只认完全相同的名字被占——不同扩展名的
        两本书可以并存。
        """
        stem = free_stem(source.parent, wanted, source.suffix, ignore=source)
        return source.with_name(stem + source.suffix)

    async def _metadata_name(self, row: dict, source: Path) -> str:
        """Authoritative ``标题 (作者)`` from the site, only when the record has a book link."""
        token = book_token(row.get("book_url") or "")
        if not token:
            return ""
        async with self._semaphore:
            try:
                client = await self._resolve_client(row.get("domain") or None)
                detail = await client.get_by_id(token)
            except Exception:
                # 元信息取不到就退回记录里已有的名字，不让一次 5xx 挡住改名
                return ""

        title = str(detail.get("name") or "").strip()
        if not title:
            return ""
        return book_filename(title, detail.get("authors"))

    def _mark_rows(self, rows: list[dict], state: str, error: str, name: str = "", path: str = "", book_url: str = "") -> None:
        """把同一个结论、名字、完整路径和书籍链接写到该组的每条记录上。"""
        for row in rows:
            fields = {"name_fixed": state, "error": error}
            if name:
                fields["name"] = name
            if path:
                fields["path"] = path
            if book_url:
                fields["book_url"] = book_url
            store.update_download(self.db_path, row["id"], **fields)

    @staticmethod
    def _drop_temp_file(row: dict, base) -> None:
        """Remove the ``.part`` a crashed or cancelled task left behind."""
        name = row.get("path") or ""
        if not name and row.get("name") and base is not None:
            from zlibrary_booklist_workflow import safe_filename

            name = str(Path(base) / safe_filename(row["name"] or "book"))
        if not name:
            return
        try:
            Path(name + ".part").unlink(missing_ok=True)
        except OSError:
            pass

    async def _run(self, record_id: int, link: str, name: str, subdir: str, domain, book_id: str = ""):
        state = {"done": 0, "total": 0, "rate": 0.0, "mark_at": time.monotonic(), "mark_done": 0}
        try:
            async with self._semaphore:
                self._live[record_id] = state
                store.update_download(self.db_path, record_id, status="downloading")
                try:
                    client = await self._resolve_client(domain)
                    target = resolve_download_target(client, link)
                    directory = client.download_dir
                    folder = sanitize_subdir(subdir)
                    if folder:
                        directory = directory / folder

                    if await self._quota_exhausted(client):
                        raise ZlibConfigError("当日下载配额已用尽")

                    # 同一书号已经下过就复用那个文件；同批里有任务正在下这本就先等它
                    reuse = self._reuse_path(book_id)
                    waiter = self._pending.get(book_id) if (book_id and not reuse) else None
                    if waiter is not None:
                        await waiter.wait()
                        reuse = self._reuse_path(book_id)

                    claimed = ""
                    gate = None
                    if not reuse and name:
                        claimed = free_stem(directory, strip_forbidden(name), reserved=self._reserved)
                    if book_id and claimed:
                        gate = asyncio.Event()
                        self._pending[book_id] = gate
                    try:
                        outcome = await client.download_book(
                            target,
                            dest_dir=directory,
                            final_name=claimed or name,
                            reuse_path=reuse,
                            on_progress=lambda done, total: self._progress(state, done, total),
                        )
                    finally:
                        if claimed:
                            self._reserved.discard(str(directory / claimed))
                        if gate is not None and self._pending.get(book_id) is gate:
                            self._pending.pop(book_id, None)
                            gate.set()
                    written = int(outcome.get("bytes") or 0)
                    if not outcome.get("reused"):
                        self._spend_quota()
                    landed = posix_path(outcome.get("path") or "")
                    if book_id and self._book_files_cache is not None:
                        self._book_files_cache.setdefault(book_id, landed)
                    store.update_download(
                        self.db_path,
                        record_id,
                        status="reused" if outcome.get("reused") else "done",
                        name=claimed or name,
                        path=landed,
                        bytes_done=written,
                        bytes_total=int(outcome.get("total") or written),
                        finished_at=_stamp(),
                    )
                except Exception as exc:
                    message = getattr(exc, "message", None) or str(exc)
                    store.update_download(
                        self.db_path,
                        record_id,
                        status="failed",
                        error=str(message)[:MAX_ERROR_LENGTH],
                        finished_at=_stamp(),
                    )
                finally:
                    self._live.pop(record_id, None)
        except asyncio.CancelledError:
            self._live.pop(record_id, None)
            store.update_download(
                self.db_path,
                record_id,
                status="failed",
                bytes_done=0,
                bytes_total=0,
                error="已停止下载（不保留进度）",
                finished_at=_stamp(),
            )
            raise

    @staticmethod
    def _progress(state: dict, done, total) -> None:
        """Track received bytes plus the byte rate of the most recent window."""
        state["done"] = int(done or 0)
        if total:
            state["total"] = int(total)

        now = time.monotonic()
        elapsed = now - state["mark_at"]
        if elapsed >= RATE_WINDOW_SECONDS:
            state["rate"] = round(max(0, state["done"] - state["mark_done"]) / elapsed, 1)
            state["mark_at"] = now
            state["mark_done"] = state["done"]

    async def _quota_exhausted(self, client) -> bool:
        """Read the daily quota at most once per window and count spendings locally.

        A batch of a thousand tasks must not turn into a thousand profile requests.
        """
        now = asyncio.get_running_loop().time()
        stamp, cached = self._quota
        if cached is not None and now - stamp < QUOTA_CACHE_SECONDS:
            return int(cached.get("daily_remaining") or 0) <= 0
        try:
            limits = await client.get_limits()
        except Exception:
            return False
        self._quota = (now, limits)
        return int(limits.get("daily_remaining") or 0) <= 0

    def _spend_quota(self) -> None:
        stamp, cached = self._quota
        if cached is None:
            return
        remaining = int(cached.get("daily_remaining") or 0) - 1
        self._quota = (stamp, {**cached, "daily_remaining": max(0, remaining)})

    def local_matches(self, items) -> list[str]:
        """按站点书号判定本机是否已有这本书：下载记录里 id 对得上，且那个文件还在盘上。

        记录删掉就等于没下载过，可以重新下载；别的程序下的书没有我们的记录，同样不算已下载。
        早期入队的记录没有数字书号，这类退回比 ``/book/`` 地址里的 token。
        """
        ids, tokens = self._local_markers()
        if not ids and not tokens:
            return []
        found = []
        for item in items or []:
            key = str((item or {}).get("key") or "").strip()
            if not key:
                continue
            book_id = str((item or {}).get("id") or "").strip()
            token = book_token((item or {}).get("ref") or (item or {}).get("url") or "")
            if (book_id and book_id in ids) or (token and token in tokens):
                found.append(key)
        return found

    def _local_markers(self) -> tuple[set[str], set[str]]:
        """已到手（done/reused）且文件仍在盘上的记录，按数字书号与 token 各建一套索引。"""
        ids, tokens = set(), set()
        for row in store.fetch_downloads(self.db_path, statuses=store.COMPLETED_STATUSES):
            path_text = row.get("path") or ""
            if not path_text or not Path(path_text).is_file():
                continue
            book_id = str(row.get("book_id") or "").strip()
            if book_id:
                ids.add(book_id)
            token = book_token(row.get("book_url") or "")
            if token:
                tokens.add(token)
        return ids, tokens

    async def snapshot(self) -> dict:
        records = store.fetch_downloads(self.db_path)
        for record in records:
            live = self._live.get(record["id"])
            if live:
                record["bytes_done"] = live["done"]
                record["bytes_total"] = live["total"]
                record["bytes_per_second"] = live["rate"]
        running = sum(1 for record in records if record["status"] in store.ACTIVE_STATUSES)
        return {
            "records": records,
            "running": running,
            "limit": self.limit,
            "download_dir": await self._download_dir(),
        }

    async def _download_dir(self) -> str:
        """The current target directory, or empty when no client is available yet."""
        try:
            client = await self._resolve_client(None)
        except Exception:
            return ""
        return posix_path(client.download_dir)

    async def clear_finished(self, scope: str = "") -> dict:
        """Drop finished records. ``scope='completed'`` spares the failed ones."""
        if scope == "completed":
            removed = store.clear_completed_downloads(self.db_path)
        else:
            removed = store.clear_finished_downloads(self.db_path)
        return {"removed": removed, "running": len(self._live)}

    async def wait_all(self) -> None:
        """Await every queued task; used by the tests and by shutdown."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)

    async def shutdown(self) -> None:
        """Cancel whatever is still pending; each task records its own cancellation."""
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
