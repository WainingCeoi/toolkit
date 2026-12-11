"""Remux Processor: scan videos, match external subtitles, start remux jobs."""

from __future__ import annotations

import re
import shutil
import stat
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from toolkit_engine.remux import list_videos, match_subtitles, run_remux_batch

from ..deps import JobsDep
from ..schemas import JobStartedOut

router = APIRouter(prefix="/remux", tags=["remux"])

# Protocols like "concat:" have no "//"; 2+ chars rules out a Windows drive letter.
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")


class ScanIn(BaseModel):
    folder: str


class VideoOut(BaseModel):
    path: str
    name: str


class ScanOut(BaseModel):
    videos: list[VideoOut]


class SubtitlesIn(BaseModel):
    sub_folder: str
    selected: list[str]


class SubtitleMatchOut(BaseModel):
    video: str
    subtitle: str | None = None


class SubtitlesOut(BaseModel):
    matches: list[SubtitleMatchOut]


class StartIn(BaseModel):
    selected: list[str]
    include_video: bool = True
    video_index: int = 0
    multi_audio: bool = False
    audio_value: str = "0"
    include_subtitle: bool = True
    subtitle_index: int = 0
    sub_lang: str = "chi"
    use_external_sub: bool = False
    external_sub_map: dict[str, str | None] = Field(default_factory=dict)
    out_folder: str
    max_workers: int = Field(default=4, ge=1, le=8)


@router.post("/scan", response_model=ScanOut)
def scan(req: ScanIn) -> ScanOut:
    """List remuxable videos directly inside a folder.

    Supply an absolute folder path. Pass the returned video paths as selected
    to POST /remux/subtitles or POST /remux/start.
    """
    files, error = list_videos(req.folder)
    if error is not None:
        raise HTTPException(status_code=400, detail=error)
    return ScanOut(videos=[VideoOut(path=f, name=Path(f).name) for f in files])


@router.post("/subtitles", response_model=SubtitlesOut)
def subtitles(req: SubtitlesIn) -> SubtitlesOut:
    """Match selected videos to subtitles with the same filename stem.

    Supply an absolute subtitle folder and video paths from POST /remux/scan.
    Each match pairs a video with a subtitle path or null. Use these pairs
    to build external_sub_map for POST /remux/start.
    """
    matches, error = match_subtitles(req.sub_folder, req.selected)
    if error is not None:
        raise HTTPException(status_code=400, detail=error)
    return SubtitlesOut(
        matches=[
            SubtitleMatchOut(video=video, subtitle=subtitle)
            for video, subtitle in matches.items()
        ]
    )


@router.post(
    "/start",
    response_model=JobStartedOut,
    openapi_extra={
        "x-toolkit-confirm": "Write remuxed videos and overwrite matching output files."
    },
)
def start(req: StartIn, jobs: JobsDep) -> JobStartedOut:
    """Remux selected video, audio, and subtitle tracks with FFmpeg.

    Track indices start at zero within each stream type. audio_value is one
    index, or comma-separated indices when multi_audio is true. An empty
    string with multi_audio selects no audio. With use_external_sub enabled,
    external_sub_map maps each selected video path to a subtitle path or null.
    A matched external subtitle replaces the selected internal subtitle.
    FFmpeg writes each input basename in the absolute out_folder and can
    overwrite existing outputs. Returns a job_id for counts and failures.
    """
    if not req.selected:
        raise HTTPException(
            status_code=400, detail="❌ Please select at least one video."
        )
    if not Path(req.out_folder).expanduser().is_absolute():
        # A relative (or empty) output path would land in the app's CWD.
        raise HTTPException(
            status_code=400, detail="❌ Use an absolute output folder path."
        )
    if shutil.which("ffmpeg") is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "❌ ffmpeg not found on PATH. Install it (e.g. `brew install ffmpeg`)."
            ),
        )

    try:
        if req.multi_audio:
            audio_indices = [
                int(x) for x in req.audio_value.replace(" ", "").split(",") if x != ""
            ]
        else:
            audio_indices = [int(req.audio_value)]
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="❌ Audio track indices must be integers, e.g. 0,1",
        ) from None

    track_configs = {
        "video": int(req.video_index) if req.include_video else None,
        "audio": audio_indices,
        "subtitle": int(req.subtitle_index) if req.include_subtitle else None,
    }

    if (
        track_configs["video"] is None
        and not track_configs["audio"]
        and track_configs["subtitle"] is None
        and not req.use_external_sub
    ):
        raise HTTPException(
            status_code=400,
            detail="❌ Select at least one video, audio, or subtitle track.",
        )

    # The map mirrors /subtitles, whose unmatched videos carry a null subtitle.
    ext_subs = req.external_sub_map.values() if req.use_external_sub else ()
    input_ids: set[tuple[int, int]] = set()
    # Security boundary: ffmpeg fetches URLs itself, so inputs must be local files.
    for video in [*req.selected, *(sub for sub in ext_subs if sub)]:
        if not video or "://" in video or _SCHEME.match(video):
            raise HTTPException(
                status_code=400,
                detail="❌ Inputs must be local file paths, not URLs.",
            )
        try:
            info = Path(video).expanduser().stat()
        except OSError:
            info = None
        if info is None or not stat.S_ISREG(info.st_mode):
            raise HTTPException(
                status_code=400, detail=f"❌ Not a file on this machine: {video}"
            )
        input_ids.add((info.st_dev, info.st_ino))

    out_path = Path(req.out_folder).expanduser()
    try:
        out_path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise HTTPException(
            status_code=400, detail=f"❌ Cannot create the output folder: {e}"
        ) from e

    # Protect every input: one task's output can alias another video or subtitle.
    # Inodes also catch hardlinks and case aliases without an all-pairs comparison.
    out_resolved = out_path.resolve()
    seen_outputs: set[str] = set()
    for video in req.selected:
        name = Path(video).name
        dest = out_resolved / name
        dest_info = dest.stat() if dest.exists() else None
        if dest_info is not None and (dest_info.st_dev, dest_info.st_ino) in input_ids:
            raise HTTPException(
                status_code=400,
                detail=(
                    "❌ The output folder resolves to a source file's location — "
                    f"remuxing would overwrite the input ({name}). "
                    "Choose a different output folder."
                ),
            )
        if str(dest) in seen_outputs:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"❌ Two selected videos share the output name '{name}'. "
                    "Remux them separately or rename one."
                ),
            )
        seen_outputs.add(str(dest))

    tasks = []
    for idx, video in enumerate(req.selected):
        ext_sub = req.external_sub_map.get(video) if req.use_external_sub else None
        tasks.append(
            {
                "task_id": idx,
                "input_video": video,
                "input_subtitle": ext_sub,
                "output_video": str(out_path / Path(video).name),
                "track_configs": track_configs,
                "sub_lang": req.sub_lang,
            }
        )

    max_workers = req.max_workers

    def worker(job):
        results = run_remux_batch(tasks, max_workers, job)
        # A task killed on cancel neither succeeded nor failed; leave it uncounted.
        finished = [r for r in results if not r.get("cancelled")]
        successful = [r for r in finished if r["success"]]
        failed = [r for r in finished if not r["success"]]
        return {
            "total": len(finished),
            "successful": len(successful),
            "failed": [{"title": r["title"], "error": r["error"]} for r in failed],
            "out_folder": str(out_path),
        }

    item_names = [Path(v).name for v in req.selected]
    job = jobs.submit("remux", item_names, worker)
    return JobStartedOut(job_id=job.id)
