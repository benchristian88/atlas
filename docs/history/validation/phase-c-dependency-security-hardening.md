# Phase C dependency and security hardening

Audit date: 30 November 2026 (Pacific/Auckland). Review branch:
`feature/dependency-security-hardening`, baseline
`1cef8dc6fedad050a7b3ca2f6af4818931e6845e`. The qualification target is the
0.9.0 public beta. The existing release metadata and package test identity
remain `0.1.0` in the beta channel.

The [Phase C.1 follow-up](phase-c1-runtime-hardening.md) records approval of
runtime baseline 1.3.0 and the distribution review of the remaining high matches.

## Dependency inventory

The [package inventory](phase-c-dependency-inventory.tsv) includes API, worker,
development, test, isolated runtime and npm lock entries, including npm
optional platform packages. It records versions, advisory IDs, latest public
registry releases and interpreter constraints. The previous API had only
direct pins. Its transitive baseline is the observed local Python 3.14.7
installation and can differ from a fresh resolution. Candidate Python lock
entries use the union of supported platform markers. Third-party packages
without published maintenance windows are tracked by the applicable version,
project release metadata and advisory feed. Local Atlas artifacts are checked
through the repository's artifact and test controls.

| Component | Before | Candidate | Latest stable or maintenance decision |
| --- | --- | --- | --- |
| Python in Compose and CI | Floating 3.12, except runtime image at 3.12.15 by digest | 3.12.16 with immutable Docker index | 3.12.16 is the security release on the retained branch. Python 3.12 receives security fixes through October 2028. [Python support](https://devguide.python.org/versions/) |
| Native Python | 3.12+ via host packages | Supported 3.12 or 3.13 for runtime. API minimum remains 3.12 | Debian 13 distributes and patches Python 3.13. Core 2.19 does not support 3.14 as a controller. [Ansible support](https://docs.ansible.com/projects/ansible/latest/reference_appendices/release_and_maintenance.html) |
| Ansible Core | 2.19.7 | 2.19.7 in approved runtime baseline 1.2.0 | 2.22.0 stable requires Python 3.13 or later. 2.21.6 runs on 3.12 and is supported through November 2027. The 2.19 line reaches end of life in November 2026. [Ansible support](https://docs.ansible.com/projects/ansible/latest/reference_appendices/release_and_maintenance.html) |
| ansible-runner / SDK / collection | 2.4.3 / 1.1.0 / community.proxmox 2.0.0 | Same reviewed identities | Stay within the approved runtime and existing signed connector requirements. [Reviewed runtime](../../architecture/integrations/i4a-runtime-baseline.md) |
| Node / npm | Floating Node 22, npm bundled in that image | 22.23.5 / 10.9.9 | 26.13.1 is the current active Node LTS patch and npm 12.2.3 is the latest standalone npm. Keep the bundled npm for the supported Node 22 line, which reaches end of life in April 2027. [Node schedule](https://github.com/nodejs/Release), [npm CLI releases](https://github.com/npm/cli/releases) |
| Next.js | 16.2.10 | 16.4.6 | Current stable on the active 16 line. [Next.js policy](https://nextjs.org/support-policy) |
| React / React DOM | 19.1.1 | 19.3.1 | Current stable peer of Next.js 16.4.6. [React releases](https://github.com/facebook/react/releases) |
| Fontsource Inter / QRCode | 5.2.8 / 1.5.4 | 5.2.8 / 1.5.4 | Keep the reviewed font with 5.3.0 available. QRCode 1.5.4 is current. Neither direct pin had a scanner finding. |
| PostgreSQL | Compose and CI floating 17, native and backup allowed 16 or 17 | Compose and CI 17.12; minimum server 17; matching backup clients | Latest major 19; 17.12 is the maintained 17 patch and 17 is supported through November 2029. [PostgreSQL support](https://www.postgresql.org/support/versioning/) |
| Redis | Compose floating 7, ordinary CI 7.4.6 | 7.4.12 in Compose and CI | 8.12.0 is the latest stable major. Retain patched 7.4 for packaged deployments and avoid major protocol/licensing changes. [Redis 7.4.12 release](https://github.com/redis/redis/releases/tag/7.4.12) |
| nginx | Floating stable in Compose; CI source 1.28.3 | 1.30.8 in Compose and CI | Current stable security release; mainline 1.31.10 is available. Native keeps its distribution-patched nginx. [nginx advisories](https://nginx.org/en/security_advisories.html) |
| Base operating systems | Python on Debian Trixie; Node and services on floating Alpine | Immutable multi-platform Python and Alpine image identities | Track Debian 13 and Alpine-supported image branches. The signed distro repositories still supply client and host packages and may advance their patch versions. [Debian 13](https://www.debian.org/releases/trixie/), [Alpine support](https://alpinelinux.org/releases/) |
| Hosted runner | Ubuntu 24.04 | Ubuntu 24.04 | Keep the named LTS runner and its GitHub-managed image updates. [Runner inventory](https://github.com/actions/runner-images/blob/main/images/ubuntu/Ubuntu2404-Readme.md) |
| GitHub Actions | checkout 7.0.1, setup-python/node 7.0.0, upload 4.6.2, download 4.3.0 | checkout 7.0.1, setup-python/node 7.1.0, upload 7.0.2, download 8.0.2 | All actions use reviewed full commit SHAs. The existing required checks, root security job and shadow selection stay in force. [Actions releases](https://github.com/actions) |
| Release tooling | Python standard library packaging; actionlint 1.7.7; pinned GitHub CLI verifier 2.102.1 | Python standard library packaging; actionlint 1.7.12; verifier 2.102.1 | Keep the approved offline verifier with its pinned archive and executable and frozen roots. Latest CLI 2.106.0 is tracked below. [CLI advisories](https://github.com/cli/cli/security/advisories) |

SQLAlchemy remains on 2.0.58 while 2.1.9 is available. Moving the ORM to 2.1 is
a separate compatibility change with no scanner finding requiring it. redis-py
remains on 6.4.0 while 8.2.0 is available. Preserve the client's existing
RESP and retry semantics. HTTPX 0.28.1 remains in the test lock to match the
legacy Proxmox plugin's existing `<0.29` dependency. Pytest moves to 9.2.0
to pick up its security fix. Pillow moves to 13.0.0 and cryptography to
50.0.2 because the audited fixes span major releases. API and test wheels are
hash-locked separately from the digest-verified SDK and runtime.

Native requires systemd, nginx, Python venv/ensurepip, maintained Node LTS/npm,
a PostgreSQL server and matching psql/pg_dump/pg_restore, Redis, and distribution
account/service tools. The Debian 13 validation VM resolved systemd
`257.13-1~deb13u1`, nginx `1.26.3-3+deb13u11`, PostgreSQL client/server
`17.12-0+deb13u1`, Python 3.13.5 with Debian patches, Redis `5:8.0.2-3+deb13u3`,
CA certificates `20250419+deb13u1` and curl `8.14.1-2+deb13u7`. These are
distribution versions and include backports. The Compose validation setup used
Docker Engine 29.8.2 and Compose 5.5.1 before the host engine became unavailable.

## Findings and release blockers

- `pip-audit` 2.10.1 returned 111 advisory results across 9 packages in the
  previous mixed API/test environment (93 distinct package/advisory pairs).
  Production dependency changes resolve findings in aiohttp, cryptography,
  dnspython, multidict, Pillow, PyJWT and Starlette. Development/CI changes
  resolve pytest and the test certifi bundle. The candidate API and test locks
  each returned zero findings. PyPI does not host the vendored SDK or the two
  repository-local legacy plugins.
- `npm audit` and `npm audit --omit=dev` initially reported six affected packages
  and 35 distinct advisories across Next.js, sharp, PostCSS, nanoid,
  source-map-js and baseline-browser-mapping. Both returned zero after
  regenerating the lock. The Next.js findings included server-side issues in
  image optimisation and App Router routes. Development tooling also had
  findings, such as the development-only endpoint advisory.
- The approved runtime still reports two distinct package/advisory pairs.
  Ansible Core 2.19.7 is affected by [CVE-2026-11332](https://github.com/advisories/GHSA-w8p5-mx5w-cpqj)
  in Galaxy role installation. Atlas stages a digest-verified collection
  offline and has no runtime Galaxy role-install path. certifi 2026.7.22
  still contains the trust anchors covered by [GHSA-6q48-6c7w-9gw2](https://github.com/advisories/GHSA-6q48-6c7w-9gw2).
  The container's Python 3.12.16 also rejects the affected intermediate keys,
  and the signed connector uses verified TLS or a pinned certificate. Both
  findings remain open because Atlas verifies the approved runtime lock bytes,
  dependency versions and baseline digest. Approve a revised runtime
  baseline before patching these pins. 2.21.6 plus certifi 2026.11.20 is a
  candidate that retains Python 3.12. Both 2.21.6 with Python 3.12.16 and
  2.22.0 with Python 3.13.18 passed installation, version reporting and
  `pip check` in trial environments. Those checks do not qualify discovery
  under a new runtime baseline. [Python 3.12.16 security fixes](https://docs.python.org/3.12/whatsnew/changelog.html)
- GitHub CLI 2.106.0 addresses advisories involving other commands, terminal
  output and debug HTTP logging. The Atlas verifier uses an exact binary,
  a constructed environment, frozen roots, local files and bounded captured
  output. The older attestation-specific case and workflow-matching advisories
  were fixed by 2.102.0. Preserve the reviewed verifier and bootstrap trust
  identities in this phase. A verifier rotation requires separate review of
  original evidence under the replacement binary. [CLI security advisories](https://github.com/cli/cli/security/advisories)

## PostgreSQL 17 boundary

Compose requires a 17 data directory before the stock image entrypoint can
initialize or start it. Upgrade preflight checks the running volume against
the candidate configuration and reads the actual major using the running and
candidate API DB settings before cutover. Native installation preflight checks
the local PostgreSQL major and peer access. Native upgrade also checks the
configured Atlas target and matching tools. API/worker database connections,
online Alembic and backup/restore enforce the minimum. Older trusted archives
remain eligible when restored to a version-compatible supported target.
The guided inventory `transaction_timeout` and final pre-commit checks are
unchanged. No migration is added. The [upgrade guide](../../deployment/upgrades.md#migrate-an-existing-postgresql-16-installation)
documents the operator-controlled migration to a separate volume or cluster.

## Container OS and build tooling findings

[Installed OS packages](phase-c-os-packages.tsv) records the full package-manager
inventory of seven arm64 deployment images and the disposable Debian host.
The baseline column describes the upstream image layers, including the previous
approved Python runtime digest. Floating tags were resolved on the audit date.
The native list includes VM test tooling such as Docker and PostgreSQL 16.
[Image advisory results](phase-c-image-advisories.tsv) retains all Grype
matches from the sampled upstream base layers and final installed OS package
databases, including advisories with unknown or unavailable fixes. The
scanner used Grype 0.122.1, its 29 November 2026 database with schema 6.1.10,
and Syft 1.57.2 for the installed-package inventories. These are arm64
image results. The app locks and pinned official indexes cover both arm64
and amd64. Hosted amd64 validation remains required.

Official Alpine images carried vulnerable zlib, libxml2, OpenSSL and expat
packages. The Compose service build stages and the web base apply the
available signed Alpine fixes, including zlib 1.4-r0 for CVE-2026-4738
and OpenSSL 3.5.9-r1 or -r2 on the applicable branch. The Docker Python
images apply the signed Debian fixes for CVE-2026-124851 (libzstd1)
and CVE-2026-135901 (login.defs and passwd). The web runner removes npm,
Corepack and Yarn. Advisory matches in npm's own bundled dependencies
remain relevant to build tooling. The application npm audit measures the
application lock separately from the npm CLI. The official registry base
layers remain immutable and the distro security package versions are explicit
in the image recipes. The PostgreSQL client package resolves from Debian's
signed repositories and matched the 17.12 server in the deployment tests.

The final scan returned 750 package/advisory matches across the seven images
(294 high, with overlap across shared layers). It returned zero critical
matches and zero matches with a fixed package version in the scanner feed.
Residual matches have unknown or unavailable distribution fixes. For example, Alpine's OpenSSL packages still matched
CVE-2026-107494, CVE-2026-121482 and CVE-2026-84786 with no fixed Alpine
version in the scanner feed. Verify distribution dispositions and update
the pinned images and dependencies again at release qualification. The
OS package scan complements the Python and npm scans. It does not claim
coverage of every statically linked library or a general-purpose native
host. The release environment must review its own distro inventory.

## Connector and catalogue

The signed Proxmox 0.2.2 bundle, catalogue sequence 2, SDK 1.1.0, approved
runtime baseline 1.2.0, manifests, attestations, and verifier trust roots keep
their original bytes. The actual package was installed through the offline
catalogue store and executed through the approved Ansible workers against an
isolated, fingerprint-verified HTTPS fixture. Test Connection succeeded and
discovery made 49 HTTPS calls across probe and discovery, producing one
validated AIP inventory batch with complete coverage. The callback transport
was captured by the test harness. The manifest also passed the repository's
compatibility check with Atlas 0.9.0 and the approved runtime.

The checked-in verifier provides cryptographic evidence for the genuine
package and Catalogue 2. Official installation, activation, withdrawal,
mapping and recovery policy tests use isolated databases and historical
evidence. Live provider availability and real operator-source qualification
are separate from those checks.

## Deployment rehearsal

The worktree packages were built with `release.py build --dry-run --worktree`,
verified with `release.py verify`, and checked independently with
`shasum -a 256 -c SHA256SUMS`. Both were extracted and used in a disposable
Debian 13 arm64 Lima VM. The VM ran Docker 26.1.5 and Compose 2.26.1 for
the Compose rehearsal. Its native package used systemd and the Debian
prerequisites recorded above. Both completed fresh installation, including
offline connector staging and healthy API, web, worker and runtime. After creating encrypted backups through the operator-facing commands,
both upgrade helpers validated the target and preserved a synthetic
database record and the original protected configuration bytes. No production target
or enrolled instance was accessed.

A real PostgreSQL 16.16 server was refused by API startup, online Alembic and
restore before schema or state mutation. A separate Compose PostgreSQL
17 service refused the old 16 volume. The original 16 server restarted
with the same data readable. A PostgreSQL 17 client then migrated a legacy
Atlas schema and test data into a separate 17 database and the candidate
accepted it at the original single head, `20261125_0035`.

No schema migration, HTTP API shape, web feature, tenancy boundary,
accepted connector identity or release-version change was required.
The Compose upgrade helper adds an optional `--compose-override` for the
operator-managed PostgreSQL volume selection. Authorization and historical
execution restrictions continue to use the existing controls.

## Regression results and reruns

| Check | Evidence |
| --- | --- |
| Frontend | `npm ci`, `npm test` and `npm run build` passed on the exact Node 22.23.5/npm 10.9.9 distribution. All 401 tests passed. The Compose web image also built and served its production health path. |
| Authentication and sessions | Linux PostgreSQL 17 run of `test_auth.py`, `test_setup_postgres.py` and `test_mfa_postgres.py` passed all 87 tests. |
| PostgreSQL, approval, backup and connectors | Targeted Linux run recorded 124 passes and one restore failure on the reused test target. That test passed in an independently prepared, migrated PostgreSQL 17 target. The isolated negative test on an empty target first failed because the test expects migrated tables. The original restore failure rolled back and left the data recovered. The sanitized failure did not expose its underlying exception. |
| Signed connector, catalogue, runtime packaging and CI contracts | The local Python 3.12 integrity selection passed 305 tests. The later installer, archive, document, PostgreSQL floor and signed-manifest compatibility selection passed 118 tests. The final CI and documentation contract selection passed 134 tests. |
| Root security | The standard root-only Compose harness passed 83 tests with zero skips. Its first run recorded 82 passes and one subprocess timeout. The full rerun used a new database project after reducing VM contention. |
| Workflow lint and source checks | `actionlint` 1.7.12 passed all three workflows, Python `compileall` passed, and `git diff --check` passed. The published setup-python build manifest includes Python 3.12.16 for Ubuntu 24.04 arm64 and amd64. |
| Database compatibility | Alembic reported exactly one head, `20261125_0035`. Real 16 refused startup, migration, restore, native upgrade preflight, and the Compose data-directory gate. The separate 16-to-17 migration and both upgrades preserved their test data. |
| Release packages | Both archive checksums and package manifests verified. Compose built all nine services, including the security-patched service images and the offline staging helpers. Native fresh setup and upgrade passed in Debian 13 with all four services active. An additional rebuild from the final Compose archive passed health, runtime health, and data preservation after the last distro pins. |

The original host exhausted disk space during its Docker build, which stopped
Docker Desktop and made Grype's initial database update fail. The local
PostgreSQL fallback also hit the macOS SysV shared-memory limit. Neither was
used to certify deployment. A separate Debian VM provided the final
deployment and PostgreSQL evidence. Linux verifier preparation correctly
refused group-writable extracted directories. Extracting with umask 022 and
staging the exact digest-verified offline verifier archive allowed the
installation to proceed. No verifier check was relaxed. The larger GitHub
Actions contract selection also encountered host disk errors before the
package tests and contracts were rerun.

Inside the initially memory-limited VM, a whole-image SBOM process and one
native npm run were killed by the kernel. The installed-package SBOM method
reduced memory use. The native upgrade passed after providing temporary
guest swap. An early native upgrade rehearsal also found that its synthetic
table was owned by the test superuser. Transferring that table to the Atlas
role allowed encrypted backup creation. The initial PostgreSQL regression
run was interrupted under the same VM pressure. The case at the interruption
point passed on a separate rerun.

## Release qualification

Phase C is ready for operator review. Public-beta sign-off is pending a
decision on the approved Ansible runtime baseline, review of the remaining
OS advisories, and the mandatory hosted PR and release qualification gates.
The local evidence uses disposable arm64 environments and synthetic Proxmox
source responses. Hosted amd64 validation, operator-controlled deployment,
real source qualification, and deliberate release publication remain
separate activities. The full local backend suite was not used as a
substitute for the hosted gates.

## Material changes and repository state

- API, worker and runtime dependency files, Dockerfiles and plugin test
  manifests pin and install the reviewed libraries and security updates.
- PostgreSQL compatibility code, API startup, migrations, backup and
  installers enforce the database floor and protect existing volumes.
- The web lock and container build carry the verified Next.js, React and
  transitive security fixes.
- CI workflows, test inputs and release packaging exercise all maintained
  image contexts, the guarded upgrades and the existing required gates.
- The deployment and architecture guides record the PostgreSQL requirements,
  secure package extraction and operator migration procedure. The feature
  ledger and release version are unchanged.

`git diff --stat` reports  40 files changed, 3165 insertions(+), 964 deletions(-). It excludes the ten
untracked deliverables listed below. Everything is left unstaged.

`git status --short`

```text
 M .github/workflows/backend-shard.yml
 M .github/workflows/ci.yml
 M .github/workflows/release.yml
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
 M apps/api/tests/test_native_install.py
 M apps/api/tests/test_release_distribution.py
 M apps/api/tests/test_runtime_packaging.py
 M apps/runtime/ansible/Dockerfile
 M apps/web/Dockerfile
 M apps/web/package-lock.json
 M apps/web/package.json
 M apps/worker/Dockerfile
 M docs/architecture/deployment-and-upgrades.md
 M docs/architecture/encrypted-backup-restore.md
 M docs/architecture/guided-onboarding.md
 M docs/deployment/backup-restore.md
 M docs/deployment/installation.md
 M docs/deployment/releases.md
 M docs/deployment/upgrades.md
 M docs/development/from-source.md
 M docs/testing/continuous-integration.md
 M infra/ci/docker-compose.local-release-tests.yml
 M infra/ci/install-linux-dependencies.sh
 M infra/ci/local-release-tests.Dockerfile
 M infra/ci/release-critical.sh
 M infra/docker/docker-compose.yml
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
?? docs/history/validation/phase-c-dependency-inventory.tsv
?? docs/history/validation/phase-c-dependency-security-hardening.md
?? docs/history/validation/phase-c-image-advisories.tsv
?? docs/history/validation/phase-c-os-packages.tsv
?? infra/docker/alpine-security.Dockerfile
```
