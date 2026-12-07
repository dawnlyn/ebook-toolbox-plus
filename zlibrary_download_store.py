"""SQLite record of the files this tool downloaded to disk.

One row per download task: the site link it came from, the resolved local path
including the extension, the byte counters and the timestamps. Live progress is
not written per chunk; the download manager keeps it in memory and flushes only
state transitions here, so a hundred parallel tasks still mean three writes each.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

DOWNLOAD_DB_FILENAME = "downloads.sqlite3"
DOWNLOAD_DB_ROOT = Path(__file__).resolve().parent / "output"

ACTIVE_STATUSES = ("queued", "downloading")
COMPLETED_STATUSES = ("done", "reused")
FINISHED_STATUSES = ("done", "reused", "failed")

_COLUMNS = (
    "name",
    "link",
    "path",
    "domain",
    "status",
    "bytes_done",
    "bytes_total",
    "error",
    "created_at",
    "finished_at",
    "book_url",
    "name_fixed",
    "book_id",
    "title",
    "authors",
)

# 数字列必须有数字默认值，否则未上报过进度的记录会存成空串
_DEFAULTS = {"bytes_done": 0, "bytes_total": 0}

# 旧库缺少的列按此补齐；名称与类型都来自本文件，不接受外部输入
_ADDED_COLUMNS = (
    ("book_url", "TEXT NOT NULL DEFAULT ''"),
    ("name_fixed", "TEXT NOT NULL DEFAULT ''"),
    ("book_id", "TEXT NOT NULL DEFAULT ''"),
    ("title", "TEXT NOT NULL DEFAULT ''"),
    ("authors", "TEXT NOT NULL DEFAULT ''"),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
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
    finished_at TEXT NOT NULL DEFAULT '',
    book_url TEXT NOT NULL DEFAULT '',
    name_fixed TEXT NOT NULL DEFAULT ''
);
"""


def get_download_db_path(root_dir: Path | str | None = None) -> Path:
    return Path(root_dir or DOWNLOAD_DB_ROOT) / DOWNLOAD_DB_FILENAME


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    present = {row["name"] for row in conn.execute("PRAGMA table_info(downloads)")}
    for name, declaration in _ADDED_COLUMNS:
        if name not in present:
            conn.execute(f"ALTER TABLE downloads ADD COLUMN {name} {declaration}")
    conn.commit()
    return conn


def insert_download(db_path: Path | str, **fields) -> int:
    """Add one queued record and return its id."""
    path = Path(db_path)
    values = {key: fields.get(key, _DEFAULTS.get(key, "")) for key in _COLUMNS}
    columns = ", ".join(_COLUMNS)
    marks = ", ".join(":%s" % key for key in _COLUMNS)
    with closing(_connect(path)) as conn:
        cursor = conn.execute("INSERT INTO downloads (%s) VALUES (%s)" % (columns, marks), values)
        conn.commit()
        return int(cursor.lastrowid)


def update_download(db_path: Path | str, record_id: int, **fields) -> None:
    """Set the given columns of one record; unknown keys are ignored."""
    path = Path(db_path)
    values = {key: value for key, value in fields.items() if key in _COLUMNS}
    if not values:
        return
    assignments = ", ".join("%s = :%s" % (key, key) for key in values)
    values["id"] = record_id
    with closing(_connect(path)) as conn:
        conn.execute("UPDATE downloads SET %s WHERE id = :id" % assignments, values)
        conn.commit()


def fetch_downloads(db_path: Path | str, *, statuses: tuple[str, ...] | None = None) -> list[dict]:
    """Return every record oldest first; optionally filtered by status."""
    path = Path(db_path)
    query = "SELECT * FROM downloads"
    args: list = []
    if statuses:
        query += " WHERE status IN (%s)" % ", ".join("?" for _ in statuses)
        args = list(statuses)
    query += " ORDER BY id"
    with closing(_connect(path)) as conn:
        return [dict(row) for row in conn.execute(query, args).fetchall()]


def clear_finished_downloads(db_path: Path | str) -> int:
    """Drop every record that is not running and return how many were removed."""
    path = Path(db_path)
    marks = ", ".join("?" for _ in ACTIVE_STATUSES)
    with closing(_connect(path)) as conn:
        cursor = conn.execute("DELETE FROM downloads WHERE status NOT IN (%s)" % marks, ACTIVE_STATUSES)
        conn.commit()
        return int(cursor.rowcount or 0)


def clear_completed_downloads(db_path: Path | str) -> int:
    """Drop only the records that finished successfully; failed ones stay for a retry."""
    path = Path(db_path)
    marks = ", ".join("?" for _ in COMPLETED_STATUSES)
    with closing(_connect(path)) as conn:
        cursor = conn.execute("DELETE FROM downloads WHERE status IN (%s)" % marks, COMPLETED_STATUSES)
        conn.commit()
        return int(cursor.rowcount or 0)


def reset_name_marks(db_path: Path | str) -> int:
    """Clear every name-fixed verdict so the next run re-checks all records."""
    path = Path(db_path)
    with closing(_connect(path)) as conn:
        cursor = conn.execute("UPDATE downloads SET name_fixed = '', error = '' WHERE name_fixed != ''")
        conn.commit()
        return int(cursor.rowcount or 0)


def count_active_downloads(db_path: Path | str) -> int:
    path = Path(db_path)
    marks = ", ".join("?" for _ in ACTIVE_STATUSES)
    with closing(_connect(path)) as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM downloads WHERE status IN (%s)" % marks, ACTIVE_STATUSES).fetchone()
    return int(row["n"]) if row else 0
