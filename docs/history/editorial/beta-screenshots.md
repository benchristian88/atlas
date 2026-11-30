# Public beta screenshot capture plan

Capture these from a running Atlas installation on the reviewed beta build.
Use a dedicated demonstration Customer and Site with fictional infrastructure.
Build its records through the normal UI and use the same names throughout the
documentation. Record the build ID, theme and viewport with the capture set.

## Existing image review

| Assets | Disposition |
| --- | --- |
| `integrations-overview.png`, `connector-catalogue.png`, `add-proxmox-wizard.png`, `integration-detail.png`, `runtime-settings.png` | Historical integration design mockups at 508×318. Retain for design context. Capture current Configured, Catalogue, configuration, detail and Runtime pages from the reviewed build. |
| `onboarding.png`, `discovery-run.png` | Earlier integration-era images at 1672×941. Replace for public use with the current seven-stage Guided setup and Discovery run and review screens. |
| Ourplace.Team's `atlas-impact-overview.png` and `atlas-impact-service-operations.png` | The site identifies these as concept images. Replace them with reviewed current-build captures when Ourplace.Team refreshes the product page. |
| Web branding lockups, icons and favicons | Brand assets. They do not illustrate current application workflows. |

Atlas's seven original images are preserved as
[integration design evidence](../integrations/assets/). None is selected
for the current product guides.

## Capture in this order

| Priority | Capture | Show |
| --- | --- | --- |
| P0 | README hero and graph | Knowledge Graph in a populated demo Site, with one Function, a few related Services and their Asset providers. Keep the inspector and scope visible. |
| P0 | Secure first run and Dashboard welcome | Capture the new-versus-restore choice after authorization, then the signed-in Guided setup invitation. Keep setup codes, passwords and account identifiers outside the frame. |
| P0 | Guided setup | Capture each of the seven stages with a consistent demo Site. Include Homelab capability review, Resolve mappings, discovery confirmation, a Service mapping, outstanding work in Review & Ready, and the Finish action. |
| P0 | Dependency preview | Show a selected DNS resolver as the scenario target, an alternative provider and the explanation path. Capture the Service's corresponding Any one is sufficient group. |
| P1 | Inventory and topology | Capture Asset detail with Interfaces and assigned Network, one topology view that explains hosting or VLANs, and the actual Showcase PNG export from the demo Site. |
| P1 | Connector and discovery | Capture Catalogue and required mappings, a saved sanitized Proxmox Integration, one Discovery run with coverage and counts, proposed inventory acceptance and an individual identity review. |
| P1 | Completeness | Capture a visible Knowledge Gap and its linked Asset or Service, with a concise example of the information needed. |
| P2 | Administration and recovery | Capture scoped role assignment, managed reference data, a safe Audit Log view, MFA enabled status and Backup & Restore controls before any sensitive input. |
| P2 | Responsive coverage | Capture representative mobile-width Guided setup, graph inspector and discovery review views after verifying that key labels remain legible. |

Before reuse, inspect the full-resolution image and any export. Check for real
Customer and Site names, hostnames, IPs, VLANs or network layout, private URLs,
account details, notification overlays, audit payloads, source diagnostics,
setup codes, tokens, MFA QR codes and recovery codes. Recapture from safe
demo data if anything private appears. Publish only reviewed PNGs with useful
alt text. Keep credentials and actual backup files out of all captures.

No current-build screenshots were captured as part of this editorial work.
