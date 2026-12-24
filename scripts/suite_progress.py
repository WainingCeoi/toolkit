"""Render both suites in the parent process and reconcile their final reports."""

import os
import re
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter

from check_options import CI, available_capacity
from pytest_progress import read_progress


def frontend_progress(log, files):
    # Parallel Bun workers repeat file headers as they switch between cases.
    output = log.read_text(errors="replace")
    shown = set(re.findall(r"^(src/[^\n]+\.test\.\w+):$", output, re.MULTILINE))
    # Name filters suppress headers for files with no matching case.
    report = log.with_suffix(".xml")
    if report.is_file():
        shown = {row.get("file") for row in ET.parse(report).findall("testsuite")}
    cases = Counter(re.findall(r"^\((pass|fail|skip|todo)\) ", output, re.MULTILINE))
    return dict(
        total=len(files),
        completed=len(shown & files),
        tests=sum(cases.values()),
        failed=cases["fail"],
    )


def progress_line(name, counts, elapsed, status, columns):
    total, done = counts.get("total"), counts.get("completed", 0)
    failed = counts.get("failed", 0)
    marker = f" ! {failed} failed" if failed else (" ! failed" if status else "")
    if total is None:
        return f"{name:<8} collecting · {elapsed}s{marker}"[:columns]
    if status == 0 and done != total:
        marker = " ! incomplete"
    ratio = f"{done}/{total}"
    detail = ""
    busy = counts.get("busy")
    if busy:
        dots = "".join("●" if active else "○" for active in busy)
        detail = f"  {dots} {sum(busy)}/{len(busy)}"
    if name == "frontend":
        detail = f" files · {counts['tests']} tests"
    for extra in (detail, ""):
        count = ratio + extra + marker
        width = min(20, columns - len(count) - 12)
        if width >= 6:
            filled = width * min(total, done) // total if total else 0
            bar = "#" * filled + "-" * (width - filled)
            return f"{name:<8} [{bar}] {count}"
    for text in (f"{name} {ratio}{marker}", f"{ratio}{marker}", ratio):
        if len(text) <= columns:
            return text
    return ratio[:columns]


def format_counts(counts):
    text = "{passed} passed, {failed} failed, {skipped} skipped".format(**counts)
    return text + (f", {counts['filtered']} filtered" if counts["filtered"] else "")


class ProgressDisplay:
    def __init__(self, suites, reports, workers, files):
        self.reports = reports
        self.workers = workers
        self.files = files
        self.live = not CI and sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
        self.rows = {name: f"{name:<8} waiting" for name in suites}
        self.shown = ()
        self.results = {}
        self.statuses = {}
        self.started = time.monotonic()
        self.next_report = self.started + 10
        self.next_check = self.started + 2

    def update(self, statuses, *, final=False):
        self.statuses.update(statuses)
        now = time.monotonic()
        if not final and now >= self.next_check:
            if available_capacity()[1] < 512:
                raise ValueError(
                    "Insufficient free memory to keep running test workers."
                )
            self.next_check = now + 2
        if not self.live and not (CI and now >= self.next_report) and not final:
            return
        elapsed = int(now - self.started)
        columns = (
            max(1, (shutil.get_terminal_size().columns or 80) - 1) if self.live else 200
        )
        for name, status in self.statuses.items():
            try:
                counts = (
                    frontend_progress(self.reports / "frontend.log", self.files)
                    if name == "frontend"
                    else read_progress(self.reports, self.workers)
                )
            except (OSError, ValueError, TypeError, ET.ParseError):
                counts = {}  # The final read below is strict.
            self.rows[name] = progress_line(name, counts, elapsed, status, columns)
        lines = tuple(self.rows.values())
        if self.live and lines != self.shown:
            move = f"\033[{len(self.shown)}A" if self.shown else ""
            print(
                move + "".join(f"\r\033[K{line}\n" for line in lines),
                end="",
                flush=True,
            )
            self.shown = lines
        elif not self.live:
            print(f"{elapsed}s · " + " | ".join(lines), flush=True)
            self.next_report = now + 10

    def check_report(self, suite):
        path = self.reports / f"{suite}.xml"
        try:
            document = ET.parse(path)
            cases = document.findall(".//testcase")
            if suite == "frontend":
                reported = [row.get("file") for row in document.findall("testsuite")]
                if sorted(reported) != sorted(self.files):
                    raise ValueError(
                        "Bun did not report each selected file exactly once."
                    )
                expected = int(document.getroot().get("tests", "-1"))
            else:
                progress = read_progress(self.reports, self.workers, final=True)
                expected = progress["total"]

            failed = sum(
                case.find("failure") is not None or case.find("error") is not None
                for case in cases
            )
            skipped = sum(case.find("skipped") is not None for case in cases)
            passed = len(cases) - failed - skipped
            if (
                not cases
                or len(cases) != expected
                or passed < 0
                or (suite == "frontend" and skipped == len(cases))
            ):
                raise ValueError("Empty or inconsistent test report.")
            if suite == "backend" and progress["failed"] != failed:
                raise ValueError("Pytest and JUnit failure counts disagree.")
            filtered = 0
            if suite == "frontend" and skipped:
                # Bun includes name-filtered cases in JUnit's skipped count.
                log = path.with_suffix(".log").read_text(errors="replace")
                match = re.search(r"^ +(\d+) filtered out$", log, re.MULTILINE)
                if match:
                    filtered = min(skipped, int(match[1]))
            self.results[suite] = dict(
                passed=passed,
                failed=failed,
                skipped=skipped - filtered,
                filtered=filtered,
            )
            return int(bool(failed))
        except (OSError, TypeError, ValueError, ET.ParseError) as error:
            with path.with_suffix(".log").open("a") as output:
                print(f"Invalid or missing report: {error}", file=output)
            return 1

    def summary(self, statuses, elapsed, partial):
        totals = Counter()
        for name in self.rows:
            counts = self.results.get(name)
            if counts:
                totals.update(counts)
            detail = format_counts(counts) if counts else "FAIL (no valid report)"
            print(f"{name:<8} {detail}")
        failures = [name for name, code in statuses.items() if code]
        result = f"FAIL ({', '.join(failures)})" if failures else "PASS"
        scope = " (partial)" if partial else ""
        if len(self.results) == len(self.rows):
            result += f" · {format_counts(totals)}"
        print(f"Summary{scope}: {result} · {elapsed:.2f}s")
