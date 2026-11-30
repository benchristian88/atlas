"""Knowledge provenance, discovery, assertion, and reconciliation routes."""

from __future__ import annotations

import uuid
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import or_, select, tuple_
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.audit import add_audit_event
from app.authorization import CurrentPrincipal, Principal, RequestContext, forbidden, refresh_mutation_principal, refresh_principal, require_permission, require_scope, scope_condition
from app.database import get_db
from app.services.knowledge_locks import lock_asset_identity_inventory, lock_subjects, decision_conflicts as _decision_conflicts, concurrent_decision as _concurrent_decision
from app.services.service_relationship_scope import visible_service_relationship_assertion
from app.models import (
    Customer,
    Asset,
    AssetRelationship,
    AssetInterface,
    AuditEvent,
    Network,
    DataSource,
    DiscoveryRun,
    Integration,
    KnowledgeAssertion,
    ReconciliationItem,
    Site,
)
from app.routes.crud_helpers import commit, flush, not_found
from app.schemas import (
    AssertionRetractionRequest,
    DataSourceCreate,
    DataSourceResponse,
    DiscoveryRunResponse,
    DiscoveryInventoryPage,
    DiscoveryInventoryPlan,
    DiscoveryInventoryResult,
    DiscoveryInventorySelection,
    DiscoveryReviewAcceptResponse,
    DiscoveryReviewPage,
    KnowledgeAssertionResponse,
    LifecycleReasonRequest,
    ProxmoxIdentityDecisionRequest,
    ProxmoxIdentityDecisionResponse,
    ReconciliationAcceptRequest,
    ReconciliationDecisionRequest,
    ReconciliationLinkAssetRequest,
    ReconciliationLinkTechnicalRequest,
    ReconciliationItemResponse,
    ReconciliationItemPageResponse,
    ReconciliationSummaryResponse,
    ReconciliationEntityResponse,
    ReconciliationEntityPageResponse,
    ReconciliationReviewSection,
    ReconciliationGroupAcceptRequest,
    ReconciliationGroupAcceptResponse,
    SimulatedDiscoveryRequest,
    SimulatedDiscoveryResponse,
)
from app.services.reconciliation import (
    RelationshipResolutionError,
    accept_item,
    canonical_asset_field,
    defer_item,
    link_item_to_asset,
    link_item_to_technical,
    resolve_asset_proposal,
    relationship_resolution,
    reject_item,
)
from app.services.knowledge_lifecycle import (
    ProvenanceGapConfirmationRequired,
    UnsafeDeletionError,
    archive_discovery_run,
    assertion_has_provenance_gap,
    can_delete_assertion,
    can_delete_discovery_run,
    delete_assertion,
    delete_discovery_run,
    restore_discovery_run,
    retract_assertion,
)
from app.services.simulated_discovery import run_simulation
from app.services.knowledge_changes import record_assertion_change
from app.utils.json_values import to_json_value
from app.services.reconciliation_listing import filtered_items, initial_fact_context, page_rows, stale_identity_item_ids
from app.services.proxmox_guest_bindings import STALE_PROPOSAL, GuestBindings
from app.services.reconciliation_entities import EntityReview, entity_page, item_version, SECTION_LIMIT
from app.services.discovery_review import DiscoveryReview
from app.services.discovery_inventory import (
    DiscoveryInventory, applied_target, dependencies, inventory_write_deadline, require_current_plan,
    verify_effect, verify_plan,
)
from app.services import icon_provider
from app.services.proxmox_guest_identity import (
    PRESENCE_PREDICATE, REVIEW_LABEL, REVIEW_REQUIRED, REVIEW_TYPE, proposal_guest_keys,
)

from app.services.proxmox_identity_decisions import IdentityReview, decide_review, lock_review

router = APIRouter(tags=["knowledge"])


def _context_match(context: RequestContext, customer_id: uuid.UUID, site_id: uuid.UUID | None) -> None:
    if context.customer_id is not None and context.customer_id != customer_id:
        raise HTTPException(status_code=403, detail="Customer does not match the active context")
    if context.site_id is not None and context.site_id != site_id:
        raise HTTPException(status_code=403, detail="Site does not match the active context")


def _validate_context(db: Session, customer_id: uuid.UUID, site_id: uuid.UUID | None) -> Customer:
    customer = db.get(Customer, customer_id)
    if customer is None:
        raise not_found("Customer")
    if site_id is not None:
        site = db.get(Site, site_id)
        if site is None or site.customer_id != customer_id:
            raise not_found("Site for customer")
    return customer


def _source_name(db: Session, source_id: uuid.UUID | None) -> str | None:
    source = db.get(DataSource, source_id) if source_id else None
    return source.name if source else None


def run_response(
    db: Session, run: DiscoveryRun, *, include_deletion_safety: bool = False
) -> dict:
    source_name = _source_name(db, run.data_source_id)
    if source_name is None and run.integration_id is not None:
        integration = db.get(Integration, run.integration_id)
        source_name = integration.name if integration else None
    return {
        "id": run.id,
        "integration_id": run.integration_id,
        "data_source_id": run.data_source_id,
        "customer_id": run.customer_id,
        "site_id": run.site_id,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at or run.completed_at,
        "summary": run.summary,
        "error_message": run.error_message,
        "created_by_user_id": run.created_by_user_id,
        "archived_at": run.archived_at,
        "archived_by_user_id": run.archived_by_user_id,
        "archive_reason": run.archive_reason,
        "coverage_key": run.coverage_key,
        "is_complete_snapshot": run.is_complete_snapshot,
        "completeness_status": run.completeness_status,
        "source_name": source_name,
        "deletion_safety": (
            can_delete_discovery_run(db, run).as_dict()
            if include_deletion_safety
            else None
        ),
        "created_at": run.created_at,
        "updated_at": run.updated_at,
        "execution_provenance": ({name: run.execution_provenance.get(name) for name in [
            "connector_id", "connector_version", "connector_digest", "manifest_version", "aip_version", "sdk_version",
            "sdk_digest", "runtime_type", "runtime_version", "protocol_version", "baseline_id", "baseline_version",
            "baseline_digest", "dependency_lock_digest", "packaging_mode", "trigger"]} if run.execution_provenance else None),
        "runtime_job_id": run.runtime_job_id,
        "dispatch_state": run.dispatch_state if run.execution_provenance else None,
        "dispatch_attempts": run.dispatch_attempts,
        "batch_count": run.batch_count,
        "observation_count": run.observation_count,
        "warning_count": run.warning_count,
        "source_version": run.source_version,
        "cancellation_requested_at": run.cancellation_requested_at,
        "debug_enabled": bool(run.debug_enabled),
        "diagnostics_summary": run.diagnostics_summary,
        "diagnostics_events": run.diagnostics_events or [],
    }


def assertion_response(
    db: Session, assertion: KnowledgeAssertion, *, include_deletion_safety: bool = True
) -> dict:
    # Server defaults are populated in PostgreSQL. These fallbacks keep the
    # presenter safe for detached/pre-migration objects used by imports and
    # tests without conflating source freshness with acceptance.
    if assertion.is_source_current is None:
        assertion.is_source_current = bool(assertion.is_current)
    if assertion.is_accepted is None:
        assertion.is_accepted = bool(
            assertion.is_current
            and assertion.confirmation_status == "confirmed"
            and assertion.retracted_at is None
        )
    result = KnowledgeAssertionResponse.model_validate(assertion).model_dump()
    value = assertion.value_json
    if assertion.subject_type == REVIEW_TYPE and isinstance(value, dict):
        value = {"guest_observed": value.get("guest_observed")}
    result["value_json"] = to_json_value(value)
    result["source_name"] = _source_name(db, assertion.data_source_id)
    result["deletion_safety"] = (
        can_delete_assertion(db, assertion).as_dict()
        if include_deletion_safety
        else None
    )
    result["provenance_gap_warning"] = assertion_has_provenance_gap(db, assertion)
    return to_json_value(result)


def reconciliation_response(db: Session, item: ReconciliationItem, principal: Principal, *, bindings_by_scope=None) -> dict:
    result = ReconciliationItemResponse.model_validate(item).model_dump()
    assertion = db.get(KnowledgeAssertion, item.assertion_id)
    result["source_name"] = _source_name(db, assertion.data_source_id) if assertion else None
    bindings = None
    if assertion and assertion.data_source_id and item.entity_type != REVIEW_TYPE:
        cache = bindings_by_scope if bindings_by_scope is not None else {}
        scope = (item.customer_id, item.site_id, assertion.data_source_id)
        if scope not in cache:
            # Even an epoch-zero source can commit a cutover before endpoint resolution.
            cache[scope] = GuestBindings.for_scope(db, item, assertion.data_source_id)
        bindings = cache[scope]
    run = db.get(DiscoveryRun, assertion.discovery_run_id) if assertion and assertion.discovery_run_id else None
    identifier = item.entity_id or (assertion.subject_id if assertion and assertion.subject_type == "asset" else None)
    asset = db.get(Asset, identifier) if item.entity_type == "asset" and identifier else None
    if asset and (asset.customer_id, asset.site_id) != (item.customer_id, item.site_id):
        asset = None
    from app.services.reconciliation import canonical_asset_snapshot, canonical_asset_field
    snapshot = canonical_asset_snapshot(item, asset)
    if canonical_asset_field(item):
        result["current_value_json"] = snapshot
    observed = item.observed_value_json if isinstance(item.observed_value_json, dict) else {}
    observed_name = observed.get("name") if item.entity_type == "asset" else None
    if not isinstance(observed_name, str) or not 0 < len(observed_name.strip()) <= 255:
        observed_name = None
    result.update(
        {
            "discovery_run_id": assertion.discovery_run_id if assertion else None,
            "data_source_id": assertion.data_source_id if assertion else None,
            "assertion_predicate": assertion.predicate if assertion else None,
            "discovery_run_status": run.status if run else None,
            "entity_name": asset.name if asset else (observed_name.strip() if observed_name else item.candidate_external_id),
            "last_observed_at": observed.get("last_observed_at"),
            "missing_since_run_id": observed.get("missing_since_run_id"),
            "missing_since_at": assertion.first_observed_at if assertion and item.category == "no_longer_observed" else None,
        }
    )
    if item.entity_type == REVIEW_TYPE:
        comparison = IdentityReview(db, item, assertion).present(principal)
        result.update(entity_name=REVIEW_LABEL, blocked_reason=REVIEW_REQUIRED, identity_review=comparison["review"],
                      discovery_run_id=comparison["discovery_run_id"], current_value_json=comparison["current"],
                      observed_value_json=comparison["observed"])
    if item.entity_type == "asset_relationship" and assertion is not None:
        resolution = relationship_resolution(db, item, persist_links=False, bindings=bindings, principal=principal)
        for field in (
            "source_external_id",
            "target_external_id",
            "resolved_source_asset_id",
            "resolved_target_asset_id",
            "resolved_source_name",
            "resolved_target_name",
            "source_resolution_status",
            "target_resolution_status",
            "blocked_reason",
            "current_relationship_id",
        ):
            result[field] = resolution.get(field)
        if bindings and (resolution["resolved_source_asset_id"] is None or resolution["resolved_target_asset_id"] is None):
            result["current_value_json"] = None
        result["observed_value_json"] = resolution
    if bindings and item.status in {"open", "deferred"} and bindings.stale(assertion, item=item):
        result["blocked_reason"] = STALE_PROPOSAL
    return to_json_value(result)


@router.get("/data-sources", response_model=list[DataSourceResponse])
def list_data_sources(
    context: RequestContext,
    principal: Principal = Depends(require_permission("integrations.view")),
    db: Session = Depends(get_db),
):
    query = select(DataSource).where(
        scope_condition(principal, "integrations.view", DataSource.customer_id, DataSource.site_id)
    )
    if context.customer_id is not None:
        query = query.where(DataSource.customer_id == context.customer_id)
    if context.site_id is not None:
        query = query.where(DataSource.site_id == context.site_id)
    return list(db.scalars(query.order_by(DataSource.name)))


@router.post("/data-sources", response_model=DataSourceResponse, status_code=status.HTTP_201_CREATED)
def create_data_source(
    payload: DataSourceCreate,
    request: Request,
    context: RequestContext,
    principal: Principal = Depends(require_permission("integrations.manage")),
    db: Session = Depends(get_db),
):
    _context_match(context, payload.customer_id, payload.site_id)
    require_scope(principal, "integrations.manage", payload.customer_id, payload.site_id)
    customer = _validate_context(db, payload.customer_id, payload.site_id)
    if customer.status != "active":
        raise HTTPException(status_code=409, detail="Data sources cannot be created for an inactive customer")
    if payload.site_id is not None and db.get(Site, payload.site_id).status != "active":
        raise HTTPException(status_code=409, detail="Data sources cannot be created for an inactive site")
    source = DataSource(**payload.model_dump())
    db.add(source)
    flush(db, "Data source")
    add_audit_event(
        db,
        action="data_source.created",
        target_type="data_source",
        target_id=source.id,
        actor=principal.user,
        workspace_id=customer.workspace_id,
        customer_id=source.customer_id,
        site_id=source.site_id,
        summary="Data source created",
        metadata={"name": source.name, "source_type": source.source_type},
        request=request,
    )
    commit(db, "Data source")
    db.refresh(source)
    return source


@router.get("/discovery-runs", response_model=list[DiscoveryRunResponse])
def list_discovery_runs(
    context: RequestContext,
    principal: Principal = Depends(require_permission("integrations.view")),
    limit: int = Query(default=100, ge=1, le=500),
    include_archived: bool = False,
    integration_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
):
    query = select(DiscoveryRun).where(
        scope_condition(principal, "integrations.view", DiscoveryRun.customer_id, DiscoveryRun.site_id)
    )
    if context.customer_id is not None:
        query = query.where(DiscoveryRun.customer_id == context.customer_id)
    if context.site_id is not None:
        query = query.where(DiscoveryRun.site_id == context.site_id)
    if not include_archived:
        query = query.where(DiscoveryRun.archived_at.is_(None))
    if integration_id is not None:
        query = query.where(DiscoveryRun.integration_id == integration_id)
    runs = db.scalars(query.order_by(DiscoveryRun.started_at.desc(), DiscoveryRun.id.desc()).limit(limit))
    return [run_response(db, run, include_deletion_safety=True) for run in runs]


@router.get("/discovery-runs/{run_id}", response_model=DiscoveryRunResponse)
def get_discovery_run(
    run_id: uuid.UUID,
    principal: Principal = Depends(require_permission("integrations.view")),
    db: Session = Depends(get_db),
):
    run = db.get(DiscoveryRun, run_id)
    if run is None:
        raise not_found("Discovery run")
    require_scope(principal, "integrations.view", run.customer_id, run.site_id, hide_existence=True)
    return run_response(db, run, include_deletion_safety=True)


def _lifecycle_run(
    db: Session, principal: Principal, run_id: uuid.UUID, permission: str
) -> DiscoveryRun:
    run = db.get(DiscoveryRun, run_id)
    if run is None:
        raise not_found("Discovery run")
    require_scope(
        principal,
        permission,
        run.customer_id,
        run.site_id,
        hide_existence=True,
    )
    return run


def _audit_run_lifecycle(
    db: Session,
    *,
    request: Request,
    principal: Principal,
    run: DiscoveryRun,
    action: str,
    metadata: dict | None = None,
) -> None:
    customer = db.get(Customer, run.customer_id)
    add_audit_event(
        db,
        action=f"discovery_run.{action}",
        target_type="discovery_run",
        target_id=run.id,
        actor=principal.user,
        workspace_id=customer.workspace_id if customer else None,
        customer_id=run.customer_id,
        site_id=run.site_id,
        summary=f"Discovery run {action}",
        metadata=metadata or {},
        request=request,
    )


@router.post(
    "/discovery-runs/{run_id}/archive", response_model=DiscoveryRunResponse
)
def archive_run(
    run_id: uuid.UUID,
    payload: LifecycleReasonRequest,
    request: Request,
    principal: Principal = Depends(require_permission("discovery_runs.archive")),
    db: Session = Depends(get_db),
):
    run = _lifecycle_run(db, principal, run_id, "discovery_runs.archive")
    try:
        archive_discovery_run(run, user=principal.user, reason=payload.reason)
        _audit_run_lifecycle(
            db,
            request=request,
            principal=principal,
            run=run,
            action="archived",
            metadata={"reason": payload.reason},
        )
        commit(db, "Discovery run archive")
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    db.refresh(run)
    return run_response(db, run, include_deletion_safety=True)


@router.post(
    "/discovery-runs/{run_id}/restore", response_model=DiscoveryRunResponse
)
def restore_run(
    run_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_permission("discovery_runs.archive")),
    db: Session = Depends(get_db),
):
    run = _lifecycle_run(db, principal, run_id, "discovery_runs.archive")
    previous_reason = run.archive_reason
    try:
        restore_discovery_run(run)
        _audit_run_lifecycle(
            db,
            request=request,
            principal=principal,
            run=run,
            action="restored",
            metadata={"previous_archive_reason": previous_reason},
        )
        commit(db, "Discovery run restore")
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    db.refresh(run)
    return run_response(db, run, include_deletion_safety=True)


@router.delete("/discovery-runs/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_run(
    run_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_permission("discovery_runs.delete")),
    db: Session = Depends(get_db),
):
    run = _lifecycle_run(db, principal, run_id, "discovery_runs.delete")
    try:
        safety = can_delete_discovery_run(db, run)
        if not safety.allowed:
            return JSONResponse(
                status_code=409,
                content=safety.conflict_payload(
                    "Discovery run cannot be deleted because it supports accepted knowledge"
                ),
            )
        audit_metadata = {"source_name": _source_name(db, run.data_source_id)}
        _audit_run_lifecycle(
            db,
            request=request,
            principal=principal,
            run=run,
            action="deleted",
            metadata=audit_metadata,
        )
        delete_discovery_run(db, run)
        commit(db, "Discovery run deletion")
    except UnsafeDeletionError as exc:
        db.rollback()
        return JSONResponse(
            status_code=409,
            content=exc.safety.conflict_payload(exc.detail),
        )
    except Exception:
        db.rollback()
        raise
    return None


@router.post("/discovery/simulate", response_model=SimulatedDiscoveryResponse)
def simulate_discovery(
    payload: SimulatedDiscoveryRequest,
    request: Request,
    context: RequestContext,
    principal: Principal = Depends(require_permission("discovery.simulate")),
    db: Session = Depends(get_db),
):
    _context_match(context, payload.customer_id, payload.site_id)
    if principal.can("discovery.simulate", payload.customer_id, payload.site_id):
        require_scope(principal, "discovery.simulate", payload.customer_id, payload.site_id)
    else:
        # Compatibility for callers holding the pre-v2 integration-management grant.
        require_scope(principal, "integrations.manage", payload.customer_id, payload.site_id)
    customer = _validate_context(db, payload.customer_id, payload.site_id)
    if customer.status != "active":
        raise HTTPException(status_code=409, detail="Discovery cannot run for an inactive customer")
    if payload.site_id is not None and db.get(Site, payload.site_id).status != "active":
        raise HTTPException(status_code=409, detail="Discovery cannot run for an inactive site")
    if payload.site_id is None and any(item.entity_kind == "asset" for item in payload.observations):
        raise HTTPException(status_code=422, detail="Asset observations require a site")
    try:
        run, evidence_count, assertion_count, items = run_simulation(
            db, payload=payload, user_id=principal.user.id
        )
        snapshot = run.snapshot_reconciliation
        add_audit_event(
            db,
            action="discovery.simulated",
            target_type="discovery_run",
            target_id=run.id,
            actor=principal.user,
            workspace_id=customer.workspace_id,
            customer_id=payload.customer_id,
            site_id=payload.site_id,
            summary="Simulated discovery completed",
            metadata=run.summary or {},
            request=request,
        )
        response = {
            "run": run_response(db, run),
            "evidence_records_created": evidence_count,
            "assertions_created": assertion_count,
            "reconciliation_items_created": len(items),
            "reconciliation_items": [
                reconciliation_response(db, item, principal) for item in items
            ],
            "baseline_run_id": snapshot.baseline_run_id,
            "observed_count": len(payload.observations),
            "new_count": sum(item.category in {"newly_discovered", "possible_duplicate"} for item in items),
            "changed_count": sum(item.category in {"changed", "contradiction", "inferred_relationship"} for item in items),
            "no_longer_observed_count": snapshot.no_longer_observed_count,
            "reobserved_count": snapshot.reobserved_count,
        }
        commit(db, "Simulated discovery")
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    return response


@router.get("/assertions", response_model=list[KnowledgeAssertionResponse])
def list_assertions(
    context: RequestContext,
    principal: Principal = Depends(require_permission("assets.view")),
    subject_type: str | None = None,
    subject_id: uuid.UUID | None = None,
    current_only: bool = True,
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    query = select(KnowledgeAssertion).where(
        scope_condition(principal, "assets.view", KnowledgeAssertion.customer_id, KnowledgeAssertion.site_id),
        visible_service_relationship_assertion(principal),
        or_(KnowledgeAssertion.subject_type != REVIEW_TYPE, scope_condition(
            principal, "reconciliation.view", KnowledgeAssertion.customer_id, KnowledgeAssertion.site_id))
    )
    if context.customer_id is not None:
        query = query.where(KnowledgeAssertion.customer_id == context.customer_id)
    if context.site_id is not None:
        query = query.where(KnowledgeAssertion.site_id == context.site_id)
    if subject_type:
        query = query.where(KnowledgeAssertion.subject_type == subject_type)
    if subject_id:
        query = query.where(KnowledgeAssertion.subject_id == subject_id)
    if current_only:
        query = query.where(KnowledgeAssertion.is_source_current.is_(True))
    assertions = db.scalars(query.order_by(KnowledgeAssertion.last_observed_at.desc()).limit(limit))
    return [assertion_response(db, assertion) for assertion in assertions]


def _lifecycle_assertion(
    db: Session, principal: Principal, assertion_id: uuid.UUID, permission: str, context=None,
) -> KnowledgeAssertion:
    assertion = db.get(KnowledgeAssertion, assertion_id)
    if assertion is None:
        raise not_found("Assertion")
    require_scope(
        principal,
        permission,
        assertion.customer_id,
        assertion.site_id,
        hide_existence=True,
    )
    if assertion.subject_type == REVIEW_TYPE and assertion.predicate == PRESENCE_PREDICATE:
        if context and ((context.customer_id and context.customer_id != assertion.customer_id)
                        or (context.site_id and context.site_id != assertion.site_id)):
            raise not_found("Assertion")
        for view_permission in ("assets.view", "reconciliation.view"):
            require_scope(principal, view_permission, assertion.customer_id, assertion.site_id, hide_existence=True)
    if assertion.data_source_id:
        db.get(DataSource, assertion.data_source_id, with_for_update={"key_share": True})
    lock_subjects(db, {assertion.subject_type: {assertion.subject_id}})
    assertion = db.get(KnowledgeAssertion, assertion_id, with_for_update=True, populate_existing=True)
    require_scope(principal, permission, assertion.customer_id, assertion.site_id, hide_existence=True)
    return assertion


def _audit_assertion_lifecycle(
    db: Session,
    *,
    request: Request,
    principal: Principal,
    assertion: KnowledgeAssertion,
    action: str,
    metadata: dict | None = None,
) -> None:
    customer = db.get(Customer, assertion.customer_id)
    add_audit_event(
        db,
        action=f"assertion.{action}",
        target_type="knowledge_assertion",
        target_id=assertion.id,
        actor=principal.user,
        workspace_id=customer.workspace_id if customer else None,
        customer_id=assertion.customer_id,
        site_id=assertion.site_id,
        summary=f"Knowledge assertion {action}",
        metadata={
            "predicate": assertion.predicate,
            "subject_type": assertion.subject_type,
            **(metadata or {}),
        },
        request=request,
    )


@router.get("/assertions/{assertion_id}", response_model=KnowledgeAssertionResponse)
def get_assertion(
    assertion_id: uuid.UUID,
    principal: Principal = Depends(require_permission("assets.view")),
    db: Session = Depends(get_db),
    context: RequestContext = None,
):
    assertion = _lifecycle_assertion(db, principal, assertion_id, "assets.view", context)
    return assertion_response(db, assertion)


@router.delete("/assertions/{assertion_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_assertion(
    assertion_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require_permission("assertions.delete")),
    db: Session = Depends(get_db),
    context: RequestContext = None,
):
    assertion = _lifecycle_assertion(db, principal, assertion_id, "assertions.delete", context)
    safety = can_delete_assertion(db, assertion)
    if not safety.allowed:
        return JSONResponse(
            status_code=409,
            content=safety.conflict_payload(
                REVIEW_REQUIRED if assertion.subject_type == REVIEW_TYPE and assertion.predicate == PRESENCE_PREDICATE
                else "Assertion cannot be deleted because it supports accepted knowledge"
            ),
        )
    try:
        _audit_assertion_lifecycle(
            db,
            request=request,
            principal=principal,
            assertion=assertion,
            action="deleted",
        )
        delete_assertion(db, assertion)
        commit(db, "Assertion deletion")
    except UnsafeDeletionError as exc:
        db.rollback()
        return JSONResponse(
            status_code=409,
            content=exc.safety.conflict_payload(exc.detail),
        )
    except Exception:
        db.rollback()
        raise
    return None


@router.post(
    "/assertions/{assertion_id}/retract", response_model=KnowledgeAssertionResponse
)
@_concurrent_decision
def retract_knowledge_assertion(
    assertion_id: uuid.UUID,
    payload: AssertionRetractionRequest,
    request: Request,
    principal: Principal = Depends(require_permission("assertions.retract")),
    db: Session = Depends(get_db),
    context: RequestContext = None,
):
    assertion = _lifecycle_assertion(db, principal, assertion_id, "assertions.retract", context)
    try:
        provenance_gap = retract_assertion(
            db,
            assertion,
            user=principal.user,
            reason=payload.reason,
            confirm_provenance_gap=payload.confirm_provenance_gap,
        )
        asset = db.get(Asset, assertion.subject_id) if assertion.subject_type == "asset" and assertion.subject_id else None
        record_assertion_change(
            db,
            assertion=assertion,
            change_type="assertion_retracted",
            entity_name=asset.name if asset else assertion.subject_external_id or assertion.subject_type,
            summary=f"Retracted {assertion.predicate} assertion",
            actor_user_id=principal.user.id,
            previous_value=assertion.value_json,
            new_value=None,
            metadata={"reason": payload.reason, "provenance_gap": provenance_gap},
            occurred_at=assertion.retracted_at,
        )
        _audit_assertion_lifecycle(
            db,
            request=request,
            principal=principal,
            assertion=assertion,
            action="retracted",
            metadata={
                "reason": payload.reason,
                "provenance_gap": provenance_gap,
                "operational_data_unchanged": True,
            },
        )
        commit(db, "Assertion retraction")
    except ProvenanceGapConfirmationRequired as exc:
        db.rollback()
        return JSONResponse(
            status_code=409,
            content={
                "detail": str(exc),
                "requires_confirmation": True,
                "operational_data_unchanged": True,
                "recommended_action": "retract_with_confirmation",
            },
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        db.rollback()
        raise
    db.refresh(assertion)
    return assertion_response(db, assertion)


@router.get("/reconciliation-items", response_model=list[ReconciliationItemResponse])
def list_reconciliation_items(
    context: RequestContext,
    principal: Principal = Depends(require_permission("reconciliation.view")),
    item_status: str | None = Query(default="open", alias="status"),
    category: str | None = None,
    source_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    query = filtered_items(context, principal, item_status=item_status, category=category,
                           source_id=source_id, run_id=run_id, entity_type=entity_type)
    if item_status in {"open", "deferred"} and run_id is None:
        stale = stale_identity_item_ids(db, query)
        if stale:
            query = query.where(ReconciliationItem.id.not_in(stale))
    items = db.scalars(query.order_by(ReconciliationItem.created_at.desc(), ReconciliationItem.id.desc()).limit(limit))
    bindings_by_scope = {}
    return [reconciliation_response(db, item, principal, bindings_by_scope=bindings_by_scope) for item in items]


@router.get("/reconciliation-items/page", response_model=ReconciliationItemPageResponse)
def list_reconciliation_item_page(
    context: RequestContext,
    principal: Principal = Depends(require_permission("reconciliation.view")),
    item_status: str | None = Query(default="open", alias="status"),
    category: str | None = None,
    source_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None, max_length=512),
    db: Session = Depends(get_db),
):
    query = filtered_items(context, principal, item_status=item_status, category=category,
                           source_id=source_id, run_id=run_id, entity_type=entity_type)
    if item_status in {"open", "deferred"} and run_id is None:
        stale = stale_identity_item_ids(db, query)
        if stale:
            query = query.where(ReconciliationItem.id.not_in(stale))
    items, total, next_cursor = page_rows(db, query, limit=limit, cursor=cursor)
    grouping, related = initial_fact_context(db, context, principal, items)
    bindings_by_scope = {}
    return {"items": [{**reconciliation_response(db, item, principal, bindings_by_scope=bindings_by_scope),
                       "initial_entity_item_id": grouping.get(item.id)}
                      for item in items], "total": total, "limit": limit, "next_cursor": next_cursor,
            "related_new_entities": [reconciliation_response(db, item, principal, bindings_by_scope=bindings_by_scope)
                                     for item in related]}


@router.get("/reconciliation-items/summary", response_model=ReconciliationSummaryResponse)
def reconciliation_summary(
    context: RequestContext,
    principal: Principal = Depends(require_permission("reconciliation.view")),
    db: Session = Depends(get_db),
):
    query = filtered_items(context, principal, item_status=None)
    rows = list(db.scalars(query))
    by_status: dict[str, int] = {}
    by_category: dict[str, int] = {}
    for item in rows:
        by_status[item.status] = by_status.get(item.status, 0) + 1
        by_category[item.category] = by_category.get(item.category, 0) + 1
    return {
        "by_status": by_status,
        "by_category": by_category,
        "actionable": sum(by_status.get(status, 0) for status in ("open", "deferred"))
                      - len(stale_identity_item_ids(db, query)),
    }


def _lock_decision_sources(db, identifiers):
    source_ids = select(KnowledgeAssertion.data_source_id).join(
        ReconciliationItem, ReconciliationItem.assertion_id == KnowledgeAssertion.id).where(
            ReconciliationItem.id.in_(identifiers))
    list(db.scalars(select(DataSource).where(DataSource.id.in_(source_ids)).order_by(DataSource.id)
                    .with_for_update(key_share=True).execution_options(populate_existing=True)))


def _refresh_decision_principal(db, principal):
    principal = refresh_principal(principal, db)
    if principal.database_backed and principal.user.force_password_change:
        raise forbidden()
    return principal


def _lock_decision_targets(db, items, *, asset_id=None, technical_id=None, site_review=None, inventory_entries=()):
    """Prelock all canonical subjects before any item/assertion row locks."""
    from app.models import EntitySourceLink
    targets, aliases = defaultdict(set), set()
    for entry in inventory_entries:
        targets["asset"].add(entry.asset_id)
        for reference in entry.references:
            targets[reference.kind].add(reference.target_id)
    claims = {claim.id: claim for claim in db.scalars(select(KnowledgeAssertion).where(
        KnowledgeAssertion.id.in_([item.assertion_id for item in items]))
        .execution_options(populate_existing=True))}
    for item in items:
        claim = claims.get(item.assertion_id)
        if claim is None:
            continue
        targets[item.entity_type].add(item.entity_id)
        targets[claim.subject_type].add(claim.subject_id)
        targets[claim.object_type].add(claim.object_id)
        if item.entity_type == REVIEW_TYPE:
            targets["asset"].add(item.entity_id)
        if asset_id:
            targets["asset"].add(asset_id)
        if site_review is not None and DiscoveryReview.is_asset_proposal(item):
            resolution = site_review.asset_resolution(item)
            if resolution is not None and resolution.asset is not None:
                targets["asset"].add(resolution.asset.id)
        if technical_id:
            targets[item.entity_type].add(technical_id)
        value = claim.value_json if isinstance(claim.value_json, dict) else {}
        for kind, external in ((claim.subject_type, claim.subject_external_id),
                               (claim.object_type, claim.object_external_id),
                               ("asset", value.get("asset_external_id")),
                               ("network", value.get("network_external_id"))):
            if claim.data_source_id and kind and external:
                aliases.add((item.customer_id, item.site_id, claim.data_source_id, kind, external))
        if claim.data_source_id:
            aliases.update((item.customer_id, item.site_id, claim.data_source_id, "asset", key)
                           for key in proposal_guest_keys(item, claim))
    if aliases:
        for link in db.scalars(select(EntitySourceLink).where(EntitySourceLink.ended_epoch.is_(None),
                tuple_(EntitySourceLink.customer_id, EntitySourceLink.site_id, EntitySourceLink.data_source_id,
                EntitySourceLink.entity_type, EntitySourceLink.external_id).in_(aliases))):
            targets["asset"].update({link.entity_id, link.interface_owner_id})
            targets["network"].add(link.network_id)
            targets["asset_interface"].add(link.interface_id)
    if targets["asset_interface"] - {None}:
        for interface in db.scalars(select(AssetInterface).where(AssetInterface.id.in_(targets["asset_interface"] - {None}))):
            targets["asset"].add(interface.asset_id)
    lock_subjects(db, targets)


def _changes_asset_identity(item):
    return item.entity_type == "asset" and (
        item.category in {"newly_discovered", "possible_duplicate"}
        or canonical_asset_field(item) in {"name", "hostname", "asset_type"}
    )


def _decision_item(db: Session, principal: Principal, item_id: uuid.UUID, expected_version=None, context=None,
                   *, asset_id=None, technical_id=None, accepting=False, exclusive_inventory=False) -> tuple[ReconciliationItem, Principal]:
    item = db.get(ReconciliationItem, item_id)
    if item is None:
        raise not_found("Reconciliation item")
    require_scope(principal, "reconciliation.decide", item.customer_id, item.site_id, hide_existence=True)
    if item.entity_type == REVIEW_TYPE:
        require_scope(principal, "assets.view", item.customer_id, item.site_id, hide_existence=True)
        require_scope(principal, "reconciliation.view", item.customer_id, item.site_id, hide_existence=True)
    if context and ((context.customer_id and context.customer_id != item.customer_id)
                    or (context.site_id and context.site_id != item.site_id)):
        raise not_found("Reconciliation item")
    if accepting and _changes_asset_identity(item):
        lock_asset_identity_inventory(db, item.site_id, exclusive=exclusive_inventory)
    # Sources, canonical subjects, items, assertions; shared with group decisions.
    _lock_decision_sources(db, [item_id])
    _lock_decision_targets(db, [item], asset_id=asset_id, technical_id=technical_id)
    item = db.get(ReconciliationItem, item_id, with_for_update=True, populate_existing=True)
    claim = db.get(KnowledgeAssertion, item.assertion_id, with_for_update=True, populate_existing=True)
    principal = _refresh_decision_principal(db, principal)
    require_scope(principal, "reconciliation.decide", item.customer_id, item.site_id, hide_existence=True)
    if item.entity_type == REVIEW_TYPE:
        require_scope(principal, "assets.view", item.customer_id, item.site_id, hide_existence=True)
        require_scope(principal, "reconciliation.view", item.customer_id, item.site_id, hide_existence=True)
    target = None
    if claim and item.entity_type in {"asset", "network", "asset_interface"}:
        identifier = item.entity_id or claim.subject_id
        if identifier is None and claim.data_source_id:
            from app.services.entity_resolution import technical_link
            link = technical_link(db, data_source_id=claim.data_source_id, customer_id=item.customer_id,
                site_id=item.site_id, entity_type=item.entity_type, external_id=claim.subject_external_id)
            identifier = ({"asset": link.entity_id, "network": link.network_id,
                           "asset_interface": link.interface_id}[item.entity_type]) if link else None
        target = db.get({"asset": Asset, "network": Network, "asset_interface": AssetInterface}[item.entity_type],
                        identifier) if identifier else None
    if expected_version:
        if claim is None or item_version(item, claim, target) != expected_version:
            raise HTTPException(409, "This proposal changed; refresh before deciding")
    elif target is not None and item.entity_type == "asset" and item.category in {"changed", "contradiction"}:
        from app.services.reconciliation import canonical_asset_field, canonical_asset_snapshot
        old = item.current_value_json if isinstance(item.current_value_json, dict) else {}
        field = canonical_asset_field(item)
        snapshot = canonical_asset_snapshot(item, target)
        if field and (snapshot is None or old.get("_canonical_updated_at") is None
                or old["_canonical_updated_at"] != to_json_value(target.updated_at)
                or old.get("field") != field or old.get("value") != snapshot.get("value")):
            raise HTTPException(409, "The canonical review cannot be verified; refresh and supply the reviewed proposal version")
    return item, principal


def _audit_decision(
    db: Session,
    *,
    request: Request,
    principal: Principal,
    item: ReconciliationItem,
    action: str,
    approved_icon_id: str | None = None,
) -> None:
    customer = db.get(Customer, item.customer_id)
    metadata = {"category": item.category, "entity_type": item.entity_type, "entity_id": item.entity_id}
    if approved_icon_id is not None:
        metadata["approved_icon_provider_id"] = approved_icon_id
    add_audit_event(
        db,
        action=f"reconciliation.{action}",
        target_type="reconciliation_item",
        target_id=item.id,
        actor=principal.user,
        workspace_id=customer.workspace_id if customer else None,
        customer_id=item.customer_id,
        site_id=item.site_id,
        summary=f"Reconciliation item {action}",
        metadata=metadata,
        request=request,
    )


def _specialized_acceptance_permission(item):
    if item.entity_type == "asset_relationship":
        return "relationships.create"
    if item.entity_type in {"network", "asset_interface"}:
        return "networks.create" if item.category == "newly_discovered" and item.entity_id is None else "networks.edit"
    return None


def _apply_acceptance(db, item, request, principal, payload, *, approved_icon_id=None):
    """One authorization, decision, Changes/completeness and audit path."""
    if permission := _specialized_acceptance_permission(item):
        require_scope(principal, permission, item.customer_id, item.site_id,
                      hide_existence=permission != "relationships.create")
    icon_url = None
    if approved_icon_id is not None:
        for permission in ("reconciliation.view", "assets.view", "assets.edit"):
            require_scope(principal, permission, item.customer_id, item.site_id, hide_existence=True)
        suggestion = icon_provider.proposal_match(item)
        catalog = icon_provider.index()
        if suggestion is None or suggestion.id != approved_icon_id:
            raise HTTPException(409, "The suggested icon changed; refresh and review this proposal")
        icon_url = catalog.source(suggestion)
    accepted = accept_item(
            db,
            item,
            principal.user,
            disposition=payload.disposition if payload else None,
            reason=payload.reason if payload else None,
            exception_review_at=payload.exception_review_at if payload else None,
            new_asset_icon_url=icon_url,
        )
    if payload and payload.reason is not None:
        item.decision_reason = payload.reason
    # Domain failures must escape before the completeness evaluator's isolated
    # savepoint; its implicit preflush must not swallow a decision failure.
    db.flush()
    from app.services.knowledge_completeness import evaluate_asset_safely
    if isinstance(accepted, Asset):
        evaluate_asset_safely(db, accepted, trigger_context="reconciliation_accepted", actor_user_id=principal.user.id)
    elif isinstance(accepted, AssetRelationship):
        for endpoint_id in {accepted.source_asset_id, accepted.target_asset_id}:
            endpoint = db.get(Asset, endpoint_id)
            if endpoint:
                evaluate_asset_safely(db, endpoint, trigger_context="reconciliation_relationship_accepted", actor_user_id=principal.user.id)
    _audit_decision(db, request=request, principal=principal, item=item, action="accepted",
                    approved_icon_id=approved_icon_id)
    return accepted


@router.post("/reconciliation-items/{item_id}/identity-decision", response_model=ProxmoxIdentityDecisionResponse)
@_concurrent_decision
def decide_proxmox_identity(item_id: uuid.UUID, payload: ProxmoxIdentityDecisionRequest, request: Request,
                            context: RequestContext, principal: CurrentPrincipal, db: Session = Depends(get_db)):
    review, principal = lock_review(db, item_id, principal, context, payload)
    result = decide_review(review, payload, principal, request)
    db.commit()
    return result


@router.post("/reconciliation-items/{item_id}/accept", response_model=ReconciliationItemResponse)
@_concurrent_decision
def accept_reconciliation_item(
    item_id: uuid.UUID,
    request: Request,
    payload: ReconciliationAcceptRequest | None = None,
    principal: Principal = Depends(require_permission("reconciliation.decide")),
    db: Session = Depends(get_db),
    context: RequestContext = None,
):
    approved_icon_id = payload.approved_icon_id if payload else None
    if approved_icon_id is not None and payload.expected_version is None:
        raise HTTPException(422, "Icon approval requires a reviewed proposal version")
    item, principal = _decision_item(db, principal, item_id, payload.expected_version if payload else None, context,
                                     accepting=True, exclusive_inventory=approved_icon_id is not None)
    if item.category == "no_longer_observed" and not (payload and payload.expected_version):
        raise HTTPException(409, "Absence decisions require a reviewed proposal version; refresh before deciding")
    try:
        _apply_acceptance(db, item, request, principal, payload, approved_icon_id=approved_icon_id)
    except RelationshipResolutionError as exc:
        db.rollback()
        return JSONResponse(status_code=409, content=exc.payload)
    if approved_icon_id is not None:
        principal = _refresh_decision_principal(db, principal)
        for permission in ("reconciliation.view", "reconciliation.decide", "assets.view", "assets.edit"):
            require_scope(principal, permission, item.customer_id, item.site_id, hide_existence=True)
    commit(db, "Reconciliation decision")
    db.refresh(item)
    return reconciliation_response(db, item, principal)


@router.post(
    "/reconciliation-items/{item_id}/link-asset",
    response_model=ReconciliationItemResponse,
)
@_concurrent_decision
def link_reconciliation_asset(
    item_id: uuid.UUID,
    payload: ReconciliationLinkAssetRequest,
    request: Request,
    principal: Principal = Depends(require_permission("reconciliation.decide")),
    db: Session = Depends(get_db),
    context: RequestContext = None,
):
    item, principal = _decision_item(db, principal, item_id, payload.expected_version, context, asset_id=payload.asset_id)
    asset = db.get(Asset, payload.asset_id)
    if asset is None or (asset.customer_id, asset.site_id) != (item.customer_id, item.site_id):
        raise not_found("Asset")
    require_scope(
        principal,
        "assets.edit",
        asset.customer_id,
        asset.site_id,
        hide_existence=True,
    )
    link_item_to_asset(
        db,
        item=item,
        asset=asset,
        user=principal.user,
        reason=payload.reason,
    )
    from app.services.knowledge_completeness import evaluate_asset_safely
    evaluate_asset_safely(db, asset, trigger_context="reconciliation_identity_linked", actor_user_id=principal.user.id)
    _audit_decision(db, request=request, principal=principal, item=item, action="linked")
    commit(db, "Asset identity link")
    db.refresh(item)
    return reconciliation_response(db, item, principal)


@router.post("/reconciliation-items/{item_id}/link-technical", response_model=ReconciliationItemResponse)
@_concurrent_decision
def link_reconciliation_technical(item_id: uuid.UUID, payload: ReconciliationLinkTechnicalRequest, request: Request,
        principal: Principal = Depends(require_permission("reconciliation.decide")), db: Session = Depends(get_db), context: RequestContext = None):
    item, principal = _decision_item(db, principal, item_id, payload.expected_version, context, technical_id=payload.entity_id)
    if item.entity_type not in {"network", "asset_interface"}:
        raise HTTPException(422, "This item is not a technical source identity")
    require_scope(principal, "networks.edit", item.customer_id, item.site_id, hide_existence=True)
    target = db.get(Network if item.entity_type == "network" else AssetInterface, payload.entity_id)
    owner = db.get(Asset, target.asset_id) if target is not None and item.entity_type == "asset_interface" else target
    if owner is None or (owner.customer_id, owner.site_id) != (item.customer_id, item.site_id):
        raise not_found("Technical entity")
    link_item_to_technical(db, item=item, target=target, user=principal.user, reason=payload.reason)
    _audit_decision(db, request=request, principal=principal, item=item, action="linked")
    commit(db, "Technical source identity link")
    return reconciliation_response(db, item, principal)


@router.post("/reconciliation-items/{item_id}/reject", response_model=ReconciliationItemResponse)
@_concurrent_decision
def reject_reconciliation_item(
    item_id: uuid.UUID,
    request: Request,
    payload: ReconciliationDecisionRequest | None = None,
    principal: Principal = Depends(require_permission("reconciliation.decide")),
    db: Session = Depends(get_db),
    context: RequestContext = None,
):
    item, principal = _decision_item(db, principal, item_id, payload.expected_version if payload else None, context)
    reject_item(db, item, principal.user, payload.reason if payload else None)
    _audit_decision(db, request=request, principal=principal, item=item, action="rejected")
    commit(db, "Reconciliation decision")
    db.refresh(item)
    return reconciliation_response(db, item, principal)


@router.post("/reconciliation-items/{item_id}/defer", response_model=ReconciliationItemResponse)
@_concurrent_decision
def defer_reconciliation_item(
    item_id: uuid.UUID,
    request: Request,
    payload: ReconciliationDecisionRequest | None = None,
    principal: Principal = Depends(require_permission("reconciliation.decide")),
    db: Session = Depends(get_db),
    context: RequestContext = None,
):
    item, principal = _decision_item(db, principal, item_id, payload.expected_version if payload else None, context)
    defer_item(db, item, principal.user, payload.reason if payload else None)
    _audit_decision(db, request=request, principal=principal, item=item, action="deferred")
    commit(db, "Reconciliation decision")
    db.refresh(item)
    return reconciliation_response(db, item, principal)


@router.get("/reconciliation-entities", response_model=ReconciliationEntityPageResponse)
def list_reconciliation_entities(
    context: RequestContext,
    principal: Principal = Depends(require_permission("reconciliation.view")),
    item_status: str = Query(default="open", alias="status", pattern="^(open|deferred|resolved|accepted|rejected|exception)$"),
    category: str | None = None,
    section: str | None = Query(default=None, pattern="^(facts|relationships|network)$"),
    search: str = Query(default="", max_length=255),
    source_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=1024),
    db: Session = Depends(get_db),
):
    return entity_page(db, context, principal, limit=limit, cursor=cursor, item_status=item_status,
                       category=category, section=section, search=search, source_id=source_id,
                       run_id=run_id, entity_type=entity_type)


def _discovery_review_context(context, principal):
    from app.routes.onboarding import require_onboarding_enabled
    from app.services.onboarding import require_site_access

    require_onboarding_enabled()
    if context.customer_id is None or context.site_id is None:
        raise HTTPException(422, "Select a Customer and Site for Discovery Review")
    require_site_access(principal, context.customer_id, context.site_id, manage=False)


@router.get("/reconciliation-entities/discovery-review", response_model=DiscoveryReviewPage)
def list_discovery_review(
    context: RequestContext, principal: CurrentPrincipal, response: Response,
    search: str = Query(default="", max_length=255), source_id: uuid.UUID | None = None,
    category: str | None = Query(default=None, max_length=100),
    offset: int = Query(default=0, ge=0), limit: int = Query(default=40, ge=1, le=100),
    decision_id: list[uuid.UUID] = Query(default=[], max_length=100),
    db: Session = Depends(get_db),
):
    _discovery_review_context(context, principal)
    response.headers["Cache-Control"] = "no-store"
    return DiscoveryReview(db, context, principal).page(
        search=search, source_id=source_id, category=category, offset=offset, limit=limit,
        decision_ids=decision_id,
    )


@router.get("/reconciliation-entities/discovery-review/inventory", response_model=DiscoveryInventoryPage)
def list_discovery_inventory(
    context: RequestContext, principal: CurrentPrincipal, response: Response,
    search: str = Query(default="", max_length=255), source_id: uuid.UUID | None = None,
    category: str | None = Query(default=None, max_length=100),
    offset: int = Query(default=0, ge=0), limit: int = Query(default=40, ge=1, le=100),
    decision_id: list[uuid.UUID] = Query(default=[], max_length=100),
    db: Session = Depends(get_db),
):
    _discovery_review_context(context, principal)
    response.headers["Cache-Control"] = "no-store"
    return DiscoveryInventory(DiscoveryReview(db, context, principal)).page(
        search=search, source_id=source_id, category=category, offset=offset, limit=limit, decision_ids=decision_id,
    )


@router.post("/reconciliation-entities/discovery-review/plan", response_model=DiscoveryInventoryPlan)
def prepare_discovery_inventory(
    payload: DiscoveryInventorySelection, response: Response, context: RequestContext,
    principal: CurrentPrincipal, db: Session = Depends(get_db),
):
    _discovery_review_context(context, principal)
    for permission in ("reconciliation.view", "reconciliation.decide"):
        require_scope(principal, permission, context.customer_id, context.site_id, hide_existence=True)
    response.headers["Cache-Control"] = "no-store"
    return DiscoveryInventory(DiscoveryReview(db, context, principal)).prepare(payload, context, principal)


@router.get("/reconciliation-entities/{entity_id}", response_model=ReconciliationEntityResponse)
def get_reconciliation_entity(
    entity_id: uuid.UUID, context: RequestContext,
    principal: Principal = Depends(require_permission("reconciliation.view")),
    db: Session = Depends(get_db),
):
    review = EntityReview(db, context, principal)
    key = review.key_for(entity_id)
    # A focused prerequisite includes its unresolved work, including deferred
    # work, plus the parent as context. It never resurrects resolved children.
    return review.present_group(key, [row for row in review.groups[key] if row.status in {"open", "deferred"}])


@router.get("/reconciliation-entities/{entity_id}/section", response_model=ReconciliationReviewSection)
def get_reconciliation_entity_section(
    entity_id: uuid.UUID, context: RequestContext,
    section: str = Query(pattern="^(facts|relationships|network)$"),
    offset: int = Query(default=0, ge=0),
    item_status: str = Query(default="open", alias="status", pattern="^(open|deferred|resolved|accepted|rejected|exception|active)$"),
    category: str | None = None,
    principal: Principal = Depends(require_permission("reconciliation.view")),
    db: Session = Depends(get_db),
):
    review = EntityReview(db, context, principal)
    key = review.key_for(entity_id)
    parent = review.parents_by_key.get(key)
    rows = [row for row in review.groups[key] if (not parent or row.id != parent.id)
            and review.section(row) == section
            and (row.status in {"open", "deferred"} if item_status == "active" else review.matches(row, {"item_status": item_status, "category": category}))]
    from app.services.reconciliation_entities import SECTION_LABELS
    return {"key": section, "label": SECTION_LABELS[section], "total": len(rows),
            "blocked_count": sum(row.status in {"open", "deferred"} and not review.eligibility(row)["can_accept"] for row in rows),
            "warnings": sorted(set(review.eligibility(row)["blocked_reason"] for row in rows if row.status in {"open", "deferred"} and not review.eligibility(row)["can_accept"])),
            "items": [review.present_item(row) for row in rows[offset:offset + SECTION_LIMIT]],
            "next_offset": offset + SECTION_LIMIT if len(rows) > offset + SECTION_LIMIT else None}


@router.post("/reconciliation-entities/discovery-review/accept", response_model=DiscoveryReviewAcceptResponse)
@_concurrent_decision
def accept_discovery_review(
    payload: ReconciliationGroupAcceptRequest, request: Request, context: RequestContext,
    principal: Principal = Depends(require_permission("reconciliation.decide")),
    db: Session = Depends(get_db),
):
    _discovery_review_context(context, principal)
    for permission in ("reconciliation.view", "reconciliation.decide"):
        require_scope(principal, permission, context.customer_id, context.site_id, hide_existence=True)
    if len(payload.items) > 100:
        raise HTTPException(422, "Discovery Review accepts up to 100 reviewed proposals")
    return _accept_review_items(db, context, principal, payload, request)


@router.post("/reconciliation-entities/{entity_id}/accept", response_model=ReconciliationGroupAcceptResponse)
@_concurrent_decision
def accept_reconciliation_entity(
    entity_id: uuid.UUID, payload: ReconciliationGroupAcceptRequest, request: Request, context: RequestContext,
    principal: Principal = Depends(require_permission("reconciliation.decide")),
    db: Session = Depends(get_db),
):
    return _accept_review_items(db, context, principal, payload, request, entity_id=entity_id)


def _refresh_discovery_acceptance(db, context, principal, permissions, *, inventory_plan=None):
    try:
        if inventory_plan is None:
            principal = _refresh_decision_principal(db, principal)
        else:
            # Authoritative account, session generation and restore epoch checks.
            principal = refresh_mutation_principal(principal, db)
            require_current_plan(inventory_plan)
        _discovery_review_context(context, principal)
        for permission in permissions:
            require_scope(principal, permission, context.customer_id, context.site_id,
                          hide_existence=permission != "relationships.create")
    except HTTPException:
        # A revoked grant invalidates the entire bounded operation, including
        # writes in released item savepoints. Return no buffered results.
        db.rollback()
        raise
    return principal


def _lock_discovery_integrations(db, context, review, requested):
    # Retirement takes the Integration lock before a Run. Ingestion uses
    # the Integration and then the canonical source and subject locks.
    run_ids = {review.claims[identifier].discovery_run_id for identifier in requested}
    source_ids = {review.claims[identifier].data_source_id for identifier in requested}
    integrations = select(DiscoveryRun.integration_id).where(DiscoveryRun.id.in_(run_ids))
    list(db.scalars(select(Integration.id).where(
        or_(Integration.id.in_(integrations), Integration.data_source_id.in_(source_ids)),
        Integration.customer_id == context.customer_id, Integration.site_id == context.site_id,
    ).order_by(Integration.id).with_for_update(read=True)))


def _lock_review_proposals(db, requested):
    locked = list(db.scalars(select(ReconciliationItem).where(ReconciliationItem.id.in_(requested)).order_by(
        ReconciliationItem.id).with_for_update().execution_options(populate_existing=True)))
    list(db.scalars(select(KnowledgeAssertion).where(KnowledgeAssertion.id.in_(
        [row.assertion_id for row in locked])).order_by(KnowledgeAssertion.id).with_for_update().execution_options(populate_existing=True)))
    return locked


INVENTORY_DECISION = "reconciliation.inventory_reviewed"


def _inventory_receipt(db, context, principal, plan_id):
    return db.scalar(select(AuditEvent).where(
        AuditEvent.event_type == INVENTORY_DECISION, AuditEvent.target_id == plan_id,
        AuditEvent.user_id == principal.user.id,
        AuditEvent.customer_id == context.customer_id, AuditEvent.site_id == context.site_id,
    ))


@router.get("/reconciliation-entities/discovery-review/receipts/{plan_id}", response_model=DiscoveryInventoryResult)
def read_discovery_inventory_receipt(
    plan_id: uuid.UUID, response: Response, context: RequestContext,
    principal: CurrentPrincipal, db: Session = Depends(get_db),
):
    _discovery_review_context(context, principal)
    require_scope(principal, "reconciliation.view", context.customer_id, context.site_id, hide_existence=True)
    receipt = _inventory_receipt(db, context, principal, plan_id)
    if receipt is None:
        raise HTTPException(404, "Inventory approval receipt not found", headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    return receipt.metadata_["result"]


@router.post("/reconciliation-entities/discovery-review/execute", response_model=DiscoveryInventoryResult)
@_concurrent_decision
def execute_discovery_inventory(
    payload: DiscoveryInventoryPlan, request: Request, context: RequestContext,
    principal: CurrentPrincipal, db: Session = Depends(get_db),
):
    _discovery_review_context(context, principal)
    verify_plan(context, principal, payload)
    permissions = {"reconciliation.view", "reconciliation.decide"}
    for entry in payload.items:
        if entry.action in {"create_asset", "associate_asset"} or any(ref.kind == "asset" for ref in entry.references):
            permissions.add("assets.view")
        if entry.action in {"create_network", "create_interface"}:
            permissions.add("networks.create")
        if entry.action == "confirm_configuration" or (
            entry.action == "confirm_fact" and any(ref.kind != "asset" for ref in entry.references)
        ):
            permissions.add("networks.edit")
        if entry.action == "add_relationship":
            permissions.add("relationships.create")
        if entry.icon_id:
            permissions.add("assets.edit")
    permissions = sorted(permissions)
    principal = _refresh_discovery_acceptance(db, context, principal, permissions, inventory_plan=payload)
    with inventory_write_deadline(db, payload, principal.session_claims.expires_at):
        return _apply_discovery_inventory(payload, request, context, principal, db, permissions)


def _apply_discovery_inventory(payload, request, context, principal, db, permissions):
    lock_asset_identity_inventory(db, context.site_id, exclusive=True)
    principal = _refresh_discovery_acceptance(db, context, principal, permissions, inventory_plan=payload)
    receipt = _inventory_receipt(db, context, principal, payload.id)
    if receipt is not None:
        return receipt.metadata_["result"]

    requested = {entry.id for entry in payload.items}
    review = EntityReview(db, context, principal)
    if not requested <= review.items.keys():
        raise HTTPException(409, "Inventory membership changed. Review the current inventory.")
    _lock_discovery_integrations(db, context, review, requested)
    _lock_decision_sources(db, requested)
    _lock_decision_targets(db, [review.items[identifier] for identifier in requested], inventory_entries=payload.items)
    _lock_review_proposals(db, requested)
    principal = _refresh_discovery_acceptance(db, context, principal, permissions, inventory_plan=payload)
    inventory = DiscoveryInventory(DiscoveryReview(db, context, principal))
    if not requested <= inventory.review.items.keys():
        raise HTTPException(409, "Inventory membership changed. Review the current inventory.")
    result = {name: [] for name in ("accepted", "already_resolved", "blocked", "failed")}
    result["icons_applied"] = 0
    resolved = {}
    for entry in payload.items:
        principal = _refresh_discovery_acceptance(db, context, principal, permissions, inventory_plan=payload)
        item = inventory.review.items[entry.id]
        label = inventory.review.present_item(item)["label"]
        outcome = {"id": entry.id, "label": label}
        if item.status not in {"open", "deferred"}:
            result["already_resolved"].append({**outcome, "reason": f"Already {item.status}"})
            continue
        if missing := dependencies(entry) - resolved.keys():
            names = ", ".join(dict.fromkeys(ref.name for ref in entry.references if ref.prerequisite_id in missing))
            result["blocked"].append({**outcome, "reason": f"Prerequisite not accepted by this approval: {names}"})
            continue
        current = inventory.entries.get(entry.id)
        if current != entry.model_copy(update={"icon_id": None}):
            reason = inventory.exceptions.get(entry.id, "This proposal or its target changed. Review it again.")
            result["failed"].append({**outcome, "reason": reason})
            continue
        try:
            with db.begin_nested():
                claim = inventory.review.claims[entry.id]
                if entry.action in {"create_asset", "associate_asset"}:
                    asset = resolve_asset_proposal(db, item, claim).asset
                    if (asset.id if asset else None) != entry.asset_id:
                        raise HTTPException(409, "The Asset identity changed. Review the proposed target again.")
                if entry.action in {"create_network", "create_interface"} and applied_target(
                    db, item, claim, item.entity_type, item.candidate_external_id,
                ) is not None:
                    raise HTTPException(409, "The source identity now has a canonical target. Review it again.")
                accepted = _apply_acceptance(db, item, request, principal, None, approved_icon_id=entry.icon_id)
                verify_effect(entry, item, accepted, resolved)
                db.flush()
            resolved[entry.id] = item.entity_id
            result["accepted"].append(outcome)
            result["icons_applied"] += int(entry.icon_id is not None)
        except RelationshipResolutionError:
            result["blocked"].append({**outcome, "reason": "Relationship endpoints are unresolved. Review its prerequisites."})
        except HTTPException as exc:
            result["failed"].append({**outcome, "reason": exc.detail if isinstance(exc.detail, str) else "Review this proposal individually"})
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) not in {"23505", "40001", "40P01", "55P03"}:
                raise
            result["failed"].append({**outcome, "reason": "A concurrent change prevented acceptance. Review the current proposal."})
    customer = db.get(Customer, context.customer_id)
    add_audit_event(db, action=INVENTORY_DECISION, target_type="discovery_inventory_plan", target_id=payload.id,
        actor=principal.user, workspace_id=customer.workspace_id, customer_id=context.customer_id, site_id=context.site_id,
        summary="Discovery inventory review completed", metadata={"result": result}, request=request)
    db.flush()
    _refresh_discovery_acceptance(db, context, principal, permissions, inventory_plan=payload)
    commit(db, "Discovery inventory approval")
    return result


def _accept_review_items(db, context, principal, payload, request, *, entity_id=None):
    review = EntityReview(db, context, principal)
    discovery = entity_id is None
    key = None if discovery else review.key_for(entity_id)
    requested = {entry.id: entry.version for entry in payload.items}
    if len(requested) != len(payload.items):
        raise HTTPException(422, "Each reconciliation item may be requested only once")
    if any(identifier not in review.items or (not discovery and review.group_for_item[identifier] != key)
           for identifier in requested):
        raise HTTPException(404, "Reconciliation items not found in this entity")
    submitted = [review.items[identifier] for identifier in requested]
    lock_asset_identity_inventory(db, *(item.site_id for item in submitted if _changes_asset_identity(item)),
                                  exclusive=discovery)
    if discovery:
        additional_permissions = {_specialized_acceptance_permission(item) for item in submitted
                                  if item.status in {"open", "deferred"}} | {"assets.view"}
        # A caller who never had an optional permission does not get it from
        # the batch. A grant used to review or apply this batch must stay valid.
        permissions = ("reconciliation.view", "reconciliation.decide", *sorted(
            key for key in additional_permissions if key and principal.can(key, context.customer_id, context.site_id)
        ))
        _lock_discovery_integrations(db, context, review, requested)
    # Lock in deterministic order and refresh the identity map. Individual
    # decisions use these same row locks, so concurrent requests cannot both win.
    _lock_decision_sources(db, requested)
    if discovery:
        # Prelock existing association targets in the canonical subject order,
        # including matches that have no source link yet.
        principal = _refresh_discovery_acceptance(db, context, principal, permissions)
        review = EntityReview(db, context, principal)
        site_review = DiscoveryReview(db, context, principal, review=review)
        submitted = [review.items[identifier] for identifier in requested if identifier in review.items]
    else:
        site_review = None
    _lock_decision_targets(db, submitted, site_review=site_review)
    locked = _lock_review_proposals(db, requested)
    for kind, model in (("network", Network), ("asset_interface", AssetInterface)):
        identifiers = {row.entity_id or db.get(KnowledgeAssertion, row.assertion_id).subject_id
                       for row in locked if row.entity_type == kind}
        identifiers.discard(None)
        if identifiers:
            list(db.scalars(select(model).where(model.id.in_(identifiers)).order_by(model.id).with_for_update()
                            .execution_options(populate_existing=True)))
    if discovery:
        principal = _refresh_discovery_acceptance(db, context, principal, permissions)
    else:
        principal = _refresh_decision_principal(db, principal)
        if not principal.can_anywhere("reconciliation.decide"):
            raise forbidden()
    review = EntityReview(db, context, principal)
    site_review = DiscoveryReview(db, context, principal, review=review) if discovery else None
    previously_blocked = {item.id for item, reason in site_review.classify() if reason} if discovery else set()
    key = None if discovery else review.key_for(entity_id)
    if len(locked) != len(requested) or any(identifier not in review.items
            or (not discovery and review.group_for_item[identifier] != key) for identifier in requested):
        raise HTTPException(409, "Entity membership changed; refresh before deciding")
    result = {name: [] for name in ("accepted", "already_resolved", "blocked", "failed")}
    pending = []
    for identifier, version in requested.items():
        item = review.items[identifier]
        entry = {"id": item.id, "label": review.present_item(item)["label"]}
        if item.status not in {"open", "deferred"}:
            result["already_resolved"].append({**entry, "reason": f"Already {item.status}"})
        elif discovery and (reason := site_review.batch_exclusion(item)):
            result["blocked"].append({**entry, "reason": reason})
        elif (site_review.batch_version(item) if discovery else review.version(item)) != version:
            result["failed"].append({**entry, "reason": _stale_review_reason(item, discovery)})
        else:
            pending.append(item.id)

    def phase(identifier):
        item, claim = review.items[identifier], review.claims[identifier]
        if item.entity_type == "asset" and item.category in {"newly_discovered", "possible_duplicate"}:
            return 0
        if item.entity_type in {"network", "asset_interface"} and claim.fact_metadata is None:
            return 1
        return 3 if item.entity_type == "asset_relationship" else 2

    phases = {number: [identifier for identifier in pending if phase(identifier) == number] for number in range(4)}
    for identifiers in phases.values():
        if not identifiers:
            continue
        for identifier in sorted(identifiers, key=str):
            # Ordinary group acceptance can resolve prerequisites. Discovery
            # Review admitted only the still-eligible versioned set above.
            if discovery:
                principal = _refresh_discovery_acceptance(db, context, principal, permissions)
            review = EntityReview(db, context, principal)
            item = review.items[identifier]
            entry = {"id": item.id, "label": review.present_item(item)["label"]}
            eligibility = review.eligibility(item)
            if discovery:
                site_review.refresh_projection(review)
                reason = site_review.batch_exclusion(item)
            else:
                reason = eligibility["blocked_reason"]
            if reason:
                result["blocked"].append({**entry, "reason": reason})
                continue
            if discovery and site_review.batch_version(item) != requested[identifier]:
                result["failed"].append({**entry, "reason": _stale_review_reason(item, discovery)})
                continue
            if discovery:
                permission = _specialized_acceptance_permission(item)
                if permission and permission not in permissions:
                    permissions = (*permissions, permission)
                principal = _refresh_discovery_acceptance(db, context, principal, permissions)
            try:
                with db.begin_nested():
                    _apply_acceptance(db, item, request, principal, ReconciliationDecisionRequest(reason=payload.reason))
                    db.flush()
                result["accepted"].append(entry)
            except RelationshipResolutionError:
                result["blocked"].append({**entry, "reason": "Relationship endpoints are unresolved; refresh to review prerequisites"})
            except HTTPException as exc:
                result["failed"].append({**entry, "reason": exc.detail if isinstance(exc.detail, str) else "This item could not be accepted"})
            except DBAPIError as exc:
                if getattr(exc.orig, "sqlstate", None) not in {"23505", "40001", "40P01", "55P03"}:
                    raise
                result["failed"].append({**entry, "reason": "A concurrent change prevented acceptance; refresh and review this item"})
    if discovery:
        site_review = DiscoveryReview(db, context, principal)
        newly_eligible = [item for item, reason in site_review.classify() if item.id in previously_blocked and reason is None]
        result["newly_eligible_total"] = len(newly_eligible)
        result["newly_eligible"] = [
            {"id": item.id, "label": site_review.review.present_item(item)["label"],
             "reason": site_review.review.display(site_review.review.group_for_item[item.id])["name"]}
            for item in newly_eligible[:100]
        ]
        _refresh_discovery_acceptance(db, context, principal, permissions)
    commit(db, "Entity reconciliation decisions")
    return result


def _stale_review_reason(item, discovery):
    if discovery and DiscoveryReview.is_asset_proposal(item):
        return "This proposal changed. Review its current asset identity before confirming again."
    return "This proposal changed; refresh before deciding"
