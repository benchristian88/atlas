"""Atlas-owned, instance-global activation; knowledge history is never deleted."""
from datetime import datetime, timezone
import os
from pathlib import Path

from sqlalchemy import func, select, text, or_, and_

from app.models import InstalledConnectorPackage, Integration, DiscoveryRun


class ConnectorInUse(ValueError):
    pass


def connector_usage_count(db, connector_id: str) -> int:
    """Conservative existing owner adapter; I2 adds connector-key/retirement fields.

    All existing Integration rows (including disabled ones) are live references.
    No current legacy status establishes the future audited retirement workflow.
    """
    live = db.scalar(select(func.count()).select_from(Integration)
                     .where(or_(and_(Integration.connector_id == connector_id, Integration.retired_at.is_(None)),
                                and_(Integration.connector_id.is_(None), Integration.plugin_id == connector_id)))) or 0
    return live + active_connector_runs(db, connector_id)


def active_connector_runs(db, connector_id):
    return db.scalar(select(func.count()).select_from(DiscoveryRun).where(
        DiscoveryRun.execution_provenance["connector_id"].astext == connector_id,
        or_(DiscoveryRun.status.in_(["pending", "running"]), DiscoveryRun.dispatch_state != "settled"))) or 0


def require_unused(db, connector_id: str, usage_counter=connector_usage_count):
    if usage_counter(db, connector_id):
        raise ConnectorInUse("Remove configured connections before changing this Connector package")


def package_store():
    from app.services.connector_store import PackageStore
    return PackageStore(Path(os.getenv("ATLAS_CONNECTOR_STORE_PATH", "/var/lib/atlas-connectors")))


def lock_connector(db, connector_id: str, *, wait=True):
    # Also serializes absent-row install, update and uninstall. PostgreSQL owns
    # active state; hash collisions only serialize extra work and confer no access.
    key = "atlas-connector:" + connector_id
    if not wait:
        return try_transaction_lock(db, key)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": key})
    return True


def try_transaction_lock(db, key: str) -> bool:
    return db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"), {"key": key})


def require_local_revoked(record, *, db=None, replacement=None, require_handoff=False):
    """Non-operator transitions must first remove all offline runtime authority."""
    if record is not None and record.verification_evidence.get("method") == "operator-local-release":
        from app.services.local_release_authority import DIRECTORY, binding, protected, authenticated, digest, require
        root = package_store().root
        # An environment/store switch alone never authorizes reclassification.
        # Only the persisted root-signed exact handoff permits normal activation.
        from app.services.connector_contracts import strict_json
        from app.services.local_release_authority import BINDING
        original = strict_json(protected(BINDING))["store_path"]
        if str(root) != original:
            require(db is not None and replacement is not None, "local_release_bundled_handoff_required")
            from app.services.local_release_restoration import consume
            consume(db, record, replacement)
            return
        require(not require_handoff, "historical_bundle_requires_recovery")
        bound = binding(root)
        identifier = record.verification_evidence["authorization_id"]
        value = authenticated(protected(root / DIRECTORY / (identifier + ".revoked.json")), bound)
        require(value.get("artifact_id") == identifier and value.get("binding_digest") == digest(bound),
                "local_release_operator_revocation_required")
    elif require_handoff:
        from app.services.connector_catalogue import CatalogueUnavailable
        raise CatalogueUnavailable("historical_bundle_requires_recovery")


def activate(db, stored, health: dict, *, operator_qualification=False, local_release_acceptance=False,
             historical_recovery=False):
    from app.services.connector_contracts import validate_manifest
    if local_release_acceptance:
        from app.services.local_release_authority import authorize, check_database, operator
        operator()
        bound, _ = authorize(package_store().root, stored.manifest, stored.verification)
        check_database(db, bound)
        package_store().verify_connector(stored.connector_id, stored.version, stored.bundle_digest)
    elif operator_qualification:
        from app.services.connector_qualification import authorize
        authorize(package_store().root, stored.manifest, stored.verification)
        package_store().verify_connector(stored.connector_id, stored.version, stored.bundle_digest)
    else:
        if stored.verification.get("method") == "operator-local-release":
            raise ValueError("local_release_operator_activation_required")
        validate_manifest(stored.manifest, activation=True)
    if (stored.verification.get("status") != "verified"
            or stored.verification.get("bundle_digest") != stored.bundle_digest
            or stored.manifest["id"] != stored.connector_id
            or stored.manifest["version"] != stored.version
            or stored.manifest["distribution"]["bundle_digest"] != stored.bundle_digest
            or health.get("status") != "healthy"):
        raise ValueError("Only verified packages can become active")
    lock_connector(db, stored.connector_id)
    from app.services.connector_mappings import lock_taxonomy, require_resolved
    lock_taxonomy(db)
    if stored.verification.get("method") == "atlas-release-bootstrap":
        from app.services.connector_catalogue import require_bundled_eligible
        require_bundled_eligible(db, stored)
    if not local_release_acceptance:
        require_local_revoked(db.get(InstalledConnectorPackage, stored.connector_id, populate_existing=True),
                              db=db, replacement=stored, require_handoff=historical_recovery)
    if active_connector_runs(db, stored.connector_id):
        raise ConnectorInUse("Wait for active discovery runs to settle before changing this Connector package")
    from app.services.integration_connections import validate_dependents
    require_resolved(db, stored.manifest, auto_map=True)
    dependents = validate_dependents(db, stored.manifest)
    active = db.get(InstalledConnectorPackage, stored.connector_id)
    now = datetime.now(timezone.utc)
    values = dict(version=stored.version, bundle_digest=stored.bundle_digest.removeprefix("sha256:"),
        manifest_version=stored.manifest["manifest_version"], protocol_version="integration-runtime-v1",
        publisher_id=stored.manifest["publisher"]["id"], trust_tier="atlas_official",
        verification_status="verified", verification_evidence=stored.verification,
        runtime_baseline_id=health["baseline_id"], runtime_baseline_digest=health["baseline_digest"],
        status="active", installed_at=now, activated_at=now)
    if active is None:
        active = InstalledConnectorPackage(connector_id=stored.connector_id, **values)
        db.add(active)
    else:
        for field, value in values.items():
            setattr(active, field, value)
    db.flush()
    for integration in dependents:
        integration.connector_version = stored.version
        integration.connector_digest = stored.bundle_digest.removeprefix("sha256:")
        integration.config_schema_version = stored.manifest["manifest_version"]
        integration.last_test_at = integration.last_test_status = integration.source_version = integration.source_compatibility = None
    db.flush()
    return active


def installed_response(record: InstalledConnectorPackage, *, db=None) -> dict:
    # Never serialize filesystem/transport details or mutable ORM state.
    value = {"connector_id": record.connector_id, "version": record.version,
        "digest": record.bundle_digest, "manifest_version": record.manifest_version,
        "protocol_version": record.protocol_version, "publisher_id": record.publisher_id,
        "trust_tier": record.trust_tier, "verification_status": record.verification_status,
        "runtime_baseline_id": record.runtime_baseline_id,
        "runtime_baseline_digest": record.runtime_baseline_digest,
        "status": record.status, "installed_at": record.installed_at,
        "activated_at": record.activated_at}
    if record.verification_evidence.get("method") == "operator-local-release":
        from app.services.local_release_authority import effective_status
        value["local_execution"] = effective_status(record, db=db)
    return value
