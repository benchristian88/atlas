# Install a Connector and discover a Site

Atlas ships the verified Proxmox VE 0.2.2 Connector for Test Connection and
read-only discovery. The Docker + Compose and UniFi Network cards describe
planned Connectors. The local SDK and runtime are installed with Atlas.
Connector operators do not need to install Python packages or Ansible collections.

## Activate a package

The [Connector Catalogue screenshot](../screenshots.md#connector-catalogue)
shows the installed Proxmox package and its **Resolve mappings** action.

1. Open **Connections → Integrations → Runtime** and check that the service is
   healthy. This view requires a global runtime viewing grant.
2. In **Integrations → Catalogue** or **Guided setup → Add Integrations**, open
   the Proxmox card. Instance-wide package activation and taxonomy mappings
   require a global `integration_runtime.manage` grant.
3. If the card shows **Resolve mappings**, map each required Asset or relationship
   class to an existing active Atlas Asset Type or Relationship Type.
   Check the proposed direction and supported endpoints for relationship types.
   Atlas suggests only exact stable-key matches. Review every required mapping
   and save explicit choices, then return to the card. Mappings are specific to
   the Connector version and apply across the instance.
4. Install the verified bundled package. Both distribution methods can activate
   this pre-staged package offline. To use an eligible official download, first
   choose **Check for catalogue updates**, then review and approve the exact
   package. Remote package installation through Atlas is available for eligible
   Docker Compose deployments. Native uses bundled or operator-staged packages.
   See the [official Catalogue operator guide](catalogue2.md).

One version is active per Connector. Installation or refresh does not
automatically switch a version. Enabled and disabled configured connections
can both block package removal. Removing a package does not remove accepted
knowledge or run history.

## Configure and test the connection

The [Integrations screenshot](../screenshots.md#integrations) shows a saved
Proxmox connection on the **Configured** tab.

1. Choose **Add integration**, then select the installed Connector and
   authorized Customer and Site. A scoped `integrations.manage` grant is
   needed to save configuration. Running tests or discovery also requires
   `integrations.run` in that scope.
2. Enter the HTTPS Proxmox endpoint, a dedicated read-only API token and the
   inventory scopes you intend to collect. Use verified TLS. For a
   self-signed certificate, obtain and verify its SHA-256 fingerprint through
   a trusted channel and select fingerprint verification. Keep the token and
   endpoint details out of screenshots and support material.
3. Choose **Test Connection** and check the connection and source compatibility
   result. The test produces no inventory. A usable connection still needs the
   source grants and selected scopes required for discovery. See the
   [Proxmox source permissions](https://github.com/benchristian88/atlas-connectors/blob/main/connectors/proxmox/docs/permissions.md).
4. Save the Integration. Outside Guided setup, inspect whether the initial run
   was queued and use **Run Now** when needed. In Guided setup, select
   **Save & discover**. If the save succeeds but discovery cannot start,
   inspect the saved connection and retry from there.

Token identity and secret are write-only. Use **Replace credentials** or
**Clear credentials** deliberately. Disabling retains configuration and
credentials. Removing an Integration retires the connection, destroys its
live credentials and retains provenance and history.

## Review results and schedule later runs

Open the run from **Operations → Discovery** or the Integration's run history.
Check coverage, warnings, diagnostics and the proposals ready for review.
Review and accept eligible records in [Reconciliation or Guided setup](../user/maintain-knowledge.md#review-discovery).
Configure a fixed schedule only after review confirms that the selected
coverage is useful. See [discovery runs and recovery](discovery-runs.md) for
permissions, cadence, diagnostics and cancellation.

If the source is unreachable, check **Integrations → Runtime**, source routing
from the isolated runtime, TLS and the token's effective permissions. See
[runtime deployment](integration-runtime.md). The Proxmox implementation has
retained qualification evidence for Proxmox VE 9.2.11. See the
[beta compatibility and qualification limits](../releases/0.9.0-beta.md).

Atlas documents installation and operation of Connectors. Publisher assets,
release instructions and source-specific development live in
[atlas-connectors](https://github.com/benchristian88/atlas-connectors), including
[Catalogue maintenance](https://github.com/benchristian88/atlas-connectors/tree/main/catalogue).
Connector authoring contracts and examples live in
[atlas-connector-sdk](https://github.com/benchristian88/atlas-connector-sdk).
