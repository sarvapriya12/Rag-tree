// Finds CSS that no component uses: every class name in app/styles is looked for in components, app (outside the styles)
// and lib, as a whole word anywhere in the text, so a name that appears only inside a template string (`row ${x}`) or a
// string concatenation still counts as used. A class that is used only through a built-up name (a template such as
// `toast--${tone}`) is listed apart, as "kept: built up in code", and is never reported as unused.
// Also lists selectors defined in more than one place, @media widths and !important.
//
//   node scripts/ui-audit/unused-css.mjs                  report only
//   node scripts/ui-audit/unused-css.mjs --write          remove the dead selectors (and rules left with none)
//   node scripts/ui-audit/unused-css.mjs --styles <dir>   read another copy of app/styles (for a before count)
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "..", "..");
const args = process.argv.slice(2);
const write = args.includes("--write");
const stylesDir = args.includes("--styles") ? path.resolve(args[args.indexOf("--styles") + 1]) : path.join(root, "app", "styles");

const walk = (dir, accept) => fs.readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
  const full = path.join(dir, entry.name);
  return entry.isDirectory() ? (entry.name.startsWith(".") || entry.name === "node_modules" ? [] : walk(full, accept)) : accept(full) ? [full] : [];
});
const cssFiles = walk(stylesDir, file => file.endsWith(".css"));

// ---- the code that may use a class
const codeFiles = [
  ...walk(path.join(root, "components"), file => /\.(tsx?|jsx?)$/.test(file)),
  ...walk(path.join(root, "app"), file => /\.(tsx?|jsx?)$/.test(file)),
  ...walk(path.join(root, "lib"), file => /\.(tsx?|jsx?)$/.test(file)),
];
// Comments are dropped first: a class named only in a comment is not used.
const code = codeFiles.map(file => fs.readFileSync(file, "utf8")).join("\n").replace(/\/\*[\s\S]*?\*\//g, " ").replace(/(?<![:"'\w])\/\/[^\n]*/g, " ");
const builtUp = [...code.matchAll(/([\w-]+(?:--|__|-))\$\{/g)].map(match => match[1]);    // "toast--${tone}" -> "toast--"
const usedWord = name => new RegExp(`(?<![\\w-])${name.replace(/[-]/g, "\\-")}(?![\\w-])`).test(code);

// ---- a small CSS reader: rules with their offsets, inside @media too; keyframe steps are not rules of ours
function parse(text, file) {
  const rules = [];
  const stripped = text.replace(/\/\*[\s\S]*?\*\//g, match => match.replace(/[^\n]/g, " "));   // comments, keeping offsets
  const stack = [];
  let start = 0;
  for (let i = 0; i < stripped.length; i++) {
    const ch = stripped[i];
    if (ch === "{") {
      const prelude = stripped.slice(start, i).trim();
      stack.push({ prelude, open: i, begin: start + (stripped.slice(start, i).length - stripped.slice(start, i).trimStart().length) });
      start = i + 1;
    } else if (ch === "}") {
      const node = stack.pop();
      if (node) {
        const parent = stack.filter(item => item.prelude.startsWith("@"));
        const inKeyframes = parent.some(item => /^@(-\w+-)?keyframes/.test(item.prelude));
        if (!node.prelude.startsWith("@") && !inKeyframes) {
          rules.push({ file, prelude: node.prelude, begin: node.begin, end: i + 1, line: stripped.slice(0, node.begin).split("\n").length,
            media: parent.filter(item => item.prelude.startsWith("@media")).map(item => item.prelude).join(" ") });
        }
      }
      start = i + 1;
    } else if (ch === ";") {
      // A ";" outside a rule body (after an @import or @charset) ends that statement; inside a rule it ends a declaration.
      if (!stack.length || stack.at(-1).prelude.startsWith("@")) start = i + 1;
    }
  }
  return { rules, stripped };
}
const splitSelectors = prelude => {   // by commas that are not inside (...) or [...]
  const parts = []; let depth = 0, from = 0;
  for (let i = 0; i < prelude.length; i++) {
    if ("([".includes(prelude[i])) depth++; else if (")]".includes(prelude[i])) depth--;
    else if (prelude[i] === "," && depth === 0) { parts.push(prelude.slice(from, i).trim()); from = i + 1; }
  }
  parts.push(prelude.slice(from).trim());
  return parts.filter(Boolean);
};
const classesOf = selector => [...selector.replace(/\[[^\]]*\]|"[^"]*"|'[^']*'/g, "").matchAll(/\.(-?[_a-zA-Z][\w-]*)/g)].map(match => match[1]);

const files = cssFiles.map(file => ({ file, text: fs.readFileSync(file, "utf8") }));
const all = files.map(item => ({ ...item, ...parse(item.text, item.file) }));
const rules = all.flatMap(item => item.rules);

// ---- what is used
const status = new Map();   // class -> "used" | "built" | "unused"
for (const name of new Set(rules.flatMap(rule => splitSelectors(rule.prelude).flatMap(classesOf)))) {
  status.set(name, usedWord(name) ? "used" : builtUp.some(prefix => name.startsWith(prefix)) ? "built" : "unused");
}
const dead = part => classesOf(part).some(name => status.get(name) === "unused");
const deadRules = [];          // rules to delete entirely
const trimmedRules = [];       // rules that keep some selectors
for (const rule of rules) {
  const parts = splitSelectors(rule.prelude);
  const gone = parts.filter(dead);
  if (!gone.length) continue;
  (gone.length === parts.length ? deadRules : trimmedRules).push({ rule, gone, keep: parts.filter(part => !dead(part)) });
}

// ---- reports
const lines = text => text.split("\n").length - (text.endsWith("\n") ? 1 : 0);
const selectorCount = rules.reduce((sum, rule) => sum + splitSelectors(rule.prelude).length, 0);
console.log(`styles: ${path.relative(root, stylesDir) || stylesDir}`);
console.log(`  files ${files.length}, lines ${files.reduce((sum, item) => sum + lines(item.text), 0)}, rules ${rules.length}, selectors ${selectorCount}, classes defined ${status.size}`);
const counts = { used: 0, built: 0, unused: 0 };
for (const value of status.values()) counts[value]++;
console.log(`  classes: used ${counts.used}, kept (built up in code) ${counts.built}, unused ${counts.unused}`);
console.log(`  rules that go entirely: ${deadRules.length}; rules that lose some selectors: ${trimmedRules.length}`);
for (const { rule, gone } of [...deadRules, ...trimmedRules]) console.log(`   ${path.relative(stylesDir, rule.file)}:${rule.line}  ${gone.join(" | ").slice(0, 110)}`);
const built = [...status].filter(([, value]) => value === "built").map(([name]) => name);
if (built.length) console.log(`  kept because the code builds the name (${[...new Set(builtUp)].join(", ")}): ${built.join(", ")}`);

// the same selector in two places (same @media context) is a duplicate; across files it breaks "one file per selector"
const seen = new Map();
for (const rule of rules) for (const part of splitSelectors(rule.prelude)) {
  const key = `${rule.media}::${part.replace(/\s+/g, " ")}`;
  seen.set(key, [...(seen.get(key) ?? []), `${path.relative(stylesDir, rule.file)}:${rule.line}`]);
}
const duplicates = [...seen].filter(([, where]) => where.length > 1);
const crossFile = duplicates.filter(([, where]) => new Set(where.map(place => place.split(":")[0])).size > 1);
console.log(`  selectors in more than one rule: ${duplicates.length} (in more than one file: ${crossFile.length})`);
for (const [key, where] of crossFile) console.log(`   ${key.replace(/^::/, "")}  ->  ${where.join(", ")}`);
const widths = new Set();
for (const item of all) for (const match of item.stripped.matchAll(/@media[^{]*/g)) widths.add(match[0].trim());
console.log(`  @media conditions: ${[...widths].join("  ;  ")}`);
console.log(`  !important: ${all.reduce((sum, item) => sum + (item.stripped.match(/!important/g) || []).length, 0)}`);
const keyframes = all.flatMap(item => [...item.stripped.matchAll(/@keyframes\s+([\w-]+)/g)].map(match => match[1]));
const usedFrames = keyframes.filter(name => all.some(item => new RegExp(`animation[^;]*\\b${name}\\b`).test(item.stripped)));
console.log(`  @keyframes: ${keyframes.length} defined, ${usedFrames.length} used`);

// ---- remove
if (write) {
  for (const item of all) {
    let text = item.text;
    const edits = [];
    for (const { rule, keep } of deadRules) if (rule.file === item.file) edits.push({ from: rule.begin, to: rule.end, replace: null });
    for (const { rule, keep } of trimmedRules) if (rule.file === item.file) edits.push({ from: rule.begin, to: text.indexOf("{", rule.begin), replace: keep.join(", ") + " " });
    if (!edits.length) continue;
    for (const edit of edits.sort((a, b) => b.from - a.from)) {
      if (edit.replace === null) {
        let to = edit.to;
        if (text[to] === "\r") to++;
        if (text[to] === "\n") to++;
        text = text.slice(0, edit.from) + text.slice(to);
      } else text = text.slice(0, edit.from) + edit.replace + text.slice(edit.to);
    }
    // an @media block that lost every rule, and the blank lines that removals leave behind
    text = text.replace(/@media[^{]*\{\s*\}\s*\n?/g, "").replace(/\n{3,}/g, "\n\n");
    fs.writeFileSync(item.file, text);
  }
  console.log(`\nwritten: ${deadRules.length} rules removed, ${trimmedRules.length} rules trimmed. Run again for the new counts.`);
}
