# Building and qualifying a release

Release tooling is a maintainer workflow, separate from installation.

## Local dry run

From a clean committed release checkout:

```bash
python3 infra/release/release.py metadata --tag v0.9.0
python3 infra/release/release.py build --dry-run --tag v0.9.0 --output /tmp/atlas-release-check
python3 infra/release/release.py verify --require-committed --tag v0.9.0 --output /tmp/atlas-release-check
cd /tmp/atlas-release-check
sha256sum -c SHA256SUMS
```

Use the actual metadata version instead of the example. Output must be an empty
or new directory. For implementation acceptance before committing, add
`--worktree` to `build --dry-run` and omit `--require-committed` when verifying
that rehearsal. This includes reviewed paths from tracked and
unignored pending source files, records `source_state: working_tree` and a
source digest, and is rejected by publication verification. It does not pretend
that the working tree is the recorded base commit. No command above can publish.

Sorted USTAR entries, normalized owners/modes, commit timestamps and a zero-time
unnamed gzip header make package and manifest bytes deterministic for the same
selected source, version and commit with the same Python/zlib toolchain. A
working-tree dry run also records its actual selected-source digest. This proves
package reproducibility; native dependency builds and Docker images remain
outside the byte-for-byte claim because upstream image tags/wheels/toolchains
are external inputs.

## Deliberate publication

1. Change canonical metadata intentionally, review release/migration notes and
   merge the version commit into `dev` through the usual review process.
2. Run the full product release gates, dependency audit and local dry run. Use
   [the CI runbook](../testing/continuous-integration.md#required-merge-checks)
   to verify branch protections and the trusted merge check. Only tag reviewed
   commits containing the accepted release workflow and policy revisions.
   A tag selects its commit's workflow, so tagging a commit from before CI3
   could run the historical release pipeline. Use a `v*` tag creation rule
   limited to release operators and a separate rule blocking tag updates and
   deletions with no bypass.
3. An authorized operator creates and pushes exactly `v<version>` at the reviewed
   commit. This is the explicit release action; ordinary pushes cannot publish.
4. The release workflow requires full CI for its exact trigger SHA in the same
   run. That includes all three ordinary PostgreSQL shards and matching
   inventory digests, root security, frontend tests and production build,
   release and deployment integrity, I0 contracts and Alembic single-head
   validation. Qualification must return the same SHA before the build can
   start. The build verifies that the tag resolves to the checkout, matches
   metadata and is reachable from `dev`. It then verifies both committed
   packages, checksums and packaged Compose image builds before uploading assets.
5. Only the final job receives `contents: write`, on an official repository
   tag push with successful qualification and build results. It downloads the
   exact artifact ID from the build in the same run, reverifies provenance and
   checksums, and uses native `gh release create --verify-tag` with the
   metadata-derived prerelease flag. For `v0.9.0`, GitHub uses the reviewed
   [beta release notes](../releases/0.9.0-beta.md) from that exact checkout.
   Existing releases are refused.

The workflow uses immutable official Action SHA pins, read-only/default-empty
permissions, no persisted checkout credentials and no PR publication trigger.
`workflow_dispatch` runs full qualification on the selected checkout. It
uploads validated dry-run assets for review after qualification and packaging
succeed. Publication requires its own official tag-push run and a committed
source manifest. Qualification failure, cancellation, a missing result or a
skipped required job blocks asset upload and publication. Use the
[hosted pilot](../testing/continuous-integration.md#hosted-pilot-acceptance) to
accept the run on GitHub before relying on it for a release.

GitHub references: [release API](https://docs.github.com/en/rest/releases/releases),
[workflow permission syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax),
and [native release CLI](https://cli.github.com/manual/gh_release_create).
