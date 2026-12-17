"""Release lookups shared by runtime pins and GitHub Actions workflows."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import Future
from pathlib import Path

import requests

_LOOKUP_TIMEOUT = 15
_GITHUB = "https://api.github.com/repos"
_github_reset = 0
_TOOLS = {
    "uv": f"{_GITHUB}/astral-sh/uv/releases/latest",
    "bun": "https://registry.npmjs.org/bun/latest",
    "pnpm": "https://registry.npmjs.org/pnpm/latest",
    "node": "https://nodejs.org/dist/index.json",
}
_STABLE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_TAG = re.compile(r"v?[0-9]+(?:\.[0-9]+){0,2}")


def _github_cli(url: str) -> object:
    """Use gh's existing login for read-only GitHub lookups, never export a token."""
    endpoint = url.removeprefix("https://api.github.com")
    try:
        proc = subprocess.run(
            ["gh", "api", "--hostname", "github.com", "--method", "GET", endpoint],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"},
            timeout=_LOOKUP_TIMEOUT,
            check=True,
        )
    except OSError, subprocess.SubprocessError:
        reset = time.strftime("%H:%M:%S %z", time.localtime(_github_reset))
        raise ValueError(
            "GitHub anonymous rate limit reached. "
            f"Check gh auth status or retry after {reset}."
        ) from None
    try:
        return json.loads(proc.stdout)
    except ValueError, RecursionError:
        raise ValueError("invalid release data") from None


def _fetch(url: str) -> object:
    global _github_reset
    github = url.startswith(f"{_GITHUB}/")
    if github and time.time() < _github_reset:
        return _github_cli(url)
    # The anonymous request must not pick up local .netrc credentials.
    with requests.Session() as session:
        session.trust_env = False
        try:
            response = session.get(url, timeout=_LOOKUP_TIMEOUT, allow_redirects=False)
        except requests.Timeout:
            raise ValueError("release lookup timed out") from None
        except requests.RequestException:
            raise ValueError("could not reach the release server") from None
    # Only a depleted primary quota permits the fallback. A plain 403 can
    # indicate an access restriction and must not trigger an authenticated retry.
    if (
        github
        and response.status_code in (200, 403, 429)
        and response.headers.get("X-RateLimit-Remaining") == "0"
    ):
        reset = response.headers.get("X-RateLimit-Reset", "")
        _github_reset = (
            int(reset) if re.fullmatch("[0-9]{1,10}", reset) else int(time.time()) + 60
        )
        if response.status_code in (403, 429):
            return _github_cli(url)
    if response.status_code != 200:
        raise ValueError(f"release lookup returned HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError, RecursionError:
        raise ValueError("invalid release data") from None


def _latest_tag(data: object) -> str:
    if isinstance(data, dict) and not data.get("draft") and not data.get("prerelease"):
        tag = data.get("tag_name")
        if isinstance(tag, str) and _TAG.fullmatch(tag):
            return tag
    raise ValueError("no stable release tag found")


def _repository(repo: str) -> str:
    if not re.fullmatch(r"[\w-]+/[\w.-]+", repo, re.ASCII) or repo.endswith(
        ("/.", "/..")
    ):
        raise ValueError("invalid GitHub repository")
    return f"{_GITHUB}/{repo.lower()}"


class RuntimeReleases:
    """Share each public lookup, including failures, for the lifetime of a scan."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: dict[str, Future[object]] = {}

    def _lookup(self, url: str) -> object:
        pending = Future()
        with self._lock:
            request = self._requests.setdefault(url, pending)
        if request is pending:
            try:
                request.set_result(_fetch(url))
            except Exception as exc:
                request.set_exception(exc)
        return request.result()

    def tool(self, name: str) -> str:
        """Return a stable x.y.z version for a supported setup action."""
        if name not in _TOOLS:
            raise ValueError("no stable tool version found")
        data = self._lookup(_TOOLS[name])
        version = None
        if name == "uv":
            version = _latest_tag(data).removeprefix("v")
        elif name == "node" and isinstance(data, list):
            # The Node distribution index also includes alpha releases.
            versions = (
                row["version"].removeprefix("v")
                for row in data
                if isinstance(row, dict) and isinstance(row.get("version"), str)
            )
            version = max(
                filter(_STABLE.fullmatch, versions),
                key=lambda v: tuple(map(int, v.split("."))),
                default=None,
            )
        elif name in {"pnpm", "bun"} and isinstance(data, dict):
            version = data.get("version")
        if isinstance(version, str) and _STABLE.fullmatch(version):
            return version
        raise ValueError("no stable tool version found")

    def action(self, repo: str) -> str:
        """A numeric tag already up to date needs only the release request."""
        return _latest_tag(self._lookup(f"{_repository(repo)}/releases/latest"))

    def action_tags(self, repo: str, latest: str) -> dict[str, str]:
        """Resolve SHA pins and floating aliases against published tags."""
        # GitHub returns the commit for both lightweight and annotated tags.
        # The release's target_commitish may instead be a moving branch.
        rows = self._lookup(f"{_repository(repo)}/tags?per_page=100")
        tags = {}
        if isinstance(rows, list):
            for row in rows:
                match row:
                    case {"name": str(name), "commit": {"sha": str(sha)}}:
                        if _TAG.fullmatch(name) and re.fullmatch(r"[0-9a-f]{40}", sha):
                            tags[name] = sha
        if latest not in tags:
            raise ValueError("could not verify the release commit")
        return tags

    def python(self, folder: Path, series: str) -> tuple[list[str], str | None]:
        """Read the locally available uv downloads catalog for this CPython series."""
        uv = shutil.which("uv")
        if uv is None:
            return [], "❌ uv is required to check for Python releases."
        try:
            proc = subprocess.run(
                [
                    uv,
                    "python",
                    "list",
                    f"cpython@{series}",
                    "--only-downloads",
                    "--all-versions",
                    "--output-format",
                    "json",
                    "--no-cache",
                ],
                cwd=folder,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=_LOOKUP_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return [], f"❌ uv python list timed out after {_LOOKUP_TIMEOUT}s."
        except OSError as exc:
            return [], f"❌ Could not run uv python list: {exc}"
        if proc.returncode:
            detail = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
            return [], f"❌ uv python list failed: {detail}"
        try:
            rows = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            return [], f"❌ Could not read uv Python release data: {exc}"
        if not isinstance(rows, list):
            return [], "❌ Expected a list of Python releases from uv."
        versions = [
            row["version"]
            for row in rows
            if isinstance(row, dict)
            and row.get("implementation") == "cpython"
            and row.get("variant") == "default"
            and isinstance(row.get("version"), str)
        ]
        if rows and not versions:
            return [], f"❌ uv did not return standard CPython {series} releases."
        return versions, None
