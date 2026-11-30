// Run against a disposable migrated Atlas through its production HTTP gateway.
// A setup code goes in ATLAS_F1_SETUP_FILE. Store screenshots outside the repo.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { existsSync } from "node:fs";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { fileURLToPath, pathToFileURL } from "node:url";

const { chromium } = await import(process.env.ATLAS_PLAYWRIGHT_MODULE
  ? pathToFileURL(process.env.ATLAS_PLAYWRIGHT_MODULE).href : "playwright");

const origin = process.env.ATLAS_BROWSER_BASE_URL;
assert.match(origin, /^http:/);
const host = new URL(origin).hostname;
assert.ok(host !== "localhost" && !host.startsWith("127.") && !host.includes(":"));
const output = process.env.ATLAS_BROWSER_OUTPUT;
const baseline = process.env.ATLAS_F1_BASELINE === "true";
const layoutsOnly = process.env.ATLAS_F1_LAYOUTS_ONLY === "true";
const mode = baseline ? "before" : "after";
const code = (await readFile(process.env.ATLAS_F1_SETUP_FILE, "utf8")).split("\n").find(line => line.startsWith("    ")).trim();
await mkdir(output, { recursive: true });
const browser = process.env.ATLAS_F1_BROWSER_WS
  ? await chromium.connect(process.env.ATLAS_F1_BROWSER_WS)
  : await chromium.launch({ executablePath: process.env.ATLAS_CHROME_PATH, headless: true });
const authState = process.env.ATLAS_F1_AUTH_STATE;
const reused = Boolean(authState && existsSync(authState));
const session = await browser.newContext(reused ? { storageState: authState } : {});
const page = await session.newPage();
const errors = [];
page.on("pageerror", error => errors.push(error.message));
const apiDirectory = fileURLToPath(new URL("../../api/", import.meta.url));
const review = "/reconciliation-entities/discovery-review";

const action = (scope, name) => scope.getByRole("button", { name, exact: true });
const heading = (scope, name) => scope.getByRole("heading", { name, exact: true });

async function request(method, path, status, data, headers) {
  const response = await session.request.fetch(origin + "/api" + path, { method, data, headers, timeout: 120000 });
  assert.equal(response.status(), status, `${method} ${path}: ${await response.text()}`);
  return status === 204 ? null : response.json();
}

function fixture(...ids) {
  return execFileSync(process.env.ATLAS_F1_TEST_PYTHON || ".venv/bin/python",
    ["-m", "tests.fixtures.discovery_inventory", ...ids], { cwd: apiDirectory, encoding: "utf8" });
}

async function site(customer, name) {
  const created = await request("POST", "/sites", 201, { customer_id: customer, name });
  const path = `/onboarding/${customer}/${created.id}`;
  const initial = await request("POST", path + "/start", 200);
  const state = await request("PATCH", path + "/environment", 200, { version: initial.version, environment_profile: "homelab" });
  return { id: created.id, path, state };
}

async function layouts(name, subject) {
  for (const theme of ["light", "dark"]) {
    await request("PATCH", "/auth/profile", 200, { display_name: "Inventory reviewer", theme_mode: theme });
    await page.reload();
    await subject.waitFor();
    await page.waitForFunction(expected => document.documentElement.dataset.theme === expected, theme);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1050 });
      if (name === "capabilities") {
        const open = page.getByRole("button", { name: "Show Services for Home Connectivity", exact: true });
        if (await open.count()) await open.click();
        const services = heading(subject, baseline ? "Standard capabilities Recommended" : "Standard Services Recommended");
        await services.waitFor();
        if (!baseline) {
          const parent = await heading(subject, "Home Connectivity").boundingBox();
          const child = await heading(subject, "Internet Access").boundingBox();
          assert.ok(child.x > parent.x, "Service groups are indented below their Business Function");
        }
      }
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `${name} ${theme} ${width}`);
      if (name === "capabilities") await subject.screenshot({ path: `${output}/${name}-${mode}-${theme}-${width}.png` });
      else {
        await subject.evaluate(node => window.scrollTo(0, window.scrollY + node.getBoundingClientRect().top - 28));
        await page.screenshot({ path: `${output}/${name}-${mode}-${theme}-${width}.png` });
      }
    }
  }
}

try {
  if (!reused) {
    const password = randomBytes(32).toString("base64url");
    const email = "inventory-reviewer@example.com";
    await request("POST", "/setup/verify", 204, { code });
    await request("POST", "/setup/administrator", 204, {
      email, password, password_confirmation: password, display_name: "Inventory reviewer",
    });
    await page.goto(origin + "/login");
    await page.getByLabel("Email", { exact: true }).fill(email);
    await page.getByLabel("Password", { exact: true }).fill(password);
    await action(page, "Sign in").click();
    await page.waitForURL("**/dashboard");
    if (authState) await writeFile(authState, JSON.stringify(await session.storageState()), { mode: 0o600 });
  } else await page.goto(origin + "/dashboard");
  assert.equal(await page.evaluate(() => window.isSecureContext), false);
  const actor = await request("GET", "/auth/me", 200);
  const customer = await request("POST", "/customers", 201, {
    name: reused ? `Guided inventory QA ${randomBytes(3).toString("hex")}` : "Guided inventory QA",
  });
  const capabilities = await site(customer.id, "Home capabilities");
  await page.goto(origin + capabilities.path);
  await heading(page, "What does your Homelab support?").waitFor();
  const functionCard = page.locator("[data-definition-id^='bf.']").filter({ has: heading(page, "Home Connectivity") });
  await layouts("capabilities", functionCard);

  const inventory = await site(customer.id, "Workshop discovery");
  const skipped = await request("POST", inventory.path + "/capabilities/skip", 200, { version: inventory.state.version });
  await request("POST", inventory.path + "/integrations/decision", 200, { version: skipped.version, decision: "skipped" });
  fixture("seed", customer.id, inventory.id, actor.id);
  const scope = { "X-Atlas-Customer-ID": customer.id, "X-Atlas-Site-ID": inventory.id };
  await page.goto(origin + inventory.path);
  await heading(page, "Discovery review").waitFor();
  await layouts("discovery", heading(page, baseline ? "Eligible proposals" : "Review discovered inventory"));
  await page.setViewportSize({ width: 1440, height: 1050 });

  let confirmations = 0;
  if (layoutsOnly) {
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ mode, origin, layouts: 8 }));
  } else if (baseline) {
    // Replay the exact legacy 40-proposal page manifest and its confirmation
    // endpoint until the same inventory has no eligible work.
    while (true) {
      let reviewedItems = [];
      for (let offset = 0; ; offset += 40) {
        const data = await request("GET", `${review}?limit=40&offset=${offset}`, 200, undefined, scope);
        if (!data.eligible) break;
        reviewedItems = data.items.filter(item => item.batch_version).map(item => ({ id: item.id, version: item.batch_version }));
        if (reviewedItems.length || offset + 40 >= data.eligible + data.needs_review) break;
      }
      if (!reviewedItems.length) break;
      const result = await request("POST", review + "/accept", 200, { items: reviewedItems }, scope);
      assert.ok(result.accepted.length > 0);
      confirmations++;
      console.log(`Legacy approval ${confirmations} accepted ${result.accepted.length}`);
    }
  } else {
    const groups = page.getByRole("navigation", { name: "Inventory group pages" });
    await action(groups, "Next").click();
    await groups.getByText("Page 2").waitFor();
    await action(groups, "Previous").click();
    const panel = page.locator("#guided-inventory");
    await panel.getByText("106", { exact: true }).waitFor();
    await panel.getByText("416", { exact: true }).waitFor();
    await panel.getByText("1", { exact: true }).waitFor();
    const find = panel.getByRole("searchbox", { name: "Find inventory groups" });
    await find.fill("Immich");
    const immich = panel.getByRole("checkbox", { name: "Select inventory group Immich" });
    await immich.uncheck();
    await find.fill("AdGuardHome-02");
    const adguard = panel.getByRole("checkbox", { name: "Select inventory group AdGuardHome-02" });
    assert.ok(await adguard.isChecked());
    const group = panel.getByRole("button", { name: "Review details for AdGuardHome-02" }).or(
      panel.locator('summary[aria-label="Review details for AdGuardHome-02"]'));
    await page.route("**/api/assets/icon-provider/preview/adguard-home", route => route.fulfill({ status: 503 }));
    await group.click();
    await panel.getByText(/Preview unavailable/).waitFor();
    await group.click();
    await panel.getByRole("checkbox", { name: "Apply matched icon suggestions to new Assets" }).check();
    await find.fill("HassIO");
    await panel.getByRole("checkbox", { name: "Apply suggested icon for HassIO" }).uncheck();
    await find.fill("");
    await action(panel, "Review and accept selected inventory").click();
    const dialog = page.getByRole("dialog", { name: "Confirm selected inventory" });
    await dialog.getByText("2 icon suggestions selected.").waitFor();
    await dialog.getByText("Approved icon suggestions", { exact: true }).click();
    await dialog.getByText(/AdGuardHome-02 · AdGuard Home/).waitFor();
    await dialog.getByText(/NetBox-101 · NetBox/).waitFor();
    await dialog.screenshot({ path: `${output}/discovery-confirmation.png` });

    const arrival = await request("POST", "/discovery/simulate", 200, {
      customer_id: customer.id, site_id: inventory.id,
      observations: [{ name: "Arrival after confirmation preview", asset_type: "virtual_machine", external_id: "late" }],
    }, scope);
    let submitted;
    await page.route("**/api" + review + "/execute", async route => {
      submitted = route.request().postDataJSON();
      const response = await route.fetch({ timeout: 120000 });
      assert.equal(response.status(), 200, await response.text());
      await route.abort();
    }, { times: 1 });
    await action(dialog, "Confirm inventory acceptance").click();
    confirmations++;
    await action(page, "Check inventory result").waitFor({ timeout: 120000 });
    await page.reload();
    const executions = [];
    page.on("request", request => {
      if (request.url().endsWith(review + "/execute")) executions.push(request);
    });
    const receipt = page.waitForResponse(response => response.url().endsWith(`${review}/receipts/${submitted.id}`)
      && response.request().method() === "GET" && response.ok());
    await action(page, "Check inventory result").click();
    await receipt;
    await page.getByText("519 accepted · 0 skipped · 0 failed · 2 icons applied").waitFor({ timeout: 120000 });
    assert.equal(executions.length, 0);
    const recorded = JSON.parse(fixture("snapshot", inventory.id));
    assert.equal(recorded.proposals[arrival.reconciliation_items[0].id], "open");
    assert.equal(recorded.inventory_receipts, 1);
    assert.equal(recorded.decision_audits, submitted.items.length);
    assert.ok(recorded.assets["AdGuardHome-02"].endsWith("/adguard-home.webp"));
    assert.ok(recorded.assets["NetBox-101"].endsWith("/netbox.webp"));
    assert.ok(!recorded.assets.HassIO && !recorded.assets["Jellyfin production"] && !("Immich" in recorded.assets));
    await page.screenshot({ path: `${output}/discovery-result.png` });
  }
  assert.deepEqual(errors, []);
  if (!layoutsOnly) {
    const final = JSON.parse(fixture("snapshot", inventory.id));
    const evidence = {
      mode, origin, confirmations, assets: Object.keys(final.assets).length, networks: final.networks,
      interfaces: final.interfaces, relationships: final.relationships, decisions: final.decision_audits,
      receipts: final.inventory_receipts, open: Object.values(final.proposals).filter(status => status === "open").length,
      icons: Object.entries(final.assets).filter(([, icon]) => icon).map(([name, icon]) => ({ name, icon })),
    };
    await writeFile(`${output}/${mode}-result.json`, JSON.stringify(evidence, null, 2));
    console.log(JSON.stringify(evidence));
  }
} finally {
  await browser.close();
}
