// Run against an initialized disposable Atlas with Guided setup enabled.
// Pass a test administrator's { email, password } on stdin.
import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { pathToFileURL } from "node:url";

const { chromium } = await import(process.env.ATLAS_PLAYWRIGHT_MODULE
  ? pathToFileURL(process.env.ATLAS_PLAYWRIGHT_MODULE).href : "playwright");
const origin = process.env.ATLAS_BROWSER_BASE_URL || "http://localhost:3147";
const output = process.env.ATLAS_BROWSER_OUTPUT || "/tmp/atlas-icon-search-browser";
let stdin = "";
for await (const chunk of process.stdin) stdin += chunk;
const { email, password } = JSON.parse(stdin);
await mkdir(output, { recursive: true });

const browser = await chromium.launch({ executablePath: process.env.ATLAS_CHROME_PATH, headless: true });
try {
  const context = await browser.newContext({ viewport: { width: 1280, height: 940 } });
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  const pageErrors = [], external = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  page.on("request", request => {
    if (request.url().startsWith("http") && new URL(request.url()).origin !== origin) external.push(request.url());
  });
  const request = async (method, path, status = 200, data, headers) => {
    const response = await context.request.fetch(`${origin}/api${path}`, { method, data, headers });
    assert.equal(response.status(), status, `${method} ${path}: ${await response.text()}`);
    return status === 204 ? null : response.json();
  };
  const shot = (name) => page.screenshot({ path: `${output}/${name}.png` });
  const action = (scope, name) => scope.getByRole("button", { name, exact: true });
  const heading = (name) => page.getByRole("heading", { name, exact: true });
  const theme = async (name, width) => {
    await request("PATCH", "/auth/profile", 200, { display_name: "Icon Review Operator", theme_mode: name });
    await page.setViewportSize({ width, height: width < 500 ? 844 : 940 });
    await page.reload();
    await page.waitForFunction(expected => document.documentElement.dataset.theme === expected, name);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  };

  assert.equal((await context.request.get(`${origin}/api/assets/icon-provider/preview/immich`)).status(), 401);
  await page.goto(`${origin}/login`);
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await action(page, "Sign in").click();
  await page.waitForURL("**/dashboard");

  const customer = await request("POST", "/customers", 201, { name: `Icon Search Lab ${randomUUID().slice(0, 6)}` });
  const site = await request("POST", "/sites", 201, { customer_id: customer.id, name: "Workshop" });
  const scope = { customer_id: customer.id, site_id: site.id };
  const headers = { "X-Atlas-Customer-ID": customer.id, "X-Atlas-Site-ID": site.id };
  const actor = await request("GET", "/auth/me");
  await page.evaluate(({ user, customerId, siteId }) => {
    localStorage.setItem(`atlas_active_context:${user}`, JSON.stringify({ customerId, siteId }));
  }, { user: actor.id, customerId: customer.id, siteId: site.id });
  const original = "https://example.test/manual.webp";
  const record = await request("POST", "/assets", 201, {
    ...scope, name: "Workshop controller", asset_type: "virtual_machine", icon_url: original,
  });
  const edit = `${origin}/assets/${record.id}/edit`;
  const trigger = action(page, "Find icon");
  const dialog = page.getByRole("dialog", { name: "Find an Asset icon" });
  const search = dialog.getByRole("searchbox", { name: "Search icon names" });
  const url = page.getByLabel("Asset icon URL", { exact: true });
  const choose = async (query, name) => {
    await search.fill(query);
    const result = dialog.getByRole("radio", { name, exact: true });
    await result.focus();
    await page.keyboard.press("Space");
    assert.equal(await result.isChecked(), true);
    assert.equal(await result.evaluate(el => el.matches(":focus-visible") && getComputedStyle(el).outlineStyle !== "none"), true);
  };

  await page.goto(edit);
  await trigger.focus();
  await page.keyboard.press("Enter");
  await dialog.waitFor();
  assert.equal(await search.evaluate(el => el === document.activeElement), true);
  const emptySearch = Promise.withResolvers();
  await page.route("**/icon-provider/search?q=no-icon-matches-z24", async route => {
    await emptySearch.promise;
    await route.continue();
  });
  await search.fill("no-icon-matches-z24");
  await dialog.getByText("Loading icons…", { exact: true }).waitFor();
  emptySearch.resolve();
  await dialog.getByText("No matching icons.", { exact: true }).waitFor();
  await page.keyboard.press("Escape");
  await dialog.waitFor({ state: "hidden" });
  assert.equal(await trigger.evaluate(el => el === document.activeElement), true);
  assert.equal(await url.inputValue(), original);

  for (const [name, width] of [["light", 1280], ["dark", 390]]) {
    await theme(name, width);
    await trigger.click();
    await choose("homeassistant", "Home Assistant");
    await page.waitForFunction(() => {
      const image = document.querySelector('dialog img');
      return image?.complete && image.naturalWidth > 0;
    });
    assert.equal(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1 &&
      el.getBoundingClientRect().width < innerWidth), true);
    await shot(`picker-${name}`);
    await action(dialog, "Use icon").click();
    await dialog.waitFor({ state: "hidden" });
    assert.match(await url.inputValue(), /\/webp\/home-assistant\.webp$/);
  }

  await action(page, "Save changes").click();
  await page.waitForURL(`**/assets/${record.id}?updated=1`);
  const saved = await request("GET", `/assets/${record.id}`);
  assert.match(saved.icon_url, /\/webp\/home-assistant\.webp$/);
  await page.goto(edit);
  await url.fill("");
  await action(page, "Save changes").click();
  await page.waitForURL(`**/assets/${record.id}?updated=1`);
  assert.equal((await request("GET", `/assets/${record.id}`)).icon_url, null);

  await page.goto(edit);
  await page.route("**/icon-provider/preview/immich", route => route.fulfill({ status: 503 }));
  await page.route("**/icon-provider/search?q=offline-index", route => route.fulfill({ status: 503 }));
  await trigger.click();
  await search.fill("offline-index");
  await dialog.getByText(/The icon index is unavailable/).waitFor();
  await choose("immich", "Immich");
  await dialog.getByText(/Preview unavailable/).waitFor();
  assert.equal(await action(dialog, "Use icon").isEnabled(), true);
  await page.keyboard.press("Escape");

  const guided = `/onboarding/${customer.id}/${site.id}`;
  let progress = await request("POST", `${guided}/start`);
  progress = await request("PATCH", `${guided}/environment`, 200, { version: progress.version, environment_profile: "blank" });
  progress = await request("POST", `${guided}/capabilities/skip`, 200, { version: progress.version });
  await request("POST", `${guided}/integrations/decision`, 200, { version: progress.version, decision: "skipped" });
  await request("POST", "/discovery/simulate", 200, {
    ...scope, observations: ["adguard-home-02", "immich", "server-01"].map(name => ({
      name, external_id: name, asset_type: "virtual_machine",
    })),
  }, headers);
  await page.goto(origin + guided);
  for (const [name, width] of [["light", 1280], ["dark", 390]]) {
    await theme(name, width);
    await heading("Eligible proposals").waitFor();
    const review = page.getByRole("button", { name: /^Review proposal for adguard-home-02/ });
    await review.click();
    const approval = action(page, "Accept asset with suggested icon");
    await approval.waitFor();
    await approval.evaluate(el => el.scrollIntoView({ block: "center" }));
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await shot(`suggestion-${name}`);
  }
  await action(page, "Accept asset with suggested icon").click();
  await page.getByText("Decision recorded for adguard-home-02 · accepted.").waitFor();
  const accepted = (await request("GET", "/assets", 200, undefined, headers)).find(asset => asset.name === "adguard-home-02");
  const canonical = await request("GET", `/assets/${accepted.id}`, 200, undefined, headers);
  assert.match(canonical.icon_url, /\/webp\/adguard-home\.webp$/);

  await page.goto(`${origin}/reconciliation`);
  const card = page.getByRole("article", { name: "Review immich" });
  await card.waitFor();
  const sharedApproval = action(card, "Accept asset with suggested icon");
  if (!await sharedApproval.isVisible()) await card.locator("summary").first().click();
  await sharedApproval.waitFor();

  assert.deepEqual(pageErrors, []);
  assert.deepEqual(external, []);
  console.log("Authenticated icon picker and both review entry points passed in light/desktop and dark/mobile.");
} finally {
  await browser.close();
}
