"""File Gatherer + Cache Purge: engine units and API end-to-end in tmp dirs."""

from __future__ import annotations

import threading
from pathlib import Path

from helpers import wait_for_job

from toolkit_engine import gather

# --- File Gatherer API ---


def start_gather(client, source, target):
    return client.post(
        "/api/gather/start",
        json={"source": str(source), "target": str(target), "categories": ["Video"]},
    )


def test_gather_moves_files_and_autonumbers_duplicates(client, tmp_path):
    src = tmp_path / "src"
    tgt = tmp_path / "tgt"
    tgt.mkdir()
    (tgt / "dup_1.mkv").write_bytes(b"already here")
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
    assert moved_names == ["dup.mkv", "dup_1.mkv", "dup_2.mkv", "ep1.mkv", "ep2.mp4"]
    assert (tgt / "dup_1.mkv").read_bytes() == b"already here"
    assert {(tgt / name).read_bytes() for name in ("dup.mkv", "dup_2.mkv")} == {
        b"first",
        b"second",
    }
    assert not (src / "a" / "ep1.mkv").exists()
    assert (src / "a" / "notes.txt").exists()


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
    original = src / "movie.mkv"
    original.write_bytes(b"original")
    resp = start_gather(client, src, src / "inner")
    assert resp.status_code == 400
    assert original.read_bytes() == b"original"
    assert not (src / "inner").exists()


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

    assert (
        client.post("/api/purge/delete", json={"scan_id": body["scan_id"]}).status_code
        == 409
    )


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


def test_purge_scan_rejects_catch_all_only_patterns(client, tmp_path):
    resp = scan_purge(client, tmp_path, "*")
    assert resp.status_code == 400
    assert "scan_id" not in resp.json()
