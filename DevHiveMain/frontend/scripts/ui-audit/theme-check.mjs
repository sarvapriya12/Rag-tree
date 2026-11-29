// Checks the theme behaviour in a real browser: follows the system, toggle cycles and persists, no flash on load,
// and the Account page's explicit choice and the avatar menu's stay in step.   node scripts/ui-audit/theme-check.mjs
// Needs the same running frontend + backend and sign-in account as measure.mjs (journey_backend.py --seed; AUDIT_URL, AUDIT_EMAIL, AUDIT_PASSWORD, CHROME_PATH).
import { chromium } from "playwright-core";

const BASE = process.env.AUDIT_URL || "http://127.0.0.1:3010";
const EMAIL = process.env.AUDIT_EMAIL || "eval@example.com";
const PASSWORD = process.env.AUDIT_PASSWORD || "correct horse battery staple";
const DARK_PAPER = "rgb(15, 21, 20)", LIGHT_PAPER = "rgb(244, 248, 247)";
const results = [];
const check = (name, ok, detail = "") => { results.push(ok); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  -> " + detail : ""}`); };

const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", headless: true });
const state = page => page.evaluate(() => ({ theme: document.documentElement.dataset.theme, mode: document.documentElement.dataset.themeMode,
  saved: localStorage.getItem("devhive_theme"), bg: getComputedStyle(document.body).backgroundColor,
  scheme: getComputedStyle(document.documentElement).colorScheme }));

// 1. Nothing saved: the page follows the operating system, live.
{
  const context = await browser.newContext({ colorScheme: "dark", viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  let s = await state(page);
  check("1a system dark -> dark theme, mode 'system'", s.theme === "dark" && s.mode === "system" && s.bg === DARK_PAPER && s.scheme === "dark", JSON.stringify(s));
  await page.emulateMedia({ colorScheme: "light" });
  await page.waitForTimeout(300);
  s = await state(page);
  check("1b system switches to light while the page is open -> page follows", s.theme === "light" && s.bg === LIGHT_PAPER, s.theme);

  // 2. The toggle cycles system -> light -> dark -> system and saves.
  const toggle = page.locator(".auth-theme button");
  check("2a toggle announces what it does", /Theme: Match system\. Switch to Light\./.test(await toggle.getAttribute("aria-label")));
  await toggle.click(); s = await state(page);
  check("2b click 1 -> Light, saved", s.theme === "light" && s.mode === "light" && s.saved === "light");
  await toggle.click(); s = await state(page);
  check("2c click 2 -> Dark, saved", s.theme === "dark" && s.mode === "dark" && s.saved === "dark" && s.bg === DARK_PAPER);
  await page.emulateMedia({ colorScheme: "light" });
  await page.reload({ waitUntil: "networkidle" }); s = await state(page);
  check("2d explicit Dark survives a reload even when the system says light", s.theme === "dark" && s.mode === "dark", JSON.stringify(s));
  await page.locator(".auth-theme button").click(); s = await state(page);
  check("2e click 3 -> back to Match system, nothing saved, follows system (light)", s.mode === "system" && s.saved === null && s.theme === "light");
  await context.close();
}

// 3. No flash: the choice is applied by a script in <head> before anything paints.
{
  const context = await browser.newContext({ colorScheme: "light", viewport: { width: 1280, height: 800 } });
  await context.addInitScript(() => { try { localStorage.setItem("devhive_theme", "dark"); } catch {} });
  const page = await context.newPage();
  await page.addInitScript(() => document.addEventListener("DOMContentLoaded", () => { window.__atDcl = { theme: document.documentElement.dataset.theme, bg: getComputedStyle(document.body).backgroundColor }; }));
  const html = await (await context.request.get(`${BASE}/login`)).text();
  const head = html.slice(html.indexOf("<head"), html.indexOf("</head>"));
  // Next adds its own async scripts first; those do not block rendering. What matters is an inline script that does,
  // sitting in <head> before <body>.
  const inline = [...head.matchAll(/<script([^>]*)>([^<]*)<\/script>/g)].find(m => m[2].includes("devhive_theme"));
  check("3a the boot script is inline, blocking (no async, defer or module) and before <body>", !!inline && !/(async|defer|type=)/.test(inline[1]) && html.indexOf("devhive_theme") < html.indexOf("<body"));
  await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
  const early = await page.evaluate(() => window.__atDcl);
  check("3b dark is already applied at DOMContentLoaded (no light flash)", early?.theme === "dark" && early?.bg === DARK_PAPER, JSON.stringify(early));
  await context.close();
}

// 4. The Account page has the explicit choice (three radios), and the avatar menu in the header shows the same one.
{
  const context = await browser.newContext({ colorScheme: "light", viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  page.setDefaultTimeout(60000);
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("input[type=email]", EMAIL);
  await page.fill("input[type=password]", PASSWORD);
  await page.locator("form button.button-primary").click();
  await page.waitForFunction(() => !location.pathname.startsWith("/login"));
  await page.goto(`${BASE}/account`, { waitUntil: "networkidle" });
  await page.getByRole("heading", { name: "Appearance" }).waitFor();
  const radios = page.getByRole("group", { name: "Theme" }).getByRole("radio");
  const checked = async name => page.getByRole("radio", { name }).isChecked();
  const menuChecked = async name => {   // open the avatar menu, read the Theme radio items, close it again
    await page.getByRole("button", { name: /^Account menu for/ }).click();
    const value = await page.getByRole("menuitemradio", { name }).getAttribute("aria-checked");
    await page.keyboard.press("Escape");
    return value === "true";
  };
  check("4a three choices, 'Match system' selected first", (await radios.count()) === 3 && await checked("Match system"));
  await page.getByRole("radio", { name: "Dark" }).check();
  let s = await state(page);
  check("4b choosing Dark applies it at once", s.theme === "dark" && s.mode === "dark" && s.saved === "dark" && await checked("Dark") && s.bg === DARK_PAPER);
  check("4c the avatar menu in the header follows the same choice", await menuChecked("Dark") && !(await menuChecked("Light")));
  await page.getByRole("radio", { name: "Light" }).check(); s = await state(page);
  check("4d choosing Light applies it at once", s.theme === "light" && s.bg === LIGHT_PAPER && await menuChecked("Light"));
  await page.getByRole("button", { name: /^Account menu for/ }).click();
  await page.getByRole("menuitemradio", { name: "Dark" }).click(); s = await state(page);
  check("4e choosing Dark in the avatar menu changes the Account radios too", s.theme === "dark" && await checked("Dark"));
  await page.reload({ waitUntil: "networkidle" });
  s = await state(page);
  check("4f the choice survives a reload with no flash (the page is dark when it loads)", s.theme === "dark" && s.mode === "dark" && s.bg === DARK_PAPER);
  await context.close();
}

// 5. The Explain screens (the launcher, a running run, a finished run, Deepest running) take their colours from the theme, in
// both themes. The running and finished runs exist when journey_backend.py was started with --fake-ai --seed.
for (const [scheme, paper] of [["light", LIGHT_PAPER], ["dark", DARK_PAPER]]) {
  const context = await browser.newContext({ colorScheme: scheme, viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  page.setDefaultTimeout(60000);
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("input[type=email]", EMAIL);
  await page.fill("input[type=password]", PASSWORD);
  await page.locator("form button.button-primary").click();
  await page.waitForFunction(() => !location.pathname.startsWith("/login"));
  const ids = await page.evaluate(async () => {
    const projects = await (await fetch("/api/backend/projects")).json();
    const repositories = await (await fetch(`/api/backend/projects/${projects[0].id}/repositories`)).json();
    const runs = await (await fetch(`/api/backend/repositories/${repositories[0].id}/explain-runs?branch=${encodeURIComponent(repositories[0].default_branch)}`)).json();
    return { base: `/w/${projects[0].id}/r/${repositories[0].id}`, runs: runs.runs ?? [] };
  });
  const look = async (address, selector) => {
    await page.goto(`${BASE}${ids.base}${address}`, { waitUntil: "networkidle" });
    await page.locator(selector).first().waitFor();
    return page.evaluate(selector => { const el = document.querySelector(selector); const s = getComputedStyle(el);
      return { theme: document.documentElement.dataset.theme, bg: s.backgroundColor, color: s.color, edge: s.borderLeftColor }; }, selector);
  };
  const launcher = await look("/guide", ".launcher__estimate");
  check(`5a [${scheme}] Guide: the launcher's text is not the page colour`, launcher.theme === scheme && launcher.color !== paper, JSON.stringify(launcher));
  const held = ids.runs.find(run => run.mode === "walkthrough" && run.status === "running");
  const done = ids.runs.find(run => run.mode === "walkthrough" && run.status === "done");
  const asked = ids.runs.find(run => run.mode === "question" && run.status === "running");
  if (!held || !done || !asked) console.log(`   (5b-5d skipped in ${scheme}: no seeded runs; start journey_backend.py with --fake-ai --seed)`);
  else {
    const running = await look(`/guide?run=${held.id}`, ".walk .run");
    check(`5b [${scheme}] a running walkthrough's panel is the paper colour, with its accent edge`, running.theme === scheme && running.bg === paper && running.edge !== running.bg, JSON.stringify(running));
    const answer = await look(`/guide?run=${done.id}`, ".walk .run-answer .md");
    check(`5c [${scheme}] a finished walkthrough's text is readable on the page`, answer.theme === scheme && answer.color !== paper, JSON.stringify(answer));
    const deepest = await look(`/ask?run=${asked.id}`, ".memory-exchange--live .run");
    check(`5d [${scheme}] Ask > Deepest running: the panel is the paper colour`, deepest.theme === scheme && deepest.bg === paper, JSON.stringify(deepest));
  }
  await context.close();
}

await browser.close();
const failed = results.filter(ok => !ok).length;
console.log(`\n${results.length - failed}/${results.length} checks passed`);
process.exit(failed ? 1 : 0);
