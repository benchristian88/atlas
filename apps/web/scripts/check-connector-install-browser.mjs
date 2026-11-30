// Run against a fresh disposable Compose deployment. Pass its setup code on stdin.
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { pathToFileURL } from "node:url";
import { resolveProxmoxBrowserMappings } from "./onboarding-integrations-browser.mjs";

const { chromium } = await import(process.env.ATLAS_PLAYWRIGHT_MODULE
  ? pathToFileURL(process.env.ATLAS_PLAYWRIGHT_MODULE).href : "playwright");
const lan = new URL(process.env.ATLAS_BROWSER_BASE_URL);
const localhost = new URL(lan);
localhost.hostname = "localhost";
assert.equal(lan.protocol, "http:");
const before = process.env.ATLAS_EXPECT_UUID_FAILURE === "1";
let code = "";
for await (const chunk of process.stdin) code += chunk;
const user = { email: "connector-regression@example.com", password: randomBytes(24).toString("base64url") };
const browser = await chromium.launch({ executablePath: process.env.ATLAS_CHROME_PATH, headless: true });
const button = (area, name) => area.getByRole("button", { name, exact: true });
const link = (area, name) => area.getByRole("link", { name, exact: true });
const heading = (area, name) => area.getByRole("heading", { name, exact: true });

async function request(page, method, path, data) {
  const response = await page.request.fetch(new URL(`/api${path}`, page.url()).href, { method, data });
  assert.ok(response.ok(), `${method} ${path}: ${response.status()}`);
  return response.status() === 204 ? null : response.json();
}

async function login(page, origin) {
  await page.goto(new URL("/login", origin).href);
  await page.getByLabel("Email", { exact: true }).fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await button(page, "Sign in").click();
  await page.waitForURL("**/dashboard");
}

function proxmox(page) {
  return page.locator('[data-connector-id="proxmox"]');
}

async function checkForm(page, origin, guidedPath, secure, version) {
  const actual = await page.evaluate(() => ({
    secure: window.isSecureContext, randomUUID: typeof crypto.randomUUID, getRandomValues: typeof crypto.getRandomValues,
  }));
  assert.deepEqual(actual, { secure, randomUUID: secure ? "function" : "undefined", getRandomValues: "function" });
  const [, , customer, site] = guidedPath.split("/");
  for (const guided of [false, true]) {
    const crash = before && !secure
      ? page.waitForEvent("pageerror", { predicate: error => /randomUUID/.test(error.message) })
      : null;
    await page.goto(new URL(guided ? guidedPath : "/integrations/new", origin).href);
    if (guided) {
      await button(proxmox(page), "Configure").waitFor();
    }
    if (crash) {
      if (guided) await button(proxmox(page), "Configure").click();
      await crash;
      console.log(JSON.stringify({ origin: origin.href, entry: guided ? "Guided setup Configure" : "/integrations/new", ...actual, reproduced: true }));
      continue;
    }
    if (guided) await button(proxmox(page), "Configure").click();
    else {
      await page.getByLabel("Connector", { exact: true }).selectOption("proxmox");
      await page.getByLabel("Customer", { exact: true }).selectOption(customer);
      await page.getByLabel("Site", { exact: true }).selectOption(site);
    }
    await page.getByLabel("Integration name").fill("LAN UUID regression");
    await button(page, "Continue").click();
    assert.match(await heading(page, "Connection").innerText(), /Connection/);
    const keys = [];
    if (!before) {
      // The loopback source is prohibited by the runtime. The real API handles
      // these attempts, while the browser proves the form reuses its v4 key.
      await page.getByLabel("HTTPS endpoint").fill("https://127.0.0.1:8006");
      await page.getByLabel("API token ID · Write-only").fill("phase-d@pve!browser");
      await page.getByLabel("API token secret · Write-only").fill(randomBytes(20).toString("hex"));
      await button(page, "Continue").click();
      for (let attempt = 0; attempt < 2; attempt++) {
        const probe = page.waitForResponse(response => response.url().endsWith("/api/integration-forms/proxmox/test-connection")
          && response.request().method() === "POST");
        await button(page, "Test Connection").click();
        const response = await probe;
        assert.equal(response.status(), 200);
        assert.equal((await response.json()).success, false);
        keys.push(response.request().postDataJSON().creation_key);
      }
      assert.match(keys[0], /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/);
      assert.equal(keys[0], keys[1]);
    }
    console.log(JSON.stringify({ origin: origin.href, entry: guided ? "Guided setup Configure" : "/integrations/new",
      ...actual, connector: version, formOpened: true, stableCreationKey: keys.length === 2 }));
  }
}

try {
  const page = await browser.newPage();
  page.setDefaultTimeout(20_000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("dialog", dialog => dialog.accept());
  await page.goto(new URL("/setup", lan).href);
  await request(page, "POST", "/setup/verify", { code: code.trim() });
  await request(page, "POST", "/setup/administrator", { ...user, display_name: "Connector test administrator", password_confirmation: user.password });
  await login(page, lan);
  const guided = await link(page, "Start guided setup").getAttribute("href");
  await page.goto(new URL(guided, lan).href);
  await button(page, "Confirm Environment").click();
  await button(page, "Skip capabilities").click();
  await heading(page, "Add integrations").waitFor();
  const version = before ? "0.1.0" : "0.2.2";
  const installed = await request(page, "GET", "/installed-connectors");
  assert.equal(installed.length, 0);
  if (!before) {
    const official = await request(page, "GET", "/integration-catalogue/status");
    assert.equal(official.trusted_remote_available, false);
    // Explicitly exercise failed external catalogue retrieval on the offline stack.
    await button(page, "Refresh catalogue").click();
    await page.getByRole("alert").filter({ hasText: /Atlas could not reach the official catalogue|The official catalogue could not be verified/ }).waitFor();
    await page.goto(new URL("/integrations?tab=catalogue", lan).href);
    await proxmox(page).getByText(/Required mappings for 0\.2\.2/).waitFor();
    assert.ok(await button(proxmox(page), "Install Connector").isDisabled());
    const standardMapping = new URL(await link(proxmox(page), "Resolve mappings").getAttribute("href"), lan);
    assert.equal(standardMapping.searchParams.get("version"), version);
    await page.goto(new URL(guided, lan).href);
    await proxmox(page).getByText(/Required mappings for 0\.2\.2/).waitFor();
    assert.ok(await button(proxmox(page), "Install").isDisabled());
    const progress = (await request(page, "GET", guided)).progress;
    await link(proxmox(page), "Resolve mappings").click();
    await heading(page, "Connector mappings").waitFor();
    await resolveProxmoxBrowserMappings(page, new URL("/api", lan).href, version);
    await link(page, "Return to Guided setup").click();
    await heading(page, "Add integrations").waitFor();
    assert.deepEqual((await request(page, "GET", guided)).progress, progress);
    await button(proxmox(page), "Install").waitFor();
    assert.ok(await button(proxmox(page), "Install").isEnabled());
    await page.goto(new URL("/integrations?tab=catalogue", lan).href);
    await button(proxmox(page), "Install Connector").waitFor();
    assert.ok(await button(proxmox(page), "Install Connector").isEnabled());
    await page.goto(new URL(guided, lan).href);
    await button(proxmox(page), "Install").click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("checkbox").check();
    await button(dialog, "Verify and install").click();
    await button(proxmox(page), "Configure").waitFor();
    console.log(JSON.stringify({ connector: version, offlineRefreshFailed: true, exactMappingsInBothEntryPoints: true,
      savedProgressPreserved: true, manuallyActivated: true }));
  } else {
    const { entries } = await request(page, "GET", "/integration-catalogue");
    const entry = entries.find((item) => item.connector_id === "proxmox");
    await request(page, "POST", "/integration-catalogue/proxmox/install", { version, digest: entry.digest });
  }
  const [active] = await request(page, "GET", "/installed-connectors");
  assert.equal(active.version, version);
  assert.equal(active.verification_status, "verified");
  await checkForm(page, lan, guided, false, version);
  if (!before) {
    const loopback = await browser.newPage();
    loopback.on("pageerror", error => errors.push(error.message));
    await login(loopback, localhost);
    await checkForm(loopback, localhost, guided, true, version);
    assert.deepEqual(errors, []);
  }
} finally {
  await browser.close();
}
