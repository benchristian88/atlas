"""Protect the routine CI boundary and its complete regression configuration."""
import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

import yaml
import pytest

ROOT = Path(__file__).resolve().parents[3]
# Reviewed official release commits whose action.yml declares runs.using=node24.
NODE24_ACTION_PINS = {
    "actions/checkout": "3d3c42e5aac5ba805825da76410c181273ba90b1",  # v7.0.1
    "actions/setup-node": "949feb2413d6458794dcd2491c4babbbce0c15c1",  # v7.1.0
    "actions/setup-python": "6d4fd22b20465ccc0f7354476588e8df7c9ca0e0",  # v7.1.0
}


def workflow(name="ci"):
    # GitHub uses YAML 1.2; BaseLoader keeps the key 'on' intact.
    return yaml.load((ROOT / f".github/workflows/{name}.yml").read_text(), Loader=yaml.BaseLoader)


def ordinary_job():
    return workflow("backend-shard")["jobs"]["regression"]


def runs(job):
    return "\n".join(step.get("run", "") for step in job["steps"])


def test_ci_triggers_required_checks_and_cancellation():
    ci = workflow()
    call = ci["on"]["workflow_call"]
    assert ci["on"] == {"pull_request": {"branches": ["dev", "main"]},
                        "push": {"branches": ["dev", "main"]}, "workflow_dispatch": "",
                        "workflow_call": call}
    assert call["inputs"]["release-qualification"]["required"] == "true"
    assert call["inputs"]["release-qualification"]["type"] == "boolean"
    assert call["outputs"]["qualified-sha"]["value"] == "${{ jobs.required.outputs.qualified-sha }}"
    assert ci["concurrency"]["cancel-in-progress"] == "true"
    assert "github.workflow" in ci["concurrency"]["group"]
    assert "github.event.pull_request.number || github.ref" in ci["concurrency"]["group"]
    assert ci["env"]["ATLAS_CI_MODE"] in {"shadow", "selective"}
    assert ci["env"]["ATLAS_CI_RELEASE_MODE"] == "${{ inputs.release-qualification && 'shadow' || '' }}"
    jobs = ci["jobs"]
    assert {name: job["name"] for name, job in jobs.items() if "uses" not in job} == {
        "change-policy": "CI change policy",
        "backend": "Backend / PostgreSQL", "root-security": "Backend / Root security",
        "frontend": "Frontend", "release-and-deployment-integrity": "Release & Deployment Integrity",
        "required": "Atlas CI Required",
    }
    shard_jobs = {name: job for name, job in jobs.items() if "uses" in job}
    assert {name: job["with"]["shard"] for name, job in shard_jobs.items()} == {
        "backend-identity": "identity", "backend-database": "database", "backend-general": "general",
    }
    for job in shard_jobs.values():
        assert job["uses"] == "./.github/workflows/backend-shard.yml"
    assert set(jobs["backend"]["needs"]) == {"change-policy", *shard_jobs, "root-security"}
    assert set(jobs["required"]["needs"]) == {
        "change-policy", "backend", "frontend", "release-and-deployment-integrity",
    }
    assert jobs["change-policy"]["outputs"] == {"policy": "${{ steps.selection.outputs.policy }}"}
    assert jobs["change-policy"]["steps"][0]["with"]["fetch-depth"] == "0"
    assert jobs["change-policy"]["steps"][1]["id"] == "selection"
    assert not {"if", "needs"} & jobs["change-policy"].keys()
    for name in ("backend", "required"):
        assert jobs[name]["if"] == "always()"
    for name in (*shard_jobs, "root-security", "frontend", "release-and-deployment-integrity"):
        job = jobs[name]
        assert job["needs"] == "change-policy"
        policy = "needs.change-policy.outputs.policy"
        skip = f"{policy} == 'documentation'"
        if name in {*shard_jobs, "root-security"}:
            skip = f"({skip} || {policy} == 'presentation')"
        assert " ".join(job["if"].split()) == (
            "${{ !cancelled() && !(!inputs.release-qualification && github.event_name == 'pull_request' && "
            f"needs.change-policy.result == 'success' && {skip}" + ") }}"
        )
    docs = jobs["required"]["steps"][-2]
    assert docs["if"] == ("needs.change-policy.outputs.policy == 'documentation' || "
                          "needs.change-policy.outputs.policy == 'presentation'")
    assert "pytest apps/api/tests/test_repository_docs.py" in docs["run"]
    qualification = jobs["required"]["steps"][-1]
    assert jobs["required"]["outputs"] == {"qualified-sha": "${{ steps.qualification.outputs.sha }}"}
    assert qualification["id"] == "qualification"
    assert qualification["if"] == "inputs.release-qualification"
    for job in jobs.values():
        if "uses" not in job:
            assert job["runs-on"] == "ubuntu-24.04" and "timeout-minutes" in job
    reusable = workflow("backend-shard")
    assert set(reusable["on"]) == {"workflow_call"}
    assert reusable["on"]["workflow_call"]["outputs"]["inventory"]["value"] == "${{ jobs.regression.outputs.inventory }}"
    assert ordinary_job()["outputs"] == {"inventory": "${{ steps.regression.outputs.inventory }}"}
    assert ordinary_job()["runs-on"] == "ubuntu-24.04" and "timeout-minutes" in ordinary_job()


def test_ci_has_only_read_permissions_pinned_actions_and_no_publication():
    ci, reusable, release = workflow(), workflow("backend-shard"), workflow("release")
    assert ci["permissions"] == {"contents": "read"}
    assert "permissions" not in reusable
    for configuration in (ci, reusable, release):
        for job in configuration["jobs"].values():
            for step in job.get("steps", []):
                name, _, pin = step.get("uses", "").partition("@")
                if name in NODE24_ACTION_PINS:
                    assert pin == NODE24_ACTION_PINS[name]
    for job in [*ci["jobs"].values(), ordinary_job()]:
        assert not {"permissions", "continue-on-error", "secrets"} & job.keys()
        for step in job.get("steps", []):
            assert "continue-on-error" not in step
            if "uses" in step:
                assert re.fullmatch(r"actions/[a-z-]+@[a-f0-9]{40}", step["uses"])
                assert step["uses"].split("@")[0] in NODE24_ACTION_PINS
                assert "artifact" not in step["uses"]
                if step["uses"].startswith("actions/checkout@"):
                    assert step["with"]["persist-credentials"] == "false"
                    assert step["with"]["ref"] == "${{ github.sha }}"
            assert "${{" not in step.get("run", "")
            assert "GH_TOKEN" not in step.get("env", {})
        if "steps" in job:
            shell = runs(job)
            assert all(command not in shell for command in (
                "publish.py", "gh release", "git tag", "git push", "docker push", "--tag", "|| true", "eval "))
    for name in ("ci", "backend-shard"):
        assert "secrets." not in (ROOT / f".github/workflows/{name}.yml").read_text()


def test_backend_enables_every_optional_database_suite_and_rejects_skips():
    job = ordinary_job()
    assert job["env"]["PYTHONPATH"] == "${{ github.workspace }}/plugins/sdk:${{ github.workspace }}/plugins/proxmox"
    redis_urls = {
        "ATLAS_TEST_H3_REDIS_URL": "redis://127.0.0.1:6379/0",
        "ATLAS_TEST_CP2_REDIS_URL": "redis://127.0.0.1:6379/1",
    }
    for name, url in redis_urls.items():
        assert job["env"][name] == url
    redis = job["services"]["redis"]
    assert re.fullmatch(r"redis:7\.4\.\d+-alpine@sha256:[a-f0-9]{64}", redis["image"])
    assert redis["ports"] == ["127.0.0.1:6379:6379"]
    assert '--health-cmd "redis-cli ping"' in redis["options"]
    source = (ROOT / "infra/ci/prepare-postgres.py").read_text()
    tree = ast.parse(source)
    databases = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "DATABASES" for target in node.targets))
    required = set()
    for path in (ROOT / "apps/api/tests").glob("test_*.py"):
        required.update(re.findall(r"ATLAS_TEST_[A-Z0-9_]+URL", path.read_text()))
    assert required - redis_urls.keys() == set(databases)
    assert len({name for name, _ in databases.values()}) == len(databases) == 15
    assert sum(migrate for _, migrate in databases.values()) == 5
    assert all(not migrate for key, (_, migrate) in databases.items() if "MIGRATION" in key)
    assert "NOSUPERUSER NOCREATEDB NOCREATEROLE" in source
    shell = runs(job)
    assert 'echo "REDIS_URL=redis://127.0.0.1:6379/0" >> "$GITHUB_ENV"' in shell
    assert re.search(r"postgres:17\.\d+-alpine@sha256:[a-f0-9]{64}", shell)
    assert "--publish 127.0.0.1:5432:5432" in shell
    assert "POSTGRES_HOST_AUTH_METHOD" not in shell
    assert "--env-file" in shell and "configuration.py --method docker_compose" in shell
    assert 'run-backend-shard.py "$ATLAS_CI_SHARD" --junitxml' in shell
    assert "assert len(heads) == 1" in shell
    assert "compileall -q" in shell and "apps/worker/worker apps/runtime" in shell
    contract_steps = [step for step in job["steps"] if step.get("run", "").startswith("python -m pytest docs/architecture/integrations/contracts/tests")]
    assert len(contract_steps) == 1 and contract_steps[0]["if"] == "inputs.shard == 'identity'"
    assert [step["if"] for step in job["steps"] if "if" in step] == ["inputs.shard == 'identity'", "always()"]
    assert "pip install -e" not in shell and "requirements-dev.txt" not in shell
    dependencies = (ROOT / "infra/ci/install-linux-dependencies.sh").read_text()
    assert "postgresql-client-17" in dependencies and re.search(r"nginx-1\.\d+\.\d+\.tar\.gz", dependencies)
    assert "sha256sum -c -" in dependencies and "signed-by=" in dependencies


def ci_module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"infra/ci/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def local_release_runner():
    return ci_module("run-local-release-tests")


def test_root_security_suites_are_mandatory_in_existing_backend_check(monkeypatch):
    job = workflow()["jobs"]["root-security"]
    ordinary = next(step for step in ordinary_job()["steps"] if step.get("id") == "regression")
    image = next(step for step in job["steps"] if step.get("name", "").startswith("Build private root"))
    privileged = next(step for step in job["steps"] if step.get("name", "").startswith("Root-only local-release"))
    assert all("if" not in step for step in (ordinary, image, privileged))
    assert "sudo" not in ordinary["run"]
    monkeypatch.syspath_prepend(str(ROOT / "infra/ci"))
    selector = ci_module("run-backend-shard")
    runner = local_release_runner()
    assert selector.TARGETS == ("tests", "../../plugins/sdk/tests", "../../plugins/proxmox/tests")
    assert selector.ORDINARY[3:] == tuple(f"--ignore=tests/{name}.py" for name in runner.TEST_MODULES)
    assert len(runner.TEST_MODULES) == 3
    assert runner.MINIMUM_TESTS == 83
    assert "--file apps/api/Dockerfile -t atlas-ci-local-release-api" in image["run"]
    assert "build tests" in image["run"] and "run --rm tests" in privileged["run"]
    cleanup = next(step for step in job["steps"] if step.get("if") == "always()")
    assert "down --volumes --remove-orphans" in cleanup["run"]
    assert "trap 'rm -f" in cleanup["run"] and "atlas-ci-local-release.env" in cleanup["run"]

    compose = yaml.safe_load((ROOT / "infra/ci/docker-compose.local-release-tests.yml").read_text())
    assert compose["networks"] == {"default": {"internal": True}}
    assert set(compose["services"]) == {"postgres", "tests"}
    tests = compose["services"]["tests"]
    assert tests["user"] == "0:0" and tests["cap_drop"] == ["ALL"]
    assert set(tests["cap_add"]) == {"SETUID", "SETGID"}
    assert tests["security_opt"] == ["no-new-privileges:true"]
    assert tests["depends_on"] == {"postgres": {"condition": "service_healthy"}}
    assert "volumes" not in tests
    assert compose["services"]["postgres"]["volumes"] == ["postgres_data:/var/lib/postgresql/data"]
    for service in compose["services"].values():
        assert not {"ports", "privileged", "network_mode", "pid", "devices"} & service.keys()
    dockerfile = (ROOT / "infra/ci/local-release-tests.Dockerfile").read_text()
    assert "FROM atlas-ci-local-release-api" in dockerfile
    assert "cp -a /app/app/attestation/bin /workspace/apps/api/app/attestation/bin" in dockerfile


@pytest.mark.parametrize("problem", [None, "skipped", "failure", "error", "missing_module", "missing_cases"])
def test_root_security_report_rejects_incomplete_or_nonpassing_execution(tmp_path, problem):
    from xml.etree import ElementTree as ET
    runner = local_release_runner()
    suite = ET.Element("testsuite")
    for index in range(runner.MINIMUM_TESTS):
        module = runner.TEST_MODULES[index % len(runner.TEST_MODULES)]
        if problem == "missing_module":
            module = runner.TEST_MODULES[0]
        case = ET.SubElement(suite, "testcase", classname=f"tests.{module}", name=f"test_{index}")
        if index == 0 and problem in {"skipped", "failure", "error"}:
            ET.SubElement(case, problem)
    if problem == "missing_cases":
        suite.remove(case)
    path = tmp_path / "report.xml"
    ET.ElementTree(suite).write(path)
    if problem is None:
        runner.verify_report(path)
    else:
        with pytest.raises(AssertionError):
            runner.verify_report(path)


def test_backend_cleanup_removes_credentials_and_attempts_both_clusters_on_failure(tmp_path):
    for kind, job, command in (
        ("local-release", workflow()["jobs"]["root-security"], "compose"),
        ("postgres", ordinary_job(), "rm"),
    ):
        workspace = tmp_path / kind
        workspace.mkdir()
        cleanup = next(step for step in job["steps"] if step.get("if") == "always()")
        docker = workspace / "docker"
        docker.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$RUNNER_TEMP/docker.log"\n'
                          f'if [ "$1" = {command} ]; then exit 23; fi\n')
        docker.chmod(0o755)
        configuration = workspace / f"atlas-ci-{kind}.env"
        configuration.touch(mode=0o600)
        result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", cleanup["run"]], cwd=ROOT,
                                env={**os.environ, "RUNNER_TEMP": str(workspace),
                                     "PATH": str(workspace) + os.pathsep + os.environ["PATH"]},
                                capture_output=True, text=True, timeout=10)
        assert result.returncode == 23
        assert not configuration.exists()
        commands = (workspace / "docker.log").read_text().splitlines()
        if kind == "local-release":
            assert len(commands) == 1 and "down --volumes --remove-orphans" in commands[0]
        else:
            assert commands == ["container inspect atlas-ci-postgres", "rm --force --volumes atlas-ci-postgres"]


def gate_results(gate, policy):
    needs = workflow()["jobs"][gate]["needs"]
    jobs = {}
    for name in needs:
        skipped = (
            gate == "backend" and name != "change-policy" and policy != "full"
            or name in {"frontend", "release-and-deployment-integrity"} and policy == "documentation"
        )
        jobs[name] = {"result": "skipped" if skipped else "success", "outputs": {}}
        if name.startswith("backend-") and not skipped:
            jobs[name]["outputs"]["inventory"] = "a" * 64
    jobs["change-policy"]["outputs"]["policy"] = policy
    return jobs


def run_gate(gate, jobs, *, mode=None, event="pull_request", qualification=False):
    configuration = workflow()
    step = next(step for step in configuration["jobs"][gate]["steps"] if "ATLAS_CI_NEEDS" in step.get("env", {}))
    return subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", step["run"]], cwd=ROOT,
        env={**os.environ, "ATLAS_CI_NEEDS": json.dumps(jobs), "GITHUB_EVENT_NAME": event,
             "ATLAS_CI_MODE": mode or configuration["env"]["ATLAS_CI_MODE"],
             "ATLAS_CI_RELEASE_MODE": "shadow" if qualification else ""},
        capture_output=True, text=True, timeout=10,
    )


@pytest.mark.parametrize("job_name,dependency,problem", [
    ("backend", None, None),
    ("backend", "backend-identity", "failure"),
    ("backend", "backend-database", "cancelled"),
    ("backend", "backend-general", "skipped"),
    ("backend", "root-security", "failure"),
    ("backend", "backend-general", "missing_inventory"),
    ("backend", "backend-general", "different_inventory"),
    ("backend", "backend-general", "invalid_inventory"),
    ("backend", "root-security", "missing_dependency"),
    ("required", None, None),
    ("required", "backend", "failure"),
    ("required", "frontend", "failure"),
    ("required", "release-and-deployment-integrity", "failure"),
    ("required", "frontend", "skipped"),
    ("required", "release-and-deployment-integrity", "cancelled"),
    ("required", "release-and-deployment-integrity", "missing_dependency"),
    ("required", "change-policy", "missing_dependency"),
    ("required", "change-policy", "missing_policy"),
    ("required", "change-policy", "invalid_policy"),
    ("required", "change-policy", "skipped"),
    ("required", "change-policy", "failure"),
    ("required", "change-policy", "cancelled"),
])
def test_required_gate_shell(job_name, dependency, problem):
    jobs = gate_results(job_name, "full")
    if problem == "missing_inventory":
        jobs[dependency]["outputs"].clear()
    elif problem == "different_inventory":
        jobs[dependency]["outputs"]["inventory"] = "b" * 64
    elif problem == "invalid_inventory":
        for name in ("backend-identity", "backend-database", "backend-general"):
            jobs[name]["outputs"]["inventory"] = "bad-digest"
    elif problem == "missing_policy":
        jobs[dependency]["outputs"].clear()
    elif problem == "invalid_policy":
        jobs[dependency]["outputs"]["policy"] = "invalid"
    elif problem == "missing_dependency":
        del jobs[dependency]
    elif problem:
        jobs[dependency]["result"] = problem
    result = run_gate(job_name, jobs)
    assert result.returncode == (1 if problem else 0), result.stderr


DOC = "docs/product/status.md"
OTHER_DOC = "docs/history/README.md"
STYLE = "apps/web/components/onboarding-showcase.module.css"
API = "apps/api/app/main.py"


@pytest.fixture
def git_comparison(tmp_path, monkeypatch):
    repo = tmp_path / "comparison"
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q", "--object-format=sha1", str(repo)], check=True)
    monkeypatch.chdir(repo)
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "CI fixture")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "ci@example.invalid")
        monkeypatch.setenv(f"GIT_{role}_DATE", "2026-01-01T00:00:00Z")

    def git(*args, input=None):
        return subprocess.run(["git", *args], input=input, check=True, capture_output=True).stdout.decode().strip()

    def tree(files):
        directories = {}
        records = []
        for path, (mode, content) in files.items():
            name, slash, trailing = path.partition("/")
            if slash:
                directories.setdefault(name, {})[trailing] = (mode, content)
            else:
                blob = git("hash-object", "-w", "--stdin", input=content.encode())
                records.append(f"{mode} blob {blob}\t{name}\0")
        records.extend(f"040000 tree {tree(children)}\t{name}\0" for name, children in directories.items())
        return git("mktree", "-z", input="".join(records).encode())

    def commit(files, message, *parents):
        arguments = [argument for parent in parents for argument in ("-p", parent)]
        return git("commit-tree", tree(files), "-m", message, *arguments)

    def comparison(updates, *, earlier=None, merge_update=None):
        initial = {DOC: ("100644", "prose"), STYLE: ("100644", "style"), API: ("100644", "api")}

        def apply(files, edits):
            return {
                **{path: item for path, item in files.items() if path not in edits},
                **{path: value if isinstance(value, tuple) else ("100644", value)
                   for path, value in edits.items() if value is not None},
            }

        ancestor = commit(initial, "common ancestor")
        base_delta = {"base-only-infrastructure": "unrelated change on base"}
        base = commit(apply(initial, base_delta), "base advanced", ancestor)
        earlier_files = apply(initial, earlier or {})
        parent = commit(earlier_files, "earlier PR change", ancestor)
        head_files = apply(earlier_files, updates)
        head = commit(head_files, "latest PR change", parent)
        tested = commit(apply(head_files, base_delta | (merge_update or {})), "tested merge", base, head)
        git("update-ref", "HEAD", tested)
        return {"base": {"sha": base}, "head": {"sha": head}}, tested

    return comparison


def run_selection(tmp_path, comparison, *, mode=None, event="pull_request", qualification=False):
    payload = tmp_path / "event.json"
    output = tmp_path / "selection.out"
    if comparison:
        pull_request, tested = comparison
        payload.write_text(json.dumps({"pull_request": pull_request}))
    else:
        tested = ""
    configuration = workflow()
    command = runs(configuration["jobs"]["change-policy"]).replace("infra/ci/change-policy.py",
                                                                   shlex.quote(str(ROOT / "infra/ci/change-policy.py")))
    result = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", command],
        env={**os.environ, "GITHUB_EVENT_NAME": event, "GITHUB_EVENT_PATH": str(payload), "GITHUB_SHA": tested,
             "GITHUB_OUTPUT": str(output), "ATLAS_CI_MODE": mode or configuration["env"]["ATLAS_CI_MODE"],
             "ATLAS_CI_RELEASE_MODE": "shadow" if qualification else ""},
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    policy = re.fullmatch(r"policy=(full|documentation|presentation)\n", output.read_text())
    assert policy
    return policy[1], result.stdout


@pytest.mark.parametrize("updates,expected", [
    ({DOC: "edited prose"}, "documentation"),
    ({OTHER_DOC: "added prose"}, "documentation"),
    ({DOC: None}, "documentation"),
    ({STYLE: "edited styles"}, "presentation"),
    ({DOC: "edited prose", STYLE: "edited styles"}, "presentation"),
    ({DOC: "edited prose", API: "edited code"}, "full"),
    ({STYLE: "edited styles", API: None}, "full"),
    ({DOC: None, OTHER_DOC: "prose"}, "documentation"),
    ({DOC: None, "infra/notes.md": "prose"}, "full"),
    ({API: None, OTHER_DOC: "api"}, "full"),
    ({DOC: ("100755", "prose")}, "full"),
    ({DOC: ("120000", "elsewhere")}, "full"),
    ({}, "full"),
])
def test_classifies_real_git_diffs(git_comparison, tmp_path, updates, expected):
    policy, _ = run_selection(tmp_path, git_comparison(updates), mode="selective")
    assert policy == expected


@pytest.mark.parametrize("path", [
    "apps/api/migrations/versions/new.py", "apps/web/package.json", "apps/web/package-lock.json",
    "SECURITY.md", "apps/web/lib/api.mjs", "apps/web/app/layout.js", "apps/web/app/globals.css",
    "apps/web/components/mfa-security.module.css", "apps/runtime/ansible/requirements.lock",
    "plugins/proxmox/connector.py", "vendor/sdk/requirements.txt", "infra/install/configuration.py",
    ".github/workflows/ci.yml", "infra/ci/change-policy.py", "docs/deployment/installation.md",
    "docs/architecture/integrations/contracts/README.md", "docs/examples/sample.py",
    "docs/fixtures/generated.json", "docs/schemas/manifest.json", "docs/product/new.md",
    "docs/product/status.md\napps/api/app/main.py",
])
def test_unlisted_paths_require_full_ci(git_comparison, tmp_path, path):
    policy, _ = run_selection(tmp_path, git_comparison({path: "change"}), mode="selective")
    assert policy == "full"


@pytest.mark.parametrize("where", ["earlier_commit", "tested_merge"])
def test_earlier_and_merge_only_changes_cannot_be_hidden(git_comparison, tmp_path, where):
    arguments = {"earlier" if where == "earlier_commit" else "merge_update": {API: "changed code"}}
    policy, _ = run_selection(tmp_path, git_comparison({DOC: "edited prose"}, **arguments), mode="selective")
    assert policy == "full"


@pytest.mark.parametrize("problem", ["payload", "missing_sha", "invalid_sha", "wrong_checkout", "shallow"])
def test_unverifiable_comparisons_fall_back(git_comparison, tmp_path, monkeypatch, problem):
    event, tested = git_comparison({DOC: "edited prose"})
    if problem == "missing_sha":
        event["head"]["sha"] = "0" * 40
    elif problem == "invalid_sha":
        event["base"]["sha"] = "HEAD"
    elif problem == "wrong_checkout":
        tested = event["head"]["sha"]
    elif problem == "shallow":
        clone = tmp_path / "shallow"
        subprocess.run(["git", "clone", "-q", "--depth=1", "--no-local", str(Path.cwd()), str(clone)], check=True)
        monkeypatch.chdir(clone)
    policy, log = run_selection(tmp_path, None if problem == "payload" else (event, tested), mode="selective")
    assert policy == "full"
    assert "Falling back to full CI" in log


@pytest.mark.parametrize("failure", [RuntimeError, subprocess.TimeoutExpired])
def test_classifier_failure_runs_full_ci(tmp_path, monkeypatch, failure):
    module = ci_module("change-policy")

    def fail():
        if failure is subprocess.TimeoutExpired:
            raise failure(["git", "diff"], 30)
        raise failure("injected classifier error")

    monkeypatch.setattr(module, "classify_pull_request", fail)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    output = tmp_path / "selection.out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    module.select("selective")
    assert output.read_text() == "policy=full\n"


@pytest.mark.parametrize("event", ["push", "workflow_dispatch", "workflow_call", "merge_group"])
def test_non_pr_events_are_always_full(tmp_path, event):
    policy, _ = run_selection(tmp_path, None, mode="selective", event=event)
    assert policy == "full"
    for gate in ("backend", "required"):
        assert run_gate(gate, gate_results(gate, "full"), mode="selective", event=event).returncode == 0
        for bypass in ("documentation", "presentation"):
            assert run_gate(gate, gate_results(gate, bypass), mode="selective", event=event).returncode == 1


@pytest.mark.parametrize("updates,candidate", [
    ({DOC: "edited prose"}, "documentation"),
    ({STYLE: "edited styles"}, "presentation"),
    ({DOC: "edited prose", STYLE: "edited styles"}, "presentation"),
])
def test_release_qualification_overrides_selective_mode_even_on_pr(git_comparison, tmp_path, updates, candidate):
    policy, log = run_selection(tmp_path, git_comparison(updates), mode="selective", qualification=True)
    assert f"candidate={candidate}" in log
    assert policy == "full"
    for gate in ("backend", "required"):
        assert run_gate(gate, gate_results(gate, "full"), mode="selective", qualification=True).returncode == 0
        assert run_gate(gate, gate_results(gate, candidate), mode="selective", qualification=True).returncode == 1


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
@pytest.mark.parametrize("gate", ["backend", "required"])
def test_release_gates_require_every_job_result(event, gate):
    for dependency in gate_results(gate, "full"):
        for problem in ("failure", "cancelled", "skipped", "missing"):
            jobs = gate_results(gate, "full")
            if problem == "missing":
                del jobs[dependency]
            else:
                jobs[dependency]["result"] = problem
            result = run_gate(gate, jobs, mode="selective", event=event, qualification=True)
            assert result.returncode == 1, (dependency, problem, result.stdout, result.stderr)


@pytest.mark.parametrize("inventory", [None, "", "invalid", "b" * 64])
def test_release_qualification_requires_complete_matching_inventory(inventory):
    jobs = gate_results("backend", "full")
    outputs = jobs["backend-identity"]["outputs"]
    if inventory is None:
        del outputs["inventory"]
    else:
        outputs["inventory"] = inventory
    result = run_gate("backend", jobs, mode="selective", event="push", qualification=True)
    assert result.returncode == 1
    assert "same complete test inventory" in result.stderr


@pytest.mark.parametrize("matching_sha", [True, False])
def test_release_qualification_attests_only_the_exact_checkout(git_comparison, tmp_path, matching_sha):
    event, tested = git_comparison({DOC: "edited prose"})
    step = workflow()["jobs"]["required"]["steps"][-1]
    output = tmp_path / "qualification.out"
    result = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", step["run"]],
        env={**os.environ, "GITHUB_SHA": tested if matching_sha else event["head"]["sha"],
             "GITHUB_OUTPUT": str(output)},
        capture_output=True, text=True, timeout=10,
    )
    if matching_sha:
        assert result.returncode == 0 and output.read_text() == f"sha={tested}\n"
    else:
        assert result.returncode != 0 and not output.exists()


@pytest.mark.parametrize("updates,candidate", [
    ({DOC: "edited prose"}, "documentation"),
    ({STYLE: "edited styles"}, "presentation"),
    ({API: "edited code"}, "full"),
])
@pytest.mark.parametrize("mode", ["shadow", "selective"])
def test_policy_to_aggregate_contract(git_comparison, tmp_path, updates, candidate, mode):
    policy, log = run_selection(tmp_path, git_comparison(updates), mode=mode)
    assert f"candidate={candidate}" in log
    assert policy == (candidate if mode == "selective" else "full")
    for gate in ("backend", "required"):
        result = run_gate(gate, gate_results(gate, policy), mode=mode)
        assert result.returncode == 0, result.stderr
        if mode == "shadow" and candidate != "full":
            assert run_gate(gate, gate_results(gate, candidate), mode=mode).returncode == 1


@pytest.mark.parametrize("gate,policy,job,result", [
    ("backend", "documentation", "root-security", "failure"),
    ("backend", "documentation", "backend-general", "missing"),
    ("backend", "presentation", "backend-identity", "cancelled"),
    ("backend", "presentation", "backend-database", "success"),
    ("required", "documentation", "frontend", "missing"),
    ("required", "documentation", "release-and-deployment-integrity", "cancelled"),
    ("required", "documentation", "backend", "skipped"),
    ("required", "presentation", "frontend", "skipped"),
    ("required", "presentation", "release-and-deployment-integrity", "failure"),
])
def test_selective_gates_require_the_exact_planned_results(gate, policy, job, result):
    jobs = gate_results(gate, policy)
    if result == "missing":
        del jobs[job]
    else:
        jobs[job]["result"] = result
    assert run_gate(gate, jobs, mode="selective").returncode == 1


@pytest.mark.parametrize("problem", [
    None, "missing_report", "missing_case", "missing_teardown", "duplicate", "skip", "failure", "error",
])
def test_backend_rejects_incomplete_or_nonpassing_execution(tmp_path, monkeypatch, problem):
    monkeypatch.syspath_prepend(str(ROOT / "infra/ci"))
    runner = ci_module("run-backend-shard")
    shard = runner.Shard("general")
    case = "tests/test_example.py::test_example"
    phases = [(phase, "passed") for phase in runner.PHASES]
    if problem == "missing_teardown":
        phases.pop()
    elif problem == "duplicate":
        phases.extend(phases[:])
    shard.reports[case] = phases
    report = tmp_path / "junit.xml"
    children = {"skip": "<skipped/>", "failure": "<failure/>", "error": "<error/>"}.get(problem, "")
    case_xml = f"<testcase>{children}</testcase>" if problem != "missing_case" else ""
    if problem != "missing_report":
        report.write_text(f"<testsuites><testsuite>{case_xml}</testsuite></testsuites>")
    if problem:
        with pytest.raises((ValueError, FileNotFoundError)):
            shard.verify_execution([case], report)
    else:
        shard.verify_execution([case], report)


def test_release_integrity_reuses_h4_and_builds_without_publication():
    job = workflow()["jobs"]["release-and-deployment-integrity"]
    release = workflow("release")["jobs"]
    shared = "bash ../../infra/ci/release-critical.sh"
    assert release["qualification"]["uses"] == "./.github/workflows/ci.yml"
    assert shared in runs(job)
    selector = (ROOT / "infra/ci/release-critical.sh").read_text()
    for path in re.findall(r"(?:tests|\.\./\.\./plugins)/[^\s\\]+", selector):
        assert (ROOT / "apps/api" / path).exists(), path
    for name in ("test_integration_runtime.py", "test_runtime_packaging.py", "test_connector_packages.py", "test_integration_catalogue_api.py"):
        assert f"tests/{name}" in selector
    assert "test_i1_migration_postgres.py" not in selector and "test_connector_lifecycle_postgres.py" not in selector
    shell = runs(job)
    for command in ("release.py metadata", "build --dry-run", "verify --require-committed",
                    "sha256sum -c SHA256SUMS", "compose.py --help", "native.py --help",
                    "upgrade.py", "protected_configuration", "config --quiet", "build gateway api web worker postgres redis runtime runtime-init connector-bootstrap",
                    "docker-compose.dev.yml", "git diff --check", "actionlint@v1.7.12"):
        assert command in shell
    assert "--worktree" not in shell
    assert all(" up " not in step.get("run", "") for step in job["steps"])
    for configured_job in (job, release["build"]):
        assert "build gateway api web worker postgres redis runtime runtime-init connector-bootstrap" in runs(configured_job)
    assert "python -m pytest docs/architecture/integrations/contracts/tests" in shell


def test_discovery_runtime_installs_only_canonical_sdk_and_exact_lock():
    job = ordinary_job()
    step = next(step for step in job["steps"]
                if step.get("name") == "Install isolated pinned Ansible runtime for discovery acceptance")
    commands = step["run"].splitlines()
    runtime_python = '"$RUNNER_TEMP/atlas-ci-runtime/bin/python"'
    assert commands[0] == 'python -I -m venv --clear "$RUNNER_TEMP/atlas-ci-runtime"'
    installs = [command for command in commands if "pip install" in command]
    assert installs == [
        f"{runtime_python} -I -m pip install --no-index --no-deps --require-hashes --find-links vendor/sdk -r vendor/sdk/requirements.txt",
        f"{runtime_python} -I -m pip install --no-deps -r apps/runtime/ansible/requirements.lock",
    ]
    assert f"{runtime_python} -I -m pip check" in commands
    assert 'echo "ATLAS_TEST_RUNTIME_PYTHON=$RUNNER_TEMP/atlas-ci-runtime/bin/python" >> "$GITHUB_ENV"' in commands
    live_test = (ROOT / "apps/api/tests/test_i3_live_runtime.py").read_text()
    assert 'monkeypatch.setattr(jobs.sys, "executable", os.environ["ATLAS_TEST_RUNTIME_PYTHON"])' in live_test


def test_discovery_runtime_rejects_inherited_plugin_metadata_and_stale_packages(tmp_path):
    job = ordinary_job()
    step = next(step for step in job["steps"]
                if step.get("name") == "Install isolated pinned Ansible runtime for discovery acceptance")
    commands = step["run"].splitlines()
    environment = {
        **os.environ,
        "RUNNER_TEMP": str(tmp_path),
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""),
        "PYTHONPATH": job["env"]["PYTHONPATH"].replace("${{ github.workspace }}", str(ROOT)),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_NO_CACHE_DIR": "1",
    }

    def run(command):
        return subprocess.run(["bash", "-c", command], cwd=ROOT, env=environment,
                              capture_output=True, text=True, timeout=30)

    created = run(commands[0])
    assert created.returncode == 0, created.stdout + created.stderr
    check_command = next(command for command in commands if command.endswith(" -m pip check"))
    check_args = [argument.replace("$RUNNER_TEMP", str(tmp_path)) for argument in shlex.split(check_command)]
    isolated_python = check_args[:check_args.index("-m")]
    inspect = subprocess.run(isolated_python + ["-c", (
        "import json, site, sys, sysconfig; "
        "print(json.dumps({'prefix': sys.prefix, 'base_prefix': sys.base_prefix, "
        "'user_site': site.ENABLE_USER_SITE, 'path': sys.path, "
        "'purelib': sysconfig.get_path('purelib')}))"
    )], cwd=ROOT, env=environment, capture_output=True, text=True, check=True, timeout=30)
    state = json.loads(inspect.stdout)
    assert state["prefix"] != state["base_prefix"] and state["user_site"] is False
    assert not set(environment["PYTHONPATH"].split(os.pathsep)) & set(state["path"])
    assert "include-system-site-packages = false" in (tmp_path / "atlas-ci-runtime/pyvenv.cfg").read_text()

    # A reused directory must not retain packages outside the approved lock.
    stale = Path(state["purelib"]) / "atlas_ci_stale_runtime-0.1.dist-info"
    stale.mkdir()
    (stale / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: atlas-ci-stale-runtime\nVersion: 0.1\n"
        "Requires-Dist: atlas-ci-missing-dependency\n")
    assert run(check_command).returncode == 1
    recreated = run(commands[0])
    assert recreated.returncode == 0, recreated.stdout + recreated.stderr
    assert not stale.exists()

    # Reproduce the observed CI failure in the same fresh venv without -I.
    contaminated = run('"$RUNNER_TEMP/atlas-ci-runtime/bin/python" -m pip check')
    assert contaminated.returncode == 1
    assert "atlas-proxmox 0.1.0 requires httpx, which is not installed." in contaminated.stdout
    clean = run(check_command)
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert "No broken requirements found." in clean.stdout


def test_frontend_uses_node22_lockfile_tests_and_build():
    ci = workflow()
    assert ci["env"]["NEXT_TELEMETRY_DISABLED"] == "1"
    job = ci["jobs"]["frontend"]
    assert job["defaults"]["run"]["working-directory"] == "apps/web"
    setup = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/setup-node@"))
    assert re.fullmatch(r"22\.\d+\.\d+", setup["with"]["node-version"])
    assert setup["with"]["cache"] == "npm"
    assert setup["with"]["cache-dependency-path"] == "apps/web/package-lock.json"
    commands = [step["run"] for step in job["steps"] if "run" in step]
    assert commands == ["npm ci", "npm test", "npm run build"]
