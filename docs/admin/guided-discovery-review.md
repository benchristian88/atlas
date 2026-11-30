# Review discovered inventory during guided setup

Open **Discovery review** after configuring your integrations. Atlas shows
completed discovery work for the confirmed Site while other runs continue.
Review the counts for new Assets, associated technical facts, and exceptions.
The [Discovery Review screenshot](../screenshots.md#discovery-review) shows
a completed run with inventory groups selected for review.

1. Expand an Asset or shared Network group to inspect its proposed actions and
   observed values. An association shows the name and ID of its existing
   Asset. Use the inventory search and page controls to find more groups.
2. Clear any group you want to leave open. If a selected group depends on a
   deselected group, the confirmation reports the affected proposals.
3. To apply icon suggestions, enable **Apply matched icon suggestions to new
   Assets**. Clear **Apply this icon** for any suggestion you want to omit.
   A preview can be unavailable while the suggestion remains selectable.
4. Choose **Review and accept selected inventory**. Inspect the exact proposals,
   targets and approved icons, then choose **Confirm inventory acceptance**.
   That confirmation covers the selected groups across pages and their eligible
   dependencies. New arrivals are available for a later review.
5. Check the accepted, skipped and failed totals. Expand a result category
   to see which proposal changed or which prerequisite needs attention. Use
   **Needs review** to handle individual conflicts and lifecycle decisions.

If the response is interrupted, choose **Check inventory result** to read
the committed receipt. Use this check when Atlas cannot confirm the result
after the database connection closes. You can check again after signing in.
**Retry approved inventory** can resubmit the exact approval during the original session, up
to 30 minutes after Atlas issued it. After expiry, a new session, or a restore,
discard the retry and review and confirm the current inventory again.
A newer review is needed for changed proposals and failed prerequisites.
You can continue setup with open work and return later from the setup stages or
finish those decisions in Reconciliation.

Use PostgreSQL 17 or later for a supported Atlas installation, including
guided inventory acceptance.

[Guided onboarding architecture](../architecture/guided-onboarding.md#discovery-review-e1-e)
