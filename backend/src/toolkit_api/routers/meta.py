"""Health check for local dependencies."""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import APIRouter

from toolkit_engine import bitcomet

from ..schemas import HealthOut

router = APIRouter(tags=["meta"])


def _soffice_available() -> bool:
    if shutil.which("soffice") or shutil.which("libreoffice"):
        return True
    return Path("/Applications/LibreOffice.app/Contents/MacOS/soffice").exists()


@router.get("/health", response_model=HealthOut)
def health() -> HealthOut:
    """Check the backend and selected workspace dependencies.

    Reports availability of FFmpeg, LibreOffice, and the local BitComet configuration.
    """
    return HealthOut(
        ffmpeg=shutil.which("ffmpeg") is not None,
        soffice=_soffice_available(),
        # BitComet is a .app, not on PATH; its config file is the install signal.
        bitcomet=bitcomet.CONFIG_PATH.exists(),
    )
