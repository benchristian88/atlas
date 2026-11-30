# Build an operational model

Start with one thing people need to do and follow it down to the infrastructure.
A small, accurate model helps more during maintenance than a long inventory
with unexplained links. These examples use fictional names you can adapt to
your own Site.

| Record | Question it answers | Example |
| --- | --- | --- |
| Business Function | Why does this matter? | Preserve and share family photos |
| Service | What capability do people or systems rely on? | Photo Library, Web Access, Local DNS |
| Asset | How is it delivered here? | Photo VM, storage server, proxy container, DNS appliance |
| Interface and Network | How does an Asset connect? | Proxy interface attached to a server VLAN |

An application, VM or container can be an Asset. Create a separate Service
when you want to describe the capability it provides, independent of where it
runs. One Service can depend on several Assets, and one Asset can provide
several Services. A Business Function can have several supporting Services.
Give Services outcome-oriented descriptions. For example, “Resolve internal
names for household devices” stays useful after a DNS appliance is replaced.

## Create the records

1. Select the Customer and Site in the workspace. A single Customer and Site
   are enough for most homelabs. Use Customer-wide Services and Business
   Functions when the capability genuinely spans Sites. Assets belong to a
   Site. Networks may also be Customer-wide where authorized.
2. In **Knowledge → Business Functions**, choose **Add Business Function**.
   Give it a name and explain what someone can do because it exists. Add an
   owner label and criticality if they convey a useful decision.
3. In **Knowledge → Services**, choose **Add Service**. Name the capability,
   add its purpose, scope, Service Type and Criticality as applicable. On the
   Service detail page, expand **Link Business Function** under **Supports ·
   Business Functions** and link the Function.
4. In **Knowledge → Assets**, choose **Add asset** or review proposed Assets
   from discovery. Use a type that describes the deployed object and record
   the detail someone would need to identify it. Open **Relationships** on the
   Asset to add a typed link such as hosting, where appropriate.
5. Use **Add Asset dependency** or **Add Service dependency** on the Service
   to link a provider. On the detail page, use **Dependency impact** to
   describe the operational consequence. Choose **Unknown** when you cannot
   substantiate an effect. See [inventory and network modelling](inventory.md)
   and [availability previews](explore-and-analyse.md).

## Structural links and operational dependencies

A structural relationship records how two things are connected. A VM can be
hosted by a hypervisor, and an Interface can be attached to a Network.
An operational dependency records what a Service needs from a provider and
what happens when the relevant requirement cannot be met. The relationship
label and the Required checkbox alone do not infer an outage effect.

Use **All required** for providers that must each work, and **Any one is
sufficient** for interchangeable providers that can each meet the same need.
Keep unrelated needs in separate groups. Record an unavailable, degraded or
unknown effect based on the behaviour you can justify. Record optional
dependencies when they add meaningful context. Revisit the classification when
a fallback or operating procedure changes. Link Business Functions to show the
purpose of a Service. Atlas evaluates hypothetical Service consequences and
shows Function links as context.

## Worked examples

### Local DNS

Create the **Local DNS** Service and link the two resolver Assets that actually
answer clients. If either resolver can serve the required zones and clients have
been configured and verified to use both, use **Combine providers for the same
capability** and select **Any one is sufficient**. Set the effect of losing the
whole group to **Service unavailable** if there is no other path. Preview one
resolver as unavailable and examine the satisfied alternative in the explanation.
Verify each resolver has the zones and reachability you assumed. If a second
resolver holds only public DNS records, model the internal-name requirement
separately or leave the effect unknown until verified.

### Reverse proxy

Create **Web Access** and link the reverse proxy container as its provider.
Where all browser traffic uses that single proxy, record the loss of this
dependency as **Service unavailable**. If reaching the proxy by name requires
Local DNS, add that Service dependency and describe what a DNS failure would
mean for the access paths you model. Record the proxy container's hosting and
network attachment in Infrastructure Topology. To explore loss of the host,
record a justified direct Service dependency on the host where appropriate.
Atlas does not propagate a failure from host to container through hosting alone.

### Photo management

Link **Photo Library** to **Preserve and share family photos**. Record the photo
VM and live library storage as providers. If the application cannot serve the
library without both, put them in an **All required** group with an unavailable
effect. Model the role of **Web Access** separately. Its loss may mean degraded
access if a verified local route works, or unavailable access if the proxy is the
only supported route. Document that decision in the dependency description.
A backup destination belongs in the inventory, but it is not an alternate live
storage provider unless the running Service can actually use it interchangeably.
Preview storage and proxy loss separately, then inspect the dependency paths
and Function context.

## Homelab maintenance checklist

- [ ] Select the correct Site and model one Function and its most useful Services.
- [ ] Identify the actual provider Assets and record important Interface and
  Network details. Use descriptive names and consistent types.
- [ ] Verify each dependency's direction, requirement and effect. Confirm
  alternative providers are usable before modelling them as interchangeable.
- [ ] Preview loss of one provider and read the explanation, including unknowns.
- [ ] Review Knowledge Gaps, and record missing details in the source record.
- [ ] After a move or discovery run, review changes and identity exceptions.
  Update links and retire infrastructure deliberately. Revisit the model when
  the way you operate or recover the Service changes.

Continue with [inventory](inventory.md), [operational views](explore-and-analyse.md)
and [Knowledge Gaps](maintain-knowledge.md).
