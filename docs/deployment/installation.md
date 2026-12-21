# Install Atlas Impact

> This branch describes an isolated [experiment](../decisions/0020-postgresql-dispatch.md). For published packages use the matching release documentation, including its Redis prerequisites.

Install Atlas Impact 0.9.0 beta from the [official v0.9.0 release](https://github.com/benchristian88/atlas/releases/tag/v0.9.0).
Choose Docker Compose if you want the package to provide PostgreSQL.
Choose native/systemd if you want to run Atlas as Linux services and manage
those dependencies yourself. See the [release notes](../releases/0.9.0-beta.md)
for compatibility. For an existing installation, use the [upgrade guide](upgrades.md).

Run steps 1–3 in a shell **on the Linux host that will run Atlas**. An SSH
session or LXC console is fine. Use your usual computer's web browser for steps
4–5. Both methods need network access to download the release and build or
install dependencies. The packaged path requires no Git. Use Git for
[development from source](../development/from-source.md).

## 1. Prepare the Atlas host

### Docker Compose

Install Docker Engine, the Compose v2 plugin with support for `up --wait`,
Python 3 and Linux `iproute2`. Make sure Docker is running, starts at boot, and
is accessible to the account running the installer. In an LXC, Docker startup
is your responsibility. Install or confirm that `curl`, `awk`, `sha256sum` and
`tar` are available.

Atlas builds the application images and starts the containers for PostgreSQL 17,
the web gateway, API, web app and worker.

### Native/systemd

Use a Debian or Ubuntu host booted with systemd. Install these prerequisites
before running Atlas:

- Python 3.12 or 3.13 with working `venv` and `ensurepip` for that interpreter
  (typically the matching `python3-venv` package).
- A maintained Node.js LTS release, version 22 or newer, at `/usr/bin/node`,
  with compatible npm. If your distribution ships an older version, use a
  trusted package source. Avoid running an unreviewed remote script as root.
- PostgreSQL 17 or newer, with matching `psql`, `pg_dump` and `pg_restore`.
  Fresh installation uses local PostgreSQL on port 5432. Allow local peer
  administration by the OS user `postgres` and password authentication for Atlas.
- The standard account tools `runuser`, `useradd`, `groupadd` and
  `usermod`.
- `curl`, `awk`, `sha256sum` and `tar`. Install `iproute2` for LAN address
  detection.

Start PostgreSQL before installing and check its status.

```bash
sudo systemctl start postgresql.service
systemctl is-active postgresql.service
```

The service should report `active`. Atlas creates its own database and role, installs
the application dependencies, builds the web app and enables the Atlas
systemd services.

If nginx is absent, run `sudo apt-get update` so the installer can fetch nginx
from the host's configured Debian/Ubuntu repositories. If nginx is already
installed, it needs its distribution systemd service and a passing
`sudo nginx -t`. Configure [HTTPS](reverse-proxy-examples.md) separately if needed.

## 2. Download, verify and extract the release

For Docker Compose, use the Docker Compose package, release manifest and `SHA256SUMS`.
For native/systemd, use the native/systemd package, release manifest and `SHA256SUMS`.
Run **one** of the following in your host shell:

```bash
ATLAS_PACKAGE=docker-compose
```

```bash
ATLAS_PACKAGE=systemd
```

Then download the three files into a new directory under your home directory.
Stop if any command fails. If retrying, use a new empty directory.

```bash
ATLAS_VERSION=0.9.0
ATLAS_RELEASE="https://github.com/benchristian88/atlas/releases/download/v${ATLAS_VERSION}"
ATLAS_ARCHIVE="atlas-${ATLAS_PACKAGE}-${ATLAS_VERSION}.tar.gz"
ATLAS_MANIFEST="atlas-release-${ATLAS_VERSION}.json"

mkdir "$HOME/atlas-install-${ATLAS_VERSION}" &&
  cd "$HOME/atlas-install-${ATLAS_VERSION}" &&
  curl --fail --fail-early --silent --show-error --location --proto '=https' --proto-redir '=https' \
    --remote-name "$ATLAS_RELEASE/$ATLAS_ARCHIVE" \
    --remote-name "$ATLAS_RELEASE/$ATLAS_MANIFEST" \
    --remote-name "$ATLAS_RELEASE/SHA256SUMS"
```

Select the two checksums you need, then verify both downloads. The selection
fails if either filename is missing or appears more than once.

```bash
awk -v package="$ATLAS_ARCHIVE" -v manifest="$ATLAS_MANIFEST" '
  $2 == package { package_count++; print; next }
  $2 == manifest { manifest_count++; print }
  END { if (package_count != 1 || manifest_count != 1) exit 1 }
' SHA256SUMS > SHA256SUMS.selected &&
  sha256sum -c SHA256SUMS.selected
```

Both the archive and the manifest must report `OK`. If either check fails,
stop and download fresh copies from the same official release. After both pass:

```bash
umask 022
tar -xzf "$ATLAS_ARCHIVE" && cd "${ATLAS_ARCHIVE%.tar.gz}"
```

## 3. Run the installer

From the extracted package directory, run the command for your method.

**Docker Compose**

```bash
python3 infra/install/compose.py
```

Keep this directory. It contains the Compose file and the generated `.env`
with your database password and application keys. The fresh installer refuses
an existing configuration file (even if empty or a symlink) or a PostgreSQL
volume already used by the selected project. Keep existing volumes and use
the [upgrade procedure](upgrades.md) for an existing installation.

**Native/systemd**

```bash
sudo python3 infra/install/native.py
```

The installer checks host requirements before creating Atlas files, accounts
or database state. It installs Atlas to `/opt/atlas`, uses an unprivileged
`atlas` account for the application and stores generated secrets in
`/etc/atlas/atlas.env`. It refuses to overwrite an existing installation or an
existing Atlas database or role.

Both installers start the local [integration runtime](integration-runtime.md)
by default. Add `--manual-only` to the installer command if you want to use
Atlas without that runtime. Native manual-only installations can use a later
supported Python interpreter.

After the health checks pass, look for output like this:

```text
Atlas is ready.

Open Atlas in your browser:

    http://192.168.1.50:3000

Enter this one-time setup code:

    <your one-time setup code>
```

Native also prints `Atlas installed successfully.` Use your actual address
and keep the setup code private. The installer leaves browser setup to you.

If the installer reports `127.0.0.1` or **local-only**, the address works only
from the host. For LAN access, use the
[bind address instructions](configuration.md#choose-the-lan-address-and-port).
Use the printed address and port for the browser and API. The private API
port 8000 should stay private. Keep initial HTTP setup on a trusted network,
or [configure a trusted HTTPS proxy](reverse-proxy-examples.md).

## 4. First-run browser experience

1. Open the address printed by the installer. If needed, add `/setup` to it.
2. Enter the terminal's one-time setup code and choose **Continue**. After
   five failed attempts, wait 15 minutes before trying again. If your setup
   authorization expires after 10 minutes, enter the code again.
3. Choose **Set up a new Atlas**. Enter your name, email and a password of at
   least 12 characters, then choose **Create administrator**. This creates
   the global Master Administrator and, when absent, a first Customer and Site.
   If you are moving an existing installation, choose **Restore existing Atlas
   backup** and follow the [fresh restore steps](backup-restore.md#fresh-installation-restore).
   After restore, use your existing account.
4. Sign in. On the Dashboard, choose **Start guided setup** to build your
   first Site or **Set up manually** to go straight to the Dashboard. Guided
   setup offers **Homelab** and **Blank** starting points and can be opened
   later by a Site manager.

## 5. Check the installation

Open `/api/health` at the same browser address. Expect `{"status":"ok"}`.
Confirm you can sign in and see the Dashboard. In **System Settings → Updates**,
confirm the Atlas version is 0.9.0 and the installation method matches your
package. If using discovery, check the Runtime page before configuring a
Connector. When ready, [set up your first Site](../user/guided-setup.md) and
[create an encrypted backup](backup-restore.md#backup-in-the-ui).

## Troubleshoot first run

**Docker installation stopped after creating `.env`.** From the installed package
directory, keep that file and resume with the same project. If you chose
a custom env-file path, use it in place of `.env`:

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml up -d --build --wait
```

If you installed with `--manual-only`, append `gateway api web worker postgres`
to this command to start only the core stack.

**Native installation stopped.** Check the services and API log. Keep the
configuration, database and state for recovery. The installer will not
overwrite or remove a partial installation.

```bash
systemctl status nginx atlas-api atlas-web atlas-worker
sudo journalctl -u atlas-api -n 100 --no-pager
```

**Lost the setup code.** Once services are healthy, run the command for your
method on the Atlas host. It prints a replacement once and invalidates any
previous code and setup authorization. It only works before initialization.
Use [account recovery](mfa.md) for an existing account.

For Docker Compose, run from the active package directory using the existing
env-file path and any overrides in use:

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml exec api \
  python -m scripts.setup_code reset
```

For native/systemd:

```bash
sudo -u atlas /opt/atlas/venv/bin/python \
  /opt/atlas/infra/install/manage.py setup-code reset
```

See [advanced deployment configuration](configuration.md) for bind addresses,
proxy settings, Guided setup settings and stopping or removing an installation.
