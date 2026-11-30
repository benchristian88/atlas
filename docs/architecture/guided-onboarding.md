# Guided onboarding (AT-R01)

## Availability and first-install entry

Guided setup is available by default to authenticated, authorized operators.
The retained API environment override is `ATLAS_ONBOARDING_PREVIEW`. When
absent, or explicitly set to `true` in any letter case, the feature is enabled.
Every other value received by the API disables it, including `false`, an
empty value, and values padded with whitespace. Apply changes by restarting the API with
the updated environment. Compose supplies the default only when the variable
is absent, and native systemd reads the override from the existing API environment
file. The web client uses the API response to determine availability.

When disabled, Dashboard entry is hidden, direct wizard routes show an
unavailable state, and onboarding API operations and Discovery Review's
onboarding-specific projection and bulk action are unavailable. Ordinary
administration remains available. The same authorized workflows, drafts,
receipts, completion history and personal dismissals are accessible again
when re-enabled.

Secure first-administrator installation and sign-in use the existing setup-code,
session and MFA flows. The initial Dashboard invitation targets the exact
Customer/Site pair created during secure setup, when Atlas has no Customer.
Renames preserve that identity. Existing databases receive no inferred marker.
Atlas offers the invitation only before setup starts and when canonical Assets,
Networks, Services, Business Functions and Integrations relevant to the pair
are empty under canonical reads, which exclude retained tombstones. Atlas checks
emptiness only when the operator can read every scope
being queried. In particular, a Site-only grant can use voluntary entry without
learning whether Customer-wide records exist.

The **Welcome to Atlas Impact** invitation offers **Start guided setup** for
operators with Site management access. Environment is where operators choose
Homelab or Blank. **Set up manually** or **Dismiss invitation** saves a personal
dismissal for the signed-in user without creating shared progress or canonical
records. Voluntary setup remains available to authorized operators. The compact
Guided setup area below the Dashboard heading shows **Start guided setup** for a new setup and **Resume** with the
saved profile and current stage for shared progress. It targets the active
Dashboard Site or identifies a sole resumable Site if it differs from the
workspace selection. After completion, Site managers see one outlined
**Guided setup** action opposite the Dashboard title. It opens that Site's
completed setup, and the progress card disappears. The authorized chooser
marks Sites with resumable and completed progress, suggests a unique authorized pair and
requires explicit selection when there are several choices. It uses the same
Customer and Site create and rename APIs as normal administration. Each create
has its own confirmation and transaction. If creating a Site fails, the
Customer remains selected. If a create response was lost, refresh choices and
look for the record before retrying.

Choose the **Homelab** or **Blank** profile and confirm Environment to open
Capabilities. Before confirmation, **Save & exit** saves the pending profile.
A different pair has its own progress. After confirmation, **Back to
Environment** lets you inspect the fixed pair and profile or rename the
Customer or Site if authorized. Return to Capabilities to continue editing.

## Select and apply capabilities

Homelab shows one expandable card per Business Function, with Standard
(recommended) and Extended (optional) Services. The first visit recommends
eight Business Functions, 24 Standard Services and their 24 Supports
associations. Each Function can be selected on its own. Selecting a Service
adds its parent and its catalogue-defined Supports association. Deselecting a
Service removes its associations. Clearing a Function clears its Services and
associations, and choosing it again restores those choices for the editing
session. **Select all Services** selects remaining Services across both tiers.
Each Business Function header shows the selected-service count. Its indented
**Standard Services** and **Extended Services** groups show the recommended
and optional choices. Selection actions affect the chosen entries. The summary counts the actual
selected Functions, Services and Supports associations.

Use **Edit** on a selected entry to change its name or description. Services
also support an active managed Service Type and Criticality level. **Restore
catalogue defaults** clears one entry's overrides. **Restore recommended
selection** restores the catalogue recommendations and asks before discarding
customised values. If a classification is unavailable, the wizard identifies
the affected Services. **Edit classifications** opens the affected Service's
editor. Choose an active value if authorized, or deselect that Service.

Atlas previews the selection as it changes. Existing-name warnings identify
names that already occur in authorized Customer-wide records. You can rename,
deselect or continue with a warned entry. The canonical create validation still
applies. **Review selection** shows the selected records, classifications,
warnings and counts before the explicit **Apply capabilities** action. Expand a
customised description to inspect the text that will be saved. Services without
a selected Supports association appear under their own heading. Apply
creates new Customer-wide records, which other authorized Sites can use.
Existing records stay as they are. On success, the wizard shows the creation
counts from the API and opens Add Integrations.

**Save & exit** stores the selection and selected-entry overrides for the
confirmed Site. **Resume** restores the saved Function, Service and association
IDs and their overrides. A draft can contain a Service without its parent or
both endpoints without a Supports association. Opening, editing descriptions,
previewing, reviewing and saving preserve that membership. **Skip capabilities**
records the decision and advances to Add Integrations without creating records. It asks
before discarding selections or edits. Blank provides the manual setup path
and Skip without a starter catalogue.

After an initial decision, use the Capabilities entry in the progress rail or
**Open capability catalogue** to start an additional import. The selection
starts empty unless an additional-import draft exists. An additional Apply
creates new records and preserves the current stage and other decisions.
Visiting Environment preserves your current selection and local edits when
you reopen Capabilities in the same wizard session.

If another administrator changes progress, **Reload saved progress** fetches the
shared state and asks before discarding local changes. Review the refreshed
selection before applying. If the saved draft uses another catalogue version,
**Review current catalogue** enables review of the installed version. Saving or
applying then explicitly replaces the stale draft. If the Apply response is
lost, use **Retry this Apply** in the same browser tab, including after a page
reload. Atlas keeps only the submission UUID and the requested workflow version
in per-tab storage and replays that exact command to recover its outcome.

## Persistence, tenancy and writes

- PostgreSQL stores at most one attached `site_onboarding` row per Site. A
  composite foreign key enforces the Customer/Site pair. Draft-only rows detach
  if the Site is reassigned or deleted. Explicitly started or confirmed progress
  prevents either operation. The bootstrap invitation marker clears if that
  pair is removed or transferred.
- The workflow stores draft and confirmed profiles, cursor, explicit stage decisions, and
  lifecycle with started, updated and completed timestamps. An absent row means
  `not_started`. Stage decisions can represent completion, skip or attention.
  The Environment and Capabilities commands write their respective decisions.
  Last actor and ordinary Atlas audit events record authenticated mutations. Per-user invitation dismissal is held
  separately in `onboarding_invitation_dismissals`.
- Status reads and personal dismissal require `customers.view` and the pair's
  `sites.view`. The chooser and shared progress mutations also require the
  relevant `sites.manage` grant. The scoped API uses UUIDs in the path
  and reloads grants after waiting for mutation locks. Scoped failures return
  Atlas's nondisclosing 404. Ordinary authentication and permission failures
  preserve their standard responses. Workspace headers confer no wizard
  authority. The canonical Customer and Site routes continue to enforce their
  own creation and rename permissions.
- Start uses PostgreSQL's unique Site key and conflict-safe insertion. A repeat
  returns the current state, including saved progress. The first draft save
  supplies version 0 and inserts only if progress is absent. Stage, save and resume
  writes serialize on the row and require its current version. Duplicate resume
  while already active returns current progress without writing. A stale write
  returns 409 and the wizard offers **Reload progress**. Reads preserve all
  timestamps and version. Only the explicit Finish command records completion.
- Site progress and invitation preferences participate in Atlas's PostgreSQL
  backup and restore. Restoring onto a fresh host keeps the source installation
  identity and saved setup. An older database without a marker remains without one.
  Migration `20261122_0034` adds empty tables and nullable
  bootstrap markers. Its downgrade removes these E1-A records and markers.

## API surface

All paths below use the `/api/onboarding` prefix. The pair prefix is
`/{customer_id}/{site_id}`.

| Method and path | Contract |
| --- | --- |
| GET `/contexts` | Authorized setup choices and context creation eligibility |
| GET pair | Canonical context names, status, optional progress, Site management capability and the current user's invitation state |
| POST pair `/start` | Create or return shared progress |
| PATCH pair `/environment` | Confirm `environment_profile` with `version` |
| POST pair `/save` | Save with `version` and optional `draft_profile`. Supply version 0 and the profile for the first draft save |
| POST pair `/resume` | Resume saved progress with `version` |
| POST pair `/invitation/dismiss` | Dismiss the optional invitation for the authenticated user |
| GET pair `/showcase` | Display-safe aggregates and bounded examples for the confirmed setup |
| POST pair `/complete` | Complete an active workflow at Showcase using `{version}` and return updated progress |

## Capabilities API (E1-B)

Each endpoint uses the same authenticated availability check and exact Customer/Site
pair as Environment. The confirmed profile remains fixed. All paths in the
table are relative to `/api/onboarding/{customer_id}/{site_id}/capabilities`.

| Method and path | Request and response |
| --- | --- |
| GET root | Returns the fixed profile, current workflow `version`, permissions, catalogue, recommended selection, optional shared draft and `draft_stale`. Blank returns null catalogue, defaults and draft. |
| POST `/preview` | Takes `{version, selection}`. Validates the selection and returns `{warnings}` without saving or creating records. |
| PUT `/draft` | Takes `{version, selection, save_and_exit?, replace_stale_draft?}` and returns updated progress. Both flags default to false. |
| POST `/apply` | Takes `{version, submission_id}`. Applies the saved draft for that version and returns `{submission_id, version, current_stage, created: {functions, services, associations}}`. |
| POST `/skip` | Takes `{version}` and returns updated progress. Available at the initial Capabilities stage for either profile. |

The bundled Homelab catalogue is available offline and has its own schema
version (1) and content version (1.0.0). The fixture retains the approved
wording, display taxonomy, order and readable definition and association IDs.
First entry recommends eight independently selectable Business Functions,
24 Standard Services and their associations. All 18 Extended Services are
available. After a Capabilities decision, the full catalogue remains available
with an empty default selection. The API accepts eligible association IDs and
allows either endpoint to be selected independently. The wizard uses approved
association IDs for linked selection actions and preserves the association
membership supplied by a saved draft.

Authored Business Function names in the bundled English catalogue must contain
only ASCII characters after the canonical whitespace trim. The offline validator
checks those names case-insensitively. This comparison matches PostgreSQL 17
with the `en_US.utf8` locale for ASCII names. Other locales can case-map ASCII
letters differently, including `I` in Turkish. PostgreSQL remains authoritative
for uniqueness at write time. Catalogue descriptions, user-edited names in
Apply, and ordinary Business Function names can contain Unicode.

Send `catalogue_id`, `schema_version`, `content_version`, `functions`,
`services` and `associations` in each selection. Function and Service arrays
contain objects with a definition `id` and optional `name` and `description`
overrides. Services also accept `service_type_key` and `criticality_key`.
Omit overrides to use the definition values. A null description clears that
field. Association entries are definition IDs. The API returns the stable
defaults in `default_service_type_keys` (keyed by the approved label) and
`default_criticality_key` (`medium`). Offer alternative active keys through the
ordinary Service Type and Criticality reference APIs, which enforce their
own read grants. The import resolves global active records by key at runtime.
An administrator can rename a display label without changing lookup behavior.

The request schema bounds counts, text and identifier lengths and rejects extra
fields. Requests over 12 MiB return 413. Invalid definitions, endpoints, values
or inactive reference keys return 422. Field errors may carry
`{code: "invalid_selection", definition_id, message}` in `detail`.
Preview may return `{code: "existing_name", definition_id}` warnings when
canonical name comparison finds a Customer-wide record visible to the caller.
The database enforces canonical uniqueness for each create, including Service
slugs. A conflict returns 409 and the selection remains available for edits.

### Draft, Apply and replay

- To apply, first PUT the reviewed selection, then send the returned workflow
  version and a new client-generated UUID. The version identifies the exact
  shared snapshot and prevents applying a draft another Site manager changed.
  Save & exit sets the Site workflow to saved. Use the existing `/resume`
  command before applying or skipping saved progress.
- When a draft has a different installed catalogue version, GET exposes the
  saved content with `draft_stale: true`. Review against the current catalogue
  and send the new version tuple with `replace_stale_draft: true` to replace
  the old draft. Apply rejects stale drafts. Skip can discard one.
- Apply creates ordinary Customer-wide records. Selected links connect only
  Functions and Services created in the same transaction and use Atlas's
  standard Supports association. A new Service uses its reviewed description,
  including any operator override, as both Description and initial Purpose.
  A cleared description leaves Purpose unset. Apply sets Purpose before
  recording declarations and evaluating completeness. The ordinary create and
  association operations write audit, declared knowledge, Changes and
  completeness state.
  Apply, ordinary Customer-wide Service creates, and Service edits ending at
  Customer scope use the same transaction lock before claiming unique names or
  slugs. This also serializes imports from different Sites within the Customer.
  Apply and ordinary Service creation take shared locks on their selected
  Service Types and Criticality levels before any Customer inventory lock.
  A reference edit that changes completeness rules waits for in-flight
  creations before finding the Services to reevaluate. The reference edit and
  the resulting completeness changes commit together.
  The draft clears on success. The first decision advances to Add Integrations.
  Later imports preserve the cursor and other stage
  decisions. Skip and the Blank profile create zero operational records.
- If the Apply response is lost, resend the same UUID and the same version.
  Authorized replay returns the original outcome, even after progress or
  catalogue versions have advanced. A UUID used with a different workflow
  version returns 409. Using it against a different Site returns a
  nondisclosing 404. A deliberate later import uses a fresh UUID and the current
  version. Repeated definitions can create additional records with names valid
  under ordinary Atlas rules.

### Permissions

| Operation | Required grants |
| --- | --- |
| Read Capabilities and preview | `customers.view` for the Customer and `sites.view` for the Site |
| Read, save or replace the shared draft; Apply; Skip | The above and `sites.manage` for the Site |
| Apply or replay with Business Functions | Additionally `business_functions.manage` at Customer scope |
| Apply or replay with Services | Additionally `services.create` at Customer scope |
| Apply or replay with associations | Additionally `business_functions.manage` and `business_functions.view` at Customer scope |
| Validation of alternate Service Type or criticality keys | The corresponding `service_types.view` or `criticality_levels.view` grant required by the ordinary reference list |
| Existing-name warnings | The relevant `services.view` or `business_functions.view` at Customer scope |

GET returns `can_manage`, `can_create_functions`, `can_create_services`,
`can_create_associations`, `can_view_service_types` and
`can_view_criticality_levels` under `permissions`. Mutation requires the
applicable flags together. A Site grant cannot authorize Customer-wide creates.
Canonical pair checks use path UUIDs. Workspace headers do not grant or
override access. Apply rechecks grants under Site, workflow, submission and
reference locks and before commit. Draft and Skip recheck under the Site and
workflow locks.

### Storage and release

Migration `20261125_0035` adds a nullable versioned draft to `site_onboarding`
and an Apply receipt keyed by submission UUID and attached to the same
workflow row. A receipt stores the requested version and aggregate outcome.
It contains zero canonical record IDs and is retained for the life of the
workflow. Confirmed progress continues to protect the Site from deletion or
transfer. Whole-database backup and restore preserve draft and replay state.
Downgrade to E1-A removes drafts and receipts while preserving canonical
records, workflow versions and decisions. After re-upgrade, a former committed
submission's original version is stale and cannot create objects on replay.

The fixture lives at `apps/api/app/onboarding_data/homelab-v1.json`. Update the
content version and approved-fixture test when approved content changes.
Docker and native archives require the same file. The API image and the
catalogue tests validate its structure, check Business Function name uniqueness
after trimming and lowercasing, and reject duplicate generated Service slugs.
The fixture is independent of the signed Connector Catalogue and Atlas release
metadata.

## Add integrations (E1-D)

Add Integrations shows the confirmed Customer and Site, followed by
**Configured integrations** and **Available connectors**. The first section
shows the connection's enabled state, recorded connection test when available,
and the active or latest discovery run. Opening or resuming the stage reads
current records. Use **Reload integration status** to pick up concurrent
administration changes. Atlas polls active discovery while the stage is open
and stops when the run settles, when you leave, or after five minutes.

The **Connector Catalogue** lists executable connectors and their package
status. The **Capability Catalogue** in Step 2 contains starter Business
Functions and Services. Installed connectors and applicable bundled packages
are available offline. **Refresh catalogue** explicitly checks the official
source for operators with global runtime management access. Atlas applies the
standard verification and refresh cooldown rules. A failed official check
leaves local options available.

Use **Install** for an eligible bundled package or **Review & install** for
an eligible official package. Review the exact package, source and available
qualification evidence and confirm activation. Installation and updates apply
to the entire instance and require global `integration_runtime.manage`.
Installed packages remain available to configure while eligible updates can
be reviewed separately. Connector verification, runtime compatibility,
mapping requirements and update preflight use the standard catalogue commands.
When mandatory mappings are unresolved, the card identifies the source classes
for the selected version and disables its install action. **Resolve mappings**
opens the existing global mappings editor. **Return to Guided setup** reloads the
Site's saved progress and the Connector prerequisites. The catalogue preview
checks existing mappings and the exact stable-key recommendations the installer
already supports. It makes no mapping writes.

**Configure** opens the standard integration creation form with the Customer,
Site and connector fixed. Fill the connector's connection fields and run
**Test Connection**. Configuration changes clear the successful test. Atlas
checks the same package identity at the probe and save. Unsaved credentials
are transient masked inputs. Leaving an edited form discards its entries
after confirmation. A saved integration uses Atlas's existing encrypted
storage. The preview probe is audited. Saved-card test history comes from
the integration's recorded test fields.
The form generates one version 4 UUID per form session using browser
`crypto.getRandomValues`. The same creation key is used for retries and is
available on both LAN HTTP and HTTPS.

For a discovery-capable connector, **Save & discover** creates the connection
and explicitly requests one manual discovery run. For a probe-only connector,
**Save integration** creates the connection. The wizard creates manual
schedules. A rejected save keeps the editable form. When a save succeeds
and discovery is rejected, use **Retry discovery** on the saved integration.
The discovery service serializes concurrent execution for the same
integration. Atlas shows queued, running, completed, failed or cancelled
status and recorded observation counts. Accepted knowledge changes through
the ordinary reconciliation workflow.

After a lost save response, the wizard looks up the canonical creation key.
After a lost discovery response, **Check operation status** reloads the
Site's discovery records. The browser session retains the unresolved
request across reload and resume and blocks further dispatch from that
session. A visible run can be used for setup while the earlier request's
outcome remains unknown. **Use available run and continue** acknowledges
the unresolved local operation after the Site decision succeeds. Manual
continuation is also available. The manual start API guards against
overlapping active runs. Exact request attribution after a lost response
is unavailable through its history reads.

**Save & exit** saves the shared Site progress. Resume reloads canonical
integrations and discovery. **Back to Capabilities** opens the previous
step with its decision preserved. **Continue to Discovery Review** records
the decision when Atlas has a queued, running or completed run from a
non-retired integration in the confirmed Site. Displayed discovery history
can include a different run. If a concurrent change makes the candidate
ineligible, the wizard refreshes status so you can choose how to continue.
**Continue without integrations** records a skip in either profile and
preserves configured integrations and their history. Both decisions open
Discovery Review. Reopening Add Integrations preserves
the current workflow stage and later decisions.

### API contracts

- `GET /api/integrations?include_discovery=true` adds bounded discovery
  readiness, a credential-free status summary and an eligible
  `continuation_run_id` (or null) for each returned integration. Atlas
  chooses the newest eligible run per integration with an ID tie-breaker.
  The wizard uses the first eligible integration in the scoped list.
  `GET /api/integrations?creation_key=<uuid>` looks up an existing create
  request. Both options require the confirmed Customer and Site context
  headers and retain the existing integration visibility checks.
- The creation and unsaved test input accepts an optional
  `expected_connector_digest`. A different active digest returns 409.
  Integration creation accepts `start_initial_discovery`, defaulting to
  `true` for existing callers. Onboarding passes `false` before issuing
  the existing explicit discovery action. The ordinary form, package
  activation, discovery start and discovery read endpoints handle their
  respective permissions and persistence. Save and explicit discovery start
  revalidate the originating session and current scoped grants at their write
  checkpoints. If either transaction is rejected, its uncommitted changes roll
  back. A previously saved Integration remains available after a failed
  discovery start.
- If an overlapping write owns the Connector or creation key, a save returns
  HTTP 409 with code `integration_save_busy`. The form keeps its entries.
  Retry with the same creation key. If the earlier request already committed,
  Atlas returns the previously created Integration. See
  [Integration save concurrency](integrations/Atlas_Integration_Architecture_and_Design_Specification_v1.3.md#integration-saves-and-package-lifecycle).
- `POST /api/onboarding/{customer_id}/{site_id}/integrations/decision`
  accepts `{version, decision, discovery_run_id?}` and returns existing
  progress. The availability check and scoped Site management apply.
  `completed` requires a current authorized run for a live integration in
  that exact Site. `skipped` carries no run ID. Shared version conflict
  returns 409 and the wizard offers **Reload progress**. The existing
  onboarding row stores the decision and the audit event records the actor.

## Discovery Review (E1-E)

Step 4 uses the confirmed Customer and Site and shows the active or latest
discovery status per visible integration. Review available discoveries while
other runs are queued or running. The proposal queue spans completed runs
from the Site's visible reconciliation sources, including still-current
proposals from earlier runs. Observations, outstanding proposals, and
accepted decisions have separate counts or labels. Retired integrations and
stale source claims are excluded from the outstanding queue.

**Review discovered inventory** groups proposals by Asset, shared Network
and other source identity. Summary counts show new Assets, associated
technical facts, and exceptions. Expand an inventory group to inspect its
proposals, observed values and the identity of affected records. Group
selection spans the inventory pages. Deselect an Asset to exclude its group.
Deselect a shared prerequisite to leave its dependent proposals open, even
when their own groups are selected. Expand **Exact proposals and targets**
in the confirmation to see what will be accepted. Existing-Asset associations
identify the canonical target by name and UUID.

**Needs review** lists individually actionable exceptions with search and
source and proposal filters. Identity ambiguity, conflicting accepted
knowledge, changed configuration that would overwrite existing values,
deferred decisions, unresolved dependencies and lifecycle decisions stay
here. **Review proposal** uses the established Reconciliation actions and
specialized versions. Retiring an Asset still requires its explicit lifecycle
confirmation.

### Inventory approval

**Review and accept selected inventory** prepares a read-only, signed
manifest of up to 2,000 proposal IDs, versions, intended actions, existing
canonical target IDs, prerequisite proposal IDs and approved icon IDs.
The manifest signs its issuance and expiry times, the originating user and
authenticated session identity and generation, and the restore epoch. It
expires 30 minutes after issuance or at session expiry, whichever comes first.
Preparation checks the inventory version already displayed by the browser.
Atlas adds eligible dependent proposals whose prerequisites are selected
and unambiguous within that version. The order is Asset and Network
identity, Interface identity and configuration, then facts and
relationships. The manifest remains fixed after confirmation.
The interface reports any proposals beyond the bound.

Execution uses the existing Site advisory, Integration, source, canonical
subject, proposal and assertion lock order. It rechecks approval expiry,
the original authenticated session, the authoritative restore epoch, and
current grants after waiting for locks, before each decision, and after
staging the receipt immediately before commit. Under PostgreSQL READ COMMITTED,
each checkpoint sees revocations committed before it.
Grant administration is independent of this transaction, so a revocation
after the final checkpoint may race with commit.

Before acquiring mutation locks, Atlas arms PostgreSQL's
`transaction_timeout` on the top-level write transaction with a local
setting. The deadline is the earlier of approval expiry and originating
session expiry. Atlas computes the remaining budget against PostgreSQL's
clock, caps it by the application's remaining lifetime, and preserves any
earlier configured transaction limit after accounting for transaction time
already elapsed. The timer is armed outside the item savepoints. Commit or
rollback restores the previous setting on a healthy pooled connection.
PostgreSQL terminates a timed-out backend and Atlas discards that connection.
The guided inventory write path requires PostgreSQL 17 or later. Standard
individual reconciliation and read-only receipt recovery remain available
on PostgreSQL 16. [PostgreSQL transaction timeout](https://www.postgresql.org/docs/17/runtime-config-client.html#GUC-TRANSACTION-TIMEOUT)

The server-side boundary is PostgreSQL's transition into its
non-interruptible commit section. The timeout can abort the transaction while
PostgreSQL waits for COMMIT and during interruptible pre-commit work.
PostgreSQL disables the timer as it enters the commit section. Durable commit
and acknowledgment can finish after expiry once that boundary has been
crossed. Timeouts are delivered at PostgreSQL interrupt checkpoints and
depend on advancing server time. A committed transaction remains committed.
If the connection is lost and the outcome is uncertain, Atlas returns an
error and the operator can check the committed receipt.
[PostgreSQL 17 commit implementation](https://github.com/postgres/postgres/blob/REL_17_STABLE/src/backend/access/transam/xact.c#L2145-L2177)

Atlas compares each active proposal's current version and planned identity
and dependencies with its approved entry before canonical application.
Dependent proposals may use a target produced by a prerequisite accepted
by this approval. Atlas verifies the resulting target inside the item's
savepoint before keeping its writes. A rejected, changed or independently
resolved prerequisite cannot add authority for its dependents. Canonical
reconciliation still owns the knowledge, Changes, completeness and
actor-attributed decision audit. Per-item failures roll back the item
savepoint and leave independent successes eligible to commit. Loss of
required authority rolls back the whole uncommitted approval.

The approval receipt is written to the existing audit trail in the decision
transaction. The Site inventory lock serializes duplicate submissions.
**Check inventory result** reads a committed receipt by its approval ID.
The originating user can recover it after signing in again or restoring a
backup that contains it, with current Site and Reconciliation view access.
**Retry approved inventory** resubmits the signed manifest and requires
the original valid session, unexpired approval and current restore epoch.
When those checks fail, discard the retry and start a fresh review with
explicit confirmation. A committed receipt reports accepted, already
resolved, blocked and failed outcomes and the number of icons applied.
Individual decisions with an uncertain response still use
**Check proposal status** to read current state without attributing it to
the lost request.

**Back to Add Integrations** opens the existing configuration and discovery
stage. **Save & exit** saves the Site workflow and keeps committed decisions
and independent discovery work. Resume reloads the canonical queue. In a
manual setup, continue with an empty queue. **Continue to Link Services**
requires acknowledgement when proposals remain, discovery is active or the
operator cannot inspect the required status. **Skip Discovery Review** records
a separate decision and advances directly. Outstanding proposals remain
available in Reconciliation. Revisiting Step 4 after advancement preserves
the saved cursor and stage decisions.

### Suggested Asset icons

New Asset groups show conservative suggestions from the pinned selfh.st
index. Exact reviewed titles and aliases can have one separated numeric
instance suffix. Ambiguous and unmatched names keep the Asset Type icon.
**Apply matched icon suggestions to new Assets** explicitly enables bulk
approval. Each suggested icon can be excluded. The confirmation shows
the exact selected provider IDs and count. The canonical decision checks
the provider ID and new-Asset outcome under the existing locks, stores
the URL as presentation, and records icon approval in the audit. Existing
Asset icons are preserved. A preview failure does not prevent acceptance.
The standard Reconciliation action **Accept asset with suggested icon**
continues to use its single-proposal version and explicit approved ID.

### API contracts

Paths below are relative to `/api/reconciliation-entities/discovery-review`.
The Guided setup availability check and confirmed Customer/Site scope apply.

- `GET /inventory` returns the bounded inventory groups and version,
  paginated exceptions, and the unfiltered Site and run summary. The
  `search`, `source_id`, `category`, `offset` and `limit` parameters
  apply to exceptions. Repeated `decision_id` values return scoped
  individual decision statuses for recovery.
- `POST /plan` accepts the displayed inventory version, selected group IDs
  and optional proposal-to-provider icon IDs. It returns the signed
  session-bound manifest with `issued_at` and `expires_at` as Unix seconds.
- `POST /execute` accepts the exact signed manifest within its original
  session and restore epoch. A valid duplicate submission returns the
  existing receipt.
- `GET /receipts/{plan_id}` returns an existing receipt to its actor with
  current scope and Reconciliation view access. A missing receipt returns
  `404`.
- The existing proposal page and page acceptance endpoints remain
  available to their callers. Standard per-entity and individual
  Reconciliation endpoints retain their contracts.
- Individual reconciliation, identity and lifecycle decisions call existing
  endpoints and use their specialized reviewed versions. Access to Site
  progress does not confer reconciliation, integration or domain permissions.
- `POST /api/onboarding/{customer_id}/{site_id}/discovery-review/decision`
  accepts `{version, decision, review_version?}`. With `completed` or
  `attention`, send the Site summary version. Atlas rechecks the live
  summary and returns a reviewable conflict when it changes. `skipped`
  omits the review version. The existing workflow version and Site manager
  grant apply to all three decisions. Success advances to `link_services`
  and records the actor. The workflow stores no copy of review data.

## Link Services (E1-F)

Step 5 uses the confirmed Customer and Site for either profile. Search by
Service name or filter by **All Services**, **Unlinked** or **Linked**. The list
includes visible Customer-wide Services and Services for this Site. The summary
counts visible, current Asset dependencies at this Site across the full eligible
Service population. Mappings that were saved before guided setup count. Where
permissions limit the projection, the affected mapping status is unavailable.

Select a Service to view its linked Assets. Existing visible mappings to retired
Assets show their lifecycle. Visible mappings at other Sites provide read-only
context. Search available Assets by name and filter by managed Asset Type.
Check up to 25 Assets, including across pages, and choose **Add selected Assets**.
The picker, linked rows and confirmations show each Asset's name, type and
full canonical UUID, with its hostname when available. Picker checkbox labels
include the same identifying information. Confirm the Service and the selected
Asset identities. Each confirmed Asset is saved independently using the
canonical `depends_on` type and the ordinary required dependency default. A
mapping leaves the failure effect unknown. An Asset can support several Services.

Result messages identify added, already-linked, rejected and unconfirmed
requests. Atlas stops sending new requests for that confirmation when a response
is uncertain. **Check current mappings** reloads the canonical state before a
new explicit attempt. The browser tab remembers the unconfirmed operation for
that Service across reloads. A current link may have been created by another
operator. Its presence alone gives no attribution for the unconfirmed request.
To end a mapping at this Site, choose **Remove** and confirm the Service, Asset
and relationship type. If the relationship changes, Atlas refreshes the mappings
and requires a fresh confirmation. Canonical relationship history and its
provenance remain available.

**Save & exit** saves shared Site progress and keeps all committed changes.
Unsubmitted selections are cleared when changing Services or leaving the step.
**Resume** loads live canonical mappings. **Continue to Review & Ready** allows
outstanding work after acknowledgement. **Skip** preserves existing mappings
and records an explicit decision. After advancing, reopen Link Services from
the progress rail to view or edit its current mappings and return to the saved
cursor. Shared version conflicts use **Reload progress**. Existing mapping
commits survive a conflict.

### API and write contract

All paths are relative to `/api/onboarding/{customer_id}/{site_id}/link-services`.
Reads and writes use the authenticated availability check and the confirmed pair.

| Method and path | Contract |
| --- | --- |
| GET root | Returns the authorized Site summary and a deterministically ordered Service page. `search`, `mapping`, `offset` and `limit` filter or page the list. |
| GET `/services/{service_id}` | Returns visible Site and other-Site mappings, mapping permission, managed Asset Type options, and a page of eligible, unlinked Assets. `search`, `asset_type`, `offset` and `limit` affect the available Asset page. |
| POST `/services/{service_id}/assets/{asset_id}` | Adds one selected Asset via the canonical operation. The result distinguishes `added` and `already_exists`. |
| DELETE `/services/{service_id}/mappings/{dependency_id}` | Requires `{removal_version}` from the reviewed mapping. Ends the dependency through the canonical operation. Returns `409 link_mapping_changed` for stale confirmation and `404` if the dependency is no longer available. |
| POST `/decision` | Accepts `{version, action, acknowledge_attention?}`. `continue` checks current visible totals and requires acknowledgement of outstanding or unavailable mappings. `skip` records an explicit skip. Both advance to `review_ready`. |

The read projection counts canonical current relationships with endpoint and
relationship view checks. Archived Services are excluded from the picker.
Retired Assets are excluded from new mappings. Other-Site context also requires
access to that Site. A null projection or count indicates lack of visibility.
Pagination does not cap the Site summary. Read scope and count rules are shared
by the page and progression command.

Writes require Site setup management, Service and Asset view, and dependency
view and management at the canonical scopes. Customer-wide Service permissions
must apply at Customer scope. Writes use the existing Asset then Service row
locks, load current endpoints and effective grants after waiting, and recheck
grants before commit. Like Discovery Review, the check sees committed
revocations at its checkpoint. Grant administration remains independent. Link
Services does not change Asset identity or acquire the identity inventory lock.
The endpoint locks serialize it against changes made by inventory writers.
Atlas compares the reviewed removal version with the current relationship and
endpoint identity under those locks, before any canonical removal side effects.
Relationship provenance, Changes, audit and Knowledge Completeness use existing
canonical code. Progress writes use the existing Site workflow lock and
optimistic version. The workflow uses the existing database schema.

## Review & Ready (E1-G, D86)

Review & Ready presents the saved decisions for Environment, Capabilities, Add
Integrations, Discovery Review and Link Services alongside current configuration.
For example, Skipped Capabilities can still show Services created in Atlas.
Use each stage's **Review** action to revisit it. **Return to current stage**
reads the latest shared workflow progress before opening its current stage
and refreshes the review if that is still the current stage. If the read
fails, you can retry without leaving the revisit. During a revisit, the stage
rail labels the authoritative current stage and offers the same progress check
from its stage button. Temporary stage-rail visits preserve local Capabilities
selections, edits and open forms until you discard, save or apply them.
The confirmed Customer, Site and profile appear under the Guided setup heading
throughout the wizard. The Knowledge Gaps action
establishes the confirmed Customer and Site workspace before opening the Dashboard's
required-or-conditional, open-or-deferred filter. Leaving the wizard or choosing
a newer workspace invalidates a pending handoff.

`GET /api/onboarding/{customer_id}/{site_id}/review-ready` is a read-only
projection that becomes available when Step 6 is reached. It uses the path's
confirmed UUID pair and ignores ambient workspace headers. The wizard makes a
single request for authorised counts and display-safe integration status. The
existing operational list endpoints use workspace headers and several are
paginated, so the projection can reuse their scope and status logic while
providing exact aggregate counts for the wizard. Business Functions follow the
canonical active catalogue scope. Active Service and mapping counts use the
Link Services summary. Both include Customer-wide records where permitted.
Discovery uses the existing outstanding queue and batch eligibility, with
individual conflicts and other exceptions accounted for separately. Run status
and decision visibility are independent. The Integration list displays up to 500
current Site integrations with an explicit indication when more exist. Knowledge
Gaps reuse the Dashboard's scope, live-record policy, requirement levels and
statuses. Restricted projections are null. Verified visible counts can be zero.

**Save & exit** keeps the shared cursor. If Atlas confirms the save and the
workspace lookup fails, the Dashboard receives the Site path from the earlier
operation. It reads authorized Site status once per path and shares the
response between normal entry and recovery. The response describes workflow
state at the time of the server read. When that snapshot shows a completed
workflow for the active Site, the Dashboard uses the **Guided setup** header
action. Otherwise the recovery link is **Open guided setup**, with the
Customer and Site identified when they differ from the active workspace.
Opening either link loads the persisted workflow from the API and shows its
current stage. Disabled Guided setup or a failed, unavailable or unauthorized
status read suppresses recovery. Navigating away or switching workspace
cancels pending recovery.
**Continue to Showcase** sends the
current workflow version to `POST .../review-ready/decision`. It records the
advisory acknowledgement and advances to Showcase. It uses the existing
Site management check, progress lock, grant refresh, version conflict recovery
and workflow audit. Progression remains available with outstanding work or
restricted domain reads. The review and acknowledgement do not execute
discovery, evaluate Knowledge Gaps or write canonical configuration.

## Showcase and completion (E1-H)

Showcase presents current records for the confirmed Customer and Site.
The Business Function and Service counts include visible Customer-wide
records and records assigned to that Site. Function groups show current
associations with authorized Services. Showcase uses one effective time for
these associations, inclusive of the start and exclusive of the end. Each
Function counts an associated Service once. The Service total also identifies
Services with no effective association to a visible Business Function.
Ordinary relationship lists and lifecycle operations continue to use their
existing open-row convention.
The page displays up to six Functions
and four linked Service examples per Function, with exact totals and
remaining counts. Inactive Functions and archived Services are excluded.
Network inventory includes authorized Customer-wide Networks. Assets and
Integrations are Site-local. The Asset metric follows the Dashboard's
non-retired inventory count and groups it by managed Asset Type. The chart
shows the eight largest types and pools the remainder. Integration counts
exclude retired records and expose enabled and disabled counts and current
discovery activity. The response contains no connection configuration.

The connected knowledge section uses Link Services' exact Site mapping
summary, including retained links to retired Assets where E1-F counts them.
Asset-to-Asset relationships count once across visible non-retired endpoints
in the confirmed Site. Network interface memberships connect visible Assets
to visible Site and Customer-wide Networks. A null field indicates
restricted visibility. A numeric zero or empty list represents a verified
empty visible scope. The browser shows loading and retry states separately.
The API uses SQL aggregates across the authorized population and avoids
paging the inventory or traversing either graph. The Knowledge Graph,
Topology and dependency scenario actions use existing routes with verified
workspace selection before leaving the wizard.

**Finish setup & explore Atlas** completes an active workflow at Showcase,
even when optional stages were skipped or work is outstanding. Atlas locks
the confirmed Site and workflow using the existing write path, refreshes
grants at the established checkpoints and checks the optimistic version.
The transaction records the Showcase decision, completed status, timestamp,
last actor, new version, and one `onboarding.completed` audit event. It
leaves canonical records and earlier decisions intact. Competing or
stale commands recover through **Reload progress**. If a response is
uncertain, the wizard first reads authoritative shared progress. It uses
neutral completion feedback when that read confirms completion and
requires an explicit new action for any later attempt.

After a confirmed commit, the wizard returns to the Dashboard and tries to
restore the confirmed Customer and Site. If workspace verification fails,
the Dashboard uses the available context and offers a link to the completed
setup. **Save & exit** and exploration leave completion unchanged. A Site
manager can reopen a completed workflow, visit earlier stages, make
explicit configuration changes or additional Capability Catalogue imports,
and return from Showcase without another Finish request. Completion and
invitation eligibility are scoped to each Site.
