# Knowledge completeness architecture

Current baseline: implemented for Assets and Services. The original v1 Asset
foundation described below was extended to Services using the same requirement,
gap, summary, and evaluator concepts.

Atlas separates three kinds of knowledge state:

- Accepted operational records (`Asset`, `AssetInterface`, and `AssetRelationship`) describe the current working model.
- Assertions, evidence, and reconciliation explain provenance and resolve competing observations.
- Knowledge requirements and gaps describe knowledge that is absent, stale, or insufficient. A gap never deletes an asset and is not a reconciliation item.

## Data model

`KnowledgeRequirementDefinition` stores database-driven, non-executable rules. Applicability is partitioned by `entity_type`: Asset profiles include only Asset requirements and Service profiles include only Service requirements. Within that entity type, a null `asset_type_id` (Asset) or `service_type_id` (Service) is global; otherwise the immutable type UUID anchors a type profile. Customer and Site grants scope access to entities and their results. Requirement definitions are managed globally. Human-readable type and relationship names are resolved at read time, so renames do not break rules. References use restrictive foreign keys and are validated before persistence.

`KnowledgeGap` stores the lifecycle of a failed rule for an entity. A PostgreSQL partial unique index permits only one active (`open`, `deferred`, or `exception`) gap for a requirement/entity pair while retaining resolved and superseded history.

`KnowledgeCompletenessSummary` is the current one-row-per-entity projection used by asset lists and dashboards. It reports counts and a status rather than presenting a percentage as the sole indicator.

All three use Atlas's Python `uuid4` model convention and PostgreSQL `gen_random_uuid()` server defaults. Migration `20260720_0012` is additive.

## Evaluation

The deterministic evaluator loads active global requirements plus the profile for the asset's current Asset Type. It validates each structured rule, evaluates current operational state, opens or updates one gap, resolves satisfied gaps, supersedes no-longer-applicable gaps, processes expired exceptions/deferrals, and refreshes the summary in one transaction.

Direct knowledge mutations use a database savepoint. An unexpected evaluator defect leaves the valid operational edit intact and records `not_evaluated` rather than false completeness. Explicit bulk reevaluation remains bounded.

## Requirement lifecycle and upgrade repair

Policy changes flush the requirement state before evaluation and rebuild all
affected current summaries in the same transaction as the configuration audit.
Deactivation supersedes open, deferred and excepted gaps. The original rows,
assignments, deferral and exception dispositions, and audit remain available.
Reactivation checks current knowledge and opens a fresh gap where an applicable
requirement still fails. The earlier gap keeps its history and disposition.
The policy pass transitions gaps only for entities it has locked for evaluation.
Deleting an eligible mistaken Service supersedes its outstanding gaps in the
deletion transaction before the Service is tombstoned. Deletion preserves the
gap records, initial declarations, and audit history. A mistaken Service remains
eligible for deletion after automatic supersession on requirement deactivation,
subject to the usual history checks.

PostgreSQL evaluations hold a shared transaction advisory lock for their
entity kind. Policy writers try an exclusive lock before selecting entities
and lock those rows in UUID order without waiting. A writer encountering a
conflict returns the existing retryable conflict response. This avoids waiting
on entities already locked by evaluations, moves or knowledge edits. An
evaluation of a concurrently inserted entity reads committed policy after the
writer finishes. The synchronous policy pass covers the whole affected profile,
including entities beyond the limit used by the explicit batch endpoint.

On startup and during encrypted backup restore finalization, Atlas checks the
database for the repair's system audit marker. When it is absent, Atlas
rebuilds affected live profiles with inactive requirements and supersedes active
gaps left on retired Assets. Legacy gaps retained on tombstoned Services keep
their stored status and history through policy changes and repair. The repair
includes summaries that counted a previously satisfied inactive requirement.
The repair and marker commit together before normal access resumes.
During restore they share the finalization transaction
with the restore completion audit. A repair failure follows the existing
[restore rollback and recovery path](encrypted-backup-restore.md#quiescence-failure-and-key-portability).
The marker travels with an encrypted backup and prevents replay on restore.
The repair uses the current schema and the normal evaluator. Reads perform no
repair writes.

Statuses are:

- `critical_gaps`: an open critical required/conditional gap.
- `incomplete`: another required/conditional gap is open.
- `operationally_complete`: only recommended gaps remain.
- `exception_accepted`: required knowledge has no open gap but an active exception remains.
- `complete`: no open gaps or exceptions.
- `not_evaluated`: no successful evaluation exists.

Recommended gaps do not make an asset operationally incomplete. Non-expired exceptions are counted as excepted, not naturally satisfied.

## Rules and lifecycle

Supported rules are `field_present`, `field_value_in`, `custom_field_present`, `custom_field_value_in`, `interface_exists`, `interface_has_ip`, `relationship_exists`, `relationship_target_type`, `minimum_relationship_count`, `minimum_interface_count`, bounded `one_of`, `explicit_state_or_exception`, and `freshness_within_days`. Rules support minimum counts, relationship direction, allowed endpoint Asset Types, `unless`, and conservative `applicable_when` conditions. `owner_exists` is recognized but deliberately disabled until Atlas has an ownership model.

Exceptions require a reason and may expire. Deferrals require a reason and may have a review time. Expiry reopens the gap. State transitions create meaningful `KnowledgeChange` rows; unchanged reevaluation creates no timeline noise. Configuration actions remain independently auditable.

The generic entity type/ID boundary and
`get_entity_completeness_context()` now support Assets and Services. Business
Function completeness remains unimplemented. Future analysis may use scoped
gaps and exceptions as qualifiers, but completeness is not Impact Analysis and
does not prove health, outage behavior, protection, or recoverability.

## Customer and site transfers

Gap and completeness reads require the stored customer and site to match the
live Asset or Service. Gap mutations and reevaluation take the same entity row
lock as transfers and check scope before changing state.

A transfer supersedes the entity's active gaps in their original scope in the
same transaction as the move. Reevaluation opens fresh gaps in the destination
for requirements that still fail. Previous assignments, deferrals and exceptions
stay on the retained rows, along with existing Changes, audit events and evidence.
If reevaluation fails, the move retains the supersession and the destination
summary reports `not_evaluated`.

Gap APIs require a live entity in the recorded scope, including for historical
rows. Historical rows retain their original scope in storage pending a product
decision about cross-scope Gap history visibility. Where an earlier move left
active gaps in the wrong scope, Atlas also hides summaries that could still
count those gaps. A successful reevaluation supersedes the mismatched rows and
creates current gaps as needed.

## Retired Assets

Manual and reconciliation retirement supersede active gaps in the same
transaction while retaining the previous summary and gap history. Current
completeness reads, metrics and assessment filters exclude retired Assets.
Asset detail labels their gap history and pauses assessment. Explicit
restoration checks current knowledge and creates fresh gaps where applicable.
Assets that are missing or temporarily no longer observed remain eligible
unless an operator retires them.

## Knowledge Gaps workspace

In a Site workspace, **Knowledge Gaps** includes gaps from the selected Site
and from records without a Site in the selected Customer, subject to the
user's existing grants. In **Filters**, turn off **Include customer-wide**
to view the selected Site only. The URL retains this selection. **Reset filters**
restores customer-wide inclusion and the default active statuses (open,
deferred and exception). A requirement filter is cleared when scoped queries
confirm it is unavailable in the new scope. Atlas keeps the selected filter
visible while checking or when availability cannot be confirmed.

The page loads up to 500 gaps after applying the list filters. At that limit,
the page labels the loaded count and indicates that additional records may
exist. Pagination covers the loaded records.

The Dashboard counts required and conditional gaps that are open or deferred.
Its Knowledge Gaps links open that same subset with customer-wide inclusion.
Choose **All levels** to see recommended gaps as well, or reset to the default
view to include active exceptions.

`GET /api/knowledge-gaps` and `GET /api/knowledge-gaps/summary` accept
`include_customer_wide=true` with the same selected-Site behavior as
`GET /api/dashboard/summary`. The API defaults remain Site-only when a Site is
selected. The flag has no effect without a selected Site. All three routes
intersect the workspace with the caller's `knowledge_gaps.view` grants.
The list supports `requirement_level=required_or_conditional` and
`status=open_or_deferred` for the Dashboard drill-down.

## Knowledge profile administration

Asset Type and Service Type profiles separate global requirements from type-specific
requirements. Both show the requirement name above its description, retain precise
wrapped rule summaries, and identify scope, level, severity and state. Lifecycle
actions retain the existing global management permission and history-safe behavior.
Inherited global rows are reference-only on type profiles. A manager-only link by
that section opens the dedicated global policy page:

- `/admin/asset-types/requirements/global`: baseline knowledge expected for every Asset.
- `/admin/service-types/requirements/global`: baseline knowledge expected for every Service.

The Asset types and Service types screens also expose these pages through a
secondary **Manage global requirements** action. They remain within the existing
Reference Data tabs. Existing type-profile deep links are unchanged. Both global
and type-specific flows reuse the same structured rule editors and table.

`GET /api/knowledge-requirements?entity_type=asset|service` supplies global
management lists. It requires global `knowledge_requirements.view` and
`knowledge_requirements.manage`, filters by entity type and null Asset/Service
Type IDs, and includes inactive requirements. Read-only users continue to see
inherited global rows through their existing profile access, but cannot open
global management pages or use their links/actions. Global mutations reuse the
existing create, patch, activate/deactivate and delete APIs and authorization.

The global list supplies `can_delete` using the existing system-defined/history
rules. Delete is offered only for custom requirements without gap history; the
DELETE endpoint rechecks eligibility. Built-in requirements and requirements with
history can still be deactivated, and global management identifies the reason
each restriction applies. Affected-entity counts respect the caller's inventory
view grants. An empty global Asset list is valid and never
creates baseline requirements automatically. No database schema changes or new
permissions are needed.

Migration `20260910_0017` repairs the 16 built-in Service descriptions using their
immutable keys, Service entity applicability, system-defined flag, global scope,
and exact original text. It changes only descriptions; administrator-customized
text and requirement identity, rules, history and state remain intact. New installs
receive the same repair through the migration chain. Downgrade retains improved
copy to avoid overwriting later administrator choices. Asset requirements have no
built-in description seed to repair.
