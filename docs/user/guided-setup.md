# Set up your first Site

After [secure first run](../deployment/installation.md#4-first-run-browser-experience),
sign in and choose **Start guided setup** from the Dashboard. You can also
choose **Set up manually** and return later. The first-install invitation is
personal. Progress is shared by authorized managers of that Site. Existing
Sites can start voluntarily from the Dashboard. Atlas must enable Guided setup
and your account needs Site management access. Each action also checks the
permissions for the records it reads or changes.

See the [Dashboard screenshot](../screenshots.md#dashboard) for the setup entry
point and the [guided setup screenshot](../screenshots.md#guided-setup) for the
Site summary at the final stage.

| Stage | What to do and what Atlas saves |
| --- | --- |
| **1. Environment** | Choose or create an authorized Customer and Site. Pick **Homelab** for a suggested starter catalogue or **Blank** for manual modelling. Confirm the environment before continuing. |
| **2. Capabilities** | In Homelab, review suggested Business Functions and their Standard and Extended Services. Choose what you operate, edit names, descriptions and classifications, then use **Review selection** and **Apply capabilities**. Applying explicitly creates the selected records and Supports links. Use **Skip capabilities** if you prefer to create them later. Blank starts without an import selection. |
| **3. Add Integrations** | Review the Site's existing integrations or add one. A global package administrator can resolve mappings and activate a supported Connector. Use the shared form to test the connection and choose **Save & discover**. A saved connection remains available if discovery cannot start. **Continue without integrations** is available. See [configure a Connector](../deployment/connectors.md). |
| **4. Discovery Review** | Check run status and inspect proposed Assets, Networks and associated records. Review the selected inventory, then confirm the exact changes. Address identity and lifecycle exceptions individually. Acknowledge outstanding work or choose **Skip Discovery Review** if you want to return later. See [inventory review](../admin/guided-discovery-review.md). |
| **5. Link Services** | Select a visible Customer-wide or Site Service, select Assets at this Site and confirm **Add selected Assets**. Atlas saves each confirmed mapping immediately. Remove a mapping explicitly if needed. Mappings at other Sites are read-only in this step. Add or refine dependency effects on the Service afterwards. |
| **6. Review & Ready** | Review the saved stage decisions and current Site information. Follow suggested actions for outstanding proposals, unmapped Services, Integration issues and required Knowledge Gaps. Select **Continue to Showcase** when ready to move on. Open issues can remain. |
| **7. Showcase** | Explore the current Site summary of Business Functions, Services, Assets, Networks and connections. Open the Knowledge Graph, Topology or an availability preview from the available actions. Use **Finish setup & explore Atlas** to record completion. The separate Topology Showcase offers PNG export. |

**Save & exit** keeps saved progress and drafts. **Resume** reloads the current
Site state. Unsubmitted checkboxes in Link Services clear when you leave the
step. If a mapping result is uncertain, use **Check current mappings** before
retrying. If another manager changed the same setup, reload saved progress and
review it before continuing.

Finishing does not approve outstanding proposals or attest to readiness. A Site
manager can reopen a completed setup through **Guided setup** at the Dashboard
heading. Continue with the [operational modelling guide](operational-model.md)
and the [maintenance checklist](operational-model.md#homelab-maintenance-checklist).
