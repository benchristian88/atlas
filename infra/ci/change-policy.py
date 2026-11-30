"""Select routine CI from a verified PR diff and enforce the selected job results."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess


FULL = "full"
DOCUMENTATION = "documentation"
PRESENTATION = "presentation"
DOCUMENTATION_PATHS = {
    "docs/history/README.md",
    "docs/product/feature-ledger.md",
    "docs/product/status.md",
}
PRESENTATION_PATHS = {"apps/web/components/onboarding-showcase.module.css"}
SHARDS = ("backend-identity", "backend-database", "backend-general")
BACKEND_JOBS = {*SHARDS, "root-security"}
FRONTEND_RELEASE_JOBS = {"frontend", "release-and-deployment-integrity"}
SHA = re.compile(r"[0-9a-f]{40}")
REGULAR_FILE_CHANGES = {
    b"A": (b"000000", b"100644"),
    b"D": (b"100644", b"000000"),
    b"M": (b"100644", b"100644"),
}


def git(*arguments):
    return subprocess.run(
        ["git", "--no-replace-objects", *arguments],
        check=True, capture_output=True, timeout=30,
    ).stdout


def changed_paths(start, end):
    # Disabling rename detection represents moves as deletion + addition, even
    # if only one side is allowlisted. Raw records also identify special files.
    raw = git(
        "diff", "--raw", "-z", "--no-renames", "--no-ext-diff", "--no-textconv",
        "--ignore-submodules=none", start, end, "--",
    )
    if not raw:
        return set()
    records = raw.split(b"\0")
    if records[-1] or len(records) % 2 != 1:
        raise ValueError("Invalid Git diff records")
    paths = set()
    for header, path in zip(records[0:-1:2], records[1:-1:2], strict=True):
        old_mode, new_mode, _, _, status = header.split()
        if not old_mode.startswith(b":") or REGULAR_FILE_CHANGES.get(status) != (old_mode[1:], new_mode):
            raise ValueError("Git diff includes a file mode outside the allowlist")
        paths.add(path.decode("utf-8"))
    return paths


def classify_pull_request():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["pull_request"]
    base, head, tested = event["base"]["sha"], event["head"]["sha"], os.environ["GITHUB_SHA"]
    if not all(SHA.fullmatch(sha) for sha in (base, head, tested)):
        raise ValueError("Invalid comparison SHA")
    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("Incomplete Git history")
    if git("rev-parse", "HEAD").decode().strip() != tested:
        raise ValueError("Checkout differs from tested SHA")
    if git("rev-list", "--parents", "-n", "1", tested).decode().split() != [tested, base, head]:
        raise ValueError("Tested merge parents differ from the PR event")
    merge_bases = git("merge-base", "--all", base, head).decode().split()
    if len(merge_bases) != 1 or not SHA.fullmatch(merge_bases[0]):
        raise ValueError("No unique merge base")

    # Check the complete PR delta and the delta actually introduced by the merge
    # into the base, including merge resolutions.
    paths = changed_paths(merge_bases[0], head) | changed_paths(base, tested)
    if paths and paths <= DOCUMENTATION_PATHS:
        return DOCUMENTATION
    if paths & PRESENTATION_PATHS and paths <= DOCUMENTATION_PATHS | PRESENTATION_PATHS:
        return PRESENTATION
    return FULL


def select(mode):
    event = os.environ.get("GITHUB_EVENT_NAME")
    candidate = FULL
    if event == "pull_request":
        try:
            candidate = classify_pull_request()
        except Exception:
            # This is the only point that can authorize less validation. Never
            # emit a selective result on an exception or log untrusted details.
            print("PR classification unavailable. Falling back to full CI.")
    if candidate not in {FULL, DOCUMENTATION, PRESENTATION}:
        candidate = FULL
    effective = candidate if mode == "selective" and event == "pull_request" else FULL
    print(f"CI mode={mode}, candidate={candidate}, effective={effective}")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        print(f"policy={effective}", file=output)


def verify(gate, mode):
    jobs = json.loads(os.environ["ATLAS_CI_NEEDS"])
    if jobs.get("change-policy", {}).get("result") != "success":
        raise SystemExit("Change policy must complete successfully.")
    policy = jobs["change-policy"]["outputs"].get("policy", "")
    allowed = {FULL}
    if mode == "selective" and os.environ.get("GITHUB_EVENT_NAME") == "pull_request":
        allowed.update((DOCUMENTATION, PRESENTATION))
    if policy not in allowed:
        raise SystemExit("Missing or invalid effective CI policy.")

    if gate == "backend":
        expected = dict.fromkeys(BACKEND_JOBS, "success" if policy == FULL else "skipped")
    else:
        expected = dict.fromkeys(
            FRONTEND_RELEASE_JOBS, "skipped" if policy == DOCUMENTATION else "success",
        )
        expected["backend"] = "success"
    expected["change-policy"] = "success"
    if jobs.keys() != expected.keys():
        raise SystemExit("CI dependency results differ from the required job set.")
    for name, result in sorted(expected.items()):
        actual = jobs[name].get("result")
        print(f"{name}: {actual} (expected {result})")
        if actual != result:
            raise SystemExit(f"{name} did not report the policy-required result.")

    if gate == "backend" and policy == FULL:
        inventories = [jobs[name]["outputs"].get("inventory", "") for name in SHARDS]
        if len(set(inventories)) != 1 or not re.fullmatch(r"[0-9a-f]{64}", inventories[0]):
            raise SystemExit("Ordinary shards must verify the same complete test inventory.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("shadow", "selective"), required=True)
    parser.add_argument("operation", choices=("select", "backend", "required"))
    args = parser.parse_args()
    if args.operation == "select":
        select(args.mode)
    else:
        verify(args.operation, args.mode)
