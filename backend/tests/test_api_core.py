"""Job cancellation and execution."""

from __future__ import annotations

import threading
import time

from toolkit_api.jobs import FINISHED_STATES, JobRegistry


def _wait_finished(reg: JobRegistry, job_id: str, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = reg.get(job_id)
        if job is not None and job.state in FINISHED_STATES:
            return job
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish")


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
