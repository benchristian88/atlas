"""Deterministic, idempotent Asset knowledge-completeness evaluation."""

from __future__ import annotations

import ipaddress
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.authorization import ActiveContext, Principal, scope_condition
from app.models import (
    Asset,
    AssetInterface,
    AssetRelationship,
    AssetType,
    KnowledgeAssertion,
    KnowledgeCompletenessSummary,
    KnowledgeGap,
    KnowledgeRequirementDefinition,
    RelationshipType,
    BusinessFunction,
    CriticalityLevel,
    Service,
    ServiceAssetDependency,
    ServiceBusinessFunction,
    ServiceDependency,
    ServiceType,
)
from app.services.custom_fields import custom_field_values
from app.services.knowledge_changes import record_change
from app.services.service_relationship_scope import current_relationship
from app.services.knowledge_requirement_references import validate_rule_config
from app.utils.json_values import to_json_value

ACTIVE_GAP_STATUSES = {"open", "deferred", "exception"}
REQUIREMENT_DEACTIVATED_REASON = "Requirement was deactivated"
OPEN_GAP_STATUSES = {"open", "deferred"}
REQUIRED_GAP_LEVELS = {"required", "conditional"}
logger = logging.getLogger(__name__)


def scoped_completeness_query(
    model: type[KnowledgeGap] | type[KnowledgeCompletenessSummary],
    context: ActiveContext,
    principal: Principal,
    *,
    include_customer_wide: bool,
):
    query = select(model).where(scope_condition(principal, "knowledge_gaps.view", model.customer_id, model.site_id))
    if context.customer_id is not None:
        query = query.where(model.customer_id == context.customer_id)
    if context.site_id is not None:
        site = model.site_id == context.site_id
        if include_customer_wide:
            site = or_(site, model.site_id.is_(None))
        query = query.where(site)
    return query


def lock_completeness_entity(db: Session, model: type[Asset] | type[Service], entity_id: uuid.UUID):
    # Serialize completeness writers with transfers while allowing FK key-share
    # locks taken by related records. Callers flush their own edits before this
    # refresh so the evaluator sees the latest stored entity.
    return db.get(model, entity_id, with_for_update={"key_share": True}, populate_existing=True)


def lock_requirement_policy(db: Session, entity_type: str, *, exclusive: bool = False) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    key = func.hashtextextended(f"atlas-knowledge-requirements:{entity_type}", 0)
    if exclusive:
        # A queued exclusive lock would also block later readers. Evaluators
        # can already hold one entity lock while waiting to evaluate another.
        if not db.scalar(select(func.pg_try_advisory_xact_lock(key))):
            raise HTTPException(409, "Knowledge completeness is being updated. Retry the requirement change.")
    else:
        db.execute(select(func.pg_advisory_xact_lock_shared(key)))


def supersede_gap(db: Session, gap: KnowledgeGap, reason: str, now: datetime, actor_user_id: uuid.UUID | None) -> None:
    record_change(
        db, customer_id=gap.customer_id, site_id=gap.site_id,
        change_type="knowledge_gap_superseded", entity_type=gap.entity_type,
        entity_id=gap.entity_id, entity_name=gap.entity_type.capitalize(),
        predicate="knowledge_completeness", previous_value=gap.status,
        new_value="superseded", actor_user_id=actor_user_id,
        summary=f"Knowledge gap superseded. {reason}",
        metadata={"knowledge_gap_id": gap.id, "requirement_definition_id": gap.requirement_definition_id},
        occurred_at=now,
    )
    gap.status = "superseded"
    gap.resolved_at = gap.last_state_changed_at = now
    if gap.resolution_reason is None:
        gap.resolution_reason = reason


def _supersede_scope_gaps(db: Session, entity_type: str, entity: Asset | Service, *, scope_changed: bool = False, actor_user_id: uuid.UUID | None = None) -> bool:
    gaps = db.scalars(select(KnowledgeGap).where(
        KnowledgeGap.entity_type == entity_type,
        KnowledgeGap.entity_id == entity.id,
        KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES),
    ).execution_options(include_unmatched_completeness=True))
    now = datetime.now(timezone.utc)
    changed = False
    for gap in gaps:
        if not scope_changed and (gap.customer_id, gap.site_id) == (entity.customer_id, entity.site_id):
            continue
        supersede_gap(db, gap, "Entity scope changed", now, actor_user_id)
        changed = True
    if changed:
        # Release the active-per-requirement slot before inserting replacement gaps.
        db.flush()
    return changed


def unevaluated_asset_summary(asset: Asset) -> KnowledgeCompletenessSummary:
    return KnowledgeCompletenessSummary(
        entity_type="asset", entity_id=asset.id,
        customer_id=asset.customer_id, site_id=asset.site_id,
        required_total=0, required_satisfied=0,
        recommended_total=0, recommended_satisfied=0,
        critical_gap_count=0, high_gap_count=0, open_gap_count=0,
        exception_count=0, completeness_status="not_evaluated",
        last_evaluated_at=None,
    )


def _retire_asset_completeness(db: Session, asset: Asset, actor_user_id: uuid.UUID | None) -> KnowledgeCompletenessSummary:
    # The caller holds the entity lock. Keep its stored summary and dispositions as history.
    gaps = db.scalars(select(KnowledgeGap).where(
        KnowledgeGap.entity_type == "asset", KnowledgeGap.entity_id == asset.id,
        KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES),
    ).execution_options(include_unmatched_completeness=True))
    now = datetime.now(timezone.utc)
    for gap in gaps:
        supersede_gap(db, gap, "Asset was retired", now, actor_user_id)
    return unevaluated_asset_summary(asset)


def _stored_summary(db: Session, entity_type: str, entity: Asset | Service) -> KnowledgeCompletenessSummary:
    summary = db.scalar(select(KnowledgeCompletenessSummary).where(
        KnowledgeCompletenessSummary.entity_type == entity_type,
        KnowledgeCompletenessSummary.entity_id == entity.id,
    ).execution_options(include_unmatched_completeness=True))
    if summary is None:
        summary = KnowledgeCompletenessSummary(
            entity_type=entity_type, entity_id=entity.id,
            customer_id=entity.customer_id, site_id=entity.site_id,
            completeness_status="not_evaluated",
        )
        db.add(summary)
        db.flush()
    return summary


def _mark_not_evaluated(db: Session, entity_type: str, entity: Asset | Service, *, scope_changed: bool) -> KnowledgeCompletenessSummary:
    summary = _stored_summary(db, entity_type, entity)
    if scope_changed or (summary.customer_id, summary.site_id) != (entity.customer_id, entity.site_id):
        summary.customer_id, summary.site_id = entity.customer_id, entity.site_id
        summary.required_total = summary.required_satisfied = 0
        summary.recommended_total = summary.recommended_satisfied = 0
        summary.critical_gap_count = summary.high_gap_count = 0
        summary.open_gap_count = summary.exception_count = 0
    summary.completeness_status = "not_evaluated"
    summary.last_evaluated_at = None
    return summary


@dataclass(slots=True)
class RuleResult:
    satisfied: bool
    applicable: bool = True
    details: dict[str, Any] | None = None
    invalid: bool = False


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _custom_values(db: Session, asset: Asset) -> tuple[dict[str, Any], dict[uuid.UUID, Any]]:
    by_key = custom_field_values(db, asset)
    from app.models import CustomFieldDefinition
    by_id = {
        definition.id: by_key.get(definition.key)
        for definition in db.scalars(select(CustomFieldDefinition))
        if definition.key in by_key
    }
    return by_key, by_id


def _interfaces(db: Session, asset: Asset) -> list[AssetInterface]:
    return list(db.scalars(select(AssetInterface).where(AssetInterface.asset_id == asset.id)))


def _matching_interfaces(db: Session, asset: Asset, config: dict) -> list[AssetInterface]:
    rows = _interfaces(db, asset)
    role = config.get("interface_role")
    if role and not config.get("allow_any_role", True):
        rows = [row for row in rows if row.name.casefold() == str(role).casefold()]
    return rows


def _relationship_matches(db: Session, asset: Asset, config: dict) -> list[AssetRelationship]:
    rows = list(db.scalars(select(AssetRelationship).where(or_(
        AssetRelationship.source_asset_id == asset.id,
        AssetRelationship.target_asset_id == asset.id,
    ))))
    direction = config.get("direction", "outgoing")
    if direction == "outgoing":
        rows = [row for row in rows if row.source_asset_id == asset.id]
    elif direction == "incoming":
        rows = [row for row in rows if row.target_asset_id == asset.id]
    relation_ids = []
    for raw in config.get("relationship_type_ids", []):
        try:
            relation_ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    allowed_keys = {
        item.key for item_id in relation_ids
        if (item := db.get(RelationshipType, item_id)) is not None and item.active
    }
    rows = [row for row in rows if row.relationship_type in allowed_keys]
    allowed_type_ids = []
    for raw in config.get("allowed_target_asset_type_ids", []):
        try:
            allowed_type_ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if allowed_type_ids:
        allowed_keys = {
            item.key for item_id in allowed_type_ids
            if (item := db.get(AssetType, item_id)) is not None and item.active
        }
        filtered = []
        for row in rows:
            other_id = row.target_asset_id if row.source_asset_id == asset.id else row.source_asset_id
            other = db.get(Asset, other_id)
            if other and other.asset_type in allowed_keys:
                filtered.append(row)
        rows = filtered
    allowed_source_type_ids = []
    for raw in config.get("allowed_source_asset_type_ids", []):
        try:
            allowed_source_type_ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if allowed_source_type_ids:
        allowed_source_keys = {
            item.key for item_id in allowed_source_type_ids
            if (item := db.get(AssetType, item_id)) is not None and item.active
        }
        rows = [
            row for row in rows
            if (source := db.get(Asset, row.source_asset_id)) is not None
            and source.asset_type in allowed_source_keys
        ]
    return rows


def evaluate_rule(
    db: Session,
    asset: Asset,
    rule_type: str,
    config: dict[str, Any],
    *,
    depth: int = 0,
) -> RuleResult:
    valid, errors, _ = validate_rule_config(db, rule_type, config, depth=depth)
    if not valid:
        return RuleResult(False, details={"configuration_errors": errors}, invalid=True)
    applicable = config.get("applicable_when")
    if applicable and getattr(asset, applicable["field"], None) not in applicable["values"]:
        return RuleResult(True, applicable=False, details={"reason": "Applicability condition did not match"})
    unless = config.get("unless")
    if unless:
        waived = evaluate_rule(db, asset, unless["rule_type"], unless.get("rule_config", {}), depth=depth + 1)
        if waived.satisfied and waived.applicable:
            return RuleResult(True, details={"reason": "Unless condition satisfied", "unless": waived.details})

    if rule_type == "field_present":
        value = getattr(asset, config["field"], None)
        satisfied = not _blank(value) if not config.get("allow_blank", False) else value is not None
        return RuleResult(satisfied, details={"field": config["field"], "value": value})
    if rule_type in {"field_value_in", "explicit_state_or_exception"}:
        value = getattr(asset, config["field"], None)
        return RuleResult(value in config["values"], details={"field": config["field"], "value": value, "allowed_values": config["values"]})
    if rule_type in {"custom_field_present", "custom_field_value_in"}:
        _, by_id = _custom_values(db, asset)
        field_id = uuid.UUID(str(config["custom_field_definition_id"]))
        value = by_id.get(field_id)
        satisfied = not _blank(value)
        if rule_type == "custom_field_value_in":
            satisfied = value in config["values"]
        return RuleResult(satisfied, details={"custom_field_definition_id": field_id, "value": value})
    if rule_type in {"interface_exists", "minimum_interface_count"}:
        count = len(_matching_interfaces(db, asset, config))
        return RuleResult(count >= config.get("minimum", 1), details={"matching_count": count, "minimum": config.get("minimum", 1)})
    if rule_type == "interface_has_ip":
        families = set(config.get("allowed_address_families", ["ipv4", "ipv6"]))
        matches = []
        for interface in _matching_interfaces(db, asset, config):
            if not interface.ip_address or (config.get("require_primary") and not interface.is_primary):
                continue
            try:
                family = "ipv4" if ipaddress.ip_address(interface.ip_address).version == 4 else "ipv6"
            except ValueError:
                continue
            if family in families:
                matches.append(interface)
        return RuleResult(len(matches) >= config.get("minimum", 1), details={"matching_count": len(matches), "minimum": config.get("minimum", 1), "address_families": sorted(families)})
    if rule_type in {"relationship_exists", "relationship_target_type", "minimum_relationship_count"}:
        rows = _relationship_matches(db, asset, config)
        return RuleResult(len(rows) >= config.get("minimum", 1), details={"matching_count": len(rows), "minimum": config.get("minimum", 1), "direction": config.get("direction", "outgoing")})
    if rule_type == "one_of":
        results = [evaluate_rule(db, asset, item["rule_type"], item.get("rule_config", {}), depth=depth + 1) for item in config["rules"]]
        return RuleResult(any(item.satisfied for item in results), details={"alternatives": [to_json_value(item.details) for item in results]})
    if rule_type == "freshness_within_days":
        accepted_truth = config.get("accepted_truth_classifications", ["observed", "declared"])
        assertion = db.scalar(select(KnowledgeAssertion).where(
            KnowledgeAssertion.subject_type == "asset",
            KnowledgeAssertion.subject_id == asset.id,
            KnowledgeAssertion.predicate == config["predicate"],
            KnowledgeAssertion.truth_classification.in_(accepted_truth),
            KnowledgeAssertion.retracted_at.is_(None),
            or_(KnowledgeAssertion.is_accepted.is_(True), KnowledgeAssertion.is_source_current.is_(True)),
        ).order_by(KnowledgeAssertion.last_observed_at.desc()))
        cutoff = datetime.now(timezone.utc) - timedelta(days=config["maximum_age_days"])
        return RuleResult(bool(assertion and assertion.last_observed_at >= cutoff), details={"predicate": config["predicate"], "last_observed_at": assertion.last_observed_at if assertion else None, "maximum_age_days": config["maximum_age_days"], "gap_kind": "stale" if assertion else "absent"})
    return RuleResult(False, details={"configuration_errors": ["Rule is not available"]}, invalid=True)


def _gap_response_summary(requirement: KnowledgeRequirementDefinition, asset: Asset) -> str:
    return f"{asset.name} is missing {requirement.name.lower()}."


def _change(db: Session, *, asset: Asset, gap: KnowledgeGap | None, change_type: str, summary: str, actor_user_id: uuid.UUID | None = None, previous: Any = None, new: Any = None) -> None:
    record_change(db, customer_id=asset.customer_id, site_id=asset.site_id, change_type=change_type, entity_type="asset", entity_id=asset.id, entity_name=asset.name, predicate="knowledge_completeness", previous_value=previous, new_value=new, actor_user_id=actor_user_id, summary=summary, metadata={"knowledge_gap_id": gap.id if gap else None, "requirement_definition_id": gap.requirement_definition_id if gap else None})


def _active_gap(db: Session, requirement_id: uuid.UUID, asset_id: uuid.UUID) -> KnowledgeGap | None:
    return db.scalar(select(KnowledgeGap).where(
        KnowledgeGap.requirement_definition_id == requirement_id,
        KnowledgeGap.entity_type == "asset",
        KnowledgeGap.entity_id == asset_id,
        KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES),
    ))


def evaluate_asset(
    db: Session,
    asset_or_id: Asset | uuid.UUID,
    *,
    trigger_context: str | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> KnowledgeCompletenessSummary:
    asset_id = asset_or_id.id if isinstance(asset_or_id, Asset) else asset_or_id
    asset = lock_completeness_entity(db, Asset, asset_id)
    if asset is None:
        raise ValueError("Asset not found")
    if asset.status == "retired":
        return _retire_asset_completeness(db, asset, actor_user_id)
    lock_requirement_policy(db, "asset")
    repaired_scope = _supersede_scope_gaps(db, "asset", asset, actor_user_id=actor_user_id)
    now = datetime.now(timezone.utc)
    asset_type = db.scalar(select(AssetType).where(AssetType.key == asset.asset_type))
    requirements = list(db.scalars(select(KnowledgeRequirementDefinition).where(
        KnowledgeRequirementDefinition.entity_type == "asset",
        KnowledgeRequirementDefinition.active.is_(True),
        or_(
            KnowledgeRequirementDefinition.asset_type_id.is_(None),
            KnowledgeRequirementDefinition.asset_type_id == (asset_type.id if asset_type else None),
        ),
    ).order_by(KnowledgeRequirementDefinition.sort_order, KnowledgeRequirementDefinition.name)))
    applicable_ids: set[uuid.UUID] = set()
    counts = {"required_total": 0, "required_satisfied": 0, "recommended_total": 0, "recommended_satisfied": 0}

    for requirement in requirements:
        try:
            result = evaluate_rule(db, asset, requirement.rule_type, requirement.rule_config_json or {})
        except Exception as exc:  # one malformed rule must not break the entity
            result = RuleResult(False, details={"configuration_errors": [str(exc)]}, invalid=True)
        requirement.configuration_valid = not result.invalid
        requirement.configuration_error = "; ".join((result.details or {}).get("configuration_errors", [])) or None
        if not result.applicable:
            gap = _active_gap(db, requirement.id, asset.id)
            if gap:
                previous_gap_status = gap.status
                gap.status = "superseded"
                gap.resolution_reason = "Requirement is no longer applicable"
                gap.resolved_at = now
                gap.last_state_changed_at = now
                gap.last_evaluated_at = now
                _change(
                    db, asset=asset, gap=gap,
                    change_type="knowledge_requirement_changed",
                    summary=f"{requirement.name} no longer applies to {asset.name}.",
                    actor_user_id=actor_user_id,
                    previous=previous_gap_status, new="superseded",
                )
            continue
        applicable_ids.add(requirement.id)
        category = "recommended" if requirement.requirement_level == "recommended" else "required"
        counts[f"{category}_total"] += 1
        gap = _active_gap(db, requirement.id, asset.id)
        if gap and gap.status == "exception" and gap.exception_expires_at and gap.exception_expires_at <= now:
            gap.status = "open"
            gap.last_state_changed_at = now
            _change(db, asset=asset, gap=gap, change_type="knowledge_gap_exception_expired", summary=f"Exception expired: {gap.summary}", previous="exception", new="open")
        if gap and gap.status == "deferred" and gap.deferred_until and gap.deferred_until <= now:
            gap.status = "open"
            gap.last_state_changed_at = now
        active_exception = bool(gap and gap.status == "exception" and (gap.exception_expires_at is None or gap.exception_expires_at > now))
        if result.satisfied:
            # An explicit exception remains an exception until it is reopened;
            # do not silently roll it into the naturally-satisfied count.
            if not active_exception:
                counts[f"{category}_satisfied"] += 1
            if gap and not active_exception:
                gap.status = "resolved"
                gap.resolved_at = now
                gap.resolution_reason = "Automatically satisfied by current operational knowledge"
                gap.last_state_changed_at = now
                gap.last_evaluated_at = now
                _change(db, asset=asset, gap=gap, change_type="knowledge_gap_resolved", summary=f"{asset.name} now satisfies {requirement.name.lower()}.", previous="open", new="resolved")
            elif gap:
                gap.last_evaluated_at = now
            continue
        if gap is None:
            gap = KnowledgeGap(
                customer_id=asset.customer_id, site_id=asset.site_id,
                requirement_definition_id=requirement.id, entity_type="asset",
                entity_id=asset.id, asset_type_id_snapshot=asset_type.id if asset_type else None,
                status="open", severity=requirement.severity,
                requirement_level=requirement.requirement_level,
                summary=_gap_response_summary(requirement, asset),
                details_json=to_json_value({**(result.details or {}), "why_it_applies": requirement.description, "trigger_context": trigger_context, "configuration_invalid": result.invalid}),
                first_detected_at=now, last_evaluated_at=now, last_state_changed_at=now,
            )
            db.add(gap)
            db.flush()
            _change(db, asset=asset, gap=gap, change_type="knowledge_gap_opened", summary=gap.summary, previous=None, new="open")
        else:
            gap.last_evaluated_at = now
            gap.details_json = to_json_value({**(result.details or {}), "why_it_applies": requirement.description, "trigger_context": trigger_context, "configuration_invalid": result.invalid})
            gap.severity = requirement.severity
            gap.requirement_level = requirement.requirement_level

    for obsolete in db.scalars(select(KnowledgeGap).where(
        KnowledgeGap.entity_type == "asset", KnowledgeGap.entity_id == asset.id,
        KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES),
        KnowledgeGap.requirement_definition_id.not_in(applicable_ids or {uuid.UUID(int=0)}),
    )):
        previous_gap_status = obsolete.status
        obsolete.status = "superseded"
        if obsolete.resolution_reason is None:
            obsolete.resolution_reason = "Asset profile or requirement applicability changed"
        obsolete.resolved_at = now
        obsolete.last_evaluated_at = now
        obsolete.last_state_changed_at = now
        _change(
            db, asset=asset, gap=obsolete,
            change_type="knowledge_requirement_changed",
            summary=f"{asset.name} no longer has an applicable requirement for {obsolete.summary}",
            actor_user_id=actor_user_id, previous=previous_gap_status, new="superseded",
        )

    active_gaps = list(db.scalars(select(KnowledgeGap).where(
        KnowledgeGap.entity_type == "asset", KnowledgeGap.entity_id == asset.id,
        KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES),
    )))
    open_gaps = [item for item in active_gaps if item.status in {"open", "deferred"}]
    required_open = [item for item in open_gaps if item.requirement_level in {"required", "conditional"}]
    recommended_open = [item for item in open_gaps if item.requirement_level == "recommended"]
    exceptions = [item for item in active_gaps if item.status == "exception"]
    if any(item.severity == "critical" for item in required_open):
        status = "critical_gaps"
    elif required_open:
        status = "incomplete"
    elif exceptions:
        status = "exception_accepted"
    elif recommended_open:
        status = "operationally_complete"
    else:
        status = "complete"
    summary = _stored_summary(db, "asset", asset)
    previous_status = "not_evaluated"
    if not repaired_scope and (summary.customer_id, summary.site_id) == (asset.customer_id, asset.site_id):
        previous_status = summary.completeness_status
    summary.required_total = counts["required_total"]
    summary.required_satisfied = counts["required_satisfied"]
    summary.recommended_total = counts["recommended_total"]
    summary.recommended_satisfied = counts["recommended_satisfied"]
    summary.critical_gap_count = sum(item.severity == "critical" for item in open_gaps)
    summary.high_gap_count = sum(item.severity == "high" for item in open_gaps)
    summary.open_gap_count = len(open_gaps)
    summary.exception_count = len(exceptions)
    summary.completeness_status = status
    summary.customer_id = asset.customer_id
    summary.site_id = asset.site_id
    summary.last_evaluated_at = now
    if previous_status != status:
        _change(db, asset=asset, gap=None, change_type="completeness_status_changed", summary=f"{asset.name} completeness changed from {previous_status.replace('_', ' ')} to {status.replace('_', ' ')}.", actor_user_id=actor_user_id, previous=previous_status, new=status)
    return summary


def evaluate_asset_safely(
    db: Session,
    asset_or_id: Asset | uuid.UUID,
    *,
    trigger_context: str | None = None,
    actor_user_id: uuid.UUID | None = None,
    scope_changed: bool = False,
) -> KnowledgeCompletenessSummary | None:
    """Evaluate in a savepoint so an ancillary evaluator defect cannot lose a valid edit."""
    asset_id = asset_or_id.id if isinstance(asset_or_id, Asset) else asset_or_id
    if scope_changed:
        # The transfer already holds the entity lock. Preserve this transition
        # in the outer transaction even if evaluation rolls back its savepoint.
        _supersede_scope_gaps(db, "asset", asset_or_id, scope_changed=True, actor_user_id=actor_user_id)
    if isinstance(asset_or_id, Asset) and asset_or_id.status == "retired":
        # Retirement and its gap transitions commit together, outside the
        # evaluator savepoint used for ancillary operational edits.
        asset = lock_completeness_entity(db, Asset, asset_id)
        if asset is None:
            return None
        if asset.status == "retired":
            return _retire_asset_completeness(db, asset, actor_user_id)
    try:
        with db.begin_nested():
            return evaluate_asset(
                db,
                asset_or_id,
                trigger_context=trigger_context,
                actor_user_id=actor_user_id,
            )
    except Exception:
        logger.exception("Completeness evaluation failed for asset %s", asset_id)
        asset = lock_completeness_entity(db, Asset, asset_id)
        if asset is None:
            return None
        return _mark_not_evaluated(db, "asset", asset, scope_changed=scope_changed)


def evaluate_assets_for_asset_type(db: Session, asset_type_id: uuid.UUID | None, *, limit: int = 100, actor_user_id: uuid.UUID | None = None) -> int:
    query = select(Asset).where(Asset.status != "retired").order_by(Asset.updated_at.desc()).limit(limit)
    if asset_type_id is not None:
        asset_type = db.get(AssetType, asset_type_id)
        if asset_type is None:
            return 0
        query = query.where(Asset.asset_type == asset_type.key)
    assets = list(db.scalars(query))
    for asset in sorted(assets, key=lambda item: item.id):
        evaluate_asset(db, asset, trigger_context="requirement_profile_changed", actor_user_id=actor_user_id)
    return len(assets)


def get_entity_completeness_context(db: Session, entity_type: str, entity_id: uuid.UUID) -> dict[str, Any]:
    summary = db.scalar(select(KnowledgeCompletenessSummary).where(KnowledgeCompletenessSummary.entity_type == entity_type, KnowledgeCompletenessSummary.entity_id == entity_id))
    gaps = list(db.scalars(select(KnowledgeGap).where(KnowledgeGap.entity_type == entity_type, KnowledgeGap.entity_id == entity_id, KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES))))
    return to_json_value({
        "completeness_status": summary.completeness_status if summary else "not_evaluated",
        "critical_gap_count": summary.critical_gap_count if summary else 0,
        "relevant_topology_gap_summaries": [item.summary for item in gaps if "relationship" in str(item.details_json).lower()],
        "active_exception_count": sum(item.status == "exception" for item in gaps),
        "last_evaluated_at": summary.last_evaluated_at if summary else None,
    })


def evaluate_service_rule(
    db: Session,
    service: Service,
    rule_type: str,
    config: dict[str, Any],
    *,
    depth: int = 0,
) -> RuleResult:
    """Evaluate one declarative Service requirement without executable rules."""

    valid, errors, _ = validate_rule_config(db, rule_type, config, depth=depth)
    if not valid:
        return RuleResult(False, details={"configuration_errors": errors}, invalid=True)
    criticality = db.get(CriticalityLevel, service.criticality_level_id)
    applicable_rank = config.get("applicable_criticality_rank_min")
    if applicable_rank is not None and (criticality is None or criticality.rank < applicable_rank):
        return RuleResult(True, applicable=False, details={"reason": "Criticality condition did not match", "criticality_rank": criticality.rank if criticality else None, "minimum_rank": applicable_rank})
    if rule_type == "service_field_present":
        value = getattr(service, config["field"], None)
        return RuleResult(not _blank(value), details={"field": config["field"], "value": value})
    if rule_type == "service_asset_dependency_exists":
        service_type = db.get(ServiceType, service.service_type_id)
        if service_type and not service_type.requires_asset_dependency:
            return RuleResult(True, details={"reason": "Service Type explicitly permits an external Service without an Asset dependency", "service_type": service_type.key, "external_service_exception": True})
        count = int(db.scalar(select(func.count()).select_from(ServiceAssetDependency).where(ServiceAssetDependency.service_id == service.id, current_relationship(ServiceAssetDependency))) or 0)
        return RuleResult(count >= config.get("minimum", 1), details={"matching_count": count, "minimum": config.get("minimum", 1)})
    if rule_type == "service_dependency_exists":
        direction = config.get("direction", "outgoing")
        conditions = [current_relationship(ServiceDependency)]
        if direction == "incoming": conditions.append(ServiceDependency.target_service_id == service.id)
        elif direction == "either": conditions.append(or_(ServiceDependency.source_service_id == service.id, ServiceDependency.target_service_id == service.id))
        else: conditions.append(ServiceDependency.source_service_id == service.id)
        count = int(db.scalar(select(func.count()).select_from(ServiceDependency).where(*conditions)) or 0)
        return RuleResult(count >= config.get("minimum", 1), details={"matching_count": count, "minimum": config.get("minimum", 1), "direction": direction})
    if rule_type == "service_business_function_exists":
        count = int(db.scalar(select(func.count()).select_from(ServiceBusinessFunction).where(ServiceBusinessFunction.service_id == service.id, current_relationship(ServiceBusinessFunction))) or 0)
        return RuleResult(count >= config.get("minimum", 1), details={"matching_count": count, "minimum": config.get("minimum", 1)})
    if rule_type == "criticality_rank":
        return RuleResult(bool(criticality and criticality.rank >= config["minimum_rank"]), details={"criticality_rank": criticality.rank if criticality else None, "minimum_rank": config["minimum_rank"]})
    if rule_type == "one_of":
        results = [evaluate_service_rule(db, service, item["rule_type"], item.get("rule_config", {}), depth=depth + 1) for item in config["rules"]]
        return RuleResult(any(item.satisfied and item.applicable for item in results), details={"alternatives": [to_json_value(item.details) for item in results]})
    return RuleResult(False, details={"configuration_errors": ["Rule is not available for Services"]}, invalid=True)


def _service_gap(db: Session, requirement_id: uuid.UUID, service_id: uuid.UUID) -> KnowledgeGap | None:
    return db.scalar(select(KnowledgeGap).where(
        KnowledgeGap.requirement_definition_id == requirement_id,
        KnowledgeGap.entity_type == "service",
        KnowledgeGap.entity_id == service_id,
        KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES),
    ))


def _service_completeness_change(db: Session, service: Service, change_type: str, summary: str, *, gap: KnowledgeGap | None = None, actor_user_id: uuid.UUID | None = None, previous: Any = None, new: Any = None) -> None:
    record_change(
        db,
        customer_id=service.customer_id,
        site_id=service.site_id,
        change_type=change_type,
        entity_type="service",
        entity_id=service.id,
        entity_name=service.name,
        predicate="knowledge_completeness",
        previous_value=previous,
        new_value=new,
        actor_user_id=actor_user_id,
        summary=summary,
        metadata={"knowledge_gap_id": gap.id if gap else None, "requirement_definition_id": gap.requirement_definition_id if gap else None},
    )


def evaluate_service(
    db: Session,
    service_or_id: Service | uuid.UUID,
    *,
    trigger_context: str | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> KnowledgeCompletenessSummary:
    service_id = service_or_id.id if isinstance(service_or_id, Service) else service_or_id
    service = lock_completeness_entity(db, Service, service_id)
    if service is None or service.deleted_at is not None:
        raise ValueError("Service not found")
    lock_requirement_policy(db, "service")
    repaired_scope = _supersede_scope_gaps(db, "service", service, actor_user_id=actor_user_id)
    now = datetime.now(timezone.utc)
    requirements = list(db.scalars(select(KnowledgeRequirementDefinition).where(
        KnowledgeRequirementDefinition.entity_type == "service",
        KnowledgeRequirementDefinition.active.is_(True),
        or_(KnowledgeRequirementDefinition.service_type_id.is_(None), KnowledgeRequirementDefinition.service_type_id == service.service_type_id),
    ).order_by(KnowledgeRequirementDefinition.sort_order, KnowledgeRequirementDefinition.name)))
    applicable_ids: set[uuid.UUID] = set()
    counts = {"required_total": 0, "required_satisfied": 0, "recommended_total": 0, "recommended_satisfied": 0}

    for requirement in requirements:
        try:
            result = evaluate_service_rule(db, service, requirement.rule_type, requirement.rule_config_json or {})
        except Exception as exc:
            result = RuleResult(False, details={"configuration_errors": [str(exc)]}, invalid=True)
        requirement.configuration_valid = not result.invalid
        requirement.configuration_error = "; ".join((result.details or {}).get("configuration_errors", [])) or None
        gap = _service_gap(db, requirement.id, service.id)
        if not result.applicable:
            if gap:
                previous = gap.status; gap.status = "superseded"; gap.resolution_reason = "Requirement is no longer applicable"; gap.resolved_at = now; gap.last_state_changed_at = now; gap.last_evaluated_at = now
                _service_completeness_change(db, service, "knowledge_requirement_changed", f"{requirement.name} no longer applies to {service.name}.", gap=gap, actor_user_id=actor_user_id, previous=previous, new="superseded")
            continue
        applicable_ids.add(requirement.id)
        category = "recommended" if requirement.requirement_level == "recommended" else "required"
        counts[f"{category}_total"] += 1
        if gap and gap.status == "exception" and gap.exception_expires_at and gap.exception_expires_at <= now:
            gap.status = "open"; gap.last_state_changed_at = now
            _service_completeness_change(db, service, "knowledge_gap_exception_expired", f"Exception expired: {gap.summary}", gap=gap, previous="exception", new="open")
        if gap and gap.status == "deferred" and gap.deferred_until and gap.deferred_until <= now:
            gap.status = "open"; gap.last_state_changed_at = now
        active_exception = bool(gap and gap.status == "exception" and (gap.exception_expires_at is None or gap.exception_expires_at > now))
        if result.satisfied:
            if not active_exception: counts[f"{category}_satisfied"] += 1
            if gap and not active_exception:
                previous = gap.status; gap.status = "resolved"; gap.resolved_at = now; gap.resolution_reason = "Automatically satisfied by current operational knowledge"; gap.last_state_changed_at = now; gap.last_evaluated_at = now
                _service_completeness_change(db, service, "knowledge_gap_resolved", f"{service.name} now satisfies {requirement.name.lower()}.", gap=gap, previous=previous, new="resolved")
            elif gap: gap.last_evaluated_at = now
            continue
        details = to_json_value({**(result.details or {}), "why_it_applies": requirement.description, "trigger_context": trigger_context, "configuration_invalid": result.invalid})
        if gap is None:
            gap = KnowledgeGap(
                customer_id=service.customer_id, site_id=service.site_id,
                requirement_definition_id=requirement.id, entity_type="service", entity_id=service.id,
                asset_type_id_snapshot=None, status="open", severity=requirement.severity,
                requirement_level=requirement.requirement_level,
                summary=f"{service.name} is missing {requirement.name.lower()}.", details_json=details,
                first_detected_at=now, last_evaluated_at=now, last_state_changed_at=now,
            )
            db.add(gap); db.flush()
            _service_completeness_change(db, service, "knowledge_gap_opened", gap.summary, gap=gap, actor_user_id=actor_user_id, new="open")
        else:
            gap.last_evaluated_at = now; gap.details_json = details; gap.severity = requirement.severity; gap.requirement_level = requirement.requirement_level

    for obsolete in db.scalars(select(KnowledgeGap).where(
        KnowledgeGap.entity_type == "service", KnowledgeGap.entity_id == service.id,
        KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES),
        KnowledgeGap.requirement_definition_id.not_in(applicable_ids or {uuid.UUID(int=0)}),
    )):
        previous = obsolete.status; obsolete.status = "superseded"; obsolete.resolved_at = now; obsolete.last_evaluated_at = now; obsolete.last_state_changed_at = now
        if obsolete.resolution_reason is None:
            obsolete.resolution_reason = "Service profile or requirement applicability changed"
        _service_completeness_change(db, service, "knowledge_requirement_changed", f"{service.name} no longer has an applicable requirement for {obsolete.summary}", gap=obsolete, actor_user_id=actor_user_id, previous=previous, new="superseded")

    active_gaps = list(db.scalars(select(KnowledgeGap).where(KnowledgeGap.entity_type == "service", KnowledgeGap.entity_id == service.id, KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES))))
    open_gaps = [item for item in active_gaps if item.status in {"open", "deferred"}]
    required_open = [item for item in open_gaps if item.requirement_level in {"required", "conditional"}]
    recommended_open = [item for item in open_gaps if item.requirement_level == "recommended"]
    exceptions = [item for item in active_gaps if item.status == "exception"]
    status = "critical_gaps" if any(item.severity == "critical" for item in required_open) else "incomplete" if required_open else "exception_accepted" if exceptions else "operationally_complete" if recommended_open else "complete"
    summary = _stored_summary(db, "service", service)
    previous_status = "not_evaluated"
    if not repaired_scope and (summary.customer_id, summary.site_id) == (service.customer_id, service.site_id):
        previous_status = summary.completeness_status
    summary.required_total = counts["required_total"]; summary.required_satisfied = counts["required_satisfied"]
    summary.recommended_total = counts["recommended_total"]; summary.recommended_satisfied = counts["recommended_satisfied"]
    summary.critical_gap_count = sum(item.severity == "critical" for item in open_gaps); summary.high_gap_count = sum(item.severity == "high" for item in open_gaps)
    summary.open_gap_count = len(open_gaps); summary.exception_count = len(exceptions); summary.completeness_status = status
    summary.customer_id = service.customer_id; summary.site_id = service.site_id; summary.last_evaluated_at = now
    if previous_status != status:
        _service_completeness_change(db, service, "service_completeness_changed", f"{service.name} completeness changed from {previous_status.replace('_', ' ')} to {status.replace('_', ' ')}.", actor_user_id=actor_user_id, previous=previous_status, new=status)
    return summary


def evaluate_service_safely(db: Session, service_or_id: Service | uuid.UUID, *, trigger_context: str | None = None, actor_user_id: uuid.UUID | None = None, scope_changed: bool = False) -> KnowledgeCompletenessSummary | None:
    service_id = service_or_id.id if isinstance(service_or_id, Service) else service_or_id
    if scope_changed:
        _supersede_scope_gaps(db, "service", service_or_id, scope_changed=True, actor_user_id=actor_user_id)
    try:
        with db.begin_nested():
            return evaluate_service(db, service_or_id, trigger_context=trigger_context, actor_user_id=actor_user_id)
    except Exception:
        logger.exception("Completeness evaluation failed for service %s", service_id)
        service = lock_completeness_entity(db, Service, service_id)
        if service is None: return None
        return _mark_not_evaluated(db, "service", service, scope_changed=scope_changed)


def evaluate_services_for_service_type(db: Session, service_type_id: uuid.UUID | None, *, limit: int | None = 100, actor_user_id: uuid.UUID | None = None) -> int:
    query = select(Service)
    if service_type_id is not None: query = query.where(Service.service_type_id == service_type_id)
    if limit is not None:
        query = query.order_by(Service.updated_at.desc()).limit(limit)
    rows = list(db.scalars(query))
    for service in sorted(rows, key=lambda item: item.id):
        evaluate_service(db, service, trigger_context="requirement_profile_changed", actor_user_id=actor_user_id)
    return len(rows)
