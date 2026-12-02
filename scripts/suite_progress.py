"""Read best-effort test progress and render it on stdout."""

import json
import os
import shutil
import sys

BAR_WIDTH = 20


def read_progress(path, frontend):
    total = None
    completed = tests = failed = 0
    files = set()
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
        if frontend:
            file = event.get("file")
            if not isinstance(file, str) or file in files:
                continue
            files.add(file)
        elif cases != 1:
            continue
        completed += 1
        tests += cases
        failed += failures
    return completed, total, tests, failed


class ProgressDisplay:
    def __init__(self, reports):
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
            completed, total, tests, failed = read_progress(
                self.reports / f"{name}.jsonl", frontend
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
