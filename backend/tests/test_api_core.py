"""Core web-layer behavior: manifest, health, jobs lifecycle, SSE, artifacts."""

from __future__ import annotations

import threading
import time

from helpers import wait_for_job

from toolkit_api.jobs import (
    FINISHED_STATES,
    JobRegistry,
)
from toolkit_api.main import create_app


def test_job_lifecycle_success(client, app_state):
    def worker(job):
        job.update_item(0, pct=100, state="done")
        return {"moved": 1}

    job = app_state.jobs.submit("test-tool", ["item-a"], worker)
    snap = wait_for_job(client, job.id)
    assert snap["state"] == "done"
    assert snap["result"] == {"moved": 1}
    assert snap["items"][0]["state"] == "done"


def test_job_failure_surfaces_error(client, app_state):
    def worker(job):
        raise RuntimeError("boom")

    job = app_state.jobs.submit("test-tool", ["item-a"], worker)
    snap = wait_for_job(client, job.id)
    assert snap["state"] == "failed"
    assert "boom" in snap["error"]


def test_job_cancel_stops_between_items(client, app_state):
    def worker(job):
        for _ in range(50):
            if job.cancelled:
                return None
            time.sleep(0.05)
        return {"finished": True}

    job = app_state.jobs.submit("test-tool", ["slow"], worker)
    resp = client.post(f"/api/jobs/{job.id}/cancel")
    assert resp.json() == {"cancelling": True}
    snap = wait_for_job(client, job.id)
    assert snap["state"] == "cancelled"


def _wait_finished(reg, job_id, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = reg.get(job_id)
        if job is not None and job.state in FINISHED_STATES:
            return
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
    reg.submit("blocker", [], lambda job: release.wait(3.0) or {})

    queued = reg.submit("queued", [], lambda job: started.set() or {})
    assert reg.cancel(queued.id) is True
    release.set()

    _wait_finished(reg, queued.id)
    assert reg.get(queued.id).state == "cancelled"
    assert not started.is_set(), "a cancelled-while-queued worker still ran"
