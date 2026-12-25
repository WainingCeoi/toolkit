"""Local API access and job cancellation."""

from __future__ import annotations

import threading
import time

from fastapi.testclient import TestClient

from toolkit_api.jobs import FINISHED_STATES, JobRegistry
from toolkit_api.main import create_app


def _wait_finished(reg: JobRegistry, job_id: str, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = reg.get(job_id)
        if job is not None and job.state in FINISHED_STATES:
            return job
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish")


def test_remote_clients_cannot_use_a_local_host_header(app_state):
    with TestClient(
        create_app(state=app_state),
        base_url="http://127.0.0.1:8000",
        client=("192.0.2.10", 50000),
    ) as remote:
        assert remote.get("/api/health").status_code == 403
        assert remote.get("/sub/example").status_code == 403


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
