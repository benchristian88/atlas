"""Inventory approvals revalidate lifetime, session and restore authority in PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import secrets
import shutil
from threading import Event
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy import delete, select, update

from app import auth
from app.main import app
from app.models import AccessAssignment, KnowledgeAssertion, KnowledgeChange, Permission, ReconciliationItem, Role, RolePermission, SystemSetting, User
from app.routes import knowledge
from app.services import backup_runtime, backups, discovery_inventory
from app.services.knowledge_locks import lock_asset_identity_inventory
from tests.fixtures.discovery_inventory import snapshot
from tests.test_onboarding_discovery_inventory_postgres import INVENTORY_GRANTS, execute, inventory, prepare
from tests.test_onboarding_discovery_review_postgres import REVIEW, asset, observe, review_site, state_at_review
from tests.test_onboarding_integrations_postgres import discovery_history, scope_headers
from tests.test_onboarding_postgres import env, pytestmark


@pytest.fixture
def clock(monkeypatch):
    instant = datetime.now(timezone.utc).replace(microsecond=0)

    class ControlledClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(instant.timestamp(), tz)

    def advance(seconds):
        nonlocal instant
        instant += timedelta(seconds=seconds)

    monkeypatch.setattr(auth, "datetime", ControlledClock)
    monkeypatch.setattr(discovery_inventory, "datetime", ControlledClock)
    monkeypatch.setattr(jwt.api_jwt, "datetime", ControlledClock)
    return advance


@pytest.fixture
def restore_database(monkeypatch):
    url = os.getenv("ATLAS_TEST_H3_TARGET_URL")
    if not url:
        pytest.skip("requires a separate disposable PostgreSQL restore database")
    assert url != os.environ["ATLAS_TEST_DATABASE_URL"]
    monkeypatch.setenv("ATLAS_TEST_DATABASE_URL", url)


def reviewed(env, review_site, *, duration=timedelta(hours=2)):
    pair = review_site()
    actor = env.actor(INVENTORY_GRANTS, "site", pair.customer.id, pair.site.id)
    issue_session(env, actor, duration)
    state_at_review(actor, pair)
    identifier = observe(actor, pair, asset("Reviewed switch"))["reconciliation_items"][0]["id"]
    response = prepare(actor, pair, inventory(actor, pair))
    assert response.status_code == 200, response.text
    return actor, pair, identifier, response.json()


def issue_session(env, actor, duration=timedelta(hours=2)):
    with env.sessions() as db:
        token = auth.create_session_token(db.get(User, actor.id), duration=duration, restore_epoch=backups.restore_epoch(db))
    actor.client.cookies.clear()
    actor.client.cookies.set(auth.COOKIE_NAME, token)
    return auth.decode_session_token(token)


def receipt(actor, pair, plan):
    return actor.client.get(REVIEW + f"/receipts/{plan['id']}", headers=scope_headers(pair))


def assert_unchanged(env, pair, identifier):
    with env.sessions() as db:
        state = snapshot(db, pair.site.id)
        assert not state["assets"] and not state["networks"] and not state["interfaces"] and not state["relationships"]
        assert state["decision_audits"] == state["inventory_receipts"] == 0
        item = db.get(ReconciliationItem, UUID(identifier))
        claim = db.get(KnowledgeAssertion, item.assertion_id)
        assert item.status == "open" and item.decided_by_user_id is None and not claim.is_accepted
        assert not db.scalar(select(KnowledgeChange.id).where(
            KnowledgeChange.reconciliation_item_id == item.id, KnowledgeChange.change_type == "entity_accepted",
        ))


def test_expired_approval_requires_fresh_confirmation_after_sign_in(env, review_site, clock, monkeypatch):
    actor, pair, identifier, plan = reviewed(env, review_site)
    assert plan["expires_at"] - plan["issued_at"] == 1800
    assert set(plan) == {"id", "issued_at", "expires_at", "signature", "items"}
    clock(1800)
    assert actor.client.get("/api/auth/me").status_code == 200
    assert execute(actor, pair, plan).status_code == 410

    password = secrets.token_urlsafe(24)
    with env.sessions.begin() as db:
        user = db.get(User, actor.id)
        user.password_hash = auth.hash_password(password)
        email = user.email
    actor.client.cookies.clear()
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "false")
    assert actor.client.post("/api/auth/login", json={"email": email, "password": password}).status_code == 200
    assert actor.client.get("/api/auth/me").status_code == 200
    assert execute(actor, pair, plan).status_code == 409
    assert receipt(actor, pair, plan).status_code == 404
    assert_unchanged(env, pair, identifier)

    fresh = prepare(actor, pair, inventory(actor, pair)).json()
    assert fresh["issued_at"] >= plan["expires_at"]
    assert [row["id"] for row in execute(actor, pair, fresh).json()["accepted"]] == [identifier]


@pytest.mark.parametrize(("invalidation", "status"), [("approval", 410), ("session_expiry", 401), ("logout", 401)])
def test_approval_rechecks_authority_after_inventory_lock(env, review_site, clock, monkeypatch, invalidation, status):
    lifetime = timedelta(minutes=5) if invalidation == "session_expiry" else timedelta(hours=2)
    actor, pair, identifier, plan = reviewed(env, review_site, duration=lifetime)
    if invalidation == "session_expiry":
        claims = auth.decode_session_token(actor.client.cookies[auth.COOKIE_NAME])
        assert plan["expires_at"] == claims.expires_at
        assert plan["expires_at"] - plan["issued_at"] == 300

    waiting = Event()
    def report_wait(*args, **kwargs):
        waiting.set()
        return lock_asset_identity_inventory(*args, **kwargs)

    monkeypatch.setattr(knowledge, "lock_asset_identity_inventory", report_wait)
    with env.sessions() as gate, ThreadPoolExecutor(1) as pool:
        lock_asset_identity_inventory(gate, pair.site.id, exclusive=True)
        submitted = pool.submit(execute, actor, pair, plan)
        try:
            assert waiting.wait(5)
            if invalidation == "logout":
                with TestClient(app) as client:
                    client.cookies.set(auth.COOKIE_NAME, actor.client.cookies[auth.COOKIE_NAME])
                    assert client.post("/api/auth/logout").status_code == 204
            else:
                clock(plan["expires_at"] - plan["issued_at"])
        finally:
            gate.rollback()
        response = submitted.result(timeout=10)
    assert response.status_code == status, response.text
    assert_unchanged(env, pair, identifier)
    if invalidation == "logout":
        issue_session(env, actor)
        assert execute(actor, pair, plan).status_code == 409
    assert receipt(actor, pair, plan).status_code == (401 if invalidation == "session_expiry" else 404)


@pytest.mark.parametrize(("invalidation", "status"), [
    ("approval", 410), ("session_expiry", 401), ("session_generation", 401), ("password_change", 403),
    ("account", 401), ("grant", 404),
])
def test_invalidation_rolls_back_staged_inventory_and_receipt(env, review_site, clock, monkeypatch, invalidation, status):
    lifetime = timedelta(minutes=5) if invalidation == "session_expiry" else timedelta(hours=2)
    actor, pair, identifier, plan = reviewed(env, review_site, duration=lifetime)
    staged = False
    add_audit = knowledge.add_audit_event

    def stage_and_invalidate(db, **event):
        nonlocal staged
        audit = add_audit(db, **event)
        if event["action"] != knowledge.INVENTORY_DECISION:
            return audit
        db.flush()
        state = snapshot(db, pair.site.id)
        assert state["proposals"][identifier] == "accepted"
        assert state["decision_audits"] == state["inventory_receipts"] == 1
        staged = True
        if invalidation in {"approval", "session_expiry"}:
            clock(plan["expires_at"] - plan["issued_at"])
        else:
            with env.sessions.begin() as other:
                if invalidation == "grant":
                    other.execute(delete(AccessAssignment).where(AccessAssignment.id == actor.grant))
                else:
                    changes = {
                        "session_generation": {"session_version": User.session_version + 1},
                        "password_change": {"force_password_change": True},
                        "account": {"is_active": False},
                    }[invalidation]
                    other.execute(update(User).where(User.id == actor.id).values(**changes))
        return audit

    monkeypatch.setattr(knowledge, "add_audit_event", stage_and_invalidate)
    response = execute(actor, pair, plan)
    assert staged and response.status_code == status, response.text
    assert_unchanged(env, pair, identifier)


def test_same_session_replay_and_scoped_read_only_recovery(env, review_site, clock):
    actor, pair, identifier, plan = reviewed(env, review_site)
    sibling = review_site(customer=pair.customer)
    other = env.actor(INVENTORY_GRANTS)
    global_actor = env.actor(INVENTORY_GRANTS)
    assert receipt(actor, pair, plan).status_code == 404
    assert execute(other, pair, plan).status_code == 409

    original = execute(actor, pair, plan)
    assert original.status_code == 200, original.text
    assert [row["id"] for row in original.json()["accepted"]] == [identifier]
    assert execute(actor, pair, plan).json() == original.json()
    assert receipt(actor, pair, plan).json() == original.json()
    assert receipt(other, pair, plan).status_code == 404
    assert receipt(global_actor, sibling, plan).status_code == 404
    assert receipt(actor, sibling, plan).status_code in {403, 404}

    # A different login has the same actor and generation but a different session ID.
    original_claims = auth.decode_session_token(actor.client.cookies[auth.COOKIE_NAME])
    fresh_claims = issue_session(env, actor)
    assert original_claims.session_version == fresh_claims.session_version
    assert original_claims.token_id != fresh_claims.token_id
    assert execute(actor, pair, plan).status_code == 409
    clock(1800)
    with env.sessions.begin() as db:
        role_id = db.get(AccessAssignment, actor.grant).role_id
        db.execute(delete(RolePermission).where(RolePermission.role_id == role_id,
            RolePermission.permission_id == select(Permission.id).where(Permission.key == "reconciliation.decide").scalar_subquery()))
    recovered = receipt(actor, pair, plan)
    assert recovered.status_code == 200 and recovered.json() == original.json()
    assert recovered.headers["Cache-Control"] == "no-store"
    with env.sessions() as db:
        state = snapshot(db, pair.site.id)
        assert state["decision_audits"] == state["inventory_receipts"] == 1


def test_new_session_cannot_revive_an_unexecuted_approval_and_timing_is_signed(env, review_site, clock):
    actor, pair, identifier, plan = reviewed(env, review_site)
    issued = plan["issued_at"]
    malformed = ({"issued_at": str(issued)}, {"issued_at": False}, {"expires_at": issued},
                 {"expires_at": issued + 1801}, {"issued_at": -1})
    for claim in malformed:
        assert execute(actor, pair, {**plan, **claim}).status_code == 422
    legacy = {key: value for key, value in plan.items() if key not in {"issued_at", "expires_at"}}
    assert execute(actor, pair, legacy).status_code == 422
    for edit in ({"issued_at": issued + 1}, {"expires_at": plan["expires_at"] - 1},
                 {"issued_at": issued + 1, "expires_at": plan["expires_at"] + 1}):
        assert execute(actor, pair, {**plan, **edit}).status_code == 409
    assert execute(actor, pair, {**plan, "signature": "0" * 64}).status_code == 409
    issue_session(env, actor)
    assert actor.client.get("/api/auth/me").status_code == 200
    assert execute(actor, pair, plan).status_code == 409
    assert receipt(actor, pair, plan).status_code == 404
    assert_unchanged(env, pair, identifier)


def test_restore_epoch_is_signed_independently_of_session_identity(env, review_site, clock):
    actor, pair, identifier, plan = reviewed(env, review_site)
    token = actor.client.cookies[auth.COOKIE_NAME]
    claims = jwt.decode(token, auth._secret_key(), algorithms=[auth.ALGORITHM],
                        audience=auth.TOKEN_AUDIENCE, issuer=auth.TOKEN_ISSUER)
    with env.sessions.begin() as db:
        epoch = db.scalar(select(SystemSetting).where(SystemSetting.key == backups.RESTORE_EPOCH_KEY))
        original = epoch.value_ if epoch else None
        if epoch is None:
            epoch = SystemSetting(key=backups.RESTORE_EPOCH_KEY, sensitive=True)
            db.add(epoch)
        epoch.value_ = claims["restore_epoch"] = str(uuid4())
    try:
        # Isolate epoch binding while keeping the test token's ID, generation and expiry.
        actor.client.cookies.set(auth.COOKIE_NAME, jwt.encode(claims, auth._secret_key(), algorithm=auth.ALGORITHM))
        assert actor.client.get("/api/auth/me").status_code == 200
        assert execute(actor, pair, plan).status_code == 409
        assert_unchanged(env, pair, identifier)
    finally:
        with env.sessions.begin() as db:
            epoch = db.scalar(select(SystemSetting).where(SystemSetting.key == backups.RESTORE_EPOCH_KEY))
            if original is None:
                db.delete(epoch)
            else:
                epoch.value_ = original


def test_real_restore_separates_pending_approvals_from_historical_receipts(
    restore_database, env, review_site, tmp_path, monkeypatch,
):
    actor, pair, identifier, plan = reviewed(env, review_site)
    master = env.actor(set())
    with env.sessions.begin() as db:
        role = db.scalar(select(Role).where(Role.name == "Master Administrator"))
        db.get(AccessAssignment, master.grant).role_id = role.id
        engine = db.get_bind()
        original_epoch = backups.restore_epoch(db)

    monkeypatch.setenv("ATLAS_DATA_ENCRYPTION_KEY", secrets.token_hex(32))
    monkeypatch.setenv("ATLAS_INSTALL_METHOD", "development")
    monkeypatch.setenv("REDIS_URL", "")
    service = backups.BackupService(engine)
    passphrase = secrets.token_urlsafe(28)

    def backup(name):
        directory = tmp_path / name
        directory.mkdir(mode=0o700)
        service.create(directory, passphrase)
        return directory / "backup.atlasbackup"

    def restore(archive):
        job_id, fd, _ = backups.BackupJobs(engine).reserve(
            kind="restore", owner="local-operator", actor_email="local-operator", mode="local",
        )
        try:
            shutil.copyfile(archive, backup_runtime.job_directory(job_id) / "upload.atlasbackup")
            service.restore(job_id, passphrase, backup_runtime.job_state(job_id))
        finally:
            backup_runtime.remove_work(job_id, keep_recovery=backup_runtime.maintenance() is not None)
            backup_runtime.unlock(fd)

    before = backup("before-acceptance")
    committed = execute(actor, pair, plan)
    assert committed.status_code == 200, committed.text
    after = backup("after-acceptance")

    restore(after)
    assert receipt(actor, pair, plan).status_code == 401
    after_epoch = issue_session(env, actor).restore_epoch
    assert after_epoch != original_epoch
    assert execute(actor, pair, plan).status_code == 409
    recovered = receipt(actor, pair, plan)
    assert recovered.status_code == 200 and recovered.json() == committed.json()
    with env.sessions() as db:
        state = snapshot(db, pair.site.id)
        assert state["proposals"][identifier] == "accepted"
        assert state["inventory_receipts"] == state["decision_audits"] == 1

    restore(before)
    assert receipt(actor, pair, plan).status_code == 401
    before_epoch = issue_session(env, actor).restore_epoch
    assert before_epoch not in {original_epoch, after_epoch}
    assert execute(actor, pair, plan).status_code == 409
    assert receipt(actor, pair, plan).status_code == 404
    assert_unchanged(env, pair, identifier)

    fresh = prepare(actor, pair, inventory(actor, pair)).json()
    result = execute(actor, pair, fresh)
    assert result.status_code == 200, result.text
    assert [row["id"] for row in result.json()["accepted"]] == [identifier]
    assert receipt(actor, pair, plan).status_code == 404
