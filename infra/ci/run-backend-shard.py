"""Partition the original ordinary pytest inventory and verify exact execution."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import sys
from xml.etree import ElementTree

import pytest

from ci_test_timing import TestTiming

ROOT = Path(__file__).resolve().parents[2]
TARGETS = ("tests", "../../plugins/sdk/tests", "../../plugins/proxmox/tests")
ROOT_MODULES = (
    "test_local_release_authority_postgres",
    "test_local_release_recovery",
    "test_local_release_remediation",
)
ORDINARY = (*TARGETS, *(f"--ignore=tests/{module}.py" for module in ROOT_MODULES))
SHARDS = ("identity", "database", "general")
DATABASE_MODULES = {
    "test_auth",
    "test_mfa",
    "test_mfa_postgres",
    "test_proxmox_guest_identity_postgres",
    "test_setup_postgres",
}
PHASES = ("setup", "call", "teardown")


def shard_for(module):
    if module.parent != ROOT / "apps/api/tests":
        return "general"
    if module.stem == "test_proxmox_identity_decisions_postgres":
        return "identity"
    if module.stem in DATABASE_MODULES or "migration" in module.stem or "backup" in module.stem:
        return "database"
    return "general"


class Shard:
    def __init__(self, name):
        self.name = name
        self.partitions = defaultdict(list)
        self.collected = []
        self.selected = []
        self.reports = defaultdict(list)
        self.deselected = 0

    def pytest_itemcollected(self, item):
        self.collected.append(item.nodeid)

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_modifyitems(self, config, items):
        selected, rejected = [], []
        for item in items:
            name = shard_for(item.path)
            self.partitions[name].append(item.nodeid)
            (selected if name == self.name else rejected).append(item)
        items[:] = selected
        config.hook.pytest_deselected(items=rejected)

    def pytest_collection_finish(self, session):
        self.selected = [item.nodeid for item in session.items]

    def pytest_deselected(self, items):
        self.deselected += len(items)

    def pytest_runtest_logreport(self, report):
        self.reports[report.nodeid].append((report.when, report.outcome))

    def verify_collection(self):
        partitions = {name: self.partitions[name] for name in SHARDS}
        assigned = [nodeid for ids in partitions.values() for nodeid in ids]
        if (not all(partitions.values()) or len(set(self.collected)) != len(self.collected)
                or Counter(assigned) != Counter(self.collected)
                or self.selected != partitions[self.name]
                or self.deselected != len(assigned) - len(partitions[self.name])):
            raise ValueError("Ordinary inventory must partition exactly into three nonempty shards.")
        return partitions

    def verify_execution(self, expected, report_path):
        if self.reports.keys() != set(expected) or any(
            phases != [(phase, "passed") for phase in PHASES] for phases in self.reports.values()
        ):
            raise ValueError("Every selected test must complete setup, call and teardown successfully.")
        cases = ElementTree.parse(report_path).findall(".//testcase")
        if len(cases) != len(expected) or any(len(case) for case in cases):
            raise ValueError("JUnit must contain one successful case per selected test, with zero skips.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shard", choices=SHARDS)
    parser.add_argument("--junitxml", type=Path)
    parser.add_argument("--collect-only", type=Path, metavar="INVENTORY_JSON")
    args = parser.parse_args()
    if (args.junitxml is None) == (args.collect_only is None):
        parser.error("provide either --junitxml or --collect-only")
    if Path.cwd() != ROOT / "apps/api":
        parser.error("run from apps/api")
    # Match the original python -m pytest import resolution.
    sys.path.insert(0, str(Path.cwd()))
    if args.junitxml:
        args.junitxml.unlink(missing_ok=True)
    shard = Shard(args.shard)
    extra = ["--collect-only"] if args.collect_only else [f"--junitxml={args.junitxml}"]
    result = pytest.main([*ORDINARY, "-q", "-rs", "--tb=short", *extra], plugins=[shard, TestTiming()])
    if result != pytest.ExitCode.OK:
        return result
    try:
        partitions = shard.verify_collection()
        ids = partitions[args.shard]
        if args.collect_only:
            args.collect_only.write_text(json.dumps(ids, indent=2) + "\n")
        else:
            shard.verify_execution(ids, args.junitxml)
    except (ValueError, OSError, ElementTree.ParseError) as exc:
        print(f"Ordinary regression verification failed: {exc}", file=sys.stderr)
        return 1
    print("Ordinary inventory: " + ", ".join(f"{name}={len(cases)}" for name, cases in partitions.items()))
    if args.junitxml:
        print(f"{args.shard}: {len(ids)} passed, 0 failed, 0 skipped, 0 errors, {shard.deselected} deselected")
        if output := os.getenv("GITHUB_OUTPUT"):
            digest = hashlib.sha256(json.dumps(partitions, sort_keys=True).encode()).hexdigest()
            with Path(output).open("a") as stream:
                stream.write(f"inventory={digest}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
