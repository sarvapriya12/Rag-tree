// Measure the rendered DevHive UI against accessibility and readability standards (see UI_AUDIT.md).
// Setup:  playwright-core must be installed (uses your installed Chrome; set CHROME_PATH if it is elsewhere)
// Run:    node scripts/ui-audit/measure.mjs <label> [baseUrl]   then   node scripts/ui-audit/summarize.mjs <label>
// Needs a running frontend + backend and an account that owns a workspace with one synced repository: start
// scripts/ui-audit/journey_backend.py with --seed (it makes eval@example.com and the workspace "Demo").
// Use a throwaway database (never your real one): AUDIT_URL, AUDIT_EMAIL, AUDIT_PASSWORD, AUDIT_THEME, CHROME_PATH configure it.
// Screens: sign in, create an account, Overview (and its drawer), Ask (empty, with an answer, drawer, file pane), Guide,
// History (and a commit open), People (and its drawer), How it works, Account; at 1440, 1280, 768 and 390 px wide.
// With journey_backend.py --fake-ai --seed it also measures Explain this code: a walkthrough running, one finished (its notes
// open) and an Ask > Deepest question running. Without those runs the Guide screen still holds the launcher.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const LABEL = process.argv[2] || "before";
const BASE = process.argv[3] || process.env.AUDIT_URL || "http://127.0.0.1:3010";
const CHROME = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const THEME = process.env.AUDIT_THEME || "light"; // light | dark | system
const EMAIL = process.env.AUDIT_EMAIL || "eval@example.com";
const PASSWORD = process.env.AUDIT_PASSWORD || "correct horse battery staple";
const OUT = path.resolve("results");
const SHOTS = path.resolve("screens");
fs.mkdirSync(OUT, { recursive: true });
fs.mkdirSync(SHOTS, { recursive: true });

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "laptop", width: 1280, height: 720 },
  { name: "tablet", width: 768, height: 1024 },
  { name: "phone", width: 390, height: 844 },
];

// Runs in the page: collect everything we judge.
function audit() {
  const parse = (c) => {
    const m = c.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number);
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const lum = ({ r, g, b }) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  const over = (top, bottom) => {
    const a = top.a;
    return { r: top.r * a + bottom.r * (1 - a), g: top.g * a + bottom.g * (1 - a), b: top.b * a + bottom.b * (1 - a), a: 1 };
  };
  const background = (el) => {
    const stack = [];
    for (let n = el; n; n = n.parentElement) {
      const bg = parse(getComputedStyle(n).backgroundColor);
      if (bg && bg.a > 0) { stack.push(bg); if (bg.a >= 1) break; }
    }
    let base = { r: 255, g: 255, b: 255, a: 1 };
    for (let i = stack.length - 1; i >= 0; i--) base = over(stack[i], base);
    return base;
  };
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el);
    if (s.visibility === "hidden" || s.display === "none" || Number(s.opacity) === 0) return false;
    for (let n = el; n; n = n.parentElement) if (n.hidden) return false;
    return true;
  };
  const name = (el) => {
    const cls = typeof el.className === "string" ? el.className.trim().split(/\s+/)[0] : "";
    return el.tagName.toLowerCase() + (cls ? "." + cls : "");
  };
  const label = (el) => (el.getAttribute("aria-label") || el.title || el.textContent || el.placeholder || "").replace(/\s+/g, " ").trim().slice(0, 40);

  // 1. Interactive targets
  const targets = [];
  const interactive = document.querySelectorAll("button, a[href], input:not([type=hidden]), select, textarea, summary, [role=button], [role=tab], [tabindex]:not([tabindex='-1'])");
  for (const el of interactive) {
    if (!visible(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.bottom < 0 || r.right < 0) continue;
    if (el.tagName === "A" && el.closest("p, li") && getComputedStyle(el).display === "inline") continue; // inline links are exempt (WCAG 2.5.8)
    let hitW = r.width, hitH = r.height;
    // A checkbox or radio inside a label is clicked through the whole label, so that is its target.
    if (el.matches("input[type=checkbox], input[type=radio]") && el.closest("label")) { const lr = el.closest("label").getBoundingClientRect(); hitW = lr.width; hitH = lr.height; }
    if (el.getAttribute("role") === "separator") { const pw = parseFloat(getComputedStyle(el, "::before").width); if (pw > hitW) hitW = pw; }
    targets.push({ el: name(el), label: label(el), w: Math.round(hitW * 10) / 10, h: Math.round(hitH * 10) / 10, x: Math.round(r.x), y: Math.round(r.y) });
  }

  // 2. Text: size, contrast
  const sizes = {};
  const texts = [];
  // What an SVG label sits on: the first filled shape (or HTML box) under its centre.
  const svgBackground = (el) => {
    const r = el.getBoundingClientRect();
    for (const hit of document.elementsFromPoint(r.x + r.width / 2, r.y + r.height / 2)) {
      if (hit === el) continue;
      if (hit instanceof SVGElement) {
        if (hit instanceof SVGTextElement || hit instanceof SVGSVGElement) continue;
        const hs = getComputedStyle(hit), f = parse(hs.fill);
        if (f && f.a > 0) return over({ ...f, a: f.a * Number(hs.fillOpacity || 1) }, background(hit.ownerSVGElement?.parentElement ?? document.body));
      } else return background(hit);
    }
    return background(el);
  };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.nodeValue.replace(/\s+/g, " ").trim();
    if (!text) continue;
    const el = node.parentElement;
    if (!el || ["SCRIPT", "STYLE", "NOSCRIPT"].includes(el.tagName) || !visible(el)) continue;
    const s = getComputedStyle(el);
    const size = parseFloat(s.fontSize);
    const weight = Number(s.fontWeight) || 400;
    const svg = el instanceof SVGElement;                  // SVG text is painted with `fill`, not `color`, over whatever shape is behind it
    const paint = parse(svg ? s.fill : s.color);
    if (!paint) continue;
    let alpha = 1;                                         // a faded parent (opacity) fades the text too
    for (let n = el; n; n = n.parentElement) alpha *= Number(getComputedStyle(n).opacity);
    const fg0 = { ...paint, a: paint.a * alpha };
    const bg = svg ? svgBackground(el) : background(el);
    const fg = over(fg0, bg);
    const l1 = lum(fg), l2 = lum(bg);
    const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    const large = size >= 24 || (size >= 18.66 && weight >= 700);
    const key = [name(el), size, svg ? s.fill : s.color, alpha, JSON.stringify(bg)].join("|");
    sizes[size] = (sizes[size] || 0) + text.length;
    if (seen.has(key)) { const t = texts.find((x) => x.key === key); if (t) t.count++; continue; }
    seen.add(key);
    texts.push({ key, el: name(el), size, weight, family: s.fontFamily.split(",")[0].replace(/["']/g, ""),
      color: svg ? s.fill : s.color, ratio: Math.round(ratio * 100) / 100, need: large ? 3 : 4.5, pass: ratio >= (large ? 3 : 4.5),
      letterSpacing: s.letterSpacing, caps: s.textTransform === "uppercase" || text === text.toUpperCase() && /[A-Z]{4,}/.test(text),
      sample: text.slice(0, 50), count: 1 });
  }

  // Placeholders are not text nodes: measure them against the box they sit in.
  for (const el of document.querySelectorAll("input[placeholder], textarea[placeholder]")) {
    if (!visible(el) || el.value) continue;
    const s = getComputedStyle(el), ph = getComputedStyle(el, "::placeholder");
    const paint = parse(ph.color), size = parseFloat(s.fontSize);
    if (!paint) continue;
    const bg = background(el), fg = over({ ...paint, a: paint.a * Number(ph.opacity === "" ? 1 : ph.opacity) }, bg);
    const l1 = lum(fg), l2 = lum(bg), ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    sizes[size] = (sizes[size] || 0) + el.placeholder.length;
    texts.push({ key: "placeholder|" + el.placeholder, el: name(el) + "::placeholder", size, weight: 400, family: s.fontFamily.split(",")[0].replace(/["']/g, ""),
      color: ph.color, ratio: Math.round(ratio * 100) / 100, need: 4.5, pass: ratio >= 4.5, letterSpacing: s.letterSpacing, caps: false,
      sample: el.placeholder.slice(0, 50), count: 1 });
  }

  // 3. Line length of reading text (paragraph-like blocks with real prose)
  const measures = [];
  const probe = document.createElement("span");
  probe.style.cssText = "position:absolute;visibility:hidden;white-space:pre";
  document.body.appendChild(probe);
  for (const el of document.querySelectorAll("p, li, .markdown, .answer, [class*=answer] p, [class*=message] p")) {
    if (!visible(el)) continue;
    const text = (el.textContent || "").trim();
    if (text.length < 120) continue;
    const s = getComputedStyle(el);
    probe.style.font = s.font;
    probe.textContent = text.slice(0, 200);
    const avgChar = probe.getBoundingClientRect().width / Math.min(200, text.length);
    const w = el.getBoundingClientRect().width - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
    measures.push({ el: name(el), width: Math.round(w), charsPerLine: Math.round(w / avgChar), size: parseFloat(s.fontSize),
      lineHeight: s.lineHeight === "normal" ? 1.15 : Math.round(parseFloat(s.lineHeight) / parseFloat(s.fontSize) * 100) / 100 });
  }
  probe.remove();

  // 4. Layout and overflow
  const doc = document.documentElement;
  const layout = { scrollWidth: doc.scrollWidth, clientWidth: doc.clientWidth, hOverflow: doc.scrollWidth > doc.clientWidth + 1,
    panes: {} };
  for (const sel of [".app-header", ".context-bar", "#page-drawer", ".page-main", ".ask", ".ask__chat", ".ask__knowledge", ".auth-card", ".composer", ".ask__thread", "textarea"]) {
    const el = document.querySelector(sel);
    if (el && visible(el)) { const r = el.getBoundingClientRect(); layout.panes[sel] = { w: Math.round(r.width), h: Math.round(r.height) }; }
  }
  const clipped = [];
  for (const el of document.querySelectorAll("body *")) {
    if (!visible(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.right > doc.clientWidth + 2 && getComputedStyle(el).position !== "fixed" && !el.closest("[style*='overflow'], .scope__tree, .ask__thread, .knowledge__scroll, .file-pane__body, .outline-list, pre, code, .code-scroll, .map__scroll, .specimen__code, .md table")) {
      clipped.push({ el: name(el), right: Math.round(r.right), label: label(el) });
      if (clipped.length > 8) break;
    }
  }
  layout.pokesOut = clipped;

  // 5. Fonts and misc
  const families = {};
  for (const el of document.querySelectorAll("body *")) {
    if (!visible(el)) continue;
    const f = getComputedStyle(el).fontFamily.split(",")[0].replace(/["']/g, "");
    families[f] = (families[f] || 0) + 1;
  }
  const h = (t) => [...document.querySelectorAll(t)].filter(visible).map((e) => ({ t: t, size: parseFloat(getComputedStyle(e).fontSize), text: e.textContent.trim().slice(0, 40) }));
  return { targets, texts, sizes, measures, layout, families, headings: [...h("h1"), ...h("h2"), ...h("h3")],
    imagesWithoutAlt: [...document.images].filter((i) => !i.alt && visible(i)).length,
    inputsWithoutLabel: [...document.querySelectorAll("input:not([type=hidden]), select, textarea")].filter((i) => visible(i) && !i.labels?.length && !i.getAttribute("aria-label") && !i.getAttribute("aria-labelledby")).map((i) => label(i) || name(i)) };
}

// Press Tab through the page and record which stops show no visible focus indicator.
async function focusAudit(page, limit = 45) {
  const lost = [];
  let count = 0;
  await page.evaluate(() => { document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0); });
  for (let i = 0; i < limit; i++) {
    await page.keyboard.press("Tab");
    const info = await page.evaluate(() => {
      const el = document.activeElement;
      if (!el || el === document.body) return null;
      const s = getComputedStyle(el);
      const outline = s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0;
      let shadow = s.boxShadow && s.boxShadow !== "none";
      // The ring may be drawn on a wrapper that holds the focus (the question box's frame).
      for (let n = el.parentElement, depth = 0; n && depth < 3 && !shadow; n = n.parentElement, depth++) {
        const ps = getComputedStyle(n);
        if (n.matches(":focus-within") && ps.boxShadow && ps.boxShadow !== "none") shadow = true;
      }
      const r = el.getBoundingClientRect();
      const cls = typeof el.className === "string" ? el.className.trim().split(/\s+/)[0] : "";
      return { tag: el.tagName.toLowerCase() + (cls ? "." + cls : ""), label: (el.getAttribute("aria-label") || el.textContent || el.placeholder || "").replace(/\s+/g, " ").trim().slice(0, 30),
        visibleRing: outline || shadow, w: r.width, h: r.height };
    });
    if (!info) continue;
    count++;
    if (!info.visibleRing) lost.push(info);
  }
  return { stops: count, withoutIndicator: lost };
}

const browser = await chromium.launch({ executablePath: CHROME, headless: true });
const results = { label: LABEL, base: BASE, pages: [] };

async function snapshot(page, vp, key, withFocus = false) {
  await page.waitForTimeout(500);
  const data = await page.evaluate(audit);
  data.focus = withFocus ? await focusAudit(page) : undefined;
  data.page = key; data.viewport = vp.name; data.vw = vp.width; data.vh = vp.height;
  results.pages.push(data);
  await page.screenshot({ path: path.join(SHOTS, `${LABEL}-${key}-${vp.name}.png`), fullPage: false });
  console.log(`${key.padEnd(22)} ${vp.name.padEnd(8)} targets=${data.targets.length} small<24=${data.targets.filter((t) => t.w < 24 || t.h < 24).length} textFails=${data.texts.filter((t) => !t.pass).length} overflow=${data.layout.hOverflow}`);
}

// A page that is slow to load is measured as it is; a screen that cannot be reached is reported, not skipped silently.
async function settle(page) {
  await page.waitForLoadState("networkidle").catch(() => {});
  await page.getByRole("heading", { level: 1 }).first().waitFor({ timeout: 20000 }).catch(() => {});
  await page.waitForTimeout(400);
}

for (const vp of VIEWPORTS) {
  const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, deviceScaleFactor: 1, hasTouch: vp.name === "phone" });
  await context.addInitScript(mode => { try { if (mode !== 'system') localStorage.setItem('devhive_theme', mode); } catch {} }, THEME);
  const page = await context.newPage();
  page.setDefaultTimeout(60000);
  const at = async (address, key, withFocus = false) => { await page.goto(`${BASE}${address}`, { waitUntil: "networkidle" }); await settle(page); await snapshot(page, vp, key, withFocus); };
  try {
    // ---- sign-in screens
    await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
    await page.waitForSelector(".auth-providers", { timeout: 8000 }).catch(() => {});
    await snapshot(page, vp, "login", vp.name === "desktop");
    await page.getByRole("button", { name: /create an account/i }).click();
    await snapshot(page, vp, "register");
    await page.getByRole("button", { name: /^sign in$/i }).first().click().catch(() => {});

    // ---- sign in with the seeded eval user
    await page.fill('input[type=email]', EMAIL);
    await page.fill('input[type=password]', PASSWORD);
    await page.locator("form button.button-primary").click();
    await page.waitForFunction(() => !location.pathname.startsWith("/login"), null, { timeout: 60000 });
    await page.waitForLoadState("networkidle");

    // ---- the seeded workspace and repository, found through the same API the pages use
    const ids = await page.evaluate(async () => {
      const projects = await (await fetch("/api/backend/projects")).json();
      const repositories = await (await fetch(`/api/backend/projects/${projects[0].id}/repositories`)).json();
      return { workspace: projects[0].id, repository: repositories[0].id, branch: repositories[0].default_branch };
    });
    const w = `/w/${ids.workspace}`, r = `${w}/r/${ids.repository}`;

    // ---- Overview: the page, then its drawer (docked from 1100px, a sheet below)
    await at(w, "overview", vp.name === "desktop");
    await at(`${w}?panel=ai`, "overview-drawer");

    // ---- Ask: empty, the drawer's scope and recent questions, then a question with an answer, then a file beside it
    await at(`${r}/ask`, "ask-empty", vp.name === "desktop");
    await at(`${r}/ask?panel=scope`, "ask-drawer");
    await page.goto(`${BASE}${r}/ask`, { waitUntil: "networkidle" });
    await settle(page);
    await page.getByLabel("Ask a question about this code").fill("Where is detectFaces implemented?");
    await page.getByRole("button", { name: /^ask$/i }).first().click();
    await page.locator(".memory-answer").first().waitFor({ timeout: 120000 }).catch(() => {});
    await page.waitForTimeout(1200);
    await snapshot(page, vp, "ask-answer");
    await at(`${r}/ask?file=src%2Fdetect.cpp`, "ask-file");

    // ---- Guide, with its Explain this code launcher
    await at(`${r}/guide`, "guide");
    await page.locator(".launcher__estimate").first().waitFor({ timeout: 10000 }).catch(() => {});
    await page.waitForTimeout(800);
    await snapshot(page, vp, "guide-explain");
    // ---- Explain runs: a walkthrough running, a walkthrough finished (a file's note open), Deepest running on Ask
    const runs = await page.evaluate(async ({ repo, branch }) => {
      const reply = await fetch(`/api/backend/repositories/${repo}/explain-runs?branch=${encodeURIComponent(branch)}`);
      return reply.ok ? (await reply.json()).runs : [];
    }, { repo: ids.repository, branch: ids.branch });
    const held = runs.find(run => run.mode === "walkthrough" && run.status === "running");
    const finished = runs.find(run => run.mode === "walkthrough" && run.status === "done");
    const asked = runs.find(run => run.mode === "question" && run.status === "running");
    const atRun = async (address, key, selector, prepare) => {
      await page.goto(`${BASE}${address}`, { waitUntil: "networkidle" });
      await settle(page);
      await page.locator(selector).first().waitFor({ timeout: 20000 }).catch(() => console.log(`   (${key}: ${selector} did not appear)`));
      if (prepare) await prepare();
      await snapshot(page, vp, key);
    };
    if (held) await atRun(`${r}/guide?run=${held.id}`, "guide-run-running", ".walk .run");
    else console.log("no running walkthrough was seeded: start journey_backend.py with --fake-ai --seed to measure it");
    if (finished) await atRun(`${r}/guide?run=${finished.id}`, "guide-run-done", ".walk .run-answer", async () => {
      await page.locator(".walk .runfolder > summary").first().click().catch(() => {});
      await page.locator(".walk .runfile > summary").first().click().catch(() => {});
      await page.waitForTimeout(500);
    });
    if (asked) await atRun(`${r}/ask?run=${asked.id}`, "ask-deepest-running", ".memory-exchange--live .run");
    // ---- History: the list, then a commit open in place
    await at(`${r}/history`, "history");
    await page.locator(".history-row button, button.history-row").first().click().catch(() => {});
    await page.waitForTimeout(900);
    await snapshot(page, vp, "history-commit");
    // ---- People: the list, then the Add someone drawer
    await at(`${w}/people`, "people");
    await at(`${w}/people?panel=add-person`, "people-drawer");
    // ---- the pages with no repository
    await at("/how-it-works", "how");
    await at("/account", "account");
  } catch (error) {
    console.log(`!! ${vp.name}: ${error.message.split("\n")[0]}`);
    await page.screenshot({ path: path.join(SHOTS, `${LABEL}-error-${vp.name}.png`) }).catch(() => {});
  }
  await context.close();
}
await browser.close();
fs.writeFileSync(path.join(OUT, `${LABEL}.json`), JSON.stringify(results, null, 1));
console.log("saved", path.join(OUT, `${LABEL}.json`));
