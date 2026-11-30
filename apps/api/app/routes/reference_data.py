from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import add_audit_event
from app.authorization import (
    ActiveContext,
    Principal,
    refresh_mutation_principal,
    require_global,
    require_permission,
    scope_condition,
)
from app.database import get_db
from app.models import (
    Asset,
    AssetCategory,
    AssetRelationship,
    AssetType,
    TopologyPosition,
    CustomFieldAssetType,
    RelationshipType,
    RelationshipTypeApplicability,
    ServiceAssetDependency,
    ServiceBusinessFunction,
    ServiceDependency,
)
from app.services.service_relationship_scope import current_relationship
from app.services import connector_mappings as mappings
from app.schemas import (
    AssetTypeCreate,
    AssetTypeResponse,
    AssetTypeUpdate,
    RelationshipTypeCreate,
    RelationshipTypeResponse,
    RelationshipTypeUpdate,
)
from app.routes.crud_helpers import commit, flush
from app.routes.asset_relationships import _scoped_relationship_query
from app.services.reference_data_usage import ReferenceUsageContext
from app.services.knowledge_requirement_references import (
    invalidate_referencing_requirements,
    requirements_referencing,
)

asset_types_router = APIRouter(prefix="/asset-types", tags=["asset types"])
relationship_types_router = APIRouter(
    prefix="/relationship-types", tags=["relationship types"]
)


def _validated_asset_type_keys(db: Session, keys: list[str]) -> list[str]:
    normalized = sorted(set(keys))
    if not normalized:
        return []
    existing = set(
        db.scalars(select(AssetType.key).where(AssetType.key.in_(normalized)))
    )
    missing = sorted(set(normalized) - existing)
    if missing:
        raise HTTPException(
            status_code=422,
            detail="Unknown allowed asset types: " + ", ".join(missing),
        )
    return normalized


def _change_type(db, item, changes, *, mapping_kind=None):
    try:
        checks = mappings.affected_active_mappings(db, mapping_kind, item.key) if mapping_kind else []
        for key, value in changes.items():
            setattr(item, key, value)
        if checks:
            db.flush()
        for manifest, before in checks:
            if mappings.unresolved_required_keys(mappings.mapping_state(db, manifest)) - before:
                raise mappings.RequiredMappingsUnresolved()
    except mappings.RequiredMappingsUnresolved:
        db.rollback()
        raise HTTPException(409, {"code": "connector_mapping_target_in_use",
            "message": "Reassign the required mappings for the active Connector before changing this type."}) from None
    except (OSError, ValueError):
        db.rollback()
        raise HTTPException(409, "Verify the active Connector package before changing this mapped type.") from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "The reference type could not be updated.") from None


def _asset_type_response(
    db: Session, item: AssetType, principal: Principal
) -> AssetTypeResponse:
    count = int(
        db.scalar(
            select(func.count())
            .select_from(Asset)
            .where(
                Asset.asset_type == item.key,
                scope_condition(
                    principal,
                    "assets.view",
                    Asset.customer_id,
                    Asset.site_id,
                ),
            )
        )
        or 0
    )
    return AssetTypeResponse.model_validate(
        {
            "id": item.id,
            "key": item.key,
            "name": item.name,
            "description": item.description,
            "category": item.category_record.name if item.category_record else "Uncategorized",
            "category_id": item.category_id,
            "category_key": item.category_record.key if item.category_record else "uncategorized",
            "icon_key": item.category_record.icon_key if item.category_record else None,
            "accent_key": item.category_record.accent_key if item.category_record else None,
            "default_icon_url": item.default_icon_url,
            "topology_position_id": item.topology_position_id,
            "topology_position": item.topology_position,
            "system_defined": item.system_defined,
            "active": item.active,
            "sort_order": item.sort_order,
            "in_use_count": count,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }
    )


def _relationship_usage_counts(
    db: Session, principal: Principal, context: ActiveContext | None,
    type_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, int]:
    """Aggregate each family after authorizing the edge and both endpoints.

    Scope predicates use OR/IN, never joins to grants, so overlapping assignments
    cannot multiply a relationship. Current typed links retain valid_to IS NULL
    eligibility from their operational lists; no history is removed.
    """
    if context is None:
        return {}
    asset_query, source, target = _scoped_relationship_query(principal, "relationships.view")
    asset_query = asset_query.with_only_columns(
        AssetRelationship.relationship_type, func.count().label("usage_count"),
    ).where(
        scope_condition(principal, "assets.view", source.customer_id, source.site_id),
        scope_condition(principal, "assets.view", target.customer_id, target.site_id),
    )
    if context.customer_id is not None:
        asset_query = asset_query.where(source.customer_id == context.customer_id, target.customer_id == context.customer_id)
    if context.site_id is not None:
        asset_query = asset_query.where(source.site_id == context.site_id, target.site_id == context.site_id)
    asset_counts = asset_query.group_by(AssetRelationship.relationship_type).subquery()
    query = select(RelationshipType.id, asset_counts.c.usage_count).join(
        asset_counts, asset_counts.c.relationship_type == RelationshipType.key,
    )
    if type_id is not None:
        query = query.where(RelationshipType.id == type_id)
    counts = dict(db.execute(query).all())

    for model in (ServiceAssetDependency, ServiceDependency, ServiceBusinessFunction):
        query = select(model.relationship_type_id, func.count()).select_from(model).where(
            current_relationship(model, principal),
        )
        if type_id is not None:
            query = query.where(model.relationship_type_id == type_id)
        for relationship_type_id, count in db.execute(query.group_by(model.relationship_type_id)):
            counts[relationship_type_id] = counts.get(relationship_type_id, 0) + count
    return counts


def _relationship_type_response(
    db: Session, item: RelationshipType, principal: Principal,
    context: ActiveContext | None = ActiveContext(None, None), *, counts=None, applicability=None,
) -> RelationshipTypeResponse:
    if counts is None:
        counts = _relationship_usage_counts(db, principal, context, item.id)
    if applicability is None:
        applicability = list(db.scalars(
            select(RelationshipTypeApplicability).where(
                RelationshipTypeApplicability.relationship_type_id == item.id
            ).order_by(
                RelationshipTypeApplicability.source_entity_type,
                RelationshipTypeApplicability.target_entity_type,
            )
        ))
    return RelationshipTypeResponse.model_validate(
        {
            "id": item.id,
            "key": item.key,
            "name": item.name,
            "description": item.description,
            "source_label": item.source_label,
            "target_label": item.target_label,
            "inverse_label": item.inverse_label,
            "directional": item.directional,
            "topology_class": item.topology_class,
            "system_defined": item.system_defined,
            "active": item.active,
            "sort_order": item.sort_order,
            "allowed_source_asset_type_keys": item.allowed_source_asset_type_keys or [],
            "allowed_target_asset_type_keys": item.allowed_target_asset_type_keys or [],
            "applicability": applicability,
            "in_use_count": counts.get(item.id, 0),
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }
    )


@asset_types_router.get("", response_model=list[AssetTypeResponse])
def list_asset_types(
    principal: Principal = Depends(require_permission("asset_types.view")),
    active_only: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    query = select(AssetType).order_by(AssetType.sort_order, AssetType.name)
    if active_only:
        query = query.where(AssetType.active.is_(True))
    return [_asset_type_response(db, item, principal) for item in db.scalars(query)]


@asset_types_router.post(
    "", response_model=AssetTypeResponse, status_code=status.HTTP_201_CREATED
)
def create_asset_type(
    payload: AssetTypeCreate,
    request: Request,
    principal: Principal = Depends(require_permission("asset_types.manage")),
    db: Session = Depends(get_db),
):
    require_global(principal, "asset_types.manage")
    _validate_category(db, payload.category_id)
    _validate_position(db, payload.topology_position_id)
    item = AssetType(**payload.model_dump(), system_defined=False)
    db.add(item)
    flush(db, "Asset type")
    add_audit_event(
        db,
        action="asset_type.created",
        target_type="asset_type",
        target_id=item.id,
        actor=principal.user,
        summary="Asset type created",
        metadata={"key": item.key, "name": item.name},
        request=request,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Asset type key and name must be unique") from exc
    db.refresh(item)
    return _asset_type_response(db, item, principal)


@asset_types_router.patch("/{type_id}", response_model=AssetTypeResponse)
def update_asset_type(
    type_id: uuid.UUID,
    payload: AssetTypeUpdate,
    request: Request,
    principal: Principal = Depends(require_permission("asset_types.manage")),
    db: Session = Depends(get_db),
):
    require_global(principal, "asset_types.manage")
    changes = payload.model_dump(exclude_unset=True)
    affects_mappings = "active" in changes
    if affects_mappings:
        mappings.lock_taxonomy(db, reference_edit=True)
        principal = refresh_mutation_principal(principal, db)
        require_global(principal, "asset_types.manage")
    item = db.get(AssetType, type_id, populate_existing=affects_mappings)
    if item is None:
        raise HTTPException(status_code=404, detail="Asset type not found")
    if "category_id" in changes:
        _validate_category(db, changes["category_id"], current_id=item.category_id)
    if "topology_position_id" in changes:
        _validate_position(db, changes["topology_position_id"], current_id=item.topology_position_id)
    referenced_requirements = requirements_referencing(db, item.id) if changes.get("active") is False else []
    _change_type(db, item, changes, mapping_kind="asset" if affects_mappings else None)
    if changes.get("active") is False:
        invalidate_referencing_requirements(db, item.id, "Asset Type")
        from app.services.knowledge_completeness import evaluate_assets_for_asset_type
        for profile_id in {requirement.asset_type_id for requirement in referenced_requirements}:
            evaluate_assets_for_asset_type(db, profile_id, actor_user_id=principal.user.id)
    add_audit_event(
        db,
        action="asset_type.updated",
        target_type="asset_type",
        target_id=item.id,
        actor=principal.user,
        summary="Asset type updated",
        metadata={"key": item.key, "changed_fields": sorted(changes)},
        request=request,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Asset type could not be updated") from exc
    db.refresh(item)
    return _asset_type_response(db, item, principal)


@asset_types_router.delete("/{type_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_asset_type(
    type_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_permission("asset_types.manage")),
    db: Session = Depends(get_db),
) -> Response:
    require_global(principal, "asset_types.manage")
    item = db.get(AssetType, type_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Asset type not found")
    if item.system_defined:
        raise HTTPException(status_code=409, detail="System asset types cannot be deleted")
    mappings.lock_taxonomy(db, reference_edit=True)
    principal = refresh_mutation_principal(principal, db)
    require_global(principal, "asset_types.manage")
    item = db.get(AssetType, type_id, populate_existing=True)
    if item is None:
        raise HTTPException(status_code=404, detail="Asset type not found")
    from app.models import ConnectorMapping
    if db.scalar(select(ConnectorMapping.id).where(ConnectorMapping.kind == "asset", ConnectorMapping.target_key == item.key).limit(1)):
        raise HTTPException(409, "Asset type is in use by Connector mappings; deactivate it or change the mappings first")
    requirement_references = requirements_referencing(db, item.id)
    if requirement_references:
        names = ", ".join(requirement.name for requirement in requirement_references[:5])
        raise HTTPException(status_code=409, detail=f"Asset type is referenced by knowledge requirements: {names}. Deactivate it or update the profile first.")
    asset_count = db.scalar(
        select(func.count()).select_from(Asset).where(Asset.asset_type == item.key)
    )
    field_count = db.scalar(
        select(func.count())
        .select_from(CustomFieldAssetType)
        .where(CustomFieldAssetType.asset_type_key == item.key)
    )
    if asset_count or field_count:
        raise HTTPException(
            status_code=409,
            detail="Asset type is in use. Deactivate it instead of deleting it.",
        )
    relationship_restrictions = db.execute(
        select(
            RelationshipType.allowed_source_asset_type_keys,
            RelationshipType.allowed_target_asset_type_keys,
        )
    )
    if any(
        item.key in (source_keys or []) or item.key in (target_keys or [])
        for source_keys, target_keys in relationship_restrictions
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "Asset type is referenced by a relationship-type restriction. "
                "Remove the restriction or deactivate the asset type instead."
            ),
        )
    add_audit_event(
        db,
        action="asset_type.deleted",
        target_type="asset_type",
        target_id=item.id,
        actor=principal.user,
        summary="Unused custom asset type deleted",
        metadata={"key": item.key, "name": item.name},
        request=request,
    )
    db.delete(item)
    commit(db, "Asset type")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@relationship_types_router.get("", response_model=list[RelationshipTypeResponse])
def list_relationship_types(
    context: ReferenceUsageContext,
    principal: Principal = Depends(require_permission("relationship_types.view")),
    active_only: bool = Query(default=False),
    source_entity_type: str | None = Query(default=None),
    target_entity_type: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    query = select(RelationshipType).order_by(
        RelationshipType.sort_order, RelationshipType.name
    )
    if active_only:
        query = query.where(RelationshipType.active.is_(True))
    if source_entity_type or target_entity_type:
        applicability_query = select(RelationshipTypeApplicability.relationship_type_id).where(
            RelationshipTypeApplicability.active.is_(True)
        )
        if source_entity_type:
            applicability_query = applicability_query.where(RelationshipTypeApplicability.source_entity_type == source_entity_type)
        if target_entity_type:
            applicability_query = applicability_query.where(RelationshipTypeApplicability.target_entity_type == target_entity_type)
        query = query.where(RelationshipType.id.in_(applicability_query))
    counts = _relationship_usage_counts(db, principal, context)
    applicability_by_type = {}
    for row in db.scalars(select(RelationshipTypeApplicability).order_by(
        RelationshipTypeApplicability.source_entity_type,
        RelationshipTypeApplicability.target_entity_type,
    )):
        applicability_by_type.setdefault(row.relationship_type_id, []).append(row)
    return [
        _relationship_type_response(db, item, principal, context, counts=counts,
            applicability=applicability_by_type.get(item.id, []))
        for item in db.scalars(query)
    ]


@relationship_types_router.post(
    "", response_model=RelationshipTypeResponse, status_code=status.HTTP_201_CREATED
)
def create_relationship_type(
    payload: RelationshipTypeCreate,
    request: Request,
    context: ReferenceUsageContext,
    principal: Principal = Depends(require_permission("relationship_types.manage")),
    db: Session = Depends(get_db),
):
    require_global(principal, "relationship_types.manage")
    values = payload.model_dump(exclude={"applicability"})
    values["allowed_source_asset_type_keys"] = _validated_asset_type_keys(
        db, payload.allowed_source_asset_type_keys
    )
    values["allowed_target_asset_type_keys"] = _validated_asset_type_keys(
        db, payload.allowed_target_asset_type_keys
    )
    item = RelationshipType(**values, system_defined=False)
    db.add(item)
    flush(db, "Relationship type")
    for endpoint in payload.applicability:
        db.add(RelationshipTypeApplicability(
            relationship_type_id=item.id,
            **endpoint.model_dump(),
        ))
    add_audit_event(
        db,
        action="relationship_type.created",
        target_type="relationship_type",
        target_id=item.id,
        actor=principal.user,
        summary="Relationship type created",
        metadata={"key": item.key, "name": item.name},
        request=request,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Relationship type key and name must be unique"
        ) from exc
    db.refresh(item)
    return _relationship_type_response(db, item, principal, context)


@relationship_types_router.patch(
    "/{type_id}", response_model=RelationshipTypeResponse
)
def update_relationship_type(
    type_id: uuid.UUID,
    payload: RelationshipTypeUpdate,
    request: Request,
    context: ReferenceUsageContext,
    principal: Principal = Depends(require_permission("relationship_types.manage")),
    db: Session = Depends(get_db),
):
    require_global(principal, "relationship_types.manage")
    changes = payload.model_dump(exclude_unset=True)
    affects_mappings = bool(changes.keys() & {
        "active", "directional", "allowed_source_asset_type_keys", "allowed_target_asset_type_keys",
    })
    if affects_mappings:
        mappings.lock_taxonomy(db, reference_edit=True)
        principal = refresh_mutation_principal(principal, db)
        require_global(principal, "relationship_types.manage")
    item = db.get(RelationshipType, type_id, populate_existing=affects_mappings)
    if item is None:
        raise HTTPException(status_code=404, detail="Relationship type not found")
    applicability = changes.pop("applicability", None)
    referenced_requirements = requirements_referencing(db, item.id) if changes.get("active") is False else []
    if "allowed_source_asset_type_keys" in changes:
        changes["allowed_source_asset_type_keys"] = _validated_asset_type_keys(
            db, changes["allowed_source_asset_type_keys"]
        )
    if "allowed_target_asset_type_keys" in changes:
        changes["allowed_target_asset_type_keys"] = _validated_asset_type_keys(
            db, changes["allowed_target_asset_type_keys"]
        )
    _change_type(db, item, changes, mapping_kind="relationship" if affects_mappings else None)
    if applicability is not None:
        existing = {
            (row.source_entity_type, row.target_entity_type): row
            for row in db.scalars(select(RelationshipTypeApplicability).where(
                RelationshipTypeApplicability.relationship_type_id == item.id
            ))
        }
        requested = {
            (row["source_entity_type"], row["target_entity_type"]): row
            for row in applicability
        }
        for pair, row in existing.items():
            if pair not in requested:
                db.delete(row)
        for pair, values in requested.items():
            if pair in existing:
                existing[pair].active = values.get("active", True)
            else:
                db.add(RelationshipTypeApplicability(relationship_type_id=item.id, **values))
    if changes.get("active") is False:
        invalidate_referencing_requirements(db, item.id, "Relationship Type")
        from app.services.knowledge_completeness import evaluate_assets_for_asset_type
        for profile_id in {requirement.asset_type_id for requirement in referenced_requirements}:
            evaluate_assets_for_asset_type(db, profile_id, actor_user_id=principal.user.id)
    add_audit_event(
        db,
        action="relationship_type.updated",
        target_type="relationship_type",
        target_id=item.id,
        actor=principal.user,
        summary="Relationship type updated",
        metadata={"key": item.key, "changed_fields": sorted(changes) + (["applicability"] if applicability is not None else [])},
        request=request,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Relationship type could not be updated") from exc
    db.refresh(item)
    return _relationship_type_response(db, item, principal, context)


@relationship_types_router.delete(
    "/{type_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_relationship_type(
    type_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_permission("relationship_types.manage")),
    db: Session = Depends(get_db),
) -> Response:
    require_global(principal, "relationship_types.manage")
    item = db.get(RelationshipType, type_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Relationship type not found")
    if item.system_defined:
        raise HTTPException(status_code=409, detail="System relationship types cannot be deleted")
    mappings.lock_taxonomy(db, reference_edit=True)
    principal = refresh_mutation_principal(principal, db)
    require_global(principal, "relationship_types.manage")
    item = db.get(RelationshipType, type_id, populate_existing=True)
    if item is None:
        raise HTTPException(status_code=404, detail="Relationship type not found")
    from app.models import ConnectorMapping
    if db.scalar(select(ConnectorMapping.id).where(ConnectorMapping.kind == "relationship", ConnectorMapping.target_key == item.key).limit(1)):
        raise HTTPException(409, "Relationship type is in use by Connector mappings; deactivate it or change the mappings first")
    requirement_references = requirements_referencing(db, item.id)
    if requirement_references:
        names = ", ".join(requirement.name for requirement in requirement_references[:5])
        raise HTTPException(status_code=409, detail=f"Relationship type is referenced by knowledge requirements: {names}. Deactivate it or update the requirements first.")
    count = db.scalar(
        select(func.count())
        .select_from(AssetRelationship)
        .where(AssetRelationship.relationship_type == item.key)
    )
    if count:
        raise HTTPException(
            status_code=409,
            detail="Relationship type is in use. Deactivate it instead of deleting it.",
        )
    typed_count = sum(int(db.scalar(query) or 0) for query in (
        select(func.count()).select_from(ServiceAssetDependency).where(ServiceAssetDependency.relationship_type_id == item.id),
        select(func.count()).select_from(ServiceDependency).where(ServiceDependency.relationship_type_id == item.id),
        select(func.count()).select_from(ServiceBusinessFunction).where(ServiceBusinessFunction.relationship_type_id == item.id),
    ))
    if typed_count:
        raise HTTPException(status_code=409, detail="Relationship type is used by Service history. Deactivate it instead of deleting it.")
    add_audit_event(
        db,
        action="relationship_type.deleted",
        target_type="relationship_type",
        target_id=item.id,
        actor=principal.user,
        summary="Unused custom relationship type deleted",
        metadata={"key": item.key, "name": item.name},
        request=request,
    )
    db.delete(item)
    commit(db, "Relationship type")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _validate_category(db: Session, category_id, current_id=None):
    category = db.get(AssetCategory, category_id) if category_id else None
    if category is None or (not category.active and category_id != current_id):
        raise HTTPException(status_code=422, detail="Select an active Asset Category")
    return category


def _validate_position(db, position_id, current_id=None):
    if position_id is None:
        return
    position = db.scalar(select(TopologyPosition).where(TopologyPosition.id == position_id).with_for_update(read=True))
    if position is None:
        raise HTTPException(422, "Unknown topology position")
    if not position.active and position_id != current_id:
        raise HTTPException(422, "Choose an active topology position")
