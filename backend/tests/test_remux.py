"""Remux Processor: engine command-builder units + router validation tests."""

from __future__ import annotations

import threading
from contextlib import nullcontext
from pathlib import Path

from helpers import wait_for_job

from toolkit_engine import remux


def start_payload(**overrides):
    payload = {
        "selected": ["/abs/a.mkv"],
        "include_video": True,
        "video_index": 0,
        "multi_audio": False,
        "audio_value": "0",
        "include_subtitle": True,
        "subtitle_index": 0,
        "sub_lang": "chi",
        "use_external_sub": False,
        "external_sub_map": {},
        "out_folder": "/abs/out",
        "max_workers": 2,
    }
    payload.update(overrides)
    return payload


def test_build_ffmpeg_cmd_copies_and_tags_subtitle():
    cmd = remux.build_ffmpeg_cmd(
        "in.mkv",
        None,
        "out.mkv",
        {"video": 1, "audio": [2], "subtitle": 3},
        "chi",
    )
    assert [cmd[i + 1] for i, flag in enumerate(cmd) if flag == "-map"] == [
        "0:v:1",
        "0:a:2",
        "0:s:3",
    ]
    assert "copy" in cmd
    joined = " ".join(cmd)
    assert "title=in" in joined
    assert "language=chi" in joined


def test_subtitles_match_by_stem_with_none_case(client, tmp_path):
    vid_dir = tmp_path / "vids"
    sub_dir = tmp_path / "subs"
    vid_dir.mkdir()
    sub_dir.mkdir()
    a = vid_dir / "show.e01.mkv"
    b = vid_dir / "show.e02.mkv"
    a.write_bytes(b"")
    b.write_bytes(b"")
    sub = sub_dir / "show.e01.srt"
    sub.write_text("1")
    (sub_dir / "notes.txt").write_text("not a subtitle")
    resp = client.post(
        "/api/remux/subtitles",
        json={"sub_folder": str(sub_dir), "selected": [str(a), str(b)]},
    )
    assert resp.status_code == 200
    assert resp.json()["matches"] == [
        {"video": str(a), "subtitle": str(sub)},
        {"video": str(b), "subtitle": None},
    ]


def test_start_rejects_output_overwriting_input(client, tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda cmd: "/opt/fake/ffmpeg")
    # If validation regresses, the job still only calls an external test double.
    monkeypatch.setattr(remux, "FfmpegProgress", lambda _cmd: None)
    video = tmp_path / "A.mkv"
    video.write_bytes(b"original video")
    resp = client.post(
        "/api/remux/start",
        json=start_payload(selected=[str(video)], out_folder=str(tmp_path)),
    )
    assert resp.status_code == 400
    assert video.read_bytes() == b"original video"


def test_start_runs_batch_and_reports_results(client, tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda cmd: "/opt/fake/ffmpeg")

    class FakeFfmpegProgress:
        def __init__(self, cmd):
            self.cmd = cmd
            self.process = nullcontext()

        def run_command_with_progress(self):
            yield 0
            source = Path(self.cmd[self.cmd.index("-i") + 1])
            if source.name == "bad.mkv":
                raise RuntimeError("boom")
            Path(self.cmd[-2]).write_bytes(b"remuxed " + source.read_bytes())
            yield 100

    monkeypatch.setattr(remux, "FfmpegProgress", FakeFfmpegProgress)
    (tmp_path / "good.mkv").write_bytes(b"source video")
    (tmp_path / "bad.mkv").touch()
    out_dir = tmp_path / "out"
    resp = client.post(
        "/api/remux/start",
        json=start_payload(
            selected=[str(tmp_path / "good.mkv"), str(tmp_path / "bad.mkv")],
            out_folder=str(out_dir),
        ),
    )
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["total"] == 2
    assert snap["result"]["successful"] == 1
    assert snap["result"]["failed"] == [{"title": "bad.mkv", "error": "boom"}]
    assert snap["result"]["out_folder"] == str(out_dir)
    states = {item["name"]: item["state"] for item in snap["items"]}
    assert states == {"good.mkv": "done", "bad.mkv": "failed"}
    assert (out_dir / "good.mkv").read_bytes() == b"remuxed source video"


def test_start_cancel_keeps_partial_report(client, app_state, tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda cmd: "/opt/fake/ffmpeg")

    started = threading.Event()
    release = threading.Event()

    def fake_run_remux_task(task, progress_state, lock, ff_registry=None):
        title = Path(task["input_video"]).name
        Path(task["output_video"]).write_bytes(b"finished video")
        started.set()
        release.wait(3.0)
        with lock:
            progress_state[task["task_id"]] = 100.0
        return {
            "task_id": task["task_id"],
            "title": title,
            "success": True,
            "error": None,
        }

    monkeypatch.setattr(remux, "run_remux_task", fake_run_remux_task)

    (tmp_path / "a.mkv").write_bytes(b"")  # start only accepts real local files
    out_dir = tmp_path / "out"
    resp = client.post(
        "/api/remux/start",
        json=start_payload(
            selected=[str(tmp_path / "a.mkv")],
            out_folder=str(out_dir),
        ),
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    assert started.wait(3.0)
    assert app_state.jobs.cancel(job_id)
    release.set()

    snap = wait_for_job(client, job_id)
    assert snap["state"] == "cancelled"
    assert snap["result"] is not None
    assert (out_dir / "a.mkv").read_bytes() == b"finished video"
    assert snap["result"]["total"] == 1
    assert snap["result"]["successful"] == 1
    assert snap["result"]["out_folder"] == str(out_dir)


def test_start_cancel_reports_killed_tasks_as_cancelled(
    client, app_state, tmp_path, monkeypatch
):
    monkeypatch.setattr("shutil.which", lambda cmd: "/opt/fake/ffmpeg")

    started = threading.Event()
    quit_called = threading.Event()

    class FakeFfmpeg:
        def quit(self):
            quit_called.set()

    def fake_run_remux_task(task, progress_state, lock, ff_registry=None):
        title = Path(task["input_video"]).name
        Path(task["output_video"]).write_bytes(b"half a file")
        with lock:
            ff_registry[task["task_id"]] = FakeFfmpeg()
        started.set()
        quit_called.wait(3.0)
        with lock:
            ff_registry.pop(task["task_id"], None)
        # What ffmpeg_progress_yield raises once quit() has nulled its handle.
        return {
            "task_id": task["task_id"],
            "title": title,
            "success": False,
            "error": "'NoneType' object has no attribute 'poll'",
        }

    monkeypatch.setattr(remux, "run_remux_task", fake_run_remux_task)

    for name in ("a.mkv", "b.mkv"):
        (tmp_path / name).write_bytes(b"")  # start only accepts real local files
    out_dir = tmp_path / "out"
    resp = client.post(
        "/api/remux/start",
        json=start_payload(
            selected=[str(tmp_path / "a.mkv"), str(tmp_path / "b.mkv")],
            out_folder=str(out_dir),
            max_workers=1,
        ),
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    assert started.wait(3.0)
    assert app_state.jobs.cancel(job_id)

    snap = wait_for_job(client, job_id)
    assert snap["state"] == "cancelled"
    assert snap["result"]["failed"] == []
    assert snap["result"]["total"] == 0
    # The killed task and the one that never started both fall back to pending.
    assert [item["state"] for item in snap["items"]] == ["pending", "pending"]
    assert not (out_dir / "a.mkv").exists()
