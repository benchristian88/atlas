"use client";

import { Button } from "../../../components/button";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { AccessDenied } from "../../../components/access-denied";
import { EntityDetailHeader, EntitySection } from "../../../components/entity-detail";
import { StatusIndicator } from "../../../components/status-indicator";
import { AssertionsPanel } from "../../../components/assertions-panel";
import { AssetKnowledgeSummary } from "../../../components/asset-knowledge-summary";
import { AssetNetworking } from "../../../components/asset-networking";
import { CompletenessPanel } from "../../../components/completeness-panel";
import { DependencyAnalysisPanel } from "../../../components/dependency-analysis-panel";
import { useAuth } from "../../../components/auth-context";
import { StatusBadge } from "../../../components/status-badge";
import { Section } from "../../../components/section";
import { TimelineEvent } from "../../../components/timeline-event";
import { useWorkspaceContext } from "../../../components/workspace-context";
import { apiRequest } from "../../../lib/api";

function typeAllows(type, source, target) {
  const sources = type.allowed_source_asset_type_keys || [];
  const targets = type.allowed_target_asset_type_keys || [];
  return (!sources.length || sources.includes(source.asset_type))
    && (!targets.length || targets.includes(target.asset_type));
}

function displayCustomValue(definition, value) {
  if (value === null || value === undefined || value === "") return "—";
  if (definition?.data_type === "boolean") return value ? "Yes" : "No";
  if (definition?.data_type === "dropdown") {
    return definition.options.find((option) => option.value === value)?.label || value;
  }
  return String(value);
}

function safeManagementUrl(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

function compactKnowledgeValue(value) {
  if (value === null || value === undefined || value === "") return "—";
  return typeof value === "string" ? value : JSON.stringify(value);
}

function historyStatus(entry) {
  if (entry.retracted_at) return "Retracted";
  if (entry.confirmation_status === "rejected") return "Rejected";
  if (entry.is_accepted) return "Accepted";
  if (entry.confirmation_status === "conflicted") return "Conflicting";
  if (entry.is_source_current) return "Current from source";
  if (entry.confirmation_status === "superseded") return "Superseded";
  return "Historical";
}

export default function AssetDetailPage() {
  const { id } = useParams();
  const searchParams = useSearchParams();
  const { hasPermission, hasPermissionForObject } = useAuth();
  const workspace = useWorkspaceContext();
  const [asset, setAsset] = useState(null);
  const [assets, setAssets] = useState([]);
  const [assetTypes, setAssetTypes] = useState([]);
  const [customDefinitions, setCustomDefinitions] = useState([]);
  const [relationshipTypes, setRelationshipTypes] = useState([]);
  const [relationships, setRelationships] = useState([]);
  const [networks, setNetworks] = useState([]);
  const [interfaces, setInterfaces] = useState([]);
  const [assertions, setAssertions] = useState([]);
  const [factHistory, setFactHistory] = useState({});
  const [knowledgeSummary, setKnowledgeSummary] = useState(null);
  const [completeness, setCompleteness] = useState(null);
  const [knowledgeTab, setKnowledgeTab] = useState("summary");
  const [relationshipForm, setRelationshipForm] = useState({ target_asset_id: "", relationship_type: "", notes: "" });
  const [showRelationshipForm, setShowRelationshipForm] = useState(false);
  const [relationshipError, setRelationshipError] = useState("");
  const relationshipHeading = useRef(null);
  const [relationshipRefreshFocus, setRelationshipRefreshFocus] = useState(null);
  const restoreRelationshipFocus = useRef(false);
  const focusRelationshipAction = useCallback((button) => {
    if (button && restoreRelationshipFocus.current) {
      restoreRelationshipFocus.current = false;
      button.focus();
    }
  }, []);
  const focusRelationshipError = useCallback((summary) => {
    if (!summary) return;
    summary.focus({ preventScroll: true });
    summary.scrollIntoView({ block: "nearest" });
  }, []);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const canView = hasPermission("assets.view");
  const interfaceListPath = `/asset-interfaces?asset_id=${id}&include_knowledge=true`;

  const load = useCallback(async () => {
    if (!canView) return;
    setLoading(true);
    setError("");
    try {
      const current = await apiRequest(`/assets/${id}`);
      const mayViewRelationships = hasPermissionForObject(
        "relationships.view",
        current.customer_id,
        current.site_id,
      );
      const mayViewNetworks = hasPermissionForObject(
        "networks.view",
        current.customer_id,
        current.site_id,
      );
      const [allAssets, types, fields, edges, relationTypes, allNetworks, assetInterfaces, assetAssertions, history, summary, completenessResult] = await Promise.all([
        mayViewRelationships ? apiRequest("/assets") : Promise.resolve([]),
        hasPermission("asset_types.view") ? apiRequest("/asset-types") : Promise.resolve([]),
        hasPermission("custom_fields.view") ? apiRequest("/custom-fields") : Promise.resolve([]),
        mayViewRelationships ? apiRequest(`/asset-relationships?asset_id=${id}`) : Promise.resolve([]),
        hasPermission("relationship_types.view") ? apiRequest("/relationship-types") : Promise.resolve([]),
        mayViewNetworks ? apiRequest("/networks") : Promise.resolve([]),
        mayViewNetworks ? apiRequest(interfaceListPath) : Promise.resolve([]),
        apiRequest(`/assertions?subject_type=asset&subject_id=${id}&current_only=false`),
        apiRequest(`/assets/${id}/fact-history`),
        apiRequest(`/assets/${id}/knowledge-summary`),
        hasPermissionForObject("knowledge_gaps.view", current.customer_id, current.site_id) ? apiRequest(`/assets/${id}/completeness`) : Promise.resolve(null),
      ]);
      setAsset(current);
      setAssets(allAssets);
      setAssetTypes(types);
      setCustomDefinitions(fields);
      setRelationships(edges);
      setRelationshipTypes(relationTypes);
      setNetworks(allNetworks);
      setInterfaces(assetInterfaces);
      setAssertions(assetAssertions);
      setFactHistory(history.facts || {});
      setKnowledgeSummary(summary);
      setCompleteness(completenessResult);
    } catch (requestError) {
      setError(requestError.message || "Atlas could not load this asset.");
    } finally {
      setLoading(false);
    }
  }, [canView, hasPermission, hasPermissionForObject, id, interfaceListPath]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (loading || !relationshipRefreshFocus) return;
    setRelationshipRefreshFocus(null);
    if (relationshipRefreshFocus === id && asset?.id === id) relationshipHeading.current?.focus();
  }, [asset?.id, id, loading, relationshipRefreshFocus]);
  const assetTypesByKey = useMemo(() => Object.fromEntries(assetTypes.map((type) => [type.key, type])), [assetTypes]);
  const assetsById = useMemo(() => Object.fromEntries(assets.map((item) => [item.id, item])), [assets]);
  if (!canView) return <AccessDenied />;
  if (loading) return <div className="status-banner" role="status">Loading asset…</div>;
  if (!asset) return <div className="error-banner" role="alert">{error || "Asset not found."}</div>;

  // Legacy IP assertions remain in History/Raw assertions, not current IP presentation.
  const knowledgeGroups = (knowledgeSummary?.groups || []).filter((group) => group.predicate !== "ip_address");
  const customer = workspace.customers.find((item) => item.id === asset.customer_id);
  const site = workspace.sites.find((item) => item.id === asset.site_id);
  const assetType = assetTypesByKey[asset.asset_type];
  const managementUrl = safeManagementUrl(asset.metadata?.management_url);
  const sameSiteAssets = assets.filter((item) => item.id !== asset.id && item.customer_id === asset.customer_id && item.site_id === asset.site_id);
  const selectedTarget = sameSiteAssets.find((item) => item.id === relationshipForm.target_asset_id);
  const allowedRelationshipTypes = selectedTarget
    ? relationshipTypes.filter((type) => type.active && typeAllows(type, asset, selectedTarget))
    : relationshipTypes.filter((type) => type.active && (!(type.allowed_source_asset_type_keys || []).length || type.allowed_source_asset_type_keys.includes(asset.asset_type)));
  const availableNetworks = networks.filter((network) => network.customer_id === asset.customer_id && (!network.site_id || network.site_id === asset.site_id));
  const canEdit = hasPermissionForObject("assets.edit", asset.customer_id, asset.site_id);
  const canViewRelationships = hasPermissionForObject(
    "relationships.view",
    asset.customer_id,
    asset.site_id,
  );
  const canViewNetworks = hasPermissionForObject(
    "networks.view",
    asset.customer_id,
    asset.site_id,
  );
  const canCreateRelationship = hasPermissionForObject(
    "relationships.create",
    asset.customer_id,
    asset.site_id,
  );
  const canDeleteRelationship = hasPermissionForObject(
    "relationships.delete",
    asset.customer_id,
    asset.site_id,
  );
  const canCreateInterface = hasPermissionForObject(
    "networks.create",
    asset.customer_id,
    asset.site_id,
  );
  const canEditInterface = hasPermissionForObject(
    "networks.edit",
    asset.customer_id,
    asset.site_id,
  );
  const canDeleteInterface = hasPermissionForObject(
    "networks.delete",
    asset.customer_id,
    asset.site_id,
  );
  const canDeleteAssertions = hasPermissionForObject(
    "assertions.delete",
    asset.customer_id,
    asset.site_id,
  );
  const canRetractAssertions = hasPermissionForObject(
    "assertions.retract",
    asset.customer_id,
    asset.site_id,
  );

  async function createRelationship(event) {
    event.preventDefault();
    setSaving(true);
    setRelationshipError("");
    try {
      await apiRequest("/asset-relationships", { method: "POST", body: JSON.stringify({ source_asset_id: asset.id, target_asset_id: relationshipForm.target_asset_id, relationship_type: relationshipForm.relationship_type, notes: relationshipForm.notes || null }) });
      setRelationshipForm({ target_asset_id: "", relationship_type: "", notes: "" });
      setShowRelationshipForm(false);
      await load();
      setRelationshipRefreshFocus(id);
    } catch (requestError) {
      const detail = requestError.status >= 400 && requestError.status < 500 && requestError.message;
      setRelationshipError(detail ? `Could not save relationship. ${detail}` : "Atlas could not create this relationship.");
    } finally {
      setSaving(false);
    }
  }

  async function removeRelationship(edge) {
    if (!window.confirm(`Delete the ${edge.relationship_type} relationship?`)) return;
    try {
      await apiRequest(`/asset-relationships/${edge.id}`, { method: "DELETE" });
      await load();
      setRelationshipRefreshFocus(id);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  async function refreshNetworking() {
    await Promise.all([
      apiRequest(interfaceListPath).then(setInterfaces),
      completeness ? refreshCompleteness() : null,
    ]);
  }

  async function refreshAssertions() {
    try {
      const [nextAssertions, history, summary] = await Promise.all([
        apiRequest(`/assertions?subject_type=asset&subject_id=${id}&current_only=false`),
        apiRequest(`/assets/${id}/fact-history`),
        apiRequest(`/assets/${id}/knowledge-summary`),
      ]);
      setAssertions(nextAssertions);
      setFactHistory(history.facts || {});
      setKnowledgeSummary(summary);
    } catch (requestError) {
      setError(requestError.message || "Atlas could not refresh asset assertions.");
    }
  }

  async function refreshCompleteness() {
    const result = await apiRequest(`/assets/${id}/completeness`);
    setCompleteness(result);
  }

  return (
    <div className="entity-detail-page operations-page">
      <EntityDetailHeader type="asset" record={asset} reference={assetType} id={id} name={asset.name} description={asset.description} subtitle={`${customer?.name || "Unknown customer"} / ${site?.name || "Unknown site"} · ${assetType?.name || asset.asset_type}`} state={asset.status} completeness={completeness?.summary} canViewCompleteness={asset.status !== "retired" && hasPermissionForObject("knowledge_gaps.view", asset.customer_id, asset.site_id)} canGraph={hasPermissionForObject("service_dependencies.view", asset.customer_id, asset.site_id)} actions={canEdit && <Link className="button button-secondary" href={`/assets/${id}/edit`}>Edit asset</Link>} />
      {searchParams.get("updated") === "1" && <div className="success-banner" role="status">Asset updated successfully.</div>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {completeness && <CompletenessPanel assetId={asset.id} retired={asset.status === "retired"} canDefer={hasPermissionForObject("knowledge_gaps.defer", asset.customer_id, asset.site_id)} canEvaluate={hasPermissionForObject("knowledge_completeness.evaluate", asset.customer_id, asset.site_id)} canExcept={hasPermissionForObject("knowledge_gaps.exception", asset.customer_id, asset.site_id)} completeness={completeness} onChanged={refreshCompleteness} />}
      <EntitySection title="Asset details"><div className="detail-grid">
        <div><span>Status</span><strong><StatusIndicator state={asset.status} /></strong></div><div><span>Type</span><strong>{assetType?.name || asset.asset_type}</strong></div><div><span>Source</span><strong>{asset.source}</strong></div>
        <div><span>Vendor</span><strong>{asset.vendor || "—"}</strong></div><div><span>Model</span><strong>{asset.model || "—"}</strong></div>
        <div><span>Management</span><strong>{managementUrl ? <a className="card-link" href={managementUrl} rel="noreferrer" target="_blank">Open management URL</a> : "—"}</strong></div><div><span>Tags</span><strong>{(asset.metadata?.tags || []).join(", ") || "—"}</strong></div>
        <div className="detail-span"><span>Description</span><strong>{asset.description || "—"}</strong></div>
      </div></EntitySection>

      {Object.keys(asset.custom_fields || {}).length > 0 && <section className="detail-card"><div className="form-card-header"><h2>Custom enrichment</h2></div><div className="detail-grid">{Object.entries(asset.custom_fields).map(([key, value]) => { const definition = customDefinitions.find((item) => item.key === key); return <div key={key}><span>{definition?.name || key}</span><strong>{displayCustomValue(definition, value)}</strong></div>; })}</div></section>}

      {hasPermissionForObject("service_dependencies.view", asset.customer_id, asset.site_id) && <DependencyAnalysisPanel focusType="asset" focusId={asset.id} />}

      <AssetNetworking
        assetId={asset.id} canCreateInterface={canCreateInterface} canDeleteInterface={canDeleteInterface}
        canEditInterface={canEditInterface} canViewNetworks={canViewNetworks} completeness={completeness}
        hostname={asset.hostname} interfaces={interfaces} key={asset.id} networks={availableNetworks}
        onChanged={refreshNetworking}
      />

      {canViewRelationships && (
        <Section
          className="ops-card entity-section asset-relationships"
          title="Relationships"
          headingRef={canCreateRelationship || canDeleteRelationship ? relationshipHeading : undefined}
          actions={canCreateRelationship && relationshipTypes.length > 0 && !showRelationshipForm && (
            <Button ref={focusRelationshipAction} variant="primary" onClick={() => {
              setRelationshipError("");
              setShowRelationshipForm(true);
            }}>Add relationship</Button>
          )}
        >
          {showRelationshipForm && (
            <form onSubmit={createRelationship}>
              <div className="form-grid">
                <label className="field"><span>Source</span><input disabled value={asset.name} /></label>
                <label className="field">
                  <span>Target asset *</span>
                  <select autoFocus required value={relationshipForm.target_asset_id} onChange={(event) => setRelationshipForm({ ...relationshipForm, target_asset_id: event.target.value, relationship_type: "" })}>
                    <option value="">Select same-site asset</option>
                    {sameSiteAssets.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                  </select>
                </label>
                <label className="field">
                  <span>Relationship type *</span>
                  <select required value={relationshipForm.relationship_type} onChange={(event) => setRelationshipForm({ ...relationshipForm, relationship_type: event.target.value })}>
                    <option value="">Select relationship</option>
                    {allowedRelationshipTypes.map((type) => <option key={type.key} value={type.key}>{type.name}</option>)}
                  </select>
                </label>
                <label className="field field-wide"><span>Notes</span><textarea value={relationshipForm.notes} onChange={(event) => setRelationshipForm({ ...relationshipForm, notes: event.target.value })} /></label>
              </div>
              {relationshipError && <div
                className="error-banner"
                role="group"
                aria-labelledby="relationship-save-error"
                tabIndex={-1}
                ref={focusRelationshipError}
              ><span id="relationship-save-error">{relationshipError}</span></div>}
              <div className="form-actions">
                <Button variant="secondary" onClick={() => {
                  restoreRelationshipFocus.current = true;
                  setShowRelationshipForm(false);
                }}>Cancel</Button>
                <Button variant="primary" disabled={saving} type="submit">Add relationship</Button>
              </div>
            </form>
          )}
          <p className="ops-meta">{relationships.length} relationships</p>
          {relationships.length === 0 ? <p className="empty-state">No relationships yet.</p> : (
            <div className="relationship-list">
              {relationships.map((edge) => {
                const type = relationshipTypes.find((item) => item.key === edge.relationship_type);
                return (
                  <div className="relationship-row" key={edge.id}>
                    <span>
                      <strong>{edge.source_asset_name || assetsById[edge.source_asset_id]?.name || "Unknown"}</strong>
                      {" → "}{type?.name || edge.relationship_type}{" → "}
                      <strong>{edge.target_asset_name || assetsById[edge.target_asset_id]?.name || "Unknown"}</strong>
                      {edge.notes ? ` — ${edge.notes}` : ""}
                    </span>
                    {canDeleteRelationship && <button className="text-button text-danger" onClick={() => removeRelationship(edge)} type="button">Delete</button>}
                  </div>
                );
              })}
            </div>
          )}
        </Section>
      )}

      <section className="knowledge-card"><div className="form-card-header"><div><p className="eyebrow">Knowledge</p><h2>Asset knowledge</h2></div>{knowledgeSummary && (knowledgeSummary.conflict_count > 0 || knowledgeSummary.unresolved_count > 0 || knowledgeSummary.consistency_issue_count > 0) && <StatusBadge status="Needs review" />}</div><div className="knowledge-tabs" role="tablist" aria-label="Asset knowledge views">{[["summary", "Summary"], ["history", "History"], ["raw", "Raw assertions"]].map(([value, label]) => <button aria-selected={knowledgeTab === value} className={knowledgeTab === value ? "active" : ""} key={value} onClick={() => setKnowledgeTab(value)} role="tab" type="button">{label}</button>)}</div>
        {knowledgeTab === "summary" && <AssetKnowledgeSummary groups={knowledgeGroups} />}
        {knowledgeTab === "history" && (Object.keys(factHistory).length === 0 ? <p className="empty-state">No sourced fact history yet.</p> : <div className="knowledge-timeline timeline">{Object.entries(factHistory).flatMap(([predicate, entries]) => entries.map((entry) => ({ ...entry, predicate }))).sort((left, right) => new Date(right.last_observed_at || 0) - new Date(left.last_observed_at || 0)).map((entry) => <TimelineEvent key={entry.assertion_id}><div className="knowledge-timeline-heading"><strong>{entry.predicate.replaceAll("_", " ")}</strong><StatusBadge status={historyStatus(entry)} /></div><p><code>{compactKnowledgeValue(entry.value)}</code> from {entry.source_name || "Unavailable"}</p><small>{entry.last_observed_at ? new Date(entry.last_observed_at).toLocaleString() : "Time unavailable"} · {entry.truth_classification || "Unknown truth classification"}</small></TimelineEvent>)}</div>)}
        {knowledgeTab === "raw" && <AssertionsPanel assertions={assertions} assetsById={assetsById} canDelete={canDeleteAssertions} canRetract={canRetractAssertions} onChanged={refreshAssertions} />}
      </section>
    </div>
  );
}
