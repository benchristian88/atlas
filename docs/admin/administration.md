# Administration

Use administration to define who can act, where they can act and which
reference data people use to describe the environment. Review those decisions
as the inventory grows.

## Accounts and access

The API authorizes operations through explicit permissions and separate global,
Customer or Site assignments. The header context narrows the current workspace.

Under **System → Organisation**, authorized administrators manage Users,
Roles & permissions, Customers and Sites. Built-in role definitions are protected.
Atlas blocks removing or disabling the final usable global Master Administrator.
Passwords and MFA secrets are never readable through administration.

1. Confirm the Customer and Site are in place before assigning operational access.
2. In **Users**, create or select the named account. Under **Roles & permissions**,
   inspect the permissions in the role you intend to grant.
3. Assign a role at the narrowest suitable scope. A Site assignment covers that
   Site. A Customer assignment covers the Customer and its Sites. Global grants
   serve instance-wide duties like executable package management.
4. Verify what the account can see and do in an authorized workspace. Confirm
   that it cannot access an unrelated Site. Retain a usable global Master
   Administrator for instance recovery.

Customers and Sites can be deleted when unused. Deletion retains creation and
deletion audit snapshots. Other records or retained history can prevent deletion,
including access assignments and history retained after a Service or Business
Function is deleted. The refusal gives one explanation without identifying
dependencies the operator might not be allowed to read. Use **Edit → Status →
Inactive** to stop using a record while preserving its dependencies and history;
Inactive does not make a used record deletable. A disabled Delete action explains
missing permission. A refused deletion keeps the loaded rows and shows an action
error rather than reporting a failed table load.

## Configure reference data deliberately

Start with the types already available under **System → Reference Data**.
Add a type when operators need to classify, filter or apply requirements
consistently across multiple records. Use custom fields for specific structured
information that people can reliably maintain.

- Define Asset Types for deployed objects and Service Types for the capability
  they deliver. Apply Criticality levels consistently across Services. Review
  rank and threshold changes because they can change which gaps apply. See
  [Asset Types](asset-types.md), [Asset Categories](asset-categories.md) and
  [Service Types and Criticality](service-types-and-criticality.md).
- Set Relationship Types to match the intended endpoints and direction.
  Use [Topology Positions](topology-positions.md) for presentation.
  See [Relationship Types](relationship-types.md).
- Use [Knowledge Profiles](knowledge-profiles.md) for essential information
  such as a documented Service provider or a required management Interface IP.
  Test a changed rule on representative records before broadening it.
- Review existing uses, mappings and gaps before editing or deactivating a
  definition. Deactivate used definitions when you want to preserve history
  without offering them for new work. Check required Connector mappings before
  changing endpoint rules or type activity.

## Instance settings and audit

Global System Settings administrators manage session lifetime and can see the
installed version in the navigation footer when available. The Updates card
shows installed version, channel, build and installation method, checks release
availability and links to manual upgrade guidance. About opens the page with a
product overview, licence and project links. Global Master Administrators can
use encrypted Backup & Restore. See [backup/restore](../deployment/backup-restore.md)
and [upgrades](../deployment/upgrades.md).

**System → Audit Log** is read-only and permission-filtered. Use **Previous**
and **Next** below the table to browse up to 30 events per page, newest first.
The count above the table is for the current page, and the footer shows
the position of those events among the matches.
Applying or clearing filters, or changing the workspace customer or site,
returns to the first page. Expand an event to see its recorded details and
identifiers.

**Changes** presents meaningful knowledge changes separately. Account preferences,
password changes, appearance and optional MFA are under **My profile**. See
[local MFA](../deployment/mfa.md) and
[authentication/access architecture](../architecture/authentication-and-access-control.md).
