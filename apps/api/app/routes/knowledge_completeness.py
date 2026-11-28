"""Knowledge profiles, completeness evaluation, and gap lifecycle APIs."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.audit import add_audit_event
from app.authorization import Principal, RequestContext, refresh_principal, require_any_permission, require_global, require_permission, require_scope, scope_condition
from app.database import get_db
from app.models import Asset, AssetType, KnowledgeCompletenessSummary, KnowledgeGap, KnowledgeRequirementDefinition, Service, ServiceType, User
from app.routes.crud_helpers import commit, flush, not_found
from app.schemas import (
    AssetCompletenessResponse, CompletenessBatchRequest, GapAssignRequest,
    GapDeferRequest, GapExceptionRequest, GapReopenRequest, GapSummaryResponse,
    KnowledgeCompletenessSummaryResponse, KnowledgeGapResponse,
    KnowledgeRequirementCreate, KnowledgeRequirementResponse,
    KnowledgeRequirementUpdate, KnowledgeRequirementValidationRequest,
    KnowledgeRequirementValidationResponse,
    ServiceCompletenessResponse,
    GlobalKnowledgeRequirementResponse,
)
from app.services.knowledge_completeness import (
    ACTIVE_GAP_STATUSES, OPEN_GAP_STATUSES, REQUIRED_GAP_LEVELS, evaluate_asset,
    evaluate_assets_for_asset_type, evaluate_service, lock_completeness_entity,
    lock_requirement_policy, scoped_completeness_query, unevaluated_asset_summary,
)
from app.services.knowledge_changes import record_change
from app.services.knowledge_locks import concurrent_decision
from app.services.knowledge_requirement_lifecycle import reevaluate_requirement_profile
from app.services.knowledge_requirement_references import interpret_rule, validate_rule_config
from app.utils.json_values import to_json_value

router = APIRouter(tags=["knowledge completeness"])
GAP_ENTITY_MODELS = {"asset": Asset, "service": Service}


def _requirement_response(db: Session, item: KnowledgeRequirementDefinition, principal: Principal) -> dict:
    asset_type = db.get(AssetType, item.asset_type_id) if item.asset_type_id else None
    service_type = db.get(ServiceType, item.service_type_id) if item.service_type_id else None
    if item.entity_type == "service":
        query = select(func.count()).select_from(Service).where(
            scope_condition(principal, "services.view", Service.customer_id, Service.site_id),
        )
        if service_type:
            query = query.where(Service.service_type_id == service_type.id)
    else:
        query = select(func.count()).select_from(Asset).where(
            scope_condition(principal, "assets.view", Asset.customer_id, Asset.site_id),
            Asset.status != "retired",
        )
        if asset_type:
            query = query.where(Asset.asset_type == asset_type.key)
    result = KnowledgeRequirementResponse.model_validate(item).model_dump()
    result.update(asset_type_name=asset_type.name if asset_type else None, service_type_name=service_type.name if service_type else None, rule_summary=interpret_rule(db, item.rule_type, item.rule_config_json or {}), affected_asset_count=int(db.scalar(query) or 0))
    return to_json_value(result)


def _gap_response(db: Session, gap: KnowledgeGap) -> dict:
    requirement = db.get(KnowledgeRequirementDefinition, gap.requirement_definition_id)
    model = GAP_ENTITY_MODELS[gap.entity_type]
    entity_name = db.scalar(select(model.name).where(
        model.id == gap.entity_id, model.customer_id == gap.customer_id, model.site_id == gap.site_id,
    ))
    asset_type = db.get(AssetType, gap.asset_type_id_snapshot) if gap.asset_type_id_snapshot else None
    assigned = db.get(User, gap.assigned_to_user_id) if gap.assigned_to_user_id else None
    result = KnowledgeGapResponse.model_validate(gap).model_dump()
    result.update(
        requirement_name=requirement.name if requirement else None,
        remediation_hint=requirement.remediation_hint if requirement else None,
        entity_name=entity_name,
        asset_type_name=asset_type.name if asset_type else None,
        assigned_to_name=(assigned.display_name or assigned.email) if assigned else None,
        details_json=to_json_value(gap.details_json),
    )
    return to_json_value(result)


def _scoped_entity(db: Session, principal: Principal, model, entity_id: uuid.UUID, permission: str, *, lock: bool = False):
    entity = lock_completeness_entity(db, model, entity_id) if lock else db.get(model, entity_id)
    if entity is None:
        raise not_found(model.__name__)
    require_scope(principal, permission, entity.customer_id, entity.site_id, hide_existence=True)
    return entity


def _entity_completeness_query(row, entity_type: str, entity: Asset | Service):
    # Keep the scope authorized by the detail request even if the entity moves
    # before the follow-up query for its completeness records.
    return select(row).where(
        row.entity_type == entity_type, row.entity_id == entity.id,
        row.customer_id == entity.customer_id, row.site_id == entity.site_id,
    )


def _require_policy_manager(db: Session, principal: Principal) -> Principal:
    principal = refresh_principal(principal, db)
    require_global(principal, "knowledge_requirements.manage")
    return principal


@router.get("/asset-types/{asset_type_id}/knowledge-requirements", response_model=list[KnowledgeRequirementResponse])
def list_profile_requirements(asset_type_id: uuid.UUID, principal: Principal = Depends(require_permission("knowledge_requirements.view")), db: Session = Depends(get_db)):
    require_global(principal, "knowledge_requirements.view")
    if db.get(AssetType, asset_type_id) is None:
        raise not_found("Asset type")
    rows = db.scalars(select(KnowledgeRequirementDefinition).where(KnowledgeRequirementDefinition.entity_type == "asset", or_(KnowledgeRequirementDefinition.asset_type_id == asset_type_id, KnowledgeRequirementDefinition.asset_type_id.is_(None))).order_by(KnowledgeRequirementDefinition.sort_order, KnowledgeRequirementDefinition.name))
    return [_requirement_response(db, item, principal) for item in rows]


@router.post("/asset-types/{asset_type_id}/knowledge-requirements", response_model=KnowledgeRequirementResponse, status_code=status.HTTP_201_CREATED)
@concurrent_decision
def create_profile_requirement(asset_type_id: uuid.UUID, payload: KnowledgeRequirementCreate, request: Request, principal: Principal = Depends(require_permission("knowledge_requirements.manage")), db: Session = Depends(get_db)):
    require_global(principal, "knowledge_requirements.manage")
    lock_requirement_policy(db, "asset", exclusive=True)
    principal = _require_policy_manager(db, principal)
    asset_type = db.get(AssetType, asset_type_id)
    if asset_type is None:
        raise not_found("Asset type")
    valid, errors, _ = validate_rule_config(db, payload.rule_type, payload.rule_config_json)
    if not valid:
        raise HTTPException(status_code=422, detail={"message": "Invalid requirement configuration", "errors": errors})
    values = payload.model_dump(exclude={"asset_type_id", "service_type_id", "rule_config_json"})
    values["entity_type"] = "asset"
    item = KnowledgeRequirementDefinition(**values, rule_config_json=to_json_value(payload.rule_config_json), asset_type_id=asset_type.id, system_defined=False, configuration_valid=True, created_by_user_id=principal.user.id, updated_by_user_id=principal.user.id)
    db.add(item)
    flush(db, "Knowledge requirement")
    if item.active:
        reevaluate_requirement_profile(db, item, retire_previous=False, actor_user_id=principal.user.id)
    add_audit_event(db, action="knowledge_requirement.created", target_type="knowledge_requirement", target_id=item.id, actor=principal.user, summary="Knowledge requirement created", metadata={"key": item.key}, request=request)
    commit(db, "Knowledge requirement")
    db.refresh(item)
    return _requirement_response(db, item, principal)


@router.get("/service-types/{service_type_id}/knowledge-requirements", response_model=list[KnowledgeRequirementResponse])
def list_service_profile_requirements(service_type_id: uuid.UUID, principal: Principal = Depends(require_permission("knowledge_requirements.view")), db: Session = Depends(get_db)):
    require_global(principal, "knowledge_requirements.view")
    if db.get(ServiceType, service_type_id) is None:
        raise not_found("Service type")
    rows = db.scalars(select(KnowledgeRequirementDefinition).where(
        KnowledgeRequirementDefinition.entity_type == "service",
        or_(KnowledgeRequirementDefinition.service_type_id == service_type_id, KnowledgeRequirementDefinition.service_type_id.is_(None)),
    ).order_by(KnowledgeRequirementDefinition.sort_order, KnowledgeRequirementDefinition.name))
    return [_requirement_response(db, item, principal) for item in rows]


@router.post("/service-types/{service_type_id}/knowledge-requirements", response_model=KnowledgeRequirementResponse, status_code=status.HTTP_201_CREATED)
@concurrent_decision
def create_service_profile_requirement(service_type_id: uuid.UUID, payload: KnowledgeRequirementCreate, request: Request, principal: Principal = Depends(require_permission("knowledge_requirements.manage")), db: Session = Depends(get_db)):
    require_global(principal, "knowledge_requirements.manage")
    lock_requirement_policy(db, "service", exclusive=True)
    principal = _require_policy_manager(db, principal)
    if db.get(ServiceType, service_type_id) is None:
        raise not_found("Service type")
    valid, errors, _ = validate_rule_config(db, payload.rule_type, payload.rule_config_json)
    if not valid:
        raise HTTPException(status_code=422, detail={"message": "Invalid requirement configuration", "errors": errors})
    values = payload.model_dump(exclude={"asset_type_id", "service_type_id", "rule_config_json"})
    values["entity_type"] = "service"
    item = KnowledgeRequirementDefinition(**values, rule_config_json=to_json_value(payload.rule_config_json), asset_type_id=None, service_type_id=service_type_id, system_defined=False, configuration_valid=True, created_by_user_id=principal.user.id, updated_by_user_id=principal.user.id)
    db.add(item); flush(db, "Knowledge requirement")
    if item.active:
        reevaluate_requirement_profile(db, item, retire_previous=False, actor_user_id=principal.user.id)
    add_audit_event(db, action="knowledge_requirement.created", target_type="knowledge_requirement", target_id=item.id, actor=principal.user, summary="Service knowledge requirement created", metadata={"key": item.key}, request=request)
    commit(db, "Knowledge requirement"); db.refresh(item)
    return _requirement_response(db, item, principal)


@router.post("/knowledge-requirements/validate", response_model=KnowledgeRequirementValidationResponse)
def validate_requirement(payload: KnowledgeRequirementValidationRequest, principal: Principal = Depends(require_permission("knowledge_requirements.view")), db: Session = Depends(get_db)):
    require_global(principal, "knowledge_requirements.view")
    valid, errors, interpretation = validate_rule_config(db, payload.rule_type, payload.rule_config_json)
    return {"valid": valid, "errors": errors, "interpretation": interpretation}


@router.get("/knowledge-requirements", response_model=list[GlobalKnowledgeRequirementResponse])
def list_global_requirements(entity_type: Literal["asset", "service"] = Query(...), principal: Principal = Depends(require_permission("knowledge_requirements.view")), db: Session = Depends(get_db)):
    """Global policy management; inherited requirements remain viewable in profiles."""
    require_global(principal, "knowledge_requirements.view")
    require_global(principal, "knowledge_requirements.manage")
    has_history = exists().where(KnowledgeGap.__table__.c.requirement_definition_id == KnowledgeRequirementDefinition.id)
    rows = db.execute(select(KnowledgeRequirementDefinition, has_history).where(
        KnowledgeRequirementDefinition.entity_type == entity_type,
        KnowledgeRequirementDefinition.asset_type_id.is_(None),
        KnowledgeRequirementDefinition.service_type_id.is_(None),
    ).order_by(KnowledgeRequirementDefinition.sort_order, KnowledgeRequirementDefinition.name))
    return [dict(_requirement_response(db, item, principal), can_delete=not item.system_defined and not history) for item, history in rows]


@router.post("/knowledge-requirements", response_model=KnowledgeRequirementResponse, status_code=status.HTTP_201_CREATED)
@concurrent_decision
def create_global_requirement(payload: KnowledgeRequirementCreate, request: Request, principal: Principal = Depends(require_permission("knowledge_requirements.manage")), db: Session = Depends(get_db)):
    """Create a global requirement. Type-specific definitions use the profile route."""
    require_global(principal, "knowledge_requirements.manage")
    lock_requirement_policy(db, payload.entity_type, exclusive=True)
    principal = _require_policy_manager(db, principal)
    valid, errors, _ = validate_rule_config(db, payload.rule_type, payload.rule_config_json)
    if not valid:
        raise HTTPException(status_code=422, detail={"message": "Invalid requirement configuration", "errors": errors})
    values = payload.model_dump(exclude={"asset_type_id", "service_type_id", "rule_config_json"})
    item = KnowledgeRequirementDefinition(**values, rule_config_json=to_json_value(payload.rule_config_json), asset_type_id=None, service_type_id=None, system_defined=False, configuration_valid=True, created_by_user_id=principal.user.id, updated_by_user_id=principal.user.id)
    db.add(item)
    flush(db, "Knowledge requirement")
    if item.active:
        reevaluate_requirement_profile(db, item, retire_previous=False, actor_user_id=principal.user.id)
    add_audit_event(db, action="knowledge_requirement.created", target_type="knowledge_requirement", target_id=item.id, actor=principal.user, summary="Global knowledge requirement created", metadata={"key": item.key}, request=request)
    commit(db, "Knowledge requirement")
    db.refresh(item)
    return _requirement_response(db, item, principal)


def _requirement_for_write(db: Session, requirement_id: uuid.UUID) -> KnowledgeRequirementDefinition:
    entity_type = db.scalar(select(KnowledgeRequirementDefinition.entity_type).where(KnowledgeRequirementDefinition.id == requirement_id))
    if entity_type is None:
        raise not_found("Knowledge requirement")
    lock_requirement_policy(db, entity_type, exclusive=True)
    item = db.get(KnowledgeRequirementDefinition, requirement_id, with_for_update={"key_share": True, "nowait": True}, populate_existing=True)
    if item is None:
        raise not_found("Knowledge requirement")
    return item


@router.patch("/knowledge-requirements/{requirement_id}", response_model=KnowledgeRequirementResponse)
@concurrent_decision
def update_requirement(requirement_id: uuid.UUID, payload: KnowledgeRequirementUpdate, request: Request, principal: Principal = Depends(require_permission("knowledge_requirements.manage")), db: Session = Depends(get_db)):
    require_global(principal, "knowledge_requirements.manage")
    item = _requirement_for_write(db, requirement_id)
    principal = _require_policy_manager(db, principal)
    was_active = item.active
    changes = payload.model_dump(exclude_unset=True)
    if "rule_config_json" in changes:
        changes["rule_config_json"] = to_json_value(changes["rule_config_json"])
    rule_type = changes.get("rule_type", item.rule_type)
    config = changes.get("rule_config_json", item.rule_config_json)
    valid, errors, _ = validate_rule_config(db, rule_type, config)
    if not valid:
        raise HTTPException(status_code=422, detail={"message": "Invalid requirement configuration", "errors": errors})
    for key, value in changes.items():
        setattr(item, key, value)
    item.configuration_valid = True
    item.configuration_error = None
    item.updated_by_user_id = principal.user.id
    flush(db, "Knowledge requirement")
    if was_active or item.active or "active" in changes:
        reevaluate_requirement_profile(db, item, retire_previous=not (was_active and item.active), actor_user_id=principal.user.id)
    add_audit_event(db, action="knowledge_requirement.updated", target_type="knowledge_requirement", target_id=item.id, actor=principal.user, summary="Knowledge requirement updated", metadata={"changed_fields": sorted(changes)}, request=request)
    commit(db, "Knowledge requirement")
    db.refresh(item)
    return _requirement_response(db, item, principal)


@router.delete("/knowledge-requirements/{requirement_id}", status_code=status.HTTP_204_NO_CONTENT)
@concurrent_decision
def delete_requirement(requirement_id: uuid.UUID, request: Request, principal: Principal = Depends(require_permission("knowledge_requirements.manage")), db: Session = Depends(get_db)) -> Response:
    require_global(principal, "knowledge_requirements.manage")
    item = _requirement_for_write(db, requirement_id)
    principal = _require_policy_manager(db, principal)
    if item.system_defined:
        raise HTTPException(status_code=409, detail="System requirements are protected. Deactivate the requirement to remove it from current assessment.")
    history = KnowledgeGap.__table__
    if db.scalar(select(exists().where(history.c.requirement_definition_id == item.id))):
        raise HTTPException(status_code=409, detail="This requirement has retained gap history. Deactivate it to remove it from current assessment and keep that history.")
    add_audit_event(db, action="knowledge_requirement.deleted", target_type="knowledge_requirement", target_id=item.id, actor=principal.user, summary="Knowledge requirement deleted", metadata={"key": item.key}, request=request)
    db.delete(item)
    flush(db, "Knowledge requirement")
    if item.active:
        reevaluate_requirement_profile(db, item, retire_previous=False, actor_user_id=principal.user.id)
    commit(db, "Knowledge requirement")
    return Response(status_code=204)


@router.post("/knowledge-requirements/{requirement_id}/activate", response_model=KnowledgeRequirementResponse)
@concurrent_decision
def activate_requirement(requirement_id: uuid.UUID, request: Request, principal: Principal = Depends(require_permission("knowledge_requirements.manage")), db: Session = Depends(get_db)):
    require_global(principal, "knowledge_requirements.manage")
    item = _requirement_for_write(db, requirement_id)
    principal = _require_policy_manager(db, principal)
    was_active = item.active
    valid, errors, _ = validate_rule_config(db, item.rule_type, item.rule_config_json)
    if not valid:
        raise HTTPException(status_code=422, detail={"message": "Requirement references are invalid", "errors": errors})
    item.active = True
    item.configuration_valid = True
    item.configuration_error = None
    item.updated_by_user_id = principal.user.id
    reevaluate_requirement_profile(db, item, retire_previous=not was_active, actor_user_id=principal.user.id)
    add_audit_event(db, action="knowledge_requirement.activated", target_type="knowledge_requirement", target_id=item.id, actor=principal.user, summary="Knowledge requirement activated", request=request)
    commit(db, "Knowledge requirement activation")
    return _requirement_response(db, item, principal)


@router.post("/knowledge-requirements/{requirement_id}/deactivate", response_model=KnowledgeRequirementResponse)
@concurrent_decision
def deactivate_requirement(requirement_id: uuid.UUID, request: Request, principal: Principal = Depends(require_permission("knowledge_requirements.manage")), db: Session = Depends(get_db)):
    require_global(principal, "knowledge_requirements.manage")
    item = _requirement_for_write(db, requirement_id)
    principal = _require_policy_manager(db, principal)
    item.active = False
    item.updated_by_user_id = principal.user.id
    reevaluate_requirement_profile(db, item, retire_previous=True, actor_user_id=principal.user.id)
    add_audit_event(db, action="knowledge_requirement.deactivated", target_type="knowledge_requirement", target_id=item.id, actor=principal.user, summary="Knowledge requirement deactivated", request=request)
    commit(db, "Knowledge requirement deactivation")
    return _requirement_response(db, item, principal)


@router.post("/assets/{asset_id}/evaluate-completeness", response_model=KnowledgeCompletenessSummaryResponse)
@concurrent_decision
def evaluate_asset_endpoint(asset_id: uuid.UUID, principal: Principal = Depends(require_permission("knowledge_completeness.evaluate")), db: Session = Depends(get_db)):
    asset = _scoped_entity(db, principal, Asset, asset_id, "knowledge_completeness.evaluate", lock=True)
    summary = evaluate_asset(db, asset, trigger_context="manual_reevaluation", actor_user_id=principal.user.id)
    commit(db, "Knowledge completeness")
    return summary


@router.post("/knowledge-completeness/evaluate-batch")
def evaluate_batch(payload: CompletenessBatchRequest, principal: Principal = Depends(require_permission("knowledge_completeness.evaluate")), db: Session = Depends(get_db)):
    require_global(principal, "knowledge_completeness.evaluate")
    count = evaluate_assets_for_asset_type(db, payload.asset_type_id, limit=payload.limit, actor_user_id=principal.user.id)
    commit(db, "Knowledge completeness batch")
    return {"evaluated_assets": count, "bounded_limit": payload.limit}


@router.get("/assets/{asset_id}/completeness", response_model=AssetCompletenessResponse)
def asset_completeness(asset_id: uuid.UUID, principal: Principal = Depends(require_permission("knowledge_gaps.view")), db: Session = Depends(get_db)):
    asset = _scoped_entity(db, principal, Asset, asset_id, "knowledge_gaps.view")
    summary = db.scalar(_entity_completeness_query(KnowledgeCompletenessSummary, "asset", asset))
    if summary is None:
        summary = unevaluated_asset_summary(asset)
    gaps = list(db.scalars(_entity_completeness_query(KnowledgeGap, "asset", asset).order_by(KnowledgeGap.created_at.desc()).limit(500)))
    return {"asset_id": asset.id, "summary": summary, "active_gaps": [_gap_response(db, item) for item in gaps if item.status in ACTIVE_GAP_STATUSES], "resolved_gaps": [_gap_response(db, item) for item in gaps if item.status not in ACTIVE_GAP_STATUSES]}


@router.post("/services/{service_id}/evaluate-completeness", response_model=KnowledgeCompletenessSummaryResponse)
@concurrent_decision
def evaluate_service_endpoint(service_id: uuid.UUID, principal: Principal = Depends(require_permission("service_completeness.evaluate")), db: Session = Depends(get_db)):
    service = _scoped_entity(db, principal, Service, service_id, "service_completeness.evaluate", lock=True)
    summary = evaluate_service(db, service, trigger_context="manual_reevaluation", actor_user_id=principal.user.id)
    commit(db, "Service knowledge completeness")
    return summary


@router.get("/services/{service_id}/completeness", response_model=ServiceCompletenessResponse)
def service_completeness(service_id: uuid.UUID, principal: Principal = Depends(require_permission("knowledge_gaps.view")), db: Session = Depends(get_db)):
    service = _scoped_entity(db, principal, Service, service_id, "knowledge_gaps.view")
    summary = db.scalar(_entity_completeness_query(KnowledgeCompletenessSummary, "service", service))
    if summary is None:
        summary = KnowledgeCompletenessSummary(entity_type="service", entity_id=service.id, customer_id=service.customer_id, site_id=service.site_id, required_total=0, required_satisfied=0, recommended_total=0, recommended_satisfied=0, critical_gap_count=0, high_gap_count=0, open_gap_count=0, exception_count=0, completeness_status="not_evaluated", last_evaluated_at=None)
    gaps = list(db.scalars(_entity_completeness_query(KnowledgeGap, "service", service).order_by(KnowledgeGap.created_at.desc()).limit(500)))
    return {"service_id": service.id, "summary": summary, "active_gaps": [_gap_response(db, item) for item in gaps if item.status in ACTIVE_GAP_STATUSES], "resolved_gaps": [_gap_response(db, item) for item in gaps if item.status not in ACTIVE_GAP_STATUSES]}


@router.get("/knowledge-gaps", response_model=list[KnowledgeGapResponse])
def list_gaps(
    context: RequestContext,
    principal: Principal = Depends(require_permission("knowledge_gaps.view")),
    entity_type: str | None = None,
    asset_type_id: uuid.UUID | None = None,
    requirement_id: uuid.UUID | None = None,
    severity: str | None = None,
    requirement_level: str | None = None,
    gap_status: str | None = Query(default=None, alias="status"),
    assigned_user_id: uuid.UUID | None = None,
    minimum_age_days: int | None = Query(default=None, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    include_customer_wide: bool = False,
    db: Session = Depends(get_db),
):
    query = scoped_completeness_query(KnowledgeGap, context, principal, include_customer_wide=include_customer_wide)
    if entity_type:
        if entity_type not in {"asset", "service"}: raise HTTPException(status_code=422, detail="entity_type must be asset or service")
        query = query.where(KnowledgeGap.entity_type == entity_type)
    if asset_type_id: query = query.where(KnowledgeGap.asset_type_id_snapshot == asset_type_id)
    if requirement_id: query = query.where(KnowledgeGap.requirement_definition_id == requirement_id)
    if severity: query = query.where(KnowledgeGap.severity == severity)
    if requirement_level == "required_or_conditional":
        query = query.where(KnowledgeGap.requirement_level.in_(REQUIRED_GAP_LEVELS))
    elif requirement_level:
        query = query.where(KnowledgeGap.requirement_level == requirement_level)
    if gap_status == "open_or_deferred":
        query = query.where(KnowledgeGap.status.in_(OPEN_GAP_STATUSES))
    elif gap_status: query = query.where(KnowledgeGap.status == gap_status)
    else: query = query.where(KnowledgeGap.status.in_(ACTIVE_GAP_STATUSES))
    if assigned_user_id: query = query.where(KnowledgeGap.assigned_to_user_id == assigned_user_id)
    if minimum_age_days is not None: query = query.where(KnowledgeGap.first_detected_at <= datetime.now(timezone.utc) - timedelta(days=minimum_age_days))
    return [_gap_response(db, item) for item in db.scalars(query.order_by(KnowledgeGap.severity, KnowledgeGap.first_detected_at).limit(limit))]


@router.get("/knowledge-gaps/summary", response_model=GapSummaryResponse)
def gap_summary(
    context: RequestContext,
    principal: Principal = Depends(require_permission("knowledge_gaps.view")),
    include_customer_wide: bool = False,
    db: Session = Depends(get_db),
):
    gaps = list(db.scalars(scoped_completeness_query(KnowledgeGap, context, principal, include_customer_wide=include_customer_wide)))
    active_open = [item for item in gaps if item.status in OPEN_GAP_STATUSES]
    summaries = list(db.scalars(scoped_completeness_query(KnowledgeCompletenessSummary, context, principal, include_customer_wide=include_customer_wide)))
    asset_count_query = select(func.count()).select_from(Asset).where(
        Asset.status != "retired",
        scope_condition(principal, "knowledge_gaps.view", Asset.customer_id, Asset.site_id)
    )
    if context.customer_id: asset_count_query = asset_count_query.where(Asset.customer_id == context.customer_id)
    if context.site_id: asset_count_query = asset_count_query.where(Asset.site_id == context.site_id)
    asset_count = int(db.scalar(asset_count_query) or 0)
    now = datetime.now(timezone.utc)
    active_assets = [item for item in active_open if item.entity_type == "asset"]
    asset_summaries = [item for item in summaries if item.entity_type == "asset"]
    return {
        "open_knowledge_gap_count": sum(item.requirement_level in REQUIRED_GAP_LEVELS for item in active_open),
        "critical_knowledge_gap_count": sum(item.severity == "critical" for item in active_open),
        "high_knowledge_gap_count": sum(item.severity == "high" for item in active_open),
        "assets_with_critical_gaps": len({item.entity_id for item in active_assets if item.severity == "critical"}),
        "assets_not_evaluated": max(0, asset_count - sum(item.completeness_status != "not_evaluated" for item in asset_summaries)),
        "assets_operationally_complete": sum(item.completeness_status in {"complete", "operationally_complete", "exception_accepted"} for item in asset_summaries),
        "expired_exception_count": sum(item.status == "exception" and item.exception_expires_at is not None and item.exception_expires_at <= now for item in gaps),
    }


def _scoped_gap(db: Session, principal: Principal, gap_id: uuid.UUID, permission: str | None = None):
    candidate = db.execute(select(
        KnowledgeGap.entity_type, KnowledgeGap.entity_id, KnowledgeGap.customer_id, KnowledgeGap.site_id,
    ).where(KnowledgeGap.id == gap_id)).one_or_none()
    if candidate is None:
        raise not_found("Knowledge gap")
    if permission is None:
        permission = "service_completeness.evaluate" if candidate.entity_type == "service" else "knowledge_completeness.evaluate"
    require_scope(principal, permission, candidate.customer_id, candidate.site_id, hide_existence=True)

    # Transfers, reevaluation and Gap mutations all acquire the entity lock
    # before writing completeness data. Recheck the live scope after waiting.
    entity = lock_completeness_entity(db, GAP_ENTITY_MODELS[candidate.entity_type], candidate.entity_id)
    if entity is None or (entity.customer_id, entity.site_id) != (candidate.customer_id, candidate.site_id):
        raise not_found("Knowledge gap")
    require_scope(principal, permission, entity.customer_id, entity.site_id, hide_existence=True)
    gap = db.get(KnowledgeGap, gap_id, populate_existing=True)
    if gap is None:
        raise not_found("Knowledge gap")
    return gap, entity


def _audit_gap_action(db: Session, request: Request, principal: Principal, gap: KnowledgeGap, entity, action: str, metadata: dict | None = None) -> None:
    add_audit_event(
        db, action=f"knowledge_gap.{action}", target_type="knowledge_gap",
        target_id=gap.id, actor=principal.user, workspace_id=getattr(entity, "workspace_id", None),
        customer_id=gap.customer_id, site_id=gap.site_id,
        summary=f"Knowledge gap {action.replace('_', ' ')}",
        metadata={"entity_type": gap.entity_type, "entity_id": entity.id, "requirement_definition_id": gap.requirement_definition_id, **(metadata or {})},
        request=request,
    )


def _evaluate_gap_entity(db: Session, gap: KnowledgeGap, entity, *, trigger_context: str, actor_user_id: uuid.UUID | None):
    db.flush()
    if gap.entity_type == "service":
        return evaluate_service(db, entity, trigger_context=trigger_context, actor_user_id=actor_user_id)
    return evaluate_asset(db, entity, trigger_context=trigger_context, actor_user_id=actor_user_id)


@router.post("/knowledge-gaps/{gap_id}/defer", response_model=KnowledgeGapResponse)
@concurrent_decision
def defer_gap(gap_id: uuid.UUID, payload: GapDeferRequest, request: Request, principal: Principal = Depends(require_permission("knowledge_gaps.defer")), db: Session = Depends(get_db)):
    gap, entity = _scoped_gap(db, principal, gap_id, "knowledge_gaps.defer")
    if gap.status not in {"open", "deferred"}:
        raise HTTPException(status_code=409, detail="Only an open or deferred gap can be deferred")
    gap.status = "deferred"; gap.deferred_until = payload.deferred_until; gap.deferred_by_user_id = principal.user.id; gap.resolution_reason = payload.reason; gap.last_state_changed_at = datetime.now(timezone.utc)
    record_change(db, customer_id=gap.customer_id, site_id=gap.site_id, change_type="knowledge_gap_deferred", entity_type=gap.entity_type, entity_id=entity.id, entity_name=entity.name, summary=f"Deferred {gap.summary}", actor_user_id=principal.user.id, metadata={"gap_id": gap.id, "reason": payload.reason, "deferred_until": payload.deferred_until})
    _audit_gap_action(db, request, principal, gap, entity, "deferred", {"reason": payload.reason, "deferred_until": payload.deferred_until})
    _evaluate_gap_entity(db, gap, entity, trigger_context="gap_deferred", actor_user_id=principal.user.id); commit(db, "Knowledge gap deferral")
    return _gap_response(db, gap)


@router.post("/knowledge-gaps/{gap_id}/exception", response_model=KnowledgeGapResponse)
@concurrent_decision
def except_gap(gap_id: uuid.UUID, payload: GapExceptionRequest, request: Request, principal: Principal = Depends(require_permission("knowledge_gaps.exception")), db: Session = Depends(get_db)):
    gap, entity = _scoped_gap(db, principal, gap_id, "knowledge_gaps.exception")
    if gap.status not in {"open", "deferred", "exception"}:
        raise HTTPException(status_code=409, detail="Only an active gap can receive an exception")
    now = datetime.now(timezone.utc); gap.status = "exception"; gap.exception_reason = payload.reason; gap.exception_created_at = now; gap.exception_created_by_user_id = principal.user.id; gap.exception_expires_at = payload.expires_at; gap.last_state_changed_at = now
    record_change(db, customer_id=gap.customer_id, site_id=gap.site_id, change_type="knowledge_gap_exception_created", entity_type=gap.entity_type, entity_id=entity.id, entity_name=entity.name, summary=f"Excepted {gap.summary}: {payload.reason}", actor_user_id=principal.user.id, metadata={"gap_id": gap.id, "expires_at": payload.expires_at})
    _audit_gap_action(db, request, principal, gap, entity, "exception_created", {"reason": payload.reason, "expires_at": payload.expires_at})
    _evaluate_gap_entity(db, gap, entity, trigger_context="gap_exception", actor_user_id=principal.user.id); commit(db, "Knowledge gap exception")
    return _gap_response(db, gap)


@router.post("/knowledge-gaps/{gap_id}/reopen", response_model=KnowledgeGapResponse)
@concurrent_decision
def reopen_gap(gap_id: uuid.UUID, payload: GapReopenRequest, request: Request, principal: Principal = Depends(require_permission("knowledge_gaps.exception")), db: Session = Depends(get_db)):
    gap, entity = _scoped_gap(db, principal, gap_id, "knowledge_gaps.exception")
    if gap.status not in {"deferred", "exception"}:
        raise HTTPException(status_code=409, detail="Only a deferred or excepted gap can be reopened")
    gap.status = "open"; gap.deferred_until = None; gap.last_state_changed_at = datetime.now(timezone.utc); gap.resolution_reason = payload.reason
    _audit_gap_action(db, request, principal, gap, entity, "reopened", {"reason": payload.reason})
    _evaluate_gap_entity(db, gap, entity, trigger_context="gap_reopened", actor_user_id=principal.user.id); commit(db, "Knowledge gap reopen")
    return _gap_response(db, gap)


@router.post("/knowledge-gaps/{gap_id}/assign", response_model=KnowledgeGapResponse)
@concurrent_decision
def assign_gap(gap_id: uuid.UUID, payload: GapAssignRequest, request: Request, principal: Principal = Depends(require_permission("knowledge_gaps.assign")), db: Session = Depends(get_db)):
    gap, entity = _scoped_gap(db, principal, gap_id, "knowledge_gaps.assign")
    if gap.status not in ACTIVE_GAP_STATUSES:
        raise HTTPException(status_code=409, detail="Only an active gap can be assigned")
    if payload.user_id and db.get(User, payload.user_id) is None: raise not_found("User")
    gap.assigned_to_user_id = payload.user_id
    _audit_gap_action(db, request, principal, gap, entity, "assigned", {"assigned_to_user_id": payload.user_id})
    commit(db, "Knowledge gap assignment")
    return _gap_response(db, gap)


@router.post("/knowledge-gaps/{gap_id}/resolve", response_model=KnowledgeGapResponse)
@concurrent_decision
def resolve_gap(gap_id: uuid.UUID, request: Request, principal: Principal = Depends(require_any_permission("knowledge_completeness.evaluate", "service_completeness.evaluate")), db: Session = Depends(get_db)):
    gap, entity = _scoped_gap(db, principal, gap_id)
    _evaluate_gap_entity(db, gap, entity, trigger_context="manual_resolution_check", actor_user_id=principal.user.id)
    if gap.status in ACTIVE_GAP_STATUSES:
        db.rollback()
        raise HTTPException(status_code=409, detail="Provide the missing knowledge or record an exception; the requirement is not satisfied")
    _audit_gap_action(db, request, principal, gap, entity, "resolution_confirmed")
    commit(db, "Knowledge gap resolution")
    return _gap_response(db, gap)
