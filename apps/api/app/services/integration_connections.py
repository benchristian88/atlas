"""Generic scoped connection policy over exact verified installed packages."""
import uuid

from sqlalchemy import select

from atlas_connector_sdk.configuration import validate_configuration
from app.models import InstalledConnectorPackage, Integration, DiscoveryRun
from app.services import connector_lifecycle as lifecycle
from app.services.connector_contracts import strict_json, validate_manifest
from app.services.connector_store import _read_regular
from app.services.connector_mappings import require_resolved
from app.services.integration_secrets import AtlasEncryptedSecretProvider


def installed_manifest(db, connector_id, *, for_execution=True, check_mappings=True):
    """Integrity and scoped DB binding always apply; only execution needs a lease."""
    record = db.get(InstalledConnectorPackage, connector_id, populate_existing=True)
    if record is None or record.status != "active" or record.verification_status != "verified":
        raise ValueError("A verified active Connector is required")
    store = lifecycle.package_store()
    store.verify_connector(record.connector_id, record.version, "sha256:" + record.bundle_digest)
    directory = store.root / record.connector_id / record.version / record.bundle_digest
    # Store verification enforces ordinary qualification or the exact protected
    # operator grant. Repeating the ordinary gate would reject the test package.
    manifest = validate_manifest(strict_json(_read_regular(directory / "manifest.json", 256 * 1024)))
    if (store.root / ".local-instance.json").exists() or record.verification_evidence.get("method") == "operator-local-release":
        from app.services.local_release_authority import authorize, check_database, execution, artifact_evidence
        evidence = artifact_evidence(record.verification_evidence)
        bound, _ = authorize(store.root, manifest, evidence)
        check_database(db, bound)
        receipt = strict_json(_read_regular(directory / "verification.json", 512 * 1024), maximum=512 * 1024)
        if receipt["verification"] != evidence:
            raise ValueError("local_release_active_authorization_mismatch")
        if for_execution:
            execution(store.root, manifest, evidence, record.verification_evidence.get("local_activation"))
    if for_execution or check_mappings:
        require_resolved(db, manifest)
    return record, manifest


def locally_accepted(record):
    return record.verification_evidence.get("method") == "operator-local-release"


def require_manual(record, trigger):
    if locally_accepted(record) and trigger != "manual":
        raise ValueError("local_release_manual_execution_only")


def validate_scopes(manifest, selection):
    declared = {row["key"]: row for row in manifest.get("discovery_scopes", [])}
    if len(set(selection)) != len(selection) or not set(selection) <= declared.keys():
        raise ValueError("Select only declared Connector scopes")
    if any(row["required"] and key not in selection for key, row in declared.items()):
        raise ValueError("Required Connector scopes must remain selected")


class UpdateRequiresConfiguration(ValueError):
    pass


class SourceIdentityLocked(ValueError):
    pass


def protect_source_identity(db, integration, manifest, config):
    """A retained DataSource cannot acquire another source's observations.

    URL fields are the existing generic contract for source endpoints. Keep all
    of them fixed once any successful source-backed discovery exists, including
    PARTIAL history. Display, scopes, TLS policy and credential rotation remain
    editable. Locking the Integration serializes this against run finalisation.
    """
    endpoints = [field["key"] for field in manifest["connection_fields"]
                 if field["type"] == "url" and not field["secret"]]
    if not any(integration.config_json.get(key) != config.get(key) for key in endpoints):
        return
    history = db.scalar(select(DiscoveryRun.id).where(
        DiscoveryRun.integration_id == integration.id,
        DiscoveryRun.data_source_id == integration.data_source_id,
        DiscoveryRun.status == "completed").limit(1))
    if history is not None:
        raise SourceIdentityLocked("Source endpoints are fixed after successful discovery. Create a new Integration for a different endpoint.")


def validate_dependents(db, manifest, *, lock=True):
    provider = AtlasEncryptedSecretProvider(db)
    query = select(Integration).where(Integration.connector_id == manifest["id"], Integration.retired_at.is_(None))
    rows = list(db.scalars(query.with_for_update() if lock else query))
    for row in rows:
        try:
            validate_configuration(manifest, row.config_json, configured_fields=provider.state(row))
            validate_scopes(manifest, row.selected_scopes)
        except ValueError:
            raise UpdateRequiresConfiguration("Update requires configuration: review dependent connections before activation") from None
    return rows


def discovery_readiness(row, installed, configured_fields):
    value = {"discovery_capable": False, "scheduling_capable": False, "discovery_configured": False}
    if installed is None:
        return value
    record, manifest = installed
    if (record.version, record.bundle_digest) != (row.connector_version, row.connector_digest):
        return value
    value.update(discovery_capable=manifest["capabilities"]["discover"] == "read_only",
        scheduling_capable=manifest["capabilities"]["scheduling"] and not locally_accepted(record))
    try:
        validate_configuration(manifest, row.config_json, configured_fields=configured_fields)
        validate_scopes(manifest, row.selected_scopes)
        value["discovery_configured"] = True
    except (ValueError, OSError):
        pass
    return value


def available_execution_package(db, connector_id):
    if connector_id:
        try:
            return installed_manifest(db, connector_id)
        except (ValueError, OSError):
            pass
    return None


def response(integration, provider, *, detail=True):
    fields = provider.state(integration) if integration.connector_id else []
    value = {"id": integration.id, "name": integration.name,
        "connector_id": integration.connector_id or integration.plugin_id,
        "customer_id": integration.customer_id, "site_id": integration.site_id,
        "status": "retired" if integration.retired_at else "disabled" if not integration.enabled else "configured" if fields else "unconfigured",
        "generic": integration.connector_id is not None, "enabled": integration.enabled,
        "credential_configured": bool(fields), "configured_fields": fields,
        "retired_at": integration.retired_at, "last_test_at": integration.last_test_at,
        "last_test_status": integration.last_test_status, "source_version": integration.source_version,
        "source_compatibility": integration.source_compatibility}
    value.update(schedule_preset=integration.schedule_preset or "manual", next_run_at=integration.next_run_at,
        last_run_at=integration.last_run_at, last_success_at=integration.last_success_at,
        last_error_code=integration.last_error_code)
    if detail:
        value.update(connector_version=integration.connector_version, connector_digest=integration.connector_digest,
            data_source_id=integration.data_source_id, config_schema_version=integration.config_schema_version,
            config=integration.config_json, selected_scopes=integration.selected_scopes)
    return value
