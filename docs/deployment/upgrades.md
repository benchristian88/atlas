# Atlas package installation and upgrades

The B1.3 additive migration `20261021_0031` creates instance-global official
catalogue revisions/state without network access or changes to integrations,
credentials or installed packages. Existing package inclusion covers the new
API sources, migration and opt-in acceptance script in Docker and native releases.
Downgrade refuses to discard accepted catalogue history. See the
[consumer/operator contract](official-catalogue.md) for publication prerequisites,
safe diagnostics and restore limitations; no startup refresh is introduced.

Obtain the matching artifact, manifest and `SHA256SUMS` from the
[official release page](https://github.com/benchristian88/atlas/releases).
[Verify checksums](releases.md#assets-and-validation) before extraction.
Packages have one versioned root. Fresh installation invokes the
installer inside that root: `python3 infra/install/compose.py` for Docker, or
`sudo python3 infra/install/native.py` on a prepared Debian/Ubuntu systemd host.
Keep the [installation prerequisites](installation.md) and proxy/one-ingress contract.
Git is no longer a production installation prerequisite.

## Reconciliation integrity migration 0032

`20261101_0032` is an unmerged, unreleased migration on the reconciliation fix
branch. Its amendment was authorized by the remediation request; no deployed
migration was rewritten and the enrolled acceptance instance was not accessed.
It adds independent acceptance lineage and the complete scalar uniqueness index.

Use a maintenance window. An ACCESS EXCLUSIVE assertion-table lock freezes
writers before preflight and remains through transactional DDL/index creation.
There is no online/concurrent index guarantee or production-volume timing claim.
Preflight refuses duplicate accepted scalar subjects without selecting a winner.
Legacy pointer classification checks source identity, canonical subject, customer,
site, predicate, freshness, acceptance, retraction, observation timestamps and
retained accepted review/Changes evidence:

- A source-current, current, deselected, non-retracted row pointing to the same
  canonical scalar subject/predicate can prove an acceptance replacement. Move
  that retained pointer to `acceptance_replaced_by_id`.
- A still-accepted source-stale row can prove source supersession only when
  source and external subject identity match, it is marked superseded, and its
  validity end matches the successor's first observation. Retain the source edge.
- Other retained edges refuse safely. In particular, a source-stale deselected
  row can represent source supersession, acceptance replacement or both. Baseline
  acceptance erased acceptance timestamps and could overwrite the source pointer.
  Even accepted decision records cannot reconstruct the missing source edge.
  An unselected source-only row without sufficient proof also refuses; this is
  deliberately conservative. Source-only edges with missing source identity,
  wrong-subject/predicate, retracted, reselection and other ambiguous pointer
  states are not guessed.

Diagnostics identify assertion IDs and a recovery path without values or secrets.
On refusal revision remains 0031, rows and retained values survive, and no new
column/index/FK remains. Keep a verified backup and the current schema. Collect
independent evidence for an audited, separately reviewed repair migration or
restore a verified pre-loss backup. Do not delete observations, clear links or
automatically choose an accepted winner to make preflight pass.

Downgrade preflight runs before any DDL or pointer copy. It refuses dual lineage,
even when both edges have the same target, and other states that cannot be
classified identically on re-upgrade (including stale acceptance-only and
unselected source-only histories). Refusal leaves revision 0032 usable and every
lineage intact. Supported source-only and acceptance-only histories and chains
round-trip losslessly; downgrade is **not generally reversible**. For unsupported
cases keep 0032 or recover a verified backup with its matching code. No parallel
history store, fabricated edge or silent history deletion is introduced.

## Proxmox guest identity migration 0033

`20261119_0033` extends `20261101_0032` with retained source binding intervals,
run epochs, retirement revisions and identity decision history. The preflight
checks scoped links, open cases and evidence membership. Conflicting scope or
duplicate open cases abort the transaction. A legacy case with incomplete
proof stays pending until a fresh successful discovery provides eligible evidence.
Existing link UUIDs, cases, observations and history carry forward.

1. Schedule a maintenance outage. Stop discovery admission, settle or cancel
   active runs and hold callbacks. Stop the old API, worker and all other writers.
2. Take a verified [encrypted backup](backup-restore.md) and retain the matching
   pre-upgrade build. Run the supported upgrade with a populated rehearsal first.
   The migration uses a five-second lock timeout per acquisition and takes strong
   PostgreSQL locks while validating data and building indexes. Local synthetic
   test timing does not size a deployment window.
3. Verify revision `20261119_0033` and matching upgraded API and worker builds
   before reopening admission and callbacks. Old processes cannot safely read or
   write retained binding intervals. Keep the installed signed Connector and
   Catalogue 2 artifacts in place.

If migration fails, its transaction leaves the previous schema available for its
matching build. A guarded schema downgrade is limited to the pre-decision
boundary before reopening service, or when retirement revision history can be
reconstructed. Once an identity decision exists, recover forward on a compatible
build or restore a verified backup on its matching build. Restoring the
pre-upgrade backup rolls back every write made after that backup across the
installation. Treat cross-version restore as outside this procedure.
See [ADR 0019](../decisions/0019-proxmox-guest-identity-resolution.md#migration-deployment-and-recovery).

## Before every upgrade

An enrolled local signed-release acceptance instance has a separate exact-build
restriction. No build-rotation procedure currently exists; follow the
[reconciliation build-transition constraint](local-release-acceptance.md#reconciliation-fix-build-transition)
before using the ordinary upgrade instructions below.

1. Create and download an [encrypted backup](backup-restore.md) and retain
   its passphrase separately. Retain the matching old release for recovery.
2. Verify the new release package and read release/migration notes.
3. Preserve protected configuration; never run a fresh installer against an
   existing deployment and never regenerate secrets to perform an upgrade.
4. Schedule a maintenance window, execute the supported helper below and confirm
   health, login/MFA, representative data and version/build identity afterward.

Upgrades do not perform automatic rollback. If an upgrade fails, keep traffic closed,
inspect service logs and recover using the matching release and encrypted restore procedure.

Guided setup becomes available by default after upgrade. An explicit
`ATLAS_ONBOARDING_PREVIEW` override in retained deployment configuration still
applies. Atlas keeps existing drafts, completed setup and personal dismissals.
An initialized database without a bootstrap invitation marker continues to open
the ordinary Dashboard. Site managers can open Guided setup voluntarily.
A failed upgrade does not require discarding the backup or creating new keys.

## Migrate an existing PostgreSQL 16 installation

Atlas requires PostgreSQL 17 or later for its guided inventory transaction
deadline. Migrate the database before upgrading Atlas. Use a separate
PostgreSQL 17 data directory or volume. Preserve the old cluster, protected
Atlas configuration, keys, and a verified encrypted backup made with the
matching older Atlas release.

1. Rehearse with a disposable target. Check Atlas database ownership,
   extensions, locale/collation, and data and index validation using the
   PostgreSQL 17 tools. Plan the outage and keep the old application package
   available.
2. During the outage, stop Atlas writers and take the final backup. Use a
   PostgreSQL 17 logical dump and restore to the new cluster, preserving the
   required Atlas role and ownership. On native installations, the
   distribution's cluster upgrade procedure or PostgreSQL's `pg_upgrade`
   in copy mode can also migrate a compatible cluster after `pg_upgrade --check`.
   The distribution procedure must leave the old data directory available.
3. For Compose, keep the existing project and state volumes. Explicitly
   configure the `postgres_data` volume to use the populated PostgreSQL 17
   volume via an operator-managed override and use that selection consistently.
   For native, make the migrated cluster available at the configured Atlas
   connection and make matching client tools available. Keep the old cluster
   stopped and preserve it for recovery.
4. Verify the target reports a PostgreSQL 17 server and that the Atlas role can
   read its data. Bring the original application up on the migrated database
   with traffic restricted, then run the candidate installer with
   `--validate-only`. Proceed with the Atlas upgrade after it passes.
5. Confirm login, inventory, encrypted backup and lease/approval behavior on
   the migrated installation before reopening traffic. Keep the old cluster
   according to your recovery and retention policy.

For a Compose migration that uses a separate volume, expose its exact name
through a Compose override. The external declaration makes a typo fail rather
than create an empty volume.

```yaml
volumes:
  postgres_data:
    external: true
    name: atlas_migrated_pg17
```

Use the original project name and include the override in every direct
Compose command. Pass the same file to the packaged upgrade helper with
`--compose-override /srv/atlas/postgres-17.yml`. The helper checks that the
running PostgreSQL service and candidate select the same volume and `PGDATA`
directory, and verifies the directory contains a PostgreSQL 17 cluster before
cutting over. Preserve any `PGDATA` override used by the migrated service.
See PostgreSQL's [major-version upgrade guide](https://www.postgresql.org/docs/17/upgrading.html).

## Docker Compose upgrade

Extract the verified new Docker package into a **new directory**. From its root,
point at the absolute path of the existing protected `.env`:

```bash
python3 infra/install/upgrade.py --method docker_compose \
  --env-file /srv/atlas-current/.env --validate-only
python3 infra/install/upgrade.py --method docker_compose \
  --env-file /srv/atlas-current/.env --backup-confirmed
```

Substitute the actual existing configuration path. The file stays in place,
preserving `POSTGRES_PASSWORD`, `AUTH_SECRET_KEY`,
`ATLAS_DATA_ENCRYPTION_KEY`, `ATLAS_BIND_ADDRESS`, `ATLAS_PORT`, proxy/cookie
settings and Compose project name overrides. Retain the old package directory
because it contains the protected configuration. Record the new active root and
use its Compose file together with that **same env-file** for subsequent commands.

The helper validates Compose and builds API/web/worker and isolated runtime
images with the retained env-file. After both preflight checks succeed, it
appends any missing local runtime settings, retains existing settings and file
permissions, and starts cutover. It stops gateway/web/API/worker, then starts
the new matching stack and waits for health. It preserves the control credential
and all existing volumes. The existing project name `atlas` (or an
existing `COMPOSE_PROJECT_NAME` override) preserves PostgreSQL, Redis and protected
`atlas_state` named volumes across directories. API startup applies migrations
and managed definitions before serving. Manual Alembic migrations require a
live PostgreSQL 17 or later connection. Offline `--sql` output is disabled so
the server version can be checked before schema changes. Gateway configuration is loaded from the
new package. No `down -v`, setup-code reset, secret rotation or restore is part
of a normal upgrade. Do not override project identity between old/new commands.
Do not run two application stacks against the same database during migration.

### Preserve the effective Guided setup setting

Leave the original API running during validation. The helper resolves the
candidate for the same Compose project from the new package and protected
env-file, then reads only `ATLAS_ONBOARDING_PREVIEW` from the running API
process. `--validate-only` runs this check and leaves the env-file unchanged.
A full upgrade repeats the check after the image build and before persisting
runtime defaults or stopping services. An absent value in the original API
allows the new default. An explicit value must match exactly, including an
empty value, letter case and significant whitespace.

An explicit value supplied through an earlier Compose override or shell
invocation may differ from the candidate. The packaged helper derives this
setting from the retained env-file and does not load external overlay files.
A conflicting value in the upgrade shell also blocks cutover. Unset that
shell value or make it agree with the retained candidate. Other supported
configuration and Compose project selection follow the existing upgrade path.

If the helper reports **Upgrade blocked before cutover**, the check has
stopped the upgrade with the existing services and protected env-file intact.
Keep using the original deployment and resolve the reported issue:

1. Use the original Compose project and invocation to identify its running
   API. If it is stopped, start it with the original configuration. If the
   project or API process cannot be verified, resolve that ambiguity before
   proceeding.
2. For a reported mismatch, confirm the original API value. For a standard
   packaged API, append `exec -T api printenv ATLAS_ONBOARDING_PREVIEW` to
   the original Compose invocation. This reads just the feature setting.
3. Add or replace only `ATLAS_ONBOARDING_PREVIEW` in the retained protected
   env-file. Use the exact value. For example, write
   `ATLAS_ONBOARDING_PREVIEW=false`, or `ATLAS_ONBOARDING_PREVIEW=` for an
   explicit empty value. Quote significant spaces, as in
   `ATLAS_ONBOARDING_PREVIEW=' true '`. Keep the file permissions and other
   keys intact.
4. Run the new package's `--validate-only` again with the original API
   running. Once validated, use the encrypted backup and ordinary upgrade
   command above. Make further feature changes after the upgrade using the
   retained env-file and API recreation.

After replacement and startup, the helper verifies the running API setting
against the candidate accepted at preflight. If this verification fails,
services may already be running from the new package. Keep traffic closed
and use the maintenance-window recovery procedure above.

Check `/api/health`, normal/MFA login and installed identity under System
Settings → Updates. The artifact-carried SHA takes precedence over the old
`ATLAS_BUILD_ID` retained in `.env`. The [single-origin](single-origin.md)
gateway/NPM contract is unchanged.

## Native/systemd upgrade

Extract the verified native package **outside `/opt/atlas`**. On the prepared
supported Debian/Ubuntu host, from the new package root:

```bash
sudo python3 infra/install/upgrade.py --method systemd --validate-only
```

Create and download an [encrypted backup](backup-restore.md), then from the
same **new verified package** run:

```bash
sudo python3 infra/install/upgrade.py --method systemd --backup-confirmed
systemctl status nginx atlas-api atlas-web atlas-worker
```

The helper always reads the existing `/etc/atlas/atlas.env` and preserves it,
the database, signing/data keys, `/var/lib/atlas` protected application state and
existing service account. It also preserves `/etc/atlas-runtime/control.secret`
and the root-owned `/var/lib/atlas-connectors` store. It stops writers, replaces
managed `apps`/`infra` trees and the original contract artifacts under `/opt/atlas`,
installs matching dependencies using the existing application and isolated runtime venvs,
builds standalone Next.js and repairs its cache ownership using the existing
unprivileged atlas identity. Shared installer functions install units,
reload systemd and wait for health. New API startup migrates and seeds before
serving. The helper preflights before stopping writers, installs distribution
nginx if missing, and updates only the Atlas-owned site and nginx ordering
drop-in after `nginx -t`. Invalid candidates restore previous managed files.
nginx is shared host infrastructure; unrelated nginx sites are neither deleted
nor stopped. Native web moves from loopback 3000 to 3001, API remains loopback
8000, and nginx owns the external Atlas address/port (default 3000). Other
services must leave loopback 3001 free. An old separate web upstream must be
changed to the single nginx endpoint. Health checks run through this ingress.
Host PostgreSQL/Redis are not recreated or provisioned again. Failure
leaves services stopped until operator diagnosis/recovery; there is no automatic
code/schema rollback. Keep the backup and old package before starting.

`--validate-only` checks package identity, protected configuration and complete
native preflight; it creates only a disposable venv probe, and installs no OS
packages or Atlas files. Read-only validation does not run an upgrade or exercise service lifecycle.
Native packaged upgrades and Docker-to-native restore have also been confirmed
in real Debian 13 testing; validate your own host and backup before proceeding.

Existing environment values are preserved; missing local runtime settings are
appended idempotently. Runtime health/failed readiness does not block core Atlas
health or setup hand-off. See [local runtime operations](integration-runtime.md).
For legacy files without
ingress settings, address detection and default port 3000 are used. Deliberately
add the actual `ATLAS_BIND_ADDRESS`, `ATLAS_PORT`, and any narrowly scoped
`ATLAS_TRUSTED_PROXIES` to the protected file to pin them. Legacy
`AUTH_COOKIE_SECURE=true` continues to require HTTPS; set it to `auto` deliberately
if using direct HTTP LAN access. `auto` retains Secure cookies for HTTPS forwarded
by an explicitly trusted proxy. The helper never silently downgrades an existing
policy. Keep `CORS_ORIGINS=` for same-origin access. Refresh the native site after
editing ingress settings with:

```bash
sudo python3 /opt/atlas/infra/install/native_ingress.py
```

Restart `atlas-api` after editing its cookie policy. Check the printed/access
endpoint's `/api/health`, HTTP setup/login, trusted HTTPS cookies, a multi-MiB
restore, login/MFA and installed SHA. Do not route to Next.js or expose FastAPI.

## Update awareness and offline operation

Global System Settings administrators see installed version, channel, build and
installation method in the Updates card. Normal access reads the process cache;
Check for updates deliberately requests a refresh, with a sixty-second minimum
between outbound requests. Success lasts four hours; failures last five minutes.
Requests use the fixed official public GitHub API, five-second total timeout,
three-page/300-record and combined 1 MiB bounds. No tokens or Atlas user/customer/
inventory data are sent, and no background telemetry or startup check exists.

Stable considers stable releases only; beta considers supported beta and stable
releases by SemVer, with stable winning at equal version. Drafts and invalid
versions/URLs are ignored. A locally newer build displays ahead-of-release.
Network/DNS/TLS/rate-limit/malformed-response failures show “Update information
is currently unavailable.” Atlas remains operational offline.
`GET /api/system-settings/updates` and
`POST /api/system-settings/updates/check` require the existing global
`system_settings.manage` boundary and return normalized fields only.

Docker and native installations receive the matching operator upgrade guide
link on the official repository. Development installations use the development
Git workflow. Update checking provides no automatic package installation, shell execution,
Docker socket access, systemctl action, unattended restart or host control through
the application. Routine checks do not create audit noise.
