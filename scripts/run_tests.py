"""Run Toolkit's existing checks with private source, state, and reports."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from process_groups import stop_groups
from suite_progress import ProgressDisplay

ROOT = Path(__file__).resolve().parents[1]
SUITES = ("backend", "frontend")
PREPARE = "Run make dev to prepare dependencies, then retry make test."
pending_signal = None

# Each Vitest worker loads jsdom and the frontend modules. Leave memory for the
# host and Vitest's main process, and use a small default pool for this suite.
VITEST_CAPACITY = """
const os = require('node:os');
const mib = 1024 ** 2;
const available = Math.min(os.totalmem(), process.availableMemory());
const memoryWorkers = Math.max(0, Math.floor((available / mib - 512) / 256));
console.log(Math.min(os.availableParallelism(), memoryWorkers));
"""


class TestInterruptedError(Exception):
    def __init__(self, signum):
        self.signum = signum


def interrupt(signum, _frame):
    # Defer interruption until any newly launched subprocess has been recorded.
    global pending_signal
    if pending_signal is None:
        pending_signal = signum


def check_interrupted():
    if pending_signal is not None:
        raise TestInterruptedError(pending_signal)


class RunningStep:
    def __init__(self, label, command, cwd, env, log):
        check_interrupted()
        self.label = label
        self.log = log
        print(f"  {label}", flush=True)
        with log.open("a+b", buffering=0) as stream:
            stream.write(f"\n--- {label} ---\n".encode())
            self.output_start = stream.tell()
            self.process = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    def finish(self, capture=False):
        status = self.process.returncode
        output = ""
        with self.log.open("a+b", buffering=0) as stream:
            if capture or status:
                stream.seek(max(self.output_start, self.log.stat().st_size - 4096))
                output = stream.read().decode(errors="replace").strip()
            stream.write(f"\nExit status: {status}\n".encode())
        if status:
            if output:
                print(output, flush=True)
            print(f"  {self.label} failed (exit {status}).", flush=True)
        return status, output


def run_step(label, command, cwd, env, log, capture=False):
    step = RunningStep(label, command, cwd, env, log)
    try:
        while step.process.poll() is None:
            check_interrupted()
            time.sleep(0.05)
    finally:
        stop_groups([step.process])
    check_interrupted()
    return step.finish(capture)


@dataclass
class SuiteChecks:
    source: Path
    env: dict[str, str]
    test: tuple[str, list]
    checks: tuple[tuple[str, list], ...]


def test_environment(work):
    paths = {name: work / name for name in ("home", "tmp", "cache", "config")}
    for path in paths.values():
        path.mkdir()
    # Do not import the user's shell settings, proxies, Git hooks, pytest options,
    # converter opt-in, or toolkit settings into the test processes.
    env = {
        name: os.environ[name]
        for name in ("PATH", "LANG", "LC_ALL", "LC_CTYPE")
        if name in os.environ
    }
    env.update(
        HOME=str(paths["home"]),
        TMPDIR=str(paths["tmp"]),
        XDG_CACHE_HOME=str(paths["cache"]),
        XDG_CONFIG_HOME=str(paths["config"]),
        GIT_CONFIG_NOSYSTEM="1",
        NO_COLOR="1",
    )
    return env


def prepare_backend(work, env, log):
    project = ROOT / "backend"
    venv = project / ".venv"
    python = venv / "bin" / "python"
    ruff = venv / "bin" / "ruff"
    uv = shutil.which("uv")
    if not uv or not os.access(python, os.X_OK) or not os.access(ruff, os.X_OK):
        raise ValueError(f"Backend tools or dependencies are missing. {PREPARE}")

    env = dict(env, UV_PROJECT_ENVIRONMENT=str(venv))
    status, _ = run_step(
        "Check locked Python dependencies",
        [
            uv,
            "sync",
            "--locked",
            "--dev",
            "--inexact",
            "--no-install-project",
            "--check",
            "--offline",
            "--no-python-downloads",
            "--no-cache",
        ],
        project,
        env,
        log,
    )
    if status:
        raise ValueError(PREPARE)

    source = work / "backend"
    source.mkdir()
    for name in ("src", "tests"):
        shutil.copytree(
            project / name,
            source / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
        )
    shutil.copy2(project / "pyproject.toml", source)
    shutil.copy2(ROOT / "scripts" / "pytest_progress.py", source)
    env.update(
        PYTHONPATH=str(source / "src"),
        PYTHONDONTWRITEBYTECODE="1",
        PYTHON_DOTENV_DISABLED="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        TOOLKIT_PYTEST_PROGRESS=str(log.with_suffix(".jsonl")),
        SUB_DB_PATH=str(source / "data" / "sub.db"),
        RUFF_CACHE_DIR=str(work / "cache" / "ruff"),
    )
    print("  Pytest runs serially.", flush=True)
    test = [
        python,
        "-m",
        "pytest",
        "-p",
        "anyio.pytest_plugin",
        "-p",
        "pytest_progress",
        "-q",
        "--basetemp",
        work / "pytest",
    ]
    checks = (
        ("Ruff lint", [ruff, "check", "src", "tests"]),
        ("Ruff formatting", [ruff, "format", "--check", "src", "tests"]),
    )
    return SuiteChecks(source, env, ("Pytest", test), checks)


def check_frontend_lock(project):
    manifest = json.loads((project / "package.json").read_text())
    node_version = (project / ".node-version").read_text().strip()
    runtime_version = manifest["devEngines"]["runtime"]["version"]
    if node_version != runtime_version:
        raise ValueError(
            f"frontend/.node-version ({node_version}) differs from "
            f"frontend/package.json devEngines.runtime.version ({runtime_version}). "
            "Update the package.json runtime to match .node-version and run pnpm install from frontend/."
        )

    modules = project / "node_modules"
    locked = (project / "pnpm-lock.yaml").read_bytes()
    installed = (modules / ".pnpm" / "lock.yaml").read_bytes()
    if locked != installed:
        raise ValueError(f"Frontend dependencies differ from pnpm-lock.yaml. {PREPARE}")

    dependencies = {*manifest["dependencies"], *manifest["devDependencies"]}
    for name in sorted(dependencies):
        if not (modules / name / "package.json").is_file():
            raise ValueError(f"Frontend dependency {name} is missing. {PREPARE}")
    return node_version


def prepare_frontend(work, env, log, workers):
    project = ROOT / "frontend"
    pnpm = shutil.which("pnpm")
    modules = project / "node_modules"
    try:
        node_version = check_frontend_lock(project)
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read frontend dependency state. {PREPARE}") from exc
    node = modules / ".bin" / "node"
    if (
        not pnpm
        or not os.access(node, os.X_OK)
        or not (modules / ".bin" / "vitest").is_file()
    ):
        raise ValueError(f"Frontend tools or dependencies are missing. {PREPARE}")

    source = work / "frontend"
    shutil.copytree(
        project,
        source,
        ignore=shutil.ignore_patterns(
            "node_modules",
            "dist",
            "dist-ssr",
            "coverage",
            ".pnpm-store",
            ".env*",
            ".npmrc",
            ".pnpmfile.*",
            "*.tsbuildinfo",
            "*.log",
            ".DS_Store",
        ),
    )
    # The copied project uses the prepared modules without reinstalling them.
    env = dict(
        env,
        PNPM_CONFIG_OFFLINE="true",
        PNPM_CONFIG_VERIFY_DEPS_BEFORE_RUN="false",
    )
    status, _ = run_step(
        "Check locked frontend dependencies and Node engine",
        [
            pnpm,
            "install",
            "--frozen-lockfile",
            "--lockfile-only",
            "--offline",
            "--ignore-scripts",
        ],
        source,
        # The real install checks registry policies. This pass only validates
        # the copied lockfile and manifest in an empty, offline environment.
        dict(env, PNPM_CONFIG_TRUST_LOCKFILE="true"),
        log,
    )
    if status:
        raise ValueError(PREPARE)

    (source / "node_modules").symlink_to(modules, target_is_directory=True)
    status, output = run_step(
        "Check project Node runtime",
        [node, "--version"],
        source,
        env,
        log,
        capture=True,
    )
    if status or output != f"v{node_version}":
        raise ValueError(
            f"Frontend checks require the project's pinned Node {node_version}. {PREPARE}"
        )
    status, output = run_step(
        "Check available Vitest workers",
        [node, "-e", VITEST_CAPACITY],
        source,
        env,
        log,
        capture=True,
    )
    if status:
        raise ValueError(PREPARE)
    max_workers = int(output.rpartition("\n")[2])
    if not max_workers:
        raise ValueError(
            "Insufficient memory for one Vitest worker and the host reserve."
        )
    worker_count = min(4, max_workers) if workers == "auto" else max(1, int(workers))
    if worker_count > max_workers:
        raise ValueError(
            f"TEST_WORKERS={workers} exceeds the available "
            f"Vitest limit of {max_workers}."
        )
    print(f"  Vitest worker limit is {worker_count}.", flush=True)
    env["TOOLKIT_VITEST_PROGRESS"] = str(log.with_suffix(".jsonl"))
    vitest = [
        pnpm,
        "run",
        "test",
        "--maxWorkers",
        str(worker_count),
        "--no-cache",
        "--no-fs-module-cache",
        "--configLoader",
        "native",
        "--reporter",
        "default",
        "--reporter",
        "./scripts/vitest-progress.mjs",
    ]
    if worker_count == 1:
        vitest.extend(["--no-file-parallelism", "--maxConcurrency", "1"])

    checks = (
        ("TypeScript", [pnpm, "run", "typecheck"]),
        ("ESLint", [pnpm, "run", "lint"]),
        (
            "Vite build",
            [
                pnpm,
                "run",
                "build",
                "--configLoader",
                "native",
                "--outDir",
                work / "build",
                "--emptyOutDir",
            ],
        ),
    )
    return SuiteChecks(source, env, ("Vitest", vitest), checks)


def record_error(log, error):
    try:
        with log.open("a") as report:
            report.write(f"{error}\n")
    except OSError as exc:
        print(f"  Could not write {log}: {exc}", flush=True)
    print(f"  {error}", flush=True)


def run_test_suites(suites, reports):
    if not suites:
        return {}
    display = ProgressDisplay(reports)
    running = {}
    errors = {}
    try:
        for name, suite in suites.items():
            label, command = suite.test
            try:
                running[name] = RunningStep(
                    label, command, suite.source, suite.env, reports / f"{name}.log"
                )
            except OSError as exc:
                errors[name] = exc
        while True:
            check_interrupted()
            statuses = {
                name: running[name].process.poll() if name in running else 1
                for name in suites
            }
            finished = all(status is not None for status in statuses.values())
            display.update(statuses, final=finished)
            if finished:
                break
            time.sleep(0.1)
    finally:
        stop_groups(step.process for step in running.values())
    check_interrupted()

    results = dict.fromkeys(suites, False)
    for name, step in running.items():
        try:
            results[name] = step.finish()[0] == 0
        except OSError as exc:
            errors[name] = exc
    for name, error in errors.items():
        record_error(reports / f"{name}.log", error)
    return results


def main():
    suite = os.environ.get("TEST_SUITE", "all")
    workers = os.environ.get("TEST_WORKERS", "auto")
    if suite not in ("all", *SUITES):
        print("TEST_SUITE must be all, backend, or frontend.")
        return 2
    if workers != "auto" and not re.fullmatch(r"0|[1-9][0-9]*", workers):
        print("TEST_WORKERS must be auto, 0, or a positive integer.")
        return 2

    selected = SUITES if suite == "all" else (suite,)
    reports = Path(tempfile.mkdtemp(prefix="toolkit-test-"))
    print(f"Reports: {reports}", flush=True)
    if suite != "all":
        print(f"Partial run: {suite} only.", flush=True)
    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    results = {}
    try:
        with ExitStack() as workspaces:
            suites = {}
            for name in selected:
                print(f"\n{name.capitalize()} checks", flush=True)
                log = reports / f"{name}.log"
                work = Path(
                    workspaces.enter_context(
                        tempfile.TemporaryDirectory(dir=reports, prefix=f"{name}-")
                    )
                )
                try:
                    env = test_environment(work)
                    if name == "backend":
                        suites[name] = prepare_backend(work, env, log)
                    else:
                        suites[name] = prepare_frontend(work, env, log, workers)
                except (OSError, ValueError) as exc:
                    record_error(log, exc)
                    results[name] = False

            results.update(run_test_suites(suites, reports))
            for name, suite_checks in suites.items():
                print(f"\n{name.capitalize()} code checks", flush=True)
                log = reports / f"{name}.log"
                for label, command in suite_checks.checks:
                    try:
                        status, _ = run_step(
                            label, command, suite_checks.source, suite_checks.env, log
                        )
                    except OSError as exc:
                        record_error(log, exc)
                        status = 1
                    if status:
                        results[name] = False
        check_interrupted()
    except TestInterruptedError as exc:
        print(f"\nTest run interrupted. Reports: {reports}", flush=True)
        return 128 + exc.signum
    except RuntimeError as exc:
        print(f"\n{exc} Reports: {reports}", flush=True)
        return 128 + pending_signal if pending_signal is not None else 1

    print()
    for name in selected:
        result = "passed" if results[name] else "failed"
        print(f"{name}: {result} ({reports / f'{name}.log'})")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
