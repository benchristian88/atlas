# Upgrade Atlas Impact

Use the upgrade helper from the **new, verified release package** for your
existing installation method. Run the commands on the Atlas host. For a first
installation, use the [installation guide](installation.md).

During a supported upgrade, Atlas automatically applies any outstanding
database schema migrations when the new API starts. You do not need to run
individual migrations. A [PostgreSQL major-version upgrade](database-upgrades.md)
is a separate procedure.

## Experimental branch only

Use [ADR 0020](../decisions/0020-postgresql-dispatch.md) for the isolated
upgrade and rollback procedure. Keep the original protected configuration,
including any `REDIS_URL`, and all volumes. An orphaned Redis container may
continue running. Do not select orphan cleanup or volume removal. Leave native
packages and services alone. Any later retirement requires separate operator
review of shared users and rollback needs.

## Before every upgrade

If you run a development build or an enrolled acceptance instance, read the
[exceptions](#older-builds-and-acceptance-instances) before proceeding.

1. In **System Settings → Updates**, note your installed version, build and
   installation method. Read the target release notes, including its supported
   upgrade path. Keep the previous matching package and a protected copy of
   your deployment configuration, keys and any proxy or Compose overrides.
2. [Create and download an encrypted Atlas backup](backup-restore.md#backup-in-the-ui).
   Keep the passphrase separately and confirm the backup is usable. Rehearse
   recovery on a disposable installation with the matching build. Atlas
   backups do not include your deployment configuration or installed
   executable packages.
3. Check PostgreSQL compatibility. The packaged Compose stack uses a
   PostgreSQL 17 data volume. Native requires PostgreSQL 17 or later and
   matching client tools. Follow the [database upgrade guide](database-upgrades.md)
   first if you still run PostgreSQL 16. For 0.9.0, the minimum supported
   starting schema revision is `20261004_0025`.
4. Schedule a maintenance window. Pause discovery schedules and settle or
   cancel active runs before cutover. Keep other traffic and writers out during
   cutover, and use a single matching application stack with the database.
   Keep the current API and database running for upgrade validation.
5. Preserve the existing configuration. Use the packaged helper for an upgrade.
   Avoid rerunning a fresh installer, regenerating keys, overwriting
   `/opt/atlas` by hand, or updating a packaged deployment with `git pull`.
   If an older configuration lacks the data-encryption key, use the
   [legacy key-addition procedure](mfa.md#install-or-upgrade-configuration)
   before validation.

## Download and verify the release

Choose the Docker Compose or native/systemd archive from the official release.
Use the [download and verification commands](releases.md#assets-and-validation)
to check the archive and manifest against `SHA256SUMS`. Extract only after
both checks report `OK`. Use a new directory alongside the old package.
For native/systemd, extract outside `/opt/atlas`.

## Docker Compose upgrade

1. From the **new** package root, run validation with the absolute path to your
   **existing** protected env-file. Substitute your actual path. Keep the
   original Compose project name, normally `atlas`, and any
   `COMPOSE_PROJECT_NAME` override. If you use additional Compose files, add
   `--compose-override /absolute/path/to/override.yml` to both helper commands,
   once per file in the original order.

   ```bash
   python3 infra/install/upgrade.py --method docker_compose \
     --env-file /srv/atlas-current/.env --validate-only
   ```

2. After validation passes, use the same package and env-file. Confirm you have
   downloaded and retained the backup before running:

   ```bash
   python3 infra/install/upgrade.py --method docker_compose \
     --env-file /srv/atlas-current/.env --backup-confirmed
   ```

3. After the helper reports completion, record the new active package directory.
   Use its Compose file and the **same existing env-file** for future commands,
   including any project or override settings in use. Retain the old directory
   if it contains that file.

The helper builds the new images before stopping the old gateway, web, worker
and API. It then starts the matching stack and waits for health. It keeps
existing database, protected state and runtime volumes, credentials,
ingress and cookie settings. It adds any missing runtime settings to the
env-file after the checks pass and preserves file permissions. The gateway uses
the new package's configuration.

## Native/systemd upgrade

1. From the **new** native package root, with the
   [host prerequisites](installation.md#nativesystemd) in place, validate:

   ```bash
   sudo python3 infra/install/upgrade.py --method systemd --validate-only
   ```

2. After validation passes and you have downloaded and retained your backup, run:

   ```bash
   sudo python3 infra/install/upgrade.py --method systemd --backup-confirmed
   systemctl status nginx atlas-api atlas-web atlas-worker
   ```

The helper uses `/etc/atlas/atlas.env`. It retains existing values, keys,
the service account, application state under `/var/lib/atlas`, the runtime
control secret at `/etc/atlas-runtime/control.secret` and the Connector store at
`/var/lib/atlas-connectors`. It adds missing runtime settings as needed. It
stops the writers, updates managed files and dependencies in `/opt/atlas`
using the installed virtual environments, updates service units and checks
health through nginx. It leaves PostgreSQL and any legacy Redis service in place.
It installs distribution nginx if needed and validates the Atlas site without
stopping other sites or replacing their configuration.

Validation checks package identity, protected configuration and host
requirements, including a disposable Python environment probe. It leaves
installed services and files in place. If you set up ingress on an older
deployment, see [native ingress settings and refresh](configuration.md#reverse-proxies-and-native-ingress).

## Post-upgrade verification

Before reopening access or resuming discovery:

1. Open `/api/health` at your usual Atlas address. Expect `{"status":"ok"}`.
   If you use a reverse proxy, check health and login through the normal HTTPS
   address.
2. Sign in with an existing account and verify MFA if enabled. Check the
   expected Customer and Site and representative inventory and Services.
   Guided setup is enabled by default unless you configured an override. Atlas
   keeps your drafts, completed setup and personal dismissals. An initialized
   instance without a first-run invitation opens the normal Dashboard.
3. Check **System Settings → Updates** for the target version, installation
   method and build commit from the release manifest. The package's build
   identity takes precedence over a retained `ATLAS_BUILD_ID`.
4. If you use discovery, check [runtime and Connector health](integration-runtime.md)
   before resuming schedules. Core Atlas can be healthy while the runtime
   needs attention.

## Troubleshooting and recovery

- **Validation or cutover preflight is blocked.** Keep the existing deployment
  and protected configuration. Fix the reported issue and rerun
  `--validate-only` with the original API running. For Docker Guided setup
  mismatches, follow the
  [exact-value check](configuration.md#preserve-the-effective-guided-setup-setting).
  This check runs again after images build, before the old stack stops.
- **The new stack fails to start or verify.** Keep traffic and discovery
  paused. For Compose, use the active package root and retained env-file
  with your existing overrides. The commands below use the example
  configuration path shown earlier. For native, use the service journal.

  ```bash
  docker compose --env-file /srv/atlas-current/.env -f infra/docker/docker-compose.yml ps
  docker compose --env-file /srv/atlas-current/.env -f infra/docker/docker-compose.yml logs --tail=100 api worker gateway
  ```

  ```bash
  systemctl status nginx atlas-api atlas-web atlas-worker
  sudo journalctl -u atlas-api -u atlas-worker -u nginx -n 100 --no-pager
  ```

- **You need to recover the previous release.** Upgrades have no automatic
  code or schema rollback. Use the [encrypted recovery procedure](backup-restore.md)
  with the version matching your backup. Restoring the pre-upgrade backup
  discards writes made after it was taken. Keep configuration and state
  volumes intact. Never run older code against a newer schema, delete
  volumes with `down -v`, or use a fresh installer or setup-code reset to
  recover an initialized deployment.

### Older builds and acceptance instances

If you are upgrading a populated development build or diagnosing a schema
migration refusal, see the [legacy schema migration reference](legacy-schema-migrations.md).
An enrolled local signed-release acceptance instance has an
[exact-build restriction](local-release-acceptance.md#reconciliation-fix-build-transition)
and needs that procedure before any build change. Use the
[source development guide](../development/from-source.md) for checkout-based work.

## Update awareness and offline operation

Global System Settings administrators can use **Check for updates** on the
Updates card. It reads the official GitHub release list and shows an available
version and the guide for your installation method. Stable installations see
stable releases. Beta installations see supported beta and stable releases,
with stable preferred at the same version. A newer local build is shown as
ahead of the published release.

Atlas caches the result when you view the card. **Check for updates** can
refresh it. Atlas has no startup or background update check and sends no
tokens or Atlas user, customer or inventory data. If GitHub is unreachable, the card shows
that update information is unavailable and Atlas continues to work. Update
checks do not install packages or restart services. See
[release distribution and update architecture](../architecture/release-distribution.md)
for the request and authorization contract.
