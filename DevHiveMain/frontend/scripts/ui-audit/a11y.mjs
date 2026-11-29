// Runs axe-core (WCAG 2.0, 2.1 and 2.2 A and AA rules) over every screen, in the light and the dark theme, including the
// states that hide things: an answer on screen, the file pane open, a commit open, the drawers open (docked, and as a
// sheet on a narrow screen). Screens: sign in, create account, forgot password, welcome, Overview, Ask, Guide, History,
// People, How it works, Account. Exits with the number of serious or critical violations, so it can gate a change.
// If @axe-core/playwright is not installed it prints "axe not installed" and exits 0 (nothing is installed by this script).
//
// Start scripts/ui-audit/journey_backend.py (:8010) and the frontend on :3010 (see UI_AUDIT.md), then:
//   node scripts/ui-audit/a11y.mjs        (AUDIT_URL names another frontend)
// With the backend started as journey_backend.py --fake-ai --fake-delay 4 and AUDIT_FAKE_AI=1 it also checks Explain this code
// with a run in each state: a walkthrough running, a walkthrough finished, and Ask > Deepest running.
import { chromium } from "playwright-core";
import fs from "node:fs";

let AxeBuilder;
try { AxeBuilder = (await import("@axe-core/playwright")).default; }
catch { console.log("axe not installed"); process.exit(0); }

const BASE = process.env.AUDIT_URL || "http://127.0.0.1:3010";
const OUT = "screens";
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
fs.mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", headless: true });
const found = [];
let failing = 0;

async function audit(page, theme, name) {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const bad = result.violations.filter(v => v.impact === "serious" || v.impact === "critical");
  failing += bad.length;
  console.log(`${bad.length ? "FAIL" : "PASS"}  [${theme}] ${name}  (${result.violations.length} issue${result.violations.length === 1 ? "" : "s"}, ${bad.length} serious or critical)`);
  for (const v of result.violations) {
    console.log(`        ${v.impact}: ${v.id} - ${v.help} (${v.nodes.length})`);
    for (const node of v.nodes.slice(0, 3)) console.log(`          ${node.target.join(" ")}  ${node.html.slice(0, 110).replace(/\s+/g, " ")}`);
  }
  found.push({ theme, name, violations: result.violations.map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.map(n => n.target.join(" ")) })) });
}
async function register(page, name) {
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  const email = `a11y-${Date.now()}@example.com`;  // unique, so a repeat run or a retried sign-up never collides
  let status = 0;
  for (let attempt = 0; attempt < 2 && status !== 200; attempt++) {  // the very first request can be slow while the server compiles
    status = await page.evaluate(async address => (await fetch("/api/session/register", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ email: address, name: "Ada Access", password: "a-long-test-password" }) })).status, attempt ? email.replace("@", "2@") : email);
  }
  if (status !== 200) { console.log("could not sign up:", status, name); process.exit(1); }
}
const welcome = async (p, theme) => {
  await p.goto(BASE, { waitUntil: "networkidle" });
  await p.getByRole("heading", { name: /your engineering home starts here/i }).waitFor();
  await audit(p, theme, "welcome (first run)");
};

// ---------------------------------------------------------------- the screens before sign-in, in both themes
for (const theme of ["light", "dark"]) {
  const context = await browser.newContext({ viewport: { width: 1366, height: 850 }, colorScheme: theme });
  const p = await context.newPage();
  p.setDefaultTimeout(30000);
  await p.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await audit(p, theme, "sign in");
  await p.getByRole("button", { name: /create an account/i }).click();
  await audit(p, theme, "create an account");
  await p.goto(`${BASE}/auth/forgot-password`, { waitUntil: "networkidle" });
  await audit(p, theme, "forgot password");
  if (theme === "dark") { await register(p, "dark welcome"); await welcome(p, theme); }
  await context.close();
}

// ---------------------------------------------------------------- build the data once, in the light theme
const light = await browser.newContext({ viewport: { width: 1366, height: 850 }, colorScheme: "light" });
const page = await light.newPage();
page.setDefaultTimeout(30000);
await register(page, "light");
await welcome(page, "light");
await page.getByLabel("Workspace name", { exact: true }).fill("Demo");
await page.getByRole("button", { name: "Create workspace" }).click();
await page.waitForURL(/\/w\/[^/]+$/);
const project = page.url();
await page.getByRole("heading", { name: "Get started" }).waitFor();

await page.goto(`${project}?panel=add-repository`, { waitUntil: "networkidle" });
await page.getByLabel("Public repository address").fill("https://github.com/other/public");
await page.getByRole("button", { name: "Link by address" }).click();
await page.getByRole("link", { name: /public/ }).first().click();   // the new repository's card opens Ask
await page.waitForURL(/\/r\/[^/]+\/ask$/);
const repo = page.url().replace(/\/ask$/, "");
await page.getByRole("button", { name: "Sync", exact: true }).click();
await page.getByText(/Indexed (just now|\d+ min ago)/).waitFor({ timeout: 90000 });

// a pending invitation so the People page shows every kind of row
await page.goto(`${project}/people?panel=add-person`, { waitUntil: "networkidle" });
await page.getByLabel("GitHub username or email").fill("octocat");
await page.getByRole("button", { name: "Add to workspace" }).click();
await page.getByRole("heading", { name: "Waiting to join" }).waitFor();

// ---------------------------------------------------------------- every signed-in screen, as a list of [name, url, prepare]
async function ask(p) {
  await p.locator(".ask__ai:not(:empty)").waitFor();  // the AI status line (and its link) is part of the screen
  await p.getByLabel("Ask a question about this code").fill("Where is detectFaces implemented?");
  await p.getByRole("button", { name: /^ask$/i }).first().click();
  await p.locator(".memory-answer").first().waitFor({ timeout: 60000 });
  await p.locator(".trace summary").first().click();   // the answer's "How this was found" fold, open
}
async function openFile(p) {
  const chevron = p.getByRole("button", { name: /src folder contents/i }).first();
  if (await chevron.count()) await chevron.click();
  await p.getByRole("button", { name: /read src\/detect\.cpp/i }).first().click({ force: true });
  await p.getByRole("complementary", { name: /src\/detect\.cpp/i }).getByText("Imports").waitFor();
}
const FAKE_AI = process.env.AUDIT_FAKE_AI === "1";
const repoId = repo.split("/r/")[1];
const api = (p, path, method = "GET", body) => p.evaluate(async ({ path, method, body }) => {
  const reply = await fetch(`/api/backend${path}`, { method, headers: body ? { "content-type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
  return { status: reply.status, body: reply.status === 204 ? null : await reply.json().catch(() => null) };
}, { path, method, body });
/** Wait until no explain run of this account is going (two at a time is the limit, and each screen starts its own). */
async function quiet(p) {
  for (let i = 0; i < 120; i++) {
    const { body } = await api(p, `/repositories/${repoId}/explain-runs?branch=main`);
    if (!(body?.runs ?? []).some(run => ["queued", "planning", "running", "synthesizing", "waiting"].includes(run.status))) return;
    await p.waitForTimeout(1000);
  }
}
/** Start a run (always a new one) and return its id. */
async function startRun(p, body) {
  await quiet(p);
  const { status, body: made } = await api(p, `/repositories/${repoId}/explain-runs`, "POST", { branch: "main", fresh: true, ...body });
  if (status !== 202) throw new Error(`could not start a run: ${status} ${JSON.stringify(made)}`);
  return made.run.id;
}
let finishedWalkthrough = null;
if (FAKE_AI) {  // one finished walkthrough, made once and shown in both themes
  finishedWalkthrough = await startRun(page, {});
  for (let i = 0; i < 120; i++) {
    const { body } = await api(page, `/repositories/${repoId}/explain-runs/${finishedWalkthrough}`);
    if (body?.status === "done") break;
    await page.waitForTimeout(1000);
  }
}
const screens = [
  ["Overview", project, async p => { await p.getByRole("heading", { name: "Get started" }).waitFor(); }],
  ["Overview, drawer open", `${project}?panel=ai`, async p => { await p.getByRole("heading", { name: "AI and models" }).waitFor(); }],
  ["Ask, before a question", `${repo}/ask`, async p => { await p.locator(".ask__ai:not(:empty)").waitFor(); }],
  ["Ask, with an answer", `${repo}/ask`, ask],
  ["Ask, file pane open", `${repo}/ask`, async p => { await ask(p); await openFile(p); }],
  ["Guide", `${repo}/guide`, async p => { await p.getByRole("heading", { name: "What this is" }).waitFor(); }],
  ["Guide, Explain this code (the estimate)", `${repo}/guide`, async p => {
    await p.getByRole("heading", { name: "Explain this code" }).waitFor();
    await p.locator(".launcher__estimate:not(:has(.spinner))").waitFor();
    await p.getByRole("heading", { name: "Explain this code" }).scrollIntoViewIfNeeded();
  }],
  ...(FAKE_AI ? [
    ["Guide, a walkthrough running", `${repo}/guide`, async p => {
      const id = await startRun(p, {});
      await p.goto(`${repo}/guide?run=${id}`, { waitUntil: "networkidle" });
      await p.locator(".walk .run").waitFor();
    }],
    ["Guide, a finished walkthrough with a note open", `${repo}/guide?run=${finishedWalkthrough}`, async p => {
      await p.locator(".walk .run-answer").waitFor();
      await p.locator(".walk .runfolder > summary").first().click();
      await p.locator(".walk .runfile > summary").first().click();
      await p.locator(".walk .runfile__body").first().waitFor();
    }],
    ["Ask, Deepest running", `${repo}/ask`, async p => {
      const id = await startRun(p, { question: `How does detectFaces work? ${Date.now()}` });
      await p.goto(`${repo}/ask?run=${id}`, { waitUntil: "networkidle" });
      await p.locator(".memory-exchange--live .run").waitFor();
    }],
  ] : []),
  ["History", `${repo}/history`, async p => { await p.locator(".history-row").first().waitFor(); }],
  ["History, a commit open", `${repo}/history`, async p => { await p.locator(".history-row").first().click(); await p.waitForURL(/[?&]commit=/); await p.waitForTimeout(600); }],
  ["People", `${project}/people`, async p => { await p.getByRole("heading", { name: "Waiting to join" }).waitFor(); }],
  ["People, drawer open", `${project}/people?panel=add-person`, async p => { await p.getByRole("heading", { name: "Add someone", level: 2 }).waitFor(); }],
  ["How it works", `${BASE}/how-it-works`, async p => { await p.getByRole("heading", { name: "How a sync works" }).waitFor(); }],
  ["Account", `${BASE}/account`, async p => { await p.getByRole("heading", { name: "Gemini" }).waitFor(); }],
];

async function pass(context, theme) {
  const p = await context.newPage();
  p.setDefaultTimeout(30000);
  for (const [name, url, prepare] of screens) {
    await p.goto(url, { waitUntil: "networkidle" });
    await prepare(p);
    await p.waitForTimeout(300);
    await audit(p, theme, name);
  }
  // Narrow screens: every drawer becomes a sheet. Closed it must be out of reach; open it must be fine.
  await p.setViewportSize({ width: 1000, height: 800 });
  await p.goto(`${repo}/ask`, { waitUntil: "networkidle" });
  await p.waitForTimeout(300);
  await audit(p, theme, "Ask, narrow, drawer closed");
  await p.getByRole("button", { name: "Show Ask tools" }).click();
  await p.waitForTimeout(400);
  await audit(p, theme, "Ask, narrow, drawer open (a sheet)");
  await p.setViewportSize({ width: 390, height: 844 });
  await p.goto(`${repo}/ask`, { waitUntil: "networkidle" });
  await p.waitForTimeout(300);
  await audit(p, theme, "Ask, phone");
  await p.close();
}

await pass(light, "light");
const state = await light.storageState();
const dark = await browser.newContext({ viewport: { width: 1366, height: 850 }, colorScheme: "dark", storageState: state });
await pass(dark, "dark");

await browser.close();
fs.writeFileSync(`${OUT}/a11y.json`, JSON.stringify(found, null, 2));
const total = found.reduce((sum, row) => sum + row.violations.length, 0);
console.log(`\n${found.length} screens checked in two themes: ${total} issues in total, ${failing} serious or critical.`);
process.exit(failing ? 1 : 0);
