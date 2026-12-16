"""Doc to PDF: clean Word docs (accept changes, drop comments), export to PDF."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile

from toolkit_engine import docpdf
from toolkit_engine.fsutil import dedupe_filenames

from ..deps import StateDep
from ..schemas import JobStartedOut
from ..uploads import read_uploads

router = APIRouter(prefix="/doc-to-pdf", tags=["doc-to-pdf"])


@router.post("", response_model=JobStartedOut)
def convert(state: StateDep, files: list[UploadFile] | None = None) -> JobStartedOut:
    """Convert uploaded Word documents to clean PDFs with LibreOffice.

    Upload one or more .docx files. Each conversion accepts tracked changes
    and removes comments. Poll the returned job_id for per-file failures and
    result.artifact_id, which downloads a ZIP of successful PDFs.
    """
    if not files:
        raise HTTPException(
            status_code=400,
            detail="❌ Please select at least one Word (.docx) file first.",
        )
    for upload in files:
        if Path(upload.filename or "").suffix.lower() != ".docx":
            raise HTTPException(
                status_code=400,
                detail="❌ Only Word (.docx) files are supported.",
            )
    soffice = docpdf.find_soffice()
    if soffice is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "Missing required tool: LibreOffice (`brew install --cask libreoffice`)"
            ),
        )

    # Uploads are request-scoped: read them all before returning.
    unique_names = dedupe_filenames([upload.filename for upload in files])
    named = list(zip(unique_names, read_uploads(files), strict=True))

    def worker(job):
        def on_failure(index, error):
            job.update_item(index, pct=100, state="failed", error=error)

        # One shared LibreOffice profile — no overlap; polled so Cancel still lands.
        job.set_message("Waiting for LibreOffice…", phase="lock")
        while not state.soffice_lock.acquire(timeout=0.5):
            if job.cancelled:
                return None
        try:
            zip_bytes, done, failed = docpdf.convert_batch(
                named, job.set_message, on_failure, soffice, lambda: job.cancelled
            )
        finally:
            state.soffice_lock.release()

        # Only what the engine reported: a cancel leaves the rest of the batch pending.
        for idx, _arcname in done:
            job.update_item(idx, pct=100, state="done")

        result = {
            "done": [arcname for _idx, arcname in done],
            "failed": [(name, error) for _idx, name, error in failed],
        }
        if zip_bytes is not None:
            result["artifact_id"] = state.artifacts.put_bytes(
                "converted_pdfs.zip", zip_bytes, "application/zip"
            )
            result["filename"] = "converted_pdfs.zip"
        return result

    job = state.jobs.submit("doc-to-pdf", [name for name, _ in named], worker)
    return JobStartedOut(job_id=job.id)
