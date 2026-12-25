"""Core web-layer behavior: manifest, health, jobs lifecycle, SSE, artifacts."""

from __future__ import annotations

import threading
import time

from toolkit_api.jobs import (
    FINISHED_STATES,
    JobRegistry,
)
from toolkit_api.main import create_app


def _wait_finished(reg: JobRegistry, job_id: str, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = reg.get(job_id)
        if job is not None and job.state in FINISHED_STATES:
            return job
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish")


def test_disabled_tools_are_not_mounted_at_all(app_state, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TOOLKIT_DISABLED_TOOLS", "cache-purge, whatsapp, subscription")
    app = create_app(state=app_state)
    assert "/sub/{sub_id}" not in app.openapi()["paths"]
    with TestClient(app) as disabled_client:
        assert disabled_client.post("/api/purge/scan", json={}).status_code == 404
        assert disabled_client.post("/api/purge/delete", json={}).status_code == 404
        assert disabled_client.get("/api/whatsapp/chats").status_code == 404
        assert disabled_client.post("/api/remux/scan", json={}).status_code != 404


def test_cancelling_a_queued_job_stops_it_ever_running():
    reg = JobRegistry(max_workers=1)
    release = threading.Event()
    started = threading.Event()

    def block(job):
        release.wait(3.0)

    reg.submit("blocker", [], block)

    queued = reg.submit("queued", [], lambda job: started.set() or {})
    assert reg.cancel(queued.id) is True
    release.set()

    assert _wait_finished(reg, queued.id).state == "cancelled"
    assert not started.is_set(), "a cancelled-while-queued worker still ran"
