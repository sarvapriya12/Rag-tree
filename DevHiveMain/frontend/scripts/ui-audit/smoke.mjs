// Phase gate: a quick browser pass over every signed-in page and the old addresses that must still work.
// Signs up a fresh account, makes a workspace (first through the welcome form, then through the "New workspace…"
// dialog), links a repository by address and syncs it, then checks each page (one h1, a document title of the form
// "Page · Name · DevHive", no console error, no 404 from the app), the redirects from the old addresses, the
// drawer's keyboard behaviour in overlay mode, and the not-found page. Prints PASS or FAIL lines; exits 1 on any FAIL.
// Needs Chrome (CHROME_PATH) and playwright-core. Start scripts/ui-audit/journey_backend.py (--port) and the frontend, then:
//   AUDIT_URL=http://127.0.0.1:3010 node scripts/ui-audit/smoke.mjs
import { chromium } from "playwright-core";

const BASE = process.env.AUDIT_URL || "http://127.0.0.1:3010";
const STAMP = Date.now();
const results = [];
let problems = [];
const check = (name, ok, detail = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  -> " + detail : ""}`); };

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", headless: true });
const context = await browser.newContext({ viewport: { width: 1366, height: 850 } });
const page = await context.newPage();
page.setDefaultTimeout(30000);
// Collected per visit: `problems` is emptied before each page is opened and read afterwards.
page.on("response", response => { if (response.status() === 404 && response.url().startsWith(BASE)) problems.push("404: " + response.url().replace(BASE, "")); });
page.on("pageerror", error => problems.push("pageerror: " + error.message));
// Avatar images in the stand-in data point at fake hosts; real GitHub avatars resolve.
page.on("console", message => { if (message.type() === "error" && !/ERR_NAME_NOT_RESOLVED|status of 404/.test(message.text())) problems.push("console: " + message.text()); });

async function step(name, fn) {
  try { await fn(); } catch (error) { check(name, false, String(error.message).split("\n")[0]); }
}
const focusedId = () => page.evaluate(() => document.activeElement?.id ?? "");
const path = () => new URL(page.url()).pathname + new URL(page.url()).search;

// ---- a fresh account, a workspace, a repository
async function register() {
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  return page.evaluate(async email => (await fetch("/api/session/register", { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ email, name: "Smoke Tester", password: "a-long-test-password" }) })).status, `smoke-${STAMP}@example.com`);
}
let status = await register();
if (status !== 200) status = await register();  // the first request can be slow while the server compiles
check("sign up", status === 200, String(status));

let workspace = "", repo = "";
await step("welcome form creates the first workspace", async () => {
  await page.goto(BASE, { waitUntil: "networkidle" });
  await page.getByLabel("Workspace name", { exact: true }).fill("Starter");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await page.waitForURL(/\/w\/[^/]+$/);
  check("the welcome form creates a workspace and opens it", true, path());
});
await step("the New workspace dialog creates another", async () => {
  await page.getByRole("heading", { level: 1, name: "Starter" }).waitFor();
  const first = new URL(page.url()).pathname;
  await page.getByRole("button", { name: "Workspace: Starter" }).click();
  await page.getByRole("menuitem", { name: "New workspace…" }).click();
  await page.getByRole("dialog").getByLabel("Workspace name", { exact: true }).fill("Payments");   // Overview's drawer has a rename field of the same name
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await page.waitForURL(url => /\/w\/[^/]+$/.test(url.pathname) && url.pathname !== first);
  await page.getByRole("heading", { level: 1, name: "Payments" }).waitFor();
  workspace = new URL(page.url()).pathname.split("/")[2];
  check("the dialog creates a workspace and opens it", Boolean(workspace), path());
});
await step("link a repository by address", async () => {
  await page.getByRole("button", { name: "Add repository" }).first().click();
  await page.waitForFunction(() => document.activeElement?.id === "panel-add-repository-title");
  await page.getByLabel("Public repository address").fill("https://github.com/other/public");
  await page.getByRole("button", { name: "Link by address" }).click();
  await page.getByRole("link", { name: /public/ }).first().click();   // the new repository's card opens Ask
  await page.waitForURL(/\/r\/[^/]+\/ask/);
  repo = new URL(page.url()).pathname.split("/")[4];
  check("linking shows a card, and the card opens Ask for the new repository", Boolean(repo), path());
});
await step("sync from the context bar", async () => {
  await page.getByRole("button", { name: "Sync", exact: true }).click();
  await page.getByText(/Indexed (just now|\d+ min ago)/).waitFor({ timeout: 90000 });
  check("a background sync finishes and the bar says so", true);
});

// ---- every page: one h1, a title of the right shape, no console error, no 404
const pages = [
  ["Overview", `/w/${workspace}`, "Overview · Payments · DevHive"],
  ["Ask", `/w/${workspace}/r/${repo}/ask`, "Ask · other/public · DevHive"],
  ["Guide", `/w/${workspace}/r/${repo}/guide`, "Guide · other/public · DevHive"],
  ["History", `/w/${workspace}/r/${repo}/history`, "History · other/public · DevHive"],
  ["People", `/w/${workspace}/people`, "People · Payments · DevHive"],
  ["How it works", "/how-it-works", "How it works · DevHive"],
  ["Account", "/account", "Account · DevHive"],
];
for (const [name, address, title] of pages) {
  await step(`page ${name}`, async () => {
    problems = [];
    await page.goto(BASE + address, { waitUntil: "networkidle" });
    await page.waitForFunction(expected => document.title === expected, title, { timeout: 15000 }).catch(() => undefined);
    const actual = await page.title();
    const headings = await page.locator("h1").count();
    const mains = await page.locator("main").count();
    check(`${name}: one h1 and one main`, headings === 1 && mains === 1, `${headings} h1, ${mains} main`);
    check(`${name}: title is "${title}"`, actual === title && actual.endsWith(" · DevHive") && actual.startsWith(name + " · "), actual);
    check(`${name}: no console error and no 404`, problems.length === 0, problems.slice(0, 3).join(" | "));
  });
}

// ---- old addresses
await step("old addresses", async () => {
  const cases = [
    [`/w/${workspace}/r/${repo}?tab=guide`, `/w/${workspace}/r/${repo}/guide`],
    [`/w/${workspace}/r/${repo}?tab=history&branch=main`, `/w/${workspace}/r/${repo}/history?branch=main`],
    [`/w/${workspace}/r/${repo}`, `/w/${workspace}/r/${repo}/ask`],
    [`/w/${workspace}/settings?section=roles`, `/w/${workspace}/people?panel=roles`],
    [`/w/${workspace}/settings`, `/w/${workspace}`],
  ];
  for (const [from, to] of cases) {
    await page.goto(BASE + from, { waitUntil: "networkidle" });
    check(`${from.replace(workspace, "<w>").replace(repo, "<r>")} goes to ${to.replace(workspace, "<w>").replace(repo, "<r>")}`, path() === to, path());
  }
  await page.goto(`${BASE}/w/${workspace}/settings?section=roles`, { waitUntil: "networkidle" });
  await page.waitForFunction(() => document.activeElement?.id === "panel-roles-title").catch(() => undefined);
  check("the Roles heading has focus after the redirect", (await focusedId()) === "panel-roles-title", await focusedId());
});

// ---- the drawer by keyboard, in overlay mode
await step("drawer by keyboard at 900px", async () => {
  await page.setViewportSize({ width: 900, height: 800 });
  await page.goto(`${BASE}/w/${workspace}`, { waitUntil: "networkidle" });
  let onToggle = false;
  for (let i = 0; i < 8 && !onToggle; i++) {
    await page.keyboard.press("Tab");
    onToggle = await page.evaluate(() => document.activeElement?.getAttribute("aria-controls") === "page-drawer");
  }
  check("Tab reaches the drawer toggle in the header", onToggle);
  await page.keyboard.press("Enter");
  await page.waitForFunction(() => document.getElementById("page-drawer") && !document.getElementById("page-drawer").hidden);
  const inside = await page.evaluate(() => Boolean(document.activeElement?.closest("#page-drawer")));
  check("Enter opens the drawer and focus is inside it", inside, await focusedId());
  check("the open overlay is a modal dialog", (await page.locator("#page-drawer").getAttribute("aria-modal")) === "true");
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => document.getElementById("page-drawer")?.hidden === true);
  const back = await page.evaluate(() => document.activeElement?.getAttribute("aria-controls") === "page-drawer");
  check("Escape closes it and focus returns to the toggle", back);
  await page.setViewportSize({ width: 1366, height: 850 });
});

// ---- not found
await step("unknown address", async () => {
  await page.goto(`${BASE}/w/${workspace}/nothing-here`, { waitUntil: "networkidle" });
  check("an unknown address says so", await page.getByRole("heading", { name: "This page does not exist" }).isVisible());
});

await browser.close();
const failed = results.filter(ok => !ok).length;
console.log(`\n${results.length - failed}/${results.length} passed`);
process.exit(failed ? 1 : 0);
