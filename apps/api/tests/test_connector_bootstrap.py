"""Compose staging entry point uses real offline trust/store verification."""
import builtins
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import runpy
import socket
import stat
import sys
import secrets

import pytest

from app.services.connector_catalogue import catalogue, compatibility
from app.services.connector_store import PackageStore
from scripts import stage_integration_bootstrap as staging

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/runtime/ansible"))
from atlas_runtime import bootstrap
from atlas_runtime.server import Runtime


@pytest.fixture
def docker_store(tmp_path, monkeypatch):
    control, directory = tmp_path / "control", tmp_path / "connector-store"
    # Emulate volume provisioning without changing the host account/ownership.
    monkeypatch.setattr(bootstrap.os, "chown", lambda *args: None)
    bootstrap.provision(control, directory)
    store = PackageStore(directory)
    monkeypatch.setenv("ATLAS_INSTALL_METHOD", "docker_compose")
    monkeypatch.setattr(staging.os, "geteuid", lambda: 10001)
    monkeypatch.setattr(staging.os, "getegid", lambda: 10001)
    for name in ("DATABASE_URL", "POSTGRES_PASSWORD", "AUTH_SECRET_KEY", "ATLAS_DATA_ENCRYPTION_KEY"):
        monkeypatch.delenv(name, raising=False)
    def mounted_store(path):
        assert path == Path("/var/lib/atlas-connectors")
        return store
    monkeypatch.setattr(staging, "PackageStore", mounted_store)
    monkeypatch.setattr("app.services.connector_store.PackageStore", mounted_store)
    def no_network(*args, **kwargs):
        pytest.fail("Offline Connector staging attempted network access")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    original_import = builtins.__import__
    def no_database(name, *args, **kwargs):
        assert not name.startswith(("app.database", "app.models", "sqlalchemy", "psycopg"))
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", no_database)
    return store, control


def run_entry_point():
    # Execute the same __main__ failure/success path as Compose's module command.
    runpy.run_path(str(ROOT / "apps/api/scripts/stage_integration_bootstrap.py"), run_name="__main__")


def test_packaged_baseline_matches_authenticated_catalogue_and_package():
    from app.services.connector_catalogue import BOOTSTRAP_OFFICIAL_ASSETS
    from app.services.catalogue_future_authorization import ARCHIVE_LIMITS, authenticate_original
    from app.services.official_catalogue import parse_official_catalogue
    from app.services.official_catalogue_selection import parse_official_catalogue_selection
    from app.services.official_provenance import GithubAttestationVerifier, PackageArtifactContext

    package = catalogue.get("proxmox")
    evidence = package.archive_path.parent.parent / "evidence"
    release = evidence / "catalogue-000002"
    raw_catalogue = (release / "catalogue-000002.json").read_bytes()
    catalogue_digest = "1340146fa9ef10a630a6f6fea86c8f6374acec343ff2dec80f9b738f0f2c6c7c"
    document = parse_official_catalogue(raw_catalogue).document
    active, = [entry for entry in document["entries"] if entry["status"] == "active"]
    assert active["manifest"] == package.manifest
    assert active["release_asset_id"] == 693849044
    assert active["release_tag"] == "proxmox-v0.2.2"
    assert BOOTSTRAP_OFFICIAL_ASSETS[(package.connector_id, package.version)] == (
        active["release_tag"], active["release_asset_id"])

    verifier = GithubAttestationVerifier()
    proof = verifier.verify_catalogue(raw_catalogue,
        (release / "catalogue.sigstore.json").read_bytes(), subject_name="catalogue-000002.json")
    assert proof.artifact_sha256 == catalogue_digest
    pointer_bytes = (release / "current.json").read_bytes()
    pointer = parse_official_catalogue_selection(pointer_bytes)
    assert (pointer.sequence, pointer.release_id, pointer.asset_id, pointer.sha256) == (2, 435045367, 712971861, catalogue_digest)
    selection = verifier.verify_selection(pointer_bytes, (release / "current.sigstore.json").read_bytes())
    authenticate_original({name: (release / name).read_bytes() for name in ARCHIVE_LIMITS},
                          selection, published_at="2026-11-05T10:18:48Z")

    package_digest = "2d66fc69b9cf9c70d7df117fe41bff3e3e056299f1908cde965e9e3f75e59abf"
    provenance = verifier.verify_package(package.archive_path.read_bytes(),
        (evidence / "proxmox-v0.2.2/package.sigstore.json").read_bytes(),
        PackageArtifactContext("proxmox", "0.2.2", package_digest, "e58788a667c0c0006477ac149e8ad28aedda0745"))
    assert "sha256:" + provenance.artifact_sha256 == package.bundle_digest


def test_signed_manifest_accepts_atlas_public_beta_with_the_approved_runtime():
    baseline = json.loads((ROOT / "apps/runtime/ansible/baseline.json").read_text())
    package = catalogue.get("proxmox", "0.2.2")
    assert compatibility(package.manifest, {**baseline, "state": "healthy"}, atlas_version="0.9.0")["state"] == "compatible"


def snapshot(directory):
    return {str(path.relative_to(directory)): (
        path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns,
        stat.S_IMODE(path.stat().st_mode), path.stat().st_uid, path.stat().st_gid,
    ) for path in directory.rglob("*") if path.is_file()}


def test_fresh_docker_store_receives_exact_offline_bundle_and_restart_preserves_state(docker_store, capsys):
    store, control = docker_store
    assert list(store.root.iterdir()) == []
    secret = (control / "control.secret").read_bytes()
    run_entry_point()
    package = catalogue.get("proxmox")
    assert package.version == "0.2.2"
    assert package.manifest["capabilities"]["discover"] == "read_only"
    digest = package.bundle_digest.removeprefix("sha256:")
    installed = store.root / "proxmox" / package.version / digest
    assert not (store.root / "proxmox/0.1.0").exists()
    assert (installed / "bundle.tar.gz").read_bytes() == package.archive_path.read_bytes()
    assert hashlib.sha256((installed / "bundle.tar.gz").read_bytes()).hexdigest() == digest
    assert stat.S_IMODE(installed.stat().st_mode) == 0o555
    assert stat.S_IMODE((store.root / ".install.lock").stat().st_mode) == 0o600
    assert (store.root / ".install.lock").stat().st_uid == os.getuid()
    runtime = Runtime(secrets.token_hex(48), store.root, "docker_compose")
    reference = {"connector_id": "proxmox", "version": package.version, "digest": digest}
    assert runtime.verify_connector(reference)["state"] == "verified"
    before = snapshot(store.root)
    bootstrap.provision(control, store.root)
    run_entry_point()
    assert snapshot(store.root) == before
    assert (control / "control.secret").read_bytes() == secret
    assert runtime.verify_connector(reference)["state"] == "verified"
    assert capsys.readouterr().out.count("Approved bootstrap packages verified and staged") == 2


def test_staging_current_baseline_preserves_existing_probe_bytes_and_receipt(docker_store):
    store, _ = docker_store
    historical = catalogue.get("proxmox", "0.1.0")
    store.install(historical, catalogue.verifier())
    legacy = store.root / "proxmox" / "0.1.0"
    before = snapshot(legacy)
    run_entry_point()
    assert snapshot(legacy) == before
    assert store.verify_connector("proxmox", "0.1.0", historical.bundle_digest)["state"] == "verified"
    current = catalogue.get("proxmox")
    assert store.verify_connector("proxmox", current.version, current.bundle_digest)["state"] == "verified"


@pytest.mark.parametrize("failure", ["tampered_bundle", "mismatched_identity"])
def test_bad_bootstrap_fails_nonzero_without_publishing_or_success(docker_store, tmp_path, monkeypatch, capsys, failure):
    store, _ = docker_store
    index, packages = catalogue._load()
    package = next(package for package in packages if package.package_available)
    if failure == "tampered_bundle":
        archive = tmp_path / "invalid-bundle.tar.gz"
        archive.write_bytes(package.archive_path.read_bytes() + b"tampered")
        package = replace(package, archive_path=archive)
    else:
        package = replace(package, connector_id="mismatched")
    monkeypatch.setattr(catalogue, "_load", lambda: (index, [package]))
    with pytest.raises(SystemExit) as error:
        run_entry_point()
    assert error.value.code and "Cannot stage approved bootstrap" in str(error.value)
    assert list(store.root.iterdir()) == []
    assert "verified and staged" not in capsys.readouterr().out


def test_tampered_installed_bytes_are_not_silently_repaired(docker_store, capsys):
    store, _ = docker_store
    run_entry_point()
    capsys.readouterr()
    package = catalogue.get("proxmox")
    path = store.root / "proxmox" / package.version / package.bundle_digest[7:] / "contents/NOTICE"
    path.chmod(0o600)
    path.write_text("tampered")
    with pytest.raises(SystemExit):
        run_entry_point()
    assert path.read_text() == "tampered"
    assert "verified and staged" not in capsys.readouterr().out


@pytest.mark.parametrize("method,uid,gid", [("systemd", 10001, 10001), ("docker_compose", 10002, 10001), ("docker_compose", 10001, 10002)])
def test_staging_refuses_wrong_service_authority(monkeypatch, method, uid, gid):
    monkeypatch.setenv("ATLAS_INSTALL_METHOD", method)
    monkeypatch.setattr(staging.os, "geteuid", lambda: uid)
    monkeypatch.setattr(staging.os, "getegid", lambda: gid)
    monkeypatch.setattr(staging, "PackageStore", lambda *args: pytest.fail("Unauthorized staging accessed the store"))
    with pytest.raises(SystemExit, match="installation authority"):
        staging.main()
