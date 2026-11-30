# Explore your infrastructure and preview dependency effects

| View | Use it to answer |
| --- | --- |
| **Knowledge Graph** | Which Business Functions, Services and Assets are connected through accepted knowledge? |
| **Topology** | Where are Assets hosted, and how are their Interfaces and Networks connected? |
| **Preview unavailable** | What Service consequences follow from the rules I recorded if this one provider becomes unavailable? |
| **Showcase** | Can I present the Site's topology as a readable, shareable poster? |

## Explore the model

Open **Knowledge → Knowledge Graph** and start with **Overview**, or select
**Focus** to follow relationships around one record. Inspect a node, follow its
detail link and check which relationship filters are active. Focus depth counts
relationship hops. Structural Asset relationships are hidden by default.
See [graph navigation and filters](../admin/knowledge-graph.md) and
the [Knowledge Graph screenshot](../screenshots.md#knowledge-graph).

Use **Knowledge → Topology** for hosting, VLANs, Network membership and technical
paths. Choose the Site and use the available view, search and filters to locate
an Asset. Inspect the recorded Interfaces before drawing conclusions about a
displayed connection. See [Infrastructure Topology controls](../admin/infrastructure-topology.md)
and the [Topology Overview screenshot](../screenshots.md#infrastructure-topology).

For a shareable picture, select a Site and open **Topology → Showcase**. Check
the poster and use **Export PNG** when available. If the Site cannot be composed
readably, Atlas reports an incomplete Showcase and withholds export. Check the
visible names and relationships before sharing. See [Showcase](../admin/showcase.md)
and the [example Showcase export](../screenshots.md#showcase).

## Preview one unavailable provider

1. Select a non-retired Asset or active Service and choose **Preview unavailable**
   in Knowledge Graph, or start from its detail page.
2. Check the named scenario target. Read the derived Service state and expand
   the reason to see the provider states, dependency group and supporting path.
3. Check whether an independent dependency or a missing effect changes the
   conclusion. An available alternative can satisfy its own group while a
   different requirement remains unsatisfied.
4. Use **Exit analysis** in the graph to return to the recorded relationships.
   If the result is surprising, inspect the configured dependency and its
   evidence before editing it.

The preview assumes other providers are available unless this scenario derives
a change. It uses current accepted dependencies visible within your permissions
and workspace. Unconfirmed effects stay unknown. Limits on graph acquisition or
explanations can make results incomplete, which Atlas indicates. The preview
leaves accepted knowledge unchanged. It does not evaluate Business Function
outages, propagate Asset-to-Asset failures, prove recovery, or measure live
health. See the [worked examples](operational-model.md#worked-examples),
[analysis rules and limits](../architecture/dependency-analysis.md) and the
[Impact Analysis screenshot](../screenshots.md#impact-analysis).
