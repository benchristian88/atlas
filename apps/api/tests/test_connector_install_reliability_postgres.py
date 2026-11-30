"""Independent PostgreSQL sessions for activation, taxonomy and provider coordination."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
import os
from queue import Queue
import subprocess
import sys
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.authorization import get_principal
from app.database import get_db
from app.models import AssetType, InstalledConnectorPackage, RelationshipType
from app.routes import integration_connections, integrations, reference_data, system_settings
from app.schemas import AssetTypeUpdate, RelationshipTypeUpdate
from app.services import catalogue_provider, catalogue_source as source
from app.services import connector_lifecycle as lifecycle, connector_mappings as mappings
from app.services import remote_connector_packages as remote, trusted_catalogue as trust
from app.services.catalogue_future_authorization import APPROVED_FUTURE_POLICY_SHA256
from app.services.connector_catalogue import catalogue
from app.services.connector_store import PackageStore
from scripts.seed_system import seed_system
from tests.test_administration import make_principal, request
from tests.test_remote_connector_packages import payload
from tests.test_trusted_catalogue import RAW

pytestmark = pytest.mark.skipif(not os.getenv("ATLAS_TEST_DATABASE_URL"), reason="requires disposable PostgreSQL")
EVIDENCE = catalogue.index_path.parent / "evidence"
CATALOGUE = EVIDENCE / "catalogue-000002"


@pytest.fixture
def harness(tmp_path, monkeypatch):
    schema = "connector_install_" + uuid4().hex
    parent = create_engine(os.environ["ATLAS_TEST_DATABASE_URL"], hide_parameters=True)
    with parent.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(parent.url, hide_parameters=True,
        connect_args={"options": f"-csearch_path={schema} -clock_timeout=6000 -cstatement_timeout=12000"})
    sessions = sessionmaker(engine, autoflush=False, expire_on_commit=False)
    package = catalogue.get("proxmox")
    try:
        with engine.begin() as connection:
            config = Config("alembic.ini")
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        principal = make_principal("integration_runtime.manage", "integration_runtime.view",
            "integrations.view", "asset_types.manage", "relationship_types.manage", "system_settings.manage")
        with sessions.begin() as db:
            seed_system(db)
            db.add(principal.user)
            for kind, declaration, key in mappings.declarations(package.manifest):
                if mappings.target(db, kind, key) is not None:
                    continue
                values = dict(key=key, name=declaration["label"], active=True)
                if kind == "asset":
                    db.add(AssetType(**values))
                else:
                    db.add(RelationshipType(**values, directional=True))
            db.flush()
            mappings.require_resolved(db, package.manifest, auto_map=True)

        store = PackageStore(tmp_path / "store")
        health = {"status": "healthy", "packaging_mode": "docker_compose", "baseline_version": "1.2.0",
            "baseline_id": "test-runtime", "baseline_digest": "b" * 64, "protocol_version": "integration-runtime-v1",
            "capabilities": {"aip_versions": ["1.0"], "runtime_kind": "ansible",
                "dependencies": package.manifest["implementation"]["dependencies"]}}

        async def runtime_health():
            return health

        async def verify(reference):
            return store.verify_connector(reference["connector_id"], reference["version"], "sha256:" + reference["digest"])

        monkeypatch.setattr(lifecycle, "package_store", lambda: store)
        monkeypatch.setattr(integrations.runtime, "health", runtime_health)
        monkeypatch.setattr(integrations.runtime, "verify_connector", verify)
        monkeypatch.setenv("ATLAS_STATE_DIR", str(tmp_path / "state"))
        yield SimpleNamespace(sessions=sessions, engine=engine, schema=schema, package=package,
                              principal=principal, store=store, health=health)
    finally:
        engine.dispose()
        with parent.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        parent.dispose()


def select_bundle(package):
    return integrations.PackageSelection(version=package.version, digest=package.bundle_digest[7:])


def install(db, harness, selection=None):
    return asyncio.run(integrations.install_connector("proxmox", selection or select_bundle(harness.package),
                                                      request(), harness.principal, db))


def transact_in_order(harness, first, second):
    """Prove the competing backend is waiting on the first before it commits."""
    entered, release = Event(), Event()
    backend = Queue()

    def call(operation, pause):
        with harness.sessions() as db:
            pid = db.scalar(text("SELECT pg_backend_pid()"))
            backend.put(pid)
            if pause:
                commit = db.commit

                def gated_commit():
                    entered.set()
                    assert release.wait(8), "first transaction did not get released"
                    commit()

                db.commit = gated_commit
            try:
                return operation(db)
            except HTTPException as error:
                return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        lead = pool.submit(call, first, True)
        try:
            assert entered.wait(8), "first transaction did not reach commit"
            lead_pid = backend.get(timeout=1)
            follow = pool.submit(call, second, False)
            follow_pid = backend.get(timeout=3)
            with harness.engine.connect() as observer:
                until = monotonic() + 2
                while monotonic() < until:
                    blockers = observer.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": follow_pid})
                    if lead_pid in blockers:
                        break
                    sleep(0.02)
                else:
                    pytest.fail("independent backend did not wait on the first transaction")
            print("independent PostgreSQL backends serialized at the transaction lock")
        finally:
            release.set()
        return lead.result(timeout=10), follow.result(timeout=10)


@pytest.mark.parametrize("change", ["asset", "relationship_active", "relationship_direction", "relationship_restriction"])
@pytest.mark.parametrize("activation_first", [True, False], ids=["activation-first", "edit-first"])
def test_reference_edit_and_activation_race(harness, change, activation_first):
    with harness.sessions() as db:
        asset_id = mappings.target(db, "asset", "cluster").id
        relationship_id = mappings.target(db, "relationship", "runs_on").id

    def edit(db):
        if change == "asset":
            return reference_data.update_asset_type(asset_id, AssetTypeUpdate(active=False),
                request(), harness.principal, db)
        fields = {
            "relationship_active": {"active": False},
            "relationship_direction": {"directional": False},
            "relationship_restriction": {"allowed_source_asset_type_keys": ["cluster"]},
        }[change]
        return reference_data.update_relationship_type(relationship_id, RelationshipTypeUpdate(**fields),
            request(), None, harness.principal, db)

    activate = lambda db: install(db, harness)
    first, second = (activate, edit) if activation_first else (edit, activate)
    result, rejected = transact_in_order(harness, first, second)
    assert not isinstance(result, HTTPException)
    assert rejected.status_code == 409
    expected = "connector_mapping_target_in_use" if activation_first else "required_mappings_unresolved"
    assert rejected.detail["code"] == expected
    with harness.sessions() as db:
        assert bool(db.get(InstalledConnectorPackage, "proxmox")) == activation_first
        assert bool(mappings.unresolved_required_mappings(db, harness.package.manifest)) == (not activation_first)


def test_active_mapping_change_preserves_related_requirements_and_unrelated_edits(harness):
    with harness.sessions() as db:
        relationship = mappings.target(db, "relationship", "runs_on")
        relationship.allowed_source_asset_type_keys = ["virtual_machine", "lxc_container"]
        db.commit()
        install(db, harness)
        with pytest.raises(HTTPException) as rejected:
            integration_connections.resolve_mapping("proxmox", integration_connections.MappingInput(
                version="0.2.2", kind="asset", source_key="proxmox.qemu", target_key="cluster"),
                request(), harness.principal, db)
        assert rejected.value.status_code == 409
        assert mappings.unresolved_required_mappings(db, harness.package.manifest) == []
        node = mappings.target(db, "asset", "hypervisor_node")
        reference_data.update_relationship_type(relationship.id,
            RelationshipTypeUpdate(allowed_target_asset_type_keys=[node.key]),
            request(), None, harness.principal, db)
        reference_data.update_asset_type(node.id, AssetTypeUpdate(description="A harmless metadata edit"),
            request(), harness.principal, db)
        unused = AssetType(key="unrelated_mapping_type", name="Unrelated mapping type", active=True)
        db.add(unused)
        db.commit()
        assert not reference_data.update_asset_type(unused.id, AssetTypeUpdate(active=False),
            request(), harness.principal, db).active
        assert mappings.unresolved_required_mappings(db, harness.package.manifest) == []


@pytest.mark.parametrize("activation_first", [True, False], ids=["activation-first", "mapping-first"])
def test_mapping_mutation_and_activation_revalidate_under_connector_lock(harness, activation_first):
    with harness.sessions() as db:
        relationship = mappings.target(db, "relationship", "runs_on")
        relationship.allowed_source_asset_type_keys = ["virtual_machine", "lxc_container"]
        db.commit()

    def remap(db):
        return integration_connections.resolve_mapping("proxmox", integration_connections.MappingInput(
            version="0.2.2", kind="asset", source_key="proxmox.qemu", target_key="cluster"),
            request(), harness.principal, db)

    activate = lambda db: install(db, harness)
    first, second = (activate, remap) if activation_first else (remap, activate)
    result, rejected = transact_in_order(harness, first, second)
    assert not isinstance(result, HTTPException)
    assert rejected.status_code == 409
    assert rejected.detail["code"] == "required_mappings_unresolved"
    with harness.sessions() as db:
        assert bool(db.get(InstalledConnectorPackage, "proxmox")) == activation_first
        assert bool(mappings.unresolved_required_mappings(db, harness.package.manifest)) == (not activation_first)


def store_sequence_two(db, *, substitute=False):
    """Create retained acceptance fixtures through the existing persistence primitive."""
    raw = (CATALOGUE / "catalogue-000002.json").read_bytes()
    pointer = (CATALOGUE / "current.json").read_bytes()
    publication = {"consumer_policy_sha256": APPROVED_FUTURE_POLICY_SHA256,
        "selection_bytes_base64": base64.b64encode(pointer).decode(),
        "pointer_bundle_base64": base64.b64encode((CATALOGUE / "current.sigstore.json").read_bytes()).decode(),
        "pointer_sha256": hashlib.sha256(pointer).hexdigest(), "selection_commit": "e8cc0915a67fb3b309aa0b02a2dd10233fec9fe1"}
    if substitute:
        document = json.loads(raw)
        next(row for row in document["entries"] if row["manifest"]["version"] == "0.2.2")["release_asset_id"] += 1
        raw = json.dumps(document).encode()
    state = trust._lock(db)
    trust._store_revision(db, state, RAW, {}, {}, source.utcnow())
    trust._store_revision(db, state, raw, {}, publication, source.utcnow())
    state.next_attempt_at = source.utcnow() + timedelta(minutes=15)
    db.commit()
    return json.loads(raw)


@pytest.mark.parametrize("activation_first", [True, False], ids=["activation-first", "withdrawal-first"])
def test_bundled_activation_serializes_with_retained_withdrawal(harness, activation_first):
    with harness.sessions() as db:
        published = store_sequence_two(db)
    published["sequence"] = 3
    next(row for row in published["entries"] if row["manifest"]["version"] == "0.2.2")["status"] = "withdrawn"

    def withdraw(db):
        state = trust._lock(db)
        trust._store_revision(db, state, json.dumps(published).encode(), {}, {}, source.utcnow())
        db.commit()

    activate = lambda db: install(db, harness)
    first, second = (activate, withdraw) if activation_first else (withdraw, activate)
    before, after = transact_in_order(harness, first, second)
    if activation_first:
        assert before["version"] == "0.2.2"
    else:
        assert after.status_code == 409
        assert after.detail["code"] == "bundled_package_withdrawn"
    with harness.sessions() as db:
        # Later omission preserves the sticky withdrawal.
        published["sequence"] = 4
        published["entries"] = [row for row in published["entries"] if row["manifest"]["version"] != "0.2.2"]
        state = trust._lock(db)
        trust._store_revision(db, state, json.dumps(published).encode(), {}, {}, source.utcnow())
        db.commit()
        entry = next(row for row in integrations.catalogue_entries(db, harness.principal, harness.health)
                     if row["connector_id"] == "proxmox")
        assert not set(entry["supported_actions"]) & {"install", "update"}
        with pytest.raises(HTTPException) as rejected:
            install(db, harness)
        assert rejected.value.detail["code"] == "bundled_package_withdrawn"
        assert bool(db.get(InstalledConnectorPackage, "proxmox")) == activation_first


def test_bundled_identity_conflict_is_not_just_a_digest_comparison(harness):
    with harness.sessions() as db:
        store_sequence_two(db, substitute=True)
        with pytest.raises(HTTPException) as rejected:
            install(db, harness)
        assert rejected.value.detail["code"] == "bundled_package_identity_conflict"
        assert db.get(InstalledConnectorPackage, "proxmox") is None


def test_bundled_activation_rejects_matching_checkpoint_missing_withdrawal(harness):
    with harness.sessions() as db:
        published = store_sequence_two(db)
        published["sequence"] = 3
        next(row for row in published["entries"] if row["manifest"]["version"] == "0.2.2")["status"] = "withdrawn"
        raw = json.dumps(published).encode()
        state = trust._lock(db)
        trust._store_revision(db, state, raw, {}, {}, source.utcnow())
        # Corrupt only the checkpoint projection, leaving its sequence, digest
        # and retained accepted revisions intact under the database guards.
        history = deepcopy(state.identity_history)
        history["proxmox/0.2.2"]["withdrawn"] = False
        state.identity_history = history
        db.commit()

        assert state.highest_sequence == 3 and state.highest_digest == hashlib.sha256(raw).hexdigest()
        with pytest.raises(HTTPException) as rejected:
            install(db, harness)
        assert rejected.value.status_code == 409
        assert rejected.value.detail["code"] == "checkpoint_inconsistent"
        assert db.get(InstalledConnectorPackage, "proxmox") is None
        assert db.get(trust.Revision, 3).original_bytes == raw


@pytest.mark.parametrize("edit", ["change", "omit"])
def test_bundled_activation_validates_unrelated_historical_identity(harness, edit):
    with harness.sessions() as db:
        store_sequence_two(db)
        state = trust._lock(db)
        history = deepcopy(state.identity_history)
        if edit == "change":
            history["proxmox/0.2.0"]["digest"] = "0" * 64
        else:
            del history["proxmox/0.2.0"]
        state.identity_history = history
        db.commit()

        with pytest.raises(HTTPException) as rejected:
            install(db, harness)
        assert rejected.value.detail["code"] == "checkpoint_inconsistent"
        assert db.get(InstalledConnectorPackage, "proxmox") is None


@pytest.mark.parametrize("checkpoint", ["current", "lagging", "lagging-withdrawal"])
def test_bundled_activation_uses_consistent_retained_history_offline(harness, checkpoint):
    with harness.sessions() as db:
        published = store_sequence_two(db)
        if checkpoint != "current":
            published["sequence"] = 3
            if checkpoint == "lagging-withdrawal":
                next(row for row in published["entries"] if row["manifest"]["version"] == "0.2.2")["status"] = "withdrawn"
            raw = json.dumps(published).encode()
            # Append the accepted storage fixture without moving the checkpoint.
            db.add(trust.Revision(sequence=3, source=source.SOURCE, schema_version="1.0",
                content_digest=hashlib.sha256(raw).hexdigest(), original_bytes=raw,
                generated_at=source.utcnow(), verification_evidence={}, publication_evidence={}, accepted_at=source.utcnow()))
            db.commit()

        if checkpoint == "lagging-withdrawal":
            with pytest.raises(HTTPException) as rejected:
                install(db, harness)
            assert rejected.value.detail["code"] == "bundled_package_withdrawn"
            assert db.get(InstalledConnectorPackage, "proxmox") is None
            assert db.get(trust.Revision, 3).original_bytes == raw
        else:
            assert install(db, harness)["version"] == "0.2.2"
            state = db.get(trust.State, 1)
            assert state.highest_sequence == (3 if checkpoint == "lagging" else 2)
            assert (state.last_confirmed_current_at is None) == (checkpoint == "lagging")


def test_direct_api_limits_historical_bundle_to_recovery(harness):
    app = FastAPI()
    app.include_router(integrations.router)
    app.dependency_overrides[get_principal] = lambda: harness.principal

    def database():
        with harness.sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    with TestClient(app) as client:
        old = catalogue.get("proxmox", "0.1.0")
        body = select_bundle(old).model_dump(exclude_none=True)
        for route in ("install", "activate"):
            denied = client.post("/integration-catalogue/proxmox/" + route, json=body)
            assert denied.status_code == 409
            assert denied.json()["detail"]["code"] == "historical_bundle_requires_recovery"
        entries = client.get("/integration-catalogue").json()["entries"]
        assert [row["version"] for row in entries if row["connector_id"] == "proxmox"] == ["0.2.2"]
        active = client.post("/integration-catalogue/proxmox/install",
            json=select_bundle(harness.package).model_dump(exclude_none=True))
        assert active.status_code == 200
        assert active.json()["version"] == "0.2.2"


def test_official_catalogue_cannot_reoffer_a_recovery_only_version(harness):
    with harness.sessions() as db:
        published = store_sequence_two(db)
        historical = deepcopy(next(row for row in published["entries"] if row["status"] == "active"))
        historical["manifest"]["version"] = "0.1.0"
        historical["manifest"]["distribution"]["asset_uri"] = historical["manifest"]["distribution"]["asset_uri"].replace("0.2.2", "0.1.0")
        historical.update(release_tag="proxmox-v0.1.0", release_asset_id=1)
        published["entries"].insert(0, historical)
        published["sequence"] = 3
        state = trust._lock(db)
        previous = db.get(trust.Revision, 2)
        trust._store_revision(db, state, json.dumps(published).encode(), {}, previous.publication_evidence, source.utcnow())
        db.commit()

    app = FastAPI()
    app.include_router(integrations.router)
    app.dependency_overrides[get_principal] = lambda: harness.principal

    def database():
        with harness.sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    with TestClient(app) as client:
        body = {"source": "official", "version": "0.1.0", "digest": "0" * 64,
                "catalogue_sequence": 3, "catalogue_digest": "0" * 64, "release_asset_id": 1, "confirm": "install"}
        for route in ("install", "activate"):
            denied = client.post("/integration-catalogue/proxmox/" + route, json=body)
            assert denied.status_code == 409
            assert denied.json()["detail"]["code"] == "historical_bundle_requires_recovery"
        entries = client.get("/integration-catalogue/status").json()["entries"]
        assert next(row for row in entries if row["version"] == "0.1.0")["eligible_for_install"] is False


def test_provider_backoff_survives_concurrency_and_restart(harness, monkeypatch):
    with harness.sessions() as db:
        store_sequence_two(db)
        selection = remote.select_remote(db, "proxmox", "0.2.2")
        routine_deadline = db.get(trust.State, 1).next_attempt_at
    clock = [source.utcnow()]
    monkeypatch.setattr(source, "utcnow", lambda: clock[0])
    entered, release = Event(), Event()
    calls = []

    @asynccontextmanager
    async def provider(selected):
        calls.append(selected.asset_id)
        if len(calls) == 1:
            entered.set()
            assert await asyncio.to_thread(release.wait, 8)
            raise source.SourceError("source_rate_limited", retry_after=120)
        signature = (EVIDENCE / "proxmox-v0.2.2/package.sigstore.json").read_bytes()
        from dataclasses import replace
        yield replace(selected.package, archive_path=harness.package.archive_path), remote.DownloadedPackageVerifier(selected, signature)

    monkeypatch.setattr(remote, "downloaded_package", provider)
    body = payload(selection)

    def request_install():
        with harness.sessions() as db:
            try:
                return install(db, harness, body)
            except HTTPException as error:
                return error

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(request_install)
        try:
            assert entered.wait(5), "routine refresh cooldown blocked ordinary package retrieval"
            busy = request_install()
            assert busy.status_code == 409 and busy.detail["code"] == "package_operation_in_progress"
            with harness.sessions() as db:
                assert trust.claim(db)[1] == "in_progress"
        finally:
            release.set()
        limited = first.result(timeout=10)
    repeated = request_install()
    assert limited.status_code == repeated.status_code == 429
    assert limited.headers == repeated.headers == {"Retry-After": "120"}
    assert limited.detail == repeated.detail
    assert set(limited.detail) == {"code", "message", "retry_at"}
    assert limited.detail["code"] == "source_rate_limited"
    assert calls == [selection.asset_id]

    # A fresh Python interpreter observes the persisted deadline independently.
    subprocess.run([sys.executable, "-c", """
import os
import sys
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.services.catalogue_provider import current_backoff
engine = create_engine(os.environ["ATLAS_TEST_DATABASE_URL"], hide_parameters=True,
    connect_args={"options": "-csearch_path=" + sys.argv[1]})
with Session(engine) as db:
    backoff = current_backoff(db)
    assert backoff.code == "source_rate_limited" and backoff.retry_at.isoformat() == sys.argv[2]
""", harness.schema, limited.detail["retry_at"]], check=True, timeout=15, capture_output=True)

    with harness.sessions() as db:
        assert trust.claim(db)[1] == "cooldown"
        assert db.get(trust.State, 1).next_attempt_at == routine_deadline
        with pytest.raises(HTTPException) as protected:
            system_settings.update_system_setting(catalogue_provider.BACKOFF_KEY, None, request(), harness.principal, db)
        assert protected.value.status_code == 409
        assert install(db, harness)["version"] == "0.2.2"

    clock[0] += timedelta(seconds=121)
    successful = request_install()
    assert successful["version"] == "0.2.2"
    assert calls == [selection.asset_id, selection.asset_id]
    with harness.sessions() as db:
        assert db.get(trust.State, 1).next_attempt_at == routine_deadline
        assert db.get(InstalledConnectorPackage, "proxmox").verification_evidence["method"] == "github-artifact-attestation-sigstore"
