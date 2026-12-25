"""Discover uv lockfile owners and stage independent copies for resolution."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import tempfile
import tomllib
from collections.abc import Generator
from contextlib import contextmanager, suppress
from glob import escape
from pathlib import Path

_PROJECT_CONFIG = {"pyproject.toml", "uv.toml", ".python-version", ".python-versions"}
# Directories uv does not need to resolve a project, some of them large.
_SKIP = {
    ".git",
    ".venv",
    ".nox",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "htmlcov",
    "node_modules",
    "__pycache__",
}


def _uv_settings(path: Path) -> dict | None:
    with path.open("rb") as file:
        project = tomllib.load(file)
    tool = project.get("tool")
    uv = tool.get("uv") if isinstance(tool, dict) else None
    return uv if isinstance(uv, dict) else None


def _matches(path: Path, root: Path, patterns: object) -> bool:
    if not isinstance(patterns, list):
        return False
    for pattern in patterns:
        if isinstance(pattern, str) and pattern:
            absolute = os.path.normpath(Path(escape(str(root))) / pattern)
            if path.full_match(absolute, case_sensitive=True) or (
                absolute.endswith("/**")
                and path.full_match(absolute[:-3], case_sensitive=True)
            ):
                return True
    return False


def is_uv_workspace(root: Path) -> bool:
    """Whether the project explicitly declares a uv workspace at its root."""
    with suppress(OSError, ValueError):
        settings = _uv_settings(root / "pyproject.toml") or {}
        return isinstance(settings.get("workspace"), dict)
    return False


def find_uv_workspace(folder: Path) -> Path:
    """Find the explicit workspace that owns this project's lock, if any."""
    folder = folder.resolve()
    # The isolated uv command reports invalid manifests on their own scan target.
    with suppress(OSError, tomllib.TOMLDecodeError, UnicodeError):
        if "workspace" in (_uv_settings(folder / "pyproject.toml") or {}):
            return folder

        for parent in folder.parents:
            manifest = parent / "pyproject.toml"
            if not manifest.is_file():
                continue
            workspace = (_uv_settings(manifest) or {}).get("workspace")
            if (
                isinstance(workspace, dict)
                and _matches(folder, parent, workspace.get("members"))
                and not _matches(folder, parent, workspace.get("exclude"))
            ):
                return parent
            break  # uv stops at the first ancestor with a pyproject.toml.
    return folder


def _unusable_link(path: Path, root: Path) -> bool:
    if not path.is_symlink():
        return False
    if not path.exists():
        return True
    target = path.resolve()
    return not target.is_relative_to(root) or any(
        target == parent.resolve() for parent in path.parents
    )


def _workspace_members(root: Path) -> tuple[list[str], object]:
    workspace = (_uv_settings(root / "pyproject.toml") or {}).get("workspace")
    if not isinstance(workspace, dict):
        return [], None
    members = workspace.get("members", [])
    if not isinstance(members, list):
        return [], None
    inside = []
    for pattern in members:
        if not isinstance(pattern, str) or not pattern:
            continue
        absolute = Path(os.path.normpath(root / pattern))
        if absolute.is_relative_to(root) and absolute != root:
            inside.append(absolute.relative_to(root).as_posix())
    return inside, workspace.get("exclude")


def _resolution_inputs(root: Path) -> set[Path]:
    """Collect the workspace's manifests and other resolution files."""
    projects = {root}
    members, exclude = _workspace_members(root)
    for pattern in members:
        for member in root.glob(pattern):
            if (
                member.resolve().is_relative_to(root)
                and (member / "pyproject.toml").is_file()
                and not _matches(member, root, exclude)
            ):
                projects.add(member)
    files = {root / "uv.lock"}
    files.update(
        project / name
        for project in projects
        for name in (*_PROJECT_CONFIG, "setup.py", "setup.cfg")
    )
    return {
        path for path in files if path.resolve().is_relative_to(root) and path.is_file()
    }


def _workspace_config(root: Path) -> tuple[Path, dict] | None:
    """Find the nearest uv configuration, including inherited resolver settings."""
    for directory in (root, *root.parents):
        settings = directory / "uv.toml"
        if settings.is_file():
            with settings.open("rb") as file:
                return settings, tomllib.load(file)
        manifest = directory / "pyproject.toml"
        if manifest.is_file():
            uv = _uv_settings(manifest)
            if uv is not None:
                return manifest, uv
    return None


def uv_workspace_fingerprint(root: Path) -> str:
    """Identify the current on-disk inputs for a reviewed uv upgrade."""
    root = root.resolve()
    digest = hashlib.sha256()
    for path in sorted(_resolution_inputs(root)):
        with path.open("rb") as file:
            content = hashlib.file_digest(file, "sha256").digest()
        digest.update(os.fsencode(path))
        digest.update(b"\0")
        digest.update(content)
    if (config := _workspace_config(root)) and config[0].parent != root:
        path, settings = config
        content = (
            path.read_bytes() if path.name == "uv.toml" else repr(settings).encode()
        )
        digest.update(os.fsencode(path))
        digest.update(b"\0")
        digest.update(hashlib.sha256(content).digest())
    return digest.hexdigest()


def _may_hide_workspace_member(
    path: Path, root: Path, members: list[str], exclude: object
) -> bool:
    for pattern in members:
        # Existence checks can miss manifests behind an unsearchable directory.
        if _matches(path, root, [pattern]) and not _matches(path, root, exclude):
            if "**" in Path(pattern).parts or not os.access(path, os.X_OK):
                return True
        prefixes = [str(parent) for parent in Path(pattern).parents if parent.parts]
        if _matches(path, root, prefixes):
            return True
    return False


@contextmanager
def stage_uv_workspace(root: Path) -> Generator[Path]:
    """Copy working files under a temporary parent, preserving relative paths."""
    root = root.resolve()
    members, exclude = _workspace_members(root)
    files = _resolution_inputs(root)
    files.update(
        path
        for parent in root.parents
        for name in _PROJECT_CONFIG
        if (path := parent / name).is_file()
    )
    required_directories = {parent for path in files for parent in path.parents}
    with tempfile.TemporaryDirectory(prefix="toolkit-uv-") as temp:
        stage = Path(temp).resolve()

        def staged(path: Path) -> Path:
            return stage / path.relative_to(path.anchor)

        def ignore(directory: str, names: list[str]) -> set[str]:
            here = Path(directory)
            skipped = _SKIP.intersection(names)
            for name in names:
                if name in skipped:
                    continue
                path = here / name
                if path == stage or _unusable_link(path, root):
                    skipped.add(name)
                elif path.is_dir():
                    if os.access(path, os.R_OK | os.X_OK):
                        continue
                    if path in required_directories or _may_hide_workspace_member(
                        path, root, members, exclude
                    ):
                        raise PermissionError(
                            errno.EACCES, os.strerror(errno.EACCES), str(path)
                        )
                    skipped.add(name)
                elif not path.is_file() or (
                    path not in files and not os.access(path, os.R_OK)
                ):
                    skipped.add(name)
            return skipped

        shutil.copytree(root, staged(root), ignore=ignore)
        for path in files:
            target = staged(path)
            if not target.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)

        yield staged(root)
