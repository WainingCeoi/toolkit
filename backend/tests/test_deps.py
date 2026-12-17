"""Dependency Upgrader: discovery, uv, Bun, pnpm, rewrites, git, and API."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
import requests
from helpers import wait_for_job

from toolkit_engine import depsync, runtime_releases

requires_git = pytest.mark.skipif(
    shutil.which("git") is None, reason="git not installed"
)

# --- Samples ---

SAMPLE_PYPROJECT = """\
[project]
name = "sample"
version = "0.1.0"
dependencies = [
    # web layer
    "fastapi>=0.100.0",
    "uvicorn>=0.30.0",
    "pinned==1.2.3",
    "compat~=2.0",
    "ranged>=1.0,<2.0",
    "markered>=1.0; python_version < '3.10'",
]

[project.optional-dependencies]
extra = ["mineru[core]>=3.4.0"]

[dependency-groups]
dev = ["pytest>=8.0.0"]
"""

RESOLVED = {
    "fastapi": "0.115.0",  # lagging -> bump
    "uvicorn": "0.30.0",  # equal -> leave
    "pinned": "9.9.9",  # == pin -> leave
    "compat": "2.5.0",  # ~= -> leave
    "ranged": "1.9.0",  # multi-clause -> leave
    "markered": "1.5.0",  # marker -> leave
    "mineru": "6.14.2",  # extras + lagging, major -> bump
    "pytest": "8.3.0",  # dev group lagging -> bump
}

SAMPLE_LOCK = """\
version = 1

[[package]]
name = "fastapi"
version = "0.115.0"

[[package]]
name = "mineru"
version = "6.14.2"

[[package]]
name = "pytest"
version = "8.3.0"

[[package]]
name = "uvicorn"
version = "0.30.0"
"""

PACKAGE_JSON = """\
{
  "name": "web",
  "version": "0.1.0",
  "dependencies": {
    "react": "^18.2.0",
    "exact-dep": "1.0.0",
    "tilde-dep": "~2.3.0",
    "floor-dep": ">=3.0.0",
    "wild": "1.x",
    "workspace-dep": "workspace:*"
  },
  "devDependencies": {
    "eslint": "^9.15.0"
  }
}
"""

# name -> latest publishable version
LATEST = {
    "react": "19.1.0",
    "exact-dep": "1.4.2",
    "tilde-dep": "2.9.0",
    "floor-dep": "3.5.0",
    "wild": "1.9.0",
    "workspace-dep": "5.0.0",
    "eslint": "10.7.0",
    "not-declared": "9.9.9",
}


def _uv_project(root, pyproject=SAMPLE_PYPROJECT, lock=SAMPLE_LOCK):
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    (root / "uv.lock").write_text(lock, encoding="utf-8")
    return root


def _npm_project(root, package=PACKAGE_JSON):
    """Write a package.json for a JavaScript project."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text(package, encoding="utf-8")
    return root


def _completed_scan(client, folder):
    job_id = client.post("/api/deps/scan", json=folder).json()["job_id"]
    snapshot = wait_for_job(client, job_id)
    assert snapshot["state"] == "done", snapshot
    return job_id


# --- Discovery ---


def test_find_manifests_walks_subfolders_and_skips_heavy_dirs(tmp_path):
    _uv_project(tmp_path)
    _uv_project(tmp_path / "backend")
    _npm_project(tmp_path / "frontend")
    _npm_project(tmp_path / "node_modules" / "dep")  # dependency store
    _uv_project(tmp_path / ".venv")  # hidden dir
    _npm_project(tmp_path / "build")  # build output
    (tmp_path / "toolonly").mkdir()
    (tmp_path / "toolonly" / "pyproject.toml").write_text(
        "[tool.black]\nline-length = 88\n", encoding="utf-8"
    )  # not a uv project
    (tmp_path / "nodeps").mkdir()
    (tmp_path / "nodeps" / "package.json").write_text(
        '{"name": "x", "scripts": {}, "dependencies": {}}', encoding="utf-8"
    )

    manifests, err = depsync.find_manifests(str(tmp_path))
    assert err is None
    rels = {(m.rel, m.kind) for m in manifests}
    assert rels == {
        ("pyproject.toml", "uv"),
        ("backend/pyproject.toml", "uv"),
        ("frontend/package.json", "pnpm"),
    }


# --- uv: which floors get bumped ---


def test_resolved_versions_drops_forked_packages(tmp_path):
    lock = tmp_path / "uv.lock"
    lock.write_text(
        "version = 1\n"
        '[[package]]\nname = "foo"\nversion = "1.5"\n'
        '[[package]]\nname = "foo"\nversion = "2.0"\n'
        '[[package]]\nname = "bar"\nversion = "3.0"\n',
        encoding="utf-8",
    )
    resolved, err = depsync._resolved_uv_versions(lock)
    assert err is None and "foo" not in resolved and resolved["bar"] == "3.0"


# --- uv: rewrite safety ---


def test_apply_uv_bumps_rewrites_versions_and_preserves_the_rest(tmp_path):
    path = _uv_project(tmp_path) / "pyproject.toml"
    depsync.apply_uv_bumps(path, depsync.compute_uv_bumps(path, RESOLVED))
    expected = (
        SAMPLE_PYPROJECT.replace("fastapi>=0.100.0", "fastapi>=0.115.0")
        .replace("mineru[core]>=3.4.0", "mineru[core]>=6.14.2")
        .replace("pytest>=8.0.0", "pytest>=8.3.0")
    )
    assert path.read_text(encoding="utf-8") == expected


def test_apply_uv_bumps_never_touches_comments_or_unscanned_tables(tmp_path):
    text = (
        "[build-system]\n"
        'requires = [\n    "hatchling>=1.0.0",\n]\n\n'
        "[project]\n"
        'name = "x"\nversion = "0.1.0"\n'
        "dependencies = [\n"
        '    # keep "hatchling>=1.0.0" in sync with the build backend\n'
        '    "hatchling>=1.0.0",\n'
        "]\n"
    )
    path = tmp_path / "pyproject.toml"
    path.write_text(text, encoding="utf-8")
    bumps = depsync.compute_uv_bumps(path, {"hatchling": "1.25.0"})
    assert [b.table for b in bumps] == ["project.dependencies"]
    depsync.apply_uv_bumps(path, bumps)
    out = path.read_text(encoding="utf-8")
    assert '    "hatchling>=1.25.0",\n]' in out
    assert 'requires = [\n    "hatchling>=1.0.0",' in out
    assert '# keep "hatchling>=1.0.0" in sync' in out


# --- package.json: bump rules ---


def test_npm_stable_declarations_skip_prereleases():
    for stable in ("^1.2.3", "^1.2.3+linux-x64"):
        assert depsync._npm_bump("dependencies", "x", stable, "1.2.4-rc.1") is None
    bump = depsync._npm_bump("dependencies", "x", "^1.2.3-rc.1", "1.2.4-rc.1")
    assert bump is not None and bump.new == "^1.2.4-rc.1"


def test_apply_npm_bumps_rewrites_ranges_and_leaves_others(tmp_path):
    package = json.loads(PACKAGE_JSON)
    package["dependencies"]["already-current"] = "^18.2.0"
    path = _npm_project(tmp_path, json.dumps(package)) / "package.json"
    latest = {**LATEST, "already-current": "18.2.0"}
    bumps = depsync.compute_npm_bumps(path, latest)
    assert {b.name for b in bumps} == {
        "react",
        "tilde-dep",
        "exact-dep",
        "floor-dep",
        "eslint",
    }
    depsync.apply_npm_bumps(path, bumps)
    package["dependencies"].update(
        {
            "react": "^19.1.0",
            "tilde-dep": "~2.9.0",
            "exact-dep": "1.4.2",
            "floor-dep": ">=3.5.0",
        }
    )
    package["devDependencies"]["eslint"] = "^10.7.0"
    assert json.loads(path.read_bytes()) == package


# --- git: combined, path-limited commit ---


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True
    )


def _init_git(repo):
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "commit.gpgsign", "false")
    return repo


def _commit_initial_files(repo, *paths):
    _init_git(repo)
    _git(repo, "add", *(paths or ("-A",))).check_returncode()
    _git(repo, "commit", "-qm", "init").check_returncode()
    return repo


def _init_repo(repo):
    return _commit_initial_files(_uv_project(repo))


def _reject_commits(repo):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)


@requires_git
def test_commit_paths_preserves_staged_target_changes(tmp_path):
    repo = _init_repo(tmp_path / "repo")
    lock = repo / "uv.lock"
    lock_original = lock.read_text(encoding="utf-8")
    lock.write_text(lock_original + "\n# tool relock\n", encoding="utf-8")
    path = repo / "pyproject.toml"
    staged = path.read_text(encoding="utf-8") + "\n# staged user edit\n"
    path.write_text(staged, encoding="utf-8")
    _git(repo, "add", "pyproject.toml")
    worktree = staged + "# unstaged user edit\n"
    path.write_text(worktree, encoding="utf-8")
    before = _git(repo, "rev-parse", "HEAD").stdout

    sha, rels, err = depsync.commit_paths(
        str(repo), depsync.COMMIT_SUBJECT, [repo / "uv.lock", path]
    )

    assert sha is None and rels == [] and err and "staged" in err
    assert _git(repo, "rev-parse", "HEAD").stdout == before
    assert _git(repo, "show", ":pyproject.toml").stdout == staged
    assert _git(repo, "show", ":uv.lock").stdout == lock_original
    assert path.read_text(encoding="utf-8") == worktree


# --- lockfile stubs ---


def _fake_locks(monkeypatch, *, uv_requirement=None):
    """Stub the lockfile resolvers; the uv stub marks uv.lock with "# relocked"."""

    def fake_uv_lock(folder):
        if uv_requirement is not None:
            pyproject = (Path(folder) / "pyproject.toml").read_text(encoding="utf-8")
            assert uv_requirement in pyproject
        lock = Path(folder) / "uv.lock"
        lock.write_text(
            lock.read_text(encoding="utf-8") + "\n# relocked\n", encoding="utf-8"
        )
        return True, "Resolved 3 packages"

    monkeypatch.setattr(depsync, "uv_lock_refresh", fake_uv_lock)
    monkeypatch.setattr(depsync, "pnpm_lock_refresh", lambda _: (True, "ok"))


# --- Bun workspaces ---


@pytest.fixture
def bun_project(tmp_path, monkeypatch):
    member = _npm_project(tmp_path / "packages/web")
    (member / ".bun-version").write_text("1.4.5\n")
    (tmp_path / "package.json").write_text('{"workspaces":["packages/*"]}')
    lock = tmp_path / "bun.lock"
    lock.write_bytes(b"original lock\r\n")
    # Stand in for the registry-backed Bun CLI, including a partial lock write.
    bun = tmp_path / "bun"
    bun.write_text("""#!/bin/sh
set -eu
case "$1" in
  update) echo '{"dependencies":{"react":"19.1.0"}}' > package.json ;;
  install) echo "new lock" > bun.lock; test ! -f fail ;;
  *) exit 1 ;;
esac
""")
    bun.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    manifests, _ = depsync.find_manifests(str(member))
    [manifest] = [m for m in manifests if m.kind == "bun"]
    return manifest, lock


def test_bun_preview_keeps_files_intact_and_applies_only_reviewed_versions(bun_project):
    manifest, lock = bun_project
    preview = depsync.scan_manifest(manifest)
    assert preview["kind"] == "bun" and not preview["error"]
    assert manifest.path.read_text() == PACKAGE_JSON
    assert lock.read_bytes() == b"original lock\r\n"

    result = depsync.write_manifest(manifest, preview=preview)
    assert result["written"] == 1 and result["changed"] == [manifest.path, lock]
    assert manifest.path.read_text() == PACKAGE_JSON.replace("^18.2.0", "^19.1.0")
    assert lock.read_text() == "new lock\n"
    assert not list(lock.parent.rglob("pnpm-lock.yaml"))


def test_failed_bun_install_restores_manifest_and_shared_lock(bun_project):
    manifest, lock = bun_project
    preview = depsync.scan_manifest(manifest)
    (lock.parent / "fail").touch()
    result = depsync.write_manifest(manifest, preview=preview)
    assert result["written"] == 0 and "lock refresh failed" in result["error"]
    assert manifest.path.read_bytes() == PACKAGE_JSON.encode()
    assert lock.read_bytes() == b"original lock\r\n"


def test_bun_cannot_replace_a_local_workspace_dependency_with_a_registry_update(
    bun_project,
):
    manifest, lock = bun_project
    original = '{"name":"web","dependencies":{"react":"^18.2.0"}}'
    manifest.path.write_text(original)
    preview = depsync.scan_manifest(manifest)
    assert preview["bumps"][0]["new"] == "^19.1.0"

    # A sibling outside the selected folder now satisfies the same range.
    _npm_project(lock.parent / "packages/ui", '{"name":"react","version":"18.3.0"}')
    current = depsync.scan_manifest(manifest)
    assert not current["error"] and not current["bumps"]
    result = depsync.write_manifest(manifest, preview=preview)
    assert depsync.PREVIEW_STALE in result["error"]
    assert manifest.path.read_text() == original
    assert lock.read_bytes() == b"original lock\r\n"


# --- pnpm workspaces ---


def _pnpm_member(root):
    member = _npm_project(root / "packages" / "web")
    (root / "pnpm-workspace.yaml").write_text(
        "packages: ['packages/{web,api}']\n", encoding="utf-8"
    )
    lock = root / "pnpm-lock.yaml"
    lock.write_text(
        """\
lockfileVersion: '9.0'
importers:
  .:
    devDependencies:
      eslint: {specifier: ^10.0.0, version: 10.7.0}
  packages/web:
    devDependencies:
      eslint: {specifier: ^9.15.0, version: 9.16.0(peer@1.0.0)}
""",
        encoding="utf-8",
    )
    return member, lock


def test_pnpm_scan_reads_only_the_selected_workspace_importer(tmp_path, monkeypatch):
    member, _ = _pnpm_member(tmp_path)
    monkeypatch.setattr(depsync.shutil, "which", lambda name: f"/usr/bin/{name}")

    def install(cmd, cwd, *_):
        assert cmd[0] == "/usr/bin/pnpm" and "--lockfile-only" in cmd
        assert Path(cwd) == member.resolve()
        return True, ""

    def outdated(cmd, **kwargs):
        assert cmd[:2] == ["/usr/bin/pnpm", "outdated"]
        assert kwargs["cwd"] == member.resolve()
        return subprocess.CompletedProcess(cmd, 1, '{"react":{"latest":"19.1.0"}}', "")

    monkeypatch.setattr(depsync, "_stream", install)
    monkeypatch.setattr(depsync.subprocess, "run", outdated)
    [manifest], error = depsync.find_manifests(str(member))

    result = depsync.scan_manifest(manifest)

    assert error is None and result["error"] is None and result["kind"] == "pnpm"
    assert {b["name"]: b["new"] for b in result["bumps"]} == {
        "react": "^19.1.0",
        "eslint": "^9.16.0",
    }


def test_pnpm_apply_restores_workspace_lock_and_manifest_on_failure(
    tmp_path, monkeypatch
):
    member, lock = _pnpm_member(tmp_path)
    [manifest], _ = depsync.find_manifests(str(member))
    original_lock = lock.read_bytes()
    monkeypatch.setattr(depsync, "run_pnpm_upgrade", lambda *_: (True, "ok"))
    monkeypatch.setattr(depsync, "pnpm_latest", lambda _: ({"react": "19.1.0"}, None))

    def refresh(target):
        assert '"react": "^19.1.0"' in target.path.read_text(encoding="utf-8")
        lock.write_text("partial resolution", encoding="utf-8")
        return False, "resolution failed"

    monkeypatch.setattr(depsync, "pnpm_lock_refresh", refresh)

    result = depsync.write_manifest(manifest, preview=depsync.scan_manifest(manifest))

    assert result["error"] and "resolution failed" in result["error"]
    assert result["written"] == 0 and result["changed"] == []
    assert manifest.path.read_text(encoding="utf-8") == PACKAGE_JSON
    assert lock.read_bytes() == original_lock


# --- API: scan (syncs monkeypatched) + apply ---


def _monorepo(root):
    _uv_project(root / "backend")
    _npm_project(root / "frontend")
    return root


def _fake_syncs(monkeypatch):
    monkeypatch.setattr(depsync, "run_uv_upgrade", lambda *a, **k: (True, "Resolved"))
    monkeypatch.setattr(
        depsync, "run_pnpm_upgrade", lambda *a, **k: (True, "up to date")
    )
    monkeypatch.setattr(depsync, "pnpm_latest", lambda _: (LATEST, None))


@requires_git
def test_apply_writes_and_commits_only_selected_projects(client, tmp_path, monkeypatch):
    selected = _init_repo(tmp_path / "a/app")
    other = _init_repo(tmp_path / "b/app")
    outside_git = _uv_project(tmp_path / "local")
    _fake_syncs(monkeypatch)
    _fake_locks(monkeypatch)
    folder = {"folder": str(tmp_path)}
    scan = _completed_scan(client, folder)

    response = client.post(
        "/api/deps/apply",
        json={**folder, "scan_job_id": scan, "project_roots": [str(selected)]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [t["rel"] for t in body["results"]] == ["a/app/pyproject.toml"]
    assert body["written_total"] == 3 and len(body["commits"]) == 1
    assert "fastapi>=0.115.0" in _git(selected, "show", "HEAD:pyproject.toml").stdout
    assert _git(other, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    assert _git(other, "status", "--porcelain").stdout == ""
    assert (outside_git / "pyproject.toml").read_text() == SAMPLE_PYPROJECT
    assert (outside_git / "uv.lock").read_text() == SAMPLE_LOCK


def test_invalid_project_selection_never_applies_updates(client, tmp_path, monkeypatch):
    app = _npm_project(tmp_path / "app")
    current = _npm_project(tmp_path / "current", '{"dependencies":{"react":"^19.1.0"}}')
    _fake_syncs(monkeypatch)
    _fake_locks(monkeypatch)
    folder = {"folder": str(tmp_path)}
    body = {**folder, "scan_job_id": _completed_scan(client, folder), "commit": False}

    for roots in ([], None, [str(app), str(tmp_path / "missing")], [str(current)]):
        response = client.post("/api/deps/apply", json={**body, "project_roots": roots})
        assert response.status_code in (400, 422), response.text
    assert (app / "package.json").read_text() == PACKAGE_JSON


def test_apply_uses_reviewed_versions_and_rejects_edited_targets(
    client, tmp_path, monkeypatch
):
    package = (
        '{"config":{"dependencies":{"x":"^1.0.0"}}, '
        '"peerDependencies":{"x":"^1.0.0"}, "dependencies":{"x":"^VERSION"}}'
    )
    pnpm = (
        _npm_project(tmp_path / "pnpm", package.replace("VERSION", "1.0.0"))
        / "package.json"
    )
    pnpm.with_name("pnpm-lock.yaml").touch()
    pin = tmp_path / ".python-version"
    pin.write_bytes(b"3.14.7\r\n")
    _fake_syncs(monkeypatch)
    monkeypatch.setattr(depsync, "pnpm_lock_refresh", lambda _: (True, "ok"))
    latest = {"x": "1.1.0"}
    monkeypatch.setattr(depsync, "pnpm_latest", lambda _: (latest, None))
    latest_patch = "3.14.8"
    monkeypatch.setattr(
        depsync.RuntimeReleases, "python", lambda *_: ([latest_patch], None)
    )
    folder = {"folder": str(tmp_path)}
    scan = client.post("/api/deps/scan", json=folder).json()["job_id"]
    snapshot = wait_for_job(client, scan)
    assert snapshot["state"] == "done", snapshot
    assert snapshot["result"]["total_bumps"] == 2
    apply = {**folder, "scan_job_id": scan, "commit": False}

    latest["x"] = "2.0.0"
    latest_patch = "3.14.9"
    result = client.post("/api/deps/apply", json=apply).json()
    assert result["written_total"] == 2, result
    assert pnpm.read_text() == package.replace("VERSION", "1.1.0")
    assert pin.read_bytes() == b"3.14.8\r\n"

    edits = {
        pnpm: b"{}",
        pin: b"3.14.10\n",
    }
    for path, content in edits.items():
        path.write_bytes(content)
    stale = client.post("/api/deps/apply", json=apply).json()
    assert stale["written_total"] == 0 and len(stale["results"]) == 2
    assert all("Scan again" in t["error"] for t in stale["results"])
    assert {path: path.read_bytes() for path in edits} == edits


def test_apply_serializes_projects_sharing_a_pnpm_lock(client, tmp_path, monkeypatch):
    lock = tmp_path / "shared" / "pnpm-lock.yaml"
    lock.parent.mkdir()
    lock.write_text("", encoding="utf-8")
    for name in ("alpha", "beta"):
        project = _npm_project(tmp_path / name)
        (project / "pnpm-workspace.yaml").write_text(
            "lockfileDir: ../shared\n", encoding="utf-8"
        )
    second_entered = threading.Event()

    def refresh(manifest):
        assert manifest.pnpm_lock == lock.resolve()
        if manifest.path.parent.name == "alpha":
            assert not second_entered.wait(0.5), "both projects refreshed the same lock"
            lock.write_text("alpha\n", encoding="utf-8")
        else:
            second_entered.set()
            assert lock.read_text(encoding="utf-8") == "alpha\n"
            lock.write_text("alpha\nbeta\n", encoding="utf-8")
        return True, "Resolved"

    monkeypatch.setattr(depsync, "run_pnpm_upgrade", lambda *_: (True, "ok"))
    monkeypatch.setattr(depsync, "pnpm_latest", lambda _: ({"react": "19.1.0"}, None))
    monkeypatch.setattr(depsync, "pnpm_lock_refresh", refresh)
    folder = {"folder": str(tmp_path)}
    scan = _completed_scan(client, folder)
    response = client.post(
        "/api/deps/apply", json={**folder, "scan_job_id": scan, "commit": False}
    )

    assert response.status_code == 200
    assert response.json()["written_total"] == 2, response.json()
    assert lock.read_text(encoding="utf-8") == "alpha\nbeta\n"


def test_runtime_updates_only_choose_compatible_stable_patches(
    client, tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nrequires-python = ">=3.14.7,<3.14.11"\n', encoding="utf-8"
    )
    project = tmp_path / "app"
    project.mkdir()
    python = project / ".python-version"
    python.write_text("3.14.7\n", encoding="utf-8")
    monkeypatch.setattr(
        depsync.RuntimeReleases,
        "python",
        lambda *args: (["3.14.10", "3.14.11", "3.14.9", "3.14.12rc1", "3.15.2"], None),
    )

    folder = {"folder": str(project)}
    started = client.post("/api/deps/scan", json=folder)
    scan = started.json()["job_id"]
    snap = wait_for_job(client, scan)
    assert snap["state"] == "done"
    assert {t["rel"]: t["bumps"][0]["new"] for t in snap["result"]["targets"]} == {
        ".python-version": "3.14.10",
    }
    assert python.read_text(encoding="utf-8") == "3.14.7\n"

    applied = client.post(
        "/api/deps/apply", json={**folder, "scan_job_id": scan, "commit": False}
    )

    assert applied.json()["written_total"] == 1
    assert python.read_text(encoding="utf-8") == "3.14.10\n"


def test_uv_scan_preserves_working_lock_until_confirmed_apply(
    client, tmp_path, monkeypatch
):
    pyproject = (
        '[project]\nname = "sample"\nversion = "0.1.0"\n'
        'dependencies = ["uvicorn>=0.30.0"]\n'
    )
    original = SAMPLE_LOCK + '\n[[package]]\nname = "transitive"\nversion = "1.0.0"\n'
    root = _uv_project(tmp_path, pyproject, original + "# local edit\n")
    manifest = root / "pyproject.toml"
    lock = root / "uv.lock"
    original_lock = lock.read_bytes()
    candidate = original.replace('version = "1.0.0"', 'version = "1.1.0"')
    updated_manifest = pyproject.replace(">=0.30.0", ">=0.31.0")
    updated_lock = original_lock.replace(b'version = "0.30.0"', b'version = "0.31.0"')

    def resolve(folder, *_args):
        (Path(folder) / "uv.lock").write_text(candidate, encoding="utf-8")
        return True, "Resolved"

    def relock(folder):
        staged = Path(folder)
        staged_manifest = (staged / "pyproject.toml").read_text(encoding="utf-8")
        assert staged_manifest == updated_manifest
        assert (staged / "uv.lock").read_bytes() == original_lock
        (staged / "uv.lock").write_bytes(updated_lock)
        return True, "Resolved"

    monkeypatch.setattr(depsync, "run_uv_upgrade", resolve)
    monkeypatch.setattr(depsync, "uv_lock_refresh", relock)

    def scan(expected):
        response = client.post("/api/deps/scan", json={"folder": str(root)})
        assert response.status_code == 200
        job_id = response.json()["job_id"]
        snapshot = wait_for_job(client, job_id)
        assert snapshot["state"] == "done"
        assert snapshot["result"]["targets"][0]["error"] is None
        assert snapshot["result"]["total_bumps"] == expected
        assert lock.read_bytes() == original_lock
        assert manifest.read_text(encoding="utf-8") == pyproject
        return job_id

    def apply(job_id):
        return client.post(
            "/api/deps/apply",
            json={"folder": str(root), "commit": False, "scan_job_id": job_id},
        )

    response = apply(scan(expected=0))
    assert response.status_code == 200
    assert response.json()["results"][0]["error"] is None
    assert response.json()["written_total"] == 0
    assert lock.read_bytes() == original_lock
    assert manifest.read_text(encoding="utf-8") == pyproject

    candidate = candidate.replace('version = "0.30.0"', 'version = "0.31.0"')
    stale_id = scan(expected=1)
    new_edit = original_lock + b"# edit after scan\n"
    lock.write_bytes(new_edit)
    assert apply(stale_id).status_code == 409
    assert lock.read_bytes() == new_edit
    assert manifest.read_text(encoding="utf-8") == pyproject
    lock.write_bytes(original_lock)

    response = apply(scan(expected=1))
    assert response.status_code == 200
    assert response.json()["written_total"] == 1
    assert manifest.read_text(encoding="utf-8") == updated_manifest
    assert lock.read_bytes() == updated_lock


@requires_git
def test_apply_makes_one_combined_commit(client, tmp_path, monkeypatch):
    repo = _monorepo(tmp_path / "repo")
    _commit_initial_files(repo, "backend/pyproject.toml", "frontend/package.json")
    (repo / "unrelated.txt").write_text("user's staged work")
    _git(repo, "add", "unrelated.txt").check_returncode()
    updated_requirement = '"fastapi>=0.115.0"'
    _fake_syncs(monkeypatch)
    _fake_locks(monkeypatch, uv_requirement=updated_requirement)

    folder = {"folder": str(repo)}
    scan = _completed_scan(client, folder)
    r = client.post(
        "/api/deps/apply", json={**folder, "scan_job_id": scan, "commit": True}
    )
    assert r.status_code == 200
    body = r.json()
    backend = next(t for t in body["results"] if t["kind"] == "uv")
    assert backend["error"] is None, backend["error"]
    assert backend["written"] == 3
    assert body["written_total"] == 8
    assert len(body["commits"]) == 1
    files = [
        "backend/pyproject.toml",
        "backend/uv.lock",
        "frontend/package.json",
    ]
    assert sorted(body["commits"][0]["files"]) == files
    assert (
        _git(repo, "log", "-1", "--format=%s").stdout.strip()
        == "chore(deps): update dependencies"
    )
    assert (
        updated_requirement in _git(repo, "show", "HEAD:backend/pyproject.toml").stdout
    )
    assert "# relocked" in _git(repo, "show", "HEAD:backend/uv.lock").stdout
    assert (
        '"react": "^19.1.0"' in _git(repo, "show", "HEAD:frontend/package.json").stdout
    )
    assert (
        sorted(_git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split())
        == files
    )
    assert _git(repo, "rev-list", "--count", "HEAD").stdout.strip() == "2"
    assert _git(repo, "status", "--porcelain").stdout.splitlines() == [
        "A  unrelated.txt"
    ]


@requires_git
def test_apply_keeps_successful_repos_when_a_later_commit_fails(
    client, tmp_path, monkeypatch
):
    repos = [_init_repo(tmp_path / name) for name in ("a", "b", "c")]
    heads = [_git(repo, "rev-parse", "HEAD").stdout.strip() for repo in repos]
    _reject_commits(repos[1])
    _fake_syncs(monkeypatch)
    _fake_locks(monkeypatch)

    folder = {"folder": str(tmp_path)}
    scan = _completed_scan(client, folder)
    response = client.post(
        "/api/deps/apply", json={**folder, "scan_job_id": scan, "commit": True}
    )

    assert response.status_code == 200
    body = response.json()
    results = {result["rel"]: result for result in body["results"]}
    assert body["written_total"] == 3
    assert len(body["commits"]) == 1
    assert (
        body["commits"][0]["sha"]
        == _git(repos[0], "rev-parse", "--short", "HEAD").stdout.strip()
    )
    assert results["a/pyproject.toml"]["written"] == 3
    assert results["a/pyproject.toml"]["error"] is None
    assert _git(repos[0], "rev-parse", "HEAD").stdout.strip() != heads[0]
    for index, name in enumerate(("b", "c"), start=1):
        assert results[f"{name}/pyproject.toml"]["written"] == 0
        assert "rolled back" in results[f"{name}/pyproject.toml"]["error"]
        assert _git(repos[index], "rev-parse", "HEAD").stdout.strip() == heads[index]
    assert all(_git(repo, "status", "--porcelain").stdout == "" for repo in repos)


# --- GitHub Actions and runtime files ---


@pytest.fixture
def release_requests(monkeypatch):
    calls = []
    tags = [
        {"name": tag, "commit": {"sha": char * 40}}
        for tag, char in [("v1.2.3", "a"), ("v2", "b"), ("v2.1.0", "b")]
    ]

    def get(_session, url, **kwargs):
        calls.append(url)
        if url.endswith("/tags?per_page=100"):
            data = tags
        elif url.endswith("/releases/latest"):
            data = {"tag_name": "0.9.1" if "/astral-sh/uv/" in url else "v2.1.0"}
        elif url == "https://nodejs.org/dist/index.json":
            data = [{"version": "v25.0.0-rc.1"}, {"version": "v24.1.0"}]
        else:
            data = {
                "https://registry.npmjs.org/bun/latest": {"version": "1.4.5"},
                "https://registry.npmjs.org/pnpm/latest": {"version": "10.1.0"},
            }[url]
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(data).encode()
        return response

    monkeypatch.setattr(requests.Session, "get", get)
    return calls


def _workflow(root, steps, name="ci.yml"):
    path = root / ".github" / "workflows" / name
    path.parent.mkdir(parents=True)
    lines = "jobs:\n  build:\n    steps:\n" + steps
    path.write_bytes(lines.replace("\n", "\r\n").encode())
    return path


def test_workflow_updates_preserve_sha_pins_and_unrelated_yaml(
    tmp_path, release_requests
):
    path = _workflow(
        tmp_path,
        f'      - uses: "astral-sh/setup-uv@{"a" * 40}" # v1.2.3 keep pinned\n'
        '        with: {version: "0.8.0"}\n'
        "      - uses: pnpm/action-setup@v1\n"
        "        with: {version: '9'}\n"
        "      - uses: actions/setup-node@v2\n"
        "        with: {node-version: 22.1.0}\n"
        "      - uses: actions/setup-node@v2\n"
        "        with: {node-version: '${{ matrix.node }}'}\n"
        "      - uses: oven-sh/setup-bun@v2\n"
        "        with: {bun-version: '1.1.0'}\n"
        f"      - uses: other/action@{'a' * 40} # 2026 audit\n"
        "        with: {version: '9'}\n"
        "      - run: |\n"
        "          echo 'version: 0.8.0'\n",
        "checks.yaml",
    )
    before = path.read_bytes()
    [manifest], _ = depsync.find_manifests(str(tmp_path))
    preview = depsync.scan_manifest(manifest)
    assert path.read_bytes() == before
    assert len(preview["warnings"]) == 1 and "node-version" in preview["warnings"][0]
    assert preview["bumps"][0]["major"] and preview["bumps"][0]["new_sha"] == "b" * 40
    result = depsync.write_manifest(manifest, preview=preview)
    assert result["written"] == 7
    assert path.read_bytes() == (
        before.replace(b"a" * 40, b"b" * 40)
        .replace(b"# v1.2.3", b"# v2.1.0")
        .replace(b'"0.8.0"', b'"0.9.1"')
        .replace(b"setup@v1", b"setup@v2")
        .replace(b"'9'", b"'10'", 1)
        .replace(b"22.1.0", b"24.1.0")
        .replace(b"'1.1.0'", b"'1.4.5'")
    )


@requires_git
def test_ci_reuses_lookups_and_commits_only_selected_pins(
    client, tmp_path, release_requests
):
    selected, other = tmp_path / "a", tmp_path / "b"
    for repo in (selected, other):
        workflow = _workflow(
            repo,
            "      - uses: oven-sh/setup-bun@v1\n"
            "        with: {bun-version-file: frontend/.bun-version}\n",
            "ci[1].yml",
        )
        pin = repo / "frontend/.bun-version"
        pin.parent.mkdir()
        pin.write_bytes(b"1.2.0\r\n")
        workflow.with_name("ci1.yml").write_text("jobs: {}\n")
        _commit_initial_files(repo)
    unrelated = selected / ".github/workflows/ci1.yml"
    unrelated.write_text("jobs: {} # local edit\n")
    folder = {"folder": str(tmp_path)}
    scan = _completed_scan(client, folder)
    targets = wait_for_job(client, scan)["result"]["targets"]
    assert not any(t["error"] or t.get("warnings") for t in targets)
    result = client.post(
        "/api/deps/apply",
        json={**folder, "scan_job_id": scan, "project_roots": [str(selected)]},
    ).json()
    assert len(release_requests) == len(set(release_requests))
    assert result["written_total"] == 2 and len(result["commits"]) == 1
    assert _git(selected, "show", "HEAD:frontend/.bun-version").stdout == "1.4.5\n"
    committed = _git(selected, "show", "HEAD:.github/workflows/ci[1].yml").stdout
    assert (
        "setup-bun@v2" in committed
        and "bun-version-file: frontend/.bun-version" in committed
    )
    assert (
        _git(selected, "status", "--porcelain").stdout.strip()
        == "M .github/workflows/ci1.yml"
    )
    assert _git(other, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    assert _git(other, "status", "--porcelain").stdout == ""


def test_edited_workflow_rejects_the_reviewed_update(tmp_path, release_requests):
    path = _workflow(tmp_path, "      - uses: actions/checkout@v1\n")
    [manifest], _ = depsync.find_manifests(str(tmp_path))
    preview = depsync.scan_manifest(manifest)
    edited = b"# manual edit\n" + path.read_bytes()
    path.write_bytes(edited)
    result = depsync.write_manifest(manifest, preview=preview)
    assert result["written"] == 0 and "Scan again" in result["error"]
    assert path.read_bytes() == edited


def test_github_rate_limit_still_checks_pinned_actions_and_tools(tmp_path, monkeypatch):
    _workflow(
        tmp_path,
        f"      - uses: astral-sh/setup-uv@{'a' * 40} # v1.2.3\n"
        "        with: {version: '0.8.0'}\n",
    )
    [manifest], _ = depsync.find_manifests(str(tmp_path))
    attempts = []

    def limited(_session, url, **kwargs):
        attempts.append(url)
        response = requests.Response()
        response.status_code = 403
        response.headers["X-RateLimit-Remaining"] = "0"
        response.headers["X-RateLimit-Reset"] = str(int(time.time()) + 300)
        return response

    def gh(cmd, **kwargs):
        assert cmd[:6] == ["gh", "api", "--hostname", "github.com", "--method", "GET"]
        data = {
            "/repos/astral-sh/setup-uv/releases/latest": {"tag_name": "v2.1.0"},
            "/repos/astral-sh/setup-uv/tags?per_page=100": [
                {"name": "v1.2.3", "commit": {"sha": "a" * 40}},
                {"name": "v2.1.0", "commit": {"sha": "b" * 40}},
            ],
            "/repos/astral-sh/uv/releases/latest": {"tag_name": "0.9.1"},
        }[cmd[-1]]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(data))

    monkeypatch.setattr(requests.Session, "get", limited)
    monkeypatch.setattr(subprocess, "run", gh)
    monkeypatch.setattr(runtime_releases, "_github_reset", 0)
    preview = depsync.scan_manifest(manifest)
    assert not preview["warnings"] and len(attempts) == 1
    assert preview["bumps"][0]["new_sha"] == "b" * 40
    assert [b["new"] for b in preview["bumps"]] == ["v2.1.0", "0.9.1"]


def test_ci_recognizes_a_python_series_without_pinning_a_patch(
    client, tmp_path, release_requests
):
    pin = tmp_path / "backend/.python-version"
    pin.parent.mkdir()
    pin.write_text("3.14\n")
    _workflow(
        tmp_path,
        "      - uses: actions/setup-python@v1\n"
        "        with: {python-version-file: backend/.python-version}\n"
        "      - uses: actions/setup-python@v2\n"
        "        with: {python-version-file: missing/.python-version}\n",
    )
    folder = {"folder": str(tmp_path)}
    scan = _completed_scan(client, folder)
    [workflow] = wait_for_job(client, scan)["result"]["targets"]
    assert len(workflow["warnings"]) == 1 and "steps[1]" in workflow["warnings"][0]
    result = client.post(
        "/api/deps/apply", json={**folder, "scan_job_id": scan, "commit": False}
    ).json()
    assert result["written_total"] == 1 and pin.read_text() == "3.14\n"
