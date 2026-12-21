# L3.2A — Redis removal qualification

**Conditional pass — further qualification required.** This record covers an
isolated engineering experiment on 22 December 2026. It grants no release,
merge or deployment approval. See [proposed ADR 0020](../../decisions/0020-postgresql-dispatch.md)
for the decision, tradeoffs and operator procedure.

## Baseline and scope

The starting checkout was clean on `feature/redis-investigation` at
`23cac584c9f03bee153a6708874e42d7593a8af7`. The local branch
`experiment/l3-2a-redis-removal` contains implementation
`1be77a7ea3211ae11cc85b76d976179d53f474b1`. The documentation commit follows
it. No production systems, existing databases, Redis volumes, SDK or Connector
repositories were changed. No push, tag, publication, pull request or merge.
The baseline was also extracted with `git archive` for separate process tests.

## Dependency trace on the baseline

| Location | Behavior removed or retained |
| --- | --- |
| `apps/api/app/services/discovery_orchestration.py` lines 23, 171–188 | Lazy redis-py client, `REDIS_URL` or localhost DB 0, one-second socket and connect timeouts, decoded responses. Transaction pipeline (MULTI, LPUSH run UUID, LTRIM 0–4095, EXEC) on `atlas:discovery:dispatch:v1`. Redis, OS and URL errors warn and return false. Callers ignore that return. |
| `apps/api/app/routes/integration_connections.py` 239, `integration_discovery.py` 118 and 197, `apps/worker/worker/main.py` 56 | Post-commit hints for initial discovery, manual start/retry, cancellation and scheduled runs. No push participates in commit or rollback. |
| Worker lines 23–28 | One nonblocking LPOP with count 32 per pass. Values discarded even if duplicated or stale. Errors warn and polling continues. Neither side signals a sleeping loop. Unreachable endpoints can add connection/retry delay. Missing Python modules can raise import errors outside the network error handlers. |
| `apps/api/app/services/backups.py` 41–56, 93, 217, 253 | With a URL or native default, separate five-second client. PING during preflight, FLUSHDB after replacement and after automatic rollback. A failed check raises BackupError. Failure after replacement can force rollback and failed rollback can leave maintenance active. Backup creation never archives Redis. No flush was performed in the experiment. |
| API and worker startup | No Redis check in FastAPI lifespan or `/api/health`. That endpoint reports process or maintenance state. Compose depended on Redis health and systemd required the service. These startup gates could block otherwise viable deployments. |
| `apps/api/requirements.in` 13, `requirements.txt` 1665–68 | Direct redis-py 6.4.0 pin and hashes shared with worker. No replacement package. |
| `.env.example`, `infra/docker/` | DB 0 example, API and worker environment/defaults and dependencies, Redis 7.4.12 Alpine build target, redis-cli ping, volume and development-only loopback 6379. Production had no Redis host port. Keep `.dockerignore` exclusion for legacy data. |
| `infra/install/` and `infra/systemd/` | Compose install and upgrade service lists, build list, native unit preflight/enable, worker environment allowlist, API and worker Requires/After. No automatic native uninstall or shared service change. |
| `.github/workflows/` | Backend shard service and ping, Python client check, DB 0 and DB 1 test URLs and general URL, CI and release image builds. |
| `apps/api/tests/` | Backup SET/DBSIZE, real discovery PING/LLEN/LPUSH, cutover LPOP, mock enqueue and LPOP, service/config/packaging expectations. Test inventory now checks durable intent, independent sessions, expiry and no Redis prerequisites. |
| API `local_release_authority.py` and runtime `local_release.py` | Retain exact signed isolation check set including `redis`. It is an operator attestation, with no client or network I/O. An absent or isolated legacy service must still be verified. Changing the schema could invalidate bindings or weaken review. |

The API uses PostgreSQL for identities, grants, session versions, durable
receipts, audit and discovery. No Redis call was found in authentication,
session validation, rate limiting, caching, locking, runtime callbacks,
reconciliation, acceptance or tenancy checks. Asset icon names, licence text,
dated release notes, historical evidence and accepted decisions are not
service dependencies. The following queries reproduce the line inventory,
including documentation and test configuration, from the original checkout.

```bash
git grep -inE 'redis([^t]|$)|6379|flushdb|dispatch_hint|atlas:discovery:dispatch' 23cac58
git grep -nE 'enqueue|\.lpush|\.ltrim|\.lpop|\.llen|\.dbsize|clear_redis|redis_client' 23cac58 -- apps
git diff --name-status 23cac58..1be77a7
```

## Execution guarantees

The scheduler scans up to 20 due integrations, locks connector then integration,
rechecks eligibility and coalesces missed schedules. The worker selects up to
32 recovering and 16 pending rows by timestamp and ID. It reconciles first.
The partial unique index in migration `20261012_0029` guards active ownership.
Dispatch locks the integration and refreshes the locked run, checking pending
state, delay, source epoch, expiry, scope, package and credential revision.
It commits generation and attempt before invoking the runtime. Request identity
is the run UUID. A competing scan cannot claim the same pending state again.
The 15-second ambiguity window, 15-minute pending expiry, three-attempt
availability/capacity bounds, cancellation revocation and completion receipt
checks are unchanged. Recovery cannot guarantee eventual execution under
indefinite outages or starvation. A missing runtime job can settle as failed.

No PostgreSQL migration or API contract change. Alembic reported the single
head `20261125_0035`. Authorization, maintenance locks, customer/site checks,
token signing, encrypted credential leases and restore rewrapping are unchanged.
No new channel for crossing scope was introduced.

## Measurements

Local macOS arm64, Python 3.14.7, PostgreSQL 17.11, private Redis 7.4.2
Unix socket, synthetic fixture connector. Versions differ from Linux CI.
Same interpreter and databases per comparison. The experiment blocked Redis
imports. A separate clean hash-locked installation verified package absence.
No production workload, container resource limits or dedicated benchmark host.
Other tests ran during some measurements. Ranges show observed minima and maxima.

| Metric | Baseline | Experiment |
| --- | ---: | ---: |
| Idle tick, ms | 4.407 (3.659–7.514) | 3.822 (3.222–4.604) |
| Run Now return, ms | 26.548 (23.946–203.935) | 24.992 (23.504–31.149) |
| Run Now to immediate simulated start, ms | 53.201 (47.546–229.363) | 48.954 (46.400–55.010) |
| Real loop delay, seconds, offsets 0.25 / 2.5 / 4.5 s | 4.784 / 2.534 / 0.523 | 4.778 / 2.519 / 0.657 |
| Two-worker scheduled starts/s | 22.15 (18.76–23.33) | 22.32 (17.89–23.57) |
| First scheduled start from tick, ms | 196.84 (186.55–216.69) | 192.67 (178.77–206.69) |
| PostgreSQL backend CPU seconds per 100 accelerated idle ticks | 0.0391 (0.0373–0.0403) | 0.0407 (0.0382–0.0499) |
| Python benchmark RSS, KiB | 184336 (178896–189824) | 182304 (181392–182320) |
| Uvicorn launch to health, s | 1.374 (1.187–1.725) | 1.365 (1.215–2.376) |

- Medians except the three real loop observations. Three processes per side,
  30 measured idle ticks after one warmup and 15 independent Run Now fixtures
  each. Time the route through its response, then immediately invoke `tick`
  on the fixture session and record entry to the runtime stub. These tests
  use savepoints. Real-loop probes committed in a separate session after an
  idle pass and used the ordinary five-second wait. No evidence of wakeup
  benefit. A missing Redis socket also completed 15 starts and 30 idle passes
  (48.183 ms and 3.898 ms medians). Connection refusal does not model blackholes.
- SQLAlchemy cursor events counted four statements per idle pass on both,
  approximately 0.8/s at the normal interval, excluding driver-level traffic.
  One pooled connection returned idle. With two concurrent ticks two backend
  sessions remained. CPU sums sampled those processes with psutil, excluding
  other PostgreSQL processes. No change in polling rate is justified.
- In each of three processes per variant, arm eight hourly integrations as
  due, run two concurrent ticks and simulate a 10 ms runtime response. Verify
  eight distinct starts, cancel and settle between rounds. One cold round
  and three warm rounds per process. Cold throughput 6.40–6.61 versus
  6.72–6.97 starts/s. Warm table uses nine rounds per side. All 96 starts per
  side including cold runs were unique within their rounds. This measures
  dispatch, not actual source throughput.
- Six independent API launches per side in reversed blocks of three, including
  forced process termination between launches. Redis RSS snapshot 1,376,256
  bytes. Compose declarations fell from nine to eight services and five to
  four volumes. No measured deployment-wide savings. Retained orphans can
  consume resources. The ranges do not establish a speedup or a material
  slowdown. Long-running load, remote network effects and recovery saturation
  are unqualified.

## Functional qualification

All databases and credentials were disposable. The repository CI preparation
helper created 15 databases owned by a generated non-superuser. Other drills
used separate databases including a second cluster with a private Unix socket.
No operator deployment was involved.

| Drill | Evidence and boundary |
| --- | --- |
| Clean installation | Installed vendored SDK and API/test lockfiles with `pip install --require-hashes` in a separate venv. `pip check` passed. Python could not locate `redis`. Migrated a fresh database with `python -m alembic upgrade head`. |
| Submission and ownership | Manual and scheduled scans, guided save, duplicate rejection, identity epoch, source changes, authorization withdrawal, expired pending work, retries and cancellation tested. A barrier held two independent ticks after selection until both saw the same committed UUID. One attempt and one runtime call persisted. |
| Worker and database | Submitted on the original code, exited producer, stopped the trial PostgreSQL server, started the experimental worker and observed database-unavailable handling. The first server restart used the wrong socket. No claim occurred. After stopping that temporary server and retrying with the correct private socket the same job started 5.75 s after server readiness (one observation, simulated runtime). SIGTERM exited cleanly. |
| Interrupted start | Forced process exit in the runtime call after the dispatch commit. After 16 seconds a fresh worker queried a simulated running job. The run became running with one attempt and no second start. |
| Runtime | A separate process admitted a verified fixture job with its execution thread held and was killed. A new runtime registry had no job. Reconciliation settled it as failed with `runtime_interrupted`. Six live Ansible/HTTP cases exercised complete, partial, failed, missing, malformed and cancelled execution. Runtime health metadata was stubbed in that fixture. No real vendor infrastructure or mid-playbook power loss was tested. |
| API | Repeated Uvicorn launch, health, SIGTERM and forced termination followed by restart. This tests process availability. In-flight API crash during commit, actual packaged readiness and simultaneous deployment failures remain open. |
| Portable and live restore | Original encrypted archive restored by the experiment. The reverse direction used a new candidate archive and baseline development restore with Redis explicitly unset/empty to prevent a flush. Asset ID and MFA-enabled user survived both. A private Redis sentinel remained intact. Baseline preflight with a missing configured socket rejected restore. Candidate backup tests used an invalid obsolete URL. Live maintenance, rollback, rewrap, session invalidation and interrupted-discovery safeguards exercised in the database suite. |
| Code rollback | Candidate completed the original run using synthetic accepted batches and finalization, then committed another pending run. Baseline tick against unchanged PostgreSQL saw the first completed/settled and started the second without a producer hint. Both had one attempt. Original keys, connector files and database were reused. No reset or dump import was used for code rollback. |

### Test runs and limitations

Counts overlap across invocations. No totals are inferred by adding reruns.
Test commands below used `python -m pytest -q` from `apps/api` unless noted.

| Selection | Outcome |
| --- | --- |
| Baseline `tests/test_i3_discovery.py` | 35 passed |
| Temporary measurement fixtures | 16 passed each of three baseline, three experiment and one absent-socket run |
| Clean venv focused deployment and dispatch selection | 408 passed, including 68 actual nginx 1.30.8 gateway cases. Modules covered discovery diagnostics concurrency, I3 discovery, CI workflow, native install, Docker ingress, release foundation/distribution, runtime packaging and nginx gateway. |
| Committed clean-venv rerun, UTC and fresh restore target | 93 passed. I3 discovery 36, concurrent worker/diagnostics 3, live Ansible 6, integration save 34, onboarding inventory approval 14. |
| Repository root `docs/architecture/integrations/contracts/tests` and `plugins/sdk/tests plugins/proxmox/tests` | 77 and 27 passed respectively |
| `tests/test_repository_docs.py` | 14 passed |
| Broad `tests` run | 3,666 collected, 3,512 passed, 3 failed, 0 errors, 151 skipped, 37,334 warnings in 1,091.63 s. The 68 nginx skips passed separately. The 83 privileged skips comprise 18 authority, 32 recovery and 33 remediation cases. |

The broad run included 38 authentication, 27 setup, 22 PostgreSQL MFA and 17 PostgreSQL backup cases, all passing. All other successful selections above had zero failures, errors and skips.

The broad invocation used the existing Python environment with Redis imports
blocked and the separately installed locked Ansible environment. Collection
preceded addition of the stale-run test, covered separately above. It ran all
modules in one process against the same database set rather than CI's isolated
shards. The following failures were independently reproduced.

- Integration-save replay, `initial-run` and `no-scheduling-capability`, compared
  the same instant serialized in UTC and +13:00. Both revisions gave 32 passes
  and two failures locally, and 34 passes under `PGTZ=UTC` on each revision.
- The I3 destination-protection test leaves an active run in the shared backup
  target. The later onboarding restore correctly refuses replacement. Running
  the two I3 backup tests followed by that restore produced two passes and one
  failure on **each** revision. A separate newly migrated target passed the
  restore alone and in the final 93-case selection. CI assigns those modules
  to different shards. No restore safeguard or timestamp assertion was relaxed.

## Deployment, upgrade and remaining gates

- **Compose, partial.** Docker Compose v5.5.1 rendered base and development
  configurations from both revisions. A generated protected file with and
  without a legacy URL gave identical candidate models. All surviving volume
  definitions and names matched. Qualification, local release and restoration
  overrides passed `config --quiet`. Tests cover build/stop/start command
  selection, protected configuration, project identity and preventing inherited
  orphan removal. No Docker daemon socket was available. Real image builds,
  container health, orphan handling, volume contents, package installation,
  in-place upgrade, restarts, restore and rollback on Docker remain unverified.
- **Native/systemd, partial.** Preflight, package/command selection, unit
  contracts, ingress, upgrade orchestration and worker filtering tested with
  fixtures. The original protected configuration is retained. Old Redis
  settings may still be visible to the native API through its env file.
  The application ignores them. Legacy venv packages may remain installed.
  macOS cannot qualify a real Debian/Ubuntu systemd boot, native upgrade,
  shared-service continuity, native restore or package rollback.
- **Security and maintenance.** The client, service, development listener,
  health probes, dispatch logging on Redis errors and target-wide flush are
  removed. Production previously exposed no Redis host port. Existing unused
  credentials still require protection. No changes to AGPL-3.0-only, the
  scope authorizer or signed isolation requirements. New distributions omit
  the client and image from their dependency and notice review. No claim is
  made about obligations for previously distributed or retained software.
- The privileged local-release suites require a disposable root container.
  They were not run as host root. Hosted CI, release publication, Linux
  packaging acceptance, browser onboarding, physical power-loss and sustained
  load testing were outside demonstrated coverage. No UI change or frontend
  build. The real service-manager drills and security gate remain prerequisites
  to recommending production removal.

## File inventory

The implementation changes producers and the worker, restore, dependencies,
deployment, release and test contracts. The remaining files document those
changes. Existing ADRs and released version notes are unchanged.

- `.env.example`
- `.github/workflows/backend-shard.yml`
- `.github/workflows/ci.yml`
- `.github/workflows/release.yml`
- `README.md`
- `THIRD-PARTY-NOTICES.md`
- `apps/api/app/routes/integration_connections.py`
- `apps/api/app/routes/integration_discovery.py`
- `apps/api/app/services/backups.py`
- `apps/api/app/services/discovery_orchestration.py`
- `apps/api/requirements.in`
- `apps/api/requirements.txt`
- `apps/api/tests/test_backup_postgres.py`
- `apps/api/tests/test_ci_workflow.py`
- `apps/api/tests/test_discovery_diagnostics_concurrency_postgres.py`
- `apps/api/tests/test_docker_ingress.py`
- `apps/api/tests/test_i3_discovery.py`
- `apps/api/tests/test_integration_save_concurrency_postgres.py`
- `apps/api/tests/test_native_install.py`
- `apps/api/tests/test_onboarding_inventory_approval_postgres.py`
- `apps/api/tests/test_proxmox_guest_cutover_postgres.py`
- `apps/api/tests/test_release_distribution.py`
- `apps/api/tests/test_release_foundation.py`
- `apps/api/tests/test_runtime_packaging.py`
- `apps/worker/worker/main.py`
- `docs/architecture/architecture-v0.md`
- `docs/architecture/authentication-and-access-control.md`
- `docs/architecture/deployment-and-upgrades.md`
- `docs/architecture/encrypted-backup-restore.md`
- `docs/architecture/integrations/contracts/integration-runtime.md`
- `docs/architecture/integrations/i3-implementation.md`
- `docs/decisions/0020-postgresql-dispatch.md`
- `docs/decisions/README.md`
- `docs/deployment/backup-restore.md`
- `docs/deployment/configuration.md`
- `docs/deployment/discovery-runs.md`
- `docs/deployment/installation.md`
- `docs/deployment/integration-runtime.md`
- `docs/deployment/local-release-acceptance.md`
- `docs/deployment/upgrades.md`
- `docs/development/from-source.md`
- `docs/history/validation/l3-2a-redis-removal.md`
- `docs/product/feature-ledger.md`
- `docs/testing/continuous-integration.md`
- `infra/docker/alpine-security.Dockerfile`
- `infra/docker/docker-compose.dev.yml`
- `infra/docker/docker-compose.yml`
- `infra/install/compose.py`
- `infra/install/native.py`
- `infra/install/upgrade.py`
- `infra/systemd/atlas-api.service`
- `infra/systemd/atlas-worker.service`
