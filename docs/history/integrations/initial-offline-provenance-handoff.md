# Initial offline provenance handoff

This record preserves the original publication and qualification context. See
[current verifier deployment](../../deployment/attestation-verification.md) and
[Catalogue operations](../../deployment/catalogue2.md) for current guidance.

## Publication boundary and prerequisites for B1.3/B3

B1.3 now calls this unchanged verifier from its [bounded official consumer](../../deployment/official-catalogue.md).
Live retrieval and cryptographic verification were exercised on 21 October 2026;
promotion failed closed with `publication_not_immutable`. Durable trust foundations
and global manual-refresh/status APIs are present, but no live remote catalogue
is accepted. The [separate publication plan](b1-3-publication-plan.md)
is required before that gate can be implemented for an advancing current channel.

On 21 October 2026, GitHub's release API reported catalogue-v1
(release 416561696) and proxmox-v0.2.0 (416290807) as immutable: false.
The checked-in connector workflows attest builds in connector-release and upload
candidate artifacts; neither publishes releases. Their environment reference
does not prove environment reviewer rules, tag protection or later human approval.

| Guarantee | Evidence / remaining gate |
| --- | --- |
| Artifact bytes and signer/source identity | Cryptographically enforced by B1.2 |
| Numeric repository/owner identity | Independently checked API identity plus authenticated certificate extensions |
| Subject filename | Signed workflow assertion checked against expected name |
| Release ID / release-asset ID | API/catalogue metadata; absent from these build attestations |
| Release approval | Not established by build provenance; publication-side control needed |
| Immutable historical releases/snapshots | Not provided by the two existing mutable releases |
| Current-catalogue pointer/freshness | Not part of provenance; B1.3 retrieval/acceptance and later freshness policy |
| Installation/execution authority | Existing gates remain; B3 must add authenticated package eligibility |

Before B1.3/B3 production remote acceptance, the operator must establish and audit
immutable versioned package releases and immutable historical catalogue snapshots.
Use a separate mutable discovery pointer to the newest immutable snapshot;
catalogue-v1 cannot simultaneously be an immutable release and a mutable asset
container. Preserve sequence-1 bytes/evidence without silently replacing them.

Publication recommendation (not applied): require protected main reviews and
protected release tags; protect connector-release with explicit reviewers;
restrict catalogue preparation to main; keep signing workflows pinned/reviewed.
Publish an approved candidate into a draft versioned release, verify each exact
asset against its build attestation, then publish with GitHub release immutability
enabled. Verify immutable=true and the resulting release/asset identities before
updating a separate current pointer. Record approval separately from the build
claim. Generalize the connector release workflow's current Proxmox-only trigger
and tag validation deliberately when future connectors are published. Atlas's
verifier already uses generic IDs; it needs no vendor exception.

No repository settings, workflow publication behavior, releases or tags were
changed. Existing source attestation identities remain compatible.

## Frozen acceptance and handoff

The [fixture record](../../../apps/api/tests/fixtures/official_catalogue/README.md)
documents genuine sequence 1 and package evidence. To test an independently
obtained Proxmox 0.2.0 package without installing or executing it:

~~~bash
PYTHONPATH=apps/api python infra/ci/verify-official-fixtures.py --package /absolute/path/proxmox-0.2.0.tar.gz
~~~

This opt-in script has no network access and requires the expected frozen digest.
Package bytes are not committed. The normal suite requires the real CLI for the
catalogue positive case and cryptographic tampering failures. Policy-unit tests
alter actual verified output only to test rejection, never to fabricate success.

B1.3 must retain original bytes, structurally validate them, call verify_catalogue,
bind evidence to those same bytes and subject, then apply durable monotonic
sequence acceptance transactionally. Equal sequence with changed content,
rollback, absence versus withdrawal, refresh time and publication authority
need explicit treatment. Do not treat a mutable returned document dictionary as
authenticated state. B3 must separately call verify_package for executable bytes.
Neither evidence type grants tenant access or bypasses administrator approval.
