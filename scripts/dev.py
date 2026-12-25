"""Prepare, run, and rebuild the local Toolkit development environment."""

from __future__ import annotations

import fcntl
import http.client
import os
import re
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from process_groups import stop_groups

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
ENV_FILE = BACKEND / ".env"
TEMPLATE = BACKEND / ".env.example"
PYTHON = BACKEND / ".venv/bin/python"
DATA_DIR = BACKEND / "data"
LOOPBACK = "127.0.0.1"


@contextmanager
def checkout_lock():
    # Lock the checkout directory itself so no removable lock file is needed.
    fd = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(
                "This checkout already has an active make dev or make init."
            ) from None
        yield
    finally:
        os.close(fd)


def run(args, *, cwd=ROOT, env=None, capture=False, quiet=False, check=True):
    return subprocess.run(
        args,
        cwd=cwd,
        env=env,
        text=True,
        check=check,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL if quiet else None,
        stderr=subprocess.DEVNULL if quiet else None,
    )


def preparation_options():
    for command in ("uv", "bun"):
        if not shutil.which(command):
            raise RuntimeError(
                f"{command} is required. See docs/getting-started.md for setup."
            )

    for path in (
        TEMPLATE,
        BACKEND / ".python-version",
        BACKEND / "pyproject.toml",
        BACKEND / "uv.lock",
        FRONTEND / "package.json",
        FRONTEND / "bun.lock",
        FRONTEND / "bunfig.toml",
    ):
        if not path.is_file() or path.resolve() != path:
            raise RuntimeError(f"Missing setup input {path.relative_to(ROOT)}.")

    run(["bun", "scripts/check-bun.ts"], cwd=FRONTEND)
    pin = (BACKEND / ".python-version").read_text().strip()
    # Resolve dependencies before allowing a reset so a failure preserves local data.
    run(["uv", "lock", "--check"], cwd=BACKEND, env=uv_environment())
    return pin


def uv_environment():
    env = os.environ.copy()
    for name in (
        "UV_CONFIG_FILE",
        "UV_FROZEN",
        "UV_NO_DEV",
        "UV_NO_EDITABLE",
        "UV_PROJECT",
        "UV_PYTHON",
        "UV_WORKING_DIRECTORY",
        "VIRTUAL_ENV",
    ):
        env.pop(name, None)
    env["UV_PROJECT_ENVIRONMENT"] = str(BACKEND / ".venv")
    return env


def require_local_path(path, *, directory=False):
    """Reject symlink traversal or a file shared with another directory."""
    relative = path.relative_to(ROOT)
    for parent in relative.parents:
        if (ROOT / parent).is_symlink():
            raise RuntimeError(f"{parent} is a symlink. Use checkout-owned paths.")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    valid = (
        stat.S_ISDIR(info.st_mode)
        if directory
        else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    )
    if not valid:
        kind = "directory" if directory else "file"
        raise RuntimeError(f"{relative} is not a checkout-owned {kind}.")


def prepare(pin):
    for directory in (BACKEND / ".venv", FRONTEND / "node_modules"):
        require_local_path(directory, directory=True)
    require_local_path(ENV_FILE)
    if not ENV_FILE.exists():
        with TEMPLATE.open("rb") as template, ENV_FILE.open("xb") as config:
            shutil.copyfileobj(template, config)

    sync = ["uv", "sync", "--locked", "--dev", "--managed-python", "--python", pin]
    uv_env = uv_environment()
    if run(
        [*sync, "--check"], cwd=BACKEND, env=uv_env, quiet=True, check=False
    ).returncode:
        run(sync, cwd=BACKEND, env=uv_env)
    else:
        print("Backend dependencies are up to date.")

    modules = FRONTEND / "node_modules"
    # Keep existing links to an external package store out of Bun's install.
    if (modules / ".modules.yaml").is_file():
        archive = ROOT / ".local-docs"
        require_local_path(archive, directory=True)
        archive.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix="frontend-deps-", dir=archive))
        modules.rename(backup / "node_modules")
        print(f"Previous frontend dependencies saved in {backup}.")
    run(["bun", "ci"], cwd=FRONTEND, env=dict(os.environ, NODE_ENV="development"))


def port_from_env(name):
    try:
        port = int(os.environ.get(name, ""))
        if 1 <= port <= 65535:
            return port
    except ValueError:
        pass
    raise RuntimeError(f"{name} must be a port number from 1 to 65535.")


def check_port(name, port):
    try:
        with socket.socket() as probe:
            # Match Uvicorn's reuse of a port still in TIME_WAIT. A bind alone
            # can succeed on macOS even if another process is listening.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind((LOOPBACK, port))
            probe.listen()
    except OSError as exc:
        raise RuntimeError(
            f"{LOOPBACK}:{port} is unavailable. Choose another {name}."
        ) from exc


def is_consumer(pid, cwd):
    """A checkout cwd alone is common for shells and external editor helpers."""
    result = run(["ps", "-ww", "-p", pid, "-o", "command="], capture=True, check=False)
    arguments = result.stdout.replace(str(ROOT) + "/", "./").split()
    if not arguments:
        return False
    program, *args = arguments
    if Path(program).name == "uv" and args[:1] == ["run"]:
        args = args[1:]
        while args and args[0] in {"--locked", "--frozen", "--no-sync", "--offline"}:
            args = args[1:]
        if not args:
            return False
        program, *args = args
    if re.fullmatch(r"python[\d.]*", Path(program).name, re.I):
        while args and args[0] in {"-m", "-B", "-s", "-I", "-E", "-u", "-S"}:
            args = args[1:]
        if not args or args[0].startswith("-"):
            return False
        program, *args = args
        if (cwd / program).resolve() in {
            ROOT / "scripts/run_tests.py",
            ROOT / "scripts/dev.py",
        }:
            return True
    program = Path(program).name
    if program == "uvicorn":
        return "toolkit_api.main:app" in args
    if program == "bun":
        if args[:1] == ["run"]:
            args = args[1:]
        return bool(args) and Path(args[0]).name in {
            "dev",
            "preview",
            "serve.ts",
            "test",
            "build",
            "typecheck",
            "lint",
            "ci",
            "install",
            "eslint",
            "eslint.js",
        }
    if program == "ty":
        return args[:1] == ["check"]
    return program in {"toolkit", "pytest"} or (
        program == "ruff" and args[:1] in (["check"], ["format"])
    )


def check_idle():
    """Find manually launched Toolkit processes, including custom-port hosts."""
    lsof = shutil.which("lsof")
    if not lsof:
        raise RuntimeError(
            "lsof is required to check that Toolkit is stopped before reset."
        )
    result = run(
        [lsof, "-nP", "-u", str(os.getuid()), "-F0pcfn"],
        capture=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("Could not check running processes with lsof.")
    pid, command, descriptor = "", "", ""
    for item in result.stdout.replace("\0\n", "\0").split("\0"):
        if item.startswith("p"):
            pid = item[1:]
        elif item.startswith("c"):
            command = item[1:]
        elif item.startswith("f"):
            descriptor = item[1:]
        elif item.startswith("n") and pid != str(os.getpid()):
            path = Path(item[1:])
            if path != ROOT and ROOT not in path.parents:
                continue
            local_executable = descriptor == "txt" and (
                path.is_relative_to(BACKEND / ".venv")
                or path.is_relative_to(FRONTEND / "node_modules")
                or os.access(path, os.X_OK)
            )
            database = path.name.endswith((".db", ".db-wal", ".db-shm", ".db-journal"))
            if (
                local_executable
                or database
                or (descriptor == "cwd" and is_consumer(pid, path))
            ):
                raise RuntimeError(
                    f"Stop {command} (PID {pid}) before resetting this checkout."
                )


def check_databases():
    require_local_path(DATA_DIR, directory=True)
    for path in (DATA_DIR / "sub.db", DATA_DIR / "torrents.db"):
        require_local_path(path)
        for suffix in ("-wal", "-shm", "-journal"):
            require_local_path(path.with_name(path.name + suffix))
        if path.exists() and path.stat().st_size:
            try:
                with closing(
                    sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
                ) as conn:
                    version = conn.execute("PRAGMA user_version").fetchone()[0]
            except sqlite3.DatabaseError as exc:
                raise RuntimeError(
                    f"Cannot read SQLite data in {path.relative_to(ROOT)}: {exc}"
                ) from exc
            if version != 0:
                raise RuntimeError(
                    f"Unsupported SQLite schema version in {path.relative_to(ROOT)}."
                )
    require_local_path(DATA_DIR / "bitcomet-device-id")


def initialize_databases():
    check_databases()
    run(
        [
            PYTHON,
            "-I",
            "-c",
            "from subgen.db import Store; "
            "from toolkit_api.devices import DeviceBook; "
            "from toolkit_api.state import DATA_DIR; "
            "Store(DATA_DIR / 'sub.db'); DeviceBook(DATA_DIR / 'torrents.db')",
        ],
        cwd=BACKEND,
    )


@contextmanager
def services():
    children = {}

    def start(name, args, cwd):
        children[name] = subprocess.Popen(args, cwd=cwd, start_new_session=True)

    try:
        yield children, start
    finally:
        stop_groups(children.values(), grace=8)


def check_services(children):
    for name, process in children.items():
        if process.poll() is not None:
            raise RuntimeError(
                f"{name} exited unexpectedly (status {process.returncode})."
            )


def wait_ready(children, port, path, *, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        check_services(children)
        with closing(
            http.client.HTTPConnection(LOOPBACK, port, timeout=1)
        ) as connection:
            try:
                connection.request("GET", path)
                if connection.getresponse().status == 200:
                    check_services(children)
                    return
            except (OSError, http.client.HTTPException):
                pass
        time.sleep(0.15)
    raise RuntimeError(f"Timed out waiting for {LOOPBACK}:{port}{path}.")


def dev():
    api_port = port_from_env("PORT")
    frontend_port = port_from_env("FRONTEND_PORT")
    if api_port == frontend_port:
        raise RuntimeError("PORT and FRONTEND_PORT must be different.")
    check_port("PORT", api_port)
    check_port("FRONTEND_PORT", frontend_port)
    prepare(preparation_options())
    check_databases()
    # Recheck after dependency preparation, which can take a while on first use.
    check_port("PORT", api_port)
    check_port("FRONTEND_PORT", frontend_port)
    with services() as (children, start):
        start(
            "FastAPI",
            [
                PYTHON,
                "-I",
                "-m",
                "uvicorn",
                "toolkit_api.main:app",
                "--reload",
                "--host",
                LOOPBACK,
                "--no-proxy-headers",
                "--port",
                str(api_port),
                "--log-level",
                "warning",
            ],
            BACKEND,
        )
        wait_ready(children, api_port, "/api/health")
        start(
            "Bun",
            [
                "bun",
                "run",
                "dev",
                "--port",
                str(frontend_port),
                "--api-port",
                str(api_port),
            ],
            FRONTEND,
        )
        wait_ready(children, frontend_port, "/")
        wait_ready(children, frontend_port, "/api/health")
        print(f"Toolkit UI  http://{LOOPBACK}:{frontend_port}", flush=True)
        print(f"Toolkit API http://{LOOPBACK}:{api_port}/docs", flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        while True:
            time.sleep(1)
            # The reload supervisor can stay alive after its API child exits.
            # Allow a normal reload to finish before failing the whole session.
            wait_ready(children, frontend_port, "/api/health", timeout=15)


def init():
    from reset_local import reset_checkout

    if not sys.stdin.isatty():
        raise RuntimeError(
            "Reset requires an interactive terminal. Nothing was deleted."
        )
    check_idle()
    pin = preparation_options()
    # Even a lockfile-only install must not rewrite the checkout on cancellation.
    with tempfile.TemporaryDirectory() as scratch:
        for name in ("package.json", "bun.lock", "bunfig.toml"):
            shutil.copyfile(FRONTEND / name, Path(scratch) / name)
        run(["bun", "ci", "--lockfile-only", "--offline"], cwd=scratch)

    def ready_to_reset():
        run(["uv", "python", "install", pin], cwd=BACKEND, env=uv_environment())
        check_idle()

    if reset_checkout(ROOT, ready_to_reset):
        prepare(pin)
        initialize_databases()
        print("Local environment rebuilt. Run make dev to start Toolkit.")


def interrupt(_signum, _frame):
    # Let the first signal unwind through owned-process cleanup.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {"dev", "init"}:
        print("Use make dev or make init.", file=sys.stderr)
        return 2
    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    command = sys.argv[1]
    try:
        with checkout_lock():
            if command == "dev":
                dev()
            else:
                init()
    except KeyboardInterrupt:
        print(f"make {command} interrupted.", file=sys.stderr)
        return 130
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"make {command}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
