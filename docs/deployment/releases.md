# Download and verify an Atlas release

Atlas Impact 0.9.0 beta is available from the
[official v0.9.0 release](https://github.com/benchristian88/atlas/releases/tag/v0.9.0).
Use the end-to-end [installation guide](installation.md) for your first
deployment, or the [upgrade guide](upgrades.md) for an existing instance.
This page also covers verifying a download on a separate computer.

## Assets and validation

### 1. Download the files

Pick the archive for your deployment. Release `v0.9.0` provides
`atlas-docker-compose-0.9.0.tar.gz`, `atlas-systemd-0.9.0.tar.gz`,
`atlas-release-0.9.0.json` and `SHA256SUMS`. Download your chosen
archive, the release manifest and `SHA256SUMS` from the same official HTTPS
release. You only need one archive. Keep the frontend and API together as
shipped in that archive.

For Docker Compose, set `ATLAS_PACKAGE=docker-compose`. For native/systemd,
set `ATLAS_PACKAGE=systemd`. With that variable set, use these commands
in an empty working directory. To download another release, change
`ATLAS_VERSION` to the version shown on its release page.

```bash
ATLAS_VERSION=0.9.0
ATLAS_RELEASE="https://github.com/benchristian88/atlas/releases/download/v${ATLAS_VERSION}"
curl --fail --fail-early --silent --show-error --location --proto '=https' --proto-redir '=https' \
  --remote-name "$ATLAS_RELEASE/atlas-${ATLAS_PACKAGE}-${ATLAS_VERSION}.tar.gz" \
  --remote-name "$ATLAS_RELEASE/atlas-release-${ATLAS_VERSION}.json" \
  --remote-name "$ATLAS_RELEASE/SHA256SUMS"
```

### 2. Select the checksums

Select the two checksum entries by filename. Run this block in the same
shell and directory. Stop if it fails, including when either entry is
missing or duplicated.

```bash
awk -v package="atlas-${ATLAS_PACKAGE}-${ATLAS_VERSION}.tar.gz" \
    -v manifest="atlas-release-${ATLAS_VERSION}.json" '
  $2 == package { package_count++; print; next }
  $2 == manifest { manifest_count++; print }
  END { if (package_count != 1 || manifest_count != 1) exit 1 }
' SHA256SUMS > SHA256SUMS.selected
```

### 3. Verify the archive and manifest

Verify **both** selected entries before extraction. On Linux, run:

```bash
sha256sum -c SHA256SUMS.selected
```

On macOS, run:

```bash
shasum -a 256 -c SHA256SUMS.selected
```

Both files must report `OK`. Stop if either file is missing or differs. Avoid
options that ignore missing files. SHA-256 checks integrity against the
checksum file. Atlas application releases currently ship without signatures
or attestations, so get all three files from the official HTTPS release.

### 4. Extract on the Atlas host

If you downloaded on another computer, copy the archive, manifest and
`SHA256SUMS` to the Atlas host and verify them there before extracting.
From the directory containing the verified files, run:

```bash
umask 022
tar -xzf "atlas-${ATLAS_PACKAGE}-${ATLAS_VERSION}.tar.gz" &&
  cd "atlas-${ATLAS_PACKAGE}-${ATLAS_VERSION}"
```

The package root matches the archive name without `.tar.gz`. Continue with
the [installer](installation.md#3-run-the-installer) or the
[upgrade procedure](upgrades.md) for your deployment.

## Identify your installed release

Open **System Settings → Updates** to find your installed version, release
channel, build and installation method. Connector and runtime versions are
tracked separately. See [how Atlas checks for updates](upgrades.md#update-awareness-and-offline-operation).

## Package identity and contents

`apps/api/app/release.json` is the application version and channel authority.
Build identifiers do not affect version ordering.

Each package includes `PACKAGE.json`, canonical version/channel/build/method
metadata, runtime/build inputs, installers, operator documentation and licence
notices. No runtime Git is needed. The release manifest records the selected
repository, tag/commit, schema compatibility, package sizes and hashes. Minimum
supported database revision is `20261004_0025`; pending migrations still run at
startup. Keep the package identity files intact.

Maintainers still verify the complete release with both archives using the
[release verifier](../development/releasing.md#local-dry-run); selecting operator
checksums does not change its package/manifest identity or contents checks.
The packager and verifier reject unsafe archive paths/links, duplicates, invalid
modes, missing required files, inconsistent identity and credential-like contents.
Caches, development tests, history, environment files, databases and backup
archives are excluded. Included documentation links locally where possible;
references to omitted source documents resolve to the official repository at
the package's recorded commit.

Maintainers use the separate [release development guide](../development/releasing.md)
and [distribution architecture](../architecture/release-distribution.md).

## Integration artifact packaging

Both distributions include the hash-locked Apache-2.0 SDK 1.1.0 wheel and
notices, isolated runtime baseline 1.3.0 and its software inventory, and the
verified Proxmox 0.2.2 package for Test Connection and read-only discovery.
Catalogue sequence 2 is bundled as original provenance evidence. The separate
official channel check and eligible Docker Compose remote installation follow
the [Catalogue operator guide](catalogue2.md). See
[runtime deployment](integration-runtime.md) for matching runtime and source
requirements.

Use the included [operator documentation index](README.md) after extraction.
