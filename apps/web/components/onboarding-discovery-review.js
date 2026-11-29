"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiRequest } from "../lib/api";
import { mutationOutcomeUnknown } from "../lib/onboarding-integrations.mjs";
import {
  DISCOVERY_REVIEW, REVIEW_PAGE_SIZE, discoveryReviewPath, emptyReviewFilters, readUncertainReview,
  requiresReviewAcknowledgement, inventorySelection, sameReviewedProposal,
} from "../lib/onboarding-discovery-review.mjs";
import { decisionRequest, technicalCandidatesPath } from "../lib/reconciliation-decisions.mjs";
import { useAuth } from "./auth-context";
import { Button } from "./button";
import { SearchFilterBar, useCatalogueSearch } from "./catalogue-filters";
import { InventoryConfirmation, InventoryGroups } from "./onboarding-inventory";
import { ReconciliationPagination, ReconciliationProposalDetails } from "./reconciliation-cards";
import { Section } from "./section";
import { StatusIndicator } from "./status-indicator";
import reconciliation from "../app/reconciliation/reconciliation.module.css";
import styles from "./onboarding.module.css";

const categoryLabel = value => value.replaceAll("_", " ");
const closedStates = new Set(["accepted", "rejected", "exception"]);

function InventoryResult({ result }) {
  const groups = [
    ["accepted", "Accepted"], ["already_resolved", "Already resolved"], ["blocked", "Blocked by prerequisites"], ["failed", "Failed or changed"],
  ];
  return <>
    <p>{result.accepted.length} accepted · {result.already_resolved.length + result.blocked.length} skipped · {result.failed.length} failed · {result.icons_applied} icons applied</p>
    {groups.slice(1).map(([key, label]) => result[key].length > 0 && <details key={key}>
      <summary>{label}</summary>
      <ul>{result[key].map(item => <li key={item.id}>{item.label} · {item.reason}</li>)}</ul>
    </details>)}
  </>;
}

export function OnboardingDiscoveryReview({ customer, site, canManage, canAdvance, blocked, onBusy, onDecision }) {
  const { user, hasPermissionForObject } = useAuth();
  const scoped = useCallback((path, options) => apiRequest(path, {
    ...options, omitContext: true, headers: { "X-Atlas-Customer-ID": customer.id, "X-Atlas-Site-ID": site.id },
  }), [customer.id, site.id]);
  const canViewIntegrations = hasPermissionForObject("integrations.view", customer.id, site.id);
  const canLinkAssets = ["assets.view", "assets.edit"].every(permission => hasPermissionForObject(permission, customer.id, site.id));
  const storageKey = `atlas-discovery-review:${user.id}:${customer.id}:${site.id}`;
  const planKey = `${storageKey}:inventory`;
  const [filters, setFilters] = useState(emptyReviewFilters);
  const [loaded, setLoaded] = useState(null);
  const [integrations, setIntegrations] = useState(null);
  const [error, setError] = useState("");
  const [runError, setRunError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(null);
  const [selected, setSelected] = useState(null);
  const [confirmation, setConfirmation] = useState(null);
  const [uncertain, setUncertain] = useState({});
  const [pendingPlan, setPendingPlan] = useState(null);
  const [retryRefused, setRetryRefused] = useState(false);
  const [processing, setProcessing] = useState(0);
  const [excludedGroups, setExcludedGroups] = useState(() => new Set());
  const [includeIcons, setIncludeIcons] = useState(false);
  const [excludedIcons, setExcludedIcons] = useState(() => new Set());
  const [inventoryFocus, setInventoryFocus] = useState(null);
  const [assets, setAssets] = useState(null);
  const [linkSelections, setLinkSelections] = useState({});
  const [technicalChoices, setTechnicalChoices] = useState({});
  const uncertainRef = useRef({});
  const active = useRef(false);
  const reads = useRef(null);
  const pending = useRef(false);
  const candidates = useRef(new Map());
  const dialog = useRef(null);
  const feedback = useRef(null);
  const selectedHeading = useRef(null);
  const focusFeedback = useRef(false);
  const filtersRef = useRef(filters);
  filtersRef.current = filters;
  const page = loaded?.filters === filters ? loaded.page : null;
  const search = useCatalogueSearch(filters.search, value => setFilters(previous => ({ ...previous, search: value, offset: 0 })));

  const load = useCallback(async (next, { recover = false, status = true } = {}) => {
    reads.current?.abort();
    const controller = new AbortController();
    reads.current = controller;
    const { signal } = controller;
    const results = await Promise.allSettled([
      scoped(discoveryReviewPath(next, recover ? Object.keys(uncertainRef.current) : []), { signal }),
      status && canViewIntegrations ? scoped("/integrations?include_discovery=true", { signal }) : Promise.resolve(null),
    ]);
    if (signal.aborted || !active.current) return;
    const [review, integrations] = results;
    if (review.status === "fulfilled") {
      if (next.offset && next.offset >= review.value.needs_review) {
        setFilters(current => current === next ? { ...current, offset: 0 } : current);
      }
      setLoaded({ filters: next, page: review.value });
      setError("");
    } else {
      setLoaded(null);
      setError(review.reason.message || "Atlas could not load Discovery Review.");
    }
    if (status && canViewIntegrations) {
      setIntegrations(integrations.status === "fulfilled" ? integrations.value : null);
      setRunError(integrations.status === "rejected" ? "Discovery run status could not be loaded. Refresh Discovery Review to retry." : "");
    }
    return review.status === "fulfilled" ? review.value : null;
  }, [scoped, canViewIntegrations]);

  useEffect(() => {
    active.current = true;
    uncertainRef.current = readUncertainReview(storageKey);
    setUncertain(uncertainRef.current);
    const savedPlan = readUncertainReview(planKey);
    setPendingPlan(savedPlan.items?.length ? savedPlan : null);
    setRetryRefused(false);
    const inflightCandidates = candidates.current;
    return () => {
      active.current = false;
      reads.current?.abort();
      for (const request of inflightCandidates.values()) request.abort();
      inflightCandidates.clear();
    };
  }, [storageKey, planKey]);

  useEffect(() => { load(filters, { recover: true }); }, [filters, load]);
  useEffect(() => {
    const interval = setInterval(() => {
      if (!pending.current && !reads.current?.signal.aborted) load(filtersRef.current, { recover: true });
    }, 10000);
    return () => clearInterval(interval);
  }, [load]);

  useEffect(() => {
    if (notice && focusFeedback.current) {
      focusFeedback.current = false;
      feedback.current?.focus();
    }
  }, [notice]);
  useEffect(() => { if (selected) selectedHeading.current?.focus(); }, [selected]);

  function updateUncertain(ids, add) {
    const next = { ...uncertainRef.current };
    for (const id of ids) {
      if (add) next[id] = true;
      else delete next[id];
    }
    uncertainRef.current = next;
    try { sessionStorage.setItem(storageKey, JSON.stringify(next)); } catch {}
    if (active.current) setUncertain(next);
  }

  function showNotice(value) {
    if (!active.current) return;
    focusFeedback.current = true;
    setNotice(value);
  }

  async function mutate(ids, path, options, describe) {
    if (blocked || pending.current || ids.some(id => uncertainRef.current[id] || pendingPlan?.items.some(item => item.id === id))) return false;
    pending.current = true;
    setBusy(true);
    onBusy(true);
    updateUncertain(ids, true);
    setNotice(null);
    try {
      const result = await scoped(path, { ...options, signal: AbortSignal.timeout(30000) });
      if (!result) throw Object.assign(new Error("The decision response is unavailable."), { kind: "response" });
      updateUncertain(ids, false);
      if (!active.current) return true;
      setSelected(null);
      setLinkSelections({});
      showNotice(describe(result));
      await load(filtersRef.current, { recover: true });
      return true;
    } catch (failure) {
      const unknown = mutationOutcomeUnknown(failure);
      if (unknown) updateUncertain(ids, true);
      else updateUncertain(ids, false);
      if (!active.current) return true;
      await load(filtersRef.current, { recover: true });
      showNotice(unknown ? { warning: "The decision response was lost or incomplete. Check current proposal status below. Atlas cannot confirm which request caused any recorded decision." }
        : { error: failure.message });
      return unknown || failure.status === 409;
    } finally {
      pending.current = false;
      if (active.current) {
        setBusy(false);
        onBusy(false);
      }
    }
  }

  function individual(item, action, options) {
    const [path, request] = decisionRequest(item, action, options);
    return mutate([item.id], path, request, result => ({
      message: action === "identity-decision" ? (result.outcome === "replace" ? "Replacement asset created." : "Same guest confirmed.")
        : action.startsWith("link-") ? "Identity linked. Check any outstanding changes."
        : `Decision recorded for ${item.entity_name} · ${result.status}.`,
    }));
  }

  function select(item) {
    setSelected(item);
    setLinkSelections({});
  }

  function confirm(data) {
    if (blocked || pending.current) return;
    setConfirmation(data);
    dialog.current.showModal();
  }

  async function prepareInventory() {
    if (unavailable || pending.current || pendingPlan) return;
    const selection = inventorySelection(page, selectedGroups, includeIcons, excludedIcons);
    const groups = page.groups.filter(group => selectedGroups.has(group.id));
    pending.current = true;
    setBusy(true);
    onBusy(true);
    try {
      const plan = await scoped(`${DISCOVERY_REVIEW}/plan`, { method: "POST", body: JSON.stringify(selection),
        signal: AbortSignal.timeout(30000) });
      if (!active.current) return;
      const approved = new Set(plan.items.map(item => item.id));
      setConfirmation({
        plan, groups: groups.filter(group => group.items.some(item => approved.has(item.id))),
        omitted: groups.reduce((total, group) => total + group.items.length, 0) - approved.size,
      });
      dialog.current.showModal();
    } catch (failure) {
      showNotice({ error: failure.message });
      if (failure.status === 409) await load(filtersRef.current, { recover: true });
    } finally {
      pending.current = false;
      if (active.current) {
        setBusy(false);
        onBusy(false);
      }
    }
  }

  function rememberPlan(plan) {
    try {
      if (plan) sessionStorage.setItem(planKey, JSON.stringify(plan));
      else sessionStorage.removeItem(planKey);
    } catch {}
    if (active.current) {
      setPendingPlan(plan);
      setRetryRefused(false);
    }
  }

  async function resolveInventory(plan, { receiptOnly = false } = {}) {
    if (unavailable || pending.current) return;
    pending.current = true;
    setBusy(true);
    onBusy(true);
    if (!receiptOnly) {
      rememberPlan(plan);
      setProcessing(plan.items.length);
    }
    setNotice(null);
    try {
      const result = receiptOnly
        ? await scoped(`${DISCOVERY_REVIEW}/receipts/${encodeURIComponent(plan.id)}`, {
            cache: "no-store", signal: AbortSignal.timeout(30000),
          })
        : await scoped(`${DISCOVERY_REVIEW}/execute`, {
            method: "POST", body: JSON.stringify(plan), signal: AbortSignal.timeout(120000),
          });
      if (!result) throw Object.assign(new Error("The approval response is unavailable."), { kind: "response" });
      rememberPlan(null);
      if (!active.current) return;
      setSelected(null);
      setExcludedGroups(new Set());
      setExcludedIcons(new Set());
      setIncludeIcons(false);
      showNotice({ result });
      await load(filtersRef.current, { recover: true });
    } catch (failure) {
      const unknown = mutationOutcomeUnknown(failure);
      if (active.current && !receiptOnly && [409, 410, 422].includes(failure.status)) setRetryRefused(true);
      if (receiptOnly && failure.status === 404) {
        showNotice({ warning: "Atlas found no committed receipt for this approval. The request may still be in progress." });
      } else {
        showNotice(unknown ? { warning: "Atlas could not confirm the inventory result. Check for a committed receipt." }
          : { error: failure.message });
      }
      await load(filtersRef.current, { recover: true });
    } finally {
      pending.current = false;
      if (active.current) {
        setProcessing(0);
        setBusy(false);
        onBusy(false);
      }
    }
  }

  async function decideStage(decision, version) {
    const result = await onDecision(decision, version);
    if (result?.refreshReview && active.current) {
      await load(filtersRef.current, { recover: true });
      showNotice({ warning: "Discovery Review changed. Check the latest Site totals before continuing." });
    }
  }

  async function submitConfirmation(event) {
    event.preventDefault();
    if (busy || blocked || pending.current || !confirmation) return;
    const { plan, retirement, summary, discard } = confirmation;
    dialog.current.close();
    if (plan) await resolveInventory(plan);
    else if (discard) {
      rememberPlan(null);
      await load(filtersRef.current, { recover: true });
    }
    else if (retirement) await individual(retirement, "accept", { disposition: "retire" });
    else await decideStage("attention", summary.version);
  }

  async function loadCandidates(key, path, success, failure) {
    if (candidates.current.has(key)) return;
    const controller = new AbortController();
    candidates.current.set(key, controller);
    try {
      const rows = await scoped(path, { signal: controller.signal });
      if (!controller.signal.aborted) success(rows);
    } catch (error) {
      if (!controller.signal.aborted) failure(error);
    } finally {
      candidates.current.delete(key);
    }
  }

  function loadTechnicalChoices(item, offset) {
    setTechnicalChoices(old => ({ ...old, [item.id]: { ...old[item.id], loading: true, error: "" } }));
    loadCandidates(item.id, technicalCandidatesPath(item, offset), items => setTechnicalChoices(old => ({
      ...old, [item.id]: { items: offset ? [...(old[item.id]?.items || []), ...items] : items,
        nextOffset: items.length === 100 ? offset + 100 : null, loading: false },
    })), error => setTechnicalChoices(old => ({
      ...old, [item.id]: { ...old[item.id], loading: false, error: error.message },
    })));
  }

  function loadAssets() {
    if (assets) return;
    loadCandidates("assets", "/assets", setAssets, error => showNotice({ error: error.message }));
  }

  const summary = page?.summary;
  const hasReviewAccess = summary?.eligible != null;
  const visibleIntegrations = integrations?.filter(integration => !integration.retired_at);
  const exceptions = page?.items || [];
  const unavailable = blocked || busy;
  const selectedGroups = new Set(page?.groups.filter(group => !excludedGroups.has(group.id)
    && group.items.every(item => !uncertain[item.id])).map(group => group.id));
  const latest = selected && page?.items.find(item => item.id === selected.id);
  const stale = selected && (!latest || !sameReviewedProposal(selected, latest));
  const recoveryIds = Object.keys(uncertain);
  const resolvedIds = recoveryIds.filter(id => closedStates.has(page?.decisions[id]));
  const outstanding = hasReviewAccess ? summary.eligible + summary.needs_review : null;
  const empty = visibleIntegrations?.length === 0 && integrations.length < 500 && outstanding === 0 && summary?.active_runs === 0 && summary?.accepted === 0;

  function reviewPrerequisite(blocker) {
    const target = page?.items.find(item => item.id === blocker.item_id);
    if (target) select(target);
    else {
      select(null);
      const group = page?.groups.find(group => group.items.some(item => item.id === blocker.item_id));
      if (group) {
        setInventoryFocus({ id: group.id });
        document.getElementById("guided-inventory")?.scrollIntoView();
      } else setFilters({ ...emptyReviewFilters, search: blocker.name.slice(0, 255) });
    }
  }

  function list(items) {
    return <ul className={styles.proposalList}>{items.map(item => <li key={item.id}>
      <div className={styles.proposalHeading}>
        <div><strong>{item.entity_name} · {item.label}</strong>
          <p className="secondary-text">{item.source_name || "Source unavailable"} · {categoryLabel(item.category)}
            {item.batch_exclusion && <> · {item.batch_exclusion}</>}</p>
          {item.batch_identity && <p className="secondary-text">{item.batch_identity.action === "create"
            ? "Create a new asset" : `Associate with existing asset ${item.batch_identity.asset_name}`}</p>}
        </div>
        <Button variant="quiet" aria-expanded={selected?.id === item.id} onClick={() => select(selected?.id === item.id ? null : item)}>
          {selected?.id === item.id ? "Close review" : "Review proposal"}
          <span className="sr-only"> for {item.entity_name} · {item.label}</span>
        </Button>
      </div>
      {hasReviewAccess && selected?.id === item.id && <div className={styles.proposalDetails}>
        <h4 ref={selectedHeading} tabIndex={-1}>Proposal details</h4>
        {stale ? <p role="status">This proposal or its eligibility changed. <Button disabled={unavailable} onClick={() => select(latest)}>Load updated proposal</Button></p>
          : <ReconciliationProposalDetails item={selected} busy={unavailable || Boolean(uncertain[item.id])
              || pendingPlan?.items.some(entry => entry.id === item.id)}
              canLinkAsset={canLinkAssets && item.can_reject && item.entity_type === "asset" && ["newly_discovered", "possible_duplicate"].includes(item.category)}
              assets={assets || []} loadAssets={loadAssets} onReview={reviewPrerequisite}
              decide={(record, action, disposition, approvedIconId) => disposition === "retire"
                ? confirm({ retirement: record }) : individual(record, action, { disposition, approvedIconId })}
              decideIdentity={(record, outcome, reason) => individual(record, "identity-decision", { outcome, reason })}
              technicalChoices={technicalChoices} loadTechnicalChoices={loadTechnicalChoices}
              linkSelections={linkSelections} setLinkSelections={setLinkSelections}
              linkAsset={record => individual(record, "link-asset", { target: linkSelections[record.id], reason: "Linked during reconciliation" })}
              linkTechnical={record => individual(record, "link-technical", { target: linkSelections[record.id], reason: "Linked during reconciliation" })} />}
      </div>}
    </li>)}</ul>;
  }

  return <div className={`${styles.discoveryReview} ${reconciliation.list}`}>
    <p>Review your discovered infrastructure before adding it to your knowledge base.</p>
    <Section title="Discovery status" heading="h3" actions={
      <Button variant="quiet" disabled={unavailable} onClick={() => load(filters, { recover: true })}>Refresh Discovery Review</Button>
    }>
      {empty && <p>Manual setup · No integrations or discovered proposals for this Site. You can continue with manually entered knowledge.</p>}
      {!canViewIntegrations ? <p>Discovery run status is unavailable with your current permissions.</p>
        : runError ? <p role="alert" className="error-banner">{runError}</p>
        : !visibleIntegrations ? <p role="status">Loading discovery status…</p>
        : visibleIntegrations.length ? <ul className={styles.proposalList}>{visibleIntegrations.map(integration => <li key={integration.id} className={styles.proposalHeading}>
          <strong>{integration.name}</strong>
          <span>{integration.run ? <>
            <StatusIndicator state={integration.run.status === "pending" ? "queued" : integration.run.status} />
            {integration.run.observation_count != null && <> · {integration.run.observation_count} {integration.run.observation_count === 1 ? "observation" : "observations"}</>}
          </> : "No discovery run recorded"}</span>
        </li>)}</ul> : !empty && <p>No active integrations are configured for this Site.</p>}
      {integrations?.length === 500 && <p>Showing status for up to 500 configured integration records.</p>}
      {summary?.active_runs > 0 && <p>{summary.active_runs} {summary.active_runs === 1 ? "run is" : "runs are"} queued or running. You can review available proposals while discovery continues.</p>}
    </Section>
    {error && <p role="alert" className="error-banner">{error}</p>}
    {notice && <div ref={feedback} tabIndex={-1} role={notice.error ? "alert" : "status"}
      className={notice.error ? "error-banner" : notice.warning ? "warning-banner" : "status-banner"}>
      {notice.result ? <><strong>Inventory acceptance result</strong><InventoryResult result={notice.result} /></> : notice.message || notice.error || notice.warning}
    </div>}
    {busy && <p role="status">{processing ? `Processing ${processing} approved inventory proposals…` : "Checking reconciliation proposals…"}</p>}
    {!busy && pendingPlan && <div className="warning-banner" role="status">
      <p>An approval for {pendingPlan.items.length} inventory proposals is awaiting a confirmed result.</p>
      <div className={styles.actions}>
        <Button disabled={unavailable} onClick={() => resolveInventory(pendingPlan, { receiptOnly: true })}>Check inventory result</Button>
        <Button disabled={unavailable || retryRefused} onClick={() => resolveInventory(pendingPlan)}>Retry approved inventory</Button>
        <Button disabled={unavailable} onClick={() => confirm({ discard: true })}>Discard retry</Button>
      </div>
    </div>}
    {!busy && recoveryIds.length > 0 && <div className="warning-banner" role="status">
      <p>{recoveryIds.length} {recoveryIds.length === 1 ? "proposal has" : "proposals have"} an unconfirmed request. Another decision on an affected proposal is paused in this browser session.</p>
      {resolvedIds.length > 0 && <p>Current Atlas records show {resolvedIds.length} resolved. The original request outcome is still unknown.</p>}
      {Object.entries(page?.decisions || {}).some(([, status]) => !closedStates.has(status)) &&
        <p>Some affected proposals still have a recorded open or deferred status.</p>}
      <div className={styles.actions}>
        <Button disabled={unavailable} onClick={() => load(filters, { recover: true })}>Check proposal status</Button>
        {resolvedIds.length > 0 && <Button disabled={unavailable} onClick={() => updateUncertain(resolvedIds, false)}>Dismiss resolved notices</Button>}
      </div>
    </div>}
    {selected && !latest && hasReviewAccess && <p role="status">The open proposal is outside the current results. Refresh or adjust the filters to find its latest state.</p>}
    {!page && !error && <p role="status">Loading proposals…</p>}
    {page && !hasReviewAccess && <p>Reconciliation proposals are unavailable with your current permissions.</p>}
    {hasReviewAccess && <>
      <InventoryGroups page={page} selected={selectedGroups} excludeGroups={setExcludedGroups}
        includeIcons={includeIcons} setIncludeIcons={setIncludeIcons} excludedIcons={excludedIcons}
        toggleIcon={id => setExcludedIcons(previous => {
          const next = new Set(previous);
          if (next.has(id)) next.delete(id);
          else next.add(id);
          return next;
        })} unavailable={unavailable || Boolean(pendingPlan)}
        prepare={prepareInventory} focus={inventoryFocus} />
      <Section title="Needs review" heading="h3">
      {page.exception_total > 0 && <SearchFilterBar label="Search exceptions" search={search}
        activeCount={Number(Boolean(filters.source)) + Number(Boolean(filters.category))}
        onClear={() => { search.reset(); setFilters(emptyReviewFilters); }}>
        <label className="field">Integration or source<select value={filters.source} onChange={event => setFilters(old => ({ ...old, source: event.target.value, offset: 0 }))}>
          <option value="">All sources</option>
          {filters.source && !page.sources[filters.source] && <option value={filters.source}>Previously selected source</option>}
          {Object.entries(page.sources).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select></label>
        <label className="field">Proposal type<select value={filters.category} onChange={event => setFilters(old => ({ ...old, category: event.target.value, offset: 0 }))}>
          <option value="">All types</option>
          {[...new Set([filters.category, ...page.categories].filter(Boolean))].map(category => <option key={category} value={category}>{categoryLabel(category)}</option>)}
        </select></label>
      </SearchFilterBar>}
        {page.exception_total > 0 && <p>{exceptions.length} shown · {page.needs_review} matching. These proposals require individual review.</p>}
        {exceptions.length ? list(exceptions) : <p>No exceptions match this review.</p>}
      <ReconciliationPagination label="Exception pages" pageIndex={filters.offset / REVIEW_PAGE_SIZE}
        hasMore={filters.offset + page.items.length < page.needs_review} busy={unavailable}
        onPrevious={() => setFilters(old => ({ ...old, offset: old.offset - REVIEW_PAGE_SIZE }))}
        onNext={() => setFilters(old => ({ ...old, offset: old.offset + REVIEW_PAGE_SIZE }))} />
      </Section>
    </>}
    {canManage && canAdvance && <div className={styles.actions}>
      <Button disabled={unavailable} onClick={() => decideStage("skipped")}>Skip Discovery Review</Button>
      <Button variant="primary" disabled={unavailable || !summary}
        onClick={() => requiresReviewAcknowledgement(summary) ? confirm({ summary }) : decideStage("completed", summary.version)}>
        Continue to Link Services
      </Button>
    </div>}
    <dialog className="dialog-card" ref={dialog} aria-labelledby="discovery-review-confirm-title" onClose={() => setConfirmation(null)}>
      {confirmation && <form onSubmit={submitConfirmation}>
        <h3 id="discovery-review-confirm-title">{confirmation.plan ? "Confirm selected inventory"
          : confirmation.discard ? "Discard inventory retry"
            : confirmation.retirement ? "Confirm asset retirement" : "Continue with outstanding work"}</h3>
        {confirmation.plan && <InventoryConfirmation {...confirmation} siteName={site.name} />}
        {confirmation.discard && <p>Atlas will refresh current inventory. Any decisions already recorded will remain in effect.</p>}
        {confirmation.retirement && <p>Retire {confirmation.retirement.entity_name} in Atlas? This changes the asset’s recorded lifecycle.</p>}
        {confirmation.summary && <>
          {confirmation.summary.eligible === null ? <p>Outstanding proposal counts are unavailable.</p>
            : <p>{confirmation.summary.eligible + confirmation.summary.needs_review} outstanding proposals will remain available for later review.</p>}
          {confirmation.summary.active_runs === null ? <p>Active discovery status is unavailable.</p>
            : confirmation.summary.active_runs > 0 ? <p>{confirmation.summary.active_runs} queued or running discovery {confirmation.summary.active_runs === 1 ? "job" : "jobs"} can finish independently.</p> : null}
          <p>You can return to Discovery Review after continuing.</p>
        </>}
        <div className="form-actions">
          <Button autoFocus onClick={() => dialog.current.close()}>Cancel</Button>
          <Button variant={confirmation.retirement ? "destructive" : "primary"} type="submit" disabled={unavailable}>
            {confirmation.plan ? "Confirm inventory acceptance" : confirmation.discard ? "Discard retry"
              : confirmation.retirement ? "Confirm retirement" : "Acknowledge and continue"}
          </Button>
        </div>
      </form>}
    </dialog>
  </div>;
}
