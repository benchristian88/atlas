# Routine development CI

`.github/workflows/ci.yml` runs on pull requests targeting `dev` or `main`,
pushes to either branch, and manual `workflow_dispatch`. Superseded runs for
the same PR/branch are cancelled. Every job runs on `ubuntu-24.04`.

The workflow starts three ordinary regression shards, root security, Frontend
and Release & Deployment Integrity independently. Each ordinary shard calls
[the shared backend workflow](../../.github/workflows/backend-shard.yml).

| Check | Required validation |
| --- | --- |
| **Backend shard / Proxmox identity** | Proxmox identity decision module and the separate I0 AIP and Manifest contract invocation. |
| **Backend shard / Database lifecycle** | Guest identity, migration and backup modules, plus setup, authentication and MFA. |
| **Backend shard / General regression** | Remaining API, domain, tenancy, onboarding, reconciliation, runtime and ingress modules, plus all legacy SDK and Proxmox plugin tests. |
| **Backend / Root security** | Root-only local-release security suites in their private test-only Compose cluster. |
| **Backend / PostgreSQL** | Compatibility check requiring success from all four backend jobs and matching inventory digests from all three ordinary shards. |
| **Frontend** | Node 22, `npm ci`, `npm test`, `npm run build`, with Next telemetry disabled. |
| **Release & Deployment Integrity** | Canonical metadata, shared release-critical regression, actionlint 1.7.7, whitespace, committed dry-run packages, independent verifier and SHA256SUMS, extracted installer/upgrade help, protected configuration, actual production/development/packaged Compose configuration and packaged API/web/worker/runtime image builds. |
| **Atlas CI Required** | Stable aggregate check requiring success from Backend / PostgreSQL, Frontend and Release & Deployment Integrity. |

Both aggregate jobs use `always()` to evaluate their dependencies after a
failure, skip or cancellation. Every dependency must report `success`. The
ordinary and root suites run concurrently, and the two aggregate jobs do
only result verification. A superseded workflow run can still be cancelled.

Each ordinary shard runs the [ordinary selector](../../infra/ci/run-backend-shard.py)
from `apps/api`. It collects the original API, SDK and Proxmox test roots, with
exactly the three root-only modules excluded, and partitions that inventory
by module. New API modules containing `migration` or `backup` in the filename
go to Database lifecycle. New cases in an existing module follow their module.
Other new modules go to General regression. Within each shard pytest keeps
the original collection order. All three partitions must be nonempty and
cover the full collection once. The selected IDs must each report successful
setup, call and teardown and have a complete, zero-skip JUnit report. Each job
outputs a digest of the complete partitioned inventory after verification.
Backend / PostgreSQL requires all three digests to agree. Use explicit pytest
IDs for randomized parameters, as the backup binary-input case does, so
independent collections identify the same cases.

Each ordinary runner has its own `postgres:17-alpine` instance and matching
PGDG PostgreSQL 17 clients. Generated credentials are unique to that job. The
bootstrap account creates fifteen separate databases owned by a generated
non-superuser/non-createdb/non-createrole role. Domain, setup, MFA and the
separate backup source and target databases are migrated. Ten migration-test
databases remain empty. The provisioner supplies all existing
`ATLAS_TEST_*` database variables and waits for authenticated readiness.
Each runner also has its own `redis:7.4.6-alpine` service with a
`redis-cli ping` healthcheck. Proxmox identity tests use logical database
`1` and other Redis-backed tests use logical database `0`. A restore
`FLUSHDB` stays inside its job's Redis instance. Both services publish on
runner loopback and each shard executes ordinary pytest under the runner
user in a single process. Each ordinary job also verifies one Alembic head
and compiles the Python sources.

The backend installs the exact isolated Ansible runtime baseline and sets
`ATLAS_TEST_RUNTIME_PYTHON` for live discovery, callback and cancellation
coverage. The test harness installs psutil for runtime-module tests. The
API production requirements stay independent of the runtime.

The root-only job runs `test_local_release_authority_postgres.py`,
`test_local_release_recovery.py` and `test_local_release_remediation.py`.
These modules require root-owned authority files, real UID/GID switching
and independent committed PostgreSQL sessions. The test image extends the
production API image with test dependencies and repository test/runtime
source, and retains the pinned verifier and original signature fixtures.

The test-only Compose project has an internal network, no published ports, no
host mounts or Docker socket, and its own PostgreSQL 17 server and data volume.
Generated bootstrap credentials provision a fresh non-superuser/non-createdb/
non-createrole owner and migrated database. Only the additional non-secret
`pg_control_system()` execution grant is provided for real cluster-identity checks.
Bootstrap credentials are removed from the test process environment before pytest;
tests and their children receive only the restricted database URL. Each database
fixture also migrates and drops its own schema, preserving independent-session,
database-lock, real process restart and runtime admission coverage. Redis, nginx
and a separate Ansible installation are unnecessary for these three suites.
The test container drops all capabilities except SETUID/SETGID for the actual
application-UID child and enables `no-new-privileges`. A successful pytest exit
and JUnit evidence of at least all 83 cases, every selected module and no skips,
errors or failures are required. `always()` cleanup removes this project's
containers, network, database volume and protected configuration, including on
test/build failure. Root security and each ordinary shard have independent
60-minute timeouts.

Ubuntu 24.04's nginx 1.24 cannot validate the gateway's upstream `resolve`
directive. CI builds nginx 1.28.3 from an official HTTPS archive checked against
a fixed SHA-256, under runner temporary storage. The ingress suite runs that
binary against temporary copies of both production templates and disposable
loopback upstreams. The fixture checks the original Docker `listen 80` contract,
then changes only its temporary listener before **both** `nginx -t` and runtime
startup. It obtains a free port with `bind(('127.0.0.1', 0))`, requires a port
above 1024, and uses that loopback listener for both validation copies. Routing,
headers and the 2 GiB restore upload bound remain unchanged; no root nginx execution
is needed. A regression checks both generated listeners for all four fixture
variants.
The PGDG signing-key fingerprint is checked before installing signed client
packages; no server/systemd package or Atlas host installation is performed.

Checkout v7.0.1, setup-node v7.0.0 and setup-python v7.0.0 use official Node 24
Action runtimes and immutable full commit pins aligned with `release.yml`.
Atlas's frontend application/test runtime remains **Node 22**. The only
token permission is `contents: read`; checkout does not retain credentials.
There is no PR secret input, release/tag creation, registry push, publication
helper or artifact upload. Only pip's download cache and npm's lockfile-keyed
cache are retained. Credentials, database state, backup archives and generated
configuration are never cached or uploaded. Temporary protected configuration
and the PostgreSQL container/volume are removed by `always()` cleanup steps;
GitHub discards the runner and Redis service after the job.

`release.yml` remains the separate tag/manual release workflow and owns tag
validation, distribution artifacts and controlled publication. Both workflows
call `infra/ci/release-critical.sh` from `apps/api` with source SDK/Proxmox
`PYTHONPATH`, including native helper and runtime/package security regressions. I0 contract tests
run separately to avoid the existing legacy SDK pytest module-name collision.
Routine CI never requires a tag.

## Hosted pilot and required check rollout

Keep the existing required contexts on `dev` and `main` during the pilot.
After local acceptance, the operator pushes the CI1 branch and opens a pull
request against `dev`. Confirm the run shows all four backend jobs, Frontend
and Release & Deployment Integrity, followed by both aggregate checks. Verify
the exact check names on the PR, the pytest counts and matching inventories,
and the conclusions on the actual PR commit. After rollout to each base branch,
confirm full push validation as well.

The existing `Backend / PostgreSQL`, `Frontend` and
`Release & Deployment Integrity` names are preserved. To require
`Atlas CI Required`, a repository administrator first checks classic branch
protection and every applicable ruleset for each target branch. Once the new
check has succeeded on the repository within the past seven days, add it from
the GitHub Actions app to each applicable rule alongside the existing contexts.
Confirm a fresh PR run satisfies the new rule on each covered branch. If the
administrator wants to consolidate, remove the three redundant contexts only
after that verification. If reverting the workflow, reinstate the original
contexts while they are still available and remove the aggregate requirement
before reverting its definition.
[GitHub required check troubleshooting](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)

Each ordinary shard writes bounded pytest collection, execution and timing
summaries to its job log and summary. Root security prints the same timing
breakdown in its job log. Reports show the slowest modules and representative
setup, call and teardown phases using code names. They omit parameter values
and captured test output. The job timestamps measure full runner occupancy,
including environment preparation, and the Actions step timestamps show
dependency, PostgreSQL and image preparation individually.

For a completed pilot attempt, use authenticated `gh` and `jq` from the
repository to print each job's duration, end-to-end elapsed time from the first
job start to the aggregate check's completion, and estimated runner-minutes
(sum of job durations before billing adjustments). Set `RUN_ID` and
`RUN_ATTEMPT` to the selected run and attempt. The eight-job count guard
avoids comparing a partial retry with a complete attempt.

```bash
set -o pipefail
gh api "repos/{owner}/{repo}/actions/runs/$RUN_ID/attempts/$RUN_ATTEMPT/jobs?per_page=100" |
  jq -e '
    [.jobs[] | select(.started_at and .completed_at) |
      {name, start: (.started_at | fromdateiso8601), end: (.completed_at | fromdateiso8601)} |
      . + {seconds: (.end - .start)}] |
    if length != 8 or ([.[] | select(.name == "Atlas CI Required")] | length) != 1
    then error("Select a complete CI1 attempt")
    else {jobs: map({name, seconds}),
          elapsed_seconds: ((map(select(.name == "Atlas CI Required") | .end) | first) -
                            (map(.start) | min)),
          runner_minutes: ((map(.seconds) | add) / 60)}
    end'
```

Compare several comparable successful PR/push runs with the historical median
of 35m 29s for backend, including 28m 34s for ordinary pytest and 5m 33s for
root security. Capture queue delays and cache state when comparing runs.
CI1 can use six concurrent runners (previously three), with two short result
checks after their dependencies. Runner use grows with the two extra copies
of ordinary setup and collection, independent job startup and the result
checks. Use the pilot to measure actual elapsed time, runner use and shard
balance. [GitHub Actions job timing API](https://docs.github.com/en/rest/actions/workflow-jobs)


## Equivalent local checks

B1.3 adds `test_catalogue_source.py` (controlled HTTP plus real provenance) and
`test_trusted_catalogue.py` (generic lifecycle, PostgreSQL atomicity/leases and
global API authorization). The latter uses the existing disposable
`ATLAS_TEST_DATABASE_URL`; no additional CI database variable is required.
Live GitHub acceptance is an explicit operator script, excluded from ordinary CI:
see [official catalogue validation](../deployment/official-catalogue.md#validation-and-next-increments).

Use Python 3.12, Node 22, PostgreSQL **17** server/client tools, Redis 7 and nginx
1.28 or newer. Install regression dependencies without editable plugin installs
(tracked egg-info must remain clean for committed package construction):

```bash
python -m pip install --no-index --no-deps --require-hashes --find-links vendor/sdk -r vendor/sdk/requirements.txt
python -m pip install -r apps/api/requirements.txt pytest==8.4.1 httpx==0.28.1 psutil==7.2.2
export PYTHONPATH="$PWD/plugins/sdk:$PWD/plugins/proxmox"
export NEXT_TELEMETRY_DISABLED=1
```

I3 discovery acceptance uses a separate fresh runtime venv with only the vendored
canonical SDK and `apps/runtime/ansible/requirements.lock`. Runtime setup and
`pip check` use Python's `-I` mode so the backend's legacy plugin `PYTHONPATH` and
checked-in `.egg-info` metadata do not enter runtime dependency checks. The real
Ansible acceptance children use that venv's Python through `ATLAS_TEST_RUNTIME_PYTHON`.
Legacy plugin dependencies remain part of backend regression, separate from runtime.

For Docker-assisted local backend validation, use fresh disposable containers
and a protected directory. Never point these destructive PostgreSQL test suites
at an Atlas installation. If ports 5432/6379 or these container names are in
use, choose different ports/names and pass the PostgreSQL port to the helper:

```bash
ATLAS_CI_WORK=$(mktemp -d)
ATLAS_BIND_ADDRESS=127.0.0.1 python infra/install/configuration.py \
  --method docker_compose --output "$ATLAS_CI_WORK/postgres.env"
docker run --detach --name atlas-ci-postgres \
  --env-file "$ATLAS_CI_WORK/postgres.env" \
  --env POSTGRES_USER=atlas_ci_bootstrap --env POSTGRES_DB=postgres \
  --publish 127.0.0.1:5432:5432 postgres:17-alpine
docker run --detach --name atlas-ci-redis \
  --publish 127.0.0.1:6379:6379 redis:7.4.6-alpine
python infra/ci/prepare-postgres.py --config "$ATLAS_CI_WORK/postgres.env" \
  --env-file "$ATLAS_CI_WORK/backend.env"
set -a
source "$ATLAS_CI_WORK/backend.env"
set +a
export ATLAS_TEST_H3_REDIS_URL=redis://127.0.0.1:6379/0
export ATLAS_TEST_CP2_REDIS_URL=redis://127.0.0.1:6379/1
export REDIS_URL="$ATLAS_TEST_H3_REDIS_URL"
# Set ATLAS_TEST_NGINX if the compatible test binary is outside PATH.
```

On Ubuntu 24.04, `infra/ci/install-linux-dependencies.sh` provides matching
clients/test nginx. It requires `RUNNER_TEMP`, `GITHUB_ENV` and `GITHUB_PATH`
pointing to disposable files/directories; add its emitted PostgreSQL path and
nginx environment value to the local shell. It changes only apt sources/client
packages on the host and builds test nginx in temporary storage.

From `apps/api`, run the exact CI shard command once per freshly provisioned
PostgreSQL/Redis pair. Use separate runner VMs or other isolated Linux
environments when running shards concurrently. Use a Git checkout for the
packaging tests and a reaping init process when running pytest in a container.
The live runtime tests verify that cancelled descendants are reaped.

```bash
python -m alembic heads
python - <<'PY'
from alembic.config import Config
from alembic.script import ScriptDirectory
assert len(ScriptDirectory.from_config(Config('alembic.ini')).get_heads()) == 1
PY
python ../../infra/ci/run-backend-shard.py "$ATLAS_CI_SHARD" \
  --junitxml "$ATLAS_CI_WORK/backend.xml"
```

Set `ATLAS_CI_SHARD` to `identity`, `database` or `general`. To check coverage
against the original selector, collect the unsplit suite and collect each
shard to its own JSON file, using the same Python, checkout and environment.
Compare pytest node IDs as multisets and require every ID to occur once.

```bash
python -m pytest tests ../../plugins/sdk/tests ../../plugins/proxmox/tests \
  --ignore=tests/test_local_release_authority_postgres.py \
  --ignore=tests/test_local_release_recovery.py \
  --ignore=tests/test_local_release_remediation.py \
  --collect-only -q > "$ATLAS_CI_WORK/original.txt"
for shard in identity database general; do
  python ../../infra/ci/run-backend-shard.py "$shard" \
    --collect-only "$ATLAS_CI_WORK/$shard.json"
done
```

The separate release job runs `bash ../../infra/ci/release-critical.sh`
from `apps/api` with its original job environment.

From the repository root, run the mandatory root-only complement with Docker
Compose in a subshell. It builds test-only images and requires no host root test
execution or running Atlas installation:

```bash
(
  set -euo pipefail
  ATLAS_CI_ROOT_WORK=$(mktemp -d)
  cleanup() {
    cleanup_status=0
    docker compose --project-name atlas-ci-local-release \
      --env-file "$ATLAS_CI_ROOT_WORK/config.env" \
      -f infra/ci/docker-compose.local-release-tests.yml down --volumes --remove-orphans || cleanup_status=$?
    rm -rf "$ATLAS_CI_ROOT_WORK"
    return "$cleanup_status"
  }
  trap cleanup EXIT
  ATLAS_BIND_ADDRESS=127.0.0.1 python infra/install/configuration.py \
    --method docker_compose --output "$ATLAS_CI_ROOT_WORK/config.env"
  docker build --file apps/api/Dockerfile -t atlas-ci-local-release-api .
  docker compose --project-name atlas-ci-local-release \
    --env-file "$ATLAS_CI_ROOT_WORK/config.env" \
    -f infra/ci/docker-compose.local-release-tests.yml build tests
  docker compose --project-name atlas-ci-local-release \
    --env-file "$ATLAS_CI_ROOT_WORK/config.env" \
    -f infra/ci/docker-compose.local-release-tests.yml run --rm tests
)
```

Use a unique Compose project name if another copy of this test harness is running.
All three ordinary shards and root security require **zero skips**. From
`apps/web`, run `npm ci`, `npm test` and `npm run build`. From the repository:

```bash
python -m compileall -q apps/api/app apps/api/scripts apps/api/migrations \
  apps/api/tests apps/worker/worker apps/runtime infra/install infra/release infra/ci plugins
go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.7 \
  .github/workflows/ci.yml .github/workflows/release.yml
python infra/release/release.py metadata
python infra/release/release.py build --dry-run --output dist/release
python infra/release/release.py verify --require-committed --output dist/release
git diff-tree --check --root -m HEAD
git diff --check
```

Package construction above requires a clean committed checkout. To validate
uncommitted work locally, add `--worktree` to the dry-run build, use an output
directory outside the repository, and omit `--require-committed` from verification.
Those artifacts cannot be published. In the artifact directory, run
`sha256sum -c SHA256SUMS` (`shasum -a 256 -c SHA256SUMS` on macOS).
The [workflow](../../.github/workflows/ci.yml) contains the exact extraction,
help/configuration and Compose build commands. Always use `config --quiet`
with protected configuration so rendered credentials do not enter logs.

After backend checks, remove only the disposable containers and their temporary
files, and close the shell containing the test environment:

```bash
docker rm --force --volumes atlas-ci-postgres atlas-ci-redis
rm -rf "$ATLAS_CI_WORK"
```

## Validation scope

The browser scripts under `apps/web/scripts` require an operator-provided real
stack and Playwright module; they are separate from `npm test`. CI does not start
that stack or certify a native host's install/upgrade/reboot lifecycle.

Run `npm audit --json` separately when reassessing dependency security. Passing
regressions do not establish that dependency findings are resolved. Current CI
and supplied real-world acceptance results are recorded in historical validation,
separately from these repeatable procedures.

Repository-wide local Markdown targets and public-language boundaries are
validated in `tests/test_repository_docs.py`. Packaged-link checks run with the
release-critical regressions. Documentation changes need truthful feature claims,
valid links and balanced code fences.

For pending documentation, run `python -m pytest tests/test_repository_docs.py -q`
from `apps/api`. Its whitespace check reads root, `docs` and `.github` Markdown
directly from disk, including untracked files, and excludes dependency/generated
directories. It rejects trailing spaces/tabs, missing terminal newlines and extra
EOF blank lines. Three exact-byte snapshots preserve older hard breaks and an
older EOF blank line; editing those documents requires cleaning their whitespace.
No new document receives an exemption. Plain `git diff --check` omits untracked
files and cannot replace this check. Hosted CI also runs
`git diff-tree --check --root -m HEAD` against the committed change.

## I2 cross-repository contract and probe checks

API and runtime install the same SDK 1.1.0 wheel from `vendor/sdk` with a mandatory
SHA-256. Runtime installs it without validation extras; its config validation is
runtime-neutral and no Atlas/Ansible domain code enters the SDK. Docker build
context is repository root; native install/update and both release methods carry
the artifact and lock. Documentation tests load canonical package resources.

Run SDK tests and deterministic wheel builds in `atlas-connector-sdk`, and
Connector tests/two deterministic bundle builds in `atlas-connectors`. Their CI
is independent of Atlas's AGPL legacy plugin tests. Connector tag preparation
uses pinned Artifact Attestation and a protected environment; no remote successful
release/provenance is implied by local tests. Atlas's I2 regressions include real
PostgreSQL tenancy/ownership/crypto, I1-to-I2 migrations, portable credential
backup/restore, exact runtime verification and cleanup. Browser acceptance uses
`apps/web/scripts/check-i2-integrations-browser.mjs` against the production build;
its intercepted APIs prove UI behavior, separately from backend/source acceptance.

## B1.2 genuine offline provenance regression

Backend and release validation prepare the locked verifier with
`PYTHONPATH=apps/api python -m scripts.prepare_attestation_verifier` before tests.
`test_official_provenance.py` and `test_attestation_distribution.py` require the
real CLI and frozen roots/bundle; absence is a failure, never a skip. Provisioning
may download only the pinned verifier archive; ordinary tests require no network.
The release-critical selector includes both suites. See
[offline acceptance and rotation](../deployment/attestation-verification.md).
