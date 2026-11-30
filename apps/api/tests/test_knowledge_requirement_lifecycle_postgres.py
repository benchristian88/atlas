"""Requirement lifecycle through HTTP and independent PostgreSQL transactions."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Event
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, update

from app.authorization import ActiveContext, get_principal
from app.database import get_db
from app.models import (
    Asset, AssetRelationship, AssetType, AuditEvent, CriticalityLevel, Customer, DataSource, KnowledgeAssertion,
    KnowledgeChange, KnowledgeCompletenessSummary, KnowledgeGap,
    KnowledgeRequirementDefinition, Service, ServiceType, Site,
)
from app.routes import assets, context, knowledge, knowledge_completeness, services
from app.services.entity_resolution import ensure_asset_link
from app.services.knowledge_completeness import ACTIVE_GAP_STATUSES
from app.services.knowledge_requirement_lifecycle import REPAIR_EVENT, repair_requirement_lifecycle
from app.services.onboarding_review import required_gap_count
from tests.test_administration import make_principal
from tests.test_knowledge_integrity_migration import migrated_history, pytestmark
from tests.test_reconciliation_final_integrity import absence
from tests.test_reconciliation_integrity_postgres import review


def checked(response, code=200):
    assert response.status_code == code, response.text
    return response.json() if response.content else None


def requirement(client, key, field="hostname", *, kind="asset", level="required", path="/knowledge-requirements", active=True):
    return checked(client.post(path, json={
        "key": key, "name": key, "entity_type": kind, "requirement_level": level,
        "severity": "critical", "active": active,
        "rule_type": "field_present" if kind == "asset" else "service_field_present",
        "rule_config_json": {"field": field},
    }), 201)


def entity_path(entity_id, kind="asset"):
    return f"/{kind}s/{entity_id}"


def detail(case, entity_id, kind="asset"):
    return checked(case.client.get(entity_path(entity_id, kind) + "/completeness"))


def policy_path(item):
    return f"/knowledge-requirements/{item['id']}"


@pytest.fixture
def case(migrated_history):
    migrated_history.migrate("upgrade", "head")
    principal = make_principal(
        "assets.create", "assets.edit", "assets.view", "assets.delete",
        "services.create", "services.view", "services.edit", "services.archive",
        "knowledge_completeness.evaluate", "service_completeness.evaluate",
        "knowledge_requirements.manage", "knowledge_requirements.view", "knowledge_gaps.view",
        "knowledge_gaps.defer", "knowledge_gaps.assign", "knowledge_gaps.exception",
        "reconciliation.view", "reconciliation.decide", "discovery.simulate",
    )
    with migrated_history.session() as db:
        old = db.get(Asset, migrated_history.asset)
        site = db.get(Site, old.site_id)
        sibling = Site(customer_id=site.customer_id, name="Sibling Site")
        customer = Customer(workspace_id=old.workspace_id, name="Another Customer")
        db.add_all([principal.user, sibling, customer])
        db.flush()
        foreign = Site(customer_id=customer.id, name="Foreign Site")
        db.add(foreign)
        db.execute(update(KnowledgeRequirementDefinition).values(active=False))
        db.commit()
        workspace = old.workspace_id

    app = FastAPI()
    for router in (assets.router, services.router, knowledge.router, knowledge_completeness.router, context.router):
        app.include_router(router)
    actors = {"admin": principal}
    for label, site_id in (("customer", None), ("site", site.id)):
        actors[label] = replace(principal, grants=(replace(
            principal.grants[0], scope_type=label, customer_id=site.customer_id, site_id=site_id,
        ),))
    actors["no_permission"] = make_principal("assets.view")
    actors["policy_only"] = make_principal("knowledge_requirements.manage", "knowledge_requirements.view")

    def request_db(request: Request):
        with migrated_history.session() as db:
            db.connection(execution_options={"step": request.headers.get("x-test-step")})
            yield db

    app.dependency_overrides[get_db] = request_db

    def get_actor(request: Request):
        return actors[request.headers.get("x-test-actor", "admin")]

    app.dependency_overrides[get_principal] = get_actor
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client, session=migrated_history.session, engine=migrated_history.engine,
            workspace=workspace, asset=migrated_history.asset, user=principal.user.id,
            site=site, sibling=sibling, foreign=foreign, principal=principal,
        )


def add_assets(case, site, count=1, *, asset_type="virtual_machine", **values):
    with case.session() as db:
        rows = [Asset(
            name=f"Fixture {i}", workspace_id=case.workspace, customer_id=site.customer_id,
            site_id=site.id, asset_type=asset_type, **values,
        ) for i in range(count)]
        db.add_all(rows)
        db.commit()
        return [row.id for row in rows]


def stored_gaps(case, requirement_id):
    with case.session() as db:
        return list(db.scalars(select(KnowledgeGap).where(
            KnowledgeGap.requirement_definition_id == UUID(requirement_id),
        ).execution_options(include_unmatched_completeness=True)))


def add_service(case, name, **fields):
    with case.session() as db:
        service_type_id = db.scalar(select(ServiceType.id).order_by(ServiceType.key).limit(1))
        level_id = db.scalar(select(CriticalityLevel.id).where(CriticalityLevel.key == "medium"))
    return UUID(checked(case.client.post("/services", json={
        "name": name, "customer_id": str(case.site.customer_id), "site_id": str(case.site.id),
        "service_type_id": str(service_type_id), "criticality_level_id": str(level_id), **fields,
    }), 201)["id"])


@pytest.mark.parametrize("ordering", ["delete_first", "policy_first", "legacy_tombstone"])
@pytest.mark.parametrize("profile", ["global", "service_type"])
def test_service_purpose_policy_and_deletion(case, profile, ordering):
    client = case.client
    deleted = add_service(case, "Mistaken Service")
    missing = add_service(case, "Live Service missing Purpose")
    satisfied = add_service(case, "Live Service with Purpose", purpose="Run the lab")
    path = "/knowledge-requirements"
    if profile == "service_type":
        with case.session() as db:
            service_type_id = db.get(Service, deleted).service_type_id
        path = f"/service-types/{service_type_id}/knowledge-requirements"
    item = requirement(client, "r10_service_purpose", "purpose", kind="service", path=path)
    gap, = detail(case, missing, "service")["active_gaps"]
    checked(client.post(f"/knowledge-gaps/{gap['id']}/defer", json={
        "reason": "Awaiting operator review", "deferred_until": "2035-01-01T00:00:00Z",
    }))
    view = {"X-Atlas-Customer-ID": str(case.site.customer_id), "X-Atlas-Site-ID": str(case.site.id)}
    assert checked(client.get("/dashboard/summary", headers=view))["open_knowledge_gap_count"] == 2

    delete_path = entity_path(deleted, "service")
    if ordering == "delete_first":
        checked(client.delete(delete_path), 204)
    elif ordering == "legacy_tombstone":
        # Persist the pre-fix state without disabling any triggers.
        with case.engine.begin() as db:
            db.execute(update(Service).where(Service.id == deleted).values(deleted_at=func.now()))
    assert checked(client.post(policy_path(item) + "/deactivate"))["active"] is False
    if ordering == "policy_first":
        checked(client.delete(delete_path), 204)
    # The policy's supersession cannot erase the operator's use of a live gap.
    checked(client.delete(entity_path(missing, "service")), 409)

    def tombstone_history():
        with case.engine.connect() as db:
            return tuple(db.execute(select(table).where(column == deleted).order_by(table.c.id)).all()
                         for table, column in (
                             (Service.__table__, Service.__table__.c.id),
                             (KnowledgeGap.__table__, KnowledgeGap.__table__.c.entity_id),
                             (KnowledgeCompletenessSummary.__table__, KnowledgeCompletenessSummary.__table__.c.entity_id),
                             (KnowledgeAssertion.__table__, KnowledgeAssertion.__table__.c.subject_id),
                             (KnowledgeChange.__table__, KnowledgeChange.__table__.c.entity_id),
                             (AuditEvent.__table__, AuditEvent.__table__.c.target_id),
                         ))

    for service_id in (missing, satisfied):
        summary = detail(case, service_id, "service")["summary"]
        assert (summary["required_total"], summary["required_satisfied"], summary["open_gap_count"]) == (0, 0, 0)
    assert checked(client.get("/dashboard/summary", headers=view))["open_knowledge_gap_count"] == 0
    assert checked(client.get("/knowledge-gaps", headers=view, params={"requirement_id": item["id"]})) == []
    with case.session() as db:
        assert required_gap_count(db, ActiveContext(case.site.customer_id, case.site.id), case.principal) == 0
    deleted_gap = next(row for row in stored_gaps(case, item["id"]) if row.entity_id == deleted)
    assert deleted_gap.status == ("open" if ordering == "legacy_tombstone" else "superseded")
    history = tombstone_history()
    assert history[3]
    checked(client.patch(policy_path(item), json={"active": True}))
    checked(client.patch(policy_path(item), json={"name": "Updated Purpose requirement"}))
    assert checked(client.post(policy_path(item) + "/activate"))["active"] is True
    assert tombstone_history() == history
    live_gaps = {str(row.id): row for row in stored_gaps(case, item["id"]) if row.entity_id == missing}
    old = live_gaps.pop(gap["id"])
    assert (old.status, old.resolution_reason, old.deferred_by_user_id) == ("superseded", "Awaiting operator review", case.user)
    replacement, = live_gaps.values()
    assert replacement.status == "open" and replacement.deferred_until is None
    assert detail(case, satisfied, "service")["summary"]["required_satisfied"] == 1
    assert checked(client.get("/dashboard/summary", headers=view))["open_knowledge_gap_count"] == 1
    assert [row["id"] for row in checked(client.get("/knowledge-gaps", headers=view, params={
        "requirement_id": item["id"],
    }))] == [str(replacement.id)]
    with case.session() as db:
        assert required_gap_count(db, ActiveContext(case.site.customer_id, case.site.id), case.principal) == 1


@pytest.mark.parametrize("delete_first", [True, False])
def test_service_deletion_serializes_with_policy_deactivation(case, delete_first):
    item = requirement(case.client, "r10_contended_purpose", "purpose", kind="service")
    service_id = add_service(case, "Concurrent mistaken Service")
    locked, delete_attempted, release = Event(), Event(), Event()
    leader_step = "delete" if delete_first else "policy"

    def after_sql(conn, cursor, sql, parameters, context, executemany):
        clause = "FOR UPDATE" if delete_first else "FOR NO KEY UPDATE NOWAIT"
        if context.execution_options.get("step") == leader_step and "FROM services" in sql and clause in sql:
            locked.set()
            assert release.wait(10)

    def before_sql(conn, cursor, sql, parameters, context, executemany):
        if context.execution_options.get("step") == "delete" and "FROM services" in sql and "FOR UPDATE" in sql:
            delete_attempted.set()

    def delete_service():
        return case.client.delete(entity_path(service_id, "service"), headers={"x-test-step": "delete"})

    def deactivate():
        return case.client.post(policy_path(item) + "/deactivate", headers={"x-test-step": "policy"})

    event.listen(case.engine, "after_cursor_execute", after_sql)
    event.listen(case.engine, "before_cursor_execute", before_sql)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            leader = workers.submit(delete_service if delete_first else deactivate)
            try:
                assert locked.wait(10)
                follower = workers.submit(deactivate if delete_first else delete_service)
                if delete_first:
                    checked(follower.result(timeout=5), 409)
                    with case.session() as db:
                        assert db.get(KnowledgeRequirementDefinition, UUID(item["id"])).active
                else:
                    assert delete_attempted.wait(5)
                    assert not follower.done()
            finally:
                release.set()
            checked(leader.result(timeout=10), 204 if delete_first else 200)
            checked(deactivate() if delete_first else follower.result(timeout=10), 200 if delete_first else 204)
    finally:
        event.remove(case.engine, "after_cursor_execute", after_sql)
        event.remove(case.engine, "before_cursor_execute", before_sql)
    gap, = stored_gaps(case, item["id"])
    expected = "Service was deleted" if delete_first else "Requirement was deactivated"
    assert (gap.status, gap.resolution_reason) == ("superseded", expected)


def test_asset_deletion_retains_history_across_global_and_type_policy_changes(case):
    asset_id, = add_assets(case, case.site)
    with case.session() as db:
        asset_type = db.scalar(select(AssetType.id).where(AssetType.key == "virtual_machine"))
    global_policy = requirement(case.client, "r10_asset_global")
    typed_policy = requirement(case.client, "r10_asset_typed", "vendor",
                               path=f"/asset-types/{asset_type}/knowledge-requirements")
    checked(case.client.delete(entity_path(asset_id)), 204)
    for item in (global_policy, typed_policy):
        checked(case.client.post(policy_path(item) + "/deactivate"))
        checked(case.client.post(policy_path(item) + "/activate"))
        gap, = [gap for gap in stored_gaps(case, item["id"]) if gap.entity_id == asset_id]
        assert (gap.status, gap.resolution_reason) == ("superseded", "Asset was deleted")
    assert detail(case, case.asset)["summary"]["required_total"] == 2


def test_global_policy_updates_all_assets_and_preserves_dispositions(case):
    client = case.client
    # The former latest-100 sweep can miss both stale gaps and satisfied totals.
    add_assets(case, case.site, 100)
    sibling, = add_assets(case, case.sibling)
    foreign, = add_assets(case, case.foreign, hostname="already-known")
    item = requirement(client, "global_hostname")
    assert len(stored_gaps(case, item["id"])) == 102
    recommended = requirement(client, "recommended_vendor", "vendor", level="recommended")
    conditional = requirement(client, "conditional_model", "model", level="conditional")

    gap, = [row for row in detail(case, case.asset)["active_gaps"] if row["requirement_definition_id"] == item["id"]]
    checked(client.post(f"/knowledge-gaps/{gap['id']}/assign", json={"user_id": str(case.user)}))
    checked(client.post(f"/knowledge-gaps/{gap['id']}/defer", json={"reason": "Awaiting inventory", "deferred_until": "2035-01-01T00:00:00Z"}))
    exception, = [row for row in detail(case, sibling)["active_gaps"] if row["requirement_definition_id"] == item["id"]]
    checked(client.post(f"/knowledge-gaps/{exception['id']}/exception", json={"reason": "Accepted missing value"}))
    view = {"X-Atlas-Customer-ID": str(case.site.customer_id), "X-Atlas-Site-ID": str(case.site.id), "x-test-actor": "site"}
    assert checked(client.get("/dashboard/summary", headers=view))["open_knowledge_gap_count"] == 202
    for actor in ("site", "customer", "no_permission"):
        headers = {"x-test-actor": actor}
        for url in (policy_path(item), f"/knowledge-requirements/{uuid4()}"):
            assert client.post(url + "/deactivate", headers=headers).status_code == 403
            assert client.delete(url, headers=headers).status_code == 403
    assert client.get(entity_path(foreign) + "/completeness", headers=view).status_code == 404
    policy_only = checked(client.get("/knowledge-requirements?entity_type=asset", headers={"x-test-actor": "policy_only"}))
    assert all(row["affected_asset_count"] == 0 for row in policy_only)

    assert checked(client.post(policy_path(item) + "/deactivate"))["active"] is False
    assert checked(client.post(policy_path(item) + "/deactivate"))["active"] is False
    history = {str(row.id): row for row in stored_gaps(case, item["id"])}
    assert len(history) == 102 and {row.status for row in history.values()} == {"superseded"}
    deferred = history[gap["id"]]
    assert (deferred.assigned_to_user_id, deferred.deferred_by_user_id, deferred.resolution_reason) == (case.user, case.user, "Awaiting inventory")
    assert deferred.deferred_until and deferred.resolved_at
    assert history[exception["id"]].exception_reason == "Accepted missing value"
    assert checked(client.get("/knowledge-gaps", headers=view, params={"requirement_id": item["id"]})) == []
    assert checked(client.get("/dashboard/summary", headers=view))["open_knowledge_gap_count"] == 101
    assert checked(client.get("/knowledge-gaps/summary", headers=view))["open_knowledge_gap_count"] == 101
    assert detail(case, foreign)["summary"]["required_total"] == 1
    assert {row["requirement_definition_id"] for row in detail(case, case.asset)["active_gaps"]} == {conditional["id"], recommended["id"]}
    with case.session() as db:
        assert required_gap_count(db, ActiveContext(case.site.customer_id, case.site.id), case.principal) == 101
        assert set(db.scalars(select(AuditEvent.event_type).where(AuditEvent.target_id == deferred.id))) == {
            "knowledge_gap.assigned", "knowledge_gap.deferred",
        }
        transition = db.scalar(select(KnowledgeChange).where(
            KnowledgeChange.change_type == "knowledge_gap_superseded",
            KnowledgeChange.metadata_json["knowledge_gap_id"].as_string() == gap["id"],
        ))
        assert transition.actor_user_id == case.user
        assert transition.previous_value_json == "deferred"

    checked(client.post(entity_path(case.asset) + "/evaluate-completeness"))
    checked(client.patch(entity_path(case.asset), json={"hostname": "now-known"}))
    created = checked(client.post("/assets", json={
        "name": "Created while inactive", "asset_type": "virtual_machine",
        "customer_id": str(case.site.customer_id), "site_id": str(case.site.id),
    }), 201)
    assert len(stored_gaps(case, item["id"])) == 102
    assert checked(client.post(policy_path(item) + "/activate"))["active"] is True
    assert checked(client.post(policy_path(item) + "/activate"))["active"] is True
    assert all(row["requirement_definition_id"] != item["id"] for row in detail(case, case.asset)["active_gaps"])
    for identifier in (sibling, created["id"]):
        new, = [row for row in detail(case, identifier)["active_gaps"] if row["requirement_definition_id"] == item["id"]]
        assert new["status"] == "open" and new["id"] not in history and new["assigned_to_user_id"] is None
    assert checked(client.patch(policy_path(item), json={"active": False}))["active"] is False
    assert all(row.status == "superseded" for row in stored_gaps(case, item["id"]))
    assert "retained gap history" in checked(client.delete(policy_path(item)), 409)["detail"]


def test_type_specific_and_service_requirements_and_deletion(case):
    client = case.client
    other, = add_assets(case, case.site, asset_type="hypervisor_node")
    with case.session() as db:
        asset_type = db.scalar(select(AssetType.id).where(AssetType.key == "virtual_machine"))
        service = Service(
            name="Test Service", slug="test-service", customer_id=case.site.customer_id,
            site_id=case.site.id, service_type_id=db.scalar(select(ServiceType.id).limit(1)),
            criticality_level_id=db.scalar(select(CriticalityLevel.id).limit(1)),
        )
        db.add(service)
        db.commit()
        service_id = service.id
    scoped = requirement(client, "vm_hostname", path=f"/asset-types/{asset_type}/knowledge-requirements")
    assert [row.entity_id for row in stored_gaps(case, scoped["id"])] == [case.asset]
    assert detail(case, other)["active_gaps"] == []
    item = requirement(client, "r02_service_owner", "owner_name", kind="service", level="conditional")
    service_gap, = detail(case, service_id, "service")["active_gaps"]
    checked(client.post(policy_path(item) + "/deactivate"))
    assert detail(case, service_id, "service")["summary"]["required_total"] == 0
    checked(client.patch(policy_path(item), json={"active": True}))
    new, = detail(case, service_id, "service")["active_gaps"]
    assert new["id"] != service_gap["id"]
    checked(client.post(policy_path(item) + "/deactivate"))
    checked(client.patch(entity_path(service_id, "service"), json={"owner_name": "Maintainer"}))
    checked(client.post(policy_path(item) + "/activate"))
    assert detail(case, service_id, "service")["active_gaps"] == []
    used_but_satisfied = requirement(client, "satisfied_name", "name", level="recommended")
    assert detail(case, other)["summary"]["recommended_total"] == 1
    checked(client.delete(policy_path(used_but_satisfied)), 204)
    assert detail(case, other)["summary"]["recommended_total"] == 0
    assert client.delete(policy_path(used_but_satisfied)).status_code == 404
    protected = next(row for row in checked(client.get("/knowledge-requirements?entity_type=service")) if row["system_defined"])
    assert "System requirements are protected" in checked(client.delete(policy_path(protected)), 409)["detail"]
    assert protected["can_delete"] is False


def test_existing_inactive_and_retired_rows_repaired_once(case, tmp_path):
    client = case.client
    retired, satisfied = add_assets(case, case.site, 2)
    checked(client.patch(entity_path(satisfied), json={"hostname": "known"}))
    inactive = requirement(client, "legacy_inactive")
    active = requirement(client, "legacy_active", "vendor", level="recommended")
    purpose = requirement(client, "legacy_purpose", "purpose", kind="service")
    missing_service = add_service(case, "Live legacy Service")
    deleted_service = add_service(case, "Deleted legacy Service")
    checked(client.patch(entity_path(retired), json={"description": "Retained accepted knowledge"}))
    inactive_id = UUID(inactive["id"])
    with case.session() as db:
        db.execute(update(KnowledgeRequirementDefinition).where(KnowledgeRequirementDefinition.id == inactive_id).values(active=False))
        db.execute(update(KnowledgeRequirementDefinition).where(
            KnowledgeRequirementDefinition.id == UUID(purpose["id"]),
        ).values(active=False))
        db.execute(update(Asset).where(Asset.id == retired).values(status="retired"))
        db.execute(update(Service).where(Service.id == deleted_service).values(deleted_at=func.now()))
        db.commit()
        for row in db.scalars(select(KnowledgeGap).where(
            KnowledgeGap.requirement_definition_id == inactive_id, KnowledgeGap.entity_id == case.asset,
        )):
            row.status = "deferred"
            row.resolution_reason = "Original disposition"
            row.deferred_by_user_id = case.user
        db.commit()

    assert detail(case, satisfied)["summary"]["required_total"] == 1
    assert {row.status for row in stored_gaps(case, inactive["id"])} == {"open", "deferred"}
    assert detail(case, retired)["summary"]["last_evaluated_at"] is None

    def snapshot():
        with case.session() as db:
            return tuple(db.execute(select(table).order_by(table.c.id)).all() for table in (
                KnowledgeGap.__table__, KnowledgeCompletenessSummary.__table__,
                KnowledgeChange.__table__, KnowledgeAssertion.__table__, AuditEvent.__table__,
            ))

    gap_table = KnowledgeGap.__table__
    retained_query = select(gap_table).where(gap_table.c.entity_id == deleted_service)
    with case.engine.connect() as db:
        retained = db.execute(retained_query).one()
        assert retained.status == "open"
        schema = db.scalar(select(func.current_schema()))
    url = case.engine.url.update_query_dict({"options": f"-c search_path={schema}"})
    # Execute the real startup sequence through migrations, system seeding and
    # repair. Stop at the final handoff instead of serving HTTP in the test.
    startup = subprocess.run([
        sys.executable, "-c",
        "from scripts import start; start.os.execvp = lambda *args: print('API handoff'); start.main()",
    ], cwd=Path(__file__).resolve().parents[1], env={
        **os.environ,
        "DATABASE_URL": url.render_as_string(hide_password=False),
        "ATLAS_STATE_DIR": str(tmp_path.resolve() / "runtime"),
        "AUTH_SECRET_KEY": secrets.token_hex(48),
        "PATH": os.pathsep.join((str(Path(sys.executable).parent), os.environ.get("PATH", ""))),
    }, capture_output=True, text=True, timeout=30)
    assert startup.returncode == 0, startup.stderr
    assert "API handoff" in startup.stdout
    with case.engine.connect() as db:
        assert db.execute(retained_query).one() == retained
    assert detail(case, missing_service, "service")["summary"]["required_total"] == 0
    live_gap, = [gap for gap in stored_gaps(case, purpose["id"]) if gap.entity_id == missing_service]
    assert live_gap.status == "superseded"
    assert detail(case, satisfied)["summary"]["required_total"] == 0
    assert detail(case, retired)["active_gaps"] == []
    assert {row["status"] for row in detail(case, retired)["resolved_gaps"]} == {"superseded"}
    assert {row.status for row in stored_gaps(case, inactive["id"])} == {"superseded"}
    assert next(row for row in stored_gaps(case, inactive["id"]) if row.entity_id == case.asset).resolution_reason == "Original disposition"
    assert {row.status for row in stored_gaps(case, active["id"]) if row.entity_id != retired} == {"open"}
    first = snapshot()
    with case.session() as db:
        repair_requirement_lifecycle(db)
        db.commit()
        assert db.scalar(select(AuditEvent.id).where(AuditEvent.event_type == REPAIR_EVENT))
    assert snapshot() == first


@pytest.mark.parametrize("first", ["evaluation", "deactivation"])
def test_deactivation_serializes_with_evaluation_and_new_asset(case, first):
    client = case.client
    item = requirement(client, "concurrent")
    paused, attempted, release = Event(), Event(), Event()

    def after_sql(conn, cursor, sql, parameters, context, executemany):
        if context.execution_options.get("step") == first and (
            ("pg_advisory_xact_lock_shared" in sql if first == "evaluation" else "FOR NO KEY UPDATE NOWAIT" in sql)
        ):
            paused.set()
            assert release.wait(10)

    def before_sql(conn, cursor, sql, parameters, context, executemany):
        if context.execution_options.get("step") == "second" and "advisory_xact_lock" in sql:
            attempted.set()

    def deactivate(step):
        return client.post(policy_path(item) + "/deactivate", headers={"x-test-step": step})

    def evaluate():
        return client.post(entity_path(case.asset) + "/evaluate-completeness", headers={"x-test-step": first})

    def create():
        return client.post("/assets", headers={"x-test-step": "second"}, json={
            "name": "Concurrent new asset", "asset_type": "virtual_machine",
            "customer_id": str(case.site.customer_id), "site_id": str(case.site.id),
        })

    event.listen(case.engine, "after_cursor_execute", after_sql)
    event.listen(case.engine, "before_cursor_execute", before_sql)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            leader = workers.submit(evaluate if first == "evaluation" else lambda: deactivate(first))
            try:
                assert paused.wait(10)
                follower = workers.submit((lambda: deactivate("second")) if first == "evaluation" else create)
                assert attempted.wait(10)
                if first == "evaluation":
                    checked(follower.result(timeout=5), 409)
                else:
                    assert not follower.done()
            finally:
                release.set()
            checked(leader.result(timeout=15))
            if first == "evaluation":
                checked(deactivate("retry"))
            else:
                created = checked(follower.result(timeout=15), 201)
                assert detail(case, created["id"])["summary"]["required_total"] == 0
    finally:
        event.remove(case.engine, "after_cursor_execute", after_sql)
        event.remove(case.engine, "before_cursor_execute", before_sql)
    assert all(row.status not in ACTIVE_GAP_STATUSES for row in stored_gaps(case, item["id"]))
    assert detail(case, case.asset)["summary"]["required_total"] == 0


def test_contended_policy_write_rolls_back_before_retry(case):
    item = requirement(case.client, "contended")
    with case.session() as db:
        db.get(Asset, case.asset, with_for_update=True)
        response = case.client.post(policy_path(item) + "/deactivate")
        assert response.status_code == 409, response.text
        assert db.get(KnowledgeRequirementDefinition, UUID(item["id"])).active is True
    assert {row.status for row in stored_gaps(case, item["id"])} == {"open"}
    checked(case.client.post(policy_path(item) + "/deactivate"))
    assert {row.status for row in stored_gaps(case, item["id"])} == {"superseded"}


@pytest.mark.parametrize("via", ["manual", "reconciliation"])
def test_retirement_preserves_history_and_restoration_evaluates_current_knowledge(case, via):
    client = case.client
    other, = add_assets(case, case.site, status="missing")
    asset_id = case.asset
    path = entity_path(asset_id)
    checked(client.patch(path, json={"description": "Retained knowledge"}))
    with case.session() as db:
        asset = db.get(Asset, asset_id)
        source = DataSource(name="Retirement fixture", customer_id=case.site.customer_id, site_id=case.site.id,
                            source_type="simulated_discovery")
        db.add(source)
        db.flush()
        ensure_asset_link(db, data_source_id=source.id, asset=asset, external_id="source-0")
        relationship = AssetRelationship(
            customer_id=case.site.customer_id, site_id=case.site.id,
            source_asset_id=asset_id, target_asset_id=other, relationship_type="runs_on",
        )
        db.add(relationship)
        db.commit()
        relationship_id = relationship.id
        assertion_id = db.scalar(select(KnowledgeAssertion.id).where(
            KnowledgeAssertion.subject_id == asset_id, KnowledgeAssertion.predicate == "description",
            KnowledgeAssertion.is_accepted.is_(True),
        ))
        fixture = SimpleNamespace(
            session=case.session, client=client, customer=SimpleNamespace(id=case.site.customer_id),
            site=case.site, asset=asset, sources=[source],
        )

    hostname = requirement(client, "retirement_hostname")
    requirement(client, "retirement_vendor", "vendor", level="conditional")
    original = detail(case, asset_id)["active_gaps"]
    assert len(original) == 2 and all(row["status"] == "open" for row in original)
    deferred_id = next(row["id"] for row in original if row["requirement_definition_id"] == hostname["id"])
    checked(client.post(f"/knowledge-gaps/{deferred_id}/defer", json={"reason": "Before retirement", "deferred_until": "2035-01-01T00:00:00Z"}))
    assert checked(client.get("/dashboard/summary"))["open_knowledge_gap_count"] == 4
    absence_id, source_claim_id = absence(fixture)
    assert len(detail(case, asset_id)["active_gaps"]) == 2
    if via == "manual":
        checked(client.patch(path, json={"status": "retired"}))
    else:
        pending, _ = review(fixture, absence_id)
        checked(client.post(f"/reconciliation-items/{absence_id}/accept", json={
            "expected_version": pending["version"], "disposition": "retire",
        }))

    retired = detail(case, asset_id)
    assert retired["active_gaps"] == []
    assert retired["summary"]["last_evaluated_at"] is None
    assert {row["id"] for row in retired["resolved_gaps"]} == {row["id"] for row in original}
    assert all(row["status"] == "superseded" for row in retired["resolved_gaps"])
    assert next(row for row in retired["resolved_gaps"] if row["id"] == deferred_id)["resolution_reason"] == "Before retirement"
    assert checked(client.get("/dashboard/summary"))["open_knowledge_gap_count"] == 2
    assert checked(client.get("/knowledge-gaps/summary"))["open_knowledge_gap_count"] == 2
    assert len(detail(case, other)["active_gaps"]) == 2
    assert checked(client.get("/assets?include_retired=true&has_open_knowledge_gaps=true"))[0]["id"] == str(other)
    with case.session() as db:
        assert required_gap_count(db, ActiveContext(case.site.customer_id, case.site.id), case.principal) == 2
        assert db.get(AssetRelationship, relationship_id)
        assert db.get(KnowledgeAssertion, assertion_id).is_accepted
        assert db.get(KnowledgeAssertion, source_claim_id).value_json == "not_observed"
        raw_summary = db.scalar(select(KnowledgeCompletenessSummary).where(
            KnowledgeCompletenessSummary.entity_id == asset_id,
        ).execution_options(include_unmatched_completeness=True))
        assert raw_summary.open_gap_count == 2
        audit_target, audit_action = ((asset_id, "asset.updated") if via == "manual"
                                      else (absence_id, "reconciliation.accepted"))
        assert case.user in set(db.scalars(select(AuditEvent.user_id).where(
            AuditEvent.target_id == audit_target, AuditEvent.event_type == audit_action,
        )))

    new = requirement(client, "retirement_model", "model")
    staged = requirement(client, "retirement_description", "description", active=False)
    checked(client.post(policy_path(staged) + "/activate"))
    checked(client.post("/knowledge-completeness/evaluate-batch", json={"limit": 100}))
    for _ in range(2):
        checked(client.post("/discovery/simulate", json={
            "data_source_id": str(source.id), "customer_id": str(case.site.customer_id), "site_id": str(case.site.id),
            "observations": [{"entity_kind": "asset", "external_id": "source-0", "name": "History",
                              "asset_type": "virtual_machine", "facts": {"hostname": "observed-only"}}],
        }))
        checked(client.post(path + "/evaluate-completeness"))
    assert checked(client.get(path))["status"] == "retired"
    assert detail(case, asset_id)["resolved_gaps"] == retired["resolved_gaps"]
    for item in (new, staged):
        assert [row.entity_id for row in stored_gaps(case, item["id"])] == [other]

    checked(client.patch(path, json={"hostname": "known-while-retired"}))
    checked(client.patch(path, json={"status": "active"}))
    restored = detail(case, asset_id)
    assert len(restored["active_gaps"]) == 2
    assert all(row["status"] == "open" and row["id"] not in {gap["id"] for gap in original} for row in restored["active_gaps"])
    assert not any(row["requirement_definition_id"] == hostname["id"] for row in restored["active_gaps"])
