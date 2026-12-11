"""HTTP requests, job polling and local downloads for the Toolkit CLI."""

import ctypes
import errno
import json
import math
import os
import shlex
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

import requests


class CliError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def check_output(output: Path, force: bool) -> None:
    if not output.parent.is_dir():
        raise CliError(f"Output directory does not exist: {output.parent}", 2)
    if output.is_dir():
        raise CliError(f"Output path is a directory: {output}", 2)
    if not force and os.path.lexists(output):
        raise CliError(f"File exists: {output}. Use --force to overwrite it.", 2)


def _media_type(response: requests.Response) -> str:
    header = response.headers.get("Content-Type", "application/octet-stream")
    return header.split(";", 1)[0].strip().lower()


def _publish_new(temporary: Path, output: Path) -> None:
    """Publish a completed download without racing another writer for its name."""
    if os.name == "nt":
        os.rename(temporary, output)  # On Windows an existing target is refused.
        return
    if sys.platform == "darwin":
        # macOS <sys/stdio.h>: renamex_np(from, to, RENAME_EXCL).
        rename = ctypes.CDLL(None, use_errno=True).renamex_np
        rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        if rename(os.fsencode(temporary), os.fsencode(output), 0x00000004) == 0:
            return
        error = ctypes.get_errno()
        if error not in (errno.ENOTSUP, errno.EOPNOTSUPP):
            raise OSError(error, os.strerror(error), output)
    # On other POSIX systems or mounts, an exclusive hard link is also atomic.
    os.link(temporary, output)


def save_download(response: requests.Response, output: Path, force: bool) -> dict:
    check_output(output, force)
    temporary = None
    try:
        with NamedTemporaryFile(dir=output.parent, delete=False) as target:
            temporary = Path(target.name)
            for chunk in response.iter_content(chunk_size=128 * 1024):
                target.write(chunk)
            size = target.tell()
        if force:
            os.replace(temporary, output)
        else:
            _publish_new(temporary, output)
    except FileExistsError as exc:
        raise CliError(
            f"File exists: {output}. Use --force to overwrite it.", 2
        ) from exc
    except requests.RequestException:
        raise  # Network errors are OSErrors too. Diagnose them at the request.
    except OSError as exc:
        raise CliError(f"Cannot write {output}: {exc}", 2) from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"path": str(output), "bytes": size, "media_type": _media_type(response)}


def _json(response: requests.Response):
    try:
        return response.json()
    except requests.exceptions.JSONDecodeError as exc:
        raise CliError(f"Invalid JSON response from {response.url}: {exc}") from exc


def read_response(response: requests.Response, output: Path | None, force: bool):
    if response.status_code in {204, 205} or response.request.method == "HEAD":
        return None
    media = _media_type(response)
    if media == "application/json" or media.endswith("+json"):
        return _json(response)
    if output is None:
        raise CliError(f"Response type {media} requires -o FILE.", 2)
    return save_download(response, output, force)


def _api_error(response: requests.Response) -> CliError:
    try:
        body = response.json()
    except requests.exceptions.JSONDecodeError:
        body = None
    detail = response.reason
    if isinstance(body, dict):
        detail = body.get("detail", detail)
    elif _media_type(response) == "text/plain":
        detail = response.text.strip() or detail
    if not isinstance(detail, str):
        detail = json.dumps(detail, ensure_ascii=False)
    return CliError(f"HTTP {response.status_code}: {detail}")


class Client:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    @contextmanager
    def request(self, method: str, path: str, *, timeout=(5, None), **kwargs):
        url = self.base_url + path
        try:
            response = requests.request(
                method,
                url,
                stream=True,
                allow_redirects=False,
                timeout=timeout,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise CliError(
                f"Cannot reach {url}. Start the backend with make dev. {exc}", 2
            ) from exc
        with response:
            try:
                if not 200 <= response.status_code < 300:
                    raise _api_error(response)
                yield response
            except requests.RequestException as exc:
                raise CliError(
                    f"Could not read the response from {url}: {exc}"
                ) from exc

    def get_json(self, path: str, **kwargs):
        with self.request("GET", path, **kwargs) as response:
            return _json(response)

    def wait(
        self,
        job_id: str,
        *,
        timeout: float | None = None,
        output: Path | None = None,
        force: bool = False,
    ) -> dict:
        if timeout is not None and (timeout < 0 or not math.isfinite(timeout)):
            raise CliError(
                "--timeout requires a finite, nonnegative number of seconds.", 2
            )
        deadline = None if timeout is None else time.monotonic() + timeout
        resume = shlex.join(
            ["toolkit", "--api-url", self.base_url, "job", "wait", job_id]
        )
        expired = f"Timed out waiting for job {job_id}. Resume with {resume}"
        path = f"/api/jobs/{quote(job_id, safe='')}"
        last_message = None
        while True:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                raise CliError(expired)
            try:
                request_timeout = (
                    (5, None) if remaining is None else (min(5, remaining), remaining)
                )
                job = self.get_json(path, timeout=request_timeout)
            except CliError as exc:
                if deadline is not None and time.monotonic() >= deadline:
                    raise CliError(expired) from exc
                raise
            if deadline is not None and time.monotonic() >= deadline:
                raise CliError(expired)
            if not isinstance(job, dict) or not isinstance(job.get("state"), str):
                raise CliError(f"Job {job_id} returned a snapshot without a state.")
            message = job.get("message")
            if message and message != last_message:
                print(message, file=sys.stderr, flush=True)
            last_message = message
            if job["state"] in {"done", "failed", "cancelled"}:
                break
            delay = (
                0.5
                if deadline is None
                else min(0.5, max(0, deadline - time.monotonic()))
            )
            time.sleep(delay)
        if output is not None and job["state"] == "done":
            artifact_id = (job.get("result") or {}).get("artifact_id")
            if not artifact_id:
                raise CliError(f"Job {job_id} finished without an artifact.")
            with self.request(
                "GET", f"/api/artifacts/{quote(artifact_id, safe='')}"
            ) as response:
                job["download"] = save_download(response, output, force)
        return job
