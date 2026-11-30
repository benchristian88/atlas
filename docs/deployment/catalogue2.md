# Use the official Connector Catalogue

Atlas ships with an offline catalogue and verified bundled Proxmox VE 0.2.2.
Both distributions can activate the bundled version offline. Published Catalogue
sequence 2 ships as original provenance evidence. Its presence in a package does
not populate the instance's accepted official channel.

## Check publication status

1. Open **Integrations → Catalogue**. A global runtime-view grant exposes
   retained official status. Use a global `integration_runtime.manage` grant
   to check the channel or manage executable packages.
2. Choose **Check for catalogue updates** to explicitly contact the signed
   publication channel. Atlas verifies the authorized publisher and contiguous
   signed history. Opening or reloading the page only rereads stored information.
3. Read the accepted sequence and last successful confirmation. A failed check
   retains accepted history. Respect the next allowed check or rate-limit time
   shown by Atlas. A restored installation needs a fresh check before acting
   on a remote package.

## Install an eligible official package

Eligible Docker Compose installations can install an approved remote package.
Native/systemd can activate verified bundled or operator-staged content. In
either case, resolve the exact package version's required mappings first.
Select **Review installation** when offered and compare the version,
Catalogue identity and package digest before confirming. Atlas checks
currentness, trust, compatibility and dependent configuration at activation.
Withdrawn packages cannot be newly activated through ordinary Catalogue actions.
Refresh does not update installed packages automatically.

If Atlas reports stale selection, source unavailability, an unresolved mapping,
incompatible runtime or verification failure, address the reported cause and
select the package again. If the source is unavailable, a still-eligible bundled
package can be activated offline. Preserve signed bundles and retained history
during investigation.

See [Connector setup](connectors.md), [consumer trust and persistence](official-catalogue.md)
and [approved publication rules](../decisions/0018-catalogue-durable-publication-evidence.md).
The publisher's releases and Catalogue publication instructions belong to
[atlas-connectors](https://github.com/benchristian88/atlas-connectors).
