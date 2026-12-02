"""Dependency Upgrader: discovery, uv + npm bump rules, rewrites, git, and API."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
from helpers import wait_for_job

from toolkit_engine import depsync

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

# name -> latest publishable version (the merged map npm_latest yields)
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
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text(package, encoding="utf-8")
    return root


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
        '{"name": "x", "scripts": {}}', encoding="utf-8"
    )  # no dependency tables

    manifests, err = depsync.find_manifests(str(tmp_path))
    assert err is None
    rels = {(m.rel, m.kind) for m in manifests}
    assert rels == {
        ("pyproject.toml", "uv"),
        ("backend/pyproject.toml", "uv"),
        ("frontend/package.json", "npm"),
    }


def test_find_manifests_leaves_poetry_and_pdm_projects_alone(tmp_path):
    poetry = tmp_path / "poetry"
    poetry.mkdir()
    (poetry / "pyproject.toml").write_text(
        '[project]\nname = "p"\nversion = "0.1.0"\ndependencies = ["fastapi>=0.1.0"]\n'
        "[tool.poetry]\npackages = []\n",
        encoding="utf-8",
    )
    assert depsync.find_manifests(str(tmp_path))[0] == []

    # A uv.lock beside it means the user does drive this one with uv.
    (poetry / "uv.lock").write_text(SAMPLE_LOCK, encoding="utf-8")
    assert [m.rel for m in depsync.find_manifests(str(tmp_path))[0]] == [
        "poetry/pyproject.toml"
    ]


def test_find_manifests_selects_pnpm_without_selecting_yarn_or_bun(tmp_path):
    for i, lock in enumerate(("pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb")):
        project = _npm_project(tmp_path / f"p{i}")
        (project / lock).write_text("", encoding="utf-8")
    pinned = _npm_project(
        tmp_path / "pinned",
        PACKAGE_JSON.replace("{", '{"packageManager":"pnpm@10.0.0",', 1),
    )
    (pinned / "package-lock.json").write_text("{}", encoding="utf-8")
    (tmp_path / "p1" / "package-lock.json").write_text("{}", encoding="utf-8")

    manifests, error = depsync.find_manifests(str(tmp_path))

    assert error is None
    assert {m.rel: m.kind for m in manifests} == {
        "p0/package.json": "pnpm",
        "p1/package.json": "npm",
        "pinned/package.json": "pnpm",
    }


@requires_git
def test_member_scan_respects_yarn_and_bun_workspace_ownership(tmp_path):
    _npm_project(tmp_path, '{"packageManager":"yarn@4.0.0","workspaces":["**"]}')
    for name, config in (
        (
            "yarn",
            '{"packageManager":"yarn@4.0.0","workspaces":{"packages":["pkgs/*"]}}',
        ),
        ("bun", '{"workspaces":["pkgs/*"]}'),
        ("npm", '{"workspaces":["pkgs/*"]}'),
    ):
        repo = _init_git(_npm_project(tmp_path / name, config))
        if name == "bun":
            (repo / "bun.lock").touch()
        member = _npm_project(repo / "pkgs" / "a")
        independent = _npm_project(repo / "other")

        for folder, expected in (
            (member, ["npm"] if name == "npm" else []),
            (independent, ["npm"]),
        ):
            manifests, error = depsync.find_manifests(str(folder))
            assert error is None
            assert [m.kind for m in manifests] == expected


# --- uv: which floors get bumped ---


def test_resolved_versions_drops_forked_packages(tmp_path):
    (tmp_path / "uv.lock").write_text(
        "version = 1\n"
        '[[package]]\nname = "foo"\nversion = "1.5"\n'
        '[[package]]\nname = "foo"\nversion = "2.0"\n'
        '[[package]]\nname = "bar"\nversion = "3.0"\n',
        encoding="utf-8",
    )
    resolved, err = depsync.resolved_versions(str(tmp_path))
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


# --- npm: bump rules ---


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


# --- write_manifest + npm peer-conflict recovery ---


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
    monkeypatch.setattr(depsync, "npm_latest", lambda folder: (LATEST, None))
    monkeypatch.setattr(depsync, "npm_lock_refresh", lambda folder: (True, "ok"))


def test_write_manifest_uv_rolls_back_when_relock_fails(tmp_path, monkeypatch):
    root = _uv_project(tmp_path)
    package, lock = root / "pyproject.toml", root / "uv.lock"
    before = package.read_bytes(), lock.read_bytes()

    def fail(_folder):
        assert package.read_bytes() != before[0]
        lock.write_bytes(b"partial resolution")
        return False, "no solution"

    monkeypatch.setattr(depsync, "uv_lock_refresh", fail)
    result = depsync.write_manifest(depsync.Manifest(package, "uv", package.name))
    assert "no solution" in result["error"]
    assert result["written"] == 0 and result["changed"] == []
    assert (package.read_bytes(), lock.read_bytes()) == before


def test_write_manifest_npm_skips_peer_conflicts_and_keeps_the_rest(
    tmp_path, monkeypatch
):
    root = _npm_project(tmp_path / "web")
    monkeypatch.setattr(depsync, "npm_latest", lambda folder: (LATEST, None))
    calls = {"n": 0}

    def fake_refresh(folder):
        calls["n"] += 1
        if calls["n"] == 1:
            return False, (
                "npm error code ERESOLVE\n"
                "npm error Could not resolve dependency:\n"
                'npm error dev eslint@"^10.7.0" from the root project\n'
                "npm error Conflicting peer dependency: eslint@10.7.0\n"
            )
        return True, "ok"

    monkeypatch.setattr(depsync, "npm_lock_refresh", fake_refresh)
    manifest = depsync.Manifest(root / "package.json", "npm", "package.json")
    result = depsync.write_manifest(manifest)

    assert result["error"] is None
    assert [s["name"] for s in result["skipped"]] == ["eslint"]
    assert "eslint" not in {b["name"] for b in result["bumps"]}
    text = (root / "package.json").read_text(encoding="utf-8")
    assert '"react": "^19.1.0"' in text
    assert '"eslint": "^9.15.0"' in text


def test_write_manifest_npm_rolls_back_when_no_culprit_is_named(tmp_path, monkeypatch):
    package = _npm_project(tmp_path) / "package.json"
    lock = tmp_path / "package-lock.json"
    lock.write_bytes(b'{"lockfileVersion":3}')
    before = package.read_bytes(), lock.read_bytes()
    monkeypatch.setattr(depsync, "npm_latest", lambda _: (LATEST, None))

    def fail(_folder):
        assert package.read_bytes() != before[0]
        lock.write_bytes(b"partial resolution")
        return False, "network is down"

    monkeypatch.setattr(depsync, "npm_lock_refresh", fail)
    result = depsync.write_manifest(depsync.Manifest(package, "npm", package.name))
    assert "network is down" in result["error"]
    assert result["written"] == 0 and result["changed"] == []
    assert (package.read_bytes(), lock.read_bytes()) == before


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
    monkeypatch.setattr(depsync, "pnpm_latest", lambda _: ({"react": "19.1.0"}, None))

    def refresh(target):
        assert '"react": "^19.1.0"' in target.path.read_text(encoding="utf-8")
        lock.write_text("partial resolution", encoding="utf-8")
        return False, "resolution failed"

    monkeypatch.setattr(depsync, "pnpm_lock_refresh", refresh)

    result = depsync.write_manifest(manifest)

    assert result["error"] and "resolution failed" in result["error"]
    assert result["written"] == 0 and result["changed"] == []
    assert manifest.path.read_text(encoding="utf-8") == PACKAGE_JSON
    assert lock.read_bytes() == original_lock


@pytest.fixture
def node_workspace(tmp_path, monkeypatch):
    response = Mock(json=lambda: [{"version": "v22.1.1"}])
    monkeypatch.setattr("requests.get", lambda *args, **kwargs: response)
    pnpm = tmp_path / "pnpm"
    pnpm.write_text(
        f"#!{sys.executable}\n"
        """\
import json, os, sys
from pathlib import Path

if sys.argv[1] == "outdated":
    print('{"react":{"latest":"19.1.0"}}')
elif sys.argv[1] == "install":
    data = json.loads(Path("package.json").read_bytes())
    dep = data.get("dependencies", {}).get("react", "")
    node = Path(".node-version").read_text().strip()
    runtime = data["devEngines"]["runtime"]["version"]
    root = Path(".") if "--ignore-workspace" in sys.argv else Path("../..")
    with (root / "pnpm-lock.yaml").open("a") as lock:
        print(f"# resolved {dep} {node} {runtime}", file=lock)
    if os.environ.get("FAIL_TEST_PNPM_REFRESH"):
        sys.exit("failed to resolve the Node archive")
else:
    sys.exit("unexpected pnpm command")
"""
    )
    pnpm.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)

    def create(version="22.1.0", manager="pnpm", *, with_dependency=False):
        repo = tmp_path / "repo"
        member, lock = _pnpm_member(repo)
        pin, package = member / ".node-version", member / "package.json"
        pin.write_bytes(b"22.1.0\r\n")
        data = {
            "packageManager": f"{manager}@10.0.0",
            "devEngines": {"runtime": {"name": "node", "version": version}},
        }
        if with_dependency:
            data["dependencies"] = {"react": "^18.2.0"}
        package.write_text(json.dumps(data, indent=2) + "\n", newline="\r\n")
        lock.write_bytes(lock.read_bytes().replace(b"\n", b"\r\n"))
        _commit_initial_files(repo)
        return pin, package, lock

    return create


@requires_git
def test_reviewed_node_update_commits_both_pins_and_workspace_lock(
    client, node_workspace
):
    pin, package, lock = node_workspace(with_dependency=True)
    original_package = package.read_bytes()
    repo = lock.parent
    folder = {"folder": str(pin.parent)}
    scan = client.post("/api/deps/scan", json=folder).json()["job_id"]
    targets = wait_for_job(client, scan)["result"]["targets"]
    runtime = next(t for t in targets if t["kind"] == "node")
    assert [(b["table"], b["old"], b["new"]) for b in runtime["bumps"]] == [
        (pin.name, "22.1.0", "22.1.1"),
        ("devEngines.runtime.version", "22.1.0", "22.1.1"),
    ]
    assert runtime["node_lock"] == str(lock)
    applied = client.post(
        "/api/deps/apply", json={**folder, "scan_job_id": scan, "commit": True}
    ).json()
    assert applied["written_total"] == 3, applied
    assert _git(repo, "rev-list", "--count", "HEAD").stdout.strip() == "2"
    assert set(
        _git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split()
    ) == {str(p.relative_to(repo)) for p in (pin, package, lock)}
    assert _git(repo, "status", "--porcelain").stdout == ""
    assert pin.read_bytes() == b"22.1.1\r\n"
    expected_package = original_package.replace(b'"^18.2.0"', b'"^19.1.0"').replace(
        b'"22.1.0"', b'"22.1.1"'
    )
    assert package.read_bytes() == expected_package
    assert _git(repo, "show", f"HEAD:{lock.name}").stdout.splitlines()[-2:] == [
        "# resolved ^19.1.0 22.1.0 22.1.0",
        "# resolved ^19.1.0 22.1.1 22.1.1",
    ]


@requires_git
@pytest.mark.parametrize("failure", ["package", "lock", "commit"])
def test_failed_node_update_restores_all_three_files(
    client, node_workspace, monkeypatch, failure
):
    pin, package, lock = node_workspace(with_dependency=failure == "commit")
    before = {path: path.read_bytes() for path in (pin, package, lock)}
    if failure == "lock":
        monkeypatch.setenv("FAIL_TEST_PNPM_REFRESH", "1")
        reason = "failed to resolve the Node archive"
    elif failure == "commit":
        _reject_commits(lock.parent)
        reason = "a git hook rejected the commit"
    else:
        package.chmod(0o444)
        reason = "Permission denied"

    applied = client.post(
        "/api/deps/apply", json={"folder": str(pin.parent), "commit": True}
    ).json()
    runtime = next(t for t in applied["results"] if t["kind"] == "node")
    assert applied["written_total"] == 0 and reason in runtime["error"], applied
    assert {path: path.read_bytes() for path in before} == before
    assert _git(lock.parent, "status", "--porcelain").stdout == ""


@requires_git
@pytest.mark.parametrize(
    ("manager", "version", "new_link"),
    [
        ("pnpm", "^22.1.0", False),
        ("npm", "22.1.0", False),
        ("pnpm", "22.0.9", True),
    ],
    ids=["range", "npm", "new-link-after-scan"],
)
def test_unreviewed_node_link_never_changes_package_or_lock(
    client, node_workspace, manager, version, new_link
):
    pin, package, lock = node_workspace(version, manager)
    folder = {"folder": str(pin.parent)}
    scan = client.post("/api/deps/scan", json=folder).json()["job_id"]
    (target,) = wait_for_job(client, scan)["result"]["targets"]
    assert [b["table"] for b in target["bumps"]] == [pin.name]
    if new_link:
        package.write_bytes(package.read_bytes().replace(version.encode(), b"22.1.0"))
    before = package.read_bytes(), lock.read_bytes()
    applied = client.post(
        "/api/deps/apply", json={**folder, "scan_job_id": scan, "commit": False}
    ).json()
    assert (package.read_bytes(), lock.read_bytes()) == before
    if new_link:
        assert "Scan again" in applied["results"][0]["error"]
        assert pin.read_bytes() == b"22.1.0\r\n"
    else:
        assert applied["written_total"] == 1, applied
        assert pin.read_bytes() == b"22.1.1\r\n"


# --- API: scan (syncs monkeypatched) + apply ---


def _monorepo(root):
    _uv_project(root / "backend")
    _npm_project(root / "frontend")
    return root


def _fake_syncs(monkeypatch):
    monkeypatch.setattr(depsync, "run_uv_upgrade", lambda *a, **k: (True, "Resolved"))
    monkeypatch.setattr(
        depsync, "run_npm_upgrade", lambda *a, **k: (True, "up to date")
    )
    monkeypatch.setattr(depsync, "npm_latest", lambda folder: (LATEST, None))


def test_apply_uses_reviewed_versions_and_rejects_edited_targets(
    client, tmp_path, monkeypatch
):
    package = (
        '{"config":{"dependencies":{"x":"^1.0.0"}}, '
        '"peerDependencies":{"x":"^1.0.0"}, "dependencies":{"x":"^VERSION"}}'
    )
    npm, pnpm = [
        _npm_project(tmp_path / kind, package.replace("VERSION", "1.0.0"))
        / "package.json"
        for kind in ("npm", "pnpm")
    ]
    pnpm.with_name("pnpm-lock.yaml").touch()
    pin = tmp_path / ".node-version"
    pin.write_bytes(b"v22.1.0\r\n")
    _fake_syncs(monkeypatch)
    for command in ("run_pnpm_upgrade", "npm_lock_refresh", "pnpm_lock_refresh"):
        monkeypatch.setattr(depsync, command, lambda *_: (True, "ok"))
    latest = {"x": "1.1.0"}
    for lookup in ("npm_latest", "pnpm_latest"):
        monkeypatch.setattr(depsync, lookup, lambda _: (latest, None))
    monkeypatch.setattr(depsync.RuntimeReleases, "node", (["22.1.1"], None))
    folder = {"folder": str(tmp_path)}
    scan = client.post("/api/deps/scan", json=folder).json()["job_id"]
    snapshot = wait_for_job(client, scan)
    assert snapshot["state"] == "done", snapshot
    assert snapshot["result"]["total_bumps"] == 3
    apply = {**folder, "scan_job_id": scan, "commit": False}

    latest["x"] = "2.0.0"
    monkeypatch.setattr(depsync.RuntimeReleases, "node", (["22.1.2"], None))
    result = client.post("/api/deps/apply", json=apply).json()
    assert result["written_total"] == 3, result
    assert npm.read_text() == pnpm.read_text() == package.replace("VERSION", "1.1.0")
    assert pin.read_bytes() == b"v22.1.1\r\n"

    edits = {
        npm: package.replace("VERSION", "1.0.2").encode(),
        pnpm: b"{}",
        pin: b"v22.1.9\n",
    }
    for path, content in edits.items():
        path.write_bytes(content)
    stale = client.post("/api/deps/apply", json=apply).json()
    assert stale["written_total"] == 0 and len(stale["results"]) == 3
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

    monkeypatch.setattr(depsync, "pnpm_latest", lambda _: ({"react": "19.1.0"}, None))
    monkeypatch.setattr(depsync, "pnpm_lock_refresh", refresh)
    response = client.post(
        "/api/deps/apply", json={"folder": str(tmp_path), "commit": False}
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
    node = project / ".nvmrc"
    rolling = project / ".node-version"
    python.write_text("3.14.7\n", encoding="utf-8")
    node.write_bytes(b"# app\r\nv22.22.9\r\n")
    rolling.write_text("lts/*\n", encoding="utf-8")
    monkeypatch.setattr(
        depsync.RuntimeReleases,
        "python",
        lambda *args: (["3.14.10", "3.14.11", "3.14.9", "3.14.12rc1", "3.15.2"], None),
    )
    monkeypatch.setattr(
        depsync.RuntimeReleases,
        "node",
        (["22.22.8", "22.22.11-rc.1", "22.23.1", "22.22.10", "23.22.20"], None),
    )

    started = client.post("/api/deps/scan", json={"folder": str(project)})
    snap = wait_for_job(client, started.json()["job_id"])
    assert snap["state"] == "done"
    assert {t["rel"]: t["bumps"][0]["new"] for t in snap["result"]["targets"]} == {
        ".nvmrc": "v22.22.10",
        ".python-version": "3.14.10",
    }
    assert python.read_text(encoding="utf-8") == "3.14.7\n"

    applied = client.post(
        "/api/deps/apply", json={"folder": str(project), "commit": False}
    )

    assert applied.json()["written_total"] == 2
    assert python.read_text(encoding="utf-8") == "3.14.10\n"
    assert node.read_bytes() == b"# app\r\nv22.22.10\r\n"
    assert rolling.read_text(encoding="utf-8") == "lts/*\n"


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


def test_uv_preview_stages_external_workspace_members_and_wheels(tmp_path):
    app = _uv_project(
        tmp_path / "app",
        SAMPLE_PYPROJECT + '\n[tool.uv]\nfind-links = ["../wheels"]\n'
        '[tool.uv.sources]\ncore = { path = "../mono/packages/core" }\n',
    )
    mono = _uv_project(
        tmp_path / "mono", '[tool.uv.workspace]\nmembers = ["packages/*"]'
    )
    core = _uv_project(
        mono / "packages/core",
        SAMPLE_PYPROJECT + "\n[tool.uv.sources]\nutils = { workspace = true }\n",
    )
    utils = _uv_project(mono / "packages/utils")
    wheel = tmp_path / "wheels" / "example-1.2-py3-none-any.whl"
    wheel.parent.mkdir()
    wheel.write_bytes(b"local distribution")

    with depsync.stage_uv_workspace(app) as staged:
        for path in [p / "pyproject.toml" for p in (mono, core, utils)] + [wheel]:
            assert (staged.parent / path.relative_to(tmp_path)).read_bytes() == (
                path.read_bytes()
            )
    before = depsync.uv_workspace_fingerprint(app)
    (utils / "pyproject.toml").write_text(SAMPLE_PYPROJECT.replace("0.1.0", "0.2.0"))
    assert depsync.uv_workspace_fingerprint(app) != before


def test_uv_stage_rejects_unreadable_local_source_directory(tmp_path):
    root = _uv_project(tmp_path / "project")
    private = root / "unreadable"
    _uv_project(private / "local-package")
    mode = private.stat().st_mode
    private.chmod(0)
    try:
        if os.access(private, os.R_OK | os.X_OK):
            pytest.skip("test requires an unreadable directory")
        (root / "pyproject.toml").write_text(
            SAMPLE_PYPROJECT
            + '\n[tool.uv.sources]\nfastapi = { path = "unreadable/local-package" }\n'
        )
        with pytest.raises(OSError, match="unreadable"):
            with depsync.stage_uv_workspace(root):
                pytest.fail("uv staging omitted a declared local package")
    finally:
        private.chmod(mode)


@pytest.mark.parametrize(
    "dependent, mutual, floor",
    [
        ("api", True, True),
        ("api", False, False),
    ],
)
def test_apply_writes_uv_projects_linked_by_path_sources(
    client, tmp_path, monkeypatch, dependent, mutual, floor
):
    lock = 'version = 1\n\n[[package]]\nname = "uvicorn"\nversion = "0.30.0"\n'
    newer = lock.replace("0.30.0", "0.31.0")
    pyproject = (
        '[project]\nname = "{name}"\nversion = "0.1.0"\n'
        'dependencies = ["uvicorn{floor}"]\n'
        '\n[tool.uv.sources]\n{source} = {{ path = "../{source}" }}\n'
    )
    plain = pyproject.partition("\n[tool.uv")[0]
    _uv_project(
        tmp_path / "shared",
        (pyproject if mutual else plain).format(
            name="shared", source=dependent, floor=">=0.30.0"
        ),
        lock,
    )
    _uv_project(
        tmp_path / dependent,
        pyproject.format(
            name=dependent, source="shared", floor=">=0.30.0" if floor else ""
        ),
        lock,
    )

    def resolve(folder, *_args):
        (Path(folder) / "uv.lock").write_text(newer, encoding="utf-8")
        return True, "Resolved"

    def relock(folder):
        # Each lock must describe the manifests as they are once apply finishes.
        for manifest in Path(folder).parent.glob("*/pyproject.toml"):
            assert ">=0.30.0" not in manifest.read_text(encoding="utf-8")
        return resolve(folder)

    monkeypatch.setattr(depsync, "run_uv_upgrade", resolve)
    monkeypatch.setattr(depsync, "uv_lock_refresh", relock)

    job_id = client.post("/api/deps/scan", json={"folder": str(tmp_path)}).json()[
        "job_id"
    ]
    assert wait_for_job(client, job_id)["result"]["total_bumps"] == 1 + floor
    response = client.post(
        "/api/deps/apply",
        json={"folder": str(tmp_path), "commit": False, "scan_job_id": job_id},
    )

    assert response.status_code == 200
    assert [r["error"] for r in response.json()["results"]] == [None, None]
    for name in ("shared", dependent):
        assert ">=0.30.0" not in (tmp_path / name / "pyproject.toml").read_text("utf-8")
        assert (tmp_path / name / "uv.lock").read_text("utf-8") == newer


def test_apply_refuses_non_git_folder_before_writing(client, tmp_path):
    root = _monorepo(tmp_path / "plain")
    original = (root / "backend" / "pyproject.toml").read_text(encoding="utf-8")
    r = client.post("/api/deps/apply", json={"folder": str(root), "commit": True})
    assert r.status_code == 400 and "Not a git repository" in r.json()["detail"]
    assert (root / "backend" / "pyproject.toml").read_text(
        encoding="utf-8"
    ) == original  # untouched


@requires_git
def test_apply_makes_one_combined_commit(client, tmp_path, monkeypatch):
    repo = _monorepo(tmp_path / "repo")
    _commit_initial_files(repo, "backend/pyproject.toml", "frontend/package.json")
    (repo / "unrelated.txt").write_text("user's staged work")
    _git(repo, "add", "unrelated.txt").check_returncode()
    updated_requirement = '"fastapi>=0.115.0"'
    _fake_locks(monkeypatch, uv_requirement=updated_requirement)

    r = client.post("/api/deps/apply", json={"folder": str(repo), "commit": True})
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


def _uv_workspace(root):
    """A git repo whose members share the root uv.lock and have none of their own."""
    for name in ("a", "b"):
        member = root / "pkgs" / name
        member.mkdir(parents=True)
        (member / "pyproject.toml").write_text(SAMPLE_PYPROJECT, encoding="utf-8")
    (root / "uv.lock").write_text(SAMPLE_LOCK, encoding="utf-8")
    _init_git(root)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    return root


def _fake_workspace_relock(monkeypatch, lock):
    """Relock the shared lock the way uv does: one marker line per member run."""

    def relock(folder):
        lock.write_text(
            lock.read_text(encoding="utf-8") + f"\n# relocked by {folder}\n",
            encoding="utf-8",
        )
        return True, "ok"

    monkeypatch.setattr(depsync, "uv_lock_refresh", relock)


@requires_git
def test_apply_rolls_a_shared_workspace_lock_back_to_its_first_snapshot(
    client, tmp_path, monkeypatch
):
    repo = _uv_workspace(tmp_path / "ws")
    original_lock = (repo / "uv.lock").read_text(encoding="utf-8")
    _fake_workspace_relock(monkeypatch, repo / "uv.lock")
    _reject_commits(repo)

    r = client.post("/api/deps/apply", json={"folder": str(repo), "commit": True})

    assert r.status_code == 200
    body = r.json()
    assert body["written_total"] == 0
    assert all("rolled back" in t["error"] for t in body["results"])
    assert (repo / "uv.lock").read_text(encoding="utf-8") == original_lock
    assert _git(repo, "status", "--porcelain").stdout == ""


@requires_git
def test_rejected_npm_workspace_commit_restores_its_original_lock(
    client, tmp_path, monkeypatch
):
    _init_repo(tmp_path / "a")
    repo = _npm_project(
        tmp_path / "b",
        '{"workspaces":["packages/*"],"dependencies":{"react":"^1.0.0"}}',
    )
    member = _npm_project(repo / "packages" / "app")
    manifests = [p / "package.json" for p in (repo, member)]
    manifest_bytes = [p.read_bytes() for p in manifests]
    lock = repo / "package-lock.json"
    original = b'{"lockfileVersion":3}\r\n'
    lock.write_bytes(original)
    _init_repo(repo)
    _reject_commits(repo)
    _fake_syncs(monkeypatch)
    _fake_locks(monkeypatch)

    def relock(folder):
        lock.write_text(f'{{"writer":"{Path(folder).name}"}}', encoding="utf-8")
        return True, "ok"

    monkeypatch.setattr(depsync, "npm_lock_refresh", relock)
    folder = {"folder": str(tmp_path)}
    job_id = client.post("/api/deps/scan", json=folder).json()["job_id"]
    assert wait_for_job(client, job_id)["state"] == "done"
    result = client.post(
        "/api/deps/apply", json={**folder, "scan_job_id": job_id, "commit": True}
    ).json()
    assert len(result["commits"]) == 1
    npm = [t for t in result["results"] if t["kind"] == "npm"]
    assert len(npm) == 2 and all("rolled back" in t["error"] for t in npm)
    assert lock.read_bytes() == original
    assert [p.read_bytes() for p in manifests] == manifest_bytes


@requires_git
def test_apply_keeps_successful_repos_when_a_later_commit_fails(
    client, tmp_path, monkeypatch
):
    repos = [_init_repo(tmp_path / name) for name in ("a", "b", "c")]
    heads = [_git(repo, "rev-parse", "HEAD").stdout.strip() for repo in repos]
    _reject_commits(repos[1])
    _fake_locks(monkeypatch)

    response = client.post(
        "/api/deps/apply", json={"folder": str(tmp_path), "commit": True}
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


def test_scan_and_apply_refuse_to_run_on_the_same_folder(client, tmp_path, monkeypatch):
    from toolkit_api.routers.depsync import _exclusive_root

    root = _monorepo(tmp_path)
    paths = [root / "backend/pyproject.toml", root / "frontend/package.json"]
    originals = [path.read_bytes() for path in paths]
    _fake_syncs(monkeypatch)
    _fake_locks(monkeypatch)
    with _exclusive_root(str(root.resolve())):
        started = client.post("/api/deps/scan", json={"folder": str(root)})
        assert started.status_code == 200
        snap = wait_for_job(client, started.json()["job_id"])
        assert snap["state"] == "failed" and "already running" in snap["error"]

        busy = client.post(
            "/api/deps/apply", json={"folder": str(root), "commit": False}
        )
        assert busy.status_code == 409

        started = client.post(
            "/api/deps/apply/start", json={"folder": str(root), "commit": False}
        )
        assert started.status_code == 200
        snap = wait_for_job(client, started.json()["job_id"])
        assert snap["state"] == "failed" and "already running" in snap["error"], snap
    assert [path.read_bytes() for path in paths] == originals


def test_uv_scan_reports_unreadable_external_workspace_members(tmp_path, monkeypatch):
    root = _uv_project(
        tmp_path / "app",
        SAMPLE_PYPROJECT + '\n[tool.uv.workspace]\nmembers = ["../shared/*"]\n',
    )
    shared = tmp_path / "shared"
    _uv_project(shared / "member")
    target = depsync.Manifest(root / "pyproject.toml", "uv", "pyproject.toml")
    monkeypatch.setattr(depsync, "run_uv_upgrade", lambda *_: (True, "Resolved"))
    mode = shared.stat().st_mode
    try:
        shared.chmod(0o100)
        if os.access(shared, os.R_OK | os.X_OK):
            pytest.skip("test requires an unreadable directory")
        result = depsync.scan_manifest(target)
        assert result["error"] is not None
        assert f"Permission denied: '{shared}'" in result["error"]
    finally:
        shared.chmod(mode)
