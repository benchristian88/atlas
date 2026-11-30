"""Realistic guided inventory fixture through the shared discovery ingestion paths."""

from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from app.models import Asset, AssetInterface, AssetRelationship, AuditEvent, DataSource, DiscoveryRun, EvidenceRecord, Network, ReconciliationItem
from app.schemas import SimulatedDiscoveryRequest
from app.services.simulated_discovery import ingest_observations, ingest_technical_observation


def fact(key, value, value_type="string"):
    return {"key": key, "value": value, "value_type": value_type, "class": "configuration", "cardinality": "single"}


def seed_inventory(db, customer, site, actor, *, size=105):
    now = datetime.now(timezone.utc)
    source = DataSource(customer_id=customer, site_id=site, name="Proxmox review fixture",
                        source_type="connector", status="active", trust_level="observed")
    db.add(source)
    db.flush()
    run = DiscoveryRun(customer_id=customer, site_id=site, data_source_id=source.id, status="running",
                       dispatch_state="settled", coverage_key="guided-inventory-fixture")
    db.add(run)
    db.flush()
    names = ["AdGuardHome-02", "HassIO", "NetBox-101", "Jellyfin production", "Immich"]
    host = {"external_id": "node:lab-host", "name": "Lab hypervisor", "asset_type": "physical_server"}
    guests = [{
        "external_id": f"guest:{100 + index}",
        "name": names[index] if index < len(names) else f"Homelab guest {100 + index}",
        "asset_type": "virtual_machine",
        "relationships": [{"relationship_type": "runs_on", "target_external_id": host["external_id"]}],
    } for index in range(size - 1)]
    orphan = {"external_id": "guest:999", "name": "Guest with unresolved host", "asset_type": "virtual_machine",
              "relationships": [{"relationship_type": "runs_on", "target_external_id": "node:missing"}]}
    assets = [host, *guests, orphan]
    payload = SimulatedDiscoveryRequest(customer_id=customer, site_id=site, observations=assets)
    ingest_observations(db, payload=payload, user_id=actor, source=source, run=run, observed_at=now,
                        namespaced_facts={guest["external_id"]: [fact("proxmox.vmid", 100 + index, "integer")]
                                          for index, guest in enumerate(guests)})
    networks = [
        {"external_id": "net:lan", "name": "Homelab LAN", "network_type": "lan", "cidr": "10.40.0.0/24", "facts": []},
        {"external_id": "net:dmz", "name": "Homelab DMZ", "network_type": "lan", "cidr": "10.41.0.0/24", "facts": []},
    ]
    interfaces = [{
        "external_id": f"iface:{100 + index}:eth0", "name": "eth0", "asset_external_id": guest["external_id"],
        "network_external_id": networks[index >= (size - 1) // 2]["external_id"], "is_primary": True,
        "ip_address": f"10.{40 + int(index >= (size - 1) // 2)}.0.{10 + index}",
        "facts": [fact("proxmox.bridge", "vmbr0")],
    } for index, guest in enumerate(guests)]
    for kind, rows in (("network", networks), ("asset_interface", interfaces)):
        for observation in rows:
            evidence = EvidenceRecord(discovery_run_id=run.id, data_source_id=source.id, customer_id=customer,
                site_id=site, external_id=observation["external_id"], entity_kind=kind, payload_json=observation,
                payload_hash=sha256(observation["external_id"].encode()).hexdigest(), observed_at=now)
            db.add(evidence)
            db.flush()
            ingest_technical_observation(db, run=run, source=source, evidence=evidence,
                                         observation=observation, entity_type=kind, user_id=actor)
    run.status = "completed"
    run.completed_at = run.finished_at = now
    return source.id


def snapshot(db, site):
    return {
        "assets": {row.name: row.icon_url for row in db.scalars(select(Asset).where(Asset.site_id == site))},
        "interfaces": db.scalar(select(func.count()).select_from(AssetInterface).join(Asset).where(Asset.site_id == site)),
        "networks": db.scalar(select(func.count()).select_from(Network).where(Network.site_id == site)),
        "relationships": db.scalar(select(func.count()).select_from(AssetRelationship).where(AssetRelationship.site_id == site)),
        "proposals": {str(row.id): row.status for row in db.scalars(select(ReconciliationItem).where(ReconciliationItem.site_id == site))},
        "decision_audits": db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.site_id == site, AuditEvent.event_type == "reconciliation.accepted",
        )),
        "inventory_receipts": db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.site_id == site, AuditEvent.event_type == "reconciliation.inventory_reviewed",
        )),
    }


if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path

    from app.database import DATABASE_URL, SessionLocal
    from app.services.backup_runtime import state_directory

    url = make_url(DATABASE_URL)
    if url.host not in {"127.0.0.1", "localhost"} or not (url.database or "").startswith("atlas_f1_") or not state_directory().is_relative_to(Path("/tmp").resolve()):
        raise SystemExit("Use a disposable Phase F.1 browser database and private temporary state")
    command, *identifiers = sys.argv[1:]
    with SessionLocal.begin() as db:
        if command == "seed":
            seed_inventory(db, *(UUID(identifier) for identifier in identifiers))
        elif command == "snapshot":
            print(json.dumps(snapshot(db, UUID(identifiers[0]))))
        else:
            raise SystemExit("Expected seed or snapshot")
