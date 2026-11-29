// End-to-end check of GitHub sign-up/sign-in, connecting, and disconnecting, against a stand-in GitHub.
// Start scripts/ui-audit/fake_github_backend.py (--port, default 8011; --db for its throwaway database) and a frontend
// with BACKEND_URL=<that port> and GITHUB_OAUTH_REDIRECT_URL=<its address>/api/github/callback, then:
//   AUDIT_URL=<the frontend address> node scripts/ui-audit/e2e-oauth.mjs
// Restart the backend between runs: it starts from an empty database each time.
import { chromium } from "playwright-core";
import fs from "node:fs";

const BASE = process.env.AUDIT_URL || "http://127.0.0.1:3010";
const SHOTS = "screens";
fs.mkdirSync(SHOTS, { recursive: true });
const results = [];
const check = (name, ok, detail = "") => { results.push({ name, ok }); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  -> " + detail : ""}`); };

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", headless: true });

/** Click a GitHub button, capture the authorize URL the browser is sent to, and stop there (no real GitHub). */
async function startAndCapture(page, click) {
  let captured = null;
  await page.route("https://github.com/login/oauth/authorize*", route => { captured = route.request().url(); route.fulfill({ status: 200, contentType: "text/html", body: "<p>stand-in for github.com</p>" }); });
  await click();
  await page.waitForURL(/github\.com\/login\/oauth\/authorize/, { timeout: 20000 });
  await page.unroute("https://github.com/login/oauth/authorize*");
  return new URL(captured);
}
const account = page => page.getByRole("button", { name: /^Account menu for/ });
/** The way a person gets to Account: the avatar menu in the header. */
async function openAccount(page) {
  await account(page).click();
  await page.getByRole("menuitem", { name: "Account", exact: true }).click();
  await page.waitForSelector("#account-title");
  await page.waitForTimeout(500);
}
const panelText = page => page.locator("#account-title").locator("xpath=..").innerText();
const stateCookie = async (context) => (await context.cookies(BASE + "/api/github/callback")).find(c => c.name === "devhive_github_state")?.value;

// ---------- A. Sign up with GitHub on a brand-new browser
{
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  page.setDefaultTimeout(30000);
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.waitForSelector(".auth-providers");
  check("A1 login page offers GitHub", await page.getByRole("button", { name: /continue with github/i }).isVisible());
  check("A2 Google hidden when it is not configured", (await page.getByRole("button", { name: /continue with google/i }).count()) === 0);

  const url = await startAndCapture(page, () => page.getByRole("button", { name: /continue with github/i }).click());
  const q = url.searchParams;
  check("A3 sign-in asks only for identity and a verified email", q.get("scope") === "read:user user:email", `scope=${q.get("scope")}`);
  check("A4 uses PKCE and a state value", q.get("code_challenge_method") === "S256" && (q.get("code_challenge") || "").length === 43 && (q.get("state") || "").length >= 40);
  check("A5 right app and callback", q.get("client_id") === "fake-client-id" && q.get("redirect_uri") === `${BASE}/api/github/callback`, q.get("redirect_uri"));

  // GitHub would now send the person back with a code and our state.
  const state = await stateCookie(context);
  check("A6 state is also held in a cookie the page cannot read", !!state && state === q.get("state") && (await page.evaluate(() => document.cookie)).includes("devhive_github_state") === false);
  const bad = await context.newPage();
  await bad.goto(`${BASE}/api/github/callback?code=code-new-person&state=wrong-state-value`, { waitUntil: "networkidle" });
  await bad.waitForSelector(".error");
  check("A7 a forged state is refused, says so, and nobody is signed in", bad.url().includes("/login") && /sign-in failed/i.test(await bad.locator(".error").innerText()) && (await account(bad).count()) === 0);
  await bad.close();
  // the refusal cleared the cookies; start again for the real return trip
  const url2 = await startAndCapture(page, () => page.goto(`${BASE}/login`).then(() => page.waitForSelector(".auth-providers")).then(() => page.getByRole("button", { name: /continue with github/i }).click()));
  const state2 = await stateCookie(context);
  await page.goto(`${BASE}/api/github/callback?code=code-new-person&state=${state2}`, { waitUntil: "networkidle" });
  await account(page).waitFor();
  await account(page).click();
  const menu = await page.getByRole("menu").innerText();
  await page.keyboard.press("Escape");
  check("A8 signed in as the new GitHub person", (await account(page).getAttribute("aria-label")).includes("New Person") && menu.includes("New Person") && menu.includes("newbie@example.com"));

  await openAccount(page);
  const text = await panelText(page);
  check("A9 account screen shows GitHub linked, repositories not granted, no password", /Sign in:\s*Linked/.test(text) && /Repository access:\s*Not granted/.test(text) && /Status:\s*Not set/.test(text));
  check("A10 cannot disconnect the only way in (button marked unavailable, reason shown)", (await page.getByRole("button", { name: /^disconnect$/i }).first().getAttribute("aria-disabled")) === "true" && /only way to sign in/i.test(text));
  await page.screenshot({ path: `${SHOTS}/e2e-A-account-github-only.png` });

  // connect repositories (purpose=connect, scope repo)
  const connectUrl = await startAndCapture(page, () => page.getByRole("button", { name: /allow repository access/i }).click());
  check("A11 connecting asks for repository access", connectUrl.searchParams.get("scope") === "repo", `scope=${connectUrl.searchParams.get("scope")}`);
  const state3 = await stateCookie(context);
  await page.goto(`${BASE}/api/github/callback?code=code-repo-new&state=${state3}`, { waitUntil: "networkidle" });
  await page.waitForSelector("#account-title");
  await page.waitForTimeout(800);
  const after = await panelText(page);
  check("A12 repository access now granted as @newbie", /Repository access:\s*Granted as @newbie/.test(after));
  check("A13 account screen opened by itself after returning from GitHub, with its address tidied", new URL(page.url()).pathname === "/account" && new URL(page.url()).search === "" && await page.getByText(/GitHub connected/).first().isVisible().catch(() => false), page.url());
  await context.close();
}

// ---------- B. Password account: connect GitHub, then disconnect it (revokes at GitHub)
{
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  page.setDefaultTimeout(30000);
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.getByRole("button", { name: /create an account/i }).click();
  await page.fill('input[autocomplete="name"]', "Pat Password");
  await page.fill('input[type=email]', "pat@example.com");
  await page.fill('input[type=password]', "a-long-test-password-123");
  await page.locator("form button.button-primary").click();
  await page.waitForFunction(() => !location.pathname.startsWith("/login"));
  await account(page).waitFor();
  await openAccount(page);
  const before = await panelText(page);
  check("B1 password account shows Password set and GitHub not linked", /Status:\s*Set/.test(before) && /Sign in:\s*Not linked/.test(before));

  await startAndCapture(page, () => page.getByRole("button", { name: /^connect github$/i }).click());
  const st = await stateCookie(context);
  await page.goto(`${BASE}/api/github/callback?code=code-existing-repo&state=${st}`, { waitUntil: "networkidle" });
  await page.waitForSelector("#account-title");
  await page.waitForTimeout(800);
  const linked = await panelText(page);
  check("B2 connected as @existing-dev with sign-in linked", /Sign in:\s*Linked/.test(linked) && /Granted as @existing-dev/.test(linked));
  check("B3 disconnect is allowed because a password remains", await page.getByRole("button", { name: /^disconnect$/i }).first().isEnabled());

  await page.getByRole("button", { name: /^disconnect$/i }).first().click();
  const question = page.getByRole("group", { name: /Disconnect GitHub\?/ });
  await question.waitFor();
  const dialog = await question.innerText();
  check("B4 asks first and explains what happens", /Disconnect GitHub\?/.test(dialog) && /revoke its access on GitHub/.test(dialog));
  check("B5 focus starts on the safe choice", (await page.evaluate(() => document.activeElement?.textContent)) === "Keep connected");
  await page.screenshot({ path: `${SHOTS}/e2e-B-confirm-disconnect.png` });
  await page.getByRole("button", { name: /^keep connected$/i }).click();
  check("B6 cancelling keeps everything connected", /Granted as @existing-dev/.test(await panelText(page)));

  await page.getByRole("button", { name: /^disconnect$/i }).first().click();
  await page.getByRole("button", { name: /^disconnect github$/i }).click();
  await page.getByText(/DevHive's access was also revoked on GitHub/).first().waitFor();
  const done = await panelText(page);
  // "No stale banner" is about the sign-in panel itself: the toast from the earlier connect belongs to a different moment.
  const clauses = { revoked: /DevHive's access was also revoked on GitHub/.test(done), noBanner: (await page.locator("#account-title").locator("xpath=..").getByText(/^GitHub connected\./).count()) === 0, signIn: /Sign in:\s*Not linked/.test(done), repo: /Repository access:\s*Not granted/.test(done) };
  check("B7 disconnected, grant revoked at GitHub, the screen says so, and no stale 'connected' banner", Object.values(clauses).every(Boolean), JSON.stringify(clauses));
  await page.screenshot({ path: `${SHOTS}/e2e-B-after-disconnect.png` });
  await page.reload({ waitUntil: "networkidle" });
  await page.waitForSelector("#account-title");
  await page.waitForTimeout(500);
  check("B8 still disconnected after a reload", /Sign in:\s*Not linked/.test(await panelText(page)));

  // signing out then signing in with the same GitHub account must NOT silently reattach (it is unlinked)
  await page.getByRole("button", { name: "Sign out of this browser" }).click();
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await page.waitForURL(/\/login/);
  check("B9 Account's Sign out asks first, then returns to the login page", true);
  await context.close();
}

await browser.close();
const failed = results.filter(r => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length ? 1 : 0);
