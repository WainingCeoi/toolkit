"""Upgrade project dependencies, runtime pins and GitHub Actions workflows."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import tomllib
from collections.abc import Iterator
from concurrent.futures import Executor
from dataclasses import dataclass
from glob import escape
from pathlib import Path

import yaml
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from . import workflow_updates
from .runtime_releases import RuntimeReleases
from .uv_workspace import (
    find_uv_workspace,
    stage_uv_workspace,
    uv_workspace_fingerprint,
)

_SKIP_DIRS = {
    "node_modules",
    "venv",
    "dist",
    "build",
    "__pycache__",
    "site-packages",
    "vendor",
    "target",
    "coverage",
    "htmlcov",
}
_PINS = {".python-version": "python", ".bun-version": "bun-version"}
_MANIFEST_NAMES = ("pyproject.toml", "package.json", *_PINS)
_WORKFLOWS = Path(".github/workflows")
_PATCH_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_PYTHON_SERIES = re.compile(r"[0-9]+\.[0-9]+")


@dataclass(frozen=True)
class Bump:
    """One dependency to raise: ``name old → new`` in ``table``."""

    name: str
    table: str  # e.g. "project.dependencies" or "devDependencies"
    old: str
    new: str
    major: bool
    raw: str  # the on-disk string verbatim (server-side only)
    raw_new: str  # its replacement (server-side only)


def bump_dict(bump: Bump) -> dict:
    """The wire shape the router returns (raw/raw_new stay server-side)."""
    return {
        "name": bump.name,
        "table": bump.table,
        "old": bump.old,
        "new": bump.new,
        "major": bump.major,
    }


@dataclass(frozen=True)
class Manifest:
    """A dependency manifest or runtime pin found under the scanned root."""

    path: Path
    kind: str  # "uv" | "bun" | "pnpm" | "python" | "bun-version" | "github-actions"
    rel: str  # display path relative to the root, e.g. "backend/pyproject.toml"
    workspace: Path | None = None
    pnpm_lock: Path | None = None

    @property
    def is_runtime(self) -> bool:
        return self.kind in _PINS.values()


# --- Discovery ---


def _validate_folder(folder: str) -> tuple[Path | None, str | None]:
    """A real, absolute directory only: "" or "." would resolve to the server's CWD."""
    if not folder or not folder.strip():
        return None, "❌ No folder given."
    base = Path(folder).expanduser()
    if not base.is_absolute():
        return None, f"❌ Please give an absolute folder path, not: {folder}"
    if not base.is_dir():
        return None, f"❌ Not a folder: {folder}"
    return base, None


def _is_uv_project(path: Path) -> bool:
    """True if a pyproject.toml is a uv-manageable project (not tool-config only)."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return False
    tool = data.get("tool", {})
    if not isinstance(tool, dict):
        tool = {}
    return "project" in data or "dependency-groups" in data or "uv" in tool


def _expand_workspace_pattern(pattern: str) -> Iterator[str]:
    alternatives = re.search(r"\{([^{}]*,[^{}]*)\}", pattern)
    if not alternatives:
        yield pattern
        return
    for part in alternatives[1].split(","):
        yield from _expand_workspace_pattern(
            pattern[: alternatives.start()] + part + pattern[alternatives.end() :]
        )


def _workspace_match(folder: Path, pattern: str) -> bool:
    return any(
        glob
        and (
            folder.full_match(glob)
            or (glob.endswith("/**") and folder.full_match(glob[:-3]))
        )
        for glob in _expand_workspace_pattern(pattern)
    )


def _workspace_contains(relative: Path, packages: object) -> bool:
    if not isinstance(packages, list):
        return False
    matches = [
        pattern
        for pattern in packages
        if isinstance(pattern, str)
        and _workspace_match(relative, pattern.removeprefix("!"))
    ]
    return bool(matches) and not any(p.startswith("!") for p in matches)


def _pnpm_workspace(folder: Path) -> tuple[Path | None, dict]:
    """Find the nearest pnpm workspace and check its package patterns."""
    for root in (folder, *folder.parents):
        config = root / "pnpm-workspace.yaml"
        if not config.is_file():
            continue
        try:
            data = yaml.safe_load(config.read_text(encoding="utf-8"))
        except OSError, ValueError, yaml.YAMLError:
            data = None  # Let pnpm report invalid workspace configuration.
        if not isinstance(data, dict):
            data = {}
        if root == folder:
            return root, data
        if _workspace_contains(folder.relative_to(root), data.get("packages")):
            return root, data
        break
    return None, {}


def _read_package_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _js_manager(folder: Path, package: dict) -> str | None:
    manager = str(package.get("packageManager", "")).partition("@")[0]
    if manager in ("bun", "pnpm"):
        return manager
    if (folder / "bun.lock").is_file() or (folder / "bun.lockb").is_file():
        return "bun"
    if any(
        (folder / name).is_file() for name in (_PNPM_LOCKFILE, "pnpm-workspace.yaml")
    ):
        return "pnpm"
    if (folder / ".bun-version").is_file() or (folder / "bunfig.toml").is_file():
        return "bun"
    return None


def _bun_patterns(package: dict) -> list[str]:
    members = package.get("workspaces")
    if isinstance(members, dict):
        members = members.get("packages")
    if not isinstance(members, list):
        return []
    return [pattern for pattern in members if isinstance(pattern, str)]


def _bun_root(folder: Path, package: dict) -> Path | None:
    """Workspace members update the shared lock, even with a local Bun pin."""
    manager = _js_manager(folder, package)
    if manager == "pnpm":
        return None
    root = folder
    while root != root.parent and not (root / ".git").exists():
        root = root.parent
        parent = _read_package_json(root / "package.json")
        if _workspace_contains(folder.relative_to(root), _bun_patterns(parent)):
            owner = _js_manager(root, parent) or manager
            return root if owner == "bun" else None
    return folder if manager == "bun" else None


def _js_manifest(path: Path, base: Path, package: dict) -> Manifest:
    folder = path.parent
    if root := _bun_root(folder, package):
        workspace = root if root != folder or package.get("workspaces") else None
        return Manifest(path, "bun", str(path.relative_to(base)), workspace)
    workspace, settings = _pnpm_workspace(folder)
    lock_dir = workspace or folder
    if settings.get("sharedWorkspaceLockfile") is False:
        lock_dir = folder
    custom_dir = settings.get("lockfileDir")
    if isinstance(custom_dir, str) and custom_dir:
        lock_dir = ((workspace or folder) / custom_dir).resolve()
    return Manifest(
        path, "pnpm", str(path.relative_to(base)), workspace, lock_dir / _PNPM_LOCKFILE
    )


def _pin_span(
    text: str, pattern: re.Pattern[str] = _PATCH_VERSION
) -> tuple[int, int] | None:
    """Locate a single version while preserving comments and line endings."""
    span = None
    offset = 0
    for line in text.splitlines(keepends=True):
        code = line.partition("#")[0]
        pin = code.strip()
        if pin:
            if span is not None or pattern.fullmatch(pin) is None:
                return None
            start = offset + len(code) - len(code.lstrip())
            span = (start, start + len(pin))
        offset += len(line)
    return span


def _skip_dir(name: str) -> bool:
    return name.startswith(".") or name in _SKIP_DIRS


def _tracked_manifests(folder: Path) -> Iterator[Path]:
    """Read the index once, scoped to the selected part of the worktree."""
    workflows = _WORKFLOWS
    if folder.name == ".github":
        workflows = Path("workflows")
    elif folder.parts[-2:] == _WORKFLOWS.parts:
        workflows = Path()
    output = subprocess.check_output(
        [
            "git",
            "ls-files",
            "-z",
            "--cached",
            "--recurse-submodules",
            "--",
            *(f":(glob)**/{name}" for name in _MANIFEST_NAMES),
            *(f":(glob)**/{workflows / ext}" for ext in ("*.yml", "*.yaml")),
        ],
        cwd=folder,
        stderr=subprocess.PIPE,
    )
    for entry in output.split(b"\0"):
        if not entry:
            continue
        relative = Path(os.fsdecode(entry))
        path = folder / relative
        parents = relative.parts[:-1]
        if path.suffix in (".yml", ".yaml"):
            if path.parent.parts[-2:] != _WORKFLOWS.parts:
                continue
            parents = parents[:-2]
        if any(_skip_dir(part) for part in parents):
            continue
        # An indexed path may be missing or lead through a local symlink.
        if path.is_file() and path.resolve() == path:
            yield path


def _manifest_paths(base: Path) -> Iterator[Path]:
    # A scan can start inside a checkout or span several sibling repositories.
    inside_repo = any((parent / ".git").exists() for parent in base.parents)
    for here, dirs, files in base.walk():
        if (here == base and inside_repo) or ".git" in dirs or ".git" in files:
            dirs.clear()
            yield from _tracked_manifests(here)
            continue
        if here.name == ".github":
            dirs[:] = [name for name in dirs if name == "workflows"]
            continue
        if here.parts[-2:] == _WORKFLOWS.parts:
            dirs.clear()
            for name in files:
                path = here / name
                if (
                    path.suffix in (".yml", ".yaml")
                    and path.is_file()
                    and not path.is_symlink()
                ):
                    yield path
            continue
        dirs[:] = [name for name in dirs if name == ".github" or not _skip_dir(name)]
        for name in _MANIFEST_NAMES:
            if name in files:
                yield here / name


def find_manifests(
    folder: str, *, pin_files: set[Path] | None = None
) -> tuple[list[Manifest], str | None]:
    """Find eligible targets and optionally collect workflow version sources."""
    base, err = _validate_folder(folder)
    if base is None:
        return [], err
    base = base.resolve()  # git reports realpaths; a symlinked root must still match
    try:
        # An unmerged Git path can appear in the index more than once.
        paths = sorted(set(_manifest_paths(base)), key=str)
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip()
        return [], f"❌ Could not list Git-tracked files: {detail}"
    except OSError as exc:
        return [], f"❌ Could not scan project files: {exc}"
    found: list[Manifest] = []
    for path in paths:
        if path.name == "pyproject.toml" and _is_uv_project(path):
            workspace = find_uv_workspace(path.parent)
            found.append(Manifest(path, "uv", str(path.relative_to(base)), workspace))
        elif path.name == "package.json":
            data = _read_package_json(path)
            if any(
                isinstance(data.get(table), dict) and data[table]
                for table in _NPM_TABLES
            ):
                found.append(_js_manifest(path, base, data))
        elif path.suffix in (".yml", ".yaml"):
            found.append(Manifest(path, "github-actions", str(path.relative_to(base))))
        elif path.name in _PINS:
            if path.is_symlink() or not path.is_file():
                continue
            with contextlib.suppress(OSError, UnicodeError):
                text = path.read_text(encoding="utf-8")
                exact = _pin_span(text) is not None
                if exact:
                    found.append(
                        Manifest(path, _PINS[path.name], str(path.relative_to(base)))
                    )
                # A series like 3.14 is valid for setup-python but deliberately
                # follows patch releases. Never turn it into an exact pin.
                if pin_files is not None and (
                    exact
                    or (
                        path.name == ".python-version"
                        and _pin_span(text, _PYTHON_SERIES)
                    )
                ):
                    pin_files.add(path)
    return found, None


def manifest_lock_paths(manifest: Manifest) -> set[Path]:
    """Lockfiles a manifest operation may touch, including inherited locks."""
    folder = manifest.path.parent
    if manifest.kind == "uv":
        return {(manifest.workspace or folder) / "uv.lock"}
    if manifest.kind == "bun":
        return {(manifest.workspace or folder) / "bun.lock"}
    if manifest.kind == "pnpm":
        return {_pnpm_lock_path(manifest)}
    return set()


# --- Subprocess streaming ---


def _terminate(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _stream(
    cmd: list[str],
    folder: str,
    on_message=None,
    is_cancelled=None,
    poll: float = 0.2,
    *,
    env: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """Run ``cmd`` in ``folder``, streaming output lines to ``on_message``."""
    proc = subprocess.Popen(
        cmd,
        cwd=folder,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",  # a native build can emit bytes that are not UTF-8
        bufsize=1,
    )
    lines: list[str] = []
    q: queue.Queue[str | None] = queue.Queue()

    # A reader thread keeps the cancel poll on a fixed cadence when output stalls.
    def _reader() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                q.put(line)
        finally:
            proc.stdout.close()
            q.put(None)  # EOF sentinel, even if the read blew up

    threading.Thread(target=_reader, daemon=True).start()

    while True:
        if is_cancelled is not None and is_cancelled():
            _terminate(proc)
            return False, "\n".join(lines)
        try:
            item = q.get(timeout=poll)
        except queue.Empty:
            continue
        if item is None:
            break
        text = item.rstrip()
        lines.append(text)
        if text and on_message is not None:
            on_message(text)

    proc.wait()
    return proc.returncode == 0, "\n".join(lines)


_LOCK_TIMEOUT = 300


def _lock_refresh(cmd: list[str], folder: str, tool: str) -> tuple[bool, str]:
    """Lockfile-only resolve; a timeout returns False so apply can roll back."""
    exe = shutil.which(cmd[0])
    if exe is None:
        return False, f"❌ {tool} is not installed or not on PATH."
    try:
        proc = subprocess.run(
            [exe, *cmd[1:]],
            cwd=folder,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_LOCK_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return False, f"timed out after {_LOCK_TIMEOUT}s"
    return proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"


# --- uv (pyproject.toml + uv.lock) ---


def run_uv_upgrade(folder, on_message=None, is_cancelled=None) -> tuple[bool, str]:
    """Resolve a candidate lock in the staged project's directory."""
    uv = shutil.which("uv")
    if uv is None:
        return False, "❌ uv is not installed or not on PATH."
    return _stream(
        [uv, "lock", "-U"],
        folder,
        on_message,
        is_cancelled,
        env=dict(os.environ, UV_PROJECT=folder, UV_WORKING_DIR=folder),
    )


def uv_lock_refresh(folder: str) -> tuple[bool, str]:
    """Re-resolve uv.lock: it stores the declared floors, so a bump makes it stale."""
    return _lock_refresh(
        ["uv", "lock", "--project", folder, "--directory", folder], folder, "uv"
    )


def _resolved_uv_versions(lock: Path) -> tuple[dict[str, str], str | None]:
    if not lock.is_file():
        return {}, f"❌ No uv.lock in {lock.parent}."
    try:
        data = tomllib.loads(lock.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return {}, f"❌ Could not read uv.lock: {exc}"
    # A forked resolution can list several versions; those floors are left alone.
    by_name: dict[str, set[str]] = {}
    for pkg in data.get("package", []):
        name, version = pkg.get("name"), pkg.get("version")
        if name and version:
            by_name.setdefault(canonicalize_name(name), set()).add(version)
    versions = {name: v.pop() for name, v in by_name.items() if len(v) == 1}
    return versions, None


def _declared_entries(data: dict) -> list[tuple[str, str]]:
    """Every declared requirement string across the three uv tables we track."""
    entries: list[tuple[str, str]] = []
    project = data.get("project", {})
    for req in project.get("dependencies", []):
        if isinstance(req, str):
            entries.append(("project.dependencies", req))
    for extra, reqs in project.get("optional-dependencies", {}).items():
        for req in reqs:
            if isinstance(req, str):
                entries.append((f"project.optional-dependencies.{extra}", req))
    # PEP 735 groups may hold {"include-group": ...} tables — keep only strings.
    for group, reqs in data.get("dependency-groups", {}).items():
        for req in reqs:
            if isinstance(req, str):
                entries.append((f"dependency-groups.{group}", req))
    return entries


def _uv_bump(table: str, req_str: str, resolved: dict[str, str]) -> Bump | None:
    """A Bump for one requirement, or None if it should be left alone."""
    try:
        req = Requirement(req_str)
    except InvalidRequirement:
        return None  # URL/path/otherwise-unparseable — never touch it
    if req.marker is not None:
        return None
    specs = list(req.specifier)
    if len(specs) != 1:
        return None
    spec = specs[0]
    if spec.operator != ">=":
        return None
    installed = resolved.get(canonicalize_name(req.name))
    if installed is None:
        return None
    try:
        floor, target = Version(spec.version), Version(installed)
    except InvalidVersion:
        return None
    # A local tag ("2.1.0+cpu") makes an invalid ">="; bump to the public version only.
    if target.local is not None:
        installed = target.public
        target = Version(installed)
    if target <= floor:
        return None

    match = re.search(r">=\s*" + re.escape(spec.version), req_str)
    if match is None:
        return None  # couldn't locate it to rewrite safely — skip
    raw_new = (
        req_str[: match.start()]
        + match.group(0).replace(spec.version, installed, 1)
        + req_str[match.end() :]
    )
    return Bump(
        name=req.name,
        table=table,
        old=f">={spec.version}",
        new=f">={installed}",
        major=target.major > floor.major,
        raw=req_str,
        raw_new=raw_new,
    )


def compute_uv_bumps(pyproject_path: Path, resolved: dict[str, str]) -> list[Bump]:
    """The lagging ``>=`` floors across all three uv dependency tables."""
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    bumps = []
    for table, req_str in _declared_entries(data):
        bump = _uv_bump(table, req_str, resolved)
        if bump is not None:
            bumps.append(bump)
    return bumps


# apply only edits lines inside these tables; "pkg>=x" elsewhere is never touched.
_SCANNED_SECTIONS = {
    "project",
    "project.optional-dependencies",
    "dependency-groups",
}


def _section_header(stripped: str) -> str | None:
    if stripped.startswith("[") and stripped.endswith("]") and "=" not in stripped:
        return stripped.strip("[]").strip()
    return None


def apply_uv_bumps(pyproject_path: Path, bumps: list[Bump]) -> None:
    """Rewrite the lagging floors in place, byte-for-byte except the quoted specs."""
    replacements = {b.raw: b.raw_new for b in bumps}  # dedup: same req, two tables
    lines = pyproject_path.read_text(encoding="utf-8", newline="").split("\n")
    section: str | None = None
    seen: set[str] = set()
    for i, line in enumerate(lines):
        stripped = line.strip()
        header = _section_header(stripped)
        if header is not None:
            section = header
            continue
        if section not in _SCANNED_SECTIONS or stripped.startswith("#"):
            continue
        for raw, raw_new in replacements.items():
            for quote in ('"', "'"):
                token = f"{quote}{raw}{quote}"
                if token in line:
                    line = line.replace(token, f"{quote}{raw_new}{quote}")
                    seen.add(raw)
        lines[i] = line
    missing = set(replacements) - seen
    if missing:
        raise ValueError(
            f"could not locate {', '.join(sorted(missing))} in {pyproject_path.name}"
        )
    pyproject_path.write_text("\n".join(lines), encoding="utf-8", newline="")


# --- JavaScript dependencies ---

_NPM_TABLES = ("dependencies", "devDependencies", "optionalDependencies")
_PNPM_LOCKFILE = "pnpm-lock.yaml"
# Bumpable ranges: optional ^, ~ or >= before x.y.z; anything fancier is left alone.
_JS_VERSION = r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?"
_NPM_RANGE = re.compile(rf"^([~^]|>=)?\s*({_JS_VERSION})$")
_PNPM_VERSION = re.compile(_JS_VERSION)


def _bun_lock_error(lock: Path) -> str | None:
    if lock.is_symlink():
        return "Cannot update a symlinked bun.lock."
    if not lock.exists() and lock.with_name("bun.lockb").exists():
        return "Convert bun.lockb to bun.lock before upgrading."
    return None


def _bun_workspace_names(root: Path | None) -> set[str]:
    """Include members outside the scan and packages with no dependencies."""
    if root is None:
        return set()
    package = _read_package_json(root / "package.json")
    patterns = _bun_patterns(package)
    # Visit only possible members and their parent directories.
    prefixes = [
        str(prefix)
        for pattern in patterns
        if not pattern.startswith("!")
        for glob in _expand_workspace_pattern(pattern)
        for prefix in (Path(glob), *Path(glob).parents)
    ]
    names = {package["name"]} if isinstance(package.get("name"), str) else set()
    for folder, dirs, files in root.walk():
        relative = folder.relative_to(root)
        dirs[:] = [
            name
            for name in dirs
            if name not in (".git", "node_modules")
            and _workspace_contains(relative / name, prefixes)
        ]
        if "package.json" not in files or not _workspace_contains(relative, patterns):
            continue
        name = _read_package_json(folder / "package.json").get("name")
        if isinstance(name, str):
            names.add(name)
    return names


def _bun_latest(
    manifest: Manifest, on_message, is_cancelled
) -> tuple[dict[str, str], str | None]:
    """Ask Bun for exact versions in a disposable copy of registry ranges."""
    bun = shutil.which("bun")
    if bun is None:
        return {}, "❌ bun is not installed or not on PATH."
    root = manifest.workspace or manifest.path.parent
    package = _read_package_json(manifest.path)
    local = _bun_workspace_names(manifest.workspace)
    deps = {}
    for table in _NPM_TABLES:
        entries = package.get(table)
        if isinstance(entries, dict):
            for name, version in entries.items():
                if name in local:
                    continue
                if isinstance(version, str) and _NPM_RANGE.fullmatch(version.strip()):
                    deps[name] = version
    if not deps:
        return {}, None
    try:
        with tempfile.TemporaryDirectory(prefix="toolkit-bun-") as temporary:
            project = Path(temporary)
            for name in (".npmrc", "bunfig.toml"):
                if (root / name).is_file():
                    shutil.copyfile(root / name, project / name)
            staged = project / "package.json"
            staged.write_text(json.dumps({"dependencies": deps}), encoding="utf-8")
            ok, log = _stream(
                [
                    bun,
                    "update",
                    "--latest",
                    "--exact",
                    "--lockfile-only",
                    "--ignore-scripts",
                    "--no-env-file",
                ],
                temporary,
                on_message,
                is_cancelled,
            )
            if not ok:
                return {}, f"bun update failed:\n{_tail(log)}"
            latest = json.loads(staged.read_text(encoding="utf-8"))["dependencies"]
            return {name: latest[name] for name in deps if name in latest}, None
    except (OSError, ValueError, KeyError) as exc:
        return {}, f"Could not preview Bun dependencies: {exc}"


def _pnpm_install_command(manifest: Manifest) -> list[str]:
    cmd = [
        "pnpm",
        "install",
        "--lockfile-only",
        "--no-frozen-lockfile",
        "--ignore-scripts",
    ]
    if manifest.workspace is None:
        cmd.append("--ignore-workspace")
    else:
        # Limit installs to the selected project when each member has its own lock.
        cmd.extend(["--filter", "{.}"])
    return cmd


def _pnpm_lock_path(manifest: Manifest) -> Path:
    return manifest.pnpm_lock or manifest.path.with_name(_PNPM_LOCKFILE)


def run_pnpm_upgrade(
    manifest: Manifest, on_message=None, is_cancelled=None
) -> tuple[bool, str]:
    """Refresh pnpm's lockfile without installing node_modules or running scripts."""
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        return False, "❌ pnpm is not installed or not on PATH."
    cmd = _pnpm_install_command(manifest)
    return _stream(
        [pnpm, *cmd[1:]], str(manifest.path.parent), on_message, is_cancelled
    )


def _pnpm_locked_versions(manifest: Manifest) -> dict[str, str]:
    """Direct registry versions from this project's importer, without node_modules."""
    lock = _pnpm_lock_path(manifest)
    if not lock.is_file():
        return {}
    importer_id = Path(os.path.relpath(manifest.path.parent, lock.parent)).as_posix()
    versions: dict[str, str] = {}
    with lock.open(encoding="utf-8") as file:
        for data in yaml.safe_load_all(file):
            if not isinstance(data, dict):
                continue
            importers = data.get("importers")
            if isinstance(importers, dict):
                importer = importers.get(importer_id)
            else:  # Older single-project locks keep dependency tables at the top level.
                importer = data if importer_id == "." else None
            if not isinstance(importer, dict):
                continue
            for table in _NPM_TABLES:
                entries = importer.get(table)
                if not isinstance(entries, dict):
                    continue
                for name, info in entries.items():
                    version = info.get("version") if isinstance(info, dict) else info
                    if isinstance(version, str):
                        release = version.split("(", 1)[0]
                        if _PNPM_VERSION.fullmatch(release):
                            versions[name] = release
    return versions


def pnpm_latest(manifest: Manifest) -> tuple[dict[str, str], str | None]:
    """Merge registry updates over the versions already resolved in the lockfile."""
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        return {}, "❌ pnpm is not installed or not on PATH."
    cmd = [pnpm, "outdated", "--json", "--loglevel", "error"]
    if manifest.workspace is None:
        cmd.append("--ignore-workspace")
    try:
        proc = subprocess.run(
            cmd,
            cwd=manifest.path.parent,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_LOCK_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return {}, f"❌ pnpm outdated timed out after {_LOCK_TIMEOUT}s."
    try:
        outdated = json.loads(proc.stdout.strip() or "{}")
    except json.JSONDecodeError:
        return {}, f"❌ pnpm outdated failed:\n{_tail(proc.stderr or proc.stdout)}"
    if not isinstance(outdated, dict):
        return {}, "❌ Unexpected JSON from pnpm outdated."
    failure = outdated.get("error")
    if isinstance(failure, dict) and "latest" not in failure:
        detail = failure.get("message") or failure.get("code") or "unknown error"
        return {}, f"❌ pnpm outdated failed: {detail}"
    updates = {}
    for name, info in outdated.items():
        version = info.get("latest") if isinstance(info, dict) else None
        if isinstance(version, str) and _PNPM_VERSION.fullmatch(version):
            updates[name] = version
    if proc.returncode not in (0, 1) or (proc.returncode == 1 and not outdated):
        detail = _tail(proc.stderr) or f"exit status {proc.returncode}"
        return {}, f"❌ pnpm outdated failed: {detail}"
    try:
        latest = _pnpm_locked_versions(manifest)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return {}, f"❌ Could not read {_PNPM_LOCKFILE}: {exc}"
    latest.update(updates)
    return latest, None


def pnpm_lock_refresh(manifest: Manifest) -> tuple[bool, str]:
    return _lock_refresh(
        _pnpm_install_command(manifest), str(manifest.path.parent), "pnpm"
    )


# --- Shared package.json bump rules ---


def _semver_release(version: str) -> tuple[int, int, int]:
    """(major, minor, patch) from a semver string, ignoring pre-release/build."""
    core = version.split("+", 1)[0].split("-", 1)[0]
    nums = [int(p) if p.isdigit() else 0 for p in core.split(".")[:3]]
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def _npm_bump(table: str, name: str, declared, latest: str) -> Bump | None:
    """Bump ``name``'s range to ``latest`` keeping its operator, or None."""
    if not isinstance(declared, str) or not isinstance(latest, str):
        return None
    match = _NPM_RANGE.match(declared.strip())
    if match is None:
        return None  # complex range / dist-tag / url / workspace — leave alone
    operator, current = match.group(1) or "", match.group(2)
    # A hyphen in build metadata does not mark a prerelease.
    if "-" in latest.partition("+")[0] and "-" not in current.partition("+")[0]:
        return None
    if _semver_release(latest) <= _semver_release(current):
        return None
    new = f"{operator}{latest}"
    if new == declared.strip():
        return None
    return Bump(
        name=name,
        table=table,
        old=declared,
        new=new,
        major=_semver_release(latest)[0] > _semver_release(current)[0],
        raw=f'"{name}": {json.dumps(declared)}',
        raw_new=f'"{name}": "{new}"',
    )


def compute_npm_bumps(package_json_path: Path, latest: dict[str, str]) -> list[Bump]:
    """Bumps for every declared dependency whose floor lags the latest version."""
    data = json.loads(package_json_path.read_text(encoding="utf-8"))
    bumps = []
    for table in _NPM_TABLES:
        deps = data.get(table)
        if not isinstance(deps, dict):
            continue
        for name, declared in deps.items():
            newest = latest.get(name)
            if not newest:
                continue
            bump = _npm_bump(table, name, declared, newest)
            if bump is not None:
                bumps.append(bump)
    return bumps


_JSON_FIELD = re.compile(r'\s*[{,]\s*("(?:[^"\\]|\\.)*")\s*:\s*')


def _json_value_spans(text: str, offset: int) -> dict[str, tuple[int, int]]:
    """Locate the immediate members of one JSON object without reformatting it."""
    spans = {}
    decoder = json.JSONDecoder()
    while field := _JSON_FIELD.match(text, offset):
        start = field.end()
        _, offset = decoder.raw_decode(text, start)
        spans[json.loads(field[1])] = start, offset
    return spans


def apply_npm_bumps(package_json_path: Path, bumps: list[Bump]) -> None:
    """Rewrite each `"name": "range"` value in place, tolerant of JSON spacing."""
    text = package_json_path.read_text(encoding="utf-8", newline="")
    tables = _json_value_spans(text, 0)
    entries = {
        (table, name): span
        for table in {b.table for b in bumps} & tables.keys()
        for name, span in _json_value_spans(text, tables[table][0]).items()
    }
    edits = []
    for bump in bumps:
        span = entries.get((bump.table, bump.name))
        if span is None or json.loads(text[slice(*span)]) != bump.old:
            raise ValueError(
                f'could not locate "{bump.name}": "{bump.old}" '
                f"in {package_json_path.name}"
            )
        edits.append((*span, bump.new))
    for start, end, version in sorted(edits, reverse=True):
        text = text[:start] + json.dumps(version) + text[end:]
    package_json_path.write_text(text, encoding="utf-8", newline="")


# --- git ---


COMMIT_SUBJECT = "chore(deps): update dependencies"


def git_root(folder: str) -> str | None:
    """The repo root containing ``folder``, or None if it isn't a git repo."""
    proc = subprocess.run(
        ["git", "-C", folder, "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def commit_paths(
    repo_root: str, message: str, paths: list[Path]
) -> tuple[str | None, list[str], str | None]:
    """Commit exactly ``paths``, together, in one commit. (sha, rels, error)."""
    repo = Path(repo_root)
    candidates: list[str] = []
    for path in paths:
        if not path.is_file():
            continue
        path = path.parent.resolve() / path.name
        parent = next((p for p in path.parents if p.samefile(repo)), None)
        if parent is None:
            continue
        relative = path.relative_to(parent)
        # Read the directory entries: Git pathspecs need the on-disk spelling.
        matches = repo.glob(escape(str(relative)), case_sensitive=False)
        alias = None
        for match in matches:
            name = match.relative_to(repo)
            if name.parts == relative.parts:
                alias = name
                break
            if match.is_file() and match.samefile(path):
                alias = name
        if alias is not None:
            candidates.append(str(alias))

    nothing = "❌ Nothing to commit — the manifests and lockfiles are unchanged."
    if not candidates:
        return None, [], nothing
    # Workflow filenames may contain Git pathspec metacharacters such as [ ].
    git = ["git", "--literal-pathspecs", "-C", repo_root]
    # Check every target before staging any: a failed commit resets these paths.
    staged = subprocess.run(
        [*git, "diff", "--cached", "--quiet", "--", *candidates],
        capture_output=True,
        text=True,
    )
    if staged.returncode == 1:
        return (
            None,
            [],
            (
                "❌ Target files already have staged changes. "
                "Commit or unstage those changes before applying with a commit."
            ),
        )
    if staged.returncode != 0:
        return None, [], f"❌ Could not check staged changes: {staged.stderr.strip()}"

    rels: list[str] = []
    for rel in candidates:
        added = subprocess.run(
            [*git, "add", "--", rel],
            capture_output=True,
            text=True,
        )
        if added.returncode == 0:  # a gitignored file fails here and is skipped
            rels.append(rel)

    if not rels:
        return None, [], nothing
    diff = subprocess.run([*git, "diff", "--cached", "--quiet", "--", *rels])
    if diff.returncode == 0:  # 0 == no staged changes for these paths
        return None, [], nothing

    commit = subprocess.run(
        [*git, "commit", "-m", message, "--", *rels],
        capture_output=True,
        text=True,
    )
    if commit.returncode != 0:
        # git add staged them; a rejected commit must not leave them in the index.
        subprocess.run([*git, "reset", "-q", "--", *rels], capture_output=True)
        detail = (
            commit.stderr.strip()
            or commit.stdout.strip()
            or "a git hook rejected the commit"
        )
        return None, [], f"❌ git commit failed: {detail}"
    sha = subprocess.run(
        [*git, "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
    )
    return sha.stdout.strip() or None, rels, None


# --- Runtime pins ---


def _toml_table(data: dict, key: str) -> dict:
    table = data.get(key, {})
    if not isinstance(table, dict):
        raise ValueError(f"Expected {key} to be a TOML table.")
    return table


def _requires_python(data: dict) -> str:
    return _toml_table(data, "project").get("requires-python", "")


def _python_requirement(folder: Path) -> SpecifierSet:
    nearest: str | None = None
    for directory in (folder, *folder.parents):
        pyproject = directory / "pyproject.toml"
        if not pyproject.is_file():
            continue
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        if nearest is None:
            nearest = _requires_python(data)
        if "workspace" not in _toml_table(_toml_table(data, "tool"), "uv"):
            continue
        # uv combines the Python requirements of all workspace members.
        proc = subprocess.run(
            [
                "uv",
                "workspace",
                "list",
                "--paths",
                "--offline",
                "--no-cache",
                "--no-python-downloads",
            ],
            cwd=folder,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode:
            raise ValueError(
                _tail(proc.stderr) or "Could not list uv workspace members."
            )
        requirements = []
        for member in proc.stdout.splitlines():
            member_path = folder / member / "pyproject.toml"
            member_data = tomllib.loads(member_path.read_text(encoding="utf-8"))
            requirements.append(_requires_python(member_data))
        return SpecifierSet(",".join(filter(None, requirements)))
    return SpecifierSet(nearest or "")


def _runtime_bump(
    manifest: Manifest, releases: RuntimeReleases
) -> tuple[Bump | None, str | None]:
    path = manifest.path
    if path.is_symlink():
        return None, "The runtime pin is a symbolic link."
    try:
        original = path.read_text(encoding="utf-8", newline="")
        if manifest.kind == "python":
            requirement = _python_requirement(path.parent)
    except (OSError, TypeError, ValueError, subprocess.TimeoutExpired) as exc:
        return None, f"❌ Could not read runtime settings: {exc}"
    span = _pin_span(original)
    if span is None:
        return None, None
    start, end = span
    old = original[start:end]
    current = Version(old)
    if manifest.kind == "python":
        series = f"{current.major}.{current.minor}"
        versions, error = releases.python(path.parent, series)
        if error:
            return None, error
        stable = (Version(item) for item in versions if _PATCH_VERSION.fullmatch(item))
        latest = max(
            (
                v
                for v in stable
                if v.release[:2] == current.release[:2] and v in requirement
            ),
            default=current,
        )
    else:
        try:
            latest = Version(releases.tool("bun"))
        except ValueError as exc:
            return None, str(exc)
    if latest <= current:
        return None, None
    new = str(latest)
    return (
        Bump(
            "Python" if manifest.kind == "python" else "Bun",
            path.name,
            old,
            new,
            current.major != latest.major,
            original,
            original[:start] + new + original[end:],
        ),
        None,
    )


# --- Per-manifest orchestration (used by the router) ---

UV_PREVIEW_STALE = "The uv project changed since the preview. Scan again."
PREVIEW_STALE = "The target changed since the preview. Scan again."


@dataclass(frozen=True)
class UvScan:
    versions: dict[str, str]
    fingerprint: str = ""
    error: str | None = None


def _scan_uv_workspace(workspace: Path, on_message, is_cancelled) -> UvScan:
    try:
        fingerprint = uv_workspace_fingerprint(workspace)
        with stage_uv_workspace(workspace) as staged:
            ok, log = run_uv_upgrade(str(staged), on_message, is_cancelled)
            if is_cancelled is not None and is_cancelled():
                return UvScan({})
            if not ok:
                return UvScan({}, error=f"uv lock -U failed:\n{_tail(log)}")
            versions, error = _resolved_uv_versions(staged / "uv.lock")
        if uv_workspace_fingerprint(workspace) != fingerprint:
            return UvScan({}, error=UV_PREVIEW_STALE)
        return UvScan(versions, fingerprint, error)
    except (OSError, ValueError) as exc:
        return UvScan({}, error=f"Could not preview uv dependencies: {exc}")


def scan_manifest(
    manifest: Manifest,
    on_message=None,
    is_cancelled=None,
    *,
    releases: RuntimeReleases | None = None,
    uv_scans: dict[Path, UvScan] | None = None,
    pin_files: set[Path] | None = None,
    lookups: Executor | None = None,
) -> dict:
    """Preview version updates, refreshing the live pnpm lockfile."""
    out = {"rel": manifest.rel, "kind": manifest.kind, "bumps": [], "error": None}
    if manifest.kind == "github-actions":
        out.update(
            workflow_updates.scan(
                manifest.path,
                releases or RuntimeReleases(),
                pin_files or set(),
                lookups,
                is_cancelled,
            )
        )
        return out
    if manifest.is_runtime:
        bump, out["error"] = _runtime_bump(manifest, releases or RuntimeReleases())
        bumps = [bump] if bump else []
    elif manifest.kind == "uv":
        workspace = manifest.workspace or find_uv_workspace(manifest.path.parent)
        if uv_scans is None:
            uv_scans = {}
        if workspace not in uv_scans:
            uv_scans[workspace] = _scan_uv_workspace(
                workspace, on_message, is_cancelled
            )
        preview = uv_scans[workspace]
        if is_cancelled is not None and is_cancelled():
            return out
        if preview.error:
            out["error"] = preview.error
            return out
        bumps = compute_uv_bumps(manifest.path, preview.versions)
        out["uv_fingerprint"] = preview.fingerprint
    else:
        if manifest.kind == "bun":
            (lock,) = manifest_lock_paths(manifest)
            if problem := _bun_lock_error(lock):
                out["error"] = problem
                return out
            out["bun_lock"] = str(lock)
            latest, err = _bun_latest(manifest, on_message, is_cancelled)
        else:
            ok, log = run_pnpm_upgrade(manifest, on_message, is_cancelled)
            if is_cancelled is not None and is_cancelled():
                return out
            if not ok:
                out["error"] = f"pnpm install --lockfile-only failed:\n{_tail(log)}"
                return out
            latest, err = pnpm_latest(manifest)
        if err:
            out["error"] = err
            return out
        bumps = compute_npm_bumps(manifest.path, latest)
    out["bumps"] = [bump_dict(b) for b in bumps]
    return out


def _write_result(manifest: Manifest) -> dict:
    return {
        "rel": manifest.rel,
        "kind": manifest.kind,
        "written": 0,
        "bumps": [],
        "error": None,
        "changed": [],
        "originals": {},
    }


def _reviewed_uv_bumps(path: Path, preview: dict) -> list[Bump]:
    versions: dict[str, str] = {
        canonicalize_name(bump["name"]): bump["new"].removeprefix(">=")
        for bump in preview["bumps"]
    }
    return compute_uv_bumps(path, versions)


def write_reviewed_uv_workspace(
    workspace: Path,
    targets: list[tuple[Manifest, dict]],
) -> list[dict]:
    """Relock reviewed changes in a copy before publishing the updated files."""
    results = [_write_result(manifest) for manifest, _ in targets]
    pending = []
    for (manifest, preview), result in zip(targets, results, strict=True):
        result["error"] = preview["error"]
        if preview["bumps"]:
            pending.append((manifest.path, preview, result))
    if not pending:
        return results

    originals: dict[str, str | None] = {}
    try:
        fingerprint = pending[0][1]["uv_fingerprint"]
        if uv_workspace_fingerprint(workspace) != fingerprint:
            raise ValueError(UV_PREVIEW_STALE)
        with stage_uv_workspace(workspace) as staged:
            edits = []
            for path, preview, result in pending:
                staged_path = staged / path.relative_to(workspace)
                bumps = _reviewed_uv_bumps(staged_path, preview)
                if [bump_dict(bump) for bump in bumps] != preview["bumps"]:
                    raise ValueError(UV_PREVIEW_STALE)
                apply_uv_bumps(staged_path, bumps)
                edits.append((path, staged_path, result, preview["bumps"]))
            ok, log = uv_lock_refresh(str(staged))
            if not ok:
                raise ValueError(f"uv lock failed:\n{_tail(log)}")
            lock, candidate = workspace / "uv.lock", staged / "uv.lock"
            changes = {
                path: staged_path.read_bytes() for path, staged_path, _, _ in edits
            }
            changes[lock] = candidate.read_bytes()
        snapshots = {
            path: path.read_bytes() if path.is_file() else None for path in changes
        }
        if uv_workspace_fingerprint(workspace) != fingerprint:
            raise ValueError(UV_PREVIEW_STALE)
        for path, content in changes.items():
            original = snapshots[path]
            if content != original:
                originals[str(path)] = (
                    original.decode("utf-8") if original is not None else None
                )
                path.write_bytes(content)
        for path, _, result, bumps in edits:
            changed = [file for file in (path, lock) if str(file) in originals]
            result.update(
                written=len(bumps),
                bumps=bumps,
                changed=changed,
                originals={str(file): originals[str(file)] for file in changed},
            )
    except (OSError, ValueError) as exc:
        with contextlib.suppress(OSError):
            restore(originals)
        for _, _, result in pending:
            result["error"] = str(exc)
    return results


def write_manifest(manifest: Manifest, *, preview: dict) -> dict:
    """Apply a reviewed pin, workflow or JavaScript update without committing."""
    result = _write_result(manifest)
    if preview["error"] or not preview["bumps"]:
        result["error"] = preview["error"]
        return result
    originals: dict[str, str | None] = {}
    try:
        if manifest.is_runtime or manifest.kind == "github-actions":
            path = manifest.path
            if path.resolve() != path or not path.is_file():
                raise ValueError(PREVIEW_STALE)
            original = path.read_text(encoding="utf-8", newline="")
            if manifest.is_runtime:
                change = preview["bumps"][0]
                span = _pin_span(original)
                if span is None or original[slice(*span)] != change["old"]:
                    raise ValueError(PREVIEW_STALE)
                start, end = span
                updated = original[:start] + change["new"] + original[end:]
            else:
                updated = workflow_updates.apply(original, preview)
                if updated is None:
                    raise ValueError(PREVIEW_STALE)
            if (
                path.resolve() != path
                or path.read_text(encoding="utf-8", newline="") != original
            ):
                raise ValueError(PREVIEW_STALE)
            originals[str(path)] = original
            path.write_text(updated, encoding="utf-8", newline="")
            result.update(
                written=len(preview["bumps"]),
                bumps=preview["bumps"],
                changed=[path],
                originals=originals,
            )
            return result
        return _write_js_manifest(manifest, result, originals, preview)
    except Exception as exc:  # noqa: BLE001 — one bad manifest fails on its own
        with contextlib.suppress(OSError):  # a rollback that cannot write is moot here
            restore(originals)
        result["error"] = f"❌ {exc}"
        return result


def _write_js_manifest(
    manifest: Manifest, result: dict, originals: dict[str, str | None], preview: dict
) -> dict:
    original = manifest.path.read_text(encoding="utf-8", newline="")
    data = json.loads(original)
    bumps = []
    for change in preview["bumps"]:
        entries = data.get(change["table"]) if isinstance(data, dict) else None
        if (
            not isinstance(entries, dict)
            or entries.get(change["name"]) != change["old"]
        ):
            raise ValueError(PREVIEW_STALE)
        bumps.append(Bump(**change, raw=change["old"], raw_new=change["new"]))

    (lock,) = manifest_lock_paths(manifest)
    if manifest.kind == "bun":
        local = _bun_workspace_names(manifest.workspace)
        if preview.get("bun_lock") != str(lock) or any(b.name in local for b in bumps):
            raise ValueError(PREVIEW_STALE)
        if problem := _bun_lock_error(lock):
            raise ValueError(problem)
    originals.update(
        {
            str(manifest.path): original,
            str(lock): lock.read_text(encoding="utf-8", newline="")
            if lock.is_file()
            else None,
        }
    )

    apply_npm_bumps(manifest.path, bumps)
    if manifest.kind == "bun":
        ok, log = _lock_refresh(
            ["bun", "install", "--lockfile-only", "--ignore-scripts", "--no-env-file"],
            str(lock.parent),
            "bun",
        )
        if ok and not lock.is_file():
            ok, log = False, "Bun did not write bun.lock."
    else:
        ok, log = pnpm_lock_refresh(manifest)
    if not ok:
        restore(originals)
        result["error"] = f"{manifest.kind} lock refresh failed:\n{_tail(log)}"
        return result

    result["written"] = len(bumps)
    result["bumps"] = [bump_dict(b) for b in bumps]
    result["changed"] = [manifest.path] + ([lock] if lock.is_file() else [])
    result["originals"] = originals
    return result


def restore(originals: dict[str, str | None]) -> None:
    """Undo writes: restore each captured file, or delete one we newly created."""
    for path_str, text in originals.items():
        path = Path(path_str)
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(text, encoding="utf-8", newline="")


def _tail(log: str, lines: int = 15) -> str:
    return "\n".join(log.splitlines()[-lines:])
