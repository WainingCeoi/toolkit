"""Photos Library Filter SQLite snapshots."""

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from toolkit_engine import photofilter as pf


def query_one(db, sql, query="mode=ro"):
    with closing(sqlite3.connect(f"file:{db}?{query}", uri=True)) as c:
        return c.execute(sql).fetchone()[0]


def test_snapshot_includes_unflushed_wal(tmp_path):
    src = tmp_path / "live.sqlite"
    with closing(sqlite3.connect(src)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE t (v)")
        writer.executemany("INSERT INTO t VALUES (?)", [(1,), (2,), (3,)])
        writer.commit()  # committed, but only in the WAL
        main_only = tmp_path / "main_only.sqlite"
        shutil.copyfile(src, main_only)
        assert not query_one(
            main_only,
            "SELECT count(*) FROM sqlite_master WHERE name='t'",
            "mode=ro&immutable=1",
        )
        dest = tmp_path / "out" / "snap.sqlite"
        dest.parent.mkdir()
        pf.snapshot_sqlite(src, dest)  # while the writer still holds it open
    assert query_one(dest, "SELECT count(*) FROM t") == 3
    assert not Path(str(dest) + "-wal").exists()
    assert not list(dest.parent.glob("*.tmp"))
