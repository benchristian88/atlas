# Atlas Ansible Runtime — I4A dependency baseline

The isolated AGPL-3.0-only runtime serves private authenticated health,
capabilities, immutable package inspection, bounded probes and discovery jobs.
The bundled signed Proxmox 0.2.2 package supports Test Connection and read-only
discovery after administrator activation. The runtime has no PostgreSQL connection
or user session.
Atlas API uses HTTP and never imports Ansible.

`baseline.json` and `requirements.lock` identify the approved environment.
Every direct/transitive Python dependency is pinned; `pip --no-deps` plus
`pip check` prevents implicit dependency drift. Docker pins its Python base
image digest. Native installation creates `/opt/atlas/runtime-venv`; application
and runtime environments remain separate. An environment with missing/different
versions reports incompatible.

`collections.lock.json` pins reviewed community.proxmox 2.0.0 by archive,
MANIFEST and FILES SHA-256. Docker/native packaging both install the original
vendored archive offline using `atlas_runtime.collections`. Health verifies the
actual installed version and every file; it reports bounded version/digest/state
and fails closed on drift. `ANSIBLE_COLLECTIONS_PATH` is fixed to this runtime's
`collections` directory and `ANSIBLE_COLLECTIONS_SCAN_SYS_PATH=False`; both fixed
workers enforce it independently of ephemeral HOME/inherited Python paths.
Connector packages cannot bundle adjacent collections or install dependencies.
There is no runtime Galaxy download or package-install control operation.

Baseline 1.3.0 uses Ansible Core 2.21.6, certifi 2026.11.20, Ansible Runner
2.4.3 and SDK 1.1.0 with runtime 0.3.1. Docker uses Python 3.12. The
[runtime baseline metadata](baseline.json) lists the exact versions and digests
required for a healthy runtime.

Compose creates the control credential once in `runtime_control`, using a
one-shot provisioner with no network. API and runtime mount it read-only; the
runtime has no host port. It uses the internal `runtime_private` network for
authenticated API control and a dedicated, non-internal `runtime_source` bridge
for outbound source connectivity. Only runtime joins the source bridge; its
read-only mounts/root filesystem, dropped capabilities and no-new-privileges
remain enforced. Native
installation creates `/etc/atlas-runtime/control.secret` root-owned, readable
only by the dedicated control group. The dedicated runtime account cannot read
Atlas's database/authentication configuration. Existing credentials and store
state survive upgrades. Native binds loopback independently of inherited host
variables. `--manual-only` is supported by both installers.

The runtime independently checks Connector identity, archive SHA-256, embedded
manifest, verification receipt and every immutable extracted file. The store
mount is read-only. Native store ownership is root. The offline distribution
stages Proxmox 0.2.2 with signed Catalogue sequence 2 as provenance evidence.
Activation and official Catalogue acceptance are separate administrator actions.

`sbom.cdx.json` records the collection and all Python dependency versions, upstream licensing
metadata, reference wheel hashes and original notices under `notices/`.
Reference wheels are CPython 3.12 Linux x86_64; the inventory does not qualify
OS packages or every native architecture. Runtime GPL dependencies stay in
this process/environment boundary. Release/operator qualification of Docker,
native service lifecycle and image OS inventory remains necessary.
