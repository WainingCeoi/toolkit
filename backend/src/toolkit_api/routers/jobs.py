"""Job status, SSE progress streams, cancellation, and artifact downloads."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from sse_starlette.sse import EventSourceResponse

from ..deps import ArtifactsDep, JobsDep
from ..jobs import FINISHED_STATES
from ..schemas import JobOut

router = APIRouter(tags=["jobs"])


@router.get("/jobs/{job_id}", response_model=JobOut, response_model_exclude_unset=True)
def job_status(job_id: str, jobs: JobsDep) -> dict:
    """Read a job's state, progress, and result.

    Poll the job_id from a start response until done, failed, or cancelled.
    A done batch can have individual failures. When present, result.artifact_id
    identifies a file available from GET /artifacts/{artifact_id}.
    """
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job id.")
    return job.snapshot()


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, jobs: JobsDep) -> EventSourceResponse:
    """Stream job updates as server-sent events.

    Each progress event carries a changed job snapshot. A final done event
    carries the terminal state and closes the stream.
    """
    if jobs.get(job_id) is None:
        raise HTTPException(status_code=404, detail="Unknown job id.")

    async def gen():
        last = None
        while True:
            job = jobs.get(job_id)
            if job is None:  # evicted mid-stream
                yield {
                    "event": "done",
                    "data": json.dumps(
                        {
                            "state": "failed",
                            "items": [],
                            "message": "",
                            "error": "This job is no longer available.",
                        }
                    ),
                }
                return
            snap = job.snapshot()
            payload = json.dumps(snap)
            if snap["state"] in FINISHED_STATES:
                yield {"event": "done", "data": payload}
                return
            if payload != last:
                yield {"event": "progress", "data": payload}
                last = payload
            await asyncio.sleep(0.3)

    return EventSourceResponse(gen())


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, jobs: JobsDep) -> dict:
    """Request cancellation of a running job.

    Workers stop cooperatively. Poll the job to see its final state.
    Files already written or deleted and Git commits persist.
    """
    if jobs.get(job_id) is None:
        raise HTTPException(status_code=404, detail="Unknown job id.")
    return {"cancelling": jobs.cancel(job_id)}


@router.get("/artifacts/{artifact_id}")
def download_artifact(artifact_id: str, artifacts: ArtifactsDep) -> FileResponse:
    """Download a file produced by a Toolkit operation.

    Supply the artifact_id from a job result or web image capture. The backend
    clears artifacts on shutdown and can expire them after six idle hours.
    """
    meta = artifacts.get(artifact_id)
    if meta is None or not meta["path"].is_file():
        raise HTTPException(status_code=404, detail="Unknown or expired artifact.")
    return FileResponse(
        meta["path"], filename=meta["filename"], media_type=meta["media_type"]
    )
