# Upgrade PostgreSQL from 16 to 17

Use this procedure if your existing Atlas database still runs on PostgreSQL 16.
Atlas applies its own schema migrations during an application upgrade. Moving
the PostgreSQL server and its data directory to a new major version is a
separate maintenance task.

## Migrate an existing PostgreSQL 16 installation

Atlas requires PostgreSQL 17 or later. Docker Compose uses a PostgreSQL 17
data directory. Migrate the database before upgrading Atlas. Use a separate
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
   with traffic restricted, then run the candidate upgrade helper with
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

Once the database preflight passes, return to the [Atlas upgrade procedure](upgrades.md).
If you need to fall back to PostgreSQL 16, keep traffic closed and use the
retained cluster with its matching old Atlas build and configuration. The old
cluster excludes any writes made after the migration. Use the
[encrypted recovery procedure](backup-restore.md) if you need to restore the
pre-upgrade backup.
