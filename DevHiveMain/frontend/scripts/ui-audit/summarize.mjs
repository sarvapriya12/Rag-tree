import fs from "node:fs";
const label = process.argv[2] || "before";
const only = process.argv[3]; // optional viewport filter
const data = JSON.parse(fs.readFileSync(`results/${label}.json`, "utf8"));
const pages = data.pages.filter((p) => !only || p.viewport === only);

const uniq = (rows, key) => { const m = new Map(); for (const r of rows) { const k = key(r); if (!m.has(k)) m.set(k, { ...r, where: new Set() }); m.get(k).where.add(r.page + "@" + r.viewport); } return [...m.values()]; };

console.log(`\n=== ${label} (${pages.length} screens) ===`);

// Targets
const targets = pages.flatMap((p) => p.targets.map((t) => ({ ...t, page: p.page, viewport: p.viewport, vw: p.vw })));
const bad = (min) => targets.filter((t) => Math.min(t.w, t.h) < min);
console.log(`\nTARGET SIZE (pointer targets; WCAG AA min 24px, comfortable 32px, touch 44px)`);
console.log(`  total ${targets.length}; under 24px: ${bad(24).length}; under 32px: ${bad(32).length}`);
for (const r of uniq(bad(24), (t) => t.el + "|" + t.label)) console.log(`   <24  ${String(r.w).padStart(5)}x${String(r.h).padEnd(5)} ${r.el} "${r.label}"  [${[...r.where].slice(0, 3).join(", ")}${r.where.size > 3 ? " +" + (r.where.size - 3) : ""}]`);
const desk = targets.filter((t) => t.vw >= 1280);
const under32 = uniq(desk.filter((t) => Math.min(t.w, t.h) >= 24 && Math.min(t.w, t.h) < 32), (t) => t.el + "|" + t.label);
console.log(`  desktop controls 24-31px (below the 32px comfort size): ${under32.length}`);
for (const r of under32.slice(0, 14)) console.log(`   <32  ${String(r.w).padStart(5)}x${String(r.h).padEnd(5)} ${r.el} "${r.label}"`);
const phone = targets.filter((t) => t.vw <= 430);
console.log(`  phone controls under 44px: ${phone.filter((t) => Math.min(t.w, t.h) < 44).length} of ${phone.length}`);

// Text sizes
const sizeTotals = {};
for (const p of pages) for (const [s, n] of Object.entries(p.sizes)) sizeTotals[s] = (sizeTotals[s] || 0) + n;
const totalChars = Object.values(sizeTotals).reduce((a, b) => a + b, 0);
const under = (lim) => Object.entries(sizeTotals).filter(([s]) => parseFloat(s) < lim).reduce((a, [, n]) => a + n, 0);
console.log(`\nTEXT SIZE (share of all characters on screen)`);
console.log(`  under 12px: ${(under(12) / totalChars * 100).toFixed(1)}%   under 13px: ${(under(13) / totalChars * 100).toFixed(1)}%   under 14px: ${(under(14) / totalChars * 100).toFixed(1)}%`);
console.log(`  sizes in use (px: chars): ` + Object.entries(sizeTotals).sort((a, b) => a[0] - b[0]).map(([s, n]) => `${s}:${n}`).join("  "));
const tiny = uniq(pages.flatMap((p) => p.texts.filter((t) => t.size < 12).map((t) => ({ ...t, page: p.page, viewport: p.viewport }))), (t) => t.el + "|" + t.size);
for (const r of tiny.slice(0, 14)) console.log(`   ${String(r.size).padStart(4)}px  ${r.el.padEnd(26)} "${r.sample.slice(0, 32)}"`);
const fams = {};
for (const p of pages) for (const [f, n] of Object.entries(p.families)) fams[f] = (fams[f] || 0) + n;
console.log(`  font families: ` + Object.entries(fams).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([f, n]) => `${f} (${n})`).join(", "));

// Contrast
const fails = uniq(pages.flatMap((p) => p.texts.filter((t) => !t.pass).map((t) => ({ ...t, page: p.page, viewport: p.viewport }))), (t) => t.el + "|" + t.color + "|" + t.size);
console.log(`\nCONTRAST (text needs 4.5:1; large text 3:1)  failing combinations: ${fails.length}`);
for (const r of fails.sort((a, b) => a.ratio - b.ratio).slice(0, 18)) console.log(`   ${String(r.ratio).padStart(5)}:1 (need ${r.need}) ${String(r.size).padStart(4)}px ${r.el.padEnd(24)} "${r.sample.slice(0, 30)}"`);

// Line length
const ms = pages.flatMap((p) => p.measures.map((m) => ({ ...m, page: p.page, viewport: p.viewport }))).filter((m) => m.viewport !== "phone");
console.log(`\nLINE LENGTH of prose (target 45-75 characters; line-height 1.4-1.6)`);
for (const r of uniq(ms, (m) => m.el + "|" + m.charsPerLine).slice(0, 10)) console.log(`   ${String(r.charsPerLine).padStart(4)} chars  ${String(r.size).padStart(4)}px lh ${r.lineHeight}  ${r.el}  [${[...r.where][0]}]`);

// Layout
console.log(`\nLAYOUT`);
for (const p of pages.filter((p) => p.page.startsWith("ask") && p.vw >= 768)) {
  const L = p.layout.panes;
  console.log(`   ${p.page}@${p.viewport} ${p.vw}px: header ${L[".app-header"]?.h ?? "-"}px high  drawer ${L["#page-drawer"]?.w ?? "-"}  main ${L[".page-main"]?.w ?? "-"}  chat ${L[".ask__chat"]?.w ?? "-"}  evidence ${L[".ask__knowledge"]?.w ?? "-"}`);
}
const sideways = pages.filter((p) => p.layout.hOverflow);
for (const p of sideways) console.log(`   horizontal scroll: ${p.page}@${p.viewport} (page ${p.layout.scrollWidth}px in ${p.layout.clientWidth}px)`);
console.log(`  screens that scroll sideways: ${sideways.length}`);

// Focus
for (const p of pages.filter((p) => p.focus)) console.log(`\nKEYBOARD FOCUS ${p.page}@${p.viewport}: ${p.focus.stops} stops, ${p.focus.withoutIndicator.length} without a visible indicator` + p.focus.withoutIndicator.slice(0, 5).map((f) => `\n   ${f.tag} "${f.label}"`).join(""));
const nolabel = uniq(pages.flatMap((p) => p.inputsWithoutLabel.map((l) => ({ label: l, page: p.page, viewport: p.viewport }))), (r) => r.label);
console.log(`\nINPUTS WITHOUT A LABEL: ${nolabel.length}` + nolabel.slice(0, 6).map((r) => `\n   ${r.label}`).join(""));
