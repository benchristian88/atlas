"""Guided approvals through the real PostgreSQL reconciliation transaction."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, select

from app.models import (
    AccessAssignment, Asset, AuditEvent, KnowledgeAssertion, KnowledgeChange, ReconciliationItem,
)
from app.routes import knowledge
from app.services import icon_provider
from app.services.knowledge_assertions import accept_assertion, record_assertion
from app.services.knowledge_locks import lock_asset_identity_inventory
from tests.fixtures.discovery_inventory import seed_inventory, snapshot
from tests.test_onboarding_discovery_review_postgres import GRANTS, REVIEW, asset, individual, observe, page, review_site, state_at_review
from tests.test_onboarding_integrations_postgres import discovery_history, scope_headers
from tests.test_onboarding_postgres import ENTRY, env, pytestmark

INVENTORY_GRANTS = GRANTS | {"networks.view", "networks.create", "networks.edit"}


def inventory(actor, pair, **params):
    response = actor.client.get(REVIEW + "/inventory", headers=scope_headers(pair), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def prepare(actor, pair, page, *, excluded=(), icons=None):
    return actor.client.post(REVIEW + "/plan", headers=scope_headers(pair), json={
        "version": page["inventory_version"], "group_ids": [group["id"] for group in page["groups"] if group["name"] not in excluded],
        "icons": icons or {},
    })


def execute(actor, pair, plan):
    return actor.client.post(REVIEW + "/execute", headers=scope_headers(pair), json=plan)


def seeded(env, review_site, size=105):
    pair = review_site()
    actor = env.actor(INVENTORY_GRANTS, "site", pair.customer.id, pair.site.id)
    state_at_review(actor, pair)
    with env.sessions.begin() as db:
        seed_inventory(db, pair.customer.id, pair.site.id, actor.id, size=size)
    return actor, pair


def test_large_exact_inventory_one_approval_and_receipt(env, review_site, monkeypatch):
    actor, pair = seeded(env, review_site)
    page = inventory(actor, pair, limit=1)
    assert (page["new_assets"], page["associated_facts"], page["exception_total"]) == (106, 416, 1)
    assert len(page["groups"]) == 108 and len(page["items"]) == 1
    assert sum(row["entity_type"] == "network" for row in page["groups"]) == 2
    names = {group["name"]: group for group in page["groups"]}
    offered = {name: group["items"][0]["icon_suggestion"]["id"] for name, group in names.items()
               if group["items"][0]["icon_suggestion"]}
    assert offered == {"AdGuardHome-02": "adguard-home", "HassIO": "home-assistant", "NetBox-101": "netbox", "Immich": "immich"}
    icons = {names[name]["items"][0]["id"]: offered[name] for name in ("AdGuardHome-02", "NetBox-101")}
    assert prepare(actor, pair, page, icons={names["Immich"]["items"][0]["id"]: "netbox"}).status_code == 409
    # The preview endpoint can fail independently of approval or canonical icon storage.
    from app.services import icon_previews
    monkeypatch.setattr(icon_previews.cache, "get", lambda *args: None)
    assert actor.client.get("/api/assets/icon-provider/preview/adguard-home").status_code == 503

    reviewed = prepare(actor, pair, page, excluded={"Immich"}, icons=icons)
    assert reviewed.status_code == 200, reviewed.text
    plan = reviewed.json()
    planned = {item["id"] for item in plan["items"]}
    assert len(planned) == 519
    assert len([row for row in plan["items"] if row["action"] == "create_interface" and len(row["references"]) == 2]) == 103
    assert execute(actor, pair, {**plan, "items": plan["items"][:-1]}).status_code == 409
    later = observe(env.actor(GRANTS), pair, asset("Later discovery"))["reconciliation_items"][0]["id"]
    result = execute(actor, pair, plan)
    assert result.status_code == 200, result.text
    outcome = result.json()
    assert {row["id"] for row in outcome["accepted"]} == planned
    assert outcome["icons_applied"] == 2
    assert all(not outcome[key] for key in ("already_resolved", "blocked", "failed"))
    assert execute(actor, pair, plan).json() == outcome
    with env.sessions() as db:
        state = snapshot(db, pair.site.id)
        assert len(state["assets"]) == 105
        assert state["networks"] == 2 and state["interfaces"] == state["relationships"] == 103
        assert set(state["assets"]) >= {"AdGuardHome-02", "HassIO", "NetBox-101", "Jellyfin production"}
        assert "Immich" not in state["assets"] and "Later discovery" not in state["assets"]
        assert state["assets"]["AdGuardHome-02"].endswith("/adguard-home.webp")
        assert state["assets"]["NetBox-101"].endswith("/netbox.webp")
        assert state["assets"]["HassIO"] is state["assets"]["Jellyfin production"] is None
        assert state["proposals"][later] == "open"
        assert {identifier for identifier, status in state["proposals"].items() if status == "accepted"} == planned
        assert state["decision_audits"] == 519 and state["inventory_receipts"] == 1
        decided = select(ReconciliationItem).where(ReconciliationItem.site_id == pair.site.id, ReconciliationItem.status == "accepted")
        for item in db.scalars(decided):
            claim = db.get(KnowledgeAssertion, item.assertion_id)
            assert item.decided_by_user_id == claim.accepted_by_user_id == actor.id
            assert claim.is_accepted
        assert db.scalar(select(func.count()).select_from(KnowledgeChange).where(
            KnowledgeChange.site_id == pair.site.id, KnowledgeChange.actor_user_id == actor.id,
            KnowledgeChange.change_type.in_(["entity_accepted", "relationship_added", "fact_changed", "assertion_confirmed"]),
        )) == 519
        audits = db.scalars(select(AuditEvent).where(AuditEvent.site_id == pair.site.id,
            AuditEvent.event_type == "reconciliation.accepted"))
        assert {audit.metadata_["approved_icon_provider_id"] for audit in audits
                if "approved_icon_provider_id" in audit.metadata_} == set(icons.values())


def test_dependencies_of_deselected_and_changed_proposals_stay_open(env, review_site):
    actor, pair = seeded(env, review_site, size=6)
    page = inventory(actor, pair)
    initial = prepare(actor, pair, page, excluded={"Homelab DMZ"}).json()
    plan_ids = {row["id"] for row in initial["items"]}
    dmz = next(group for group in page["groups"] if group["name"] == "Homelab DMZ")
    for group in page["groups"]:
        for row in group["items"]:
            if any(ref["prerequisite_id"] == dmz["items"][0]["id"] for ref in row["references"]):
                assert row["id"] not in plan_ids
    host = next(row for row in initial["items"] if row["action"] == "create_asset" and any(
        ref["prerequisite_id"] == row["id"] and ref["name"] == "Lab hypervisor"
        for dependent in initial["items"] for ref in dependent["references"]))
    with env.sessions.begin() as db:
        row = db.get(ReconciliationItem, UUID(host["id"]))
        row.observed_value_json = {**row.observed_value_json, "name": "Updated hypervisor"}
    assert prepare(actor, pair, page, excluded={"Homelab DMZ"}).status_code == 409
    result = execute(actor, pair, initial).json()
    assert [row["id"] for row in result["failed"]] == [host["id"]]
    assert len(result["blocked"]) == 5
    assert all("Lab hypervisor" in row["reason"] for row in result["blocked"])
    with env.sessions() as db:
        state = snapshot(db, pair.site.id)
        assert state["networks"] == 1 and state["relationships"] == 0
        assert state["assets"].get("AdGuardHome-02") is None
        assert "Lab hypervisor" not in state["assets"] and "Updated hypervisor" not in state["assets"]
        assert {identifier for identifier, status in state["proposals"].items() if status == "accepted"} == {
            row["id"] for row in result["accepted"]
        }


def test_scope_withdrawal_rollback_and_concurrent_retry(env, review_site, monkeypatch):
    actor, pair = seeded(env, review_site, size=4)
    other = review_site(customer=pair.customer)
    other_actor = env.actor(INVENTORY_GRANTS)
    page = inventory(actor, pair)
    plan = prepare(actor, pair, page).json()
    viewer = env.actor(ENTRY, "site", pair.customer.id, pair.site.id)
    invisible = inventory(viewer, pair)
    assert not invisible["groups"] and not invisible["items"] and invisible["summary"]["eligible"] is None
    assert inventory(other_actor, other)["groups"] == []
    assert execute(other_actor, other, plan).status_code == 409
    assert execute(other_actor, pair, plan).status_code == 409
    assert execute(actor, other, plan).status_code in {403, 404}

    original_commit = knowledge.commit
    with monkeypatch.context() as patch:
        def interrupted(db, operation):
            if operation == "Discovery inventory approval":
                raise HTTPException(503, "Simulated interruption before commit")
            return original_commit(db, operation)
        patch.setattr(knowledge, "commit", interrupted)
        assert execute(actor, pair, plan).status_code == 503
    with env.sessions() as db:
        assert snapshot(db, pair.site.id)["decision_audits"] == 0

    started = Event()
    original_lock = knowledge.lock_asset_identity_inventory
    with monkeypatch.context() as patch, env.sessions() as gate:
        lock_asset_identity_inventory(gate, pair.site.id, exclusive=True)

        def wait_for_unlock(*args, **kwargs):
            started.set()
            return original_lock(*args, **kwargs)

        patch.setattr(knowledge, "lock_asset_identity_inventory", wait_for_unlock)
        with ThreadPoolExecutor() as pool:
            waiting = pool.submit(execute, actor, pair, plan)
            try:
                assert started.wait(5)
                with env.sessions.begin() as db:
                    db.execute(delete(AccessAssignment).where(AccessAssignment.user_id == actor.id))
            finally:
                gate.rollback()
            assert waiting.result(timeout=10).status_code in {403, 404}

    latest = inventory(other_actor, pair)
    retry_plan = prepare(other_actor, pair, latest).json()
    with ThreadPoolExecutor(2) as pool:
        first, second = [future.result() for future in (
            pool.submit(execute, other_actor, pair, retry_plan), pool.submit(execute, other_actor, pair, retry_plan),
        )]
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert first.json() == second.json()
    with env.sessions() as db:
        assert snapshot(db, pair.site.id)["inventory_receipts"] == 1
        assert snapshot(db, pair.site.id)["decision_audits"] == len(retry_plan["items"])


def test_existing_association_is_explicit_and_never_overwrites_icon_or_claim(env, review_site):
    pair = review_site()
    actor = env.actor(INVENTORY_GRANTS)
    state_at_review(actor, pair)
    rid = observe(actor, pair, asset("AdGuard Home", external="source-1"))["reconciliation_items"][0]["id"]
    original = inventory(actor, pair)
    old_plan = prepare(actor, pair, original).json()
    with env.sessions.begin() as db:
        recorded_icon = icon_provider.index().source(icon_provider.index().icons["jellyfin"])
        existing = Asset(workspace_id=pair.customer.workspace_id, customer_id=pair.customer.id, site_id=pair.site.id,
                         name="AdGuard Home", asset_type="virtual_machine", icon_url=recorded_icon)
        db.add(existing)
        db.flush()
        identifier = existing.id
    assert execute(actor, pair, old_plan).json()["failed"][0]["id"] == rid
    reviewed = inventory(actor, pair)
    [group] = reviewed["groups"]
    [entry] = group["items"]
    assert entry["target_asset_id"] == str(identifier) and entry["target_asset_name"] == existing.name
    assert entry["icon_suggestion"] is None
    assert prepare(actor, pair, reviewed, icons={rid: "adguard-home"}).status_code == 409
    plan = prepare(actor, pair, reviewed).json()
    with env.sessions.begin() as db:
        proposal = db.get(ReconciliationItem, UUID(rid))
        source = db.get(KnowledgeAssertion, proposal.assertion_id).data_source_id
        claim, _ = record_assertion(db, customer_id=pair.customer.id, site_id=pair.site.id, data_source_id=source,
            subject_type="asset", subject_id=identifier, subject_external_id="existing", predicate="name",
            value="Previously accepted name", truth_classification="declared", observed_at=datetime.now(timezone.utc))
        accept_assertion(db, claim, user_id=actor.id)
        preserved = claim.id
    failed = execute(actor, pair, plan).json()
    assert "replace accepted" in failed["failed"][0]["reason"]
    with env.sessions() as db:
        assert db.get(KnowledgeAssertion, preserved).is_accepted
        assert db.get(Asset, identifier).icon_url == recorded_icon
        assert db.get(ReconciliationItem, UUID(rid)).status == "open"

    second = observe(actor, pair, asset("NetBox", external="source-2"))["reconciliation_items"][0]["id"]
    with env.sessions.begin() as db:
        legacy = Asset(workspace_id=pair.customer.workspace_id, customer_id=pair.customer.id, site_id=pair.site.id,
                       name="NetBox", asset_type="virtual_machine", icon_url=recorded_icon)
        db.add(legacy)
        db.flush()
        legacy_id = legacy.id
    next_plan = prepare(actor, pair, inventory(actor, pair)).json()
    assert next_plan["items"][0]["asset_id"] == str(legacy_id)
    associated = execute(actor, pair, next_plan).json()
    assert [row["id"] for row in associated["accepted"]] == [second] and associated["icons_applied"] == 0
    with env.sessions() as db:
        assert db.get(Asset, legacy_id).icon_url == recorded_icon
        assert db.get(ReconciliationItem, UUID(second)).entity_id == legacy_id
        assert len(snapshot(db, pair.site.id)["assets"]) == 2


def test_concurrent_ingestion_keeps_new_proposals_outside_the_receipt(env, review_site, monkeypatch):
    pair = review_site()
    actor, connector = env.actor(INVENTORY_GRANTS), env.actor(GRANTS)
    state_at_review(actor, pair)
    old = observe(connector, pair, asset("Reviewed Asset"))["reconciliation_items"][0]["id"]
    plan = prepare(actor, pair, inventory(actor, pair)).json()
    writing, arriving, allow_commit = Event(), Event(), Event()
    apply, simulate = knowledge._apply_acceptance, knowledge.run_simulation

    def hold(*args, **kwargs):
        target = apply(*args, **kwargs)
        writing.set()
        assert allow_commit.wait(5)
        return target

    def ingest(*args, **kwargs):
        arriving.set()
        return simulate(*args, **kwargs)

    monkeypatch.setattr(knowledge, "_apply_acceptance", hold)
    monkeypatch.setattr(knowledge, "run_simulation", ingest)
    with ThreadPoolExecutor(2) as pool:
        executing = pool.submit(execute, actor, pair, plan)
        try:
            assert writing.wait(5)
            discovery = pool.submit(observe, connector, pair, asset("Arrived during approval"))
            assert arriving.wait(5)
        finally:
            allow_commit.set()
        outcome = executing.result(timeout=15).json()
        new = discovery.result(timeout=15)["reconciliation_items"][0]["id"]
    assert [item["id"] for item in outcome["accepted"]] == [old]
    assert execute(actor, pair, plan).json() == outcome
    with env.sessions() as db:
        state = snapshot(db, pair.site.id)
        assert state["proposals"] == {old: "accepted", new: "open"}
        assert state["decision_audits"] == state["inventory_receipts"] == 1


def test_an_independently_resolved_prerequisite_needs_a_fresh_review(env, review_site):
    actor, pair = seeded(env, review_site, size=3)
    other = env.actor(INVENTORY_GRANTS)
    view = inventory(actor, pair)
    plan = prepare(actor, pair, view).json()
    host = next(row for row in page(other, pair)["items"] if row["entity_name"] == "Lab hypervisor")
    assert individual(other, pair, host).status_code == 200
    result = execute(actor, pair, plan).json()
    assert [row["id"] for row in result["already_resolved"]] == [host["id"]]
    assert len(result["blocked"]) == 2 and all("Lab hypervisor" in row["reason"] for row in result["blocked"])
    with env.sessions() as db:
        state = snapshot(db, pair.site.id)
        assert state["relationships"] == 0
        audit = db.scalars(select(AuditEvent).where(
            AuditEvent.target_id == UUID(host["id"]), AuditEvent.event_type == "reconciliation.accepted",
        )).one()
        assert audit.user_id == other.id
