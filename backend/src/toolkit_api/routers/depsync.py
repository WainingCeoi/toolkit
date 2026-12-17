"""Dependency Upgrader: scan and update packages, runtime pins and CI."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from toolkit_engine import depsync
from toolkit_engine.runtime_releases import RuntimeReleases
from toolkit_engine.uv_workspace import is_uv_workspace, uv_workspace_fingerprint

from ..deps import JobsDep
from ..jobs import JobRegistry
from ..schemas import JobStartedOut

router = APIRouter(prefix="/deps", tags=["deps"])

# Folders and lockfiles with a scan or an apply in flight.
_busy_roots: set[str] = set()
_busy_lock = threading.Lock()
_BUSY = "⏳ An upgrade is already running for this folder."
_MAX_APPLY_WORKERS = 4
_PROJECT_COMPONENTS = {"backend", "frontend"}


class _BusyError(Exception):
    """Another scan or apply already owns this folder."""


class _StalePreviewError(ValueError):
    """The reviewed uv inputs changed after scanning."""


def _root_key(folder: str) -> str:
    return str(Path(folder).expanduser().resolve())


@contextmanager
def _exclusive_root(
    root: str, manifests: Iterable[depsync.Manifest]
) -> Iterator[dict[depsync.Manifest, set[Path]]]:
    roots = {root}
    locks = {}
    for manifest in manifests:
        paths = depsync.manifest_lock_paths(manifest)
        locks[manifest] = {path.resolve() for path in paths}
        roots.update(map(str, locks[manifest]))
        if manifest.workspace is not None:
            roots.add(str(manifest.workspace))
        if manifest.pnpm_lock is not None:
            roots.add(str(manifest.pnpm_lock.parent))
    with _busy_lock:
        # Nested scans and workspace siblings may write the same lockfile.
        if any(
            Path(here).is_relative_to(other) or Path(other).is_relative_to(here)
            for here in roots
            for other in _busy_roots
        ):
            raise _BusyError(_BUSY)
        _busy_roots.update(roots)
    try:
        yield locks
    finally:
        with _busy_lock:
            _busy_roots.difference_update(roots)


_NO_MANIFESTS = (
    "❌ No supported dependency manifests, runtime pins or GitHub Actions "
    "workflows found. In Git repositories, only tracked files are scanned."
)
_NOT_A_REPO = (
    "❌ A project is outside a Git repository. Uncheck “Commit after applying” "
    "or initialize a repository, commit the project files, and scan again."
)


class ScanIn(BaseModel):
    folder: str


class ApplyIn(BaseModel):
    folder: str
    scan_job_id: str
    project_roots: list[str] = Field(default_factory=list, min_length=1)
    commit: bool = True
    message: str | None = None  # blank falls back to depsync.COMMIT_SUBJECT


class BumpOut(BaseModel):
    name: str
    table: str
    old: str
    new: str
    major: bool
    old_sha: str | None = None
    new_sha: str | None = None


class TargetResultOut(BaseModel):
    rel: str
    kind: str
    written: int
    bumps: list[BumpOut]
    error: str | None = None


class CommitOut(BaseModel):
    sha: str | None = None
    files: list[str]


class ApplyOut(BaseModel):
    results: list[TargetResultOut]
    commits: list[CommitOut]
    written_total: int


def _project_git_root(folder: Path) -> Path | None:
    try:
        git_root = depsync.git_root(str(folder))
    except OSError:
        # A checkout can still be grouped if Git is unavailable on the backend.
        return next(
            (
                parent
                for parent in (folder, *folder.parents)
                if (parent / ".git").exists()
            ),
            None,
        )
    root = Path(git_root).resolve() if git_root else None
    return root if root is not None and folder.is_relative_to(root) else None


def _project_roots(root: Path, manifests: list[depsync.Manifest]) -> dict[Path, Path]:
    """Identify projects for scheduling and display."""
    # A workflow belongs to the project containing .github/, including outside Git.
    locations = {
        m.path.parent: m.path.parents[2]
        if m.kind == "github-actions" and m.path.parents[2].is_relative_to(root)
        else m.path.parent
        for m in manifests
    }
    folders = set(locations.values())
    components = {folder.relative_to(root).parts[0] for folder in folders - {root}}
    single_project = (
        root in folders
        or any((root / name).is_file() for name in ("pyproject.toml", "package.json"))
        or components <= _PROJECT_COMPONENTS
    )

    component_parents = {
        directory.parent
        for folder in folders
        for directory in (folder, *folder.parents)
        if directory.name in _PROJECT_COMPONENTS
        and directory.parent.is_relative_to(root)
    }
    paired_projects = {
        parent
        for parent in component_parents
        if all((parent / name).is_dir() for name in _PROJECT_COMPONENTS)
    }

    workspaces: dict[Path, Path] = {}
    for manifest in manifests:
        folder, workspace = manifest.path.parent, manifest.workspace
        if workspace is None or (
            manifest.kind == "uv"
            and workspace == folder
            and not is_uv_workspace(folder)
        ):
            continue
        previous = workspaces.get(folder)
        if previous is None or workspace.is_relative_to(previous):
            workspaces[folder] = workspace
    workspace_roots = set(workspaces.values())

    projects = {}
    for folder in folders:
        # Keep a frontend/backend pair together, including inside a shared repo.
        paired = (
            folder
            if folder in paired_projects
            else next(
                (
                    component.parent
                    for component in (folder, *folder.parents)
                    if component.name in _PROJECT_COMPONENTS
                    and component.parent in paired_projects
                ),
                None,
            )
        )
        if paired is not None:
            projects[folder] = paired
            continue
        fallback = root if single_project else root / folder.relative_to(root).parts[0]
        workspace = workspaces.get(
            folder, folder if folder in workspace_roots else None
        )
        # A package-manager workspace can be one component of the larger project.
        if workspace in (fallback / "backend", fallback / "frontend"):
            workspace = None
        projects[folder] = _project_git_root(folder) or workspace or fallback
    return {folder: projects[location] for folder, location in locations.items()}


def _scan_batches(
    manifests: list[depsync.Manifest], locks: dict[depsync.Manifest, set[Path]]
) -> list[list[depsync.Manifest]]:
    """Only shared resolution work and live lockfile writes need a queue."""
    uv_roots = {m.workspace or m.path.parent for m in manifests if m.kind == "uv"}
    resources = {}
    for manifest in manifests:
        folder = manifest.path.parent
        if manifest.kind == "uv":
            # All members use the same staged resolution and fingerprint.
            resources[manifest] = {manifest.workspace or folder}
        elif manifest.kind == "pnpm":
            paths = {folder, manifest.workspace or folder, *locks[manifest]}
            # uv copies the whole tree. Don't change files under it mid-copy.
            resources[manifest] = paths | {
                root for root in uv_roots if any(p.is_relative_to(root) for p in paths)
            }
        else:
            # Bun uses a private copy. Runtime pins and workflows are read-only.
            resources[manifest] = set()
    batches = _resource_batches(resources)
    # Start long registry lookups before local Python catalog queries.
    return sorted(batches, key=lambda batch: batch[0].kind == "python")


def _apply_batches(
    manifests: list[depsync.Manifest],
    projects: dict[Path, Path],
    locks: dict[depsync.Manifest, set[Path]],
) -> list[list[depsync.Manifest]]:
    """Keep writes within each project and across shared resources in order."""
    resources = {}
    uv_config_folders = {m.path.parent for m in manifests if m.kind in {"uv", "python"}}
    for manifest in manifests:
        folder = manifest.path.parent
        paths = {projects[folder], folder, manifest.path, *locks[manifest]}
        if manifest.workspace is not None:
            paths.add(manifest.workspace)
        if manifest.kind == "uv":
            workspace = manifest.workspace or folder
            # uv staging reads ancestor manifests and interpreter pins too.
            paths.update(
                parent for parent in workspace.parents if parent in uv_config_folders
            )
        resources[manifest] = paths
    return _resource_batches(resources)


def _resource_batches(
    resources: dict[depsync.Manifest, set[Path]],
) -> list[list[depsync.Manifest]]:
    """Join manifests that share a resource, preserving order within each batch."""
    parents = {manifest: manifest for manifest in resources}

    def leader(item: depsync.Manifest) -> depsync.Manifest:
        while parents[item] != item:
            item = parents[item]
        return item

    owners: dict[Path, depsync.Manifest] = {}
    for manifest, paths in resources.items():
        for path in paths:
            owner = owners.setdefault(path.resolve(), manifest)
            parents[leader(manifest)] = leader(owner)

    batches: dict[depsync.Manifest, list[depsync.Manifest]] = {}
    for manifest in resources:
        batches.setdefault(leader(manifest), []).append(manifest)
    return list(batches.values())


def _run_batches(
    batches: list[list[depsync.Manifest]],
    process: Callable[[list[depsync.Manifest]], list[dict]],
    *,
    max_workers: int | None = None,
) -> list[dict]:
    if len(batches) == 1:
        return process(batches[0])
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        return [result for batch in pool.map(process, batches) for result in batch]


@router.post("/scan", response_model=JobStartedOut)
def scan(req: ScanIn, jobs: JobsDep) -> JobStartedOut:
    """Scan for package, Python, Bun and GitHub Actions workflow updates.

    Supply an absolute folder. In Git repositories, the scan only targets
    tracked files. It previews uv, Bun and CI updates and refreshes pnpm
    lockfiles. Review the job result, then pass its job_id as scan_job_id
    to POST /deps/apply.
    """
    manifests, err = depsync.find_manifests(req.folder)
    if err:
        raise HTTPException(status_code=400, detail=err)
    if not manifests:
        raise HTTPException(status_code=400, detail=_NO_MANIFESTS)
    root = str(Path(req.folder).expanduser())
    canonical_root = _root_key(root)

    def worker(job):
        with _exclusive_root(canonical_root, manifests) as locks:
            releases = RuntimeReleases()
            pin_files = {m.path for m in manifests if m.is_runtime}
            projects = _project_roots(Path(canonical_root), manifests)
            completed = 0
            progress_lock = threading.Lock()

            def report(message: str, *, finished: bool = False) -> None:
                # Parallel checks must publish counts in completion order.
                nonlocal completed
                with progress_lock:
                    if finished:
                        completed += 1
                    job.set_message(
                        message, phase="scan", current=completed, total=len(manifests)
                    )

            def scan_batch(batch: list[depsync.Manifest]) -> list[dict]:
                targets = []
                uv_scans: dict[Path, depsync.UvScan] = {}
                for manifest in batch:
                    if job.cancelled:
                        break
                    report(f"Scanning {manifest.rel} …")
                    target = depsync.scan_manifest(
                        manifest,
                        on_message=lambda line, rel=manifest.rel: report(
                            f"{rel}: {line}"
                        ),
                        is_cancelled=lambda: job.cancelled,
                        releases=releases,
                        uv_scans=uv_scans,
                        pin_files=pin_files,
                        lookups=lookups,
                    )
                    project = projects[manifest.path.parent]
                    target["project"] = {
                        "root": str(project),
                        "name": project.name or str(project),
                    }
                    target["project_rel"] = manifest.path.relative_to(
                        project
                    ).as_posix()
                    targets.append(target)
                    report(manifest.rel, finished=True)
                return targets

            batches = _scan_batches(manifests, locks)
            # Share one pool across all workflows, even for a single CI file.
            with ThreadPoolExecutor() as lookups:
                targets = _run_batches(batches, scan_batch)
            if job.cancelled:
                return None
            listed = {
                manifest.rel: position for position, manifest in enumerate(manifests)
            }
            targets.sort(key=lambda target: listed[target["rel"]])
            return {
                "root": root,
                "targets": targets,
                "total_bumps": sum(len(t["bumps"]) for t in targets),
            }

    job = jobs.submit("dep-upgrade", [], worker)
    return JobStartedOut(job_id=job.id)


@router.post(
    "/apply",
    response_model=ApplyOut,
    openapi_extra={
        "x-toolkit-confirm": (
            "Write manifests, locks, runtime pins and CI, with optional Git commits."
        )
    },
)
def apply(req: ApplyIn, jobs: JobsDep) -> ApplyOut:
    """Apply reviewed package, runtime and GitHub Actions workflow updates.

    Applies the completed scan named by scan_job_id for the same absolute
    folder. To limit the updates, pass project_roots with the exact project.root
    values of one or more projects with updates. Omit it for the entire scan.
    By default, changes are committed to Git. Set commit to false to skip commits,
    or set message for a custom subject. Returns per-target results and commits.
    """
    manifests, err = depsync.find_manifests(req.folder)
    if err:
        raise HTTPException(status_code=400, detail=err)
    root = _root_key(req.folder)
    targets = _scan_for_apply(req.scan_job_id, root, jobs)["targets"]
    if req.project_roots:
        selected = set(req.project_roots)
        eligible = {t["project"]["root"] for t in targets if t["bumps"]}
        if not selected <= eligible:
            raise HTTPException(
                status_code=400,
                detail="Select one or more projects with updates from this scan.",
            )
        targets = [t for t in targets if t["project"]["root"] in selected]

    reviewed = {(t["rel"], t["kind"]): t for t in targets}
    # Whole scans also detect new uv projects. For selected projects the uv
    # fingerprint still checks all workspace members, including unselected ones.
    manifests = [
        m
        for m in manifests
        if (m.rel, m.kind) in reviewed or (m.kind == "uv" and not req.project_roots)
    ]

    # Check git up front, so a non-repo never leaves manifests edited.
    if req.commit:
        for manifest in manifests:
            if depsync.git_root(str(manifest.path.parent)) is None:
                raise HTTPException(status_code=400, detail=_NOT_A_REPO)

    try:
        with _exclusive_root(root, manifests) as locks:
            return _apply_manifests(manifests, req, root, locks, reviewed=reviewed)
    except (_BusyError, _StalePreviewError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


def _scan_for_apply(scan_job_id: str, root: str, jobs: JobRegistry) -> dict:
    job = jobs.get(scan_job_id)
    if job is not None and job.tool == "dep-upgrade":
        snapshot = job.snapshot()
        result = snapshot["result"]
        if (
            snapshot["state"] == "done"
            and result is not None
            and "targets" in result
            and _root_key(result["root"]) == root
        ):
            return result
    raise HTTPException(
        status_code=409, detail="The preview is no longer available. Scan again."
    )


def _reviewed_uv_workspaces(
    manifests: list[depsync.Manifest], reviewed: dict[tuple[str, str], dict]
) -> dict[Path, list[tuple[depsync.Manifest, dict]]]:
    reviewed_paths = {rel for rel, kind in reviewed if kind == "uv"}
    uv_targets = [manifest for manifest in manifests if manifest.kind == "uv"]
    if reviewed_paths != {manifest.rel for manifest in uv_targets}:
        raise _StalePreviewError(depsync.UV_PREVIEW_STALE)

    groups: dict[Path, list[tuple[depsync.Manifest, dict]]] = {}
    fingerprints: dict[Path, str] = {}
    for manifest in uv_targets:
        workspace = manifest.workspace or manifest.path.parent
        target = reviewed[manifest.rel, manifest.kind]
        groups.setdefault(workspace, []).append((manifest, target))
        if target["error"]:
            continue
        if workspace not in fingerprints:
            try:
                fingerprints[workspace] = uv_workspace_fingerprint(workspace)
            except OSError:
                raise _StalePreviewError(depsync.UV_PREVIEW_STALE) from None
        if target.get("uv_fingerprint") != fingerprints[workspace]:
            raise _StalePreviewError(depsync.UV_PREVIEW_STALE)

    return groups


def _apply_manifests(
    manifests: list[depsync.Manifest],
    req: ApplyIn,
    canonical_root: str,
    locks: dict[depsync.Manifest, set[Path]],
    *,
    reviewed: dict[tuple[str, str], dict],
) -> ApplyOut:
    reviewed_uv = _reviewed_uv_workspaces(manifests, reviewed)

    def turn(target: depsync.Manifest, uv_order: dict[Path, int]) -> tuple[bool, int]:
        workspace = target.workspace or target.path.parent
        # Resolve dependencies with the current pins before switching versions.
        return target.is_runtime, uv_order.get(workspace, 0)

    def apply_project(batch: list[depsync.Manifest]) -> list[dict]:
        workspaces = {
            manifest.workspace or manifest.path.parent
            for manifest in batch
            if manifest.kind == "uv"
        }
        remaining_uv = {
            workspace: targets
            for workspace, targets in reviewed_uv.items()
            if workspace in workspaces
        }
        uv_order = {workspace: rank for rank, workspace in enumerate(remaining_uv)}
        results = []
        for manifest in sorted(batch, key=lambda target: turn(target, uv_order)):
            if manifest.kind == "uv":
                workspace = manifest.workspace or manifest.path.parent
                if targets := remaining_uv.pop(workspace, None):
                    results.extend(
                        depsync.write_reviewed_uv_workspace(workspace, targets)
                    )
            else:
                results.append(
                    depsync.write_manifest(
                        manifest, preview=reviewed[manifest.rel, manifest.kind]
                    )
                )
        return results

    projects = _project_roots(Path(canonical_root), manifests)
    batches = _apply_batches(manifests, projects, locks)
    write_order = _run_batches(batches, apply_project, max_workers=_MAX_APPLY_WORKERS)

    # Keep commit order deterministic across batches.
    uv_order = {workspace: rank for rank, workspace in enumerate(reviewed_uv)}
    ordered = sorted(manifests, key=lambda target: turn(target, uv_order))
    positions = {}
    first_uv_position: dict[Path, int] = {}
    for position, manifest in enumerate(ordered):
        if manifest.kind == "uv":
            workspace = manifest.workspace or manifest.path.parent
            position = first_uv_position.setdefault(workspace, position)
        positions[manifest.rel] = position
    results = sorted(write_order, key=lambda result: positions[result["rel"]])
    commits: list[dict] = []

    if req.commit:
        subject = (req.message or "").strip() or depsync.COMMIT_SUBJECT
        groups: dict[str, dict[Path, None]] = {}
        for result in results:
            for path in result["changed"]:
                root = depsync.git_root(str(path.parent))
                if root:
                    # A workspace lock is listed by every member; git wants it once.
                    groups.setdefault(root, {})[path] = None

        commit_error = None
        committed_paths: set[Path] = set()
        for root, paths in groups.items():
            sha, rels, git_err = depsync.commit_paths(root, subject, list(paths))
            if git_err:
                commit_error = git_err
                break
            commits.append({"sha": sha, "files": rels})
            committed_paths.update(paths)

        if commit_error:
            pending = [
                result
                for result in write_order
                if result["changed"]
                and not all(path in committed_paths for path in result["changed"])
            ]
            originals: dict[str, str | None] = {}
            for result in pending:
                for path_str, text in result["originals"].items():
                    # Members snapshot a shared lock in turn; the first is the original.
                    if Path(path_str) not in committed_paths:
                        originals.setdefault(path_str, text)
            depsync.restore(originals)
            for result in pending:
                result["written"] = 0
                result["bumps"] = []
                result["error"] = f"{commit_error} (rolled back)"

    # A removed dependency table or invalid runtime pin may disappear from discovery.
    discovered = {(manifest.rel, manifest.kind) for manifest in manifests}
    for key in reviewed.keys() - discovered:
        target = reviewed[key]
        results.append(
            {
                "rel": target["rel"],
                "kind": target["kind"],
                "written": 0,
                "bumps": [],
                "error": target["error"]
                or (depsync.PREVIEW_STALE if target["bumps"] else None),
            }
        )
    results.sort(key=lambda result: result["rel"])
    return ApplyOut(
        results=[
            TargetResultOut(
                rel=r["rel"],
                kind=r["kind"],
                written=r["written"],
                bumps=[BumpOut(**b) for b in r["bumps"]],
                error=r["error"],
            )
            for r in results
        ],
        commits=[CommitOut(**c) for c in commits],
        written_total=sum(r["written"] for r in results),
    )
