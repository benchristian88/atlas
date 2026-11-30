# Atlas Impact screenshot gallery

These captures show a working homelab in a pre-release development build.
The version displayed in the application captures is 0.1.0. Select any image
to open it at full resolution.

## Dashboard

[![Dashboard with inventory totals, a Business Function-to-Asset overview, and a panel of items needing attention](assets/screenshots/01-dashboard.png)](assets/screenshots/01-dashboard.png)

Start with the recorded inventory, then use **Knowledge attention** to find
unknown dependency effects and outstanding gaps.

## Knowledge Graph

[![Three graph columns connect Business Functions to Services and Assets, including the DNS Service and its AdGuard Home providers](assets/screenshots/02-knowledge-graph.png)](assets/screenshots/02-knowledge-graph.png)

Trace how Business Functions are supported by Services and the infrastructure
that provides them. See [how to explore the model](user/explore-and-analyse.md#explore-the-model).

## Impact Analysis

[![A scenario marks one AdGuard Home Asset unavailable while DNS stays unaffected and a second provider remains in the dependency group](assets/screenshots/03-impact-analysis.png)](assets/screenshots/03-impact-analysis.png)

In this hypothetical scenario, DNS remains unaffected because the recorded
provider group requires only one available member. See
[how to preview one unavailable provider](user/explore-and-analyse.md#preview-one-unavailable-provider).

## Infrastructure Topology

[![Topology Overview with counts for Assets, Networks and Interfaces, plus a list of recorded VLANs and subnets](assets/screenshots/04-infrastructure-topology.png)](assets/screenshots/04-infrastructure-topology.png)

Use the Overview to check what is recorded for a Site before exploring
[hosting, network membership and connectivity](admin/infrastructure-topology.md).

## Showcase

[![Exported homelab poster branches from a gateway through switches and hosts to groups of applications](assets/screenshots/05-showcase.png)](assets/screenshots/05-showcase.png)

Export a Site's topology as a PNG for a handover or a shared reference.
See [Showcase and its export controls](admin/showcase.md).

## Asset detail

[![AdGuard Home Asset record showing knowledge completeness, a dependency preview button and its primary interface assigned to a VLAN](assets/screenshots/06-asset-detail.png)](assets/screenshots/06-asset-detail.png)

Inspect one Asset's recorded details, completeness and network assignments.
See [how to maintain Assets, Networks and Interfaces](user/inventory.md).

## Knowledge Gaps

[![Open Knowledge Gap cards flag missing Network Interfaces and offer actions to provide information, defer or record an exception](assets/screenshots/07-knowledge-gaps.png)](assets/screenshots/07-knowledge-gaps.png)

Use the priority and next step on each gap to decide what information to
record first. See [how to work through Knowledge Gaps](user/maintain-knowledge.md#work-through-knowledge-gaps).

## Integrations

[![The Configured tab lists a Proxmox Cluster connection scoped to the homelab and shows a healthy runtime](assets/screenshots/08-integrations.png)](assets/screenshots/08-integrations.png)

Check which integrations are configured for your workspace and whether the
local runtime is healthy. See [how to configure and test a connection](deployment/connectors.md#configure-and-test-the-connection).

## Connector Catalogue

[![The Catalogue shows Proxmox VE as installed and verified, alongside planned Docker plus Compose and UniFi Network connectors](assets/screenshots/09-connector-catalogue.png)](assets/screenshots/09-connector-catalogue.png)

Review package status and required mappings before configuring a connection.
See [how to activate a Connector package](deployment/connectors.md#activate-a-package).

## Discovery Review

[![Guided setup shows a completed Proxmox discovery run, counts for proposed Assets and associated facts, and selected inventory groups](assets/screenshots/10-discovery-review.png)](assets/screenshots/10-discovery-review.png)

Inspect and select proposed inventory before confirming the exact changes to
accept. See [how to review discovered inventory](admin/guided-discovery-review.md).

## Guided setup

[![The final guided setup stage shows completed and skipped stages alongside a summary of the Site’s Business Functions, Services and infrastructure](assets/screenshots/11-guided-setup.png)](assets/screenshots/11-guided-setup.png)

The final stage summarises the Site's recorded capabilities and infrastructure
after setup. See [the seven stages of guided setup](user/guided-setup.md).
