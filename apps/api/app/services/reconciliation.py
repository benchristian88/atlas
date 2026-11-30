"""Create and decide reconciliation items without bypassing the operational view."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Asset,
    AssetInterface,
    AssetRelationship,
    AssetType,
    Customer,
    DataSource,
    DiscoveryRun,
    KnowledgeAssertion,
    Network,
    ReconciliationItem,
    RelationshipType,
    Site,
    User,
)
from app.services.entity_resolution import (
    AssetResolution,
    ensure_asset_link,
    resolve_asset_identity,
    ensure_technical_link,
    technical_link,
)
from app.services.knowledge_assertions import accept_assertion, confirm, reject
from app.services.knowledge_changes import record_assertion_change
from app.services.proxmox_guest_identity import require_applicable_proposal, require_ordinary_item
from app.services.predicate_definitions import ASSET_FIELD_PREDICATES
from app.services.proxmox_guest_bindings import (
    STALE_PROPOSAL, GuestBindings, historical_relationship_link, recorded_relationship_endpoint,
)
from app.utils.json_values import to_json_value


SAFE_ASSET_FIELDS = {
    "name",
    "asset_type",
    "hostname",
    "status",
    "vendor",
    "model",
    "ip_address",
    "description",
}


def canonical_asset_field(item):
    if item.entity_type != "asset":
        return None
    if item.category == "no_longer_observed":
        return "status"
    observed = item.observed_value_json if isinstance(item.observed_value_json, dict) else {}
    field = observed.get("field")
    if item.category in {"changed", "contradiction"} and isinstance(field, str) and field in SAFE_ASSET_FIELDS:
        return field
    return None


def canonical_asset_snapshot(item, asset):
    """The authorized canonical state reviewed by both presentation and decisions.

    The persisted proposal snapshot remains historical. Never use it as a live
    value or as the predecessor of a newly approved canonical field change.
    Callers serialize decisions by locking/reloading the Asset before using this.
    """
    field = canonical_asset_field(item)
    if (field is None or asset is None
            or (asset.customer_id, asset.site_id) != (item.customer_id, item.site_id)):
        return None
    if item.category == "no_longer_observed":
        return {"status": asset.status}
    return to_json_value({"field": field, "value": getattr(asset, field)})


class RelationshipResolutionError(Exception):
    def __init__(self, payload: dict[str, Any]):
        super().__init__(payload["detail"])
        self.payload = payload


def _uuid_value(value: Any) -> uuid.UUID | None:
    if value is None or isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def create_item(
    db: Session,
    *,
    assertion: KnowledgeAssertion,
    category: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    current_value: Any,
    observed_value: Any,
    recommended_action: str,
    candidate_external_id: str | None = None,
) -> tuple[ReconciliationItem, bool]:
    existing = db.scalar(
        select(ReconciliationItem).where(
            ReconciliationItem.assertion_id == assertion.id,
            ReconciliationItem.status.in_(("open", "deferred")),
        )
    )
    if existing is not None:
        return existing, False
    item = ReconciliationItem(
        customer_id=assertion.customer_id,
        site_id=assertion.site_id,
        category=category,
        status="open",
        entity_type=entity_type,
        entity_id=entity_id,
        candidate_external_id=candidate_external_id,
        assertion_id=assertion.id,
        current_value_json=to_json_value(current_value),
        observed_value_json=to_json_value(observed_value),
        recommended_action=recommended_action,
    )
    if canonical_asset_field(item) and category in {"changed", "contradiction"}:
        identifier = entity_id or assertion.subject_id
        asset = db.get(Asset, identifier) if identifier else None
        if (canonical_asset_snapshot(item, asset) is not None and asset.updated_at is not None
                and isinstance(item.current_value_json, dict)):
            # A legacy versionless decision needs the exact original canonical
            # epoch, not updated_at > created_at: PostgreSQL now() is transaction
            # start and concurrent PATCH transactions may predate this proposal.
            item.current_value_json = {**item.current_value_json,
                "_canonical_updated_at": to_json_value(asset.updated_at)}
    db.add(item)
    db.flush()
    return item, True


def _active_asset_type(db: Session, key: str) -> None:
    asset_type = db.scalar(select(AssetType).where(AssetType.key == key))
    if asset_type is None or not asset_type.active:
        raise HTTPException(status_code=422, detail=f"Asset type '{key}' is not active")


def _create_interfaces(db: Session, asset: Asset, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        network = None
        network_name = row.get("network_name")
        if network_name:
            network = db.scalar(
                select(Network).where(
                    Network.customer_id == asset.customer_id,
                    Network.site_id == asset.site_id,
                    Network.name == network_name,
                )
            )
        db.add(
            AssetInterface(
                asset_id=asset.id,
                network_id=network.id if network else None,
                name=row["name"],
                ip_address=row.get("ip_address"),
                mac_address=row.get("mac_address"),
                is_primary=bool(row.get("is_primary")),
                notes=(None if network or not network_name else f"Observed network: {network_name}"),
            )
        )


def _assertion_for_item(db: Session, item: ReconciliationItem) -> KnowledgeAssertion:
    assertion = db.get(KnowledgeAssertion, item.assertion_id)
    if assertion is None:
        raise HTTPException(status_code=409, detail="The source assertion no longer exists")
    return assertion


def _current_link_assertion(db, item):
    assertion = _assertion_for_item(db, item)
    if ((assertion.customer_id, assertion.site_id) != (item.customer_id, item.site_id)
            or assertion.subject_type != item.entity_type
            or not item.candidate_external_id
            or assertion.subject_external_id != item.candidate_external_id):
        raise HTTPException(409, "The source identity context does not match")
    if assertion.retracted_at or assertion.superseded_by_id or assertion.is_source_current is False:
        raise HTTPException(409, "This proposal is stale; review the latest observation")
    return assertion


def technical_configuration(target):
    """Accepted values for review; canonical IDs are never source bridge names."""
    fields = (["name", "network_type", "vlan_id", "cidr", "gateway"] if isinstance(target, Network)
              else ["name", "asset_id", "network_id", "ip_address", "mac_address", "is_primary"])
    return to_json_value({field: getattr(target, field) for field in fields})


def interface_configuration_fields(value, *, asset_id, network_id):
    """Canonical apply/preview fields; caller supplies resolved or retained IDs.

    AIP accepts a nonempty reference or omission, never explicit null. Older
    Atlas configuration assertions normalize omission to None; neither stored
    representation is an instruction to clear an operator's Network assignment.
    """
    return {**{name: value.get(name) for name in ["name", "ip_address", "mac_address", "is_primary"]},
            "asset_id": asset_id, "network_id": network_id}


def _attach_external_identity(
    db: Session,
    *,
    item: ReconciliationItem,
    assertion: KnowledgeAssertion,
    asset: Asset,
) -> None:
    if assertion.data_source_id is None or not item.candidate_external_id:
        raise HTTPException(status_code=409, detail="The discovered identity is incomplete")
    ensure_asset_link(
        db,
        data_source_id=assertion.data_source_id,
        asset=asset,
        external_id=item.candidate_external_id,
        external_type=(item.observed_value_json or {}).get("asset_type"),
        observed_at=assertion.last_observed_at,
    )
    bindings = GuestBindings.for_scope(db, item, assertion.data_source_id)
    for related_assertion in db.scalars(
        select(KnowledgeAssertion).where(
            KnowledgeAssertion.customer_id == item.customer_id,
            KnowledgeAssertion.site_id == item.site_id,
            KnowledgeAssertion.data_source_id == assertion.data_source_id,
            KnowledgeAssertion.subject_type == "asset",
            KnowledgeAssertion.subject_external_id == item.candidate_external_id,
            KnowledgeAssertion.is_source_current.is_(True),
        )
    ):
        if not bindings or (related_assertion.subject_id is None and not bindings.stale(related_assertion)):
            related_assertion.subject_id = asset.id
    for object_assertion in db.scalars(
        select(KnowledgeAssertion).where(
            KnowledgeAssertion.customer_id == item.customer_id,
            KnowledgeAssertion.site_id == item.site_id,
            KnowledgeAssertion.data_source_id == assertion.data_source_id,
            KnowledgeAssertion.object_type == "asset",
            KnowledgeAssertion.object_external_id == item.candidate_external_id,
            KnowledgeAssertion.is_source_current.is_(True),
        )
    ):
        if not bindings or (object_assertion.object_id is None and not bindings.stale(object_assertion)):
            object_assertion.object_id = asset.id
    item.entity_id = asset.id


def construct_discovered_asset(db, customer, site, external_id, value, *, icon_url=None):
    """Construct an Asset without resolving aliases or applying optional associations."""
    _active_asset_type(db, value["asset_type"])
    facts = value.get("facts") or {}
    asset = Asset(
        workspace_id=customer.workspace_id,
        customer_id=customer.id,
        site_id=site.id,
        source_integration_id=None,
        external_id=external_id,
        name=value["name"],
        asset_type=value["asset_type"],
        icon_url=icon_url,
        hostname=facts.get("hostname"),
        status=facts.get("status") or "active",
        vendor=facts.get("vendor"),
        model=facts.get("model"),
        ip_address=facts.get("ip_address"),
        description=facts.get("description"),
        source="discovery",
        metadata_={"knowledge_source": "reconciliation"},
        first_seen_at=datetime.now(timezone.utc),
        last_seen_at=datetime.now(timezone.utc),
    )
    db.add(asset)
    db.flush()
    return asset


def resolve_asset_proposal(db, item, assertion, *, persist_link=False, inventory=None):
    """Use one resolver for the reviewed outcome and canonical application."""
    if assertion.data_source_id is None or not item.candidate_external_id:
        raise HTTPException(status_code=409, detail="The discovered identity is incomplete")
    value = dict(item.observed_value_json or {})
    return resolve_asset_identity(
        db,
        data_source_id=assertion.data_source_id,
        customer_id=item.customer_id,
        site_id=item.site_id,
        external_id=item.candidate_external_id,
        name=value.get("name"),
        asset_type=value.get("asset_type"),
        hostname=(value.get("facts") or {}).get("hostname"),
        observed_at=assertion.last_observed_at,
        persist_link=persist_link,
        inventory=inventory,
    )


def _accept_new_asset(db: Session, item: ReconciliationItem, *, icon_url: str | None = None) -> Asset:
    value = dict(item.observed_value_json or {})
    site = db.get(Site, item.site_id) if item.site_id else None
    customer = db.get(Customer, item.customer_id)
    if customer is None or site is None or site.customer_id != customer.id:
        raise HTTPException(status_code=409, detail="A valid customer and site are required")
    assertion = _assertion_for_item(db, item)
    resolution = resolve_asset_proposal(db, item, assertion, persist_link=icon_url is None)
    if resolution.asset is not None:
        if icon_url is not None:
            raise HTTPException(409, "This proposal now matches an existing Asset; review it again")
        _attach_external_identity(
            db, item=item, assertion=assertion, asset=resolution.asset
        )
        return resolution.asset
    if resolution.status == "possible_duplicate":
        raise HTTPException(
            status_code=409,
            detail="Multiple existing assets match; link the intended asset explicitly",
        )
    asset = construct_discovered_asset(db, customer, site, item.candidate_external_id, value, icon_url=icon_url)
    _create_interfaces(db, asset, value.get("interfaces") or [])
    _attach_external_identity(db, item=item, assertion=assertion, asset=asset)
    bindings = GuestBindings.for_scope(db, item, assertion.data_source_id)
    for related, claim in db.execute(
        select(ReconciliationItem, KnowledgeAssertion).where(
            ReconciliationItem.customer_id == item.customer_id,
            ReconciliationItem.site_id == item.site_id,
            ReconciliationItem.entity_type == "asset",
            ReconciliationItem.candidate_external_id == item.candidate_external_id,
            ReconciliationItem.entity_id.is_(None),
        ).join(KnowledgeAssertion, KnowledgeAssertion.id == ReconciliationItem.assertion_id).where(
            KnowledgeAssertion.data_source_id == assertion.data_source_id)
    ):
        if not bindings or not bindings.stale(claim, item=related):
            related.entity_id = asset.id
    return asset


def _accept_changed_fact(db: Session, item: ReconciliationItem) -> tuple[Asset, Any]:
    assertion = _assertion_for_item(db, item)
    identifier = item.entity_id or assertion.subject_id
    if identifier is None and assertion.data_source_id:
        link = technical_link(db, data_source_id=assertion.data_source_id,
            customer_id=item.customer_id, site_id=item.site_id, entity_type="asset",
            external_id=assertion.subject_external_id or item.candidate_external_id)
        identifier = link.entity_id if link else None
    asset = db.get(Asset, identifier, with_for_update=True) if identifier else None
    if asset is None:
        raise HTTPException(status_code=409, detail="The target asset no longer exists")
    if (asset.customer_id, asset.site_id) != (item.customer_id, item.site_id):
        raise HTTPException(409, "The target asset is outside this reconciliation context")
    item.entity_id = assertion.subject_id = asset.id
    value = dict(item.observed_value_json or {})
    field = value.get("field")
    if assertion.fact_metadata is not None and field == assertion.predicate and "." in field:
        # Accepted namespaced facts live in the existing assertion knowledge
        # model. They are never aliases for canonical Asset columns.
        return asset, item.current_value_json
    if field not in SAFE_ASSET_FIELDS:
        raise HTTPException(status_code=422, detail="This fact cannot be applied automatically")
    if field == "asset_type":
        _active_asset_type(db, value.get("value"))
    previous = canonical_asset_snapshot(item, asset)
    setattr(asset, field, value.get("value"))
    asset.last_seen_at = datetime.now(timezone.utc)
    return asset, previous


def _accept_matching_asset_assertions(
    db: Session,
    *,
    asset: Asset,
    source_assertion: KnowledgeAssertion,
    user_id: uuid.UUID,
    accepted_at: datetime,
) -> None:
    """Accept all reconciled scalar observations represented by a new asset."""
    bindings = GuestBindings.for_scope(db, source_assertion, source_assertion.data_source_id)

    for candidate in db.scalars(
        select(KnowledgeAssertion).where(
            KnowledgeAssertion.subject_type == "asset",
            KnowledgeAssertion.subject_id == asset.id,
            KnowledgeAssertion.data_source_id == source_assertion.data_source_id,
            KnowledgeAssertion.is_source_current.is_(True),
            KnowledgeAssertion.predicate.in_(ASSET_FIELD_PREDICATES),
        )
    ):
        if bindings and bindings.stale(candidate):
            continue
        # An independent reconciliation proposal always needs its own decision.
        if db.scalar(select(ReconciliationItem).where(ReconciliationItem.assertion_id == candidate.id)) is not None:
            continue
        if getattr(asset, candidate.predicate, None) == candidate.value_json:
            accept_assertion(
                db,
                candidate,
                user_id=user_id,
                accepted_at=accepted_at,
            )


def _accept_absence(
    db: Session,
    item: ReconciliationItem,
    *,
    disposition: str | None,
    reason: str | None,
    exception_review_at: datetime | None,
    actor_user_id: uuid.UUID,
) -> Asset:
    asset = db.get(Asset, item.entity_id) if item.entity_id else None
    if asset is None:
        raise HTTPException(status_code=409, detail="The target asset no longer exists")
    if (asset.customer_id, asset.site_id) != (item.customer_id, item.site_id):
        raise HTTPException(409, "The target asset is outside this reconciliation context")
    disposition = disposition or "mark_missing"
    status_by_disposition = {
        "mark_missing": "missing",
        "mark_inactive": "inactive",
        "mark_retired": "retired",
        "retire": "retired",
        "keep_active": asset.status,
        "exception": asset.status,
    }
    if disposition not in status_by_disposition:
        raise HTTPException(status_code=422, detail="Unsupported absence disposition")
    previous_status = asset.status
    asset.status = status_by_disposition[disposition]
    assertion = _assertion_for_item(db, item)
    change_assertion = assertion
    if disposition not in {"keep_active", "exception"}:
        # This is a new, explicit operator declaration, not a discovered status
        # or a rewrite of the prior manual assertion. Normal replacement retains
        # the old declaration and records its independent acceptance lineage.
        from app.services.data_sources import manual_inventory_source
        from app.services.knowledge_assertions import record_assertion
        source = manual_inventory_source(db, asset.customer_id, asset.site_id)
        change_assertion, _ = record_assertion(db, customer_id=asset.customer_id,
            site_id=asset.site_id, subject_type="asset", subject_id=asset.id,
            predicate="status", value=asset.status, truth_classification="declared", data_source_id=source.id)
        accept_assertion(db, change_assertion, user_id=actor_user_id)
    item.decision_reason = reason or {
        "mark_missing": "Marked missing after complete discovery snapshot",
        "mark_inactive": "Marked inactive after complete discovery snapshot",
        "mark_retired": "Retired after complete discovery snapshot",
        "retire": "Retired after complete discovery snapshot",
        "keep_active": "Kept the existing status despite not being observed",
        "exception": "Exception recorded for the missing observation",
    }[disposition]
    if disposition == "exception":
        item.status = "exception"
        current = dict(item.current_value_json or {})
        current["exception_review_at"] = exception_review_at
        current["disposition"] = disposition
        item.current_value_json = to_json_value(current)
    record_assertion_change(
        db,
        assertion=change_assertion,
        item=item,
        change_type=("exception_recorded" if disposition == "exception" else "lifecycle_changed"),
        entity_name=asset.name,
        summary=(
            f"Recorded a no-longer-observed exception for {asset.name}"
            if disposition == "exception"
            else f"Retained {asset.name}'s {asset.status} status after absence review"
            if disposition == "keep_active"
            else f"{asset.name}: {previous_status} → {asset.status}"
        ),
        actor_user_id=actor_user_id,
        previous_value=previous_status,
        new_value=asset.status,
        metadata={"disposition": disposition, "exception_review_at": exception_review_at,
                  "origin": "absence_review", "observation_assertion_id": assertion.id},
        occurred_at=datetime.now(timezone.utc),
    )
    return asset


def _pending_resolution_status(
    db: Session,
    *,
    item: ReconciliationItem,
    assertion: KnowledgeAssertion,
    external_id: str,
) -> str:
    pending = db.scalar(
        select(ReconciliationItem)
        .join(KnowledgeAssertion, KnowledgeAssertion.id == ReconciliationItem.assertion_id)
        .where(
            ReconciliationItem.customer_id == item.customer_id,
            ReconciliationItem.site_id == item.site_id,
            ReconciliationItem.entity_type == "asset",
            ReconciliationItem.candidate_external_id == external_id,
            ReconciliationItem.status.in_(("open", "deferred")),
            KnowledgeAssertion.data_source_id == assertion.data_source_id,
        )
    )
    if pending is None:
        return "unresolved"
    if pending.category == "possible_duplicate":
        return "possible_duplicate"
    return "pending_asset_acceptance"


def relationship_resolution(
    db: Session, item: ReconciliationItem, *, persist_links: bool = True, refresh: bool = False,
    bindings: GuestBindings | None = None, principal=None,
) -> dict[str, Any]:
    assertion = _assertion_for_item(db, item)
    value = dict(item.observed_value_json or {})
    historical = bindings is not None and not persist_links and not refresh
    original_run = db.get(DiscoveryRun, assertion.discovery_run_id) if assertion.identity_epoch and assertion.discovery_run_id else None
    released = original_run is not None and assertion.identity_epoch > original_run.identity_epoch
    source_external_id = value.get("source_external_id")
    target_external_id = value.get("target_external_id")
    if historical:
        source_external_id = assertion.subject_external_id or source_external_id
        target_external_id = assertion.object_external_id or target_external_id
    elif assertion.data_source_id is None or not source_external_id or not target_external_id:
        return {
            **value,
            "source_external_id": source_external_id,
            "target_external_id": target_external_id,
            "source_resolution_status": "unresolved",
            "target_resolution_status": "unresolved",
            "blocked_reason": "Relationship assertion is missing source identity information",
            "current_relationship_id": None,
        }

    def resolve(external_id, side) -> AssetResolution:
        if historical:
            identifier = recorded_relationship_endpoint(assertion, value, side)
            if identifier is None:
                link = historical_relationship_link(
                    db, assertion, bindings.links.get(("asset", external_id), ()), proxmox=True)
                identifier = link.entity_id if link else None
            asset = db.get(Asset, identifier) if identifier else None
            if (asset and (asset.customer_id, asset.site_id) == (item.customer_id, item.site_id)
                    and (principal is None or principal.can("assets.view", asset.customer_id, asset.site_id))):
                return AssetResolution("resolved_link", asset)
            return AssetResolution("unresolved")
        result = resolve_asset_identity(
            db,
            data_source_id=assertion.data_source_id,
            customer_id=item.customer_id,
            site_id=item.site_id,
            external_id=external_id,
            allow_external_name_hint=not released,
            observed_at=assertion.last_observed_at,
            persist_link=persist_links,
        )
        if result.asset is None and result.status == "unresolved":
            result.status = _pending_resolution_status(
                db,
                item=item,
                assertion=assertion,
                external_id=external_id,
            )
        return result

    source = resolve(source_external_id, "source")
    target = resolve(target_external_id, "target")
    current = None
    if source.asset is not None and target.asset is not None:
        current = db.scalar(
            select(AssetRelationship).where(
                AssetRelationship.source_asset_id == source.asset.id,
                AssetRelationship.target_asset_id == target.asset.id,
                AssetRelationship.relationship_type == value.get("relationship_type"),
            )
        )
        if current is None:
            competing = list(
                db.scalars(
                    select(AssetRelationship).where(
                        AssetRelationship.source_asset_id == source.asset.id,
                        AssetRelationship.target_asset_id == target.asset.id,
                    )
                )
            )
            if len(competing) == 1:
                current = competing[0]
        if persist_links or refresh:
            assertion.subject_id = source.asset.id
            assertion.object_id = target.asset.id
    unresolved = []
    if source.asset is None:
        unresolved.append(f"source {source_external_id} ({source.status})")
    if target.asset is None:
        unresolved.append(f"target {target_external_id} ({target.status})")
    result = {
        **value,
        "source_external_id": source_external_id,
        "target_external_id": target_external_id,
        "resolved_source_asset_id": source.asset.id if source.asset else None,
        "resolved_target_asset_id": target.asset.id if target.asset else None,
        "resolved_source_name": source.asset.name if source.asset else None,
        "resolved_target_name": target.asset.name if target.asset else None,
        "source_resolution_status": source.status,
        "target_resolution_status": target.status,
        "blocked_reason": (
            f"Unresolved relationship endpoint: {', '.join(unresolved)}"
            if unresolved
            else None
        ),
        "current_relationship_id": current.id if current else None,
    }
    safe_result = to_json_value(result)
    if not persist_links and not refresh:
        return safe_result
    item.observed_value_json = safe_result
    item.current_value_json = to_json_value(
        {
            "relationship_id": current.id,
            "source_asset_id": source.asset.id,
            "source_name": source.asset.name,
            "relationship_type": current.relationship_type,
            "target_asset_id": target.asset.id,
            "target_name": target.asset.name,
        }
        if current
        else "No current relationship"
    )
    return safe_result


def _accept_relationship(db: Session, item: ReconciliationItem) -> AssetRelationship:
    value = relationship_resolution(db, item)
    source = db.get(Asset, _uuid_value(value.get("resolved_source_asset_id")))
    target = db.get(Asset, _uuid_value(value.get("resolved_target_asset_id")))
    if source is None or target is None:
        raise RelationshipResolutionError(
            {
                "detail": "Relationship endpoints are unresolved",
                "source_status": value.get("source_resolution_status"),
                "target_status": value.get("target_resolution_status"),
                "source_external_id": value.get("source_external_id"),
                "target_external_id": value.get("target_external_id"),
                "blocked_reason": value.get("blocked_reason"),
            }
        )
    key = value.get("relationship_type")
    relationship_type = db.scalar(select(RelationshipType).where(RelationshipType.key == key))
    if relationship_type is None or not relationship_type.active:
        raise HTTPException(status_code=422, detail=f"Relationship type '{key}' is not active")
    allowed_sources = relationship_type.allowed_source_asset_type_keys or []
    allowed_targets = relationship_type.allowed_target_asset_type_keys or []
    if allowed_sources and source.asset_type not in allowed_sources:
        raise HTTPException(status_code=422, detail="Relationship type does not allow the source asset type")
    if allowed_targets and target.asset_type not in allowed_targets:
        raise HTTPException(status_code=422, detail="Relationship type does not allow the target asset type")
    existing = db.scalar(
        select(AssetRelationship).where(
            AssetRelationship.source_asset_id == source.id,
            AssetRelationship.target_asset_id == target.id,
            AssetRelationship.relationship_type == key,
        )
    )
    if existing is not None:
        item.entity_id = existing.id
        return existing
    current_relationship_id = _uuid_value(value.get("current_relationship_id"))
    if item.category == "contradiction" and current_relationship_id:
        current = db.get(AssetRelationship, current_relationship_id)
        if (
            current is not None
            and current.source_asset_id == source.id
            and current.target_asset_id == target.id
        ):
            current.relationship_type = key
            current.notes = "Updated from accepted discovered knowledge"
            item.entity_id = current.id
            return current
    relationship = AssetRelationship(
        source_asset_id=source.id,
        target_asset_id=target.id,
        customer_id=source.customer_id,
        site_id=source.site_id,
        relationship_type=key,
        legacy_cross_context=False,
        notes="Accepted from discovered knowledge",
        metadata_={"knowledge_source": "reconciliation"},
    )
    db.add(relationship)
    db.flush()
    item.entity_id = relationship.id
    return relationship


def accept_item(
    db: Session,
    item: ReconciliationItem,
    user: User,
    *,
    disposition: str | None = None,
    reason: str | None = None,
    exception_review_at: datetime | None = None,
    new_asset_icon_url: str | None = None,
) -> object:
    if item.status not in {"open", "deferred"}:
        raise HTTPException(status_code=409, detail="This item has already been decided")
    assertion = _assertion_for_item(db, item)
    if (assertion.customer_id, assertion.site_id) != (item.customer_id, item.site_id):
        raise HTTPException(409, "The source assertion context does not match")
    require_applicable_proposal(db, item, assertion)
    if assertion.retracted_at or assertion.superseded_by_id or assertion.is_source_current is False:
        raise HTTPException(409, "This proposal is stale; review the latest observation")
    previous_value = item.current_value_json
    if item.entity_type in {"network", "asset_interface"}:
        result, previous_value = _accept_technical(db, item, assertion)
    elif item.entity_type == "asset" and item.category in {"newly_discovered", "possible_duplicate"}:
        result = _accept_new_asset(db, item, icon_url=new_asset_icon_url)
    elif item.entity_type == "asset" and item.category in {"changed", "contradiction"}:
        result, previous_value = _accept_changed_fact(db, item)
    elif item.entity_type == "asset_relationship":
        result = _accept_relationship(db, item)
    elif item.entity_type == "asset" and item.category == "no_longer_observed":
        result = _accept_absence(
            db,
            item,
            disposition=disposition,
            reason=reason,
            exception_review_at=exception_review_at,
            actor_user_id=user.id,
        )
    else:
        raise HTTPException(status_code=422, detail="This item cannot be applied automatically")
    if item.status != "exception":
        item.status = "accepted"
    item.decision_reason = item.decision_reason or reason
    item.decided_by_user_id = user.id
    item.decided_at = datetime.now(timezone.utc)
    confirm(assertion)
    if item.category != "no_longer_observed":
        accept_assertion(db, assertion, user_id=user.id, accepted_at=item.decided_at)
    if (
        item.entity_type == "asset"
        and item.category in {"newly_discovered", "possible_duplicate"}
        and isinstance(result, Asset)
    ):
        _accept_matching_asset_assertions(
            db,
            asset=result,
            source_assertion=assertion,
            user_id=user.id,
            accepted_at=item.decided_at,
        )
    if item.category != "no_longer_observed":
        name = getattr(result, "name", None) or item.candidate_external_id or item.entity_type
        new_value = canonical_asset_snapshot(item, result) if isinstance(result, Asset) else None
        if item.entity_type == "asset_interface" and assertion.predicate == "configuration" and assertion.fact_metadata is None:
            new_value = technical_configuration(result)
        if new_value is None:
            new_value = item.observed_value_json
        change_type = (
            "relationship_added"
            if item.entity_type == "asset_relationship"
            else "entity_accepted"
            if item.category in {"newly_discovered", "possible_duplicate"}
            else "fact_changed"
        )
        comparison_value = new_value if item.entity_type == "asset_interface" else item.observed_value_json
        if (change_type == "fact_changed" and isinstance(previous_value, dict)
                and previous_value == comparison_value):
            change_type = "assertion_confirmed"
        record_assertion_change(
            db,
            assertion=assertion,
            item=item,
            change_type=change_type,
            entity_name=name,
            summary=f"Accepted {item.category.replace('_', ' ')} for {name}",
            actor_user_id=user.id,
            previous_value=previous_value,
            new_value=new_value,
            occurred_at=item.decided_at,
        )
    return result


def _accept_technical(db, item, assertion):
    source = db.get(DataSource, assertion.data_source_id) if assertion.data_source_id else None
    if source is None or source.customer_id != item.customer_id or source.site_id not in {None, item.site_id}:
        raise HTTPException(409, "The technical source context is unavailable")
    kind = item.entity_type
    link = technical_link(db, data_source_id=source.id, customer_id=item.customer_id, site_id=item.site_id,
        entity_type=kind, external_id=item.candidate_external_id)
    target_id = (link.network_id if kind == "network" else link.interface_id) if link else None
    target = db.get(Network if kind == "network" else AssetInterface, target_id, with_for_update=True) if target_id else None
    previous_value = technical_configuration(target) if kind == "asset_interface" and target is not None and assertion.fact_metadata is None else item.current_value_json
    if target is not None:
        owner = db.get(Asset, target.asset_id) if kind == "asset_interface" else target
        if owner is None or (owner.customer_id, owner.site_id) != (item.customer_id, item.site_id):
            raise HTTPException(409, "The technical source context is unavailable")
    value = assertion.value_json
    if assertion.fact_metadata is not None:
        if target is None:
            raise HTTPException(409, "Accept the technical entity before its source facts")
    elif kind == "network":
        fields = {name: value.get(name) for name in ["name", "network_type", "vlan_id", "cidr", "gateway"]}
        if target is None:
            existing = db.scalar(select(Network).where(Network.customer_id == item.customer_id,
                Network.site_id == item.site_id, Network.name == fields["name"]))
            if existing:
                raise HTTPException(409, "An existing network has this name; explicitly link the source identity before applying changes")
            target = Network(customer_id=item.customer_id, site_id=item.site_id, **fields)
            db.add(target)
            db.flush()
        else:
            for name, field_value in fields.items():
                setattr(target, name, field_value)
    else:
        asset_link = technical_link(db, data_source_id=source.id, customer_id=item.customer_id,
            site_id=item.site_id, entity_type="asset", external_id=value["asset_external_id"])
        if asset_link is None:
            raise HTTPException(409, "Accept or link the source Asset before its interface")
        # The owner lock serializes competing interface-name checks across sources.
        db.get(Asset, asset_link.entity_id, with_for_update=True)
        network_link = technical_link(db, data_source_id=source.id, customer_id=item.customer_id,
            site_id=item.site_id, entity_type="network", external_id=value["network_external_id"]) if value.get("network_external_id") else None
        if value.get("network_external_id") and network_link is None:
            raise HTTPException(409, "Accept or link the source Network before its interface")
        fields = interface_configuration_fields(value, asset_id=asset_link.entity_id,
            network_id=network_link.network_id if network_link else target.network_id if target else None)
        if target is None:
            existing = db.scalar(select(AssetInterface).where(AssetInterface.asset_id == fields["asset_id"], AssetInterface.name == fields["name"]))
            if existing:
                raise HTTPException(409, "An existing interface has this name; explicitly link its source identity before applying changes")
            target = AssetInterface(**fields)
            db.add(target)
            db.flush()
        else:
            if target.asset_id != fields["asset_id"]:
                raise HTTPException(409, "Interface ownership changes require explicit review")
            for name, field_value in fields.items():
                setattr(target, name, field_value)
    ensure_technical_link(db, source=source, target=target, entity_type=kind,
        external_id=item.candidate_external_id, observed_at=assertion.last_observed_at)
    item.entity_id = assertion.subject_id = target.id
    bindings = GuestBindings.for_scope(db, item, assertion.data_source_id)
    for claim in db.scalars(select(KnowledgeAssertion).where(KnowledgeAssertion.data_source_id == source.id,
            KnowledgeAssertion.subject_type == kind, KnowledgeAssertion.subject_external_id == item.candidate_external_id,
            KnowledgeAssertion.customer_id == item.customer_id, KnowledgeAssertion.site_id == item.site_id)):
        if not bindings or (claim.subject_id is None and claim.is_source_current and not bindings.stale(claim)):
            claim.subject_id = target.id
    return target, previous_value


def link_item_to_technical(db, *, item, target, user, reason=None):
    """Explicit source association preserves the manually curated configuration."""
    if item.status not in {"open", "deferred"} or item.category != "newly_discovered":
        raise HTTPException(409, "This technical identity has already been resolved")
    if item.entity_type not in {"network", "asset_interface"}:
        raise HTTPException(422, "This item cannot link a technical identity")
    assertion = _current_link_assertion(db, item)
    require_applicable_proposal(db, item, assertion)
    source = db.get(DataSource, assertion.data_source_id)
    if (source is None or assertion.predicate != "configuration" or assertion.fact_metadata is not None
            or not isinstance(target, Network if item.entity_type == "network" else AssetInterface)):
        raise HTTPException(422, "This item cannot link a technical identity")
    owner = db.get(Asset, target.asset_id) if item.entity_type == "asset_interface" else target
    if owner is None or (owner.customer_id, owner.site_id) != (item.customer_id, item.site_id):
        raise HTTPException(404, "Technical entity not found")
    if item.entity_type == "asset_interface":
        owner = db.get(Asset, target.asset_id)
        value = assertion.value_json
        owner_link = technical_link(db, data_source_id=source.id, customer_id=item.customer_id,
            site_id=item.site_id, entity_type="asset", external_id=value["asset_external_id"])
        if owner is None or owner_link is None or owner_link.entity_id != owner.id:
            raise HTTPException(409, "The source and target interface must have the same accepted Asset owner")
    ensure_technical_link(db, source=source, target=target, entity_type=item.entity_type,
        external_id=item.candidate_external_id, observed_at=assertion.last_observed_at)
    item.entity_id = assertion.subject_id = target.id
    bindings = GuestBindings.for_scope(db, item, assertion.data_source_id)
    for claim in db.scalars(select(KnowledgeAssertion).where(
            KnowledgeAssertion.customer_id == item.customer_id, KnowledgeAssertion.site_id == item.site_id,
            KnowledgeAssertion.data_source_id == source.id, KnowledgeAssertion.subject_type == item.entity_type,
            KnowledgeAssertion.subject_external_id == item.candidate_external_id,
            KnowledgeAssertion.is_source_current.is_(True))):
        if not bindings or (claim.subject_id is None and not bindings.stale(claim)):
            claim.subject_id = target.id
    item.status, item.decision_reason = "accepted", reason or "Linked source identity; accepted configuration retained"
    item.decided_by_user_id, item.decided_at = user.id, datetime.now(timezone.utc)
    # Production disables autoflush. Close the identity review before looking
    # for an open review of this same assertion, within this transaction.
    db.flush()
    # Identity association is not acceptance of the observed configuration.
    record_assertion_change(db, assertion=assertion, item=item, change_type="source_linked",
        entity_name=target.name, summary="Linked technical source identity to " + target.name,
        actor_user_id=user.id, new_value={"entity_id": target.id}, occurred_at=item.decided_at)
    create_item(db, assertion=assertion, category="changed", entity_type=item.entity_type, entity_id=target.id,
        candidate_external_id=item.candidate_external_id, current_value=technical_configuration(target),
        observed_value=assertion.value_json, recommended_action="Review source configuration after linking")
    return target


def link_item_to_asset(
    db: Session,
    *,
    item: ReconciliationItem,
    asset: Asset,
    user: User,
    reason: str | None,
) -> Asset:
    require_ordinary_item(item)
    if item.status not in {"open", "deferred"}:
        raise HTTPException(status_code=409, detail="This item has already been decided")
    if item.entity_type != "asset" or item.category not in {
        "newly_discovered",
        "possible_duplicate",
    }:
        raise HTTPException(status_code=422, detail="This item cannot be linked to an asset")
    if asset.customer_id != item.customer_id or asset.site_id != item.site_id:
        raise HTTPException(status_code=422, detail="The asset must be in the same customer and site")
    assertion = _current_link_assertion(db, item)
    require_applicable_proposal(db, item, assertion)
    _attach_external_identity(db, item=item, assertion=assertion, asset=asset)
    item.status = "accepted"
    item.decision_reason = reason or "Linked discovered identity to existing asset"
    item.decided_by_user_id = user.id
    item.decided_at = datetime.now(timezone.utc)
    db.flush()
    if assertion.predicate == "name" and assertion.value_json != asset.name:
        create_item(db, assertion=assertion, category="changed", entity_type="asset", entity_id=asset.id,
            candidate_external_id=item.candidate_external_id, current_value={"field": "name", "value": asset.name},
            observed_value={"field": "name", "value": assertion.value_json},
            recommended_action="Review source name after linking")
    else:
        confirm(assertion)
        accept_assertion(db, assertion, user_id=user.id, accepted_at=item.decided_at)
    record_assertion_change(
        db,
        assertion=assertion,
        item=item,
        change_type="source_linked",
        entity_name=asset.name,
        summary=f"Linked discovered identity {item.candidate_external_id} to {asset.name}",
        actor_user_id=user.id,
        previous_value=None,
        new_value={"asset_id": asset.id, "external_id": item.candidate_external_id},
        occurred_at=item.decided_at,
    )
    # Identity acceptance does not select otherwise unreviewed field claims.
    # Make matching corroboration as well as disagreements explicitly reviewable.
    bindings = GuestBindings.for_scope(db, item, assertion.data_source_id)
    for claim in db.scalars(select(KnowledgeAssertion).where(
            KnowledgeAssertion.customer_id == item.customer_id, KnowledgeAssertion.site_id == item.site_id,
            KnowledgeAssertion.data_source_id == assertion.data_source_id, KnowledgeAssertion.subject_type == "asset",
            KnowledgeAssertion.subject_external_id == item.candidate_external_id,
            KnowledgeAssertion.predicate.in_(ASSET_FIELD_PREDICATES), KnowledgeAssertion.is_source_current.is_(True))):
        if (claim.id == assertion.id or claim.is_accepted or claim.retracted_at
                or claim.confirmation_status in {"rejected", "superseded"} or bindings and bindings.stale(claim)):
            continue
        current = getattr(asset, claim.predicate)
        create_item(db, assertion=claim, category="changed" if current == claim.value_json else "contradiction",
            entity_type="asset", entity_id=asset.id, candidate_external_id=item.candidate_external_id,
            current_value={"field": claim.predicate, "value": current},
            observed_value={"field": claim.predicate, "value": claim.value_json},
            recommended_action="Review source field after linking")
    for related in db.scalars(
        select(ReconciliationItem).join(KnowledgeAssertion,
            KnowledgeAssertion.id == ReconciliationItem.assertion_id).where(
            ReconciliationItem.customer_id == item.customer_id,
            ReconciliationItem.site_id == item.site_id,
            ReconciliationItem.entity_type == "asset_relationship",
            ReconciliationItem.status.in_(("open", "deferred")),
            KnowledgeAssertion.data_source_id == assertion.data_source_id,
            (KnowledgeAssertion.subject_external_id == item.candidate_external_id)
            | (KnowledgeAssertion.object_external_id == item.candidate_external_id),
        )
    ):
        # Refresh only this identity's source-local dependants. Read-only
        # resolution must not acquire another DataSource lock under ours.
        claim = _assertion_for_item(db, related)
        if not bindings or not bindings.stale(claim, item=related):
            relationship_resolution(db, related, persist_links=False, refresh=True)
    return asset


def reject_item(db: Session, item: ReconciliationItem, user: User, reason: str | None) -> None:
    require_ordinary_item(item)
    if item.status not in {"open", "deferred"}:
        raise HTTPException(status_code=409, detail="This item has already been decided")
    assertion = db.get(KnowledgeAssertion, item.assertion_id)
    if assertion is not None:
        bindings = GuestBindings.for_scope(db, item, assertion.data_source_id)
        if bindings and bindings.stale(assertion, item=item):
            raise HTTPException(409, STALE_PROPOSAL)
        if item.category in {"changed", "contradiction"}:
            # The user rejected the proposed operational change, not the
            # source observation itself. Preserve it as current-from-source so
            # the disagreement remains visible in the knowledge roll-up.
            assertion.confirmation_status = "conflicted"
            if assertion.is_source_current is None:
                assertion.is_source_current = bool(assertion.is_current)
            assertion.is_accepted = False
            assertion.accepted_at = None
            assertion.accepted_by_user_id = None
        else:
            reject(assertion)
    item.status = "rejected"
    item.decision_reason = reason
    item.decided_by_user_id = user.id
    item.decided_at = datetime.now(timezone.utc)
    if assertion is not None:
        asset = db.get(Asset, item.entity_id) if item.entity_type == "asset" and item.entity_id else None
        record_assertion_change(
            db,
            assertion=assertion,
            item=item,
            change_type="assertion_rejected",
            entity_name=asset.name if asset else item.candidate_external_id or item.entity_type,
            summary=f"Rejected {item.category.replace('_', ' ')}",
            actor_user_id=user.id,
            previous_value=item.observed_value_json,
            new_value=None,
            metadata={"reason": reason},
            occurred_at=item.decided_at,
        )


def defer_item(db: Session, item: ReconciliationItem, user: User, reason: str | None) -> None:
    require_ordinary_item(item)
    if item.status != "open":
        raise HTTPException(status_code=409, detail="Only open items can be deferred")
    assertion = _assertion_for_item(db, item)
    bindings = GuestBindings.for_scope(db, item, assertion.data_source_id)
    if bindings and bindings.stale(assertion, item=item):
        raise HTTPException(409, STALE_PROPOSAL)
    item.status = "deferred"
    item.decision_reason = reason
    item.decided_by_user_id = user.id
    item.decided_at = datetime.now(timezone.utc)
