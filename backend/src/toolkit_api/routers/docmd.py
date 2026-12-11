"""Doc to Markdown: convert PDFs, Office docs, and images with MinerU."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel

from toolkit_engine import docmd
from toolkit_engine.fsutil import dedupe_filenames

from ..deps import StateDep
from ..schemas import JobStartedOut
from ..uploads import read_uploads

router = APIRouter(prefix="/doc-to-markdown", tags=["doc-to-markdown"])


class MarkdownHealthOut(BaseModel):
    mineru: bool
    backend_ready: bool


@router.get("/health", response_model=MarkdownHealthOut)
def health() -> MarkdownHealthOut:
    """Check the backend's MinerU installation.

    Reports whether the MinerU command and ONNX Runtime are available.
    """
    # MinerU 4's base package includes ONNX CPU inference; Torch is optional.
    return MarkdownHealthOut(
        mineru=docmd.find_mineru() is not None,
        backend_ready=importlib.util.find_spec("onnxruntime") is not None,
    )


@router.post("", response_model=JobStartedOut)
def convert(
    state: StateDep,
    files: list[UploadFile] | None = None,
    tier: Annotated[Literal["flash", "basic", "standard", "advanced"], Form()] = (
        "standard"
    ),
    ocr_mode: Annotated[Literal["auto", "txt", "ocr"], Form()] = "auto",
    image_analysis: Annotated[bool, Form()] = True,
) -> JobStartedOut:
    """Convert uploaded documents and images to Markdown with MinerU.

    Upload one or more PDF, PNG, JPEG, DOCX, PPTX, or XLSX files.
    Office files always use Flash. PDF and image files use the selected tier
    and may download models on first use.
    Poll the returned job_id for per-file failures and result.artifact_id,
    which downloads a ZIP of successful Markdown documents and their assets.
    """
    if not files:
        raise HTTPException(
            status_code=400,
            detail="❌ Please select at least one file first.",
        )
    for upload in files:
        suffix = Path(upload.filename or "").suffix.lower().lstrip(".")
        if suffix not in docmd.ACCEPTED_TYPES:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"❌ Unsupported file type: {upload.filename}. "
                    f"Accepted: {', '.join(docmd.ACCEPTED_TYPES)}"
                ),
            )
    mineru_cmd = docmd.find_mineru()
    if mineru_cmd is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "MinerU is missing. Run `make dev` from the project root "
                "to reinstall the locked dependencies."
            ),
        )

    # Uploads are request-scoped: read them all before returning.
    unique_names = dedupe_filenames([upload.filename for upload in files])
    named = list(zip(unique_names, read_uploads(files), strict=True))
    options = {
        "tier": tier,
        "ocr_mode": ocr_mode,
        "image_analysis": image_analysis,
    }

    def worker(job):
        def on_progress(pct, text):
            job.set_message(text)

        zip_bytes, done, failed = docmd.convert_batch(
            named, options, on_progress, mineru_cmd, lambda: job.cancelled
        )

        # Only what the engine reported: a cancel leaves the rest of the batch pending.
        for idx, _name in done:
            job.update_item(idx, pct=100, state="done")
        for idx, _name, error in failed:
            job.update_item(idx, pct=100, state="failed", error=error)

        result = {
            "done": [name for _idx, name in done],
            "failed": [(name, error) for _idx, name, error in failed],
        }
        if zip_bytes is not None:
            result["artifact_id"] = state.artifacts.put_bytes(
                "markdown.zip", zip_bytes, "application/zip"
            )
            result["filename"] = "markdown.zip"
        return result

    job = state.jobs.submit("doc-to-markdown", [name for name, _ in named], worker)
    return JobStartedOut(job_id=job.id)
