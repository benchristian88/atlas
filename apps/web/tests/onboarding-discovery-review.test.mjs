import test from "node:test";
import assert from "node:assert/strict";
import {
  discoveryReviewPath, emptyReviewFilters, readUncertainReview, requiresReviewAcknowledgement,
  inventorySelection, sameReviewedProposal,
} from "../lib/onboarding-discovery-review.mjs";
import { decisionRequest } from "../lib/reconciliation-decisions.mjs";

test("review filters and recovery status IDs retain a bounded request", () => {
  const url = new URL(discoveryReviewPath({ search: "a & b", source: "integration-a",
    category: "inferred_relationship", offset: 40 }, ["first", "second"]), "https://atlas.test");
  assert.equal(url.pathname, "/reconciliation-entities/discovery-review/inventory");
  assert.equal(url.searchParams.get("limit"), "40");
  assert.equal(url.searchParams.get("offset"), "40");
  assert.equal(url.searchParams.get("search"), "a & b");
  assert.equal(url.searchParams.get("source_id"), "integration-a");
  assert.equal(url.searchParams.get("category"), "inferred_relationship");
  assert.deepEqual(url.searchParams.getAll("decision_id"), ["first", "second"]);
  const bounded = new URL(discoveryReviewPath(emptyReviewFilters, Array.from({ length: 110 }, (_, id) => id)), "https://atlas.test");
  assert.equal(bounded.searchParams.getAll("decision_id").length, 100);
});

test("inventory selections include groups across pages and only explicitly opted-in icon IDs", () => {
  const page = { inventory_version: "reviewed", groups: [
    { id: "asset", items: [{ id: "proposal-a", icon_suggestion: { id: "adguard-home" } }] },
    { id: "excluded", items: [{ id: "proposal-b", icon_suggestion: { id: "hassio" } }] },
    { id: "network", items: [{ id: "proposal-c" }] },
    { id: "other-asset", items: [{ id: "proposal-d", icon_suggestion: { id: "immich" } }] },
  ] };
  const selected = new Set(["asset", "network", "other-asset"]);
  const withoutIcons = inventorySelection(page, selected, false, new Set());
  const withIcons = inventorySelection(page, selected, true, new Set(["proposal-d"]));
  page.groups.push({ id: "arrival", items: [] });
  page.groups[0].items[0].icon_suggestion.id = "changed";
  assert.deepEqual(withoutIcons, { version: "reviewed", group_ids: ["asset", "network", "other-asset"], icons: {} });
  assert.deepEqual(withIcons, { ...withoutIcons, icons: { "proposal-a": "adguard-home" } });
});

test("reviewed details require reopening after a material eligibility or identity change", () => {
  const item = { version: "item", batch_version: "yes", can_accept: true, identity_review: {
    expected_version: "current", replacement_expected_version: "replacement", actions: { replace: null },
  }};
  assert.equal(sameReviewedProposal(item, { ...item, source_name: "Friendly name" }), true);
  assert.equal(sameReviewedProposal(item, { ...item, batch_exclusion: "Prerequisite changed" }), false);
  assert.equal(sameReviewedProposal(item, { ...item, version: "next" }), false);
  assert.equal(sameReviewedProposal(item, { ...item, identity_review: { ...item.identity_review,
    replacement_expected_version: "changed" } }), false);
  const [path, request] = decisionRequest({ ...item, id: "identity" }, "identity-decision", { outcome: "replace", reason: "Verified" });
  assert.equal(path, "/reconciliation-items/identity/identity-decision");
  assert.deepEqual(JSON.parse(request.body), { expected_version: "replacement", outcome: "replace", reason: "Verified" });
});

test("continuation acknowledges outstanding, active and unavailable state independently", () => {
  const empty = { eligible: 0, needs_review: 0, active_runs: 0 };
  assert.equal(requiresReviewAcknowledgement(empty), false);
  for (const key of Object.keys(empty)) {
    assert.equal(requiresReviewAcknowledgement({ ...empty, [key]: 1 }), true);
    assert.equal(requiresReviewAcknowledgement({ ...empty, [key]: null }), true);
  }
  assert.deepEqual(readUncertainReview("without-session-storage"), {});
});

test("only the explicit individual icon action adds an icon to the decision", () => {
  const item = { id: "asset", version: "version", batch_version: "batch", icon_suggestion: { id: "immich", name: "Immich" } };
  assert.equal(sameReviewedProposal(item, { ...item, icon_suggestion: null }), false);
  const [, ordinary] = decisionRequest(item, "accept");
  const [, approved] = decisionRequest(item, "accept", { approvedIconId: item.icon_suggestion.id });
  assert.equal("approved_icon_id" in JSON.parse(ordinary.body), false);
  assert.equal(JSON.parse(approved.body).approved_icon_id, "immich");
});
