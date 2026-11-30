# Keep Atlas knowledge current

Review the model after infrastructure changes, discovery runs and Service
maintenance. **Changes** records meaningful changes to knowledge. **Audit Log**
records administrative events. **Reconciliation** is where an authorized
operator decides whether observed evidence should change accepted knowledge.

## Review discovery

1. In **Operations → Discovery**, open the run and check state, coverage and
   safe diagnostics. A partial run can provide evidence while leaving parts of
   the inventory unobserved. Only complete successful coverage with the required
   comparison baseline can propose that an Asset is no longer observed.
2. In **Operations → Reconciliation**, review the source, proposed value and
   current accepted record. Accept a supported proposal, link an existing Asset
   when you have verified identity, or reject/defer according to the evidence.
   For new technical records, accept the owner Asset and applicable Network
   before accepting dependent Interfaces and relationships.
3. In Guided setup, use the [inventory review](../admin/guided-discovery-review.md)
   to approve eligible groups. Identity and lifecycle exceptions require
   individual review. Recheck the resulting record and its history.

Treat matching names, addresses and reused Proxmox guest IDs as clues.
If a retired guest slot is observed again, use **Identity review** to confirm
**Reactivate existing Asset** for the same guest, or **Accept as replacement**
for a different guest. Keep the case open when evidence is insufficient.
A source omission can open a review, and an operator can choose **Retire** for
an Asset that is genuinely out of service. Review the
[cross-source and identity procedures](../admin/cross-source-reconciliation.md)
and [retirement behaviour](../admin/asset-retirement.md) before deciding.

## Work through Knowledge Gaps

Open **Operations → Knowledge Gaps** and start with the high-priority, applicable
gaps in your Site. A gap indicates an unmet knowledge requirement, such as a
missing Service-to-Asset dependency or an incomplete Asset detail. Review its
reason and follow the link to the record. Enter the verified information or
relationship there, then check the updated result. Use the supported gap
dispositions where appropriate and before treating work as resolved.
The [Knowledge Gaps screenshot](../screenshots.md#knowledge-gaps) shows
examples of missing Network Interfaces.

An administrator can configure [Knowledge Profiles](../admin/knowledge-profiles.md)
for Assets and Services. Requirements should tell operators what information
is useful at a given level of criticality. Completeness describes how well
documented the record is. It does not verify availability, assurance or recovery
readiness. Business Functions can show supporting Service information without
receiving their own completeness score. Retired Assets stop contributing active
gaps and retain their gap history.

For a routine review, inspect failed discovery runs, resolve identity exceptions,
look at recent Changes and revisit gaps after updating any records. Check the
Knowledge Graph again after changing an important provider or requirement.
