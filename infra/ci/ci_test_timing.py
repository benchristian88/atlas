"""Emit bounded pytest timing summaries without captured output or parameter IDs."""

from collections import defaultdict
import os
from pathlib import Path
import re
from time import monotonic


class TestTiming:
    def __init__(self):
        self.started = monotonic()
        self.collected = None
        self.finished = None
        self.modules = defaultdict(float)
        self.phases = defaultdict(list)

    def pytest_collection_finish(self):
        self.collected = monotonic()

    def pytest_runtest_logreport(self, report):
        module, _, test = report.nodeid.partition("::")
        # Parametrization IDs can contain arbitrary data. Report only code names.
        name = test.partition("[")[0]
        if not re.fullmatch(r"\w+(?:::\w+)*", name):
            name = "(unnamed case)"
        self.modules[module] += report.duration
        self.phases[report.when].append((report.duration, f"{module}::{name}"))

    def pytest_sessionfinish(self):
        self.finished = monotonic()

    def pytest_terminal_summary(self, terminalreporter):
        if self.collected is None:
            return
        assert self.finished is not None
        lines = [
            f"Collection: {self.collected - self.started:.2f}s",
            f"Execution and report generation: {self.finished - self.collected:.2f}s",
            "Slowest modules (sum of setup, call and teardown):",
        ]
        modules = ((duration, name) for name, duration in self.modules.items())
        lines.extend(f"  {duration:8.2f}s  {name}" for duration, name in sorted(modules, reverse=True)[:8])
        for phase in ("setup", "call", "teardown"):
            if self.phases[phase]:
                lines.append(f"Slowest {phase} phases:")
                slowest = sorted(self.phases[phase], reverse=True)[:4]
                lines.extend(f"  {duration:8.2f}s  {name}" for duration, name in slowest)
        terminalreporter.write_sep("=", "Atlas CI timings")
        for line in lines:
            terminalreporter.write_line(line)
        if summary := os.getenv("GITHUB_STEP_SUMMARY"):
            with Path(summary).open("a") as stream:
                stream.write("### Atlas CI pytest timings\n\n```text\n" + "\n".join(lines) + "\n```\n")


def pytest_configure(config):
    config.pluginmanager.register(TestTiming())
