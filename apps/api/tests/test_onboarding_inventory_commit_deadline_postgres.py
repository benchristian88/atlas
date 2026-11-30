"""Real PostgreSQL deadlines across the interval between authorization and COMMIT."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from threading import Event
from types import SimpleNamespace

from fastapi import HTTPException
import psycopg
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from app.services import discovery_inventory
from tests.fixtures.discovery_inventory import snapshot
from tests.test_onboarding_discovery_inventory_postgres import execute
from tests.test_onboarding_discovery_review_postgres import review_site
from tests.test_onboarding_integrations_postgres import discovery_history
from tests.test_onboarding_inventory_approval_postgres import assert_unchanged, issue_session, receipt, reviewed
from tests.test_onboarding_postgres import env, pytestmark


@pytest.mark.parametrize(("limit", "status"), [("approval", 410), ("session", 401)])
def test_expiry_after_final_check_before_postgresql_receives_commit(env, review_site, monkeypatch, limit, status):
    if limit == "approval":
        monkeypatch.setattr(discovery_inventory, "DISCOVERY_INVENTORY_APPROVAL_SECONDS", 4)
    lifetime = timedelta(seconds=4) if limit == "session" else timedelta(hours=2)
    actor, pair, identifier, plan = reviewed(env, review_site, duration=lifetime)
    with env.sessions() as db:
        engine = db.get_bind()
    started, release = Event(), Event()
    backend_pid = None

    def pause_before_commit(connection):
        nonlocal backend_pid
        backend_pid = connection.connection.driver_connection.info.backend_pid
        started.set()
        assert release.wait(10)

    event.listen(engine, "commit", pause_before_commit)
    try:
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(execute, actor, pair, plan)
            try:
                assert started.wait(5), "The write transaction did not reach COMMIT"
                with env.sessions() as observer:
                    activity = observer.scalar(text("SELECT state FROM pg_stat_activity WHERE pid = :pid"),
                                               {"pid": backend_pid})
                    assert activity == "idle in transaction"
                    assert observer.scalar(text("SELECT extract(epoch FROM clock_timestamp())")) < plan["expires_at"]
                    # The PostgreSQL clock and elapsed wall time drive the deadline.
                    observer.execute(text("""
                        SELECT pg_sleep(greatest(0, :expiry - extract(epoch FROM clock_timestamp())) + 0.15)
                    """), {"expiry": plan["expires_at"]})
                    observer.execute(text("SELECT pg_stat_clear_snapshot()"))
                    alive = observer.scalar(text("SELECT EXISTS(SELECT FROM pg_stat_activity WHERE pid = :pid)"),
                                            {"pid": backend_pid})
            finally:
                release.set()
            response = pending.result(timeout=10)
    finally:
        event.remove(engine, "commit", pause_before_commit)

    if limit == "session":
        issue_session(env, actor)
    lookup = receipt(actor, pair, plan)
    with env.sessions() as db:
        state = snapshot(db, pair.site.id)
    print(f"{limit}: backend_alive={alive}, execute={response.status_code}, receipt={lookup.status_code}, "
          f"assets={len(state['assets'])}, decisions={state['decision_audits']}, receipts={state['inventory_receipts']}")
    assert (alive, response.status_code, lookup.status_code) == (False, status, 404)
    assert_unchanged(env, pair, identifier)


@pytest.mark.parametrize(("configured_ms", "app_offset", "status"), [
    (0, 0, 410), (60000, 1800, 410), (2500, 0, 503), (0, -1800, 503),
])
def test_root_timeout_accounts_for_elapsed_time_clocks_and_savepoints(env, monkeypatch, configured_ms, app_offset, status):
    class ApplicationClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(seconds=app_offset)

    monkeypatch.setattr(discovery_inventory, "datetime", ApplicationClock)
    engine = create_engine(os.environ["ATLAS_TEST_DATABASE_URL"], pool_size=1, max_overflow=0,
                           connect_args={"options": f"-c transaction_timeout={configured_ms}"})
    try:
        with Session(engine) as db, env.sessions() as observer:
            original_pid, start = db.execute(text("SELECT pg_backend_pid(), transaction_timestamp()")).one()
            # The transaction already has an age when the guard is installed.
            db.execute(text("SELECT pg_sleep(0.55)"))
            server_expiry = int(start.timestamp()) + (15 if configured_ms == 2500 else 3)
            expiry = server_expiry + max(0, app_offset)
            expected_cutoff = min(server_expiry, start.timestamp() + configured_ms / 1000) if configured_ms else server_expiry
            plan = SimpleNamespace(expires_at=expiry)
            with pytest.raises(HTTPException) as failure, discovery_inventory.inventory_write_deadline(db, plan, expiry + 60):
                timeout = db.scalar(text("SELECT setting::integer FROM pg_settings WHERE name = 'transaction_timeout'"))
                assert 0 < timeout < 2470, "The active timer must reflect time already elapsed"
                with db.begin_nested():
                    assert db.scalar(text("SELECT setting::integer FROM pg_settings WHERE name = 'transaction_timeout'")) == timeout
                with db.begin_nested() as savepoint:
                    savepoint.rollback()
                assert db.scalar(text("SELECT setting::integer FROM pg_settings WHERE name = 'transaction_timeout'")) == timeout
                observer.execute(text("""
                    SELECT pg_sleep(greatest(0, :cutoff - extract(epoch FROM clock_timestamp())) + 0.35)
                """), {"cutoff": expected_cutoff})
                assert not observer.scalar(text(
                    "SELECT EXISTS(SELECT FROM pg_stat_activity WHERE pid = :pid)"
                ), {"pid": original_pid})
                db.commit()
            assert failure.value.status_code == status
        with Session(engine) as reused:
            assert reused.scalar(text("SELECT pg_backend_pid()")) != original_pid
            assert reused.scalar(text("SELECT setting::integer FROM pg_settings WHERE name = 'transaction_timeout'")) == configured_ms
    finally:
        engine.dispose()


def test_success_and_rollback_keep_a_healthy_pooled_connection():
    engine = create_engine(os.environ["ATLAS_TEST_DATABASE_URL"], pool_size=1, max_overflow=0,
                           connect_args={"options": "-c transaction_timeout=60000"})
    try:
        with Session(engine) as db:
            pid = db.scalar(text("SELECT pg_backend_pid()"))
            for finish in (db.commit, db.rollback):
                expiry = int(datetime.now(timezone.utc).timestamp()) + 20
                with discovery_inventory.inventory_write_deadline(db, SimpleNamespace(expires_at=expiry), expiry + 60):
                    assert 0 < db.scalar(text("SELECT setting::integer FROM pg_settings WHERE name = 'transaction_timeout'")) < 60000
                    finish()
                assert db.scalar(text("SELECT pg_backend_pid()")) == pid
                assert db.scalar(text("SELECT setting::integer FROM pg_settings WHERE name = 'transaction_timeout'")) == 60000
    finally:
        engine.dispose()


def test_lost_commit_acknowledgment_uses_read_only_receipt(env, review_site, monkeypatch):
    actor, pair, identifier, plan = reviewed(env, review_site)
    with env.sessions() as db:
        dialect = db.get_bind().dialect
    real_commit = dialect.do_commit

    def commit_and_lose_ack(connection):
        real_commit(connection)
        connection.driver_connection.close()
        raise psycopg.OperationalError("Simulated loss of the COMMIT acknowledgment")

    with monkeypatch.context() as patch:
        patch.setattr(dialect, "do_commit", commit_and_lose_ack)
        response = execute(actor, pair, plan)
    assert response.status_code == 503 and "receipt" in response.json()["detail"]
    recovered = receipt(actor, pair, plan)
    assert recovered.status_code == 200
    assert [row["id"] for row in recovered.json()["accepted"]] == [identifier]
    with env.sessions() as db:
        state = snapshot(db, pair.site.id)
        assert state["proposals"][identifier] == "accepted"
        assert state["decision_audits"] == state["inventory_receipts"] == 1
