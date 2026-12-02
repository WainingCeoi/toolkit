"""Photos Library Filter: engine against a synthetic library, then the API."""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from helpers import wait_for_job

from toolkit_engine import photofilter as pf

RULES = [
    "# comment",
    "",
    ".DS_Store",
    "database/search/",
    "database/*.lock",
    "resources/derivatives/",
    "private/**/caches/",
    "/top.txt",
]


def make_photos_db(path, assets):
    """assets: list of (uuid, directory, filename, adjustment_ts_or_None)."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute(
            "CREATE TABLE ZASSET (Z_PK INTEGER PRIMARY KEY, ZUUID TEXT, "
            "ZDIRECTORY TEXT, ZFILENAME TEXT, ZADJUSTMENTTIMESTAMP REAL)"
        )
        c.executemany(
            "INSERT INTO ZASSET (ZUUID, ZDIRECTORY, ZFILENAME, ZADJUSTMENTTIMESTAMP) "
            "VALUES (?,?,?,?)",
            assets,
        )
        c.commit()
    # SQLite drops -wal/-shm at close; the -wal sibling makes the planner snapshot.
    for sidecar in ("-wal", "-shm"):
        Path(str(path) + sidecar).touch()


def touch(root, rel, data=b"x"):
    p = Path(root, rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def query_one(db, sql, query="mode=ro"):
    with closing(sqlite3.connect(f"file:{db}?{query}", uri=True)) as c:
        return c.execute(sql).fetchone()[0]


def xattr_set(path, name, value):
    subprocess.run(["xattr", "-w", name, value, str(path)], check=True)


def xattr_get(path, name):
    out = subprocess.run(
        ["xattr", "-p", name, str(path)], capture_output=True, text=True
    )
    return out.stdout.strip()


def build_src(tmp):
    src = Path(tmp, "Src.photoslibrary")
    make_photos_db(
        src / "database" / "Photos.sqlite",
        [("AAAA-1", "A", "AAAA-1.heic", None), ("BBBB-2", "B", "BBBB-2.heic", 1.0)],
    )
    touch(src, "originals/A/AAAA-1.heic", b"orig-a")
    touch(src, "originals/B/BBBB-2.heic", b"orig-b")
    touch(src, "resources/renders/B/BBBB-2.plist", b"recipe")
    touch(src, "resources/derivatives/A/AAAA-1_1_105_c.jpeg", b"thumb")
    touch(src, "database/search/leo.sqlite")
    touch(src, ".DS_Store")
    return src


# --- plan / snapshot ---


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


# --- run ---


def test_xattr_change_without_mtime_change_is_recopied(tmp_path):
    src, dest = build_src(tmp_path), tmp_path / "Dest.photoslibrary"
    pf.run(src, dest, pf.compile_rules(RULES))
    time.sleep(0.01)
    f = src / "originals/B/BBBB-2.heic"
    xattr_set(f, "com.apple.assetsd.favorite", "1")

    r = pf.run(src, dest, pf.compile_rules(RULES))

    assert (r.copied, r.skipped) == (1, 2)
    assert xattr_get(
        dest / "originals/B/BBBB-2.heic", "com.apple.assetsd.favorite"
    ) == ("1")


def test_verify_reports_missing_original(tmp_path):
    src = build_src(tmp_path)
    (src / "originals/A/AAAA-1.heic").unlink()

    r = pf.run(src, tmp_path / "Dest.photoslibrary", pf.compile_rules(RULES))

    assert len(r.problems) == 1
    assert "originals/A/AAAA-1.heic" in r.problems[0]


def test_an_unreadable_source_dir_is_reported_and_spares_the_mirror(tmp_path):
    # scandir-rs omits a directory it cannot open and reports no error for it.
    src, dest = build_src(tmp_path), tmp_path / "Dest.photoslibrary"
    pf.run(src, dest, pf.compile_rules(RULES))
    os.chmod(src / "originals/A", 0)
    try:
        r = pf.run(src, dest, pf.compile_rules(RULES))
    finally:
        os.chmod(src / "originals/A", 0o755)

    assert "unreadable directory: originals/A" in r.errors
    assert "delete skipped: the scan of SRC was incomplete" in r.errors
    assert r.deleted == []
    assert (dest / "originals/A/AAAA-1.heic").exists()


def test_run_refuses_destination_directory_symlinks(tmp_path):
    src, dest = build_src(tmp_path), tmp_path / "Dest.photoslibrary"
    elsewhere = tmp_path / "elsewhere"
    original = touch(elsewhere, "AAAA-1.heic", b"keep this unrelated file")
    link = dest / "originals/A"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(elsewhere, target_is_directory=True)

    with pytest.raises(pf.PhotoFilterError, match="symlink"):
        pf.run(src, dest, pf.compile_rules(RULES))

    assert original.read_bytes() == b"keep this unrelated file"
    assert link.is_symlink()
    assert not (dest / "resources").exists()


# --- API ---


def test_photofilter_dry_run_then_run_end_to_end(client, tmp_path):
    src = build_src(tmp_path)
    dest = tmp_path / "Dest.photoslibrary"
    old = touch(dest, "resources/derivatives/stale.jpeg")
    body = {"source": str(src), "dest": str(dest), "rules": "\n".join(RULES)}

    def submit(action):
        response = client.post(f"/api/photofilter/{action}", json=body)
        job = wait_for_job(client, response.json()["job_id"])
        assert job["state"] == "done", job
        return job["result"]

    submit("dry-run")
    assert old.exists() and not (dest / "originals").exists()

    first = submit("run")
    assert (dest / "originals/A/AAAA-1.heic").read_bytes() == b"orig-a"
    assert first["deleted"] == ["resources/derivatives/stale.jpeg"]
    assert not old.exists()
    assert (
        query_one(dest / "database/Photos.sqlite", "SELECT count(*) FROM ZASSET") == 2
    )
    assert first["errors"] == []

    second = submit("run")
    assert (second["copied"], second["skipped"], second["deleted"]) == (0, 3, [])


def test_photofilter_uses_the_shipped_rules_when_none_are_sent(client, tmp_path):
    src = build_src(tmp_path)
    dest = tmp_path / "Dest.photoslibrary"

    resp = client.post(
        "/api/photofilter/run", json={"source": str(src), "dest": str(dest)}
    )
    snap = wait_for_job(client, resp.json()["job_id"])

    assert snap["state"] == "done"
    assert (dest / "originals/A/AAAA-1.heic").read_bytes() == b"orig-a"
    assert not (dest / "resources/derivatives/A/AAAA-1_1_105_c.jpeg").exists()
    assert (dest / "resources/renders/B/BBBB-2.plist").exists()

    # An empty rules string is a choice -- exclude nothing -- not an omission.
    resp = client.post(
        "/api/photofilter/run",
        json={"source": str(src), "dest": str(dest), "rules": ""},
    )
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["rules"] == []
    assert (dest / "resources/derivatives/A/AAAA-1_1_105_c.jpeg").exists()


def test_photofilter_refuses_unsafe_paths_before_starting(client, tmp_path):
    parent = tmp_path / "Parent.photoslibrary"
    src = build_src(parent)
    originals = {p: p.read_bytes() for p in src.rglob("*") if p.is_file()}
    dest = src / "inner.photoslibrary"
    response = client.post(
        "/api/photofilter/run", json={"source": str(src), "dest": str(dest)}
    )
    assert response.status_code == 400
    assert not dest.exists()

    response = client.post(
        "/api/photofilter/run", json={"source": str(src), "dest": str(parent)}
    )
    assert response.status_code == 400
    assert {p: p.read_bytes() for p in originals} == originals


def test_photofilter_cancel_keeps_the_partial_report(
    client, app_state, tmp_path, monkeypatch
):
    src = build_src(tmp_path)
    dest = tmp_path / "Dest.photoslibrary"
    started = threading.Event()
    release = threading.Event()
    real_run = pf.run

    def slow_run(source, target, rules, dry_run=False, on_progress=None):
        def gate(phase, done, total):
            if phase == "copy" and done == 1:
                started.set()
                release.wait(3.0)
            return on_progress(phase, done, total)

        return real_run(source, target, rules, dry_run, gate)

    monkeypatch.setattr(pf, "run", slow_run)

    resp = client.post(
        "/api/photofilter/run", json={"source": str(src), "dest": str(dest)}
    )
    job_id = resp.json()["job_id"]
    assert started.wait(3.0)
    assert app_state.jobs.cancel(job_id)
    release.set()

    snap = wait_for_job(client, job_id)
    assert snap["state"] == "cancelled"
    assert snap["result"]["copied"] == 1
    assert snap["result"]["verify"]["ran"] is False
    assert (dest / "originals/A/AAAA-1.heic").read_bytes() == b"orig-a"
    assert not (dest / "originals/B/BBBB-2.heic").exists()
    assert not (dest / "database/Photos.sqlite").exists()


def test_photofilter_refuses_a_second_writer_on_the_same_destination(
    client, app_state, tmp_path, monkeypatch
):
    src = build_src(tmp_path)
    dest = tmp_path / "Dest.photoslibrary"
    started = threading.Event()
    release = threading.Event()

    real_run = pf.run

    def blocking_run(*args, **kwargs):
        started.set()
        release.wait(3.0)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(pf, "run", blocking_run)
    body = {"source": str(src), "dest": str(dest)}

    first = client.post("/api/photofilter/run", json=body).json()["job_id"]
    assert started.wait(3.0)
    second = client.post("/api/photofilter/run", json=body).json()["job_id"]
    try:
        result = wait_for_job(client, second)
        assert result["state"] == "failed"
        assert "already writing" in result["error"]
    finally:
        release.set()
    assert wait_for_job(client, first)["state"] == "done"
