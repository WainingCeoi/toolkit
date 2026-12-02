"""File Gatherer + Cache Purge: engine units and API end-to-end in tmp dirs."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from helpers import wait_for_job

from toolkit_api.jobs import JobRegistry
from toolkit_api.purgescans import PurgeScans
from toolkit_engine import gather, purge

# --- engine units ---


def test_normalize_pattern():
    assert gather.normalize_pattern("srt") == "*.srt"
    assert gather.normalize_pattern(".srt") == "*.srt"
    assert gather.normalize_pattern("*.mkv") == "*.mkv"
    assert gather.normalize_pattern("report*.pdf") == "report*.pdf"
    assert gather.normalize_pattern("   ") is None


def test_move_files_numbers_duplicates_around_an_occupied_name(tmp_path):
    tgt = tmp_path / "tgt"
    tgt.mkdir()
    (tgt / "cover_1.jpg").write_text("already there")
    files = []
    for i in range(3):
        folder = tmp_path / f"src{i}"
        folder.mkdir()
        cover = folder / "cover.jpg"
        cover.write_text(str(i))
        files.append(str(cover))

    moved, failed = gather.move_files(files, tgt)

    assert failed == []
    assert moved == ["cover.jpg"] * 3
    assert sorted(p.name for p in tgt.iterdir()) == [
        "cover.jpg",
        "cover_1.jpg",
        "cover_2.jpg",
        "cover_3.jpg",
    ]
    assert (tgt / "cover_1.jpg").read_text() == "already there"


@pytest.mark.parametrize(
    "token",
    ["*", "*.*", ".*", "?", "*.???"],
)
def test_purge_normalize_pattern_rejects_catch_alls(token):
    assert purge.normalize_pattern(token) is None


# --- File Gatherer API ---


def start_gather(client, source, target):
    return client.post(
        "/api/gather/start",
        json={"source": str(source), "target": str(target), "categories": ["Video"]},
    )


def test_gather_moves_files_and_autonumbers_duplicates(client, tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    (src / "a").mkdir(parents=True)
    (src / "b").mkdir(parents=True)
    (src / "a" / "ep1.mkv").write_bytes(b"one")
    (src / "b" / "ep2.mp4").write_bytes(b"two")
    (src / "a" / "dup.mkv").write_bytes(b"first")
    (src / "b" / "dup.mkv").write_bytes(b"second")
    (src / "a" / "notes.txt").write_text("not a video")

    resp = start_gather(client, src, tgt)
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"

    result = snap["result"]
    assert len(result["moved"]) == 4
    assert result["failed"] == []
    assert result["scan_errors"] == []
    assert result["warning"] is None
    assert result["target"] == str(tgt.resolve())

    moved_names = sorted(p.name for p in tgt.iterdir())
    assert moved_names == ["dup.mkv", "dup_1.mkv", "ep1.mkv", "ep2.mp4"]
    assert not (src / "a" / "ep1.mkv").exists()
    assert (src / "a" / "notes.txt").exists()


def test_gather_no_match_does_not_create_target(client, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "notes.txt").write_text("not a video")
    tgt = tmp_path / "tgt"

    resp = start_gather(client, src, tgt)
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["moved"] == []
    assert snap["result"]["failed"] == []
    assert not tgt.exists()


def test_gather_cancel_keeps_partial_report(client, tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.mkv").write_bytes(b"a")
    (src / "b.mkv").write_bytes(b"b")
    tgt = tmp_path / "tgt"

    started = threading.Event()
    release = threading.Event()
    real_move = gather.shutil.move

    def pause_first_move(source, target):
        if Path(source) == src / "a.mkv":
            started.set()
            assert release.wait(3)
        return real_move(source, target)

    monkeypatch.setattr(gather.shutil, "move", pause_first_move)

    try:
        resp = start_gather(client, src, tgt)
        assert resp.status_code == 200
        job_id = resp.json()["job_id"]
        assert started.wait(3)
        cancel = client.post(f"/api/jobs/{job_id}/cancel")
        assert cancel.json() == {"cancelling": True}
    finally:
        release.set()

    snap = wait_for_job(client, job_id)
    assert snap["state"] == "cancelled"
    assert snap["result"] is not None
    assert snap["result"]["moved"] == ["a.mkv"]
    assert snap["result"]["failed"] == []
    assert snap["result"]["target"] == str(tgt.resolve())
    assert (tgt / "a.mkv").read_bytes() == b"a"
    assert not (src / "a.mkv").exists()
    assert (src / "b.mkv").read_bytes() == b"b"
    assert not (tgt / "b.mkv").exists()


def test_gather_rejects_target_inside_source(client, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    resp = start_gather(client, src, src / "inner")
    assert resp.status_code == 400
    assert resp.json()["detail"] == (
        "❌ Target must be a different folder, outside the source."
    )


def test_gather_rejects_a_case_variant_target(client, tmp_path):
    src = tmp_path / "Movies"
    src.mkdir()
    (src / "ep1.mkv").write_bytes(b"one")
    alt = tmp_path / "movies"
    if not alt.is_dir():
        pytest.skip("case-sensitive filesystem")

    resp = start_gather(client, src, alt)
    assert resp.status_code == 400
    assert resp.json()["detail"] == (
        "❌ Target must be a different folder, outside the source."
    )


def test_gather_rejects_relative_paths(client, tmp_path):
    resp = start_gather(client, "relative/src", tmp_path / "tgt")
    assert resp.status_code == 400
    assert resp.json()["detail"] == (
        "❌ Use absolute folder paths (e.g. ~/Movies or /Volumes/T7)."
    )


# --- Cache Purge API ---


def scan_purge(client, folder, patterns="*.log"):
    return client.post(
        "/api/purge/scan",
        json={"folder": str(folder), "patterns_raw": patterns},
    )


def test_purge_scan_and_delete_end_to_end(client, tmp_path):
    folder = tmp_path / "cache"
    (folder / "sub").mkdir(parents=True)
    (folder / "a.log").write_text("aaaa")
    (folder / "b.tmp").write_text("bbbb")
    (folder / "sub" / "c.log").write_text("cccc")
    (folder / "keep.txt").write_text("keep")

    resp = scan_purge(client, folder, "*.log, tmp, *")
    assert resp.status_code == 200
    body = resp.json()
    assert sorted(Path(f).name for f in body["files"]) == ["a.log", "b.tmp", "c.log"]
    assert body["total_bytes"] > 0
    assert body["errors"] == []
    assert body["rejected_tokens"] == ["*"]

    resp = client.post("/api/purge/delete", json={"scan_id": body["scan_id"]})
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert len(snap["result"]["deleted"]) == 3
    assert snap["result"]["failed"] == []
    for f in body["files"]:
        assert not Path(f).exists()
    assert (folder / "keep.txt").exists()

    # Unknown scans and reuses of a completed scan both require a new preview.
    for scan_id in (body["scan_id"], "deadbeefcafe"):
        rejected = client.post("/api/purge/delete", json={"scan_id": scan_id})
        assert rejected.status_code == 409
        assert "scan again" in rejected.json()["detail"]


def test_purge_keeps_the_scan_when_job_submission_fails(client, app_state, tmp_path):
    target = tmp_path / "a.log"
    target.write_text("junk")
    scan = scan_purge(client, tmp_path).json()
    app_state.jobs = JobRegistry(max_workers=1, max_outstanding=1)
    release = threading.Event()

    def block(_job):
        assert release.wait(3)

    blocker = app_state.jobs.submit("blocker", [], block)
    request = {"scan_id": scan["scan_id"]}
    try:
        blocked = client.post("/api/purge/delete", json=request)
        assert blocked.status_code == 503
        assert target.exists()
    finally:
        release.set()

    assert wait_for_job(client, blocker.id)["state"] == "done"
    # The terminal state can become visible just before the slot is released.
    deadline = time.monotonic() + 3
    while True:
        retry = client.post("/api/purge/delete", json=request)
        if retry.status_code != 503 or time.monotonic() >= deadline:
            break
        time.sleep(0.02)
    assert retry.status_code == 200
    result = wait_for_job(client, retry.json()["job_id"])
    assert result["state"] == "done"
    assert result["result"]["deleted"] == [str(target)]


def test_rejected_scan_keeps_its_original_eviction_age(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("toolkit_api.purgescans.time.monotonic", lambda: now[0])
    scans = PurgeScans(max_scans=2)
    oldest = scans.put("/old", ["/old/a.log"])
    now[0] = 1.0
    newer = scans.put("/new", ["/new/b.log"])
    scans.restore(oldest, scans.take(oldest))
    now[0] = 2.0
    newest = scans.put("/last", ["/last/c.log"])

    assert scans.take(oldest) is None
    assert scans.take(newer)["folder"] == "/new"
    assert scans.take(newest)["folder"] == "/last"


def test_purge_delete_ignores_a_client_supplied_file_list(client, tmp_path):
    folder = tmp_path / "cache"
    folder.mkdir()
    scanned = folder / "a.log"
    scanned.write_text("junk")
    outside = tmp_path / "secret.txt"
    outside.write_text("do not delete me")

    scan = scan_purge(client, folder).json()
    assert [Path(f).name for f in scan["files"]] == [scanned.name]

    resp = client.post(
        "/api/purge/delete",
        json={"scan_id": scan["scan_id"], "folder": "/", "files": [str(outside)]},
    )
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert outside.exists()
    assert not scanned.exists()


def test_purge_delete_reports_per_file_failures(client, tmp_path, monkeypatch):
    folder = tmp_path / "cache"
    folder.mkdir()
    good = folder / "a.log"
    bad = folder / "b.log"
    good.write_text("a")
    bad.write_text("b")

    scan = scan_purge(client, folder).json()

    real_unlink = Path.unlink

    def flaky_unlink(self, *args, **kwargs):
        if self.name == "b.log":
            raise PermissionError("locked")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)

    resp = client.post("/api/purge/delete", json={"scan_id": scan["scan_id"]})
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["deleted"] == [str(good)]
    assert snap["result"]["failed"] == [{"name": "b.log", "error": "locked"}]


def test_gather_reports_per_file_move_failures(client, tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.mkv").write_bytes(b"a")
    (src / "b.mkv").write_bytes(b"b")
    tgt = tmp_path / "tgt"

    import shutil as _shutil

    real_move = _shutil.move

    def flaky_move(source, dest, *args, **kwargs):
        if Path(source).name == "b.mkv":
            raise OSError("cross-device link failed")
        return real_move(source, dest, *args, **kwargs)

    monkeypatch.setattr(gather.shutil, "move", flaky_move)

    resp = start_gather(client, src, tgt)
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["moved"] == ["a.mkv"]
    assert snap["result"]["failed"] == [
        {"name": "b.mkv", "error": "cross-device link failed"}
    ]


def test_purge_delete_cancel_reports_every_file_it_removed(
    client, tmp_path, monkeypatch
):
    paths = [tmp_path / f"f{i:02d}.log" for i in range(40)]
    for path in paths:
        path.write_text("x")
    scan = scan_purge(client, tmp_path).json()

    started = threading.Event()
    release = threading.Event()
    real_unlink = Path.unlink

    def pause_first_unlink(self, *args, **kwargs):
        if self == paths[0]:
            started.set()
            assert release.wait(3)
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", pause_first_unlink)
    try:
        resp = client.post("/api/purge/delete", json={"scan_id": scan["scan_id"]})
        assert resp.status_code == 200
        job_id = resp.json()["job_id"]
        assert started.wait(3)
        cancel = client.post(f"/api/jobs/{job_id}/cancel")
        assert cancel.json() == {"cancelling": True}
    finally:
        release.set()

    snap = wait_for_job(client, job_id)
    assert snap["state"] == "cancelled"
    assert snap["result"] is not None
    assert snap["result"]["failed"] == []
    gone = [str(path) for path in paths if not path.exists()]
    assert 0 < len(gone) < len(paths)
    assert sorted(snap["result"]["deleted"]) == sorted(gone)


def test_purge_scan_rejects_a_malformed_bracket_pattern(client, tmp_path):
    resp = scan_purge(client, tmp_path, "*.[abc")
    assert resp.status_code == 400
    assert resp.json()["detail"].startswith("❌ Invalid pattern:")


def test_gather_presets_cover_the_shared_file_type_table(client, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "disc.m2ts").write_bytes(b"x")  # The video preset used to omit this format.
    tgt = tmp_path / "tgt"

    resp = start_gather(client, src, tgt)
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["moved"] == ["disc.m2ts"]


def test_purge_scan_rejects_catch_all_only_patterns(client, tmp_path):
    resp = scan_purge(client, tmp_path, "* *.* ?")
    assert resp.status_code == 400
    assert resp.json()["detail"] == "❌ Enter at least one extension / pattern."
