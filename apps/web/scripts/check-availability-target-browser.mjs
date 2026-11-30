// Run against a disposable, initialized Atlas with a production frontend.
// Supply administrator credentials as {"email","password"} on stdin.
import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { mkdir, writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";

const { chromium } = await import(process.env.ATLAS_PLAYWRIGHT_MODULE
  ? pathToFileURL(process.env.ATLAS_PLAYWRIGHT_MODULE).href : "playwright");
const origin = process.env.ATLAS_BROWSER_BASE_URL || "http://127.0.0.1:55306";
const output = process.env.ATLAS_BROWSER_OUTPUT || "/tmp/atlas-availability-target-browser";
const analysisPath = "/api/dependency-analysis";
let input = "";
for await (const chunk of process.stdin) input += chunk;
const administrator = JSON.parse(input);
await mkdir(output, { recursive: true });

const browser = await chromium.launch({ executablePath: process.env.ATLAS_CHROME_PATH, headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 950 }, reducedMotion: "reduce" });
const page = await context.newPage();
const toolbar = page.locator(".graph-toolbar");
const inspector = page.getByRole("complementary", { name: "Graph inspector" });
const scenario = page.getByRole("region", { name: "Hypothetical scenario" });
const button = (name, area = page) => area.getByRole("button", { name, exact: true });
const toolbarPreview = toolbar.getByRole("button", { name: /^Preview unavailable/ });
const inspectorPreview = button("Preview unavailable", inspector);
const focusAction = button("Focus in graph", inspector);
const key = entity => `${entity.type}:${entity.id}`;
const node = entity => page.locator(`[data-node-key="${key(entity)}"]`);
const heading = (name, area = inspector) => area.getByRole("heading", { name, exact: true });
const focusInUrl = () => new URL(page.url()).searchParams.get("focus");
const evidence = { scenarios: [], layouts: [], denied: [], checks: [] };
const errors = [];
page.on("pageerror", error => errors.push(error.message));
let analysisRequests = 0;
const isAnalysis = url => new URL(url).pathname === analysisPath;
page.on("request", request => { if (isAnalysis(request.url())) analysisRequests++; });

async function login(tab, { email, password }) {
  await tab.goto(origin + "/login");
  await tab.getByLabel("Email", { exact: true }).fill(email);
  await tab.getByLabel("Password", { exact: true }).fill(password);
  await button("Sign in", tab).click();
  await tab.waitForURL("**/dashboard");
}

async function api(actor, method, path, data, status = 200, headers) {
  const response = await actor.request.fetch(origin + "/api" + path, { method, data, headers });
  assert.equal(response.status(), status, `${method} ${path}`);
  return response.json();
}

function scopeHeaders({ customer_id, site_id }) {
  return { "X-Atlas-Customer-ID": customer_id, "X-Atlas-Site-ID": site_id };
}

async function openFocus(entity) {
  const url = new URL(origin + "/knowledge-graph");
  url.searchParams.set("focus", key(entity));
  await page.goto(url.href);
  await heading(entity.name).waitFor();
}

async function select(entity) {
  await node(entity).click();
  await heading(entity.name).waitFor();
}

async function noPreview() {
  assert.equal(await toolbarPreview.count(), 0);
  assert.equal(await inspectorPreview.count(), 0);
}

async function inspectorActions(entity) {
  await heading(entity.name).waitFor();
  await inspectorPreview.waitFor();
  assert.equal(await toolbarPreview.count(), 0);
  const actions = inspector.locator(".inspector-actions");
  assert.deepEqual(await actions.locator("button, a").allTextContents(), [
    "Focus in graph", `Open ${entity.type}`, "Preview unavailable",
  ]);
  assert.equal(await actions.getByRole("link").getAttribute("href"), `/${entity.type}s/${entity.id}`);
  assert.deepEqual(await actions.evaluate(element => [
    element.previousElementSibling.tagName, element.nextElementSibling.textContent,
  ]), ["DL", "Knowledge completeness"]);
}

async function tabToPreview() {
  await focusAction.focus();
  await page.keyboard.press("Tab");
  assert.equal(await inspector.locator(".inspector-actions a").evaluate(element => element === document.activeElement), true);
  await page.keyboard.press("Tab");
  assert.ok(await inspectorPreview.evaluate(element => element === document.activeElement &&
    element.matches(":focus-visible") && getComputedStyle(element).outlineStyle === "solid"));
}

function payload(entity) {
  return { focus_type: entity.type, focus_id: entity.id, state: "unavailable" };
}

async function preview(label, entity, activate, scope) {
  const [response] = await Promise.all([page.waitForResponse(reply => isAnalysis(reply.url())), activate()]);
  assert.equal(response.status(), 200);
  assert.equal(new URL(response.url()).searchParams.get("site_viewpoint"), "true");
  const request = response.request();
  assert.deepEqual(request.postDataJSON(), payload(entity));
  for (const [header, value] of Object.entries(scopeHeaders(scope))) {
    assert.equal(request.headers()[header.toLowerCase()], value);
  }
  const result = await response.json();
  assert.equal(result.focus_key, key(entity));
  assert.equal(result.focus.entity_id, entity.id);
  assert.equal(result.scenario_state, "unavailable");
  assert.match(result.assumption, /Hypothetical consequences.*not verified live health/);
  await scenario.getByText(`Scenario: ${entity.name} unavailable`, { exact: true }).waitFor();
  await scenario.getByText(result.assumption, { exact: true }).waitFor();
  await node(entity).waitFor();
  await inspector.getByText("Scenario assumption", { exact: true }).waitFor();
  await noPreview();
  evidence.scenarios.push({ label, request: request.postDataJSON(), response: result });
  return result;
}

async function exit(entity) {
  await button("Exit analysis").click();
  await scenario.waitFor({ state: "hidden" });
  assert.equal(focusInUrl(), key(entity));
}

try {
  await login(page, administrator);
  const get = (path, headers) => api(context, "GET", path, undefined, 200, headers);
  const post = (path, data) => api(context, "POST", path, data, 201);
  const { display_name } = await get("/auth/me");
  const suffix = randomUUID().slice(0, 8);
  async function createSite(customer, name) {
    const site = await post("/sites", { customer_id: customer.id, name });
    return { customer_id: customer.id, site_id: site.id };
  }
  const customer = await post("/customers", { name: `R03 Homelab ${suffix}` });
  const foreign = await post("/customers", { name: `R03 Separate Customer ${suffix}` });
  const scope = await createSite(customer, "DNS Homelab");
  const sibling = await createSite(customer, "Secondary Site");
  const otherScope = await createSite(foreign, "Independent Site");
  const [types, levels, relationships, roles] = await Promise.all(
    ["/service-types", "/criticality-levels", "/relationship-types", "/roles"].map(path => get(path))
  );
  const relationship_type_id = relationships.find(type => type.key === "depends_on").id;
  const service = async name => ({ ...await post("/services", {
    ...scope, name, service_type_id: types.find(type => type.key === "application_service").id,
    criticality_level_id: levels.find(level => level.key === "medium").id,
  }), type: "service" });
  const asset = async (name, location = scope) => ({
    ...await post("/assets", { ...location, name, asset_type: "application" }), type: "asset",
  });
  const dns = await service("DNS");
  const proxy = await service("Reverse Proxy");
  const primary = await asset("AdGuard Home Primary");
  const secondary = await asset("AdGuard Home Secondary " + "RedundantResolverForTheHomelab".repeat(6));
  const remote = await asset("Unshared AdGuard Site", sibling);
  const other = await asset("Unshared AdGuard Customer", otherScope);
  const businessFunction = {
    ...await post("/business-functions", { ...scope, name: "Household connectivity" }), type: "business_function",
  };
  await post(`/services/${dns.id}/business-functions`, { business_function_id: businessFunction.id });
  const assetDependencyIds = [];
  for (const provider of [primary, secondary]) {
    const dependency = await post(`/services/${dns.id}/asset-dependencies`, { asset_id: provider.id, relationship_type_id });
    assetDependencyIds.push(dependency.id);
  }
  const group = await post(`/services/${dns.id}/dependency-groups`, {
    name: "DNS resolvers", strategy: "any", requirement: "required", failure_effect: "unavailable",
    asset_dependency_ids: assetDependencyIds,
  });
  const downstream = await post(`/services/${proxy.id}/service-dependencies`, { target_service_id: dns.id, relationship_type_id });
  await post(`/services/${proxy.id}/dependency-groups`, {
    name: "DNS resolution", strategy: "all", requirement: "required", failure_effect: "unavailable",
    service_dependency_ids: [downstream.id],
  });
  const viewer = { email: `availability-viewer-${suffix}@example.com`, password: randomBytes(24).toString("base64url") };
  await post("/users", {
    email: viewer.email, temporary_password: viewer.password, display_name: "Availability Viewer",
    force_password_change: false,
    assignments: [{ role_id: roles.find(role => role.name === "Viewer").id, scope_type: "site", ...scope }],
  });
  function snapshot() {
    return Promise.all([
      `/assets/${primary.id}`, `/assets/${secondary.id}`, `/services/${dns.id}`, `/services/${proxy.id}`,
      `/services/${dns.id}/asset-dependencies`, `/services/${dns.id}/dependency-groups`,
      `/services/${proxy.id}/service-dependencies`, `/services/${proxy.id}/dependency-groups`,
      `/services/${dns.id}/history`, `/services/${proxy.id}/history`,
      `/audit-events?customer_id=${scope.customer_id}`,
    ].map(path => get(path, scopeHeaders(scope))));
  }
  const before = await snapshot();
  await page.goto(origin + "/knowledge-graph");
  const selectCustomer = id => page.getByRole("combobox", { name: "Active customer" }).selectOption(id);
  await page.getByRole("combobox", { name: "Active customer" }).locator(`option[value="${scope.customer_id}"]`).waitFor({ state: "attached" });
  await selectCustomer(scope.customer_id);
  await page.getByRole("combobox", { name: "Active site" }).selectOption(scope.site_id);

  function assertRedundancy(result, unavailable, alternate) {
    assert.equal(result.results.length, 1);
    const [row] = result.results;
    assert.equal(row.service.key, key(dns));
    assert.equal(row.state, "unaffected");
    const [reason] = row.reasons;
    assert.equal(reason.dependency_group_id, group.id);
    assert.equal(reason.dependency_strategy, "any");
    assert.equal(reason.dependency_requirement, "required");
    assert.equal(reason.satisfaction, "satisfied");
    assert.equal(reason.code, "set_satisfied");
    assert.deepEqual(Object.fromEntries(reason.members.map(member => [member.entity.key, member.state])), {
      [key(unavailable)]: "unavailable", [key(alternate)]: "unaffected",
    });
  }
  function assertDnsUnavailable(result) {
    assert.deepEqual(result.results.map(row => [row.service.key, row.state, row.classification]), [
      [key(proxy), "unavailable", "direct"],
    ]);
    assert.equal(result.results[0].reasons[0].code, "set_unsatisfied");
  }

  await openFocus(dns);
  await node(primary).focus();
  await page.keyboard.press("Enter");
  await heading(primary.name).waitFor();
  assert.equal(focusInUrl(), key(dns));
  await inspectorActions(primary);
  await tabToPreview();
  await page.screenshot({ path: `${output}/after-selected-keyboard.png` });
  const first = await preview("Asset selected from DNS Focus", primary, () => page.keyboard.press("Enter"), scope);
  assertRedundancy(first, primary, secondary);
  await exit(primary);
  await inspectorActions(primary);
  assertRedundancy(await preview("Asset after Exit analysis", primary, () => inspectorPreview.click(), scope), primary, secondary);
  await exit(primary);

  await openFocus(dns);
  await select(primary);
  assertRedundancy(await preview("inspector from DNS Focus", primary, () => inspectorPreview.click(), scope), primary, secondary);
  await select(dns);
  await inspector.getByText("Unaffected by this scenario", { exact: true }).waitFor();
  await page.screenshot({ path: `${output}/after-inspector-dns-unaffected.png` });
  await exit(primary);
  await inspectorActions(dns);
  assertDnsUnavailable(await preview("DNS selected after Exit analysis", dns, () => inspectorPreview.click(), scope));
  await exit(dns);

  await openFocus(primary);
  await select(dns);
  await inspectorActions(dns);
  assertDnsUnavailable(await preview("inspector for selected DNS from Asset Focus", dns, async () => {
    await tabToPreview();
    await page.keyboard.press("Space");
  }, scope));
  await exit(dns);

  await openFocus(dns);
  const detailRequest = url => url.pathname === "/api/operational-graph" &&
    url.searchParams.get("focus_id") === primary.id && !url.searchParams.has("include_retired");
  const releaseDetail = Promise.withResolvers();
  await page.route(detailRequest, async route => {
    await releaseDetail.promise;
    await route.continue();
  }, { times: 1 });
  await Promise.all([page.waitForRequest(request => detailRequest(new URL(request.url()))), select(primary)]);
  await select(secondary);
  const superseded = page.waitForResponse(reply => detailRequest(new URL(reply.url())));
  releaseDetail.resolve();
  await superseded;
  await inspectorActions(secondary);
  assertRedundancy(await preview("Superseding selected Asset", secondary, () => inspectorPreview.click(), scope), secondary, primary);
  await exit(secondary);

  await openFocus(dns);
  const beforeIneligible = analysisRequests;
  await select(primary);
  await page.locator(`[data-group-id="${group.id}"]`).click();
  await heading(group.name).waitFor();
  await inspector.getByText("Any one is sufficient", { exact: true }).waitFor();
  await noPreview();
  await select(businessFunction);
  await noPreview();
  await button("Overview", toolbar).click();
  await heading("Explore your environment").waitFor();
  await noPreview();
  assert.equal(analysisRequests, beforeIneligible);
  evidence.checks.push("Dependency group, Business Function and empty Overview offered no preview or request");

  await openFocus(dns);
  await select(secondary);
  const siteProjection = url => url.pathname === "/api/operational-graph" && url.searchParams.has("include_retired");
  const releaseGraph = Promise.withResolvers();
  await page.route(siteProjection, async route => {
    await releaseGraph.promise;
    await route.continue();
  }, { times: 1 });
  const beforeSwitch = analysisRequests;
  const [siteRequest] = await Promise.all([
    page.waitForRequest(request => siteProjection(new URL(request.url()))),
    page.getByRole("combobox", { name: "Active site" }).selectOption(sibling.site_id),
  ]);
  assert.equal(siteRequest.headers()["x-atlas-site-id"], sibling.site_id);
  await page.getByRole("status").filter({ hasText: "Loading Knowledge Graph" }).waitFor();
  await noPreview();
  assert.equal(await node(secondary).count(), 0);
  releaseGraph.resolve();
  await inspectorActions(dns);
  await selectCustomer(otherScope.customer_id);
  await page.getByRole("alert").filter({ hasText: "Record not found" }).waitFor();
  await noPreview();
  assert.equal(await node(secondary).count(), 0);
  await button("Overview", toolbar).click();
  await select(other);
  await inspectorActions(other);
  assert.equal(analysisRequests, beforeSwitch);
  await selectCustomer(scope.customer_id);
  await page.getByRole("combobox", { name: "Active site" }).selectOption(scope.site_id);
  evidence.checks.push("Site and Customer switching dropped the old selection and waited for authorized graph data");

  for (const theme of ["light", "dark"]) {
    await api(context, "PATCH", "/auth/profile", { display_name, theme_mode: theme });
    await page.setViewportSize({ width: 1440, height: 950 });
    await openFocus(dns);
    await select(secondary);
    assert.equal(await page.locator("html").getAttribute("data-theme"), theme);
    for (const width of [1440, 1024, 800, 390]) {
      await page.setViewportSize({ width, height: 950 });
      await inspectorActions(secondary);
      const fits = await inspector.locator(".inspector-actions").evaluate(area => {
        const bounds = area.getBoundingClientRect();
        return [...area.children].every(control => {
          const box = control.getBoundingClientRect();
          return box.left >= bounds.left && box.right <= bounds.right + 1;
        }) && document.documentElement.scrollWidth <= innerWidth + 1;
      });
      assert.ok(fits, `${theme} at ${width}px`);
      await tabToPreview();
      evidence.layouts.push({ theme, width, fits, keyboardFocusVisible: true });
      await inspector.screenshot({ path: `${output}/inspector-${theme}-${width}.png` });
    }
  }

  const viewerContext = await browser.newContext();
  const viewerPage = await viewerContext.newPage();
  await login(viewerPage, viewer);
  const allowed = await api(viewerContext, "POST", "/dependency-analysis?site_viewpoint=true", payload(primary), 200, scopeHeaders(scope));
  assertRedundancy(allowed, primary, secondary);
  for (const entity of [remote, other]) {
    const denial = await api(viewerContext, "POST", "/dependency-analysis?site_viewpoint=true", payload(entity), 404, scopeHeaders(scope));
    assert.deepEqual(denial, { detail: "Record not found" });
    evidence.denied.push({ request: payload(entity), status: 404, response: denial });
  }
  await viewerContext.close();
  evidence.checks.push("Site-scoped read-only Viewer could preview in scope and received non-disclosing 404s for another Site and Customer");

  assert.deepEqual(await snapshot(), before);
  assert.deepEqual(errors, []);
  evidence.checks.push("Canonical Assets, Services, dependency relationships, groups, change history and audit snapshot remained identical");
  await writeFile(`${output}/evidence.json`, JSON.stringify(evidence, null, 2));
  console.log(JSON.stringify({
    previews: evidence.scenarios.length, layouts: evidence.layouts.length, denials: evidence.denied.length,
    checks: evidence.checks, output,
  }, null, 2));
} finally {
  await browser.close();
}
