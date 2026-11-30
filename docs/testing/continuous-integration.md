# Routine development CI

`.github/workflows/ci.yml` runs on pull requests targeting `dev` or `main`,
pushes to either branch, and manual `workflow_dispatch`. Superseded runs for
the same PR or branch are cancelled. PR runs validate the synthetic merge
commit. Pushes validate the exact post-merge commit in full, including after
squash and rebase merges. Every job runs on `ubuntu-24.04`.

CI change policy classifies the change before starting three ordinary regression
shards, root security, Frontend and Release & Deployment Integrity in parallel.
Each ordinary shard calls [the shared backend workflow](../../.github/workflows/backend-shard.yml).
The checked-in workflow uses **shadow mode**, so it runs every validation job
for every classification.

| Check | Required validation |
| --- | --- |
| **CI change policy** | Verify the PR comparison and record the candidate and effective policy. |
| **Backend shard / Proxmox identity** | Proxmox identity decision module and the separate I0 AIP and Manifest contract invocation. |
| **Backend shard / Database lifecycle** | Guest identity, migration and backup modules, plus setup, authentication and MFA. |
| **Backend shard / General regression** | Remaining API, domain, tenancy, onboarding, reconciliation, runtime and ingress modules, plus all legacy SDK and Proxmox plugin tests. |
| **Backend / Root security** | Root-only local-release security suites in their private test-only Compose cluster. |
| **Backend / PostgreSQL** | Always verify the exact four backend job results against the policy. Full validation requires four successes and an identical inventory digest from each ordinary shard. |
| **Frontend** | Node 22, `npm ci`, `npm test`, `npm run build`, with Next telemetry disabled. |
| **Release & Deployment Integrity** | Canonical metadata, shared release-critical and separate I0 contract regression, actionlint 1.7.12, whitespace, committed dry-run packages, independent verifier and SHA256SUMS, extracted installer/upgrade help, protected configuration, actual production/development/packaged Compose configuration and packaged API/web/worker/runtime image builds. |
| **Atlas CI Required** | Always require a successful selection job and Backend / PostgreSQL, enforce the exact Frontend and Release & Deployment Integrity results, and run documentation regression when the general shard is unselected. |

Both aggregate jobs use `always()` to evaluate their dependencies after a
failure, skip or cancellation. They require each named result, with `success`
for every selected job and `skipped` only for explicitly unselected jobs. A
missing result, failure, cancellation, unexpected skip, or invalid policy
blocks the gate. A missing, malformed or differing ordinary inventory digest
also blocks a full run. If the selection job itself fails, available validation
jobs still run in full and the aggregate gates fail. A superseded workflow run
can still be cancelled.

## Change classification and shadow mode

[The policy](../../infra/ci/change-policy.py) uses exact paths and ordinary
non-executable Git file modes. The initial documentation allowlist consists of
`docs/history/README.md`, `docs/product/feature-ledger.md` and
`docs/product/status.md`. These are prose reference files outside the release
package manifest. Markdown in other locations, including packaged guides and
contract documentation, requires full validation. Examples, schemas, generated
fixtures and inputs to application or deployment tooling stay outside the
allowlist. The presentation allowlist consists of
`apps/web/components/onboarding-showcase.module.css`, the CSS module for the
onboarding summary screen. It retains Frontend and Release & Deployment
Integrity because it changes shipped web assets. Shared styles, scripts,
authentication, routing, API clients and configuration require full validation.
New paths require an explicit reviewed allowlist change.

On PRs, CI checks out the exact tested merge SHA with complete history, verifies
both merge parents against the event, and requires a unique merge base. It
checks the union of the merge-base-to-PR-head diff and the base-to-tested-merge
diff. Git represents renames as deletions and additions so both paths count.
Name records are NUL-delimited. Empty or unverifiable comparisons, unknown
paths, unrecognized file modes and classifier exceptions select full CI. A
mixture of reviewed prose and the scoped stylesheet selects presentation
validation. Any full-CI path makes the entire change full. Pushes to `dev` or
`main`, manual validation and release qualification
use full CI regardless of file changes.

| Candidate | Validation if selective mode is enabled | Effective validation in shadow mode |
| --- | --- | --- |
| Documentation only | Documentation regression in Atlas CI Required, plus both aggregate checks | Full |
| Frontend presentation only, including mixed allowlisted prose | Frontend, Release & Deployment Integrity, documentation regression and both aggregate checks | Full |
| Full CI required | All ordinary shards, root security, Frontend, Release & Deployment Integrity and both aggregate checks | Full |

The selection job runs in every case. Shadow mode logs the candidate and emits
`full` as the effective policy. CI contract tests exercise the same selection
and gate commands with an explicit local selective mode. The workflow exposes
no dispatch input or repository variable that enables selective execution.
Workflow triggers have no path filters.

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

Each ordinary runner has its own digest-pinned PostgreSQL 17.12 instance and matching
PGDG PostgreSQL 17 clients. Generated credentials are unique to that job. The
bootstrap account creates fifteen separate databases owned by a generated
non-superuser/non-createdb/non-createrole role. Domain, setup, MFA and the
separate backup source and target databases are migrated. Ten migration-test
databases remain empty. The provisioner supplies all existing
`ATLAS_TEST_*` database variables and waits for authenticated readiness.
Each runner also has its own `redis:7.4.12-alpine@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe` service with a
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
directive. CI builds nginx 1.30.8 from an official HTTPS archive checked against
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
Action runtimes and immutable full commit pins. Release qualification uses
these same actions through the shared workflow.
Atlas's frontend application/test runtime remains **Node 22**. The only
token permission is `contents: read`; checkout does not retain credentials.
There is no PR secret input, release/tag creation, registry push, publication
helper or artifact upload. Only pip's download cache and npm's lockfile-keyed
cache are retained. Credentials, database state, backup archives and generated
configuration are never cached or uploaded. Temporary protected configuration
and the PostgreSQL container/volume are removed by `always()` cleanup steps;
GitHub discards the runner and Redis service after the job.

The shared Release & Deployment Integrity job calls
`infra/ci/release-critical.sh` from `apps/api` with the SDK and Proxmox
source on `PYTHONPATH`. It covers native helpers and runtime/package
security regressions. The separate I0 invocation avoids the existing legacy
SDK pytest module-name collision. Routine CI never requires a tag.

## Unconditional release qualification

`release.yml` calls the same nine-job CI workflow from the release commit in
the same run. It passes `release-qualification: true`, forcing full validation
even if routine PRs later use selective mode. The two gates require every
validation job to succeed and all three ordinary inventory digests to match.
The final gate records the verified checkout SHA only after passing. The
release build requires both a successful qualification and a matching
`github.sha`. Earlier PR checks and post-merge runs confer no release eligibility.

The read-only build validates the deliberate tag and its ancestry on `dev`,
builds and verifies committed packages, checks SHA256SUMS independently and
builds the packaged Compose images. It uploads the release assets only after
these checks pass. The publication job requires successful qualification and
build results, the same qualified SHA and an artifact ID from that build.
It downloads that artifact from the same run and reverifies it against the
tag and commit. A failure, cancellation, missing result, unexpected skip or
missing qualification SHA prevents upload and publication. A failed build or
missing artifact ID prevents publication. Only the official repository's tag
push can start the job with `contents: write`. Manual dispatch runs full
qualification and a package dry run with a review artifact.

## Required merge checks

Read-only inspection of `benchristian88/atlas` for CI3 found a public,
personal-account repository. Both branch API responses reported
`protected: false` with no required contexts. The ruleset list and both
effective branch-rule lists were empty. The detailed classic-protection
endpoints required authentication. GitHub offers branch protection and
repository rulesets for public personal repositories. Organization-level
required workflows and merge queues need an eligible organization-owned
repository. Review the current state again before configuration.
[Branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)
[Rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets)
[Required workflows](https://docs.github.com/en/enterprise-cloud@latest/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#require-workflows-to-pass-before-merging)
[Merge queue availability](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue)

From the production checkout, an authenticated administrator can inspect the
rule details and bypass lists without changing settings.

```bash
gh api 'repos/{owner}/{repo}/rulesets?includes_parents=true'
for branch in dev main; do
  gh api "repos/{owner}/{repo}/branches/$branch/protection"
  gh api "repos/{owner}/{repo}/rules/branches/$branch"
done
```

Fetch each listed ruleset by ID to confirm its conditions, enforcement and
bypass actors. Check which classic rule matches each branch in
**Settings → Branches**.

1. In **Settings → Rules → Rulesets**, create an **Active** branch ruleset for
   exactly `dev` and `main`. Require a PR with at least one independent
   approval, dismiss stale approvals, require approval of the latest
   reviewable push and require code-owner approval for CI policy. Assign
   actual independent maintainers in the base branches' `.github/CODEOWNERS`
   for `.github/` (including CODEOWNERS itself), `infra/ci/`, release tooling,
   and the test selectors and other sources that define mandatory validation.
   Block force pushes and deletions and leave the bypass list empty, including
   for admins, apps and automation. If using classic protection, set
   **Do not allow bypassing the above settings** on each branch. Limit who can
   edit protection and audit rule changes.
2. Require the exact **Atlas CI Required** context from the **GitHub Actions**
   app, with **Require branches to be up to date before merging** enabled.
   Use a recent shadow PR run to select the expected app. Preserve any other
   required contexts until separately reviewed. Record the current synthetic
   merge SHA and verify that the gate from that SHA drives the merge box on
   both branches. Use a fresh test merge SHA for each fault. Verify that a
   failed dependency, cancellation or absent required result blocks merge.
   A skipped conditional check can satisfy a
   GitHub status requirement, which is why the aggregate tests exact results.
   [GitHub required check troubleshooting](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)
3. Enforce a second, independently trusted gate before allowing selective
   checks. A candidate workflow can report the same context through the
   GitHub Actions app. CODEOWNERS reduces review risk, while an independent
   gate enforces the approved workflow and classifier revisions. On an
   eligible organization, require a workflow from a separate protected
   policy repository via an organization ruleset. Pin it and its classifier
   and validation controls to reviewed SHAs or protected immutable tags.
   On the current personal repository, the alternative is an external
   validator under independent administration with a dedicated GitHub App
   and a separate required context, **Atlas CI Trusted Policy**, restricted to
   that app. Have it evaluate the exact test merge SHA using pinned policy
   code, isolate candidate test execution from policy and reporting
   credentials, and produce success only after verifying every required
   result and inventory. Require both contexts. Qualify changes to the
   workflow or classifier under the previously approved full policy and
   require independent code-owner review before updating the trusted pin.
   Verify in the pilot that a PR changing workflow or classifier logic
   cannot satisfy the trusted requirement through its own Actions run.
   Keep full shadow validation
   while this independent enforcement is unavailable. Repository owners
   with settings authority can still reconfigure local protections.
4. Leave merge queue disabled on the current repository. If ownership and
   configuration change, add `merge_group: {types: [checks_requested]}` to
   the routine and trusted workflows first. On the isolated queue, verify
   full CI and required checks on the merge-group SHA, including queue
   rejection on failure, cancellation or missing evidence. Only then enable
   the queue for protected branches.

## Hosted pilot acceptance

1. Use a standalone disposable GitHub repository with GitHub-hosted runners and
   no production secrets, apps with production access, or publication identity.
   Seed its `main` and `dev` from an independently accepted CI3 revision.
   Reproduce the proposed required checks and PR protection there before
   testing merge eligibility. Keep the production repository in shadow mode.
2. Open four PRs against the shadow baseline with the changes in the table.
   Confirm the logged candidate and effective `full`, all nine job
   conclusions, the stable check names, current merge SHA, matching inventories
   and zero backend test skips. Check full validation for pushes to both
   branches and a routine manual dispatch. Dispatch **Atlas release** on the
   same revision and verify full qualification, the exact SHA, one validated
   asset upload and a skipped publish job. For tag-trigger evidence, an operator
   can separately exercise a disposable sandbox-only version tag from its
   `dev`. Verify the official-repository guard skips publication.
3. Prepare independently reviewed `dev` and `main` pilot bases in the
   sandbox with `ATLAS_CI_MODE: selective` and the trusted enforcement in place.
   Open a separate PR for each row. For fault injection, use a separate
   disposable repository or prepare a separately reviewed sandbox baseline,
   so the test PR diff still exercises the intended policy.

| Pilot case | How to exercise it | Required evidence |
| --- | --- | --- |
| Documentation only | Edit `docs/product/status.md`. | Four backend validation jobs, Frontend and Release & Deployment Integrity are skipped. Both gates and the documentation step succeed. |
| Presentation only | Edit `apps/web/components/onboarding-showcase.module.css`. | Four backend validation jobs are skipped. Frontend, Release & Deployment Integrity, both gates and the documentation step succeed. |
| Mixed documentation and presentation | Edit both files. | Presentation policy and the same execution as presentation only. |
| Full policy | Change an unallowlisted path, optionally with either allowlisted path. | Full policy, all nine jobs succeed with identical ordinary digests and zero backend test skips. |
| Unexpected skip | Force a selected job's condition false on a fault-injection base. | The affected aggregate fails and merging is blocked. |
| Failed or cancelled dependency | Fail a selected job. Repeat by cancelling a run while a selected dependency is active. | Failure or cancellation leaves no successful required result for the current SHA. Merging is blocked on both branches. |
| Classifier failure | Inject a comparison exception. Separately make the selection step exit nonzero. | The handled comparison error runs full CI. A failed selection step still selects available validations and blocks both gates. |
| Inventory disagreement or absence | Change one shard's output to another 64-hex digest, then repeat with its output unset. | Backend and final gates fail. In a manual release run the build and asset upload are blocked. |

4. Repeat a failed or unexpectedly skipped qualification against manual release
   dispatch. Repeat with no reported qualification SHA and with a different
   reported SHA. Verify no asset is uploaded. Retain the run URL, attempt,
   candidate and effective policy, test SHA, job conclusions and merge-box
   result for each case. Use complete attempts to compare elapsed time, queue
   delays, cache state and runner-minutes.

Each ordinary shard writes bounded pytest collection, execution and timing
summaries to its job log and summary. Root security prints the same timing
breakdown in its job log. Reports show the slowest modules and representative
setup, call and teardown phases using code names. They omit parameter values
and captured test output. The job timestamps measure full runner occupancy,
including environment preparation, and the Actions step timestamps show
dependency, PostgreSQL and image preparation individually.

For a completed shadow pilot attempt, use authenticated `gh` and `jq` from the
repository to print each job's duration, end-to-end elapsed time from the first
job start to the aggregate check's completion, and estimated runner-minutes
(sum of job durations before billing adjustments). Set `RUN_ID` and
`RUN_ATTEMPT` to the selected run and attempt. The nine-job count guard
excludes partial retries and older eight-job attempts.

```bash
set -o pipefail
gh api "repos/{owner}/{repo}/actions/runs/$RUN_ID/attempts/$RUN_ATTEMPT/jobs?per_page=100" |
  jq -e '
    [.jobs[] | select(.started_at and .completed_at) |
      {name, start: (.started_at | fromdateiso8601), end: (.completed_at | fromdateiso8601)} |
      . + {seconds: (.end - .start)}] |
    if length != 9 or ([.[] | select(.name == "Atlas CI Required")] | length) != 1
    then error("Select a complete shadow-mode attempt")
    else {jobs: map({name, seconds}),
          elapsed_seconds: ((map(select(.name == "Atlas CI Required") | .end) | first) -
                            (map(.start) | min)),
          runner_minutes: ((map(.seconds) | add) / 60)}
    end'
```

Compare successful PR/push runs with the accepted parallel pilot's 14m 48s
critical path and the pre-parallel historical backend median of 35m 29s.
Shadow mode adds one short policy job before the same six parallel validation
jobs and two aggregate checks. Use the hosted pilot to measure that overhead,
selective elapsed time and shard balance.
[GitHub Actions job timing API](https://docs.github.com/en/rest/actions/workflow-jobs)

## Selective activation and rollback

Keep production in shadow mode until CI3 has independent acceptance, the
hosted release dry run and pilot are accepted, and both branches enforce the
GitHub Actions check plus an independent trusted workflow or app. Retain the
run evidence and the exact approved policy revision. Selective execution has
no repository variable or manual dispatch switch.

1. Through the protected PR process, change only the top-level
   `ATLAS_CI_MODE: shadow` to `ATLAS_CI_MODE: selective` in
   `.github/workflows/ci.yml`. Qualify that PR in full. Update the independently
   enforced workflow or app to the agreed policy revision through its own
   review and deployment process. Keep the trusted validator in full mode
   until it can enforce the reviewed selective revision and its evidence.
2. Promote the reviewed change to each protected branch through its own PR.
   Confirm the first full post-merge runs, then confirm the documentation,
   presentation and full PR expectations on each protected branch. Recheck
   an Atlas release manual run for full validation and dry-run behavior.
3. To roll back, hold routine merges and switch the independently enforced
   workflow or app back to its accepted full revision. Keep both required
   contexts active. Revert the one-line setting to `ATLAS_CI_MODE: shadow`
   through protected PRs on `dev` and `main`.
   Refresh affected open PRs to the current base and require fresh full CI on
   their new test merge SHAs. Verify both post-merge runs and clear the hold
   once the current checks show full validation. Keep release qualification
   active throughout.

## Equivalent local checks

B1.3 adds `test_catalogue_source.py` (controlled HTTP plus real provenance) and
`test_trusted_catalogue.py` (generic lifecycle, PostgreSQL atomicity/leases and
global API authorization). The latter uses the existing disposable
`ATLAS_TEST_DATABASE_URL`; no additional CI database variable is required.
Live GitHub acceptance is an explicit operator script, excluded from ordinary CI:
see [sequence-one catalogue validation](../history/integrations/catalogue-sequence-one-live-acceptance.md#validation-and-next-increments).

Use Python 3.12, Node 22, PostgreSQL **17** server/client tools, Redis 7 and nginx
1.28 or newer. Install regression dependencies without editable plugin installs
(tracked egg-info must remain clean for committed package construction):

```bash
python -m pip install --no-index --no-deps --require-hashes --find-links vendor/sdk -r vendor/sdk/requirements.txt
python -m pip install --require-hashes -r apps/api/requirements.txt -r apps/api/requirements-test.txt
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
  --publish 127.0.0.1:5432:5432 postgres:17.12-alpine@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73
docker run --detach --name atlas-ci-redis \
  --publish 127.0.0.1:6379:6379 redis:7.4.12-alpine@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe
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
go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.12 \
  .github/workflows/ci.yml .github/workflows/backend-shard.yml .github/workflows/release.yml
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

From `apps/api`, use `python -m pytest tests/test_ci_workflow.py -q` for the
workflow contracts. The policy-to-aggregate cases build disposable Git histories
and execute the workflow's selection and gate commands in both modes.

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
