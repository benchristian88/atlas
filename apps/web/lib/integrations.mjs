export const INTEGRATION_TABS = Object.freeze(["configured", "catalogue", "runtime"]);
export const TRUST_LABELS = Object.freeze({ atlas_official: "Atlas official", approved_publisher: "Approved publisher" });
export const PACKAGING_LABELS = Object.freeze({ docker_compose: "Docker Compose", docker: "Docker", systemd: "Native / systemd", native: "Native / systemd", development: "Development" });

export function integrationTab(value, canViewRuntime = false) {
  return INTEGRATION_TABS.includes(value) && (value !== "runtime" || canViewRuntime) ? value : "configured";
}

export function connectorState(entry) {
  if (entry?.package_available === false && entry?.verification_status === "metadata_only" && entry?.state === "unavailable") return "bundle_not_released";
  return entry?.state || "unknown";
}

export function filterConnectors(entries = [], search = "", state = "") {
  const query = search.trim().toLowerCase();
  return entries.filter(entry => (!state || connectorState(entry) === state) && (!query || [entry.name, entry.description, entry.publisher, entry.category, entry.connector_id].filter(Boolean).join(" ").toLowerCase().includes(query)));
}

function connectorCardRank(entry) {
  if (entry.installed || entry.installed_version) return 0;
  const state = connectorState(entry);
  if (state === "installable") return 1;
  if (state === "bundle_not_released") return 3;
  return 2;
}

export function orderConnectorCards(entries) {
  return [...entries].sort((left, right) => connectorCardRank(left) - connectorCardRank(right));
}

// Actions are based on backend-approved identities, never a user-supplied URL or path.
export function connectorActions(entry, canManage = false) {
  if (!canManage || !Array.isArray(entry?.supported_actions)) return [];
  const actions = [];
  for (const action of entry.supported_actions) {
    if (action === "remove" && entry.installed_version) actions.push({ action, label: "Remove package", method: "DELETE", path: `/installed-connectors/${encodeURIComponent(entry.connector_id)}` });
    if (!["install", "update", "rollback"].includes(action) || entry.verification_status !== "verified" || entry.package_available !== true) continue;
    const version = action === "rollback" ? entry.rollback_version : entry.version;
    const digest = action === "rollback" ? entry.rollback_digest : entry.digest;
    if (typeof version !== "string" || !version || typeof digest !== "string" || !/^[a-f0-9]{64}$/.test(digest)) continue;
    if (!["compatible", "installable", "installed", "update_available"].includes(entry.state)) continue;
    actions.push({ action, label: { install: "Install Connector", update: "Update package", rollback: "Roll back package" }[action], method: "POST", path: `/integration-catalogue/${encodeURIComponent(entry.connector_id)}/${action === "install" ? "install" : "activate"}`, body: { version, digest } });
  }
  return actions;
}

export function formatIntegrationTime(value) {
  if (!value) return "Not checked";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Not checked" : date.toLocaleString();
}

export function runtimeErrorMessage(value) {
  return { runtime_unavailable: "Atlas could not reach the local runtime. Check the runtime service and refresh health.", runtime_baseline_mismatch: "The runtime does not match its approved baseline. Update the runtime through your Atlas installation." }[value] || (value ? "Runtime health could not be verified. Check the runtime service and refresh health." : "");
}

export function runtimeOperations(capabilities) {
  const values = Array.isArray(capabilities) ? capabilities : capabilities?.operations;
  return Array.isArray(values) ? values.filter(value => typeof value === "string") : [];
}

// Presentation only. Backend acceptance and package eligibility remain separate.
const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
const displayText = (value, fallback, limit = 1000) => typeof value === "string" && value.trim() ? value.trim().slice(0, limit) : fallback;
const timestamp = value => typeof value === "string" && value.length <= 64 && !Number.isNaN(Date.parse(value)) ? value : null;

export function officialConnectorMetadata(entry) {
  if (!record(entry)) return null;
  const manifest = record(entry.manifest) ? entry.manifest : {};
  const display = record(manifest.display) ? manifest.display : {};
  return {
    connector_id: displayText(entry.connector_id, displayText(manifest.id, "Unknown connector", 100), 100),
    version: displayText(entry.version, displayText(manifest.version, "Not specified", 64), 64),
    name: displayText(display.name, "Unnamed connector", 255),
    description: displayText(display.description, "No description supplied."),
    category: displayText(display.category, "Not specified", 100),
    publisher: displayText(manifest.publisher?.name, "Not specified", 255),
    licence: displayText(manifest.licensing?.licence, "Not specified", 255),
    source: "official",
    digest: typeof manifest.distribution?.bundle_digest === "string" ? manifest.distribution.bundle_digest.replace(/^sha256:/, "") : entry.digest,
    manifest_version: displayText(manifest.manifest_version, "Not specified", 32),
    verification_status: "metadata_only",
    supported_actions: [],
    state: entry.status === "withdrawn" ? "withdrawn" : remoteInstallSelection(entry) ? "installable" : "unavailable",
    withdrawn: entry.status === "withdrawn",
    packageAvailable: entry.package_available === true,
    installSelection: remoteInstallSelection(entry),
    required_unresolved_mappings: entry.required_unresolved_mappings,
    source_versions: manifest.source_versions,
  };
}

// Semantic version precedence, including prereleases. Build metadata does not
// change precedence; the full version string still identifies the package.
function compareConnectorVersions(left, right) {
  const parts = value => /^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$/.exec(value || "");
  const a = parts(left), b = parts(right);
  if (!a || !b) return String(left || "").localeCompare(String(right || ""), "en");
  for (let index = 1; index <= 3; index++) {
    const delta = BigInt(a[index]) - BigInt(b[index]);
    if (delta) return delta > 0n ? 1 : -1;
  }
  if (!a[4] || !b[4]) return a[4] ? -1 : b[4] ? 1 : 0;
  const ap = a[4].split("."), bp = b[4].split(".");
  for (let index = 0; index < Math.max(ap.length, bp.length); index++) {
    if (ap[index] === undefined || bp[index] === undefined) return ap[index] === undefined ? -1 : 1;
    if (ap[index] === bp[index]) continue;
    const an = /^\d+$/.test(ap[index]), bn = /^\d+$/.test(bp[index]);
    if (an && bn) return BigInt(ap[index]) > BigInt(bp[index]) ? 1 : -1;
    if (an !== bn) return an ? -1 : 1;
    return ap[index] > bp[index] ? 1 : -1;
  }
  return 0;
}

// A presentation projection only. Never spread a bundled package's digest,
// verification or supported actions into an official/installed release.
export function reconcileConnectorCatalogue(localEntries = [], status = null, installedEntries = []) {
  const groups = new Map();
  const group = id => {
    if (!groups.has(id)) groups.set(id, { local: null, installed: null, official: [] });
    return groups.get(id);
  };
  for (const entry of localEntries) group(entry.connector_id).local = { ...entry, source: "bootstrap" };
  for (const entry of installedEntries) group(entry.connector_id).installed = entry;
  if (status?.trusted_remote_available) for (const entry of status.entries) group(entry.connector_id).official.push(entry);
  return [...groups.values()].map(({ local, installed, official }) => {
    const releases = [...official].sort((a, b) => compareConnectorVersions(b.version, a.version) || String(a.digest).localeCompare(String(b.digest)));
    const available = releases.find(entry => !entry.withdrawn);
    const sameBundle = local?.package_available && local.verification_status === "verified"
      && !["withdrawn", "unavailable"].includes(local.state)
      && local.version === available?.version && local.digest === available?.digest;
    const primary = installed || (sameBundle ? local : available) || local || releases[0];
    // An older API may report only an installed version. Keep that fact distinct
    // from the displayed release rather than pretending its Manifest is installed.
    const installedVersion = installed?.version || local?.installed_version || null;
    const newerThanInstalled = !installedVersion || compareConnectorVersions(available?.version, installedVersion) > 0;
    const installEntry = available?.installSelection && !sameBundle && newerThanInstalled ? available : null;
    const history = releases.filter(entry => entry !== primary);
    if (local && local !== primary && local.version) history.push(local);
    const localActionEntry = primary === local || primary === installed ? primary : null;
    const showBundledAction = local && local !== localActionEntry
      && (!installedVersion || compareConnectorVersions(local.version, installedVersion) > 0)
      && (local.supported_actions?.some(action => ["install", "update"].includes(action))
        || local.state === "update_requires_configuration");
    return { ...primary, installed_version: installedVersion, installed,
      availableRelease: available && available !== primary && !sameBundle ? available : null,
      installEntry, history,
      localActionEntry,
      bundledActionEntry: showBundledAction ? local : null,
      state: installed ? "installed" : primary.state,
      verification_status: primary.verification_status,
    };
  }).sort((a, b) => a.name.localeCompare(b.name, "en") || a.connector_id.localeCompare(b.connector_id, "en"));
}

export function readOfficialCatalogueStatus(value, { requireEntries = true } = {}) {
  if (!record(value) || typeof value.trusted_remote_available !== "boolean"
      || !["idle", "in_progress", "failed"].includes(value.refresh_state)
      || (requireEntries && !Array.isArray(value.entries))
      || (Array.isArray(value.entries) && value.entries.length > 200)
      || (value.trusted_remote_available && (!Number.isSafeInteger(value.sequence) || value.sequence < 1
        || typeof value.content_digest !== "string" || !/^[a-f0-9]{64}$/.test(value.content_digest)))) {
    throw new Error("Unexpected official catalogue status");
  }
  const status = {
    trusted_remote_available: value.trusted_remote_available,
    sequence: value.trusted_remote_available ? value.sequence : null,
    content_digest: value.trusted_remote_available ? value.content_digest : null,
    schema_version: displayText(value.schema_version, "Not recorded", 32),
    refresh_state: value.refresh_state,
    // Error codes are used only to select bounded, release-owned messages.
    last_error_code: typeof value.last_error_code === "string" ? value.last_error_code.slice(0, 100) : null,
    source_conflict: Boolean(value.source_conflict),
    entries: value.trusted_remote_available && Array.isArray(value.entries) ? value.entries.map(officialConnectorMetadata).filter(Boolean) : [],
  };
  for (const key of ["generated_at", "accepted_at", "last_attempt_at", "last_download_at", "last_authenticity_verified_at", "last_confirmed_current_at", "next_attempt_at"]) status[key] = timestamp(value[key]);
  return status;
}

export function formatOfficialCatalogueTime(value) {
  return timestamp(value) ? new Date(value).toLocaleString() : "Not recorded";
}

export function officialCatalogueBlocked(status, now = Date.now()) {
  return status?.refresh_state === "in_progress" || Boolean(status?.next_attempt_at && Date.parse(status.next_attempt_at) > now);
}

export function officialCatalogueSummary(status) {
  if (!status) return "Official catalogue status is unavailable.";
  if (status.trusted_remote_available) return "Trusted catalogue previously accepted.";
  if (!status.last_attempt_at && !status.last_error_code && !status.source_conflict && status.refresh_state === "idle") return "The official catalogue has not yet been checked.";
  return "No trusted official catalogue has been accepted.";
}

export function officialCatalogueDiagnostic(status) {
  if (status?.source_conflict) return "The official source conflicts with retained catalogue history. An administrator should investigate; previously accepted metadata is retained.";
  if (status?.last_error_code === "source_rate_limited") return "The catalogue provider has temporarily limited requests. Wait until the next permitted check.";
  if (["source_unavailable", "source_timeout", "source_tls_failed"].includes(status?.last_error_code)) {
    return "Atlas could not reach the official catalogue. The bundled catalogue remains available. Try again after the next permitted check.";
  }
  if (["catalogue_state_unavailable", "catalogue_persistence_failed"].includes(status?.last_error_code)) return "Atlas could not update official catalogue status. Reload status before trying again.";
  return status?.trusted_remote_available
    ? "The official catalogue could not be verified. Previously accepted metadata is retained; its last confirmation has not been renewed."
    : "The official catalogue could not be verified. No new catalogue was accepted.";
}

export function officialCatalogueRequestError(error) {
  if (error?.status === 401) return "Your session has expired. Sign in again to view official catalogue status.";
  if (error?.status === 403) return "You do not have permission to access official catalogue status or checks.";
  return "Atlas could not complete the official catalogue request. This does not establish a verification failure. Reload official status before checking again. The local catalogue remains available.";
}

export function connectorInstallError(error) {
  if (error?.status === 401) return "Your session has expired. Sign in again to install a Connector.";
  if (error?.status === 403) return "You do not have permission to install Connectors.";
  const detail = error?.details?.detail;
  if (detail === "Legacy configured connections must be migrated before changing this Connector package") {
    return "Migrate legacy connections before changing this Connector package.";
  }
  if (detail === "Wait for active discovery runs to settle before changing this Connector package") {
    return "Wait for active discovery runs to finish before changing this Connector package.";
  }
  const code = detail?.code;
  const retryAt = timestamp(detail?.retry_at);
  if (retryAt && ["source_rate_limited", "source_unavailable"].includes(code)) {
    return `The catalogue provider asked Atlas to wait until ${new Date(retryAt).toLocaleString()}. Use an eligible bundled package or retry after that time.`;
  }
  if (error?.status === 429 || code === "source_rate_limited") {
    return "The catalogue provider has temporarily limited requests. Wait before retrying or use an available bundled package.";
  }
  if (["remote_catalogue_confirmation_required", "remote_install_confirmation_mismatch", "remote_package_not_eligible",
    "remote_release_changed", "channel_changed", "package_selection_stale", "connector_not_in_catalogue", "source_not_found"].includes(code)) {
    return "The catalogue or selected package changed. Reload the catalogue and review the current package.";
  }
  if (["incompatible", "runtime_update_required"].includes(code)) {
    return "This package requires a compatible Atlas runtime. Check the runtime baseline and install an approved runtime update if required.";
  }
  if (["source_unavailable", "source_timeout", "source_forbidden", "source_tls_failed",
    "truncated_source_response"].includes(code)) {
    return "Atlas could not retrieve the official package. Check provider availability or use an available bundled package.";
  }
  const messages = {
    required_mappings_unresolved: "Resolve the required mappings for this Connector version before installing.",
    runtime_unavailable: "The local runtime is unavailable. Restore runtime health before installing.",
    remote_install_requires_docker: "Remote installation requires Docker Compose. Use the bundled package or operator staging on native installations.",
    update_requires_configuration: "Review the dependent connections in Integrations before updating the Connector.",
    newer_package_installed: "A newer Connector version is already installed. Reload the catalogue to see the installed version.",
    bundled_package_withdrawn: "The official catalogue withdrew this package. Choose an eligible Connector release.",
    bundled_package_identity_conflict: "This package conflicts with retained official release identity. Choose a verified eligible release.",
    historical_bundle_requires_recovery: "This historical package requires an authorized recovery handoff.",
    package_operation_in_progress: "A Connector package operation is already in progress. Wait for it to finish and reload the catalogue.",
  };
  if (Object.hasOwn(messages, code)) return messages[code];
  if (typeof code === "string") {
    return "Atlas could not verify or stage the package. Reload the catalogue and use a verified package.";
  }
  return "Atlas could not install the Connector. Reload the catalogue and check runtime health before trying again.";
}

export function guidedSetupReturnPath(value) {
  const id = "[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}";
  return typeof value === "string" && new RegExp(`^/onboarding/${id}/${id}$`, "i").test(value) ? value : null;
}

export function connectorMappingsHref(entry, returnTo) {
  const query = new URLSearchParams({ version: entry.version });
  if (returnTo) query.set("returnTo", returnTo);
  return `/integrations/mappings/${encodeURIComponent(entry.connector_id)}?${query}`;
}

// The backend revalidates every field against retained current signed metadata.
export function remoteInstallSelection(entry) {
  if (!record(entry) || entry.eligible_for_install !== true || entry.status !== "active"
      || typeof entry.connector_id !== "string" || !/^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$/.test(entry.connector_id)
      || typeof entry.version !== "string" || !entry.version || entry.version.length > 64
      || !Number.isSafeInteger(entry.catalogue_sequence) || entry.catalogue_sequence < 2
      || !Number.isSafeInteger(entry.release_asset_id) || entry.release_asset_id < 1
      || typeof entry.catalogue_digest !== "string" || !/^[a-f0-9]{64}$/.test(entry.catalogue_digest)
      || typeof entry.digest !== "string" || !/^[a-f0-9]{64}$/.test(entry.digest)) return null;
  return Object.freeze({ source: "official", version: entry.version, digest: entry.digest,
    catalogue_sequence: entry.catalogue_sequence, catalogue_digest: entry.catalogue_digest,
    release_asset_id: entry.release_asset_id, confirm: "install" });
}
