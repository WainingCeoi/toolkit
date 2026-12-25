"""Run Toolkit's existing checks with private source, state, and reports."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from check_options import selection
from process_groups import stop_groups
from suite_progress import ProgressDisplay

ROOT = Path(__file__).resolve().parents[1]
PREPARE = "Run make dev to prepare dependencies, then retry make test."
pending_signal = None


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

    def finish(self):
        status = self.process.returncode
        output = ""
        with self.log.open("a+b", buffering=0) as stream:
            if status:
                stream.seek(max(self.output_start, self.log.stat().st_size - 4096))
                output = stream.read().decode(errors="replace").strip()
            stream.write(f"\nExit status: {status}\n".encode())
        if status:
            if output:
                print(output, flush=True)
            print(f"  {self.label} failed (exit {status}).", flush=True)
        return status


def run_step(label, command, cwd, env, log):
    step = RunningStep(label, command, cwd, env, log)
    try:
        while step.process.poll() is None:
            check_interrupted()
            time.sleep(0.05)
    finally:
        stop_groups([step.process])
    check_interrupted()
    return step.finish()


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
    # or toolkit settings into the test processes.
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


def prepare_backend(work, env, log, workers, args):
    project = ROOT / "backend"
    venv = project / ".venv"
    python = venv / "bin" / "python"
    ruff = venv / "bin" / "ruff"
    ty = venv / "bin" / "ty"
    uv = shutil.which("uv")
    if not uv or not all(os.access(tool, os.X_OK) for tool in (python, ruff, ty)):
        raise ValueError(f"Backend tools or dependencies are missing. {PREPARE}")

    env = dict(env, UV_PROJECT_ENVIRONMENT=str(venv))
    status = run_step(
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
        CHECK_REPORTS=str(log.parent),
        SUB_DB_PATH=str(source / "data" / "sub.db"),
        RUFF_CACHE_DIR=str(work / "cache" / "ruff"),
    )
    test = [
        python,
        "-m",
        "pytest",
        *workers.pytest_args(),
        "-p",
        "pytest_progress",
        "-q",
        "--basetemp",
        work / "pytest",
        "--junitxml",
        log.with_suffix(".xml"),
        *args,
    ]
    checks = (
        ("Ruff lint", [ruff, "check", "src", "tests"]),
        ("Ruff formatting", [ruff, "format", "--check", "src", "tests"]),
        (
            "ty type check",
            [ty, "check", "--python", venv, "--error-on-warning", "src", "tests"],
        ),
    )
    return SuiteChecks(source, env, ("Pytest", test), checks)


def prepare_frontend(work, env, log, workers, args):
    project = ROOT / "frontend"
    bun = shutil.which("bun")
    if not bun:
        raise ValueError("Bun is required on PATH. See docs/getting-started.md.")
    modules = project / "node_modules"
    if not modules.is_dir() or modules.is_symlink():
        raise ValueError(f"Frontend dependencies are missing. {PREPARE}")

    source = work / "frontend"
    shutil.copytree(
        project,
        source,
        ignore=shutil.ignore_patterns(
            "node_modules",
            "dist",
            "coverage",
            ".env*",
            ".npmrc",
            "*.tsbuildinfo",
            "*.log",
            ".DS_Store",
        ),
    )
    if run_step("Check Bun version", [bun, "scripts/check-bun.ts"], source, env, log):
        raise ValueError("Bun version check failed. See docs/getting-started.md.")

    # Bun verifies the prepared packages offline and builds private tool links.
    (source / "node_modules").mkdir()
    for entry in modules.iterdir():
        if not entry.name.startswith("."):
            (source / "node_modules" / entry.name).symlink_to(entry)
    status = run_step(
        "Check locked frontend dependencies",
        [bun, "ci", "--offline"],
        source,
        env,
        log,
    )
    if status:
        raise ValueError(PREPARE)

    test = [
        bun,
        "run",
        "test",
        "--reporter=junit",
        f"--reporter-outfile={log.with_suffix('.xml')}",
        *workers.bun_args(),
        *args,
    ]
    checks = (
        ("ESLint", [bun, "run", "lint"]),
        ("TypeScript and Bun build", [bun, "run", "build"]),
    )
    return SuiteChecks(source, env, ("Bun test", test), checks)


def record_error(log, error):
    try:
        with log.open("a") as report:
            report.write(f"{error}\n")
    except OSError as exc:
        print(f"  Could not write {log}: {exc}", flush=True)
    print(f"  {error}", flush=True)


def run_test_suites(suites, reports, display):
    if not suites:
        return {}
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
            status = step.finish()
            report_status = display.check_report(name)
            results[name] = not (status or report_status)
        except OSError as exc:
            errors[name] = exc
    for name, error in errors.items():
        record_error(reports / f"{name}.log", error)
    return results


def main():
    started = time.monotonic()
    try:
        selected, files, partial, workers = selection(ROOT)
    except ValueError as error:
        print(error)
        return 2

    reports = Path(tempfile.mkdtemp(prefix="toolkit-test-"))
    print(f"Reports: {reports}", flush=True)
    if partial:
        print(f"Partial run · {', '.join(selected)}", flush=True)
    display = ProgressDisplay(selected, reports, workers.backend, files)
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
                    prepare = prepare_backend if name == "backend" else prepare_frontend
                    suites[name] = prepare(work, env, log, workers, selected[name])
                except (OSError, ValueError) as exc:
                    record_error(log, exc)
                    results[name] = False

            if workers.concurrent:
                results.update(run_test_suites(suites, reports, display))
            else:
                for name, checks in suites.items():
                    results.update(run_test_suites({name: checks}, reports, display))
                    display.shown = ()
            for name, suite_checks in suites.items():
                print(f"\n{name.capitalize()} code checks", flush=True)
                log = reports / f"{name}.log"
                for label, command in suite_checks.checks:
                    try:
                        status = run_step(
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
    except (RuntimeError, ValueError) as exc:
        print(f"\n{exc} Reports: {reports}", flush=True)
        return 128 + pending_signal if pending_signal is not None else 1

    statuses = {name: int(not passed) for name, passed in results.items()}
    display.summary(statuses, time.monotonic() - started, partial)
    print(f"Reports: {reports}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
