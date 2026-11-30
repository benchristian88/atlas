"use client";

import { useState } from "react";
import { IconPreview } from "./asset-icon-picker";
import { Button } from "./button";
import { EntityIdentity } from "./entity-identity";
import { ReconciliationPagination } from "./reconciliation-cards";
import { Section } from "./section";
import styles from "./onboarding.module.css";

const GROUPS_PER_PAGE = 12;
const actionLabels = {
  create_asset: "Create new Asset",
  associate_asset: "Associate discovery identity",
  create_network: "Create Network",
  create_interface: "Create interface",
  confirm_fact: "Accept source fact",
  confirm_configuration: "Confirm observed configuration",
  add_relationship: "Accept relationship",
};
const inventoryTypes = [
  ["asset", "Assets"], ["network", "Shared Networks"], ["other", "Other inventory"],
];

function InventoryValues({ proposed }) {
  if (proposed == null) return null;
  if (typeof proposed !== "object" || Array.isArray(proposed)) return <p>{JSON.stringify(proposed)}</p>;
  return <dl className="review-fields">{Object.entries(proposed).filter(([, field]) => field != null)
    .map(([name, field]) => <div key={name}><dt>{name.replaceAll("_", " ")}</dt>
      <dd>{typeof field === "string" ? field : JSON.stringify(field)}</dd></div>)}</dl>;
}

function InventoryProposal({ item, displayIcon = true }) {
  return <li>
    <strong>{item.label}</strong> · {actionLabels[item.action]}
    {item.target_asset_id && <p>Existing Asset {item.target_asset_name} · <code>{item.target_asset_id}</code></p>}
    {item.source_name && <p className="secondary-text">{item.source_name}</p>}
    {item.references.length > 0 && <ul className={styles.inventoryReferences}>
      {item.references.map((ref, index) => <li key={index}>{ref.prerequisite_id ? "Requires" : "Uses"} {ref.name}
        {ref.target_id && <> · <code>{ref.target_id}</code></>}</li>)}
    </ul>}
    <InventoryValues proposed={item.proposed} />
    {displayIcon && item.icon_suggestion && <IconPreview key={item.icon_suggestion.id} icon={item.icon_suggestion} />}
  </li>;
}

function InventoryRow({ group, selected, includeIcons, excludedIcons, disabled, toggleGroup, toggleIcon }) {
  const [expanded, setExpanded] = useState(false);
  const main = group.items.find(item => ["create_asset", "associate_asset", "create_network"].includes(item.action));
  const detailLabels = [...new Set(group.items.filter(item => item !== main).map(item => item.label))];
  const suggestion = main?.icon_suggestion;
  return <li className={styles.inventoryRow}>
    <div className={styles.inventoryIdentity}>
      <label className={styles.inventoryCheck}>
        <input type="checkbox" checked={selected} disabled={disabled} onChange={() => toggleGroup(group.id)}
          aria-label={`Select inventory group ${group.name}`} />
      </label>
      {["asset", "network"].includes(group.entity_type) && <EntityIdentity type={group.entity_type} record={group} />}
      <div>
        <strong>{group.name}</strong>
        <p className="secondary-text">{group.type_label} · {main ? actionLabels[main.action] : "Add source knowledge"}</p>
        {main?.target_asset_id && <p>Target {main.target_asset_name} · <code>{main.target_asset_id}</code></p>}
        {detailLabels.length > 0 && <p className="secondary-text">
          {detailLabels.slice(0, 3).join(" · ")}
          {detailLabels.length > 3 && <> · {detailLabels.length - 3} more</>}
        </p>}
      </div>
    </div>
    {suggestion && <div className={styles.inventoryIcon}>
      <span className={styles.inventorySuggestion}>Suggested icon · {suggestion.name}</span>
      {includeIcons && selected && <label>
        <input type="checkbox" aria-label={`Apply suggested icon for ${group.name}`}
          checked={!excludedIcons.has(main.id)} disabled={disabled} onChange={() => toggleIcon(main.id)} />
        Apply this icon
      </label>}
    </div>}
    <details onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary aria-label={`Review details for ${group.name}`}>Review {group.items.length} {group.items.length === 1 ? "proposal" : "proposals"}</summary>
      {expanded && <ul className={styles.inventoryFacts}>{group.items.map(item => <InventoryProposal key={item.id} item={item} />)}</ul>}
    </details>
  </li>;
}

export function InventoryGroups({ page, selected, excludeGroups, includeIcons, setIncludeIcons, excludedIcons, toggleIcon,
  unavailable, prepare, focus }) {
  const [query, setQuery] = useState("");
  const [pagination, setPagination] = useState({ page: 0, focus: null });
  const requestedGroup = focus !== pagination.focus ? page.groups.find(group => group.id === focus?.id) : null;
  const search = requestedGroup ? requestedGroup.name : query;
  const filtered = page.groups.filter(group => group.name.toLowerCase().includes(search.trim().toLowerCase()));
  const pageIndex = Math.min(requestedGroup ? 0 : pagination.page, Math.max(0, Math.ceil(filtered.length / GROUPS_PER_PAGE) - 1));
  const visible = filtered.slice(pageIndex * GROUPS_PER_PAGE, (pageIndex + 1) * GROUPS_PER_PAGE);
  const iconCount = page.groups.reduce((total, group) => total + (selected.has(group.id) ?
    group.items.filter(item => item.icon_suggestion && !excludedIcons.has(item.id)).length : 0), 0);

  function toggleGroup(id) {
    excludeGroups(old => {
      const next = new Set(old);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function updatePagination(index, text = search) {
    setQuery(text);
    setPagination({ page: index, focus });
  }

  return <Section title="Review discovered inventory" heading="h3" id="guided-inventory">
    <dl className={styles.inventoryMetrics}>
      <div><dt>New Assets</dt><dd>{page.new_assets}</dd></div>
      <div><dt>Associated facts</dt><dd>{page.associated_facts}</dd></div>
      <div><dt>Needs review</dt><dd>{page.exception_total}</dd></div>
    </dl>
    {page.groups.length ? <>
      <h4>Ready to accept</h4>
      <p role="status">{selected.size} of {page.groups.length} inventory groups selected across all pages.</p>
      <div className={styles.actions}>
        <Button variant="quiet" disabled={unavailable || selected.size === page.groups.length}
          onClick={() => excludeGroups(new Set())}>Select all groups</Button>
        <Button variant="quiet" disabled={unavailable || !selected.size}
          onClick={() => excludeGroups(new Set(page.groups.map(group => group.id)))}>Deselect all groups</Button>
        {page.groups.length > GROUPS_PER_PAGE && <label className="field">Find inventory groups
          <input value={search} type="search" maxLength={255} onChange={event => updatePagination(0, event.target.value)} />
        </label>}
      </div>
      {page.groups.some(group => group.items.some(item => item.icon_suggestion)) && <div className={styles.inventoryOptIn}>
        <label><input type="checkbox" checked={includeIcons} disabled={unavailable}
          onChange={event => setIncludeIcons(event.target.checked)} />
          Apply matched icon suggestions to new Assets
        </label>
        <p className="secondary-text">{includeIcons && `${iconCount} suggestions selected. `}Existing Asset icons are preserved.</p>
      </div>}
      <Button variant="primary" disabled={unavailable || !selected.size} onClick={prepare}>
        Review and accept selected inventory
      </Button>
      {!visible.length && <p>No inventory groups match this search.</p>}
      {inventoryTypes.map(([type, label]) => {
        const groups = visible.filter(group => (["asset", "network"].includes(group.entity_type) ? group.entity_type : "other") === type);
        return groups.length > 0 && <section key={type} className={styles.inventoryType}>
          <h5>{label}</h5>
          <ul>{groups.map(group => <InventoryRow key={group.id} group={group} selected={selected.has(group.id)}
            includeIcons={includeIcons} excludedIcons={excludedIcons} disabled={unavailable} toggleGroup={toggleGroup} toggleIcon={toggleIcon} />)}</ul>
        </section>;
      })}
      <ReconciliationPagination label="Inventory group pages" pageIndex={pageIndex} busy={unavailable}
        hasMore={(pageIndex + 1) * GROUPS_PER_PAGE < filtered.length}
        onPrevious={() => updatePagination(pageIndex - 1)} onNext={() => updatePagination(pageIndex + 1)} />
    </> : <p>No inventory is ready for grouped acceptance.</p>}
    {page.remaining_inventory > 0 && <p>{page.remaining_inventory} additional proposals can be reviewed after this bounded inventory.</p>}
  </Section>;
}

export function InventoryConfirmation({ plan, groups, omitted, siteName }) {
  const approvals = new Map(plan.items.map(item => [item.id, item]));
  const icons = groups.flatMap(group => group.items.filter(item => approvals.get(item.id)?.icon_id)
    .map(item => ({ id: item.id, asset: group.name, name: item.icon_suggestion.name, provider: approvals.get(item.id).icon_id })));
  const assets = plan.items.filter(item => item.action === "create_asset").length;
  return <>
    <p>Accept {plan.items.length} proposals for {siteName}, including {assets} new {assets === 1 ? "Asset" : "Assets"} and their selected dependencies.</p>
    <p>{icons.length} {icons.length === 1 ? "icon suggestion" : "icon suggestions"} selected.</p>
    {icons.length > 0 && <details><summary>Approved icon suggestions</summary>
      <ul>{icons.map(icon => <li key={icon.id}>{icon.asset} · {icon.name} <code>{icon.provider}</code></li>)}</ul>
    </details>}
    {omitted > 0 && <p>{omitted} selected-group {omitted === 1 ? "proposal needs a prerequisite" : "proposals need prerequisites"} from deselected groups and will remain open.</p>}
    <details><summary>Exact proposals and targets</summary>
      <ul className={styles.inventoryFacts}>{groups.map(group => <li key={group.id}>
        <strong>{group.name}</strong>
        <ul className={styles.inventoryFacts}>{group.items.filter(item => approvals.has(item.id))
          .map(item => <InventoryProposal key={item.id} item={item} displayIcon={false} />)}</ul>
      </li>)}</ul>
    </details>
  </>;
}
