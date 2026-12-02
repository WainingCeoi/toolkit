"""Record pytest progress for the make test runner."""

import json
import os
from pathlib import Path


class Progress:
    def __init__(self, path):
        self.path = Path(path)
        self.failed = False

    def write(self, event):
        try:
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event) + "\n")
        except OSError:
            # Progress reporting must never change the test result.
            pass

    def pytest_collection_finish(self, session):
        self.write({"total": len(session.items)})

    def pytest_runtest_logreport(self, report):
        self.failed |= report.failed

    def pytest_runtest_logfinish(self):
        self.write({"tests": 1, "failed": int(self.failed)})
        self.failed = False


def pytest_configure(config):
    path = os.environ.get("TOOLKIT_PYTEST_PROGRESS")
    if path:
        config.pluginmanager.register(Progress(path))
