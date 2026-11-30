export const DISCOVERY_REVIEW = "/reconciliation-entities/discovery-review";
export const REVIEW_PAGE_SIZE = 40;
export const emptyReviewFilters = { search: "", source: "", category: "", offset: 0 };

export function discoveryReviewPath(filters, recoveryIds = []) {
  const params = new URLSearchParams({ limit: REVIEW_PAGE_SIZE, offset: filters.offset });
  if (filters.search) params.set("search", filters.search);
  if (filters.source) params.set("source_id", filters.source);
  if (filters.category) params.set("category", filters.category);
  recoveryIds.slice(0, 100).forEach(id => params.append("decision_id", id));
  return `${DISCOVERY_REVIEW}/inventory?${params}`;
}

export function inventorySelection(page, selected, includeIcons, excludedIcons) {
  const groups = page.groups.filter(group => selected.has(group.id));
  const icons = includeIcons ? groups.flatMap(group => group.items.filter(item => item.icon_suggestion && !excludedIcons.has(item.id))) : [];
  return {
    version: page.inventory_version,
    group_ids: groups.map(group => group.id),
    icons: Object.fromEntries(icons.map(item => [item.id, item.icon_suggestion.id])),
  };
}

export function requiresReviewAcknowledgement(summary) {
  return [summary.eligible, summary.needs_review, summary.active_runs].some(value => value !== 0);
}

export function sameReviewedProposal(left, right) {
  return left.version === right.version && left.batch_version === right.batch_version
    && left.batch_exclusion === right.batch_exclusion
    && left.can_accept === right.can_accept && left.can_link_technical === right.can_link_technical
    && left.icon_suggestion?.id === right.icon_suggestion?.id
    && left.icon_suggestion?.name === right.icon_suggestion?.name
    && left.identity_review?.expected_version === right.identity_review?.expected_version
    && left.identity_review?.replacement_expected_version === right.identity_review?.replacement_expected_version
    && JSON.stringify(left.identity_review?.actions) === JSON.stringify(right.identity_review?.actions);
}

export function readUncertainReview(key) {
  try { return JSON.parse(sessionStorage.getItem(key)) || {}; }
  catch { return {}; }
}
