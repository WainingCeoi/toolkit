"""Resolve one CPU and memory budget before starting either test suite."""

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

CI = any(
    os.environ.get(key, "").lower() not in ("", "false", "0")
    for key in ("CI", "GITHUB_ACTIONS")
)


def available_capacity():
    try:
        return capacity()
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
        raise ValueError(f"Cannot measure worker capacity ({error}).") from error


def capacity():
    cpus = (
        len(os.sched_getaffinity(0))
        if hasattr(os, "sched_getaffinity")
        else os.cpu_count()
    )
    cpus = cpus or 1
    if sys.platform == "darwin":
        stats = subprocess.check_output(["vm_stat"], text=True, timeout=5)
        page = int(re.search(r"page size of (\d+)", stats)[1])
        available = page * sum(
            int(value)
            for value in re.findall(
                r"Pages (?:free|inactive|speculative):\s*(\d+)", stats
            )
        )
    else:
        info = Path("/proc/meminfo").read_text()
        available = int(re.search(r"MemAvailable:\s*(\d+)", info)[1]) * 1024
        # In containers the host totals can exceed our cgroup's allocation.
        root = Path("/sys/fs/cgroup")
        for entry in Path("/proc/self/cgroup").read_text().splitlines():
            if not entry.startswith("0::"):
                continue
            group = (root / entry[3:].lstrip("/")).resolve()
            if not group.is_relative_to(root):
                group = root
            for folder in (group, *group.parents):
                if not folder.is_relative_to(root):
                    break
                cpu, memory = folder / "cpu.max", folder / "memory.max"
                if cpu.exists():
                    quota, period = cpu.read_text().split()
                    if quota != "max":
                        cpus = min(cpus, max(1, int(quota) // int(period)))
                if memory.exists() and (limit := memory.read_text().strip()) != "max":
                    used = int((folder / "memory.current").read_text())
                    available = min(available, int(limit) - used)
    return cpus, available // (1024 * 1024)


def selectors(root, suite):
    """Accept test locations and name filters, never isolation or reporting flags."""
    name = f"{suite.upper()}_TEST_ARGS"
    values = shlex.split(os.environ.get(name, ""))
    backend = suite == "backend"
    flags = (
        {"-k", "-m"} if backend else {"-t", "--testNamePattern", "--test-name-pattern"}
    )
    boundary = root / ("tests" if backend else "src")
    pending = iter(values)
    selected = []
    paths = []
    for value in pending:
        if value in flags:
            argument = next(pending, None)
            if not argument or argument.startswith("-"):
                raise ValueError(f"{name} requires a value for {value}")
            if backend:
                selected.extend((value, argument))
            else:
                selected.append("--test-name-pattern=" + argument)
            continue
        location, separator, item = value.partition("::")
        path = (root / location).resolve()
        if (
            value.startswith("-")
            or not path.is_relative_to(boundary)
            or not path.exists()
        ):
            raise ValueError(
                f"{name} accepts test paths and {'/'.join(sorted(flags))} only"
            )
        paths.append(path)
        if backend:
            selected.append(str(path.relative_to(root)) + separator + item)
        elif not separator:
            selected.append("./" + path.relative_to(root).as_posix())
        else:
            raise ValueError(f"{name} requires -t to select individual tests")
    if backend:
        if not paths:
            selected.append("tests")
        return selected, None
    files = {
        path.relative_to(root).as_posix()
        for path in boundary.rglob("*.test.*")
        if path.is_file()
        and not path.is_symlink()
        and (not paths or any(path.is_relative_to(parent) for parent in paths))
    }
    if not files:
        raise ValueError("No frontend test files selected.")
    return selected, files


@dataclass(frozen=True)
class Workers:
    backend: int
    frontend: int
    concurrent: bool

    def pytest_args(self):
        return [
            "-p",
            "xdist.plugin",
            "-n",
            str(self.backend),
            "--dist",
            "load",
            "--maxschedchunk=1",
            "--max-worker-restart=0",
        ]

    def bun_args(self):
        return [f"--parallel={self.frontend}"] if self.frontend > 1 else []


def selection(root):
    suites = ("backend", "frontend")
    suite = os.environ.get("TEST_SUITE", "all")
    if suite not in ("all", *suites):
        raise ValueError("TEST_SUITE must be all, backend, or frontend.")
    names = suites if suite == "all" else (suite,)
    options, files = {}, None
    for name in names:
        options[name], selected = selectors(root / name, name)
        if name == "frontend":
            files = selected
    partial = suite != "all" or any(
        os.environ.get(f"{n.upper()}_TEST_ARGS") for n in names
    )
    return options, files, partial, worker_plan(suite, files)


def worker_plan(suite, files):
    backend_mib = 768
    raw = os.environ.get("TEST_WORKERS", "")
    if raw not in ("", "auto") and not re.fullmatch(r"0|[1-9][0-9]*", raw):
        raise ValueError(
            "TEST_WORKERS must be auto, a positive integer, or 0 (serial)."
        )
    for name in ("backend", "frontend"):
        if suite not in ("all", name) and os.environ.get(name.upper() + "_TEST_ARGS"):
            raise ValueError(f"Test arguments supplied for unselected suite {name}.")
    cpu, memory = available_capacity()
    # Leave room for the controllers, remaining checks and local services.
    budget = memory - 512
    bun_mib = 192
    if budget < (bun_mib if suite == "frontend" else backend_mib):
        raise ValueError(
            f"Insufficient memory for test workers ({memory} MiB available)."
        )
    if raw == "0":
        print("TEST_WORKERS=0 · serial execution", flush=True)
        return Workers(0, 1, False)

    together = suite == "all" and cpu > 1 and budget >= backend_mib + bun_mib
    limit = int(raw) if raw.isdecimal() else cpu
    backend = frontend = 0
    if suite != "frontend":
        target = limit if raw else (3 if CI else 6)
        backend = min(
            target, cpu - int(together), (budget - bun_mib * together) // backend_mib
        )
    if suite != "backend":
        used = backend if together else 0
        frontend = min(
            len(files), limit, cpu - used, (budget - used * backend_mib) // bun_mib
        )
    selected = []
    if backend:
        selected.append(f"pytest {backend} (shared queue)")
    if frontend:
        selected.append(f"Bun {frontend} (files {len(files)})")
    if raw.isdecimal() and any(
        count and count < limit for count in (backend, frontend)
    ):
        selected.append("capped by CPU, memory or selected files")
    if suite == "all" and not together:
        selected.append("sequential suites")
    default = "CI default" if CI else "local default"
    print(
        f"Workers · {raw or default} · {', '.join(selected)} · "
        f"{cpu} CPUs, {memory} MiB available",
        flush=True,
    )
    return Workers(backend, frontend, together)
