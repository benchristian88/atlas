// Authenticated R02 acceptance. Use a fresh disposable Atlas with onboarding enabled.
// Supply the one-time setup code as JSON on stdin.
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { pathToFileURL } from "node:url";

const { chromium } = await import(process.env.ATLAS_PLAYWRIGHT_MODULE
  ? pathToFileURL(process.env.ATLAS_PLAYWRIGHT_MODULE).href : "playwright");
const origin = process.env.ATLAS_BROWSER_BASE_URL || "http://127.0.0.1:31840";
let input = "";
for await (const chunk of process.stdin) input += chunk;
const { code } = JSON.parse(input);
const email = "requirement-browser@example.com";
const password = randomBytes(24).toString("base64url");
const browser = await chromium.launch({ executablePath: process.env.ATLAS_CHROME_PATH, headless: true });
const browserContext = await browser.newContext({ viewport: { width: 1440, height: 950 } });
const page = await browserContext.newPage();
const errors = [];
page.on("pageerror", error => errors.push(error.message));
const button = (name, scope = page) => scope.getByRole("button", { name, exact: true });
const profilePath = "/admin/asset-types/requirements/global";
const name = "Browser hostname requirement";
const table = page.locator(".knowledge-profile-table");
const row = table.getByRole("row").filter({ hasText: name });

async function request(method, path, data, status = 200, headers) {
  const response = await page.evaluate(async ({ method, path, data, headers }) => {
    const res = await fetch("/api" + path, {
      method,
      headers: { "Content-Type": "application/json", ...headers },
      body: data === undefined ? undefined : JSON.stringify(data),
    });
    return { status: res.status, text: await res.text() };
  }, { method, path, data, headers });
  assert.equal(response.status, status, `${method} ${path} ${response.text}`);
  return status === 204 ? null : JSON.parse(response.text);
}

try {
  await page.goto(origin + "/setup");
  await page.getByLabel("Setup code", { exact: true }).fill(code);
  await button("Continue").click();
  await button("Set up a new Atlas").click();
  await page.getByLabel("Name", { exact: true }).fill("Requirement Browser Operator");
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password", { exact: true }).fill(password);
  await button("Create administrator").click();
  await page.waitForURL("**/login");
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await button("Sign in").click();
  await page.waitForURL("**/dashboard");

  const workspace = await request("GET", "/context");
  const [customer] = workspace.customers;
  const site = workspace.sites.find(item => item.customer_id === customer.id);
  const selected = { "X-Atlas-Customer-ID": customer.id, "X-Atlas-Site-ID": site.id };
  const asset = await request("POST", "/assets", {
    customer_id: customer.id, site_id: site.id, asset_type: "virtual_machine", name: "Requirement Browser Asset",
  }, 201);
  const assetPath = `/assets/${asset.id}`;
  const workshop = `/onboarding/${customer.id}/${site.id}`;
  let progress = await request("POST", workshop + "/start");
  progress = await request("PATCH", workshop + "/environment", { version: progress.version, environment_profile: "blank" });
  for (const [suffix, payload] of [
    ["capabilities/skip", {}], ["integrations/decision", { decision: "skipped" }],
    ["discovery-review/decision", { decision: "skipped" }], ["link-services/decision", { action: "skip" }],
  ]) {
    progress = await request("POST", workshop + "/" + suffix, { version: progress.version, ...payload });
  }
  assert.equal(progress.current_stage, "review_ready");

  async function verifyCurrent(expected) {
    await page.goto(origin + assetPath);
    const panel = page.locator(".completeness-panel");
    await panel.getByRole("heading", { name: "Knowledge completeness" }).waitFor();
    const active = panel.locator(".gap-group").getByText(name, { exact: true });
    if (expected) await active.waitFor();
    else assert.equal(await active.count(), 0);
    const completeness = await request("GET", assetPath + "/completeness");
    assert.equal(completeness.summary.open_gap_count, expected);
    assert.equal(completeness.active_gaps.length, expected);

    await page.goto(origin + "/dashboard");
    const gapMetric = page.locator('.dashboard-summary-grid a[href^="/knowledge-gaps?"]');
    const metricCount = gapMetric.locator("strong").filter({ hasText: new RegExp(`^${expected}$`) });
    await metricCount.waitFor();
    await gapMetric.click();
    await page.waitForURL(url => url.pathname === "/knowledge-gaps");
    assert.equal(new URL(page.url()).searchParams.get("requirement_level"), "required_or_conditional");
    await page.locator('.timeline-summary[role="status"]')
      .filter({ hasText: new RegExp(`^${expected} knowledge gap`) }).waitFor();
    if (expected) await page.getByText(name, { exact: true }).waitFor();
    else assert.equal(await page.getByText(name, { exact: true }).count(), 0);
    const gapSummary = await request("GET", "/knowledge-gaps/summary?include_customer_wide=true", undefined, 200, selected);
    assert.equal(gapSummary.open_knowledge_gap_count, expected);

    await page.goto(origin + workshop);
    await page.getByRole("heading", { name: "Review & Ready", exact: true }).waitFor();
    await page.getByText(`${expected} required or conditional Knowledge Gaps are open or deferred.`, { exact: true }).waitFor();
  }

  await page.goto(origin + profilePath);
  await button("Add requirement").click();
  await page.getByLabel("Name *", { exact: true }).fill(name);
  await button("Save requirement").click();
  await button("Deactivate", row).waitFor();
  await row.getByText("Retained gap history.", { exact: false }).waitFor();
  assert.equal(await button("Delete", row).count(), 0);
  const [item] = await request("GET", "/knowledge-requirements?entity_type=asset");
  const initial = (await request("GET", assetPath + "/completeness")).active_gaps[0].id;
  await verifyCurrent(1);

  await page.goto(origin + profilePath);
  await button("Deactivate", row).click();
  await button("Reactivate", row).waitFor();
  await verifyCurrent(0);
  await page.goto(origin + profilePath);
  await button("Reactivate", row).click();
  await button("Deactivate", row).waitFor();
  await verifyCurrent(1);
  const reopened = (await request("GET", assetPath + "/completeness")).active_gaps[0];
  assert.notEqual(reopened.id, initial);
  const refused = await request("DELETE", `/knowledge-requirements/${item.id}`, undefined, 409);
  assert.match(refused.detail, /retained gap history/i);

  await request("PATCH", assetPath, { status: "retired" });
  await verifyCurrent(0);
  await page.goto(origin + assetPath);
  await page.getByText("Current assessment is paused for this retired Asset. Gap history is retained.", { exact: true }).waitFor();
  await page.getByText("Gap history (2)", { exact: true }).click();
  assert.equal(await page.locator(".gap-history").getByText(name, { exact: true }).count(), 2);
  await request("PATCH", assetPath, { status: "active", hostname: "complete.example.test" });
  await verifyCurrent(0);
  await page.goto(origin + profilePath);
  await button("Deactivate", row).click();
  await button("Reactivate", row).click();
  await button("Deactivate", row).waitFor();
  await verifyCurrent(0);

  const unused = await request("POST", "/knowledge-requirements", {
    key: "unused_browser", name: "Unused browser requirement", active: false,
    requirement_level: "recommended", severity: "low",
    rule_type: "field_present", rule_config_json: { field: "hostname" },
  }, 201);
  await page.goto(origin + profilePath);
  const unusedRow = table.getByRole("row").filter({ hasText: unused.name });
  page.once("dialog", dialog => dialog.accept());
  await button("Delete", unusedRow).click();
  await unusedRow.waitFor({ state: "detached" });
  assert.deepEqual(errors, []);
  console.log("PASS: authenticated global requirement lifecycle, Asset retirement and restoration, gap history, Dashboard drill-down, Review & Ready, and deletion.");
} catch (error) {
  console.error("Browser failed at", page.url(), await page.locator("main").innerText().catch(() => ""));
  throw error;
} finally {
  await browser.close();
}
