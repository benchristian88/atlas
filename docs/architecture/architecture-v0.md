# Atlas Impact architecture

Atlas runs as a single self-hosted installation. The web UI and API share a
browser origin. PostgreSQL holds the durable operational model. An isolated
runtime and worker handle configured discovery while the same model remains
usable for manually maintained infrastructure.

## Runtime architecture

```mermaid
flowchart LR
    Browser -->|one browser origin| Gateway[nginx gateway]
    Gateway -->|pages| Web[Next.js web UI]
    Gateway -->|/api| API[FastAPI]
    API --> DB[(PostgreSQL)]
    API --> Redis[(Redis hints)]
    Redis --> Worker[Discovery worker]
    Worker --> DB
    API -->|private control| Runtime[Isolated Ansible runtime]
    Worker -->|private control| Runtime
    Runtime -->|run-scoped callbacks| API
    Runtime -->|read-only HTTPS| Source[Proxmox VE]
```

The optional external HTTPS proxy forwards to the same gateway. Containers
or native services use the same application and data model.

| Component | Responsibility |
| --- | --- |
| nginx and Next.js | The gateway routes browser requests and preserves the API prefix. Next.js renders the authenticated workspace, forms and operational views. Browser state and navigation have no authorization authority. |
| FastAPI | Validates sessions, permissions and target scope. Owns the public API, setup, canonical writes, reconciliation, graph projection and bounded analysis. |
| PostgreSQL | Stores users, grants, inventory, Services, evidence, decisions, run intent, package and Catalogue state, workflow progress and audit. Alembic manages the schema. |
| Discovery worker and Redis | The worker schedules, dispatches and recovers discovery from durable PostgreSQL state. Redis provides disposable work hints. Pending intent and run history survive loss of Redis. |
| Isolated Ansible runtime | Executes a verified, compatible Connector in a bounded per-run workspace. Uses private authenticated control and short-lived run ingestion authority. It has no database, Redis or browser-session credentials. |

See [single-origin deployment](../deployment/single-origin.md),
[deployment and upgrades](deployment-and-upgrades.md) and
[runtime deployment](../deployment/integration-runtime.md).

## Ownership and operational knowledge

A Customer owns its Sites. Assets belong to a Site. Networks, Services and
Business Functions can be defined for a Site or at Customer scope where permitted.
The API checks both relationship endpoints. Asset-to-Asset links normally stay
within one Site. Legacy data and current modelling rules are detailed in the
[data model reference](data-model-v0.md).

Business Functions represent purpose. Services describe operational capabilities.
Assets describe the physical or deployed implementation and own their Interfaces.
Networks describe logical connectivity. Managed reference data supplies
classification and relationship applicability without hard-wiring display names
into the model. Service dependencies and selected knowledge history retain
validity intervals. See [Service modelling](service-model.md) and
[dependency semantics](service-dependencies.md).

Manual declarations can become accepted knowledge directly under the applicable
permissions. Discovery preserves immutable evidence and derives source-current
assertions. Operator decisions govern what enters or replaces accepted knowledge.
Changes describe meaningful knowledge transitions. Knowledge Gaps record
insufficient information against configured Asset or Service requirements.
See [knowledge and reconciliation](knowledge-changes-and-reconciliation.md) and
[completeness](knowledge-completeness.md).

## Views and analysis

The operational graph is an authorized projection of PostgreSQL records.
It uses durable node and edge identities, current-valid links, explicit
direction and bounded cycle-safe traversal. Focused Service and Business
Function graph endpoints use the shared builder with their existing contracts.
Infrastructure Topology and Showcase present technical structure and Network
membership. Their display options and exports leave the underlying records intact.
See [operational graph](operational-graph.md), [topology](infrastructure-topology.md)
and [Showcase](showcase.md).

Dependency analysis uses the current Service-to-Asset and Service-to-Service
dependencies and recorded group semantics. It previews one unavailable Asset or
Service and derives bounded, explainable consequences. A structural edge can
appear in a graph without carrying failure semantics. Unknown effects stay
unknown. See [dependency analysis](dependency-analysis.md).

## Security boundaries

- The API checks the permission key and object scope for reads and writes.
  Global, Customer and Site role assignments govern access. UI workspace
  selection narrows the view. Graphs, counts, search and history follow the same
  authorization boundaries.
- Setup uses a one-time code and a separate short-lived authorization. Normal
  login uses cookie sessions and optional TOTP MFA. Production deployment
  secrets, runtime control credentials and run ingestion signing material have
  separate purposes and lifecycles.
- Connector packages are global and require explicit activation by a global
  package administrator. Configuration, source credentials and runs are
  scoped to a Customer and Site. Source credentials are write-only and stored
  encrypted. Connector execution receives only the credentials needed for the
  job. PostgreSQL retains accepted state and the audit trail.
- Backup archives protect application state with a passphrase. Restore rewraps
  active MFA and Integration credentials under the destination key and
  invalidates sessions and imported run authority. The target retains its
  deployment-local configuration and must revalidate executable packages.

See [authentication and access control](authentication-and-access-control.md),
[encrypted backup architecture](encrypted-backup-restore.md) and
[release distribution](release-distribution.md).

## Integration lifecycle

1. Atlas verifies the exact package and Manifest against its release-pinned
   offline bundle or independently accepted official Catalogue history.
   Activation checks the runtime baseline, taxonomy mappings and package
   authority. Eligible official downloads can be installed on Docker Compose.
2. An authorized operator creates a scoped Integration and selects credentials
   and source scope. Test Connection checks access without writing inventory.
3. The worker claims durable run intent. The isolated runtime collects bounded
   read-only observations and submits canonical AIP batches through private,
   run-scoped callbacks. Atlas stores receipts, evidence and coverage.
4. Reconciliation proposes change from eligible evidence. The operator
   explicitly accepts, links, defers or rejects. Only qualifying complete runs
   can propose absence, and source omission does not automatically retire or
   delete an Asset.
5. Disabling or removing a connection stops future collection. Evidence,
   accepted knowledge and history remain. The Atlas API owns identity,
   reconciliation and all canonical writes.

See [Connector operations](../deployment/connectors.md),
[official Catalogue trust](../deployment/official-catalogue.md),
[diagnostic contracts](integrations/discovery-diagnostics.md) and the
[Integration design specification](integrations/Atlas_Integration_Architecture_and_Design_Specification_v1.3.md)
for detailed design and future contracts.

## Current scope

The active connector path uses the published Proxmox package. The legacy local
plugin compatibility path remains in the tree and has different direct-sync
semantics. Packaged discovery uses the verified runtime and evidence pipeline.
Docker + Compose and UniFi Network remain catalogue metadata. Structured people
and team ownership, formal Knowledge Objects, recovery evidence, intended-state
simulation and broader Impact Analysis are future capabilities. See the
[feature ledger](../product/feature-ledger.md) and [beta release notes](../releases/0.9.0-beta.md)
for implementation and qualification boundaries.
