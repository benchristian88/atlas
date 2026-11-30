# Phase C.1 runtime dependency hardening

Reviewed on 30 November 2026 (Pacific/Auckland) on
`feature/dependency-security-hardening` for the Atlas 0.9.0 public beta.
The distribution rehearsal uses the existing `0.1.0` beta package identity.
The [Phase C validation record](phase-c-dependency-security-hardening.md)
retains the evidence for the API, worker, frontend, backup, and OS hardening.

## Approved runtime baseline

| Item | Phase C | Phase C.1 |
| --- | --- | --- |
| `atlas-ansible-i4a-v1` baseline | 1.2.0 | 1.3.0 |
| Ansible Core | 2.19.7 | 2.21.6 |
| certifi | 2026.7.22 | 2026.11.20 |

Ansible Core 2.21.6 was the latest stable non-yanked 2.21 patch on PyPI at
review, with Python 3.12 controller support. The revised 27-pin runtime lock
installed with `--no-deps` on CPython 3.12.16 and `pip check` passed. PyPI and
OSV audits using `pip-audit --no-deps` both reported zero known findings for those
pins. The prior Ansible Galaxy advisory CVE-2026-11332 and certifi advisory
GHSA-6q48-6c7w-9gw2 fall below the selected patched versions. [Ansible release](https://pypi.org/project/ansible-core/2.21.6/), [Ansible lifecycle](https://docs.ansible.com/projects/ansible/latest/reference_appendices/release_and_maintenance.html), [Ansible advisory](https://github.com/advisories/GHSA-w8p5-mx5w-cpqj), [certifi release](https://pypi.org/project/certifi/2026.11.20/), [certifi advisory](https://github.com/advisories/GHSA-6q48-6c7w-9gw2)

The runtime executable remains `0.3.1` with `integration-runtime-v1`, AIP 1.0,
Ansible Runner 2.4.3, SDK 1.1.0 and the digest-locked `community.proxmox` 2.0.0
collection. SHA-256 of `baseline.json` is
`dd5d6758036d330642ac8a37ba2d6f9aa4e7bc3d9ad13837c6412ae7ee5d86fa`.
SHA-256 of `requirements.lock` is
`c63476487a08215e5680cf51c67d4de66f09836ef4c03ada1cb1a37fc21812d8`.
The [CycloneDX runtime SBOM](../../../apps/runtime/ansible/sbom.cdx.json) records
baseline 1.3.0, the exact new reference wheel hashes and upstream notices.
The signed Proxmox 0.2.2 package and its Manifest range `>=1.2.0,<2.0.0`,
signatures, Catalogue sequence 2, trust policy and staging controls are the
same published identities as Phase C. Atlas requires exact identity and dependency
digest agreement between the API approval and running runtime. [Offline evidence](../../deployment/official-catalogue.md#offline-connector-baseline)

The Ansible 2.20 and 2.21 guides were reviewed against the shipped playbooks
and custom modules. They run on localhost with `gather_facts: false` and
`no_log: true`, use fixed workers with an explicit interpreter and collection
path, and exchange structured results through private files. They use
`exit_json` and explicitly handle safe failures and do not rely on implicit
failure from a nonzero module `rc`. There is no runtime Galaxy dependency
installation or use of the changed SSH connection behavior, deprecated
OS facts or password hashing filters. [2.20 porting guide](https://docs.ansible.com/projects/ansible-core/2.20/porting_guides/porting_guide_core_2.20.html), [2.21 porting guide](https://docs.ansible.com/projects/ansible-core/2.21/porting_guides/porting_guide_core_2.21.html)

## Distribution security review

The [OS advisory dispositions](phase-c1-os-high-disposition.tsv) account for
all 294 high-severity rows in the [original image audit](phase-c-image-advisories.tsv).
The original Linux arm64 sample covers the seven packaged Compose roles.
The rows reduce to 26 distinct CVEs and 34 distribution-branch/advisory pairs.
A row is a match for an advisory, binary package and image. The same source
package can appear as multiple binary packages in several images. The tracker
status applies to the distribution source package. Each disposition also
records the applicable binary or deployment path. The original ratings and raw
results are retained.

Debian Trixie lists the implicated current stable sources as vulnerable.
Debian considers most of the local-tool or optional library paths minor and
tracks planned point-release or postponed fixes separately. The Alpine 3.24
OpenSSL package `3.5.9-r1` has no listed branch fix for the five OpenSSL CVEs
in its candidate rows. Alpine 3.22 `3.5.9-r2` includes the backports for
CVE-2026-107493 and CVE-2026-124709, so those two do not appear in the three
remaining Redis advisory pairs. Missing Alpine entries were checked against
OpenSSL upstream applicability. OpenSSL scheduled releases with the outstanding
fixes for 1 December 2026. Check rebuilt stable images when those releases are
available through their distributions. [Alpine 3.24 secdb](https://secdb.alpinelinux.org/v3.24/main.json), [Alpine 3.22 secdb](https://secdb.alpinelinux.org/v3.22/main.json), [OpenSSL 10 November](https://openssl-library.org/news/secadv/20261110.txt), [OpenSSL 17 November](https://openssl-library.org/news/secadv/20261117.txt), [OpenSSL 24 November](https://openssl-library.org/news/secadv/20261124.txt)

CVE-2026-107161 is a source-linked match against the Debian Cyrus SASL core
and its database module. The affected Debian DIGEST-MD5 plugin is absent.
This disposition covers the Debian packages. The OS package scan did not
assess the SASL library bundled in the Psycopg wheel. CVE-2026-102010 affects
a header template. No affected use was identified, and the evidence does not
rule out template instantiation in prebuilt extensions. Several other groups
apply only to CLI tools, configured privileged
mounts, optional GSSAPI, SQLite features or OpenSSL APIs outside the packaged
service paths. The TSV records these conditions individually and keeps the
fix status visible. Optional host software and externally managed ingress
or database configuration require their own security assessment.

Package-manager inventories from the rebuilt images matched all 433 installed
package/role/version rows in the Phase C Compose inventory. This supports reuse
of the original OS scan. Debian's signed Trixie package indexes and Alpine's signed
branch indexes offered no newer candidate for the outstanding advisory fixes.
The dispositions cover 274 rows whose affected path is outside the shipped
service configuration, nine template-related rows with no affected use
identified, two rows whose affected Debian binary is absent, and nine rows
covered by the deployment-specific CVE-2026-95619 disposition below. The two
confirmed Alpine backports already removed their Redis matches before the
294-row count.

### CVE-2026-95619 applicability

**Not affected in the inspected Atlas deployments. The CVE-specific release
hold is cleared.** Debian's Trixie tracker still lists source package `gcc-14`
`14.2.0-19` as vulnerable and records a minor issue with no DSA. The original
Grype report remains intact with nine High matches. Six are source-linked
`gcc-14-base` and `libgcc-s1` rows. The remaining three are `libstdc++6` in the
arm64 API, worker and runtime images. [Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-95619), [original findings](phase-c-image-advisories.tsv), [Atlas dispositions](phase-c1-os-high-disposition.tsv)

GCC PR113258 (`f50f2efae9fb0965d8ccdb62cfdb698336d5a933`) moved
`posix_memalign` ahead of C11 `aligned_alloc` in `new_opa.cc`. The GCC 14 CVE
remediation identifies the vulnerable size rounding in the C11 path and
arithmetic in other platform fallbacks. The POSIX branch passes the allocation
size directly to `posix_memalign`. It preserves nonzero sizes and handles a
zero-size request by using one byte. [PR113258](https://gcc.gnu.org/pipermail/libstdc%2B%2B-cvs/2024q1/040844.html), [GCC 14 remediation](https://github.com/gcc-mirror/gcc/commit/200183d4ab5d57575f3dfebc6af3baf649910b9e)

Debian's Trixie `InRelease` authenticated against the Debian archive keyring
using `sqv`. SHA-256 checks linked the verified release to `Sources.xz` and the
amd64 and arm64 `Packages.xz` indexes, then to the exact `gcc-14` source files,
`libstdc++6` binaries and matching `libstdc++-14-dev` packages. The source's
`new_opa.cc` has the POSIX-first branch and Debian's distributed patches do not
replace it. Both generated `bits/c++config.h` files define
`_GLIBCXX_HAVE_POSIX_MEMALIGN=1` and `_GLIBCXX_HAVE_ALIGNED_ALLOC=1`. The POSIX
branch takes precedence. [Debian GCC source](https://sources.debian.org/src/gcc-14/14.2.0-19/), [Debian binaries](https://packages.debian.org/trixie/libstdc%2B%2B6), [Debian build configuration headers](https://packages.debian.org/trixie/libstdc%2B%2B-14-dev)

| Installed ELF and targets | Build ID | SHA-256 |
| --- | --- | --- |
| `/usr/lib/aarch64-linux-gnu/libstdc++.so.6.0.33`, qualified arm64 API, worker and runtime and qualified native Debian 13 arm64 host | `42f7f063581c06d0944bac51464a918ebb9a54d8` | `fff1f0050a33ddf29c44634c7639ac16e2573a61e3daab4fcc4c007b432ccf19` |
| `/usr/lib/x86_64-linux-gnu/libstdc++.so.6.0.33`, rebuilt amd64 API, worker and runtime | `133b71e0013695cc7832680a74edb51008c4fc4c` | `972bb2a18b71140dab0240f8a1f68ab3fb1d56bcd4c4f824a91b70888faf5a00` |

The installed binaries were copied out of each image and the native host and
matched the corresponding Debian package bytes. The arm64 fresh images also
matched the qualified upgraded images' allocator hashes. The amd64 build used
the Phase C.1 Compose archive with QEMU in the disposable VM. The temporary
recipes resolved the pinned Python OCI index to its exact amd64 child digest
`sha256:4a68d3169325c47e1bafbb86425220f03fbdff6f079a419e8d39407183288217`
to coexist with the arm64 base in the local image store. The parent and child
manifest bytes were verified by digest. The inspected local image IDs are
listed below as SHA-256 values.

| Role | Qualified arm64 upgrade image | amd64 rebuild |
| --- | --- | --- |
| API | `adfd59c8061aeaa63b3e1966b2e9d26593950538ce11d982b9c731659e4b5597` | `734b8f51f2d8447dcb5e65928a54a2eccb9741631bf9f16f9431c4033ccdbc00` |
| Worker | `8f745dd6ab348bf6687b08fd3f57d397dfe6053a1cb85b0a273c680b4cdac642` | `9a1aa55ae28875c0f96db54de49f88e94f3bcf83fddc99fd420f7283fc675c62` |
| Runtime | `c32684c5bcb2c783c4836f4bc66837cfaebc2eb84166448ced43a0b88c9afba7` | `a53201989824f62587d34ff6497aaa2ccc7f768f6d2641c67d8fe7da7436d98f` |

`objdump` disassembly followed the scalar and array aligned allocation entry
points and their `nothrow` variants. The scalar entry `_ZnwmSt11align_val_t`
passes the requested nonzero size as the third argument (`x2` on arm64, `rdx`
on amd64) to `posix_memalign@plt` at instruction `0xaa218` and `0xb3c81`
respectively. The array and `nothrow` entry points delegate to the same scalar
implementation, which calls the C++ new-handler or throws on allocation failure.
The separate alignment validation and minimum alignment adjustment operate on
the alignment operand.

The ELF inventory inspected 4,953 binaries across the six image filesystems and
123 in the native application, Python environments, Node and PostgreSQL
executable directories. It checked C++ runtime filenames and SONAMEs, `DT_NEEDED`, loader
search paths, runtime ABI markers, and definitions of the four aligned allocation
symbols in the available symbol tables. The only aligned allocation definitions
and C++ runtime SONAME were in the Debian `libstdc++.so.6`. The C++ extensions in the
Python environments and Pillow's vendored `libavif` resolve through that
runtime where they declare a C++ runtime dependency. Native Node, Sharp and
`libvips-cpp` were also checked with `ldd` and resolve to the inspected host
library. `libvips-cpp` imports the aligned array entry point. The pinned `gh`
verifier supplied no aligned C++ allocator. The inspected deployment processes
and image settings had no loader override, and `/etc/ld.so.preload` was absent
in the inspected deployments. This verdict covers the exact tested images and
qualified Debian host configuration. Custom builds or allocator interposition
require separate evidence.

## Packaged qualification

| Deployment | Install or upgrade | Runtime and signed Connector |
| --- | --- | --- |
| Docker Compose, Python 3.12.16 | Fresh project with new volumes and generated configuration | Healthy 1.3.0. Explicit 0.2.2 activation, Test Connection and completed discovery. |
| Docker Compose, Python 3.12.16 | 1.2.0 upgrade passed preflight and encrypted backup. PostgreSQL marker and protected configuration retained. | Healthy 1.3.0. Explicit 0.2.2 activation, Test Connection and completed discovery. |
| Native systemd on Debian 13 arm64, Python 3.13.5 | Fresh database, configuration, service and store paths after archiving the upgraded test installation | All four services active. Healthy 1.3.0. Explicit 0.2.2 activation, Test Connection and completed discovery. |
| Native systemd on Debian 13 arm64, Python 3.13.5 | 1.2.0 upgrade passed preflight and encrypted backup. PostgreSQL marker, protected configuration and runtime control credential retained. | All four services active. Healthy 1.3.0. Explicit 0.2.2 activation, Test Connection and completed discovery. |

Both installers used the pinned offline Sigstore verifier. The Atlas test
instances were configured through the normal API with a scoped test Integration
and the existing Proxmox Cluster taxonomy mapping. Each row used the unchanged
signed package with a private HTTPS fixture. Test Connection made nine bounded
source requests and discovery made 40. Each run traversed Atlas API, Redis/worker,
private runtime, the actual Ansible subprocess and authenticated AIP ingestion,
then committed 18 observations and a complete inventory snapshot in PostgreSQL.
Separate CPython 3.12.16 execution from the verified store also returned one
validated AIP batch. The package was tested against a simulated source. Live
operator acceptance against an actual Proxmox server remains outstanding.

The probe refused a self-signed certificate in default verify mode and refused
an incorrect explicit fingerprint before the endpoint received either token
field. The correct fingerprint allowed the bounded requests. The focused
transport suite loaded the exact signed module bytes and passed 37 checks for
single-resolution DNS peer pinning, disallowed peers, TLS hostname and trust,
credential redaction, method/path bounds, timeouts and response size limits.
Docker used a non-root runtime, read-only root and store/control mounts, two
dedicated networks, no published port, no capabilities and no new privileges.
The private endpoint denied requests without the control secret, and Docker job
workspaces were empty after the runs. Systemd used a dedicated account, loopback
binding, a private temporary directory and a restricted filesystem. The native
runtime could neither read the API's protected environment file nor write to
the connector store. Neither deployment supplied database or Atlas user/auth
credentials to its runtime process.

## Focused validation

- `pytest` on runtime packaging, runtime/catalogue API, signed bootstrap, I3
  runtime, I4A runtime and documentation passed 158 tests on Python 3.12. The
  exact-runtime environment was enabled for the installed-version and collection
  test. The prior 1.2.0 health document is rejected by the 1.3.0 API. The unchanged
  signed Manifest accepts the revised baseline and the Atlas 0.9.0 target.
- A Linux run against a disposable PostgreSQL 17.12 database at Alembic head
  `20261125_0035` passed 11 selected I3/I4B/I4C real Ansible and callback tests,
  including bounded discovery and actual child termination with workspace cleanup.
- The runtime lock audits against PyPI and OSV passed, and `pip check` passed in
  the Python 3.12 host, Docker runtime and packaged native runtime.
- `infra/release/release.py build --dry-run --worktree`, `verify` and
  `shasum -a 256 -c SHA256SUMS` passed for both packages. The final rebuild
  changed package metadata, documentation and SBOM/notice content relative to
  the rehearsed archives. Its executable payloads, runtime locks and baseline
  files match the rehearsed archives by SHA-256.
- `git diff --check` passed. The index is empty. The signed package, original
  Manifest and Catalogue bytes, SDK and collection artifacts, trust inputs and
  release version were checked against HEAD.

Some initial runs needed environment fixes. The tool sandbox blocked local socket
binds until the focused tests were run with loopback available. The test host's
PostgreSQL shared-memory limit also prevented a local test cluster, so the database
regressions ran on the migrated Linux fixture. The fixture's first native
activation hit the normal missing `cluster` taxonomy mapping and passed after
mapping it to the existing `proxmox_cluster` type. Native fresh-install preflight
refused to overwrite retained systemd units and passed after they were archived.
The VM cleared its temporary directory at reboot. The Docker upgrade rehearsal
recovered a protected Compose configuration using the retained container's
configuration, then verified the same file and database marker across upgrade.

Phase C.1 required no database migration and changed no API routes, UI or
authorization code. The exact baseline acceptance check is exercised by the
test update. The [feature ledger](../../product/feature-ledger.md) records
packaged qualification and the remaining live-source acceptance.

## Phase C.1 files

- `apps/runtime/ansible/requirements.lock`, `baseline.json` and `sbom.cdx.json`
  pin the approved versions, identify the runtime, and record wheel hashes.
- `apps/runtime/ansible/notices/ansible-core/BSD-3-Clause.txt` and
  `simplified_bsd.txt` carry the new wheel notices. `THIRD-PARTY-NOTICES.md`
  identifies the current versions and documents the notice inventory.
- `apps/api/tests/test_runtime_packaging.py` checks the SBOM and baseline match.
  `apps/api/tests/test_integration_catalogue_api.py` checks rejection of the old
  runtime by the revised API.
- `apps/runtime/ansible/README.md`,
  `docs/deployment/integration-runtime.md`, `docs/deployment/official-catalogue.md`
  and `docs/architecture/integrations/i4a-runtime-baseline.md` describe the
  current compatibility contract and preserve the historical baseline review.
- `docs/product/feature-ledger.md` records qualification scope. This report,
  `phase-c1-os-high-disposition.tsv` and the link from the Phase C validation
  record preserve the new audit evidence.

## PostgreSQL acceptance follow-up

Compose upgrades match the candidate volume and `PGDATA` against the running
PostgreSQL service before cutover. Fresh installs check the selected volume
before generating configuration. Alembic requires a live PostgreSQL connection
and refuses offline `--sql` before emitting DDL. The current deployment and
CI workflows use connected migrations. Earlier offline SQL checks are historical.

The verified Compose archive passed fresh manual-only installation and an
upgrade in the disposable Debian VM. An encrypted backup preceded the upgrade.
The protected env-file hash and PostgreSQL test record matched after cutover,
and the gateway health endpoint returned `ok`. On the existing test deployment,
normal upgrade validation passed. A same-volume `PGDATA` change and a fresh
install using its existing volume were refused while the configuration and
running PostgreSQL container remained intact. The fresh refusal produced no
env-file. The focused Python selection passed 35 tests, including generated
SQL refusal, preflight and archive regressions. Both dry-run package checksums
and `git diff --check` passed.

Hosted CI, the final OpenSSL advisory recheck and live Proxmox operator
validation remain release gates.

## Repository state

The worktree includes Phase C, Phase C.1 and the acceptance follow-up. All
changes are unstaged and uncommitted on `feature/dependency-security-hardening`
at `1cef8dc6fedad050a7b3ca2f6af4818931e6845e`.

```text
 M .github/workflows/backend-shard.yml
 M .github/workflows/ci.yml
 M .github/workflows/release.yml
 M THIRD-PARTY-NOTICES.md
 M apps/api/Dockerfile
 M apps/api/alembic.ini
 M apps/api/app/database.py
 M apps/api/app/services/backup_postgres.py
 M apps/api/migrations/env.py
 M apps/api/requirements-dev.txt
 M apps/api/requirements.txt
 M apps/api/scripts/start.py
 M apps/api/tests/test_ci_workflow.py
 M apps/api/tests/test_connector_bootstrap.py
 M apps/api/tests/test_integration_catalogue_api.py
 M apps/api/tests/test_native_install.py
 M apps/api/tests/test_release_distribution.py
 M apps/api/tests/test_runtime_packaging.py
 M apps/runtime/ansible/Dockerfile
 M apps/runtime/ansible/README.md
 M apps/runtime/ansible/baseline.json
 M apps/runtime/ansible/requirements.lock
 M apps/runtime/ansible/sbom.cdx.json
 M apps/web/Dockerfile
 M apps/web/package-lock.json
 M apps/web/package.json
 M apps/worker/Dockerfile
 M docs/architecture/deployment-and-upgrades.md
 M docs/architecture/encrypted-backup-restore.md
 M docs/architecture/guided-onboarding.md
 M docs/architecture/integrations/i4a-runtime-baseline.md
 M docs/deployment/backup-restore.md
 M docs/deployment/installation.md
 M docs/deployment/integration-runtime.md
 M docs/deployment/official-catalogue.md
 M docs/deployment/releases.md
 M docs/deployment/upgrades.md
 M docs/development/from-source.md
 M docs/product/feature-ledger.md
 M docs/testing/continuous-integration.md
 M infra/ci/docker-compose.local-release-tests.yml
 M infra/ci/install-linux-dependencies.sh
 M infra/ci/local-release-tests.Dockerfile
 M infra/ci/release-critical.sh
 M infra/docker/docker-compose.yml
 M infra/install/compose.py
 M infra/install/configuration.py
 M infra/install/native.py
 M infra/install/upgrade.py
 M infra/release/package-manifest.json
 M plugins/proxmox/pyproject.toml
 M plugins/sdk/pyproject.toml
?? apps/api/app/postgres.py
?? apps/api/requirements-test.in
?? apps/api/requirements-test.txt
?? apps/api/requirements.in
?? apps/api/tests/test_postgres_compatibility.py
?? apps/runtime/ansible/notices/ansible-core/BSD-3-Clause.txt
?? apps/runtime/ansible/notices/ansible-core/simplified_bsd.txt
?? docs/history/validation/phase-c-dependency-inventory.tsv
?? docs/history/validation/phase-c-dependency-security-hardening.md
?? docs/history/validation/phase-c-image-advisories.tsv
?? docs/history/validation/phase-c-os-packages.tsv
?? docs/history/validation/phase-c1-os-high-disposition.tsv
?? docs/history/validation/phase-c1-runtime-hardening.md
?? infra/docker/alpine-security.Dockerfile
```
