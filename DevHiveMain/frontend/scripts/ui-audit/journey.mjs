// Browser journey through the finished app, by mouse and by keyboard: sign up, first workspace, link and sync a
// repository, ask (the answer, its evidence, its trace and rating), open a file, guide and hand-over document,
// history, people (add by GitHub username, change a role, leave), the old settings addresses, account, sign out, deep
// links, the back button, narrow screens, and regressions for bugs that were fixed. It also checks, on every page, one
// h1, the document title, focus on the h1 after a navigation, and that no request goes to an endpoint the redesign removed.
// Needs Chrome. Start scripts/ui-audit/journey_backend.py (:8010, or --port) and the frontend on :3010, then:
//   node scripts/ui-audit/journey.mjs        (AUDIT_URL and AUDIT_API name other ports; axe-core runs separately: node scripts/ui-audit/a11y.mjs)
// With journey_backend.py --fake-ai on the backend, set AUDIT_FAKE_AI=1 to walk Explain this code and Deepest end to end.
import { chromium } from "playwright-core";
import fs from "node:fs";

const BASE = process.env.AUDIT_URL || "http://127.0.0.1:3010";
const API = process.env.AUDIT_API || "http://127.0.0.1:8010";
const SHOTS = "screens";
const STAMP = Date.now();  // unique accounts, so the journey can run again without restarting the backend
const OWNER = `owner-${STAMP}@example.com`;
const MEMBER = `member-${STAMP}@example.com`;
fs.mkdirSync(SHOTS, { recursive: true });
const results = [];
const errors = [];
const calls = [];   // every request the pages made to the backend through the proxy: "METHOD /path"
const check = (name, ok, detail = "") => { results.push({ name, ok }); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  -> " + detail : ""}`); };

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", headless: true });
const context = await browser.newContext({ viewport: { width: 1366, height: 850 }, acceptDownloads: true });
await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: BASE });
const page = await context.newPage();
page.setDefaultTimeout(30000);
const watch = target => {
  target.on("response", response => { if (response.status() === 404 && response.url().startsWith(BASE)) errors.push("404: " + response.url().replace(BASE, "")); });
  target.on("pageerror", error => errors.push("pageerror: " + error.message));
  target.on("request", request => { if (request.url().startsWith(`${BASE}/api/backend/`)) calls.push(`${request.method()} ${request.url().slice(`${BASE}/api/backend`.length)}`); });
  target.on("console", message => {
    if (message.type() !== "error") return;
    // Avatar images in the stand-in data point at fake hosts; real GitHub avatars resolve.
    if (/ERR_NAME_NOT_RESOLVED|status of 404/.test(message.text())) return;
    // /login asks who is signed in (to send a signed-in person on), and the browser logs the signed-out answer, a 401.
    if (/status of 401/.test(message.text()) && /\/api\/backend\/auth\/me$/.test(message.location().url)) return;
    // Without --fake-ai a Deepest question is refused with a 409 (no AI set up); the page shows that in words.
    if (/status of 409/.test(message.text()) && /\/explain-runs$/.test(message.location().url)) return;
    errors.push("console: " + message.text());
  });
};
watch(page);
const shot = (target, name) => target.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false });
const visible = async locator => locator.first().isVisible().catch(() => false);
const focused = target => target.evaluate(() => { const e = document.activeElement; return e ? { tag: e.tagName, id: e.id, label: e.getAttribute("aria-label") || e.textContent?.trim().slice(0, 60) || "", inDrawer: !!e.closest("#page-drawer"), inPane: !!e.closest(".file-pane") } : null; });
const pagesNav = target => target.getByRole("navigation", { name: "Pages" });
/** The clipboard after a copy button: some copies finish after a request, so poll for text that matches. */
async function clipboardMatches(pattern) {
  for (let i = 0; i < 20; i++) {
    const text = await page.evaluate(() => navigator.clipboard.readText()).catch(() => "");
    if (pattern.test(text)) return true;
    await page.waitForTimeout(250);
  }
  return false;
}

async function step(name, fn) {
  try { await fn(); } catch (error) { check(name, false, String(error.message).split("\n")[0]); await shot(page, "failure-" + name.replace(/\W+/g, "-").slice(0, 40)); }
}
async function signUp(target, email, name) {
  await target.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  return target.evaluate(async ({ email, name }) => (await fetch("/api/session/register", { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ email, name, password: "a-long-test-password" }) })).status, { email, name });
}
/** One h1, and the document title the plan gives this page (03 section 2.5). */
async function onPage(label, title) {
  await page.waitForFunction(expected => document.title === expected, title, { timeout: 15000 }).catch(() => undefined);
  // The title changes before the body renders (title ~50 ms, main ~330 ms, h1 ~630 ms): wait for the h1.
  await page.locator("main h1").first().waitFor({ timeout: 15000 }).catch(() => undefined);
  const heads = await page.getByRole("heading", { level: 1 }).count();
  const mains = await page.locator("main").count();
  check(`${label}: exactly one h1 and one main`, heads === 1 && mains === 1, `${heads} h1, ${mains} main`);
  check(`${label}: the title is "${title}"`, (await page.title()) === title, await page.title());
}
/** After a client-side navigation, focus is on the page's h1 (it announces the page). */
async function focusOnHeading(label) {
  await page.waitForFunction(() => document.activeElement?.tagName === "H1", null, { timeout: 8000 }).catch(() => undefined);
  const now = await focused(page);
  check(`${label}: focus moves to the page heading`, now?.tag === "H1", `${now?.tag} ${now?.label}`);
}

// ---- sign up through the app's own API so the session cookie is real
let status = await signUp(page, OWNER, "Olive Owner");
if (status !== 200) status = await signUp(page, OWNER, "Olive Owner");  // the first request can be slow while the server compiles
check("sign up", status === 200, String(status));

await step("home shows the first-run welcome", async () => {
  await page.goto(BASE, { waitUntil: "networkidle" });
  await page.getByRole("heading", { name: /your engineering home starts here/i }).waitFor();
  check("home shows the first-run welcome when there are no workspaces", true);
  await onPage("welcome", "Welcome · DevHive");
  await shot(page, "01-welcome");
});

await step("create the first workspace", async () => {
  await page.getByLabel("Workspace name", { exact: true }).fill("Demo");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await page.waitForURL(/\/w\/[^/]+$/);
  check("creating a workspace opens its page", true, page.url());
  await page.getByRole("heading", { name: "Demo", level: 1 }).waitFor();
  await onPage("overview", "Overview · Demo · DevHive");
  const links = await pagesNav(page).getByRole("link").allInnerTexts();
  check("with no repository the header offers Overview, People and How it works", links.join(",") === "Overview,People,How it works", links.join(","));
  check("getting-started checklist is shown", await visible(page.getByRole("heading", { name: "Get started" })));
  const steps = await page.locator(".checklist li").count();
  check("checklist has five steps", steps === 5, String(steps));
  check("checklist says whether each step is done, in words", (await page.locator(".checklist .sr-only").count()) >= 5);
  await shot(page, "02-workspace-home");
});
const projectUrl = page.url();
const projectId = projectUrl.split("/w/")[1];

await step("keyboard: the skip link jumps to the main content", async () => {
  await page.goto(projectUrl, { waitUntil: "networkidle" });
  await page.keyboard.press("Tab");
  const first = await focused(page);
  check("the first Tab stop is the skip link", /skip to content/i.test(first?.label ?? ""), first?.label);
  await page.keyboard.press("Enter");
  check("activating it moves focus to the main content", (await focused(page))?.id === "main");
});

await step("link a repository by address", async () => {
  await page.getByRole("button", { name: "Show Workspace tools" }).click();
  const drawer = page.getByRole("complementary", { name: "Workspace tools" });
  check("the drawer holds Add repository, AI and models and Workspace, as headings", await visible(drawer.getByRole("heading", { name: "Add repository" }))
    && await visible(drawer.getByRole("heading", { name: "AI and models" })) && await visible(drawer.getByRole("heading", { name: "Workspace", exact: true })));
  await page.getByLabel("Public repository address").fill("https://github.com/other/public");
  await page.getByRole("button", { name: "Link by address" }).click();
  await page.getByRole("link", { name: /public/ }).first().click();   // the new repository's card on Overview opens Ask
  await page.waitForURL(/\/r\/[^/]+\/ask$/);
  check("linking shows a card that opens the repository page", true, page.url());
});
const repoUrl = page.url();
const repoBase = repoUrl.replace(/\/ask$/, "");

await step("repository page shell", async () => {
  await page.getByRole("heading", { name: "Ask about other/public", level: 1 }).waitFor();
  await onPage("ask", "Ask · other/public · DevHive");
  const tabs = await pagesNav(page).getByRole("link").allInnerTexts();
  check("the header pages are Overview, Ask, Guide, History, People, How it works", tabs.join(",") === "Overview,Ask,Guide,History,People,How it works", tabs.join(","));
  check("the current page is marked for assistive technology", (await pagesNav(page).getByRole("link", { name: "Ask" }).getAttribute("aria-current")) === "page");
  check("branch switcher present", await visible(page.getByLabel("Branch")));
  check("sync status says not synced", await page.getByText("Not synced yet").first().waitFor({ timeout: 10000 }).then(() => true, () => false));
  check("the drawer is docked and holds Where to look and Recent questions", await visible(page.getByRole("complementary", { name: "Ask tools" }).getByRole("heading", { name: "Where to look" }))
    && await visible(page.getByRole("complementary", { name: "Ask tools" }).getByRole("heading", { name: "Recent questions" })));
  check("ask view fills the page (no page scroll)", await page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight + 4));
  await shot(page, "03-repo-before-sync");
});

await step("sync", async () => {
  await page.getByRole("button", { name: "Sync", exact: true }).click();
  await page.getByText(/Indexed (just now|\d+ min ago)/).waitFor({ timeout: 90000 });
  check("sync completes and the status updates", true);
  check("a success message appears", await visible(page.locator(".toast--ok")));
});

await step("ask a question that needs no AI", async () => {
  await page.getByLabel("Ask a question about this code").fill("Where is detectFaces implemented?");
  await page.getByRole("button", { name: /^ask$/i }).first().click();
  await page.locator(".memory-answer").first().waitFor({ timeout: 60000 });
  const text = await page.locator(".memory-answer").first().innerText();
  check("the answer quotes the code", /detectFaces/.test(text) && /int detectFaces/.test(text), text.slice(0, 80).replace(/\s+/g, " "));
  check("keyboard focus moves to the new answer", /answer to/i.test((await focused(page))?.label ?? ""), (await focused(page))?.label);
  check("a message announces that the answer is ready", await visible(page.locator('[role="status"]', { hasText: /answer ready/i })).then(v => v || page.locator('[role="status"]', { hasText: /answer ready/i }).count().then(n => n > 0)));
  check("the evidence button works without a mouse", await visible(page.getByRole("button", { name: /evidence shown|show evidence/i })));
  await shot(page, "04-answer");
});

await step("the answer's actions: trace, copy, rating, recent questions", async () => {
  const fold = page.locator(".trace summary").first();
  check("the trace fold is closed and named 'How this was found'", /how this was found/i.test(await fold.innerText()) && !(await page.locator(".trace[open]").count()));
  await fold.click();
  check("opening it shows what the search did", await visible(page.locator(".trace[open]").getByText("Question type")));
  await page.getByRole("button", { name: "Copy as Markdown" }).first().click();
  const clip = await page.evaluate(() => navigator.clipboard.readText());
  check("Copy as Markdown puts the question, the answer and the sources on the clipboard", /^# Where is detectFaces/.test(clip) && /## Sources/.test(clip) && /src\/detect\.cpp/.test(clip), clip.slice(0, 50));
  const helped = page.getByRole("button", { name: "This helped" }).first();
  await helped.click();
  await page.waitForFunction(() => [...document.querySelectorAll("button")].some(b => /^This helped$/.test(b.textContent ?? "") && b.getAttribute("aria-pressed") === "true"));
  check("This helped is a toggle that says it is pressed", true);
  const recent = page.getByRole("complementary", { name: "Ask tools" }).locator("#panel-recent");
  check("the question is listed under Recent questions", await visible(recent.getByText(/Where is detectFaces implemented/)));
});

await step("open a file beside the conversation, by keyboard; the address and Back", async () => {
  const chevron = page.getByRole("button", { name: /src folder contents/i }).first();
  if (await chevron.count()) await chevron.click();
  const opener = page.getByRole("button", { name: /read src\/detect\.cpp/i }).first();
  await opener.focus();
  await page.keyboard.press("Enter");
  const pane = page.getByRole("complementary", { name: /src\/detect\.cpp/i });
  await pane.waitFor();
  await pane.getByText("Opening").waitFor({ state: "detached" });
  const paneText = await pane.innerText();
  // The stand-in GitHub returns the same placeholder text for every file; what matters is that the file loaded.
  check("file panel opens with the code", /membership check/.test(paneText) && /Copy/.test(paneText), paneText.slice(0, 120).replace(/\s+/g, " "));
  check("the address records the open file", /[?&]file=src%2Fdetect\.cpp/.test(page.url()), page.url());
  await pane.getByText("Imports").waitFor();
  check("file panel shows imports, used-by and the file's history", await visible(pane.getByText("Used by")) && await visible(pane.getByRole("region", { name: "History of this file" })));
  check("focus moves into the panel, onto its heading", (await focused(page))?.id === "file-pane-title");
  await shot(page, "05-file-pane");
  await page.keyboard.press("Escape");
  await pane.waitFor({ state: "detached" });
  check("Escape closes the panel", true);
  check("focus returns to the control that opened it", /read src\/detect\.cpp/i.test((await focused(page))?.label ?? ""), (await focused(page))?.label);
  check("the address loses ?file after Escape", !/file=/.test(page.url()), page.url());
  await opener.click();
  await pane.waitFor();
  await page.goBack();
  await pane.waitFor({ state: "detached" });
  check("Back closes the panel (it was opened by a new history entry)", !/file=/.test(page.url()) && /\/ask/.test(page.url()), page.url());
});

await step("guide view", async () => {
  await pagesNav(page).getByRole("link", { name: "Guide" }).click();
  await page.waitForURL(/\/guide/);
  check("the address records the page", /\/r\/[^/]+\/guide/.test(page.url()), page.url());
  await page.getByRole("heading", { name: "What this is" }).waitFor();
  await onPage("guide", "Guide · other/public · DevHive");
  await focusOnHeading("guide");
  check("guide shows a reading order", await visible(page.getByRole("heading", { name: "Start here" })));
  const drawer = page.getByRole("complementary", { name: "Guide tools" });
  check("the drawer holds Contents and Export", await visible(drawer.getByRole("heading", { name: "Contents" })) && await visible(drawer.getByRole("heading", { name: "Export" })));
  await drawer.getByRole("button", { name: "Copy as Markdown" }).click();
  check("Copy as Markdown copies the hand-over document", await clipboardMatches(/hand-over document[\s\S]*## What this is/));
  const [download] = await Promise.all([page.waitForEvent("download"), drawer.getByRole("button", { name: "Download hand-over document" }).click()]);
  const text = fs.readFileSync(await download.path(), "utf8");
  check("the hand-over document downloads as Markdown with the key sections", /hand-over document/.test(text) && /## Read these first/.test(text) && /detect\.cpp/.test(text), download.suggestedFilename());
  await shot(page, "06-guide");
});

// ---- Explain this code (Guide) and Deepest (Ask). With AUDIT_FAKE_AI=1 the backend runs journey_backend.py --fake-ai, so
// the whole walk is made: estimate, start, steps appear, the answer, a reload, the download. Without it the page must say
// that no AI is set up and refuse to start.
const FAKE_AI = process.env.AUDIT_FAKE_AI === "1";
await step("guide: explain this code", async () => {
  await pagesNav(page).getByRole("link", { name: "Guide" }).click();
  await page.waitForURL(/\/guide/);
  const heading = page.getByRole("heading", { name: "Explain this code" });
  await heading.waitFor();
  const drawer = page.getByRole("complementary", { name: "Guide tools" });
  check("Guide has an Explain this code section, in its contents and a Walkthroughs list in the drawer",
    await visible(drawer.getByRole("link", { name: "Explain this code" })) && await visible(drawer.getByRole("heading", { name: "Walkthroughs" })));
  check("every folder has an Explain button next to Ask about this folder", (await page.getByRole("button", { name: /^Explain this folder/ }).count()) >= 1);
  const start = page.getByRole("button", { name: "Start", exact: true });
  if (!FAKE_AI) {
    await page.locator(".launcher__estimate").getByText(/No AI provider is set up/).waitFor();
    check("with no AI set up the launcher says so and Start is off", await start.isDisabled());
    await shot(page, "06b-guide-explain-blocked");
    return;
  }
  const estimate = page.locator(".launcher__estimate");
  await estimate.getByText(/AI steps?/).waitFor();
  check("the estimate (files, steps, time) is shown before Start", /files? to read/.test(await estimate.innerText()) && !(await start.isDisabled()), await estimate.innerText());
  await shot(page, "06b-guide-explain-launcher");
  await start.click();
  await page.locator(".walk .run").waitFor();
  const bar = page.locator(".walk .run__bar");
  check("a running walkthrough shows a progress bar with its values", (await bar.getAttribute("role")) === "progressbar" && (await bar.getAttribute("aria-valuemax")) === "100" && (await bar.getAttribute("aria-valuenow")) !== null);
  check("the address and the browser remember the run", /[?&]run=/.test(page.url()) && await page.evaluate(() => Object.keys(localStorage).some(key => key.startsWith("devhive_explain_run_"))), page.url());
  check("a polite message announces the progress", (await page.locator('.walk .run [aria-live="polite"]').count()) >= 1);
  await shot(page, "06c-guide-walkthrough-running");
  await page.locator(".walk .run-answer").waitFor({ timeout: 90000 });
  check("when every file is read the explanation appears", /Here is the answer/.test(await page.locator(".walk .run-answer").innerText()));
  check("the file by file list is open once the run is finished", (await page.locator(".walk__files").getAttribute("open")) !== null);
  await page.locator(".walk .runfolder > summary").first().click();
  check("the files are listed with a word for their state", await visible(page.locator(".walk .run-chip", { hasText: /Read|Reused/ })));
  await page.locator(".walk .runfile > summary").first().click();
  check("a file's note opens in place, with a button to open the file", await visible(page.locator(".walk .runfile__body").getByText(/Provides/)) && await visible(page.locator(".walk .runfile__body").getByRole("button", { name: /Open file/ })));
  await shot(page, "06d-guide-walkthrough-done");
  await page.reload({ waitUntil: "networkidle" });
  await page.locator(".walk .run-answer").waitFor({ timeout: 30000 });
  check("after a reload the walkthrough is still there (the run lives on the server)", true);
  await page.goto(page.url().replace(/[?&]run=[^&]*/, "").replace(/\?$/, ""), { waitUntil: "networkidle" });
  await page.locator(".walk .run-answer").waitFor({ timeout: 30000 });
  check("a visit without ?run= finds the walkthrough last opened on this branch", /[?&]run=/.test(page.url()), page.url());
  const walks = drawer.locator("#panel-walkthroughs");
  check("the Walkthroughs list names it, finished", await visible(walks.getByText(/Walkthrough of the whole repository/)) && await visible(walks.getByText(/Done/)));
  const [saved] = await Promise.all([page.waitForEvent("download"), drawer.getByRole("button", { name: "Download walkthrough" }).click()]);
  const text = fs.readFileSync(await saved.path(), "utf8");
  check("Download walkthrough gives the explanation, a note on every file and the coverage", /: walkthrough of/.test(text) && /## File by file/.test(text) && /Here is the answer/.test(text) && /from \d+ of \d+ files/.test(text), saved.suggestedFilename());
});

await step("ask: Deepest starts a run, and the run goes on when you leave", async () => {
  await pagesNav(page).getByRole("link", { name: "Ask" }).click();
  await page.waitForURL(/\/ask/);
  await page.getByRole("radio", { name: "Deepest" }).click();
  check("Deepest offers how many related files to read", await visible(page.getByLabel("Read up to")));
  await page.getByLabel("Ask a question about this code").fill("How does detectFaces work?");
  await page.getByRole("button", { name: /^ask$/i }).first().click();
  if (!FAKE_AI) {
    await page.getByText(/No AI provider is set up/).first().waitFor();
    check("with no AI set up, a Deepest question is refused in words and starts nothing", !/[?&]run=/.test(page.url()));
    await page.getByRole("radio", { name: "Balanced" }).click();
    return;
  }
  await page.locator(".memory-exchange--live .run").waitFor();
  check("a Deepest question shows its run, with a progress bar", await visible(page.locator(".memory-exchange--live").getByRole("progressbar")));
  check("the run's id is in the address", /[?&]run=/.test(page.url()), page.url());
  await shot(page, "04b-ask-deepest-running");
  const here = page.url();
  await pagesNav(page).getByRole("link", { name: "History" }).click();
  await page.waitForURL(/\/history/);
  await page.goto(here, { waitUntil: "networkidle" });
  await page.locator(".memory-answer").first().waitFor({ timeout: 90000 });
  const answer = await page.locator(".memory-answer").first().innerText();
  check("leaving the page did not stop it: the answer is there when you come back", /Here is the answer/.test(answer), answer.slice(0, 60));
  check("the answer is listed under Recent questions and opens its run", await visible(page.getByRole("complementary", { name: "Ask tools" }).locator("#panel-recent").getByText(/How does detectFaces work/)));
  await shot(page, "04c-ask-deepest-done");
});

await step("history view", async () => {
  await pagesNav(page).getByRole("link", { name: "History" }).click();
  await page.getByRole("heading", { name: "Commits" }).waitFor();
  await page.locator(".history-row").first().waitFor();
  await onPage("history", "History · other/public · DevHive");
  await focusOnHeading("history");
  check("history lists the imported commits", true);
  check("history has no second branch selector", (await page.getByLabel(/^Branch$/).count()) === 1);
  const drawer = page.getByRole("complementary", { name: "History tools" });
  check("the drawer holds Filters, Notes and Add a note", await visible(drawer.getByRole("heading", { name: "Filters" })) && await visible(drawer.getByRole("heading", { name: "Notes" })) && await visible(drawer.getByRole("heading", { name: "Add a note" })));
  await page.locator(".history-row").first().click();
  await page.waitForURL(/[?&]commit=/);
  check("selecting a commit records it in the address and marks the row", (await page.locator(".history-row").first().getAttribute("aria-current")) === "true", page.url());
  await shot(page, "07-history");
});

await step("deep link and back button", async () => {
  await pagesNav(page).getByRole("link", { name: "Ask" }).click();
  await page.waitForURL(/\/ask/);
  await page.goBack();
  await page.waitForURL(/\/history/);
  check("back button returns to the previous page", /\/history/.test(page.url()), page.url());
  await page.goto(page.url().replace(/\/history.*/, "/guide"), { waitUntil: "networkidle" });
  check("a deep link opens the guide directly", (await pagesNav(page).getByRole("link", { name: "Guide" }).getAttribute("aria-current")) === "page");
  await page.goto(`${repoBase}/ask?scope=src`, { waitUntil: "networkidle" });
  check("?scope= presets the scope and leaves the address", await visible(page.locator(".composer-scope").getByText("src", { exact: true })) && !/scope=/.test(page.url()), page.url());
});

await step("old addresses redirect (03 section 2.7)", async () => {
  const cases = [
    [`${repoBase}?tab=guide`, `${repoBase}/guide`], [`${repoBase}?tab=history`, `${repoBase}/history`], [`${repoBase}?tab=ask`, `${repoBase}/ask`], [repoBase, `${repoBase}/ask`],
    [`${projectUrl}/settings`, projectUrl],
  ];
  for (const [from, to] of cases) {
    await page.goto(from, { waitUntil: "networkidle" });
    check(`${from.replace(BASE, "").replace(projectId, "<w>").replace(/\/r\/[^/]+/, "/r/<r>")} goes to ${to.replace(BASE, "").replace(projectId, "<w>").replace(/\/r\/[^/]+/, "/r/<r>")}`,
      page.url().replace(/[?&]run=[^&]*$/, "") === to, page.url());  // Guide adds ?run= when a walkthrough was opened on this branch
  }
  await page.goto(`${BASE}/login`, { waitUntil: "load" });   // the page sends a signed-in person on by itself
  await page.waitForURL(url => !url.pathname.startsWith("/login"), { timeout: 15000 }).catch(() => undefined);
  check("/login while signed in sends the person on", !new URL(page.url()).pathname.startsWith("/login"), page.url());
});

await step("the drawer on a narrow screen: closed is out of reach, open traps focus", async () => {
  await page.setViewportSize({ width: 1000, height: 800 });
  await page.goto(`${repoBase}/ask`, { waitUntil: "networkidle" });
  await page.waitForTimeout(400);
  let reached = false;
  for (let i = 0; i < 70 && !reached; i++) { await page.keyboard.press("Tab"); reached = !!(await focused(page))?.inDrawer; }
  check("tabbing never lands inside the closed drawer", !reached);
  const toggle = page.getByRole("button", { name: "Show Ask tools" });
  await toggle.focus();
  await page.keyboard.press("Enter");
  await page.waitForTimeout(300);
  const drawer = page.locator("#page-drawer");
  check("the open drawer is a modal dialog", (await drawer.getAttribute("role")) === "dialog" && (await drawer.getAttribute("aria-modal")) === "true");
  check("opening it moves focus to its heading", (await focused(page))?.id === "page-drawer-title", (await focused(page))?.id);
  let leaked = false;
  for (let i = 0; i < 30 && !leaked; i++) { await page.keyboard.press("Tab"); leaked = !(await focused(page))?.inDrawer; }
  for (let i = 0; i < 6 && !leaked; i++) { await page.keyboard.press("Shift+Tab"); leaked = !(await focused(page))?.inDrawer; }
  check("Tab and Shift+Tab stay inside the open drawer", !leaked);
  await page.keyboard.press("Escape");
  await page.waitForTimeout(300);
  check("Escape closes it and returns focus to the toggle", (await drawer.getAttribute("hidden")) !== null && (await focused(page))?.label === "Show Ask tools", (await focused(page))?.label);
  await toggle.click();
  await page.locator(".drawer-backdrop").click({ position: { x: 900, y: 400 } });
  check("a click on the backdrop closes it", (await drawer.getAttribute("hidden")) !== null);
  await page.setViewportSize({ width: 1366, height: 850 });
});

// ---- people: add by GitHub name, then the regressions that were fixed
await step("people page", async () => {
  await pagesNav(page).getByRole("link", { name: "People" }).click();
  await page.getByRole("heading", { name: "People", level: 1 }).waitFor();
  await onPage("people", "People · Demo · DevHive");
  await focusOnHeading("people");
  const drawer = page.getByRole("complementary", { name: "People tools" });
  check("the drawer starts closed", (await page.locator("#page-drawer").getAttribute("hidden")) !== null);
  await page.getByRole("button", { name: "Add someone" }).first().click();
  await page.getByRole("heading", { name: "Add someone", level: 2 }).waitFor();
  check("Add someone opens the drawer with the focus on its heading", (await focused(page))?.id === "panel-add-person-title" && /panel=add-person/.test(page.url()), (await focused(page))?.id);
  check("the drawer also holds Roles and Audit log", await visible(drawer.getByRole("heading", { name: "Roles" })) && await visible(drawer.getByRole("heading", { name: "Audit log" })));
  await page.getByLabel("GitHub username or email").fill("octocat");
  await page.getByRole("button", { name: "Check this username" }).click();
  await page.getByText("Octo Cat").waitFor();
  check("username lookup shows who it is", await visible(page.getByText("No DevHive account yet")));
  await page.getByRole("button", { name: "Add to workspace" }).click();
  await page.getByText(/Waiting for @octocat/).waitFor();
  check("adding an unknown account holds a place", true);
  await page.getByRole("heading", { name: "Waiting to join" }).waitFor();
  check("the waiting list shows the invitation", true);
  check("suggestions are offered", await visible(page.getByRole("heading", { name: /people around your repositories/i })));
  await shot(page, "08-people");
  await page.getByRole("button", { name: /^Cancel invitation/ }).first().click();
  await page.waitForFunction(() => !document.body.innerText.includes("Waiting to join"));
  check("a waiting invitation can be cancelled", true);
});

await step("regression: a role changes only after Save role and Yes, change role", async () => {
  const joined = await fetch(`${API}/auth/register`, { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ email: MEMBER, name: "Mia Member", password: "a-long-test-password" }) });
  check("a second account exists", joined.status === 201, String(joined.status));
  const roles = await page.evaluate(async id => (await (await fetch(`/api/backend/projects/${id}/roles`)).json()), projectId);
  const viewer = roles.find(r => r.name === "Viewer").id, admin = roles.find(r => r.name === "Admin").id;
  await page.evaluate(async ({ id, email, role }) => fetch(`/api/backend/projects/${id}/people`, { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ email, role_id: role }) }), { id: projectId, email: MEMBER, role: viewer });
  await page.goto(projectUrl + "/people", { waitUntil: "networkidle" });
  const writes = [];
  page.on("request", request => { if (request.method() === "PUT" && /\/people\//.test(request.url())) writes.push(request.url()); });
  const select = page.getByLabel("Role for Mia Member");
  await select.focus();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await page.waitForTimeout(600);
  check("arrow keys on the role select send nothing to the server", writes.length === 0, `${writes.length} requests`);
  await page.getByRole("button", { name: /save role/i }).waitFor();
  check("a Save role button appears for the pending change", true);
  await select.selectOption(admin);
  await page.getByRole("button", { name: /save role/i }).click();
  const ask = page.getByRole("group", { name: "Change role for Mia Member" });
  check("Save role asks first, and says what the role adds", await visible(ask) && /will also be able to/.test(await ask.innerText()));
  await ask.getByRole("button", { name: "Cancel" }).click();
  await page.waitForTimeout(300);
  check("Cancel sends nothing", writes.length === 0, `${writes.length} requests`);
  await select.selectOption(admin);
  await page.getByRole("button", { name: /save role/i }).click();
  await page.getByRole("button", { name: "Yes, change role" }).click();
  await page.getByText(/Mia Member is now Admin/).waitFor();
  check("pressing Yes, change role changes the role with one request", writes.length === 1, `${writes.length} requests`);
});

await step("regression: leaving a workspace does not bounce you back in", async () => {
  const other = await browser.newContext({ viewport: { width: 1366, height: 850 } });
  const member = await other.newPage();
  member.setDefaultTimeout(30000);
  watch(member);
  await member.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  const login = await member.evaluate(async email => (await fetch("/api/session/login", { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ email, password: "a-long-test-password" }) })).status, MEMBER);
  check("the member can sign in", login === 200, String(login));
  await member.goto(projectUrl + "/people", { waitUntil: "networkidle" });
  await member.getByRole("button", { name: /^Leave/ }).click();
  await member.getByRole("button", { name: "Yes, leave" }).click();
  await member.waitForURL(`${BASE}/`);
  await member.getByRole("heading", { name: /your engineering home starts here/i }).waitFor();
  check("after leaving, the member lands on the welcome page and stays there", true);
  check("the workspace is no longer remembered", (await member.evaluate(() => localStorage.getItem("devhive_last_project"))) === null);
  await other.close();
});

await step("old settings addresses open the drawers that hold their parts", async () => {
  for (const [section, path, heading] of [["roles", "/people?panel=roles", "Roles"], ["usage", "?panel=ai", "AI and models"], ["audit", "/people?panel=audit", "Audit log"], ["repositories", "?panel=add-repository", "Add repository"]]) {
    await page.goto(`${projectUrl}/settings?section=${section}`, { waitUntil: "networkidle" });
    await page.getByRole("complementary").getByRole("heading", { name: heading, exact: true }).first().waitFor();
    check(`settings?section=${section} lands on ${path} with the drawer open`, page.url() === `${projectUrl}${path}`, page.url());
    check(`... and the heading "${heading}" has the focus`, await page.waitForFunction(() => /^panel-.*-title$/.test(document.activeElement?.id ?? ""), null, { timeout: 5000 }).then(() => true, () => false));
  }
  await page.goto(`${projectUrl}/settings?section=roles`, { waitUntil: "networkidle" });
  await page.getByRole("heading", { name: "Roles" }).first().waitFor();
  const roleText = await page.locator("#page-drawer").innerText();
  check("permissions use plain names, never internal ones", !/write_tcc|create_repository|sync_repository|manage_members|create_branch/.test(roleText), roleText.match(/\w+_\w+/)?.[0] ?? "");
  check("the roles drawer names what Admin can do in words", /manage people/.test(roleText) && /add commit notes/.test(roleText));
});

await step("how it works", async () => {
  await pagesNav(page).getByRole("link", { name: "How it works" }).click();
  await page.waitForURL(/\/how-it-works/);
  await onPage("how it works", "How it works · DevHive");
  await focusOnHeading("how it works");
  check("the drawer holds the contents, docked and open", await visible(page.getByRole("complementary", { name: "Contents" }).getByRole("link", { name: "How a sync works" })));
});

await step("account page", async () => {
  await page.getByRole("button", { name: /^Account menu for/ }).click();
  await page.getByRole("menuitem", { name: "Account", exact: true }).click();
  await page.waitForURL(/\/account/);
  await page.getByRole("heading", { name: "Your AI keys" }).waitFor();
  await page.getByRole("heading", { name: "Gemini" }).waitFor();
  await onPage("account", "Account · DevHive");
  await focusOnHeading("account");
  check("account page shows sign-in, both AI providers and appearance", await visible(page.getByRole("heading", { name: "How you sign in" })) && await visible(page.getByRole("heading", { name: "Gemini" }))
    && await visible(page.getByRole("heading", { name: "Groq" })) && await visible(page.getByRole("heading", { name: "Appearance" })));
  await page.getByRole("button", { name: /^Account menu for/ }).click();
  check("there is one theme control in the header, in the avatar menu", (await page.getByRole("menuitemradio").count()) === 3);
  await page.keyboard.press("Escape");
  await shot(page, "09-account");
});

await step("sign out asks first (Account's button)", async () => {
  await page.getByRole("button", { name: "Sign out of this browser" }).click();
  const confirm = page.getByRole("group", { name: /sign out of this browser\?/i });
  check("the question says what happens", await visible(confirm) && /Other browsers stay signed in/.test(await confirm.innerText()));
  check("focus starts on the safe choice", /Stay signed in/.test((await focused(page))?.label ?? ""), (await focused(page))?.label);
  await page.getByRole("button", { name: "Stay signed in" }).click();
  // Focus returns to the button a moment after the click (BODY at 0 ms, the button by ~100 ms).
  await page.waitForFunction(() => document.activeElement?.id === "sign-out-button", null, { timeout: 3000 }).catch(() => undefined);
  check("staying signed in keeps the page and returns focus to the button", /\/account/.test(page.url()) && (await focused(page))?.id === "sign-out-button");
});

await step("narrow screens do not scroll sideways", async () => {
  await page.setViewportSize({ width: 390, height: 800 });
  const pages = [projectUrl, projectUrl + "/people", projectUrl + "/settings", BASE + "/account", BASE + "/how-it-works", repoBase + "/ask", repoBase + "/guide", repoBase + "/history"];
  const wide = [];
  for (const url of pages) {
    await page.goto(url, { waitUntil: "networkidle" });
    await page.waitForTimeout(400);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    if (overflow > 1) wide.push(`${url.replace(BASE, "")} (+${overflow}px)`);
  }
  check("no page scrolls sideways at 390px", wide.length === 0, wide.join("; "));
  await shot(page, "10-mobile");
});

await step("sign-in return trips still land", async () => {
  await page.setViewportSize({ width: 1366, height: 850 });
  await page.goto(`${BASE}/?github=connected`, { waitUntil: "networkidle" });
  await page.waitForURL(/\/account/);
  check("a GitHub return trip on / is sent to the account page", true, page.url());
  await page.getByRole("heading", { name: "Your AI keys" }).waitFor();
  await page.waitForFunction(() => !location.search, null, { timeout: 5000 }).catch(() => undefined);
  check("the account page tidies the address", new URL(page.url()).search === "", page.url());
});

await step("sign out", async () => {
  await page.getByRole("button", { name: "Sign out of this browser" }).click();
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await page.waitForURL(/\/login/);
  check("signing out from Account returns to the sign-in page", true, page.url());
});

// ---- nothing may call an endpoint the redesign removed (03 section 4.9)
const removed = calls.filter(call => /\/activity|\/contributors|\/repositories\/new|\/branch-overrides|\/ai-usage|\/sync-schedule|\/merge|\/chat\/jobs/.test(call) || /^POST .*\/pulls/.test(call));
check("no page called a removed endpoint", removed.length === 0, removed.slice(0, 3).join(" | "));
check("no browser errors", errors.length === 0, errors.slice(0, 4).join(" | "));
await browser.close();
const failed = results.filter(r => !r.ok).length;
console.log(`\n${results.length - failed}/${results.length} passed`);
process.exit(failed ? 1 : 0);
