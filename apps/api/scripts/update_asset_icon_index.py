"""Build the runtime index from downloaded, revision-pinned selfh.st metadata."""

import argparse
import hashlib
import json
from pathlib import Path
import re

DESTINATION = Path(__file__).resolve().parents[1] / "app/icon_data/selfhst.json"
IDENTIFIER = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

# Atlas-reviewed names and aliases. Only these product identities are eligible
# for discovery suggestions. Public picker search includes the entire index.
DISCOVERY_ALIASES = {
    "adguard-home": ("AdGuard Home", ["AdGuardHome"]),
    "frigate": ("Frigate", ["Frigate NVR"]),
    "grafana": ("Grafana", []),
    "home-assistant": ("Home Assistant", ["HomeAssistant", "Hassio"]),
    "immich": ("Immich", []),
    "jellyfin": ("Jellyfin", []),
    "netbox": ("NetBox", []),
    "nextcloud": ("Nextcloud", []),
    "nginx-proxy-manager": ("Nginx Proxy Manager", []),
    "paperless-ngx": ("Paperless-ngx", []),
    "pi-hole": ("Pi-hole", ["PiHole"]),
    "plex": ("Plex", ["Plex Media Server"]),
    "portainer": ("Portainer", []),
    "proxmox": ("Proxmox", ["Proxmox VE"]),
    "syncthing": ("Syncthing", []),
    "uptime-kuma": ("Uptime Kuma", ["UptimeKuma"]),
    "vaultwarden": ("Vaultwarden", []),
}


def build(revision, source, tree):
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Provide a full Git commit SHA")
    if tree["sha"] != revision or tree["truncated"]:
        raise ValueError("Provide the complete Git tree for this revision")
    paths = {row["path"] for row in tree["tree"] if row["type"] == "blob"}
    records = {}
    for row in json.loads(source):
        identifier, name = row["Reference"], row["Name"]
        if not IDENTIFIER.fullmatch(identifier) or identifier in records or not name.strip():
            raise ValueError(f"Invalid or duplicate metadata entry {identifier!r}")
        if row["WebP"] != "Yes" or f"webp/{identifier}.webp" not in paths:
            raise ValueError(f"Review missing WebP for {identifier}")
        discovery = identifier in DISCOVERY_ALIASES
        name, aliases = DISCOVERY_ALIASES.get(identifier, (name, []))
        thumbnail = f"sizes/webp-160/{identifier}.webp" in paths
        records[identifier] = [identifier, name, aliases, discovery, thumbnail]
    if missing := DISCOVERY_ALIASES.keys() - records.keys():
        raise ValueError(f"Review missing discovery aliases: {sorted(missing)}")
    header = {"revision": revision, "source_sha256": hashlib.sha256(source).hexdigest()}
    prefix = json.dumps(header, ensure_ascii=False)[:-1] + ',\n"icons": [\n'
    rows = ",\n".join(json.dumps(records[key], ensure_ascii=False) for key in sorted(records))
    return prefix + rows + "\n]}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("index", type=Path)
    parser.add_argument("tree", type=Path)
    args = parser.parse_args()
    DESTINATION.write_text(build(args.revision, args.index.read_bytes(), json.loads(args.tree.read_bytes())), encoding="utf-8")


if __name__ == "__main__":
    main()
