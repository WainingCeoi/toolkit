"""Read best-effort test progress and render it on stdout."""

import json
import os
import shutil
import sys

BAR_WIDTH = 20


def read_pytest_progress(path):
    total = None
    completed = tests = failed = 0
    try:
        lines = path.read_bytes().split(b"\n")
    except OSError:
        return completed, total, tests, failed

    # Ignore any partial record at the end while the producer is writing.
    for line in lines[:-1]:
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        if "total" in event:
            value = event["total"]
            if type(value) is int and value >= 0:
                total = value
            continue
        cases, failures = event.get("tests"), event.get("failed")
        if (
            type(cases) is not int
            or type(failures) is not int
            or not 0 <= failures <= cases
        ):
            continue
        if cases != 1:
            continue
        completed += 1
        tests += cases
        failed += failures
    return completed, total, tests, failed


def read_bun_progress(path, files):
    # Parallel workers may print the same file header again between cases.
    # Progress is best-effort. Bun's exit code decides whether the suite passed.
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return 0, len(files), 0, 0
    seen = {line[:-1] for line in lines if line.endswith(":")}
    passed = sum(line.startswith("(pass)") for line in lines)
    failed = sum(line.startswith("(fail)") for line in lines)
    return len(seen & files), len(files), passed + failed, failed


class ProgressDisplay:
    def __init__(self, reports, files):
        self.files = files
        self.reports = reports
        self.tty = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
        self.lines = []

    def update(self, statuses, *, final):
        if not self.tty and not final:
            return
        columns = max(1, shutil.get_terminal_size().columns - 1)
        label_width = max(map(len, statuses))
        summary = []
        lines = []
        for name, status in statuses.items():
            frontend = name == "frontend"
            if frontend:
                completed, total, tests, failed = read_bun_progress(
                    self.reports / "frontend.log", self.files
                )
            else:
                completed, total, tests, failed = read_pytest_progress(
                    self.reports / "backend.jsonl"
                )
            count = f"{completed}/{total if total is not None else '--'}"
            if frontend:
                count += f" files · {tests} tests"
            if status is not None and total is not None and completed < total:
                count += " ! incomplete"
            if failed:
                count += f" ! {failed} failed"
            elif status:
                count += " ! failed"
            summary.append(f"{name} {count}")
            filled = BAR_WIDTH * min(completed, total) // total if total else 0
            bar = "#" * filled + "-" * (BAR_WIDTH - filled)
            lines.append(f"{name:<{label_width}} [{bar}] {count}"[:columns])

        if not self.tty:
            print("Tests: " + ", ".join(summary), flush=True)
        elif lines != self.lines:
            move = f"\033[{len(self.lines)}A" if self.lines else ""
            sys.stdout.write(move + "".join(f"\r\033[K{line}\n" for line in lines))
            sys.stdout.flush()
            self.lines = lines
