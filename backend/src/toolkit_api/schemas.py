"""Shared Pydantic schemas (jobs, tools manifest, health)."""

from __future__ import annotations

from pydantic import BaseModel


class JobItemOut(BaseModel):
    name: str
    pct: int
    state: str  # pending | running | done | failed
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class JobProgressOut(BaseModel):
    phase: str
    current: int | None = None
    total: int | None = None
    index: int | None = None


class JobOut(BaseModel):
    id: str
    tool: str
    state: str  # running | done | failed | cancelled
    message: str
    items: list[JobItemOut]
    result: dict | None = None
    error: str | None = None
    created_at: str
    finished_at: str | None = None
    cancelling: bool = False
    progress: JobProgressOut | None = None


class JobStartedOut(BaseModel):
    job_id: str


class ToolOut(BaseModel):
    slug: str
    title: str  # emoji included, e.g. "🧲 Magnet Scraper"
    description: str


class CategoryOut(BaseModel):
    name: str  # emoji included, e.g. "🎬 Media"
    tools: list[ToolOut]


class HealthOut(BaseModel):
    ok: bool = True
    ffmpeg: bool
    soffice: bool
    bitcomet: bool


class PickFolderIn(BaseModel):
    start_dir: str | None = None
    # Show bundles (*.photoslibrary) as folders so one can be selected.
    packages: bool = False


class PickFolderOut(BaseModel):
    path: str | None = None  # None when the user cancels the dialog
