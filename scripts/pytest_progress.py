"""Publish pytest's selection and results once, and activity from each worker."""

import json
import os
from pathlib import Path


class Activity:
    def __init__(self, path):
        self.busy = path

    def pytest_runtest_logstart(self):
        self.busy.touch()

    def pytest_runtest_logfinish(self):
        self.busy.unlink(missing_ok=True)


class Reports:
    def __init__(self, path):
        self.path = path
        self.collected = False

    def write(self, row):
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")

    def pytest_xdist_node_collection_finished(self, ids):
        # xdist checks all workers' ordered selections before dispatching cases.
        if not self.collected:
            self.write(ids)
            self.collected = True

    def pytest_collection_finish(self, session):
        if not session.config.option.numprocesses:
            self.write([item.nodeid for item in session.items])

    def pytest_runtest_logreport(self, report):
        self.write(
            [
                report.nodeid,
                report.when,
                report.outcome,
                getattr(report, "worker_id", "serial"),
            ]
        )


def pytest_configure(config):
    path = Path(os.environ["CHECK_REPORTS"])
    if hasattr(config, "workerinput"):
        worker = config.workerinput["workerid"]
        config.pluginmanager.register(Activity(path / f"{worker}.busy"))
    else:
        config.pluginmanager.register(Reports(path / "backend.jsonl"))


def read_progress(directory, workers, *, final=False):
    """Only the controller's ordered phase records determine completeness."""
    path = directory / "backend.jsonl"
    busy = [False] * workers
    if not final:
        busy = [(directory / f"gw{i}.busy").exists() for i in range(workers)]
    data = path.read_bytes() if path.exists() else b""
    rows = data.split(b"\n")
    if final and (rows[-1] or len(rows) < 2):
        raise ValueError("Missing or truncated pytest report.")
    if len(rows) == 1:
        return {"completed": 0, "busy": busy}
    ids = json.loads(rows[0])
    if not isinstance(ids, list) or not all(isinstance(i, str) and i for i in ids):
        raise ValueError("Invalid pytest collection.")
    slots = {f"gw{i}" for i in range(workers)} if workers else {"serial"}
    phases = {}
    failed = set()
    completed = 0
    for line in rows[1:-1]:
        record = json.loads(line)
        if not isinstance(record, list) or len(record) != 4 or record[3] not in slots:
            raise ValueError("Invalid pytest event or worker.")
        node, when, outcome, worker = record
        if outcome not in ("failed", "skipped", "passed"):
            raise ValueError(f"Unknown pytest result for {node}.")
        if outcome == "failed":
            failed.add(node)
        phases.setdefault(node, []).append((when, outcome, worker))
        completed += when == "teardown"
    if final:
        if not ids or len(ids) != len(set(ids)) or set(ids) != phases.keys():
            raise ValueError("Empty, duplicate, missing or unexpected pytest case IDs.")
        for node, events in phases.items():
            expected = (
                ["setup", "call", "teardown"]
                if events[0][1] == "passed"
                else ["setup", "teardown"]
            )
            if [phase for phase, _, _ in events] != expected or len(
                {e[2] for e in events}
            ) != 1:
                raise ValueError(f"Duplicate or incomplete pytest result for {node}.")
    return {
        "completed": completed,
        "total": len(ids),
        "failed": len(failed),
        "busy": busy,
    }
