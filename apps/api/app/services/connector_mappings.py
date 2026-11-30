"""Exact active stable-key mappings; instance-global per Connector version."""
from sqlalchemy import select, text

from app.models import AssetType, RelationshipType, ConnectorMapping, InstalledConnectorPackage


class RequiredMappingsUnresolved(ValueError):
    code = "required_mappings_unresolved"

    def __init__(self):
        super().__init__("Resolve required global Connector mappings before activation or use")


def lock_taxonomy(db, *, reference_edit=False):
    # Order: connector lock, shared taxonomy lock, then dependent row locks.
    # Reference edits take the exclusive lock and never take a connector lock.
    function = "pg_advisory_xact_lock" if reference_edit else "pg_advisory_xact_lock_shared"
    db.execute(text(f"SELECT {function}(hashtext('atlas-connector-taxonomy'))"))


def declarations(manifest):
    return [("asset", row, row.get("recommended_asset_type_key")) for row in manifest.get("object_classes", []) if row["kind"] == "asset"] + [
        ("relationship", row, row.get("recommended_relationship_type_key")) for row in manifest.get("relationship_classes", [])]


def target(db, kind, key):
    model = AssetType if kind == "asset" else RelationshipType
    return db.scalar(select(model).where(model.key == key, model.active.is_(True))
                     .execution_options(populate_existing=True)) if key else None


def compatible_relationship(db, manifest, declaration, record, rows):
    direction = declaration["direction"]
    if (direction == "undirected") == record.directional:
        return False
    for side in ["source", "target"]:
        allowed = getattr(record, f"allowed_{side}_asset_type_keys")
        if direction == "target_to_source":
            side = "target" if side == "source" else "source"
        keys = [rows.get(("asset", key)) for key in declaration[side + "_object_classes"]]
        if allowed and any(not row or row.target_key not in allowed for row in keys if not row or not row.ignored):
            return False
    return True


def mapping_state(db, manifest, *, auto_map=False, preview=False):
    rows = {(row.kind, row.source_key): row for row in db.scalars(select(ConnectorMapping).where(
        ConnectorMapping.connector_id == manifest["id"], ConnectorMapping.connector_version == manifest["version"])
        .execution_options(populate_existing=True))}
    result = []
    for kind, declaration, recommended in declarations(manifest):
        row = rows.get((kind, declaration["key"]))
        if row is None and (auto_map or preview):
            record = target(db, kind, recommended)
            if record is not None and (kind != "relationship" or compatible_relationship(db, manifest, declaration, record, rows)):
                row = ConnectorMapping(connector_id=manifest["id"], connector_version=manifest["version"],
                    kind=kind, source_key=declaration["key"], target_key=record.key, ignored=False,
                    asset_type_key=record.key if kind == "asset" else None,
                    relationship_type_key=record.key if kind == "relationship" else None)
                if auto_map:
                    db.add(row)
                rows[(kind, declaration["key"])] = row
        record = target(db, kind, row.target_key) if row else None
        ignored = bool(row and row.ignored and not declaration["required"])
        resolved = bool(record and (kind != "relationship" or compatible_relationship(db, manifest, declaration, record, rows)))
        result.append({"kind": kind, "source_key": declaration["key"], "label": declaration["label"],
            "required": declaration["required"], "recommended_key": recommended,
            "target_key": row.target_key if row else None, "ignored": ignored,
            "resolved": resolved or ignored})
    if auto_map:
        db.flush()
    return result


def require_resolved(db, manifest, *, auto_map=False):
    rows = mapping_state(db, manifest, auto_map=auto_map)
    if any(not row["resolved"] for row in rows if row["required"]):
        raise RequiredMappingsUnresolved()
    return rows


def unresolved_required_mappings(db, manifest):
    return [row["label"] for row in mapping_state(db, manifest, preview=True)
            if row["required"] and not row["resolved"]]


def unresolved_required_keys(rows):
    return {(row["kind"], row["source_key"]) for row in rows if row["required"] and not row["resolved"]}


def affected_active_mappings(db, kind, key):
    from app.services.integration_connections import installed_manifest

    connector_ids = db.scalars(select(InstalledConnectorPackage.connector_id).join(
        ConnectorMapping, (ConnectorMapping.connector_id == InstalledConnectorPackage.connector_id)
        & (ConnectorMapping.connector_version == InstalledConnectorPackage.version)).where(
        InstalledConnectorPackage.status == "active", ConnectorMapping.kind == kind,
        ConnectorMapping.target_key == key).distinct().order_by(InstalledConnectorPackage.connector_id))
    checks = []
    for connector_id in connector_ids:
        _, manifest = installed_manifest(db, connector_id, for_execution=False, check_mappings=False)
        checks.append((manifest, unresolved_required_keys(mapping_state(db, manifest))))
    return checks
