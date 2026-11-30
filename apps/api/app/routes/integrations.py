"""Global package management and safe scoped configured Integration views."""
from __future__ import annotations

from datetime import datetime, timezone
from contextlib import AsyncExitStack
from typing import Literal
from uuid import UUID
import re

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.audit import add_audit_event
from app.authorization import Principal, RequestContext, refresh_mutation_principal, require_global, require_permission, scope_condition
from app.database import get_db
from app.models import Customer, DiscoveryRun, InstalledConnectorPackage, Integration, Site
from app.release import Version
from app.services import connector_lifecycle as lifecycle
from app.services.integration_runtime import runtime
from app.services.integration_connections import UpdateRequiresConfiguration
from app.services.integration_transactions import run_integration_write

router = APIRouter(tags=["integrations"])
_CONNECTOR_ID = re.compile(r"[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*")


class PackageSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    version: str = Field(min_length=1, max_length=64)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    source: Literal['bootstrap', 'official'] = 'bootstrap'
    catalogue_sequence: int | None = Field(default=None, ge=2, le=2**53 - 1)
    catalogue_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    release_asset_id: int | None = Field(default=None, gt=0, le=2**53 - 1)
    confirm: Literal['install'] | None = None


def _id(connector_id: str):
    if len(connector_id) > 100 or not _CONNECTOR_ID.fullmatch(connector_id):
        raise HTTPException(404, "Connector not found")


def _installed(db):
    return {item.connector_id: item for item in db.scalars(
        select(InstalledConnectorPackage).order_by(InstalledConnectorPackage.connector_id))}


@router.get("/integrations")
def configured_integrations(context: RequestContext,
        principal: Principal = Depends(require_permission("integrations.view")), db: Session = Depends(get_db),
        creation_key: UUID | None = None, include_discovery: bool = False):
    return read_configured_integrations(
        db, context, principal, creation_key=creation_key, include_discovery=include_discovery,
    )


def read_configured_integrations(db, context, principal, *, creation_key=None, include_discovery=False,
                                 include_continuation=True, active_only=False, limit=500):
    statement = select(Integration, Customer.name, Site.name).join(Customer, Customer.id == Integration.customer_id).join(Site, Site.id == Integration.site_id).where(scope_condition(principal, "integrations.view", Integration.customer_id, Integration.site_id))
    if context.customer_id:
        statement = statement.where(Integration.customer_id == context.customer_id)
    if context.site_id:
        statement = statement.where(Integration.site_id == context.site_id)
    if (creation_key is not None or include_discovery) and (context.customer_id is None or context.site_id is None):
        raise HTTPException(422, "Select a Customer and Site for this integration query")
    if creation_key is not None:
        statement = statement.where(Integration.creation_key == creation_key)
    if active_only:
        statement = statement.where(Integration.retired_at.is_(None))
    # Preserve useful legacy identity/status without exposing endpoint, username
    # or secret references; no configuration/edit flow is added here.
    from app.services.integration_connections import available_execution_package, discovery_readiness, response
    from app.services.integration_secrets import AtlasEncryptedSecretProvider
    provider = AtlasEncryptedSecretProvider(db)
    result = []
    rows = db.execute(statement.order_by(Integration.name, Integration.id).limit(limit)).all()
    runs, continuation_runs = {}, {}
    if include_discovery and rows:
        ids = [item.id for item, _, _ in rows]
        runs = scoped_discovery_status(db, context, ids)
        if include_continuation:
            from app.services.onboarding import integration_decision_runs
            candidates = integration_decision_runs(context.customer_id, context.site_id).where(
                DiscoveryRun.integration_id.in_(ids),
            ).distinct(DiscoveryRun.integration_id).order_by(
                DiscoveryRun.integration_id, DiscoveryRun.started_at.desc(), DiscoveryRun.id.desc(),
            )
            continuation_runs = dict(db.execute(candidates).tuples().all())
    manifests = {}
    for item, customer_name, site_name in rows:
        if item.connector_id:
            value = response(item, provider, detail=False)
        else:
            value = {"id": item.id, "name": item.name, "connector_id": item.plugin_id,
                "customer_id": item.customer_id, "site_id": item.site_id, "status": item.status, "generic": False}
        if include_discovery:
            value["run"] = runs.get(item.id)
            if include_continuation:
                value["continuation_run_id"] = continuation_runs.get(item.id)
            if item.connector_id:
                value["connector_version"] = item.connector_version
                if item.connector_id not in manifests:
                    manifests[item.connector_id] = available_execution_package(db, item.connector_id)
                value.update(discovery_readiness(item, manifests[item.connector_id], value["configured_fields"]))
        result.append({**value, "customer_name": customer_name, "site_name": site_name})
    return result


def scoped_discovery_status(db, context, integration_ids):
    if not integration_ids:
        return {}
    from app.services.discovery_orchestration import active_run_condition
    # Match the active run before looking at history. An unsettled run can
    # still block another execution after its user-visible status is terminal.
    run = DiscoveryRun
    dispatch_state = case((run.execution_provenance.is_not(None), run.dispatch_state), else_=None).label("dispatch_state")
    fields = (run.id, run.integration_id, run.status, dispatch_state,
        run.started_at, run.finished_at, run.completed_at, run.observation_count)
    active_first = case((active_run_condition(), 0), else_=1)
    query = select(*fields).where(
        run.customer_id == context.customer_id, run.site_id == context.site_id,
        run.integration_id.in_(integration_ids), run.archived_at.is_(None),
    ).distinct(run.integration_id).order_by(run.integration_id, active_first, run.started_at.desc(), run.id.desc())
    return {row.integration_id: row._asdict() for row in db.execute(query)}


@router.get("/integration-runtime")
async def runtime_health(principal: Principal = Depends(require_permission("integration_runtime.view")), db: Session = Depends(get_db)):
    require_global(principal, "integration_runtime.view")
    return {**await runtime.health(), "installed_connector_count": len(_installed(db))}


def catalogue_entries(db, principal, health):
    from app.services.connector_catalogue import catalogue, bundled_official_conflict, BUNDLED_CONFLICT_MESSAGES
    entries = catalogue.entries(runtime=health, installed=_installed(db))
    if principal.can("integration_runtime.manage"):
        from app.services.integration_connections import validate_dependents
        from app.services.connector_mappings import unresolved_required_mappings
        from app.services.trusted_catalogue import retained_identity_history
        history = retained_identity_history(db)
        for entry in entries:
            if not entry["package_available"]:
                continue
            package = catalogue.get(entry["connector_id"], entry["version"])
            conflict = bundled_official_conflict(package, history)
            if conflict and entry["state"] != "installed":
                entry.update(state="withdrawn" if conflict == "bundled_package_withdrawn" else "unavailable",
                    supported_actions=[], message=BUNDLED_CONFLICT_MESSAGES[conflict])
                continue
            manifest = package.manifest
            required = unresolved_required_mappings(db, manifest)
            entry["required_unresolved_mappings"] = required
            if entry["state"] != "update_available":
                continue
            try:
                validate_dependents(db, manifest, lock=False)
            except UpdateRequiresConfiguration:
                entry.update(state="update_requires_configuration", supported_actions=[],
                    message="Review dependent connection configuration before updating.")
    return entries


@router.get("/integration-catalogue")
async def catalogue_list(principal: Principal = Depends(require_permission("integrations.view")), db: Session = Depends(get_db)):
    from app.services.connector_catalogue import installed_catalogue_entries
    from app.services.connector_contracts import ConnectorPackageError
    try:
        # Installed Manifest display is an additive global-view-only projection.
        # Scoped catalogue access retains its existing bootstrap-only contract.
        installed_entries = installed_catalogue_entries(_installed(db)) if principal.can("integration_runtime.view") else []
        return {"entries": catalogue_entries(db, principal, await runtime.health()), "installed_entries": installed_entries,
                "source": "bootstrap", "checked_at": datetime.now(timezone.utc).isoformat(), "verification_status": "metadata_verified"}
    except ConnectorPackageError:
        raise HTTPException(503, "The packaged Connector catalogue could not be verified") from None


@router.get("/integration-catalogue/status")
def official_catalogue_status(principal: Principal = Depends(require_permission("integration_runtime.view")),
        db: Session = Depends(get_db)):
    from app.services.trusted_catalogue import status
    from app.services.connector_catalogue import accepted_official_metadata
    require_global(principal, "integration_runtime.view")
    return {**status(db), "entries": accepted_official_metadata(
        db, include_mapping_requirements=principal.can("integration_runtime.manage"))}


class CatalogueRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


@router.post("/integration-catalogue/refresh")
def refresh_official_catalogue(request: Request, payload: CatalogueRefreshRequest | None = None,
        principal: Principal = Depends(require_permission("integration_runtime.manage")),
        db: Session = Depends(get_db)):
    from app.services.trusted_catalogue import refresh
    require_global(principal, "integration_runtime.manage")
    # No selection parameters, including query strings, are admitted.
    if request.query_params:
        raise HTTPException(422, "Catalogue refresh accepts no query parameters")
    return refresh(db, actor=principal.user, request=request)


@router.get("/integration-catalogue/{connector_id}")
async def catalogue_detail(connector_id: str, principal: Principal = Depends(require_permission("integrations.view")), db: Session = Depends(get_db)):
    from app.services.connector_catalogue import catalogue
    from app.services.connector_contracts import ConnectorPackageError
    _id(connector_id)
    try:
        entry = next((item for item in catalogue_entries(db, principal, await runtime.health())
                      if item["connector_id"] == connector_id), None)
    except ConnectorPackageError:
        raise HTTPException(503, "The packaged Connector catalogue could not be verified") from None
    if entry is None:
        raise HTTPException(404, "Connector not found")
    return entry


@router.get("/installed-connectors")
def installed_list(principal: Principal = Depends(require_permission("integration_runtime.view")), db: Session = Depends(get_db)):
    require_global(principal, "integration_runtime.view")
    return [lifecycle.installed_response(item, db=db) for item in _installed(db).values()]


@router.get("/installed-connectors/{connector_id}")
def installed_detail(connector_id: str, principal: Principal = Depends(require_permission("integration_runtime.view")), db: Session = Depends(get_db)):
    require_global(principal, "integration_runtime.view")
    _id(connector_id)
    active = db.get(InstalledConnectorPackage, connector_id)
    if active is None:
        raise HTTPException(404, "Installed Connector not found")
    return lifecycle.installed_response(active, db=db)


async def _install(connector_id: str, payload: PackageSelection, request: Request, principal: Principal, db: Session):
    from app.services.connector_catalogue import catalogue, compatibility, BUNDLED_CONFLICT_MESSAGES
    from app.services.connector_verification import ConnectorPackageError
    from app.services.connector_mappings import RequiredMappingsUnresolved, unresolved_required_mappings
    from app.services.catalogue_provider import ProviderBackoff
    require_global(principal, "integration_runtime.manage")
    _id(connector_id)
    stack = AsyncExitStack()
    remote_selection = None
    historical = False
    try:
        if payload.source == 'official':
            from app.services.remote_connector_packages import select_remote, require_confirmation
            remote_selection = select_remote(db, connector_id, payload.version)
            require_confirmation(remote_selection, payload)
            package = remote_selection.package
        else:
            if any(value is not None for value in (payload.catalogue_sequence, payload.catalogue_digest, payload.release_asset_id, payload.confirm)):
                raise HTTPException(422, 'Remote confirmation requires an official package selection')
            package = catalogue.get(connector_id, payload.version)
            historical = package.version != catalogue.get(connector_id).version
            if historical:
                current = db.get(InstalledConnectorPackage, connector_id, populate_existing=True)
                if current is None or current.verification_evidence.get("method") != "operator-local-release":
                    raise ConnectorPackageError("historical_bundle_requires_recovery")
        if not package.package_available or package.bundle_digest != "sha256:" + payload.digest:
            raise HTTPException(409, {"code": "package_selection_stale", "message": "A verified release bundle is not available for this selection"})
        health = await runtime.health()
        if health["status"] == "incompatible":
            raise HTTPException(409, {"code": "runtime_update_required", "message": "This Connector requires a compatible Atlas runtime"})
        if health["status"] != "healthy":
            raise HTTPException(409, {"code": "runtime_unavailable", "message": "The approved runtime must be healthy before package activation"})
        result = compatibility(package.manifest, health)
        if result["state"] not in {"compatible", "installable"}:
            raise HTTPException(409, {"code": result["state"], "message": "This Connector requires a compatible Atlas runtime"})
        verifier = catalogue.verifier() if remote_selection is None else None
        if remote_selection is not None:
            if health.get('packaging_mode') != 'docker_compose':
                raise HTTPException(409, {'code': 'remote_install_requires_docker', 'message': 'Remote installation currently supports Docker Compose. Native installations require operator staging.'})
            if unresolved_required_mappings(db, package.manifest):
                raise RequiredMappingsUnresolved()
            from app.services.remote_connector_packages import download_for_install
            package, verifier = await download_for_install(db, stack, remote_selection, payload)
        return await run_integration_write(
            _activate, db, connector_id, payload, request, principal, package, verifier, health,
            historical=historical,
        )
    except UpdateRequiresConfiguration:
        await run_in_threadpool(db.rollback)
        raise HTTPException(409, {"code": "update_requires_configuration", "message": "Review dependent connection configuration before updating. The active version is unchanged."}) from None
    except lifecycle.ConnectorInUse as exc:
        await run_in_threadpool(db.rollback)
        raise HTTPException(409, str(exc)) from None
    except RequiredMappingsUnresolved as exc:
        await run_in_threadpool(db.rollback)
        raise HTTPException(409, {"code": exc.code, "message": str(exc)}) from None
    except ProviderBackoff as exc:
        await run_in_threadpool(db.rollback)
        raise HTTPException(429 if exc.code == "source_rate_limited" else 503,
            {"code": exc.code, "message": "The provider asked Atlas to wait before retrying. Use an eligible bundled package or retry after the indicated time.",
             "retry_at": exc.retry_at.isoformat()}, headers={"Retry-After": str(exc.retry_after)}) from None
    except ConnectorPackageError as exc:
        await run_in_threadpool(db.rollback)
        raise HTTPException(409, {"code": exc.code, "message": BUNDLED_CONFLICT_MESSAGES.get(
            exc.code, "Connector package verification or installation was unsuccessful")}) from None
    except (OSError, ValueError, SQLAlchemyError):
        await run_in_threadpool(db.rollback)
        raise HTTPException(409, "Connector package activation was unsuccessful") from None
    except HTTPException:
        await run_in_threadpool(db.rollback)
        raise
    finally:
        await stack.aclose()


def _activate(db, connector_id, payload, request, principal, package, verifier, health, *, historical=False):
    try:
        lifecycle.lock_connector(db, connector_id)
        principal = refresh_mutation_principal(principal, db)
        require_global(principal, "integration_runtime.manage")
        current = db.get(InstalledConnectorPackage, connector_id, populate_existing=True)
        operator_handoff = (current is not None and payload.source == "bootstrap"
                            and current.verification_evidence.get("method") == "operator-local-release")
        # The existing root-authorized local restoration is checked independently
        # by lifecycle.activate, including the exact replacement tuple.
        if current and not operator_handoff and Version(current.version) > Version(package.version):
            raise HTTPException(409, {"code": "newer_package_installed", "message": "A newer Connector version is already installed"})
        # Activation validates all live generic owners against the new Manifest.
        # Legacy owners retain the conservative I1 update guard.
        if db.scalar(select(Integration.id).where(Integration.connector_id.is_(None), Integration.plugin_id == connector_id).limit(1)):
            raise lifecycle.ConnectorInUse("Legacy configured connections must be migrated before changing this Connector package")
        store = lifecycle.package_store()
        if historical:
            # The signed recovery workflow stages the replacement in the
            # reviewed ordinary store before API activation.
            store.verify_connector(connector_id, package.version, package.bundle_digest)
        stored = store.install(package, verifier)
        reference = {"connector_id": stored.connector_id, "version": stored.version, "digest": stored.bundle_digest.removeprefix("sha256:")}
        if from_thread.run(runtime.verify_connector, reference)["state"] != "verified":
            raise HTTPException(409, {"code": "runtime_package_verification_failed", "message": "The runtime could not verify this installed package"})
        if payload.source == "official":
            from app.services.connector_mappings import lock_taxonomy
            from app.services.remote_connector_packages import require_confirmation, select_remote

            lock_taxonomy(db)
            require_confirmation(select_remote(db, connector_id, payload.version, lock=True), payload)
        active = lifecycle.activate(db, stored, health, historical_recovery=historical)
        principal = refresh_mutation_principal(principal, db)
        require_global(principal, "integration_runtime.manage")
        add_audit_event(db, action="connector.activated", target_type="connector_package", actor=principal.user,
            summary="Verified Connector package activated", metadata=reference, request=request)
        db.commit()
        return lifecycle.installed_response(active, db=db)
    except BaseException:
        db.rollback()
        raise


@router.post("/integration-catalogue/{connector_id}/install")
async def install_connector(connector_id: str, payload: PackageSelection, request: Request,
        principal: Principal = Depends(require_permission("integration_runtime.manage")), db: Session = Depends(get_db)):
    return await _install(connector_id, payload, request, principal, db)


@router.post("/integration-catalogue/{connector_id}/activate")
async def activate_connector(connector_id: str, payload: PackageSelection, request: Request,
        principal: Principal = Depends(require_permission("integration_runtime.manage")), db: Session = Depends(get_db)):
    return await _install(connector_id, payload, request, principal, db)


@router.delete("/installed-connectors/{connector_id}")
def uninstall_connector(connector_id: str, request: Request,
        principal: Principal = Depends(require_permission("integration_runtime.manage")), db: Session = Depends(get_db)):
    require_global(principal, "integration_runtime.manage")
    _id(connector_id)
    lifecycle.lock_connector(db, connector_id)
    from app.services.connector_mappings import lock_taxonomy
    lock_taxonomy(db)
    active = db.get(InstalledConnectorPackage, connector_id)
    if active is None:
        raise HTTPException(404, "Installed Connector not found")
    try:
        lifecycle.require_unused(db, connector_id)
        lifecycle.require_local_revoked(active)
        reference = {"connector_id": active.connector_id, "version": active.version, "digest": active.bundle_digest}
        store = lifecycle.package_store()
        quarantine = store.quarantine_connector(connector_id)
        db.delete(active)
        add_audit_event(db, action="connector.uninstalled", target_type="connector_package", actor=principal.user,
            summary="Connector package deactivated; knowledge history retained", metadata=reference, request=request)
        db.commit()
        try:
            store.finish_remove(quarantine)
        except (OSError, ValueError):
            # Active authority is already removed. The quarantined directory
            # has no executable identity; report cleanup without restoring it.
            return {"status": "removed", "cleanup_pending": True, **reference}
        return {"status": "removed", "cleanup_pending": False, **reference}
    except UpdateRequiresConfiguration:
        db.rollback()
        raise HTTPException(409, {"code": "update_requires_configuration", "message": "Review dependent connection configuration before updating. The active version is unchanged."}) from None
    except lifecycle.ConnectorInUse as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from None
    except (OSError, ValueError, SQLAlchemyError):
        db.rollback()
        if "quarantine" in locals():
            try:
                store.restore(quarantine)
            except (OSError, ValueError):
                raise HTTPException(409, "Package removal could not be completed; administrator repair is required") from None
        raise HTTPException(409, "Connector package removal was unsuccessful") from None
