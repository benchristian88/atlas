# Legacy Atlas schema migrations

Use this reference when upgrading a populated database from an older development
build that still needs revision 0032 or 0033, or when diagnosing a migration
refusal. Follow the [packaged upgrade procedure](upgrades.md) for the upgrade
itself. Atlas applies outstanding schema migrations at startup.

Manual Alembic work for diagnosis or a reviewed repair requires a live
PostgreSQL 17 or later connection. Offline `--sql` output is disabled so Alembic
can check the server version before making schema changes. Keep the application
build and database schema matched throughout recovery. For a source checkout,
see the [development workflow](../development/from-source.md). An enrolled local
signed-release acceptance instance has a separate
[exact-build restriction](local-release-acceptance.md#reconciliation-fix-build-transition).

## Reconciliation integrity migration 0032

`20261101_0032` adds independent acceptance lineage and the complete scalar uniqueness index.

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
