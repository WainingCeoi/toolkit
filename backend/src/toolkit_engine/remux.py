"""Remux Processor engine: parallel, lossless ffmpeg stream-copy remuxing."""

import threading
from collections.abc import Generator
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
from pathlib import Path
from typing import cast

import ffmpeg
from ffmpeg_progress_yield import FfmpegProgress

from toolkit_engine.filetypes import SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS
from toolkit_engine.fsutil import natural_sort_key


def build_ffmpeg_cmd(
    input_video, input_subtitle, output_video, track_configs, sub_lang
):
    """Build the ffmpeg command (lossless stream-copy remux) for one file."""
    stream_title = Path(input_video).stem

    source = ffmpeg.input(input_video)
    streams = []

    if track_configs["video"] is not None:
        streams.append(source[f"v:{track_configs['video']}"])

    for a_idx in track_configs["audio"]:
        streams.append(source[f"a:{a_idx}"])

    has_subtitle = False
    if input_subtitle:
        streams.append(ffmpeg.input(input_subtitle)["s:0"])
        has_subtitle = True
    elif track_configs["subtitle"] is not None:
        streams.append(source[f"s:{track_configs['subtitle']}"])
        has_subtitle = True

    out_config = {"c": "copy", "metadata:g": f"title={stream_title}"}
    if has_subtitle:
        out_config["metadata:s:s:0"] = f"language={sub_lang}"
        out_config["disposition:s:0"] = "default"

    stream = ffmpeg.output(*streams, output_video, **out_config).overwrite_output()
    return ["ffmpeg"] + stream.get_args()


def run_remux_task(task, progress_state, lock, ff_registry=None):
    """Thread worker: run one ffmpeg remux, reporting progress into the shared dict."""
    task_id = task["task_id"]
    title = Path(task["input_video"]).name
    try:
        cmd = build_ffmpeg_cmd(
            task["input_video"],
            task["input_subtitle"],
            task["output_video"],
            task["track_configs"],
            task["sub_lang"],
        )
        ff = FfmpegProgress(cmd)
        # The library declares Iterator, but yields from a generator with close().
        updates = cast(Generator[float], ff.run_command_with_progress())
        initial_progress = next(updates)
        # The progress library drops its Popen reference without closing pipes.
        # Retain it before publishing ff to the cancellation thread; close the
        # generator before the Popen context closes pipes and reaps the process.
        with ff.process, closing(updates):
            with lock:
                progress_state[task_id] = initial_progress
                if ff_registry is not None:
                    ff_registry[task_id] = ff

            for progress in updates:
                with lock:
                    progress_state[task_id] = progress
        with lock:
            progress_state[task_id] = 100.0

        return {"task_id": task_id, "title": title, "success": True, "error": None}
    except Exception as e:
        return {"task_id": task_id, "title": title, "success": False, "error": str(e)}
    finally:
        if ff_registry is not None:
            with lock:
                ff_registry.pop(task_id, None)


def list_videos(folder: str) -> tuple[list[str], str | None]:
    """List video files in `folder`, natural-sorted, as absolute path strings."""
    folder_path = Path(folder).expanduser()
    # Require an absolute path: a relative one would list the app's CWD.
    if folder and folder_path.is_absolute() and folder_path.is_dir():
        try:
            video_files = sorted(
                (
                    p
                    for p in folder_path.iterdir()
                    if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
                ),
                key=lambda p: natural_sort_key(p.name),
            )
        except OSError as e:
            return [], f"❌ Cannot read the source folder: {e}"
        return [str(p) for p in video_files], None
    return [], "❌ Folder not found — use an absolute path (e.g. ~/Movies)."


def match_subtitles(
    sub_folder: str, selected: list[str]
) -> tuple[dict[str, str | None], str | None]:
    """Match each selected video to a subtitle sharing the same filename stem."""
    sub_folder_path = Path(sub_folder).expanduser()
    # Require an absolute path: a relative one would list the app's CWD.
    if sub_folder_path.is_absolute() and sub_folder_path.is_dir():
        try:
            subs_by_stem = {
                p.stem: str(p)
                for p in sub_folder_path.iterdir()
                if p.is_file() and p.suffix.lower() in SUBTITLE_EXTENSIONS
            }
        except OSError as e:
            return {}, f"❌ Cannot read the subtitle folder: {e}"
        external_sub_map = {s: subs_by_stem.get(Path(s).stem) for s in selected}
        return external_sub_map, None
    return {}, "❌ Subtitle folder not found — use an absolute path."


def run_remux_batch(tasks: list[dict], max_workers: int, job) -> list[dict]:
    """Run the remux tasks in a thread pool, mirroring progress into `job`."""
    progress_state = {t["task_id"]: 0.0 for t in tasks}
    ff_registry: dict = {}  # task_id -> live FfmpegProgress (for cancel-kill)
    lock = threading.Lock()
    killed: set = set()

    def run(i: int, task: dict) -> dict:
        if job.cancelled:
            return {"task_id": task["task_id"], "cancelled": True}
        job.update_item(i, state="running")
        return run_remux_task(task, progress_state, lock, ff_registry)

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(run, i, t): i for i, t in enumerate(tasks)}
        pending = set(futures)
        while pending:
            if job.cancelled:
                # Kill live ffmpeg too: a hung one would keep the job alive forever.
                for f in pending:
                    f.cancel()
                with lock:
                    live = list(ff_registry.items())
                for task_id, ff in live:
                    try:
                        ff.quit()
                        killed.add(task_id)
                    except Exception:
                        pass  # already exited between snapshot and kill
            finished, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
            for future in pending:
                if future.running():
                    i = futures[future]
                    with lock:
                        pct = progress_state[tasks[i]["task_id"]]
                    # Only a successful ffmpeg exit can publish 100%.
                    job.update_item(i, pct=min(99, int(pct)))
            for future in finished:
                if future.cancelled():
                    continue
                i = futures[future]
                res = future.result()
                if res.get("cancelled"):
                    continue
                if res["success"]:
                    job.update_item(i, pct=100, state="done")
                elif res["task_id"] in killed:
                    res["cancelled"] = True
                    res["error"] = "Cancelled"
                    Path(tasks[i]["output_video"]).unlink(missing_ok=True)
                    job.update_item(i, state="pending")
                else:
                    job.update_item(i, state="failed", error=res["error"])
    return [f.result() for f in futures if not f.cancelled()]
