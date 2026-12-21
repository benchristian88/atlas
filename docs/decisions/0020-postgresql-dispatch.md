# 0020 — Poll PostgreSQL for discovery without Redis

Status: **Proposed** · Experimental branch only · 22 December 2026

## Decision under review

Keep the existing PostgreSQL scan, worker and isolated runtime. Remove dispatch
hints, the Redis client and service dependency, and restore-time Redis access.
Keep the five-second wait between passes. No schema, API, UI, authorization,
connector protocol or archive change is proposed.

[ADR 0003](0003-runtime-neutral-integrations.md) assigned dispatch, overlap and
retry to the worker and Redis. Integration specification v1.3 decision Z
also chose the existing worker and Redis. Commit `3cd0433` implemented bounded
hints. Neither that choice nor the current reader demonstrates a requirement
for broker delivery. Restore invalidation came from `88eee3c`. We found no
historical performance measurement justifying Redis. This proposal would
change only the dispatch infrastructure portion of those decisions if approved.
It supersedes nothing. The isolation obligations of [0014](0014-local-release-acceptance.md)
and [0015](0015-local-release-execution-authority.md) remain in force.

## Why the experiment is small

The API and scheduler commit intent before pushing a hint. Each worker pops
and discards up to 32 values before the same database queries, even when the
list is empty. No reader blocks on the list. A push cannot wake a sleeping
worker. Removing the list leaves the existing admission locks, unique active
run constraint, dispatch state machine, run-scoped ingestion authority and
receipt replay checks in charge. A committed job can still expire or fail.
An interrupted start can remain ambiguous until reconciliation. There is no
general exactly-once guarantee for external side effects.

Retaining Redis preserves the installed architecture but keeps a startup
dependency and a database-wide flush on restore. Substituting Valkey retains
the same operational work. A broker or PostgreSQL notifications could help if
a future latency requirement demands immediate wakeup. Either would require
separate failure and reconnect semantics alongside a durable scan. No measured
result here warrants that complexity.

## Evidence and consequences

The [qualification report](../history/validation/l3-2a-redis-removal.md)
records the baseline, paths, measurements, failures, reruns and remaining gates.
Two workers racing on one committed run produced one runtime start. Recovery
and rollback preserved job identity. Idle passes issued four observed SQL
statements on each version. Median warm dispatch throughput was 22.15 versus
22.32 starts/s with a simulated runtime. The five-second wait still dominates
light-load responsiveness. Neither improvement nor sustained-load equivalence
is established.

A new deployment omits one image, service, volume, health check and Python
package. Restore loses the ability to flush unrelated keys. PostgreSQL remains
a required dependency. Long passes, backlog, oldest-first recovery limits,
contention and transient database failure can delay work. Monitoring should
use pending age, attempts, failed runs and worker logs. External monitors of
the old list will no longer see activity. Retained legacy infrastructure
continues to incur its original costs and exposure until separately retired.

## Isolated upgrade and rollback procedure

1. Use a disposable clone. Record exact application revisions, PostgreSQL major
   and schema head, Compose project and overrides or native units and package
   paths. Protect the original env files including worker settings, keys,
   connector store, runtime control material, state and volumes. Make and
   verify an encrypted backup. Inventory Redis ownership and any shared users.
2. Keep the old release available. Drain traffic and settle runtime activity.
   Check the candidate configuration and PostgreSQL identity before switching
   writers. Never run both sets of schedulers intentionally during cutover.
   Retain the original protected file including any obsolete `REDIS_URL`.
   Inspect custom overrides for stale services, dependencies or secret mounts.
3. For Compose, keep project and volume identities, disable orphan cleanup
   and use the candidate upgrade helper. Leave an orphaned Redis container
   and its volume alone. For native, install matching application code, units
   and filtered worker environment together. Do not change host Redis services
   or packages. Verify health, authenticated access, run IDs and schedules.
4. To reverse this experiment at the same schema head, quiesce candidate
   writers and return to the original images or code, dependencies, units,
   worker environment, project and protected configuration. Confirm the
   original dedicated Redis endpoint is available and unchanged. Start the
   original stack against the **current** PostgreSQL state. Compare completed
   IDs, pending claims, receipt counts and connector access. Do not replay
   hints or restore a pre-upgrade dump over new work.
5. Keep traffic closed if identity, secrets, schema or ownership cannot be
   verified. Rollback requires no archive restore. The original restore path
   can flush an entire logical Redis database. Never use that path against
   shared Redis. Never prune volumes or remove packages as part of rollback.

## Recommendation

**Conditional pass.** Continue isolated Linux qualification. Require real
Compose and native install, upgrade, restart, restore and rollback drills with
volume and secret checks, the privileged security suites and a sustained
representative load comparison before approval. Keep the accepted architecture
and released installation instructions in force until a separate decision.
