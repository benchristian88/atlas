import copy
import importlib.util
import io
import os
import json
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tarfile

import pytest
import yaml

from app import release as policy

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("atlas_packager", ROOT / "infra/release/release.py")
packager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packager)


@pytest.fixture(scope="module")
def packages(tmp_path_factory):
    output = tmp_path_factory.mktemp("h4-release")
    release = packager.build(output, dry_run=True, worktree=True)
    return output, release


def test_metadata_rejects_duplicate_fields(tmp_path):
    path = tmp_path / "release.json"
    path.write_text('{"version":"0.1.0","version":"0.2.0","release_channel":"beta"}')
    with pytest.raises(ValueError, match="Duplicate"): policy.load_metadata(path)


def test_artifact_identity_wins_over_preserved_old_environment(monkeypatch):
    identity = {"version": "0.2.0", "release_channel": "beta", "build_id": "a" * 40, "install_method": "systemd"}
    monkeypatch.setattr(policy, "load_metadata", lambda: identity)
    monkeypatch.setenv("ATLAS_BUILD_ID", "old-build")
    monkeypatch.setenv("ATLAS_INSTALL_METHOD", "development")
    assert policy.build_metadata() == identity


def test_dry_run_and_byte_reproducibility(packages, tmp_path):
    output, release = packages
    other = tmp_path / "repeat"
    packager.build(other, dry_run=True, worktree=True)
    assert {path.name: path.read_bytes() for path in output.iterdir()} == {path.name: path.read_bytes() for path in other.iterdir()}
    assert release["version"] == policy.load_metadata()["version"]
    assert release["source_state"] == "working_tree"
    assert release["current_schema"] == "20261125_0035"
    assert packager.verify(output) == release
    with pytest.raises(ValueError, match="cannot be published"): packager.verify(output, require_committed=True)
    with pytest.raises(ValueError, match="exactly match"): packager.verify(output, tag="v99.0.0")
    with pytest.raises(ValueError, match="requires --dry-run"): packager.build(tmp_path / "unsafe", worktree=True)


def test_package_contents_identity_modes_and_installer_paths(packages, tmp_path):
    output, release = packages
    for artifact in release["artifacts"]:
        path = output / artifact["filename"]
        method = artifact["install_method"]
        assert packager.sha256(path) == artifact["sha256"]
        assert path.stat().st_size == artifact["size"]
        with tarfile.open(path) as archive:
            members = archive.getmembers()
            assert all(member.isfile() and member.uid == member.gid == 0 for member in members)
            assert all(packager.safe_path(member.name) and member.mode in {0o644, 0o755} for member in members)
            assert not any(any(part in packager.FORBIDDEN_PARTS for part in Path(member.name).parts) for member in members)
            archive.extractall(tmp_path / method, filter="data")
        tree = tmp_path / method / artifact["filename"].removesuffix(".tar.gz")
        for name in ("LICENSE", "COMMERCIAL-LICENSING.md", "SECURITY.md", "SUPPORT.md", "THIRD-PARTY-NOTICES.md",
                     "docs/deployment/installation.md", "docs/deployment/mfa.md",
                     "docs/deployment/backup-restore.md", "docs/deployment/releases.md", "docs/deployment/upgrades.md",
                     "docs/releases/0.9.0-beta.md"):
            assert (tree / name).is_file(), name
        assert "../releases/0.9.0-beta.md" in (tree / "docs/deployment/installation.md").read_text()
        assert (tree / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
        fixture = "apps/api/app/onboarding_data/homelab-v1.json"
        assert (tree / fixture).read_bytes() == (ROOT / fixture).read_bytes()
        bootstrap = Path("apps/api/app/integration_bootstrap")
        for source in (ROOT / bootstrap).rglob("*"):
            if source.is_file():
                assert (tree / source.relative_to(ROOT)).read_bytes() == source.read_bytes()
        for name in ("selfhst.json", "LICENSE.selfhst"):
            path = Path("apps/api/app/icon_data") / name
            assert (tree / path).read_bytes() == (ROOT / path).read_bytes()
        subprocess.run([sys.executable, "-c", """
from unittest.mock import patch
from app.services.homelab_catalogue import load_catalogue
from app.services.icon_provider import load_index
from app.services.connector_catalogue import catalogue
with patch("socket.getaddrinfo", side_effect=AssertionError("offline fixture attempted network access")):
    assert len(load_catalogue().associations) == 42
    assert load_index().match("homeassistant").id == "home-assistant"
    package = catalogue.get("proxmox")
    assert package.version == "0.2.2" and package.manifest["capabilities"]["discover"] == "read_only"
    assert catalogue.verifier().verify(package.archive_path.read_bytes(), package).bundle_digest == package.bundle_digest
"""], cwd=tree / "apps/api", check=True, capture_output=True)
        for name in ("apps/api/app/services/catalogue_source.py", "apps/api/app/services/trusted_catalogue.py",
                     "apps/api/migrations/versions/20261021_0031_official_catalogue.py",
                     "apps/api/scripts/accept_official_catalogue.py", "docs/deployment/official-catalogue.md"):
            assert (tree / name).is_file(), name
        assert not (tree / "docs/history").exists()
        assert not (tree / "docs/product").exists()
        metadata = policy.load_metadata(tree / "apps/api/app/release.json")
        assert metadata["build_id"] == release["commit_sha"]
        assert metadata["install_method"] == method
        help_result = subprocess.run([sys.executable, str(tree / "infra/install/upgrade.py"), "--help"], check=True, capture_output=True, text=True)
        assert "H3" not in help_result.stdout
        assert "encrypted Atlas backup" in help_result.stdout
        if method == "docker_compose":
            subprocess.run([sys.executable, str(tree / "infra/install/compose.py"), "--help"], check=True, capture_output=True)
            compose = yaml.safe_load((tree / "infra/docker/docker-compose.yml").read_text())
            for service in compose["services"].values():
                if "build" in service:
                    context = (tree / "infra/docker" / service["build"]["context"]).resolve()
                    assert context.is_dir() and (context / service["build"].get("dockerfile", "Dockerfile")).is_file()
            config = tmp_path / "existing.env"
            # Random, ephemeral configuration; no committed fixture credentials.
            config.write_text("ATLAS_INSTALL_METHOD=docker_compose\n" + "".join(f"{key}={secrets.token_hex(32)}\n" for key in ("POSTGRES_PASSWORD", "AUTH_SECRET_KEY", "ATLAS_DATA_ENCRYPTION_KEY")))
            config.chmod(0o600)
            before = config.read_bytes()
            docker = tmp_path / "docker"
            docker.write_text(f"#!{sys.executable}\n" + """
import json
import sys

args = sys.argv[1:]
if args[-4:] == ["config", "--format", "json", "api"]:
    print(json.dumps({"name": "atlas", "services": {"api": {"environment": {"ATLAS_ONBOARDING_PREVIEW": "true"}}}}))
elif args[-3:] == ["config", "--format", "json"]:
    print(json.dumps({
        "services": {
            "api": {"environment": {}},
            "postgres": {"volumes": [{"type": "volume", "source": "postgres_data", "target": "/var/lib/postgresql/data"}]},
        },
        "volumes": {"postgres_data": {"name": "atlas_postgres_data"}},
    }))
elif args[-4:] == ["ps", "--all", "--quiet", "api"]:
    print("a" * 64)
elif args[-3:] == ["ps", "--quiet", "postgres"]:
    print("b" * 64)
elif args[:2] == ["container", "inspect"] and args[-1] == "b" * 64:
    print(json.dumps([{"Destination": "/var/lib/postgresql/data", "Type": "volume",
                      "Name": "atlas_postgres_data", "RW": True}]), "null", sep=chr(10))
elif args[:2] == ["container", "inspect"]:
    print("running", "atlas", "api", "False", sep=chr(10))
elif args[0] == "exec" and args[-1] == "ATLAS_ONBOARDING_PREVIEW":
    print("null")
elif args[:2] == ["exec", "-i"]:
    assert isinstance(json.load(sys.stdin), dict)
    print("17", "17", sep=chr(10))
elif args[:2] == ["exec", "b" * 64]:
    print("/var/lib/postgresql/data", "17", sep=chr(10))
else:
    sys.exit("Unexpected Docker operation during validation")
""")
            docker.chmod(0o700)
            subprocess.run([sys.executable, str(tree / "infra/install/upgrade.py"), "--method", method,
                            "--env-file", str(config), "--validate-only"], check=True, capture_output=True,
                           env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"})
            assert config.read_bytes() == before
        else:
            subprocess.run([sys.executable, str(tree / "infra/install/native.py"), "--help"], check=True, capture_output=True)
            for service in ("api", "web", "worker", "runtime"):
                assert (tree / f"infra/systemd/atlas-{service}.service").is_file()
            assert "StateDirectory=atlas" in (tree / "infra/systemd/atlas-api.service").read_text()
            assert (tree / "infra/nginx/native.conf").is_file()
            assert (tree / "infra/install/native_ingress.py").is_file()
        # Package docs must resolve locally or link the omitted source document
        # to the official repository at the exact build commit.
        import re
        from urllib.parse import urlsplit
        for document in (tree / "docs").rglob("*.md"):
            for target in re.findall(r"\]\(([^\s)]+)\)", document.read_text()):
                parsed = urlsplit(target)
                if not parsed.scheme and parsed.path:
                    assert (document.parent / parsed.path).exists(), (document, target)


def rewrite_checksums(output):
    names = sorted(path.name for path in output.iterdir() if path.name != "SHA256SUMS")
    (output / "SHA256SUMS").write_text("".join(f"{packager.sha256(output / name)}  {name}\n" for name in names))


@pytest.mark.parametrize("attack", ["traversal", "absolute", "symlink", "hardlink", "duplicate", "env", "database", "git", "mode", "missing-installer", "missing-web-import", "missing-native-ingress", "credential", "wrong-build"])
def test_archive_validation_rejects_attacks_even_with_recomputed_checksums(packages, tmp_path, attack):
    output, original = packages
    target = tmp_path / "release"
    shutil.copytree(output, target)
    artifact_index = 1 if attack == "missing-native-ingress" else 0
    artifact = copy.deepcopy(original["artifacts"][artifact_index])
    path = target / artifact["filename"]
    prefix = artifact["filename"].removesuffix(".tar.gz")
    with tarfile.open(path) as archive:
        members = [(member, archive.extractfile(member).read()) for member in archive]
    name = {"traversal": f"{prefix}/../escape", "absolute": "/escape", "env": f"{prefix}/.env",
            "database": f"{prefix}/local.db", "git": f"{prefix}/.git/config"}.get(attack, f"{prefix}/apps/api/app/unsafe.py")
    if attack == "missing-installer":
        members = [(member, data) for member, data in members if not member.name.endswith("/infra/install/compose.py")]
    elif attack == "missing-web-import":
        members = [(member, data) for member, data in members if not member.name.endswith("/components/updates.js")]
    elif attack == "missing-native-ingress":
        members = [(member, data) for member, data in members if not member.name.endswith("/infra/nginx/native.conf")]
    elif attack == "duplicate":
        members.append(members[0])
    elif attack == "wrong-build":
        for index, (member, data) in enumerate(members):
            if member.name.endswith("/apps/api/app/release.json"):
                metadata = json.loads(data); metadata["build_id"] = "b" * 40
                data = packager.json_bytes(metadata);member.size = len(data);members[index] = member, data
    else:
        member = tarfile.TarInfo(name); data = b"harmless"
        member.mode = 0o777 if attack == "mode" else 0o644
        if attack in {"symlink", "hardlink"}:
            member.type = tarfile.SYMTYPE if attack == "symlink" else tarfile.LNKTYPE
            member.linkname = "../../escape"; data = b""
        if attack == "credential": data = b"ATLAS_DATA_ENCRYPTION_KEY=" + secrets.token_hex(32).encode()
        member.size = len(data); members.append((member, data))
    with tarfile.open(path, "w:gz") as archive:
        for member, data in members: archive.addfile(member, io.BytesIO(data))
    manifest_path = target / f"atlas-release-{original['version']}.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["artifacts"][artifact_index].update(sha256=packager.sha256(path), size=path.stat().st_size)
    manifest_path.write_bytes(packager.json_bytes(manifest)); rewrite_checksums(target)
    with pytest.raises(ValueError): packager.verify(target)


def test_checksums_cover_manifest_and_reject_tampering(packages, tmp_path):
    output, release = packages
    target = tmp_path / "release"; shutil.copytree(output, target)
    manifest = target / f"atlas-release-{release['version']}.json"
    manifest.write_bytes(manifest.read_bytes() + b" ")
    with pytest.raises(ValueError, match="checksum"): packager.verify(target)


def documented_checksum_commands():
    guide = (ROOT / "docs/deployment/releases.md").read_text()
    blocks = re.findall(r"```bash\n(.*?)\n```", guide, re.DOTALL)
    selection = next(block for block in blocks if block.startswith("awk -v package="))
    checks = [block for block in blocks if re.match(r"(?:sha256sum|shasum) ", block)]
    assert checks == ["sha256sum -c SHA256SUMS.selected", "shasum -a 256 -c SHA256SUMS.selected"]
    return selection, checks


def selected_release_download(packages, tmp_path, method):
    output, release = packages
    label = packager.METHODS[method]
    archive = f"atlas-{label}-{release['version']}.tar.gz"
    manifest = f"atlas-release-{release['version']}.json"
    for name in (archive, manifest, "SHA256SUMS"):
        shutil.copyfile(output / name, tmp_path / name)
    environment = {**os.environ, "ATLAS_VERSION": release["version"], "ATLAS_PACKAGE": label}
    return archive, manifest, environment


@pytest.mark.parametrize("method", ["docker_compose", "systemd"])
def test_documented_checksums_verify_selected_package_and_manifest_only(packages, tmp_path, method):
    archive, manifest, environment = selected_release_download(packages, tmp_path, method)
    selection, checks = documented_checksum_commands()
    subprocess.run(["bash", "-e", "-c", selection], cwd=tmp_path, env=environment, check=True)
    lines = (tmp_path / "SHA256SUMS.selected").read_text().splitlines()
    assert {line.split("  ")[1] for line in lines} == {archive, manifest}
    for command in checks:
        result = subprocess.run(["bash", "-e", "-c", command], cwd=tmp_path, check=True, capture_output=True, text=True)
        assert f"{archive}: OK" in result.stdout and f"{manifest}: OK" in result.stdout
    assert len(list(tmp_path.glob("*.tar.gz"))) == 1
    installation = (ROOT / "docs/deployment/installation.md").read_text()
    assert installation.count("package, release manifest and `SHA256SUMS`") == 2
    assert "docs/deployment/releases.md#assets-and-validation" in (ROOT / "README.md").read_text()


@pytest.mark.parametrize("method", ["docker_compose", "systemd"])
@pytest.mark.parametrize("defect", ["missing-entry", "duplicate-entry", "missing-package", "missing-manifest", "tampered-package", "tampered-manifest"])
def test_documented_selected_checksums_reject_missing_duplicate_or_tampered_files(packages, tmp_path, method, defect):
    archive, manifest, environment = selected_release_download(packages, tmp_path, method)
    selection, checks = documented_checksum_commands()
    sums = tmp_path / "SHA256SUMS"
    if defect in {"missing-entry", "duplicate-entry"}:
        lines = sums.read_text().splitlines(keepends=True)
        entry = next(line for line in lines if line.endswith(f"  {manifest}\n"))
        sums.write_text("".join(line for line in lines if line != entry) if defect == "missing-entry" else "".join(lines) + entry)
        result = subprocess.run(["bash", "-e", "-c", selection], cwd=tmp_path, env=environment)
        assert result.returncode != 0
        return
    if defect in {"missing-package", "missing-manifest"}:
        (tmp_path / (manifest if defect == "missing-manifest" else archive)).unlink()
    else:
        path = tmp_path / (manifest if defect == "tampered-manifest" else archive)
        path.write_bytes(path.read_bytes() + b"tampered")
    subprocess.run(["bash", "-e", "-c", selection], cwd=tmp_path, env=environment, check=True)
    for command in checks:
        result = subprocess.run(["bash", "-e", "-c", command], cwd=tmp_path, capture_output=True)
        assert result.returncode != 0


def test_workflow_syntax_permissions_publication_guards_and_pins():
    # BaseLoader avoids YAML 1.1 treating the GitHub key 'on' as a boolean.
    workflow = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"push", "workflow_dispatch"}
    assert workflow["on"]["push"] == {"tags": ["v*"]}
    assert workflow["permissions"] == {}
    assert set(workflow["jobs"]) == {"qualification", "build", "publish"}
    qualification, build, publish = (workflow["jobs"][name] for name in ("qualification", "build", "publish"))
    assert qualification["uses"] == "./.github/workflows/ci.yml"
    assert qualification["with"] == {"release-qualification": "true"}
    assert qualification["permissions"] == {"contents": "read"}
    assert build["permissions"] == {"contents": "read"}
    assert publish["permissions"] == {"contents": "write"}
    for job in (qualification, build, publish):
        assert not {"continue-on-error", "secrets"} & job.keys()
    for job in (build, publish):
        for step in job["steps"]:
            assert "continue-on-error" not in step
            if "uses" in step:
                import re
                assert re.fullmatch(r"actions/[a-z-]+@[a-f0-9]{40}", step["uses"])
                if step["uses"].startswith("actions/checkout"):
                    assert step["with"]["persist-credentials"] == "false"
                    assert step["with"]["ref"] == "${{ github.sha }}"
            if "run" in step:
                assert "${{" not in step["run"]
    assert all("GH_TOKEN" not in step.get("env", {}) for step in build["steps"])
    assert all("pip install -e" not in step.get("run", "") and "requirements-dev.txt" not in step.get("run", "") for step in build["steps"])
    assert "GH_TOKEN" in publish["steps"][-1]["env"]
    assert "verify --require-committed" in publish["steps"][-2]["run"]
    build_runs = "\n".join(step.get("run", "") for step in build["steps"])
    assert "metadata --tag" in build_runs and "sha256sum -c SHA256SUMS" in build_runs
    assert 'git rev-parse --verify "refs/tags/$RELEASE_TAG^{commit}"' in build_runs
    assert "merge-base --is-ancestor HEAD origin/dev" in build_runs
    for job in (build, publish):
        assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in "\n".join(step.get("run", "") for step in job["steps"])
    source = (ROOT / "infra/release/publish.py").read_text()
    assert "--verify-tag" in source and "--draft" in source and "--prerelease" in source
    assert "shell=True" not in source and "eval(" not in source


def test_release_upload_and_publication_require_successful_exact_sha_qualification():
    workflow = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
    build, publish = workflow["jobs"]["build"], workflow["jobs"]["publish"]
    assert build["needs"] == "qualification"
    # Assert the full predicates. In particular no default-success check can
    # mistake a skipped job for a successful qualification.
    assert " ".join(build["if"].split()) == (
        "${{ !cancelled() && needs.qualification.result == 'success' && "
        "needs.qualification.outputs.qualified-sha == github.sha }}"
    )
    assert publish["needs"] == ["qualification", "build"]
    assert " ".join(publish["if"].split()) == (
        "${{ !cancelled() && github.event_name == 'push' && github.ref_type == 'tag' && "
        "github.repository == 'benchristian88/atlas' && needs.qualification.result == 'success' && "
        "needs.qualification.outputs.qualified-sha == github.sha && needs.build.result == 'success' && "
        "needs.build.outputs.artifact-id != '' }}"
    )
    upload = build["steps"][-1]
    assert upload["uses"] == "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"
    assert upload["id"] == "upload" and "if" not in upload
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["name"] == "atlas-release-assets-${{ github.run_attempt }}"
    assert build["outputs"] == {"artifact-id": "${{ steps.upload.outputs.artifact-id }}"}
    download = publish["steps"][1]
    assert download["uses"] == "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333"
    assert download["with"] == {"artifact-ids": "${{ needs.build.outputs.artifact-id }}", "path": "dist/release"}


def test_beta_publisher_uses_reviewed_notes_and_exact_assets(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "infra/release"))
    import publish

    output = tmp_path / "release"
    commit = "a" * 40
    archives = ["atlas-docker-compose-0.9.0.tar.gz", "atlas-systemd-0.9.0.tar.gz"]
    release = {"version": "0.9.0", "release_channel": "beta", "commit_sha": commit,
               "artifacts": [{"filename": name} for name in archives]}
    monkeypatch.setattr(sys, "argv", ["publish.py", "--tag", "v0.9.0", "--output", str(output)])

    def verify(path, *, tag, require_committed):
        assert (path, tag, require_committed) == (output, "v0.9.0", True)
        return release

    def git(*args):
        if args[0] == "show":
            assert args[1] == f"{commit}:docs/releases/0.9.0-beta.md"
            return (ROOT / "docs/releases/0.9.0-beta.md").read_bytes()
        assert args in (("rev-parse", "HEAD"), ("rev-parse", "--verify", "refs/tags/v0.9.0^{commit}"))
        return commit.encode()

    commands = []
    monkeypatch.setattr(publish, "verify", verify)
    monkeypatch.setattr(publish, "git", git)
    monkeypatch.setattr(publish.subprocess, "run", lambda command, **kwargs: commands.append(command))
    publish.main()

    ancestry, create, edit = commands
    assert ancestry == ["git", "merge-base", "--is-ancestor", commit, "origin/dev"]
    assets = [str(output / name) for name in [*archives, "atlas-release-0.9.0.json", "SHA256SUMS"]]
    assert create[:8] == ["gh", "release", "create", "v0.9.0", *assets]
    assert {"--verify-tag", "--draft", "--prerelease", "--latest=false"} <= set(create)
    assert "--generate-notes" not in create
    notes = create[create.index("--notes") + 1]
    assert f"https://github.com/benchristian88/atlas/blob/{commit}/docs/deployment/releases.md#assets-and-validation" in notes
    assert edit == ["gh", "release", "edit", "v0.9.0", "--repo", "benchristian88/atlas", "--draft=false"]


def test_manual_release_metadata_step_uses_exact_checkout_without_a_release_tag():
    workflow = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
    step = next(step for step in workflow["jobs"]["build"]["steps"] if step.get("name", "").startswith("Validate metadata"))
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    env = {**os.environ, "EVENT_NAME": "workflow_dispatch", "RELEASE_TAG": "operator-dry-run",
           "GITHUB_SHA": commit, "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]}
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step["run"]], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    env["GITHUB_SHA"] = "0" * 40
    result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step["run"]], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode != 0


@pytest.mark.parametrize("missing", ["apps/api/scripts/backup.py", "infra/nginx/native.conf", "infra/install/native_ingress.py"])
def test_build_rejects_malformed_metadata_and_missing_runtime_input(monkeypatch, tmp_path, missing):
    commit, epoch, source = packager.snapshot(ROOT, worktree=True)
    source["apps/api/app/release.json"] = (b'{"version":"bad", "release_channel":"beta"}', 0o644)
    monkeypatch.setattr(packager, "snapshot", lambda *args: (commit, epoch, source))
    with pytest.raises(ValueError, match="SemVer"):
        packager.build(tmp_path / "bad-version", dry_run=True, worktree=True)
    source["apps/api/app/release.json"] = (b'{"version":"0.1.0", "version":"0.2.0", "release_channel":"beta"}', 0o644)
    with pytest.raises(ValueError, match="Duplicate"):
        packager.build(tmp_path / "duplicate", dry_run=True, worktree=True)
    source["apps/api/app/release.json"] = ((ROOT / "apps/api/app/release.json").read_bytes(), 0o644)
    del source[missing]
    with pytest.raises(ValueError, match="missing"):
        packager.build(tmp_path / "missing-input", dry_run=True, worktree=True)


def installer_module(name):
    sys.path.insert(0, str(ROOT / "infra/install"))
    spec = importlib.util.spec_from_file_location(name, ROOT / f"infra/install/{name}.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def test_docker_upgrade_stops_writers_after_build_and_preserves_configuration(monkeypatch, tmp_path):
    module = installer_module("upgrade")
    calls = []
    monkeypatch.setenv(module.ONBOARDING_OVERRIDE, "false")
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "atlas-existing")
    monkeypatch.setenv("COMPOSE_REMOVE_ORPHANS", "1")
    def run(arguments, *, env):
        assert env["COMPOSE_REMOVE_ORPHANS"] == "0"
        assert module.ONBOARDING_OVERRIDE not in env
        assert env["COMPOSE_PROJECT_NAME"] == "atlas-existing"
        calls.append(arguments[6:])
    def preflight(compose, env, shell_override):
        assert shell_override == "false"
        calls.append(["preflight"])
        return "atlas-existing", "false", "a" * 64, "false"
    monkeypatch.setattr(module, "run", run)
    monkeypatch.setattr(module, "docker_upgrade_preflight", preflight)
    monkeypatch.setattr(module, "running_api_configuration", lambda *_: ("b" * 64, "false"))
    monkeypatch.setattr(module, "add_runtime_configuration", lambda *_: None)
    from configuration import generate_configuration
    environment = tmp_path / "existing.env"
    generate_configuration(environment, "docker_compose", ingress={})
    with environment.open("a") as stream:
        stream.write("REDIS_URL=obsolete-invalid-url\n")
    before = environment.read_bytes()
    module.docker_upgrade(environment)
    assert calls[:4] == [
        ["preflight"],
        ["build", "gateway", "api", "web", "worker", "postgres", "runtime", "runtime-init", "connector-bootstrap"],
        ["preflight"],
        ["stop", "gateway", "web", "worker", "api"],
    ]
    assert calls[4][0] == "up"
    assert not any({"down", "-v", "--remove-orphans", "redis"}.intersection(call) for call in calls)
    assert environment.read_bytes() == before


@pytest.mark.parametrize(("current", "candidate", "accepted"), [
    (None, "true", True), (None, "false", True),
    ("false", "false", True), ("false", "true", False),
    ("", "", True), ("", "true", False),
    ("TrUe", "TrUe", True), ("TrUe", "true", False),
    (" true ", " true ", True), (" true ", "true", False),
    ("invalid", "", False), ("true", "false", False),
])
def test_onboarding_upgrade_compares_exact_effective_override(monkeypatch, current, candidate, accepted):
    module = installer_module("upgrade")
    monkeypatch.setattr(module, "candidate_api_configuration", lambda *_: ("atlas", candidate))
    monkeypatch.setattr(module, "running_api_configuration", lambda *_: ("a" * 64, current))
    monkeypatch.setattr(module, "docker_postgres_preflight", lambda *_: None)
    if accepted:
        assert module.docker_upgrade_preflight([], {}) == ("atlas", candidate, "a" * 64, current, None)
    else:
        with pytest.raises(ValueError, match="blocked before cutover.*exact running value"):
            module.docker_upgrade_preflight([], {})


def test_onboarding_upgrade_refuses_conflicting_upgrade_shell_override(monkeypatch):
    module = installer_module("upgrade")
    monkeypatch.setattr(module, "candidate_api_configuration", lambda *_: ("atlas", "true"))
    monkeypatch.setattr(module, "running_api_configuration", lambda *_: ("a" * 64, None))
    monkeypatch.setattr(module, "docker_postgres_preflight", lambda *_: None)
    with pytest.raises(ValueError, match="blocked before cutover.*upgrade shell.*Unset it"):
        module.docker_upgrade_preflight([], {}, "false")
    assert module.docker_upgrade_preflight([], {}, "true") == ("atlas", "true", "a" * 64, None, None)


@pytest.mark.parametrize(("volume", "versions", "error"), [
    ("17\n", "17\n17\n", None),
    ("16\n", "16\n16\n", "data directory.*found 16"),
    ("18\n", "18\n18\n", "data directory.*found 18"),
    ("17\n", "17\n16\n", "candidate target 16"),
    ("17\n", "16\n17\n", "running API target 16"),
    ("17\n", "private diagnostic", "could not verify PostgreSQL"),
])
def test_compose_version_preflight_checks_volume_and_effective_api_targets(monkeypatch, volume, versions, error):
    module, calls = compose_postgres_preflight_fixture(monkeypatch, volume, versions)
    if error:
        with pytest.raises(ValueError, match=error) as result:
            module.docker_postgres_preflight(["docker", "compose"], {}, "a" * 64)
        assert "private diagnostic" not in str(result.value)
    else:
        module.docker_postgres_preflight(["docker", "compose"], {}, "a" * 64)
    assert len(calls) == (5 if volume == "17\n" else 4)


def compose_postgres_preflight_fixture(monkeypatch, volume, versions, *, candidate=None, running=None,
                                       mounted="existing_database"):
    module = installer_module("upgrade")
    calls = []
    data = module.POSTGRES_DATA

    def inspect(args, env, **kwargs):
        calls.append(args)
        if args[:3] == ["docker", "exec", "-i"]:
            assert "database-credential" not in str(args)
            assert json.loads(kwargs["input"])["POSTGRES_PASSWORD"] == "database-credential"
            return versions
        if "config" in args:
            return json.dumps({
                "services": {
                    "api": {"environment": {"POSTGRES_PASSWORD": "database-credential"}},
                    "postgres": {
                        "environment": {"PGDATA": candidate or data},
                        "volumes": [{"type": "volume", "source": "postgres_data", "target": data}],
                    },
                },
                "volumes": {"postgres_data": {"name": "existing_database"}},
            })
        if "ps" in args:
            return "b" * 64
        if "inspect" in args:
            return json.dumps([{"Destination": data, "Type": "volume", "Name": mounted, "RW": True}]) + "\nnull\n"
        assert 'readlink -f "$PGDATA"' in args[-1]
        return f"{running or data}\n{volume}"

    monkeypatch.setattr(module, "compose_output", inspect)
    return module, calls


@pytest.mark.parametrize(("candidate", "running", "mounted", "error"), [
    ("/var/lib/postgresql/data/original", "/var/lib/postgresql/data/original", "existing_database", None),
    ("/var/lib/postgresql/data/different", None, "existing_database", "candidate PGDATA differs"),
    (None, "/var/lib/postgresql/data/original", "existing_database", "candidate PGDATA differs"),
    (None, None, "other_database", "match its volume to the candidate"),
    ("/tmp/different", None, "existing_database", "could not verify the running Compose PostgreSQL"),
])
def test_compose_upgrade_checks_candidate_storage_before_cutover(monkeypatch, tmp_path, candidate, running, mounted, error):
    module, calls = compose_postgres_preflight_fixture(monkeypatch, "17\n", "17\n17\n", candidate=candidate,
                                                       running=running, mounted=mounted)
    monkeypatch.setattr(module, "candidate_api_configuration", lambda *_: ("atlas", "true"))
    monkeypatch.setattr(module, "running_api_configuration", lambda *_: ("a" * 64, "true"))
    monkeypatch.delenv(module.ONBOARDING_OVERRIDE, raising=False)
    configuration = tmp_path / "existing.env"
    configuration.write_text("retained operator settings")
    if error:
        monkeypatch.setattr(module, "run", lambda *a, **kw: pytest.fail("Upgrade attempted to change deployment state"))
        with pytest.raises(ValueError, match=error):
            module.docker_upgrade(configuration)
        assert not any("-i" in call for call in calls)
    else:
        module.docker_upgrade(configuration, validate_only=True)
        assert any("-i" in call for call in calls)
    assert configuration.read_text() == "retained operator settings"


@pytest.mark.parametrize(("identifiers", "inspection", "probe"), [
    ("", "", "null"),
    ("a" * 64 + "\n" + "b" * 64, "", "null"),
    ("a" * 64, "exited\natlas\napi\nFalse", "null"),
    ("a" * 64, "running\nother\napi\nFalse", "null"),
    ("a" * 64, "running\natlas\napi\nTrue", "null"),
    ("a" * 64, "running\natlas\napi\nFalse", "{"),
    ("a" * 64, "running\natlas\napi\nFalse", 1),
])
def test_upgrade_refuses_indeterminate_api_configuration(monkeypatch, identifiers, inspection, probe):
    module = installer_module("upgrade")
    def output(args, env):
        if args[:2] == ["docker", "exec"]:
            if probe == 1:
                raise subprocess.CalledProcessError(1, args, stderr="private engine diagnostics")
            return probe
        return inspection if args[:2] == ["docker", "container"] else identifiers
    monkeypatch.setattr(module, "compose_output", output)
    monkeypatch.setattr(module, "candidate_api_configuration", lambda *_: ("atlas", "true"))
    with pytest.raises(ValueError, match="blocked before cutover.*start its original API") as error:
        module.docker_upgrade_preflight(["docker", "compose"], {})
    assert "private engine diagnostics" not in str(error.value)


@pytest.mark.parametrize("api_unavailable", [True, False])
def test_upgrade_rechecks_api_before_cutover_without_writing_configuration(monkeypatch, tmp_path, api_unavailable):
    module = installer_module("upgrade")
    from configuration import generate_configuration

    environment = tmp_path / "existing.env"
    generate_configuration(environment, "docker_compose", ingress={})
    before = re.sub(rb"^ATLAS_RUNTIME_URL=.*\n", b"", environment.read_bytes(), flags=re.M)
    environment.write_bytes(before)
    environment.chmod(0o640)
    before_mode = environment.stat().st_mode
    calls = []

    def running_api(*_):
        calls.append("inspect")
        if calls == ["inspect"]:
            return "a" * 64, "false"
        if api_unavailable:
            raise ValueError("Could not verify the running API")
        return "b" * 64, "false"

    monkeypatch.delenv(module.ONBOARDING_OVERRIDE, raising=False)
    monkeypatch.setattr(module, "candidate_api_configuration", lambda *_: ("atlas", "false"))
    monkeypatch.setattr(module, "running_api_configuration", running_api)
    monkeypatch.setattr(module, "docker_postgres_preflight", lambda *_: None)
    monkeypatch.setattr(module, "run", lambda arguments, **kw: calls.append(arguments[6]))
    with pytest.raises(ValueError, match="Upgrade blocked before cutover"):
        module.docker_upgrade(environment)
    assert calls == ["inspect", "build", "inspect"]
    configuration_unchanged = environment.read_bytes() == before
    assert configuration_unchanged, "Preflight refusal changed the protected env-file"
    assert environment.stat().st_mode == before_mode


def test_native_upgrade_reuses_install_primitives_and_preserves_state(monkeypatch, tmp_path):
    module = installer_module("upgrade")
    import native
    source, destination = tmp_path / "release", tmp_path / "opt-atlas"
    for root in (source, destination):
        for name in ("apps", "infra", "vendor"):
            (root / name).mkdir(parents=True);(root / name / "marker").write_text("new" if root == source else "old")
    (destination / "venv").mkdir();(destination / "venv/identity").write_text("preserve")
    configuration = tmp_path / "etc/atlas/atlas.env"
    configuration.parent.mkdir(parents=True)
    values = {key: secrets.token_hex(32) for key in ("POSTGRES_PASSWORD", "AUTH_SECRET_KEY", "ATLAS_DATA_ENCRYPTION_KEY")}
    values["REDIS_URL"] = "obsolete-invalid-url"
    configuration.write_text("".join(f"{key}={value}\n" for key, value in values.items()) + "AUTH_COOKIE_SECURE=true\n")
    configuration.chmod(0o640)
    original_configuration = configuration.read_bytes()
    state = tmp_path / "var/lib/atlas"
    state.mkdir(parents=True)
    (state / "identity").write_text("preserve state")
    monkeypatch.setattr(module, "ROOT", source)
    monkeypatch.setattr(native, "DESTINATION", destination)
    monkeypatch.setattr(native, "CONFIGURATION", configuration)
    monkeypatch.setattr(module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(module.pwd, "getpwnam", lambda name: type("Account", (), {"pw_uid": 10001, "pw_gid": 10001})())
    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/" + name)
    calls = []
    monkeypatch.setattr(module, "run", lambda args: calls.append(args))
    settings = {"ATLAS_BIND_ADDRESS": "192.0.2.10", "ATLAS_PORT": "3000", "ATLAS_TRUSTED_PROXIES": ""}
    monkeypatch.setattr(module, "native_upgrade_preflight", lambda values: (settings, False))
    monkeypatch.setattr(native, "ensure_nginx", lambda needed: calls.append(["nginx-ready"]))
    monkeypatch.setattr(native, "configure_runtime", lambda: calls.append(["runtime-configured"]))
    monkeypatch.setattr(native, "start_runtime", lambda values: calls.append(["runtime-started"]))
    monkeypatch.setattr(native, "stop_runtime", lambda: calls.append(["runtime-stopped"]))
    import native_ingress
    monkeypatch.setattr(native_ingress, "install", lambda values: calls.append(["ingress", values["ATLAS_PORT"]]))
    monkeypatch.setattr(native, "build_application", lambda account: calls.append(["build", account.pw_uid]))
    monkeypatch.setattr(native, "install_units", lambda: calls.append(["units"]))
    monkeypatch.setattr(native, "wait_for_health", lambda values: calls.append(["health"]))
    previous_umask = module.os.umask(0o022)
    try: module.native_upgrade(values)
    finally: module.os.umask(previous_umask)
    assert calls[0] == ["nginx-ready"]
    assert calls[1] == ["runtime-configured"]
    assert calls[2] == ["runtime-stopped"]
    assert calls[3] == ["systemctl", "stop", "atlas-web", "atlas-worker", "atlas-api"]
    assert calls[4:7] == [["build", 10001], ["units"], ["runtime-started"]]
    assert ["ingress", "3000"] in calls
    assert (destination / "apps/marker").read_text() == "new"
    assert (destination / "vendor/marker").read_text() == "new"
    assert (destination / "venv/identity").read_text() == "preserve"
    assert configuration.read_bytes() == original_configuration
    assert (state / "identity").read_text() == "preserve state"
    assert not any("useradd" in call or "psql" in call or "postgresql.service" in call for call in calls)
