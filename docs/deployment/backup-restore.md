# Encrypted Atlas backup and restore

Use `.atlasbackup` to move or recover application state across supported Docker
Compose and native/systemd deployments. Deployment-local secrets and configuration
stay on the target; active MFA and Integration credentials are rewrapped to its data key. Create and download
an encrypted backup before a [packaged upgrade](upgrades.md).

## What you protect

An `.atlasbackup` file contains the full PostgreSQL Atlas state and the source
application data-encryption material, inside passphrase-authenticated encryption.
It preserves accounts/password hashes, access assignments, customers/sites,
inventory, Services/Business Functions, relationships, accepted knowledge and
history, settings, documents, audit history, active MFA/recovery verifiers and
encrypted Integration credential revisions. The archive also preserves the
source installation's onboarding identity, shared Site progress, drafts,
catalogue receipts, completion history and personal dismissals. A fresh host
with a restored database uses that database's existing setup state.

It does not contain application binaries/images, source `.env`, database or
Redis credentials, authentication signing key, bind/network/host settings,
certificates or proxy configuration. It is not a VM/container snapshot. Keep the
matching supported Atlas release available separately. A raw PostgreSQL dump is
still insufficient to move encrypted MFA or Integration credentials to a different data key.

Use a long passphrase, at least 12 characters, and keep it safely separate from
the archive. **Atlas cannot recover this backup if the passphrase is lost.**
There is no backdoor or recovery key. Keep downloaded archives in your own
protected storage; Atlas does not provide continuous backups or server retention.

Only restore an archive from a trusted Atlas installation. Native PostgreSQL
dumps contain source-defined SQL; archive integrity is not a source identity
signature. Local/remote restore requires deliberate administrative control.

## Docker installation or upgrade

For legacy configuration missing the data key, use the key-addition helper
from the new verified package before following [packaged upgrades](upgrades.md).
Preserve existing secrets:

```bash
python3 infra/install/configuration.py --add-data-encryption-key --output .env
docker compose --env-file .env -f infra/docker/docker-compose.yml config --quiet
```

The unprivileged API image includes PostgreSQL client 17, matching Compose's
PostgreSQL 17 server. No Docker socket or additional public port is required.
`atlas_state` provides private `/var/lib/atlas` staging/maintenance recovery;
keep it mounted across restarts and alongside `postgres_data` during recovery.
Never delete volumes to try to fix maintenance. The gateway remains the single
ingress and streams restore uploads with a 2 GiB limit. If you use an external
proxy such as NPM, allow the same upload size and streaming/time budget there.
Ordinary API requests retain the smaller gateway limit.

## Backup in the UI

1. Sign in as a **global Master Administrator**.
2. Open **System → System Settings → Backup & Restore → Create backup**.
3. Enter and confirm the backup passphrase, then enter your current password.
4. Choose **Create encrypted backup** and wait for readiness.
5. Download the `.atlasbackup` file and keep its passphrase separately.

Keep the matching Atlas package, deployment configuration and operator-managed
certificates in separate protected storage. Rehearse recovery on a disposable
installation and check sign-in, permissions and representative knowledge after
restoration.

The server allows one download, expiring 15 minutes after readiness. A failed or
interrupted generation can be requested again. Credentials are never part of
the download URL. Browser progress does not reveal internal encryption material.

## Restore over an initialized installation

1. Restore replaces the current Atlas database. Preserve an independent backup
   of the target if you may need its current state; test failure drills on disposable data.
2. Open **System Settings → Backup & Restore → Restore backup** as a global
   Master Administrator.
3. Select an archive (up to 2 GiB), enter its passphrase and your current password.
   If your account has MFA, enter a current authenticator or recovery code.
4. Type **RESTORE** and choose **Replace Atlas data**.
5. Keep the progress page open. Atlas authenticates/preflights before pausing
   normal operations; the upload authorization lasts ten minutes.
6. After success, sign in again using the account/password in the restored state.
   Its existing authenticator and valid recovery codes still work. Wait for a
   new authenticator code after restore; the current time step is retired.

The target keeps its database password/URL, Redis URL, signing/data keys, bind
address/port, host/proxy configuration and installation method. Application
settings stored in PostgreSQL are restored. MFA seeds and Integration credentials
are authenticated and rewrapped in one transaction to the
target data key; no source `.env` or signing key is needed. Source/target old
sessions and challenges are invalidated. Setup remains permanently closed.

Restore finalization repairs legacy Knowledge Completeness data before normal
access resumes. It clears current obligations from inactive requirements and
retired Assets, corrects affected totals and retains gap history. Previously
repaired backups keep their repair marker and history. You can sign in after
restore completes without restarting Atlas.

Incorrect passphrase/corrupt/unsupported backup leaves application data in place;
normal password/factor verification still updates its security bookkeeping.
A failure after replacement attempts automatic rollback. A successful rollback
returns the original data and an explicit failure message. If rollback cannot
be verified, Atlas stays in maintenance and requires the local recovery below.

## Fresh installation restore

1. Install fresh Atlas with its own generated deployment secrets using the
   supported installer. Do not copy the source `.env`.
2. Open `/setup`, enter the one-time setup code shown in the target terminal,
   then choose **Restore existing Atlas backup**.
3. Select the encrypted archive and enter its passphrase. Restore creates no
   new administrator; it restores the accounts in the backup.
4. Wait for completion, then sign in using a restored account and its MFA.
5. Verify the expected knowledge, settings and target access URL. `/setup` is
   closed and its old code/authorizations no longer work.

The one-time setup authorization is mandatory; being uninitialized is not
permission to import data. Archives without a valid usable Master account or
consistent active encrypted MFA do not become a successful installation.

## Compatibility and resource policy

Format v1 uses Argon2id (64 MiB, three iterations, one lane), AES-256-GCM and
authenticated component checksums. Atlas accepts known Alembic ancestors from
`20261004_0025` through the running head and migrates forward. Unknown/newer schemas, future formats
and unsupported/compressed PostgreSQL encodings are rejected. The target must
run PostgreSQL 17 or later with matching local client tools. PostgreSQL 17 is
the reference deployment. A trusted archive created on PostgreSQL 16 by an
earlier Atlas release can be restored to PostgreSQL 17 if the format and Atlas
schema pass the existing checks. A source PostgreSQL major cannot exceed the
target major.

The archive/upload cap is 2 GiB. Staging needs room for upload, authenticated
decryption, dump copying and the local rollback archive; preflight requires at
least three archive sizes plus 64 MiB free, and larger live databases can require
more rollback space. Commands are bounded to 30 minutes each. Larger deployments
need an explicit future policy change, not a hidden force mode. One API runtime
per installation is supported; separate replicas/state directories are not.

## Local management and disaster recovery

UI and CLI use the same crypto/parser/database/rewrap/rollback service. CLI
passphrases are read interactively with `getpass`; there is no passphrase argument
or no-encryption portable mode. Confirm restore/recovery by typing **RESTORE**.
Local operators already hold protected deployment/database access, following the
local operator recovery boundary; CLI restore therefore does not require a web session.
Protect that host access.

Docker local creation (the output path is inside the container's protected state):

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml exec api \
  python -m scripts.backup create --output /var/lib/atlas/operator.atlasbackup
docker compose --env-file .env -f infra/docker/docker-compose.yml cp \
  api:/var/lib/atlas/operator.atlasbackup ./operator.atlasbackup
chmod 600 operator.atlasbackup
```

Remove the local operator archive after copying to your chosen protected storage;
unlike staged UI jobs, an explicitly chosen CLI output is operator-managed.
For import, copy the encrypted file into `/var/lib/atlas` with service-account
ownership and mode 0600. `docker compose cp` may retain host ownership, so check
it deliberately; do not make the state directory world-readable. Then:

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml exec api \
  python -m scripts.backup restore --input /var/lib/atlas/operator.atlasbackup
```

If Atlas is in failed/crashed restore maintenance, retain `atlas_state` and use:

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml exec api \
  python -m scripts.backup recover
```

If the API process cannot start at all, the same protected volumes/environment
can be accessed without starting another API server:

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml run --rm \
  --no-deps api python -m scripts.backup recover
```

The recover command decrypts the retained local rollback archive with the
target's existing data key, restores/validates the original database, clears
stale Redis and releases maintenance only after success. No user backup
passphrase is needed for this **local rollback recovery**. It is not a portable
backup bypass. Do not delete the maintenance marker to force service open.
If the local encrypted rollback is unavailable, keep Atlas closed and use a
trusted user `.atlasbackup` with `python -m scripts.backup recover --input
/var/lib/atlas/operator.atlasbackup` (or native management's `backup recover
--input ...`). This explicitly confirmed local recovery authenticates the backup
and reuses the restore/rewrap service; failure leaves maintenance in place.

## Native/systemd support

Native prerequisites include PostgreSQL server/client 17 or later with matching
`pg_dump`/`pg_restore`, Redis and the existing Python/Node requirements. The API
unit adds `StateDirectory=atlas`, mode 0700, and `/var/lib/atlas`; it retains the
atlas service account, `/etc/atlas/atlas.env`, PrivateTmp, NoNewPrivileges,
ProtectSystem/ProtectHome and restart policy. The worker sees the same marker.

Native nginx keeps API/web private and streams restore uploads up to 2 GiB.
External proxies must permit the same bound; nginx's default 1 MiB limit can
cause HTTP 413. A reserved restore authorization remains until its ten-minute
expiry after a rejected upload. Docker-to-native restore has been confirmed in
real Debian 13 testing; compatibility still requires supported Atlas schemas and
PostgreSQL versions. Keep the target root:atlas 0640 environment file inside its
0750 directory. Importing a backup never rewrites it.

Use [packaged upgrades](upgrades.md) to update native Atlas. Do not manually
replace application files or rerun the fresh installer.

```bash
sudo -u atlas /opt/atlas/venv/bin/python /opt/atlas/infra/install/manage.py \
  backup create --output /var/lib/atlas/operator.atlasbackup
sudo -u atlas /opt/atlas/venv/bin/python /opt/atlas/infra/install/manage.py \
  backup restore --input /var/lib/atlas/operator.atlasbackup
sudo -u atlas /opt/atlas/venv/bin/python /opt/atlas/infra/install/manage.py \
  backup recover
```

If normal startup is unavailable, these commands load the protected target
configuration and use the same backup/restore service. Protect local access and
test recovery on disposable data before relying on it for a real incident.

## Integration credentials after restore

Official catalogue revisions and the instance-global highest-sequence checkpoint
are included in PostgreSQL backups. The [Catalogue refresh service](official-catalogue.md)
holds the existing normal-operation lock throughout retrieval and finalization;
restore drains this operation and cannot replace the database underneath it.
Finalization checks maintenance and lease ownership again. Expired imported
leases recover on a later manual request. Reconstructing a missing/older checkpoint
from retained revisions never establishes fresh current-channel confirmation.

Restoring the **entire database** may restore an older catalogue high-water mark.
Absolute rollback resistance requires a checkpoint outside the restored trust
database. Atlas does not maintain that external checkpoint. Preserve independent
incident and acceptance records and review restored trust history before future remote installation.

The destination retains its data key. The existing rewrap registry handles every
Integration credential field with fresh nonces and unchanged ownership/revision
AAD; any invalid field aborts the restore/rewrap transaction. DataSource and
Integration IDs remain stable. Protected executable store contents and the runtime
control credential are deployment-local, so verify the exact installed package
and runtime health before Test Connection or discovery. Run tokens never persist;
receipts, immutable run provenance and evidence are database history. The separate
`discovery-ingestion.secret` signing file is deployment-local and excluded from the
database archive. Ordinary restart/upgrade preserves it; another installation
provisions its own file. Restore revokes all imported generations and fails active
runs without absence evaluation. Cancel destination discovery runs and wait for
runtime cleanup before restoring; active executable ownership blocks replacement. Credential removal cannot erase historical encrypted
archives already downloaded under your retention policy.
