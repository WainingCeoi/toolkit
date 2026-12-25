"""Remux jobs run through the API with only the FFmpeg process replaced."""

import threading
from contextlib import nullcontext
from pathlib import Path

import pytest
from helpers import wait_for_job

from toolkit_engine import remux


@pytest.fixture
def start_remux(client, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda cmd: "/opt/fake/ffmpeg")

    def start(videos, output, ffmpeg, **options):
        monkeypatch.setattr(remux, "FfmpegProgress", ffmpeg)
        return client.post(
            "/api/remux/start",
            json={
                "selected": [str(path) for path in videos],
                "out_folder": str(output),
                **options,
            },
        )

    return start


def test_start_rejects_output_overwriting_input(start_remux, tmp_path):
    video = tmp_path / "A.mkv"
    video.write_bytes(b"original video")
    resp = start_remux([video], tmp_path, lambda cmd: None)
    assert resp.status_code == 400
    assert video.read_bytes() == b"original video"


def test_batch_copies_selected_tracks_and_reports_each_result(
    start_remux, tmp_path, client
):
    commands = {}

    class FakeFfmpeg:
        def __init__(self, cmd):
            self.cmd = cmd
            self.process = nullcontext()

        def run_command_with_progress(self):
            yield 0
            source = Path(self.cmd[self.cmd.index("-i") + 1])
            commands[source.name] = self.cmd
            if source.name == "bad.mkv":
                raise RuntimeError("boom")
            Path(self.cmd[-2]).write_bytes(b"remuxed " + source.read_bytes())
            yield 100

    good, bad, out = tmp_path / "good.mkv", tmp_path / "bad.mkv", tmp_path / "out"
    good.write_bytes(b"source video")
    bad.touch()
    resp = start_remux(
        [good, bad], out, FakeFfmpeg, video_index=1, audio_value="2", subtitle_index=3
    )
    assert resp.status_code == 200
    snap = wait_for_job(client, resp.json()["job_id"])
    assert snap["state"] == "done"
    assert snap["result"]["total"] == 2
    assert snap["result"]["successful"] == 1
    assert snap["result"]["failed"] == [{"title": "bad.mkv", "error": "boom"}]
    assert snap["result"]["out_folder"] == str(out)
    states = {item["name"]: item["state"] for item in snap["items"]}
    assert states == {"good.mkv": "done", "bad.mkv": "failed"}
    assert (out / "good.mkv").read_bytes() == b"remuxed source video"
    cmd = commands["good.mkv"]
    assert [cmd[i + 1] for i, flag in enumerate(cmd) if flag == "-map"] == [
        "0:v:1",
        "0:a:2",
        "0:s:3",
    ]
    assert {"copy", "title=good", "language=chi"} <= set(cmd)


def test_start_cancel_reports_killed_tasks_as_cancelled(start_remux, client, tmp_path):
    started = threading.Event()
    quit_called = threading.Event()

    class BlockingFfmpeg:
        def __init__(self, cmd):
            self.output = Path(cmd[-2])
            self.process = nullcontext()

        def run_command_with_progress(self):
            yield 0
            self.output.write_bytes(b"half a file")
            started.set()
            quit_called.wait(3.0)
            # The progress library loses its process handle on quit().
            raise AttributeError("'NoneType' object has no attribute 'poll'")

        def quit(self):
            quit_called.set()

    videos = [tmp_path / "a.mkv", tmp_path / "b.mkv"]
    for video in videos:
        video.touch()
    out = tmp_path / "out"
    resp = start_remux(videos, out, BlockingFfmpeg, max_workers=1)
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    assert started.wait(3.0)
    client.post(f"/api/jobs/{job_id}/cancel").raise_for_status()

    snap = wait_for_job(client, job_id)
    assert quit_called.is_set()
    assert snap["state"] == "cancelled"
    assert snap["result"]["failed"] == []
    assert snap["result"]["total"] == 0
    assert [item["state"] for item in snap["items"]] == ["pending", "pending"]
    assert not any(out.iterdir())
