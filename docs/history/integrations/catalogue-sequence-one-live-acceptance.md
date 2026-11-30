# Official Catalogue sequence-one acceptance evidence

See [current Catalogue operations](../../deployment/catalogue2.md) for normal
Atlas use. This record documents the original sequence-one checkpoint.

## Historical sequence-one live acceptance record

On **25 October 2026, 11:20 NZDT**, the opt-in anonymous read-only GitHub acceptance
using an empty disposable PostgreSQL 17 database and the existing refresh API
accepted sequence **1**, digest
`55533ca67e7e9a14f82961e0a8c34ad78e2596049b3db02fde787494e3975afd`.
Both actual pinned verifier profiles passed; the immutable release, original
selection/build sources and all public observations were checked. The following
full live unchanged attempt hit `source_rate_limited`; **live unchanged acceptance
was not completed**. Deterministic genuine-crypto API tests verify unchanged
acceptance without duplicate revisions.

The disposable PostgreSQL server was restarted. Reopened state retained the exact
revision/evidence; both retained signatures reverified offline. The status API
returned the accepted sequence/digest and non-installable metadata. A simulated
later source failure preserved that state and the original confirmation time.
No production data, GitHub credentials, mutations, workflows or connector packages
were used. The source reads were subsequently reduced to avoid redundant immutable
metadata rereads while retaining final pointer/release confirmation.

## Validation and next increments

From `apps/api`, with an **empty disposable** `atlas_b13_*` or `atlas_test_*`
database in `ATLAS_TEST_DATABASE_URL` and private temporary `ATLAS_STATE_DIR`:

```bash
python -m scripts.accept_official_catalogue --allow-live-github --disposable-database
```

The harness refuses nonempty databases, migrates, invokes existing refresh/status
APIs, controls cooldown only in this disposable environment, repeats full refresh,
reopens connections and simulates later unavailability. It reports
`milestone_accepted` separately from `complete_live_acceptance` and exits nonzero
if the second live verification fails. Anonymous provider limits can prevent the
second verification; no cached-evidence shortcut or token fallback is allowed.

Later sequences use the approved stronger publication evidence/archive contract.
Current approval records, the existing immutable Proxmox 0.2.2 package and pending
fresh deployment qualification are recorded in the [consumer approval record](catalogue2-consumer-approval.md).
Secure installation retains separate genuine package provenance/immutable identity,
runtime/SDK compatibility, current catalogue eligibility, explicit global
administrator authority and protected-store validation. Daily scheduling remains
later work. The historical acceptance harness above qualifies its original
sequence-one scenario; use the current operator sequence for a fresh deployment.
