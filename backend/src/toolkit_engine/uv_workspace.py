"""Discover uv lockfile owners and stage independent copies for resolution."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
import tempfile
import tomllib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from glob import escape, has_magic
from pathlib import Path
from urllib.parse import urlsplit

_PROJECT_CONFIG = {"pyproject.toml", "uv.toml", ".python-version", ".python-versions"}
_DISTRIBUTION_SUFFIXES = (
    ".whl",
    ".zip",
    ".tar",
    ".tar.gz",
    ".tar.bz2",
    ".tar.xz",
    ".tar.zst",
)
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


def _relative_sources(manifest: Path) -> Iterator[Path]:
    # uv reports malformed project settings if they affect the resolution.
    with suppress(tomllib.TOMLDecodeError, UnicodeError):
        sources = (_uv_settings(manifest) or {}).get("sources")
        if not isinstance(sources, dict):
            return
        for value in sources.values():
            for source in value if isinstance(value, list) else [value]:
                path = source.get("path") if isinstance(source, dict) else None
                if isinstance(path, str) and path and not Path(path).is_absolute():
                    yield Path(os.path.normpath(manifest.parent / path))


def _unusable_link(path: Path) -> bool:
    if not path.is_symlink():
        return False
    if not path.exists():
        return True
    target = path.resolve()
    return any(target == parent.resolve() for parent in path.parents)


def _workspace_members(root: Path) -> tuple[list[str], object]:
    workspace = (_uv_settings(root / "pyproject.toml") or {}).get("workspace")
    if not isinstance(workspace, dict):
        return [], None
    members = workspace.get("members", [])
    if not isinstance(members, list):
        return [], None
    return [pattern for pattern in members if isinstance(pattern, str) and pattern], (
        workspace.get("exclude")
    )


def _workspace_projects(root: Path) -> set[Path]:
    projects = {root}
    members, exclude = _workspace_members(root)
    for pattern in members:
        absolute = Path(os.path.normpath(root / pattern))
        base = root if absolute.is_relative_to(root) else Path(absolute.anchor)
        if base != root:
            common = Path(os.path.commonpath((root, absolute)))
            relative = absolute.relative_to(common)
            if has_magic(str(relative)):
                # Path.glob suppresses permission errors. Staging never walks
                # the parent of external members, so check the glob root here.
                base = common
                for part in relative.parts:
                    if has_magic(part):
                        break
                    base /= part
                try:
                    if not stat.S_ISDIR(base.stat().st_mode):
                        continue
                except FileNotFoundError, NotADirectoryError:
                    continue
                if not os.access(base, os.R_OK | os.X_OK):
                    raise PermissionError(
                        errno.EACCES, os.strerror(errno.EACCES), str(base)
                    )
        for member in base.glob(absolute.relative_to(base).as_posix()):
            if (member / "pyproject.toml").is_file() and not _matches(
                member, root, exclude
            ):
                projects.add(member)
    return projects


def _local_indexes(settings: dict, base: Path) -> Iterator[tuple[Path, bool]]:
    """Yield relative package directories and whether uv reads them as flat indexes."""
    locations = []
    for key in ("find-links", "extra-index-url", "index-url"):
        value = settings.get(key, [])
        for entry in value if isinstance(value, list) else [value]:
            locations.append((entry, key == "find-links"))
    indexes = settings.get("index")
    if isinstance(indexes, list):
        for index in indexes:
            if isinstance(index, dict):
                locations.append((index.get("url"), index.get("format") == "flat"))
    for location, flat in locations:
        if isinstance(location, str) and location and not urlsplit(location).scheme:
            path = Path(location)
            if not path.is_absolute():
                yield Path(os.path.normpath(base / path)), flat


def _index_paths(directory: Path, flat: bool) -> Iterator[Path]:
    if flat:
        yield from directory.iterdir()
        return

    def report_error(error: OSError) -> None:
        raise error

    for folder, _, names in directory.walk(on_error=report_error):
        yield from (folder / name for name in names)


def _resolution_inputs(
    root: Path, *, declared_paths: set[Path] | None = None
) -> tuple[set[Path], set[Path], set[Path]]:
    """Collect project trees, local index directories, and resolution files."""
    projects: set[Path] = set()
    indexes: set[Path] = set()
    files = {root / name for name in {*_PROJECT_CONFIG, "uv.lock"}}
    pending = _workspace_projects(root)
    while pending:
        project = pending.pop()
        projects.add(project)
        manifest = project / "pyproject.toml"
        files.update(
            project / name for name in (*_PROJECT_CONFIG, "setup.py", "setup.cfg")
        )
        if manifest.is_file():
            for dependency in _relative_sources(manifest):
                if declared_paths is not None:
                    declared_paths.add(dependency)
                if dependency.is_file():
                    files.add(dependency)
                elif dependency.is_dir() and dependency not in projects:
                    pending.add(dependency)
                    owner = find_uv_workspace(dependency)
                    if owner not in projects and (owner / "pyproject.toml").is_file():
                        pending.update(_workspace_projects(owner) - projects)
    if config := _workspace_config(root):
        path, settings = config
        for directory, flat in _local_indexes(settings, path.parent):
            if declared_paths is not None:
                declared_paths.add(directory)
            if not directory.is_dir():
                continue
            indexes.add(directory)
            for candidate in _index_paths(directory, flat):
                if candidate.name.endswith(_DISTRIBUTION_SUFFIXES) or (
                    not flat and candidate.suffix in {".html", ".json", ".metadata"}
                ):
                    files.add(candidate)
    return projects, indexes, {path for path in files if path.is_file()}


def uv_local_projects(root: Path) -> set[Path]:
    """The workspace members and the path-source projects their lock describes."""
    with suppress(OSError, ValueError):
        return {project.resolve() for project in _resolution_inputs(root.resolve())[0]}
    return set()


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


def uv_workspace_fingerprint(
    root: Path, applied: Mapping[str, str | None] | None = None
) -> str:
    """Identify the current on-disk inputs for a reviewed uv upgrade.

    ``applied`` maps files this apply has already rewritten to their previous
    text, so a project depending on them still matches its preview.
    """
    root = root.resolve()
    _, _, files = _resolution_inputs(root)
    previous = {Path(path).resolve(): text for path, text in (applied or {}).items()}
    digest = hashlib.sha256()
    for path in sorted(files):
        if (resolved := path.resolve()) in previous:
            if (text := previous[resolved]) is None:
                continue  # Created by this apply, so the preview never saw it.
            content = hashlib.sha256(text.encode("utf-8")).digest()
        else:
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


def _may_hide_workspace_member(path: Path, projects: set[Path]) -> bool:
    for project in projects:
        if not (project / "pyproject.toml").is_file():
            continue
        members, exclude = _workspace_members(project)
        for pattern in members:
            # Existence checks can miss manifests behind an unsearchable directory.
            if _matches(path, project, [pattern]) and not _matches(
                path, project, exclude
            ):
                if "**" in Path(pattern).parts or not os.access(path, os.X_OK):
                    return True
            prefixes = [str(parent) for parent in Path(pattern).parents if parent.parts]
            if _matches(path, project, prefixes):
                return True
    return False


@contextmanager
def stage_uv_workspace(root: Path) -> Iterator[Path]:
    """Copy working files under a temporary parent, preserving relative paths."""
    root = root.resolve()
    declared_paths: set[Path] = set()
    trees, indexes, files = _resolution_inputs(root, declared_paths=declared_paths)
    files.update(
        path
        for source in trees
        for parent in source.parents
        for name in _PROJECT_CONFIG
        if (path := parent / name).is_file()
    )
    required_directories = {
        parent
        for path in trees | indexes | files | declared_paths
        for parent in (path, *path.parents)
    }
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
                if path == stage or _unusable_link(path):
                    skipped.add(name)
                elif path.is_dir():
                    if os.access(path, os.R_OK | os.X_OK):
                        continue
                    if path in required_directories or _may_hide_workspace_member(
                        path, trees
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

        for source in trees:
            if not any(parent in trees for parent in source.parents):
                shutil.copytree(source, staged(source), ignore=ignore)
        for index in indexes:
            staged(index).mkdir(parents=True, exist_ok=True)
        for path in files:
            target = staged(path)
            if not target.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)

        yield staged(root)
