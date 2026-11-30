# Maintain Assets, Networks and Interfaces

Inventory should let another operator identify an object and understand where
it runs or connects. Start with the records that support a Service or matter
during troubleshooting.

The [Asset detail screenshot](../screenshots.md#asset-detail) shows where
to find completeness, recorded details and network assignments.

1. Select the correct Customer and Site. In **Knowledge → Assets**, choose
   **Add asset**, select an active Asset Type and enter a recognisable name.
   Add known operational details and applicable custom fields. Use the Asset
   detail page to inspect current facts, changes and available source links.
2. In **Knowledge → Networks**, add the logical network with its name and
   known CIDR, VLAN or purpose. Follow the [Network rules](../admin/networks.md)
   for scope, VLAN IDs and assignment.
3. Open the Asset, add its Interface and select the Network if known. Record
   Interface addresses and set the primary flag where appropriate. Enter new
   addresses on Interfaces. A legacy Asset management IP is a display fallback
   when no appropriate management Interface address is available.
4. In **Relationships** on the Asset, choose **Add relationship**, select the
   correct endpoint and type, and check the direction before saving. The same
   Customer and Site are required for Asset-to-Asset relationships. Use a
   hosting relationship for hosting and an Interface for network membership.
5. Open **Topology** to check the resulting view. If the grouping is misleading,
   check the recorded relationship, Interface and managed type before changing
   the display. See [Infrastructure Topology](../admin/infrastructure-topology.md).

Manage icons, categories and types through the applicable
[Asset icon](../admin/asset-icons.md), [Asset category](../admin/asset-categories.md)
and [Asset type](../admin/asset-types.md) guides. For operational requirements,
create Service dependencies using the [modelling guide](operational-model.md).

If discovery proposes an object you already entered, inspect the existing
record and [review the identity or source link](maintain-knowledge.md#review-discovery)
before accepting a new Asset. Use the [retirement workflow](../admin/asset-retirement.md)
when the infrastructure goes out of service. The current inventory hides
retired Assets by default and keeps their details and recorded history.
