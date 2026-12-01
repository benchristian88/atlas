# Advanced deployment configuration

Start with [installation](installation.md) or [upgrades](upgrades.md) for the
standard procedures. Use this reference to change deployment settings, diagnose
configuration checks or decommission an instance.

## Choose the LAN address and port

Both installers use port 3000 and try to choose a suitable IPv4 address from
the Linux default routes. They select the unique lowest-metric interface and
check the kernel-selected source address without sending packets or using DNS.
They ignore IPv6 routes. Ambiguous routes, missing `ip`, inspection failures,
loopback, link-local and other unusable addresses fall back to `127.0.0.1`.
Automatic selection never uses a wildcard.

For a fresh Compose install, provide an IPv4 address assigned to the host and
the port you want. Replace the example address with your own.

```bash
ATLAS_BIND_ADDRESS=192.0.2.10 ATLAS_PORT=4300 python3 infra/install/compose.py
```

Docker also accepts an explicit `0.0.0.0`, which listens on all interfaces.
Use the host's actual LAN address in the browser. A separate fresh installation
requires a different `COMPOSE_PROJECT_NAME` and an available listener. The
Compose installer accepts `--env-file` to create a protected configuration file
at a different path. Use the original project, configuration path and any
overrides for subsequent commands.

For native/systemd, pass the variables through the privileged invocation.

```bash
sudo ATLAS_BIND_ADDRESS=192.0.2.10 ATLAS_PORT=4300 python3 infra/install/native.py
```

For an already installed instance, edit `ATLAS_BIND_ADDRESS` and `ATLAS_PORT`
in the existing protected env-file. On Compose, apply the change from the
active package directory. Substitute your retained env-file path and include
any existing project or override settings.

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml up -d --wait gateway
```

On native/systemd, [refresh the nginx configuration](#reverse-proxies-and-native-ingress)
after editing `/etc/atlas/atlas.env`.

Native requires an assigned, usable address and rejects wildcards and the
private web/API ports 3001 and 8000. A fresh installation also checks the
loopback runtime port 8091. The supported Debian/Ubuntu host check is based on
distribution identity and capabilities. Debian 13 with Python 3.13, Node 22,
PostgreSQL 17 and Redis has been tested, including a Docker-created backup
restored into native Atlas and a packaged native upgrade.

## Protected configuration and services

Compose creates its env-file with mode `0600`. Native writes
`/etc/atlas/atlas.env` as root, group atlas, with mode `0640` in a `0750`
directory. The group access allows local management under the unprivileged
`atlas` service account. Both generate an independent 256-bit database password,
384-bit session signing key and 256-bit MFA data-encryption key. Keep the
files and permissions intact. Secrets are never printed, and native database
provisioning passes its credential through stdin.

Only the nginx gateway is exposed to the browser. It preserves the `/api`
prefix and serves the web app at the same origin. In Compose the application
services, PostgreSQL, Redis and runtime have no published ports. Persistent
services use `unless-stopped`. Enable Docker at boot on the host or in your
LXC. Intentionally stopped containers stay stopped until you start them again.
The API retries database readiness with a bounded delay and applies schema
migrations and managed definitions before serving.

On native, API and web listen on loopback ports 8000 and 3001. The installed
Atlas units use an unprivileged account, `WantedBy=multi-user.target`,
`Restart=on-failure`, a 15-second retry delay and start-rate limits. The worker
environment excludes user/session authentication secrets. Only the web cache
is writable by the hardened web service. PostgreSQL keeps durable discovery
dispatch state, and Redis provides disposable hints. See
[local runtime operations](integration-runtime.md) for isolation and its durable,
independently generated runtime control secret.

For setup-code security, see [secure first-run setup](../architecture/deployment-and-upgrades.md).
Setup codes have five groups of four characters and 100 bits of entropy.
Atlas stores only Argon2 verification material and keeps raw codes out of browser
storage, URLs, audit details, startup logs and API responses. Verification
issues a separate 10-minute HttpOnly/SameSite=Lax cookie under the deployment's
Secure policy. Administrator creation, context, audit and initialization commit
together under a singleton lock. Success clears the verifier and invalidates
setup authorization. An instance with existing users remains initialized,
even if accounts are later deleted.

## Configuration classification

| Category | Configuration |
| --- | --- |
| Required generated production secrets | `POSTGRES_PASSWORD`, `AUTH_SECRET_KEY`, `ATLAS_DATA_ENCRYPTION_KEY` |
| Deployment/browser policy | Both installers generate `AUTH_COOKIE_SECURE=auto` (HTTP non-Secure, trusted HTTPS Secure); explicit `true`/`false` overrides preserved on upgrade; optional exact `CORS_ORIGINS` for deliberate split origins only |
| Bundled ingress | `ATLAS_BIND_ADDRESS` (IPv4), `ATLAS_PORT` (1–65535, default 3000; native reserves 3001/8000), `ATLAS_TRUSTED_PROXIES` (empty by default; explicit external proxy IP/CIDR list) |
| Artifact/install identity | `ATLAS_INSTALL_METHOD`, `ATLAS_BUILD_ID`; canonical version/channel in `apps/api/app/release.json` |
| Standard internal defaults | DB/user `atlas`; Compose DB host `postgres`, Redis `redis://redis:6379/0`, browser API `/api` |
| Optional API feature override | `ATLAS_ONBOARDING_PREVIEW`; omitted or case-insensitive `true` enables Guided setup. Any other value received by the API, including empty and whitespace-padded values, disables it. |
| Advanced bootstrap overrides | `DATABASE_URL`, `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `REDIS_URL`, `NEXT_PUBLIC_API_URL` as appropriate; custom URLs remain external |
| Atlas System Settings | `auth.session_minutes`, labelled Session lifetime, integer 1–10080, default 480 |
| Development only | `NEXT_ALLOWED_DEV_ORIGINS`, `.env.example` credentials and HTTP cookie setting |
| Retired | `AUTH_SESSION_MINUTES`, `ATLAS_BOOTSTRAP_ADMIN_EMAIL/PASSWORD/NAME`, deprecated `ATLAS_ADMIN_*` |

Compose derives the database connection safely using SQLAlchemy URL encoding;
operators need not construct a URL. The supported native Redis service is local;
the worker uses Redis dispatch hints and scans durable PostgreSQL intent when
Redis is unavailable.
The web service receives browser-public configuration only. Signing secrets stay
outside PostgreSQL and are not a future TOTP/data-encryption key.

Development credentials and direct-port overrides belong in the
[source development guide](../development/from-source.md). Keep them out of
packaged deployments.

## Reverse proxies and native ingress

Use one upstream pointing to Atlas's nginx gateway for both the UI and API.
Set `ATLAS_TRUSTED_PROXIES` to the actual proxy source IP or a narrow CIDR.
Separate multiple entries with commas and omit spaces. The proxy must replace
incoming protocol and client forwarding headers with its own verified values.
Keep `CORS_ORIGINS=` for same-origin access. See [routing and proxy trust](single-origin.md)
and [reverse-proxy examples](reverse-proxy-examples.md) for configuration and tests.

Native nginx manages only `/etc/nginx/conf.d/atlas.conf` and the ordering
drop-in `/etc/systemd/system/nginx.service.d/atlas.conf`. Managed paths must
be root-owned and reject symlinks and unrelated files. The helper tests nginx configuration before
activation and restores previous managed files if the candidate is invalid.
nginx is enabled at boot and ordered after API/web. Restore uploads stream up
to 2 GiB. Ordinary requests allow 20 MiB.

After editing native ingress settings in the protected env-file, refresh the
Atlas site. Restart the API separately if you changed its cookie policy.

```bash
sudo python3 /opt/atlas/infra/install/native_ingress.py
```

Older native configurations without ingress settings use address detection and
port 3000. Set `ATLAS_BIND_ADDRESS` and `ATLAS_PORT` to pin the listener. An
older web upstream on loopback 3000 must move to the single nginx endpoint.
Keep loopback 3001 free for the private web service. An existing
`AUTH_COOKIE_SECURE=true` still requires HTTPS. Set it to `auto` deliberately
if you need direct LAN HTTP. It still uses Secure cookies for HTTPS from a
trusted HTTPS proxy. After editing ingress, check `/api/health`, HTTP setup
or login as applicable, HTTPS cookie behavior, and login/MFA. Verify restore
upload handling with a multi-MiB archive on a disposable instance.

## Preserve the effective Guided setup setting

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
setting from the retained env-file. If the setting was injected through an
override, preserve the exact value in the env-file and resolve any conflicting
override before validating.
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
   running. Once validation passes and you have the encrypted backup, run the
   [Compose upgrade command](upgrades.md#docker-compose-upgrade).
   After the upgrade, change the setting through the retained env-file and
   recreate the API service.

After replacement and startup, the helper verifies the running API setting
against the candidate accepted at preflight. If this verification fails,
services may already be running from the new package. Keep traffic closed
and follow the [upgrade recovery procedure](upgrades.md#troubleshooting-and-recovery).

## Guided setup

Guided setup is enabled by default. To disable it in Docker, add
`ATLAS_ONBOARDING_PREVIEW=false` to the installation's retained Compose
environment file and recreate the API service using that file. On native
systemd, add the same value to `/etc/atlas/atlas.env` and run
`sudo systemctl restart atlas-api`. For direct execution, update the API
process environment and restart it. Remove the override or set it to `true`
to re-enable access to existing progress, drafts, completion and dismissals.

For the full sequence from Environment through Showcase, see
[Set up your first Site](../user/guided-setup.md). For authorized administrators,
[Connector setup](connectors.md) covers activation and mapping before discovery.

## Official artifact verifier dependency

The API image and native installation/upgrade helper prepare the pinned GitHub
attestation verifier at build/install time. No host GitHub CLI, login or startup
download is needed. [Verifier deployment and rotation](attestation-verification.md)
describes fixed paths, platform hashes, offline build inputs and fail-closed
behavior. The execution runtime and discovery worker do not need the binary.
Remote package eligibility is governed separately by the
[official Catalogue policy](catalogue2.md).

## Stop or remove an installation

For Docker, run from the active package root with the existing protected env-file:

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml down
```

This stops/removes containers while retaining named volumes. After an upgrade,
use the recorded existing env-file path. Retain `postgres_data`, `atlas_state`
and protected configuration for recovery. `down -v` destroys those volumes;
use it only for deliberate data destruction after an independently verified backup.

Native has no automated uninstall helper. Stop and disable the Atlas units when
decommissioning, then deliberately review the Atlas-owned code, configuration,
state, database/role, units and nginx files. Do not remove shared PostgreSQL,
Redis or nginx or unrelated nginx sites as part of Atlas removal. Retain the
encrypted backup and deployment configuration until recovery is no longer needed.
