"""File Gatherer: recursively gather files by type into one target folder."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from toolkit_engine import gather

from ..deps import JobsDep
from ..jobs import Job
from ..schemas import JobStartedOut

router = APIRouter(prefix="/gather", tags=["gather"])


class GatherStartIn(BaseModel):
    source: str
    target: str
    categories: list[str] = []
    custom: str = ""


@router.post(
    "/start",
    response_model=JobStartedOut,
    openapi_extra={
        "x-toolkit-confirm": "Move matching files from the source tree into the target."
    },
)
def start_gather(req: GatherStartIn, jobs: JobsDep) -> JobStartedOut:
    """Move matching files from nested folders into one target folder.

    Use absolute paths and a target outside the source. Categories are Video,
    Audio, Image, Document, Archive, and Subtitle. Separate custom extensions
    or globs with spaces or commas. Name collisions get a numbered suffix.
    Returns a job_id for the list of moves, failures, and scan errors.
    """
    src_raw = Path(req.source).expanduser()
    tgt_raw = Path(req.target).expanduser()
    src, tgt = src_raw.resolve(), tgt_raw.resolve()
    try:
        patterns = gather.build_patterns(req.categories, req.custom)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    # Relative paths would resolve against the app's CWD.
    if not (src_raw.is_absolute() and tgt_raw.is_absolute()):
        raise HTTPException(
            status_code=400,
            detail="❌ Use absolute folder paths (e.g. ~/Movies or /Volumes/T7).",
        )
    if not src.is_dir():
        raise HTTPException(status_code=400, detail="❌ Source folder not found.")
    if not patterns:
        raise HTTPException(status_code=400, detail="❌ Select at least one file type.")
    # By inode, not by string: resolve() folds neither APFS's case nor its NFC form.
    for candidate in (tgt, *tgt.parents):
        if candidate.exists() and candidate.samefile(src):
            raise HTTPException(
                status_code=400,
                detail="❌ Target must be a different folder, outside the source.",
            )

    def worker(job: Job) -> dict | None:
        job.set_message("Scanning source folder…", phase="scan")
        files, errors = gather.scan_source(src, patterns)
        scan_errors = [str(error) for error in errors]

        if not files:
            return {
                "moved": [],
                "failed": [],
                "scan_errors": scan_errors,
                "target": str(tgt),
                "warning": None,
            }

        moved, failed = [], []
        if not job.cancelled:
            # Create the target only once there is something to move.
            try:
                tgt.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise RuntimeError(f"❌ Cannot create the target folder: {e}") from e

            job.set_message(
                f"Moving… 0/{len(files)}", phase="move", current=0, total=len(files)
            )

            def on_progress(done: int, total: int) -> bool:
                job.set_message(
                    f"Moving… {done}/{total}", phase="move", current=done, total=total
                )
                return job.cancelled

            moved, failed = gather.move_files(files, tgt, on_progress)

        warning = None
        if scan_errors:
            warning = (
                f"Moved to {tgt}, but {len(scan_errors)} location(s) couldn't be "
                "scanned — matching files may remain in the source."
            )
        return {
            "moved": moved,
            "failed": [{"name": name, "error": error} for name, error in failed],
            "scan_errors": scan_errors,
            "target": str(tgt),
            "warning": warning,
        }

    job = jobs.submit("file-gatherer", [], worker)
    return JobStartedOut(job_id=job.id)
