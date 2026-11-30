# Administer knowledge profiles

Open **System → Reference Data → Asset Types**, then select **Configure** in the Knowledge profile column. The profile shows global requirements and rules anchored to that database-defined Asset Type.

Use **Add requirement** to choose a level, severity, and structured rule. Asset Types, Relationship Types, and Custom Field Definitions are loaded from Atlas; administrators never paste internal UUIDs. A requirement may be required, conditional, or recommended. Severity expresses operational impact independently of that level.

Typical starter profiles are policy examples, not built-in type-name logic:

- Global: name/type/tenancy are already core identity; consider description or purpose as recommended.
- Workload: require a selected outgoing hosting relationship; recommend an IP; use a bounded one-of rule for interface versus an explicit host-networking custom-field state.
- Compute host: require a management interface and optionally a management IP; recommend a physical network connection.
- Switch: require an uplink unless a selected network-role custom field is `root` or `core`; recommend model, firmware, location, and management IP.
- Firewall/router: require a management interface, select appropriate internal/WAN relationships, and recommend backup/configuration knowledge.

Rules reference stable record IDs, so renaming display names is safe. Atlas
blocks deletion of referenced definitions. Deactivating a rule reference marks
affected configuration invalid. Correct the reference or deactivate the
requirement.

Use **Deactivate** to remove a requirement from current assessment and keep its
gap history. Atlas supersedes open, deferred and excepted gaps and updates
completeness across the affected profile. **Reactivate** checks current
knowledge and opens a fresh gap only where an applicable requirement still
fails. Previous assignments, deferrals and exceptions stay in history.

Custom requirements with no gap history can be deleted. Atlas protects system
requirements and requirements with retained gap history. Deactivate those
requirements to remove them from current assessment.

Gap actions live on Asset detail and the Operations **Knowledge Gaps** page:

- Provide information opens the relevant asset editor.
- Defer records a reason and optional review time.
- Exception records a justified decision and optional expiry.
- Reopen removes the active waiver and evaluates again.

See the [Knowledge Gaps screenshot](../screenshots.md#knowledge-gaps) for
examples of how Interface requirements appear to operators.

Exceptions should document reality, not conceal unknowns. Prefer providing the missing field, interface, relationship, or sourced assertion when it is available.

IP addresses belong to Asset Interfaces. For IP completeness, choose **Interface
has an IP address**. New Asset-field requirements do not offer an IP field.
Existing legacy IP requirements remain editable with a deprecated label so their
meaning is preserved until an administrator deliberately replaces them.
