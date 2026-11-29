"""Apply requirement policy and rebuild completeness in the same transaction."""

from datetime import datetime, timezone
from itertools import batched

from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session

from app.audit import add_audit_event
from app.models import Asset, AssetType, AuditEvent, KnowledgeGap, KnowledgeRequirementDefinition, Service
from app.services.knowledge_completeness import (
    ACTIVE_GAP_STATUSES,
    REQUIREMENT_DEACTIVATED_REASON,
    evaluate_asset,
    evaluate_service,
    lock_requirement_policy,
    supersede_gap,
)

REPAIR_EVENT = "knowledge_completeness.r02_repaired"


def _active_gap_query(entity_type):
    return select(KnowledgeGap).where(
        KnowledgeGap.entity_type == entity_type,
        KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES),
    ).execution_options(include_unmatched_completeness=True)


def _reevaluate(db, entity_type, profile_ids, inactive_gap_query=None, *, include_retired_gaps=False, actor_user_id=None):
    model, evaluate = (Asset, evaluate_asset) if entity_type == "asset" else (Service, evaluate_service)
    in_profile = false()
    if None in profile_ids:
        in_profile = True
    elif profile_ids and entity_type == "asset":
        in_profile = Asset.asset_type.in_(select(AssetType.key).where(AssetType.id.in_(profile_ids)))
    elif profile_ids:
        in_profile = Service.service_type_id.in_(profile_ids)

    gaps = KnowledgeGap.__table__.c
    has_inactive_gap = false()
    if inactive_gap_query is not None:
        has_inactive_gap = inactive_gap_query.with_only_columns(gaps.id).where(gaps.entity_id == model.id).exists()
    if entity_type == "asset":
        in_profile = (Asset.status != "retired") & in_profile
        if include_retired_gaps:
            retired_gap = _active_gap_query("asset").with_only_columns(gaps.id).where(gaps.entity_id == Asset.id).exists()
            in_profile = or_(in_profile, (Asset.status == "retired") & retired_gap)

    # An evaluator or transfer can already hold an entity lock while requesting
    # shared policy access. Acquire entity locks in UUID order without waiting
    # while holding exclusive policy access. A conflict rolls back the policy edit.
    rows = list(db.scalars(
        select(model).where(or_(in_profile, has_inactive_gap)).order_by(model.id)
        .with_for_update(key_share=True, nowait=True).execution_options(populate_existing=True)
    ))
    if inactive_gap_query is not None:
        # Only locked entities can receive gap writes, including stale-scope
        # gaps. Batch their IDs to stay within PostgreSQL's parameter limit
        # while covering the whole profile.
        now = datetime.now(timezone.utc)
        for entity_ids in batched((entity.id for entity in rows), 1000):
            for gap in db.scalars(inactive_gap_query.where(gaps.entity_id.in_(entity_ids))):
                supersede_gap(db, gap, REQUIREMENT_DEACTIVATED_REASON, now, actor_user_id)
        db.flush()
    for entity in rows:
        evaluate(db, entity, trigger_context="requirement_profile_changed", actor_user_id=actor_user_id)


def reevaluate_requirement_profile(db: Session, requirement: KnowledgeRequirementDefinition, *, retire_previous: bool, actor_user_id) -> None:
    # SessionLocal disables autoflush. The evaluator selects active requirements
    # in SQL, so the pending policy and subsequent gap transitions must be visible.
    db.flush()
    profile_id = requirement.asset_type_id if requirement.entity_type == "asset" else requirement.service_type_id
    gap_query = None
    if retire_previous:
        gap_query = _active_gap_query(requirement.entity_type).where(
            KnowledgeGap.requirement_definition_id == requirement.id
        )
    _reevaluate(db, requirement.entity_type, {profile_id}, gap_query, actor_user_id=actor_user_id)


def repair_requirement_lifecycle(db: Session) -> None:
    """Repair the legacy policy and retirement projections before serving traffic."""
    for entity_type in ("asset", "service"):
        lock_requirement_policy(db, entity_type, exclusive=True)
    if db.scalar(select(AuditEvent.id).where(AuditEvent.event_type == REPAIR_EVENT).limit(1)):
        return

    for entity_type in ("asset", "service"):
        inactive = select(KnowledgeRequirementDefinition).where(
            KnowledgeRequirementDefinition.entity_type == entity_type,
            KnowledgeRequirementDefinition.active.is_(False),
        )
        profile_column = (KnowledgeRequirementDefinition.asset_type_id if entity_type == "asset"
                          else KnowledgeRequirementDefinition.service_type_id)
        # Satisfied requirements also contributed to stored totals, so gap
        # history alone cannot identify every summary that needs repair.
        profile_ids = set(db.scalars(inactive.with_only_columns(profile_column)))
        gap_query = _active_gap_query(entity_type).where(
            KnowledgeGap.requirement_definition_id.in_(inactive.with_only_columns(KnowledgeRequirementDefinition.id))
        )
        _reevaluate(db, entity_type, profile_ids, gap_query, include_retired_gaps=True)
    add_audit_event(
        db, action=REPAIR_EVENT, target_type="knowledge_completeness",
        summary="Repaired completeness for inactive requirements and retired Assets",
    )
