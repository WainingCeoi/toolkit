"""Cancellation between dependency writes through the asynchronous API."""

import shutil
import subprocess
import threading

import pytest
from helpers import wait_for_job

from toolkit_engine import depsync


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_async_apply_cancel_waits_for_write_then_skips_remaining_and_commit(
    client, tmp_path, monkeypatch
):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    original = '{"dependencies":{"x":"1.0.0"}}'
    first, second = (tmp_path / d / "package.json" for d in ("a", "b"))
    for manifest in (first, second):
        manifest.parent.mkdir()
        manifest.write_text(original)
    entered, release = threading.Event(), threading.Event()

    def relock(_folder):
        entered.set()
        assert release.wait(5)
        return True, "resolved"

    monkeypatch.setattr(depsync, "npm_latest", lambda _: ({"x": "1.1.0"}, None))
    monkeypatch.setattr(depsync, "npm_lock_refresh", relock)
    job_id = client.post(
        "/api/deps/apply/start", json={"folder": str(tmp_path), "commit": True}
    ).json()["job_id"]
    try:
        assert entered.wait(3)
        assert client.post(f"/api/jobs/{job_id}/cancel").json() == {"cancelling": True}
        assert client.get(f"/api/jobs/{job_id}").json()["state"] == "running"
    finally:
        release.set()
    snapshot = wait_for_job(client, job_id)
    assert snapshot["state"] == "cancelled"
    assert snapshot["result"]["written_total"] == 1
    assert snapshot["result"]["commits"] == []
    assert first.read_text() == original.replace("1.0.0", "1.1.0")
    assert second.read_text() == original
    assert (
        subprocess.run(
            ["git", "-C", str(tmp_path), "rev-parse", "--verify", "HEAD"],
            capture_output=True,
        ).returncode
        != 0
    )
