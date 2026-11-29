# WP-F01 Visual foundation: tokens, CSS by role, tree logo, light code panels

Phase 1, frontend lane, first. Depends on: WP-00. Can run in parallel with: backend WPs B01–B03. Size M.

## Goal

Switch the whole UI from the blue accent to cyan-green and white (light) and bright teal on near-black (dark); replace the hexagon logo and the blue favicon with a tree; make code panels light in the light theme; split the four CSS files by role into the file layout every later WP owns; remove dead rules, unused tokens and hard-coded colours. No markup or behaviour change: the app keeps today's structure (sidebar, tabs) until WP-F02 and WP-F03 replace it.

## Why

Owner requirement 4 (theme cyan-green and white, logo is a tree). The current CSS is split by when it was written (`app/pages.css:1`), has 27 hard-coded hex values, 7 unused tokens and 6 dead rule groups (`01-frontend` 3.1, 5.1). Every later frontend WP needs a file it alone owns.

## Files

May create:
- `frontend/app/styles/tokens.css`, `base.css`, `components.css`, `shell.css`, `code.css`
- `frontend/app/styles/pages/overview.css`, `ask.css`, `guide.css`, `history.css`, `people.css`, `account.css`, `auth.css`, `how.css`
- `frontend/scripts/ui-audit/contrast-tokens.py`

May edit:
- `frontend/app/layout.tsx` (CSS imports, `viewport` export only)
- `frontend/app/icon.svg`
- `frontend/components/Brand.tsx`
- `frontend/components/CodeView.tsx` (theme only)
- `frontend/components/TreeIcons.tsx` (class names only, if they encode hues)
- `frontend/scripts/ui-audit/theme-check.mjs` (only the two paper colour constants)
- inline `style={{…}}` colour or spacing literals in `frontend/app/login/page.tsx`, `app/auth/forgot-password/page.tsx`, `app/auth/reset-password/page.tsx`, `app/auth/callback/page.tsx` may be replaced by classes in `styles/pages/auth.css` (F30), nothing else in those files

May delete (after their rules are moved): `frontend/app/globals.css`, `frontend/app/ask.css`, `frontend/app/pages.css`, `frontend/app/insight.css`.

Must not touch: any other component, `types.ts`, `lib/*`, `next.config.ts`, `package.json`, `tsconfig.json`, the backend.

Backups to `%TEMP%\devhive-wp-F01\backup\…` (copy the four CSS files and every file you edit first).

## Steps

### 1. Create the files and import them

`app/layout.tsx` imports, in this order, replacing the four old imports:

```ts
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/components.css";
import "./styles/shell.css";
import "./styles/code.css";
import "./styles/pages/overview.css";
import "./styles/pages/ask.css";
import "./styles/pages/guide.css";
import "./styles/pages/history.css";
import "./styles/pages/people.css";
import "./styles/pages/account.css";
import "./styles/pages/auth.css";
import "./styles/pages/how.css";
```

Each file starts with a one-line comment saying what it owns (copy from the table in step 3). Empty files keep just that comment.

Add to `layout.tsx`:

```ts
export const viewport: Viewport = {
  themeColor: [{ media: "(prefers-color-scheme: light)", color: "#ffffff" },
               { media: "(prefers-color-scheme: dark)", color: "#151c1b" }],
};
```

(import `Viewport` from `next`).

### 2. Tokens (`styles/tokens.css`)

Replace the two token blocks (`globals.css:2-49`) with these values. Keep every token name that is still used; remove `--white`, `--accent-hover`, `--blue`, `--green`, `--select`, `--select-line`, `--select-ink`, `--icon-script`, `--icon-python`, `--icon-config`, `--code-edge`; rename `--shadow-drawer` to `--shadow` (update its users). Before removing a name, `rg -n "var\(--<name>\)" frontend` must find no user, or you replace the users.

Light (`:root`):

```css
--paper: #f4f8f7; --surface: #ffffff; --sunken: #e8f0ee; --hover: #eef5f3;
--line: #dbe5e2; --line-strong: #c3d1cd; --control-line: #6f8480;
--ink: #14201f; --ink-2: #33423f; --muted: #4f5f5c;
--accent: #0f766e; --accent-soft: #e3f3f0; --accent-line: #9fd3ca; --accent-ink: #0b5f58;
--accent-solid: #0f766e; --accent-solid-hover: #0b5f58; --on-accent: #ffffff;
--mark: #c8ece5; --mark-line: #0f766e; --mark-ink: #14201f;
--ok: var(--accent-ink); --ok-soft: var(--accent-soft); --ok-ink: var(--accent-ink);
--warn: #8a5300; --warn-soft: #fbf0dc; --warn-ink: #5e3900;
--danger: #b0281f; --danger-soft: #fbe9e7; --danger-ink: #7d1d17;
--code-bg: #f7faf9; --code-toolbar: #eef5f3; --code-mark: #dff3ee; --code-gutter: #5d6e6a;
--tok-plain: #14201f; --tok-comment: #5d6e6a; --tok-keyword: #0b5f58; --tok-string: #7c4a03;
--tok-number: #9a3412; --tok-function: #5b3a8e; --tok-punct: #4f5f5c; --tok-tag: #0b5f58;
--icon-folder: var(--accent); --icon-file: var(--muted);
--overlay: #14201f66; --shadow: #14201f26;
--header-h: 52px; --context-h: 40px; --drawer-w: 280px; --page-max: 1200px;
```

Keep the existing space, radius, type and control tokens, except `--fs-2xl: 24px` (was 28) and `--fs-xl: 20px` (was 22).

Dark (`:root[data-theme="dark"]`):

```css
--paper: #0f1514; --surface: #151c1b; --sunken: #1d2625; --hover: #222c2a;
--line: #26302e; --line-strong: #34403d; --control-line: #7f9490;
--ink: #e6efed; --ink-2: #c3d0cd; --muted: #98aaa6;
--accent: #2dd4bf; --accent-soft: #10312d; --accent-line: #1f5a52; --accent-ink: #5eead4;
--accent-solid: #2dd4bf; --accent-solid-hover: #5eead4; --on-accent: #04201c;
--mark: #17403a; --mark-line: #2dd4bf; --mark-ink: #e6efed;
--warn: #e8b04a; --warn-soft: #33260a; --warn-ink: #f2cd85;
--danger: #ff8f85; --danger-soft: #3a1a17; --danger-ink: #ffb9b2;
--code-bg: #111917; --code-toolbar: #1d2625; --code-mark: #17403a; --code-gutter: #a3b4b0;
--tok-plain: #e6efed; --tok-comment: #a3b4b0; --tok-keyword: #5eead4; --tok-string: #f2cd85;
--tok-number: #ffb59a; --tok-function: #c9b8f5; --tok-punct: #b4c3bf; --tok-tag: #5eead4;
--overlay: #000000aa; --shadow: #00000088;
```

(`--ok*` and `--icon-*` follow the light definitions through `var()`.)

Rules (write them as a comment at the top of `tokens.css`): text on `--accent-soft` uses `--accent-ink`; `--line`, `--line-strong` and `--accent-line` never mark a control boundary; `--accent` on a light background is the darkest teal, never `#2dd4bf`; success is never shown by colour alone.

### 3. Move every rule to exactly one file

Read all four old files. Move rules verbatim (then fix colours, step 4). Map by selector:

| Selector family | File |
|---|---|
| `*`, `html`, `body`, element selectors (`button`, `input`, `select`, `textarea`, `a`, `h1`–`h4`, `p`, `strong`, `small`, `label`, `code`, `kbd`, `pre`, `samp`), `:focus-visible`, `.muted`, `.hint`, `.stack`, `.error`, `.sr-only`, `.skip-link`, `.spinner`, `@keyframes spin`, the `prefers-reduced-motion` block | `base.css` |
| `.button*`, `.text-button`, `.text-link`, `.icon-button`, `.mini-button`, `.panel`, `.section-heading`, `.empty-card`, `.unavailable`, `.pill`, `.role-pill`, `.count-badge`, `.chip`, `.scope-chip*`, `.person-chip`, `.toasts`, `.toast*`, `.avatar*`, `.inline-form`, `.two-column`, `.column-*`, `.status-note*`, `.md` and its children (markdown), anything you cannot place | `components.css` |
| `.brand*`, `.app-shell*`, `.sidebar*`, `.project-*`, `.main-area*`, `.main-content`, `.topbar*`, `.crumb*`, `.crumbs`, `.account-actions`, `.tabs*`, `.page-heading`, `.owner-badge`, `.repo-head*`, `.branch-pick`, `.sync-pill*`, `.sync-progress` | `shell.css` |
| `.code-*`, `CodeView` wrappers, line numbers, marked lines, the code toolbar | `code.css` |
| `.checklist*`, `.repo-grid`, `.repo-card*`, `.empty-welcome`, Settings repository, usage and add-repository rules | `pages/overview.css` |
| everything from `ask.css`, `.memory-*`, `.composer*`, `.depth*`, `.scope-*` (tree rows), `.ask*`, `.knowledge*`, `.insight*`, `.kgroup*`, `.outline-*`, `.answer-foot`, `.job-progress*`, `.file-pane*`, `.review-*` | `pages/ask.css` |
| `.guide*` | `pages/guide.css` |
| `.history*`, `.activity*`, `.timeline*`, `.commit*` | `pages/history.css` |
| `.people`, `.person*` (not `.person-chip`), roles editor, `.audit*`, branch-rule (override) rules | `pages/people.css` |
| account and AI-key rules (`.account*`, `.connection*`, `.provider*`, `.ai-*`) | `pages/account.css` |
| `.auth*`, `.login*`, the sign-in example code block | `pages/auth.css` |

Media-query blocks move with the rules they change (split a block if its rules go to different files). Keep every breakpoint value as it is in this WP (WP-F11 reduces them to 760, 900 and 1100).

Delete these dead rules (`01-frontend` 5.1): `.sync-schedule` (all rules and its media override), `.memory-answer.thinking` (3 rules), `@keyframes blink` and its mention in the reduced-motion block, `@keyframes shimmer`, `.tabs button`, `.tabs button:hover`, `.tabs button.selected`, `.tabs button:focus-visible`, `.repo-card.selected`, `.message button`, `.main-area--fill .message`. Merge duplicates: keep one `.insight` (drop the `ask.css` copy), one `.scope-row__open` (merge the two in `pages.css`), one `.scope-row__body`, one `.role-pill`, and put all code-viewer rules in `code.css`.

Check: count selectors before and after (`rg -o "^[^@{}][^{]*\{" <files> | Measure-Object`); after = before minus the deleted ones, with merges counted. Record both numbers.

### 4. Colours

- Replace every hex literal outside `tokens.css` with a token: sign-in example code (`globals.css:224-228`) → `--code-bg`, `--tok-*`; code view (`globals.css:293-304`, including `.code-file-dot #7ea2ee`) → `--code-*`, `--accent`; `insight.css:7-12` (toolbar buttons, marked lines, focus `#9db8ee`) → `--code-toolbar`, `--code-mark`, `--mark-line`, `--accent`; `insight.css:27` (`.md pre`) → `--code-bg` and `--tok-plain`, border `--line`.
- Shadows: keep `box-shadow` only on menus, the drawer overlay and toasts (`0 6px 24px var(--shadow)`); remove other shadows.
- The four file-icon hues become `--icon-folder` (folders) and `--icon-file` (all files).
- `.checklist li.done .checklist__mark`, `.toast--ok`, state pills that used `--ok`: they keep their check mark or words; colour now comes from `--ok` (= `--accent-ink`).

### 5. Code panels (`components/CodeView.tsx`)

Replace the `vsDark`-based theme and the `LIFT` map (`CodeView.tsx:19-27`) with:

```ts
// Colours come from tokens.css (--tok-*), so code panels are light in the light theme and dark in the dark one,
// and every colour is checked at 4.5:1 on the panel and on a highlighted line (scripts/ui-audit/contrast-tokens.py).
const THEME: PrismTheme = {
  plain: { color: "var(--tok-plain)", backgroundColor: "var(--code-bg)" },
  styles: [
    { types: ["comment", "prolog", "doctype", "cdata"], style: { color: "var(--tok-comment)", fontStyle: "italic" } },
    { types: ["punctuation", "operator"], style: { color: "var(--tok-punct)" } },
    { types: ["keyword", "atrule", "important", "selector", "tag", "builtin", "rule"], style: { color: "var(--tok-keyword)" } },
    { types: ["string", "char", "attr-value", "regex", "url", "inserted"], style: { color: "var(--tok-string)" } },
    { types: ["number", "boolean", "constant", "symbol", "deleted"], style: { color: "var(--tok-number)" } },
    { types: ["function", "class-name", "maybe-class-name"], style: { color: "var(--tok-function)" } },
    { types: ["attr-name", "property", "variable", "namespace"], style: { color: "var(--tok-tag)" } },
  ],
};
```

Remove the now-unused `themes` import. Behaviour and props unchanged.

### 6. Logo and favicon

`components/Brand.tsx`:

```tsx
/** A tree whose trunk forks into branches, each ending in a crown. One colour (currentColor), so it follows the accent. */
export function BrandMark() {
  return <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor"
    strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M12 21.5V9.5" />
    <path d="M12 15.5 7.6 11.1" />
    <path d="M12 13 16.4 8.6" />
    <circle cx="12" cy="6" r="3.2" fill="currentColor" stroke="none" />
    <circle cx="6.5" cy="10" r="2.6" fill="currentColor" stroke="none" />
    <circle cx="17.5" cy="8" r="2.6" fill="currentColor" stroke="none" />
  </svg>;
}
```

(The default `Brand` export stays.) `app/icon.svg`, exactly:

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#0f766e"/>
  <g transform="translate(8 8) scale(2)" fill="none" stroke="#ffffff" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
    <path d="M12 21V10"/>
    <path d="M12 15.5 7.6 11.1"/>
    <path d="M12 13 16.4 8.6"/>
    <circle cx="12" cy="6" r="3.4" fill="#ffffff" stroke="none"/>
    <circle cx="6.5" cy="10" r="2.8" fill="#ffffff" stroke="none"/>
    <circle cx="17.5" cy="8" r="2.8" fill="#ffffff" stroke="none"/>
  </g>
</svg>
```

### 7. Typography

`h1` uses `--fs-2xl` (now 24 px), `h2` `--fs-lg` (18 px), `h3` 16 px/600; reading text classes (`.md`, guide text) 16/1.65; nothing below 12 px. Add `font-variant-numeric: tabular-nums` to count badges and list rows that show numbers.

### 8. `scripts/ui-audit/contrast-tokens.py`

A dependency-free script (standard library only) that reads `app/styles/tokens.css`, extracts the custom properties of the `:root {` block and the `:root[data-theme="dark"] {` block (resolving `var(--x)` to its value), and prints PASS or FAIL with the ratio for every pair in this list, then `FAILURES <n>`; exit code 1 when any fail:

- text 4.5: each of `ink`, `ink-2`, `muted`, `accent` on each of `paper`, `surface`, `sunken`, `hover`, `accent-soft`; `accent-ink` on `accent-soft`, `surface`, `paper`, `hover`; `on-accent` on `accent-solid` and `accent-solid-hover`; `mark-ink` on `mark`; `warn` and `danger` on `surface`, `paper` and their `-soft`; `warn-ink` on `warn-soft`; `danger-ink` on `danger-soft`; each `tok-*` and `code-gutter` on `code-bg`, `code-mark`, `code-toolbar`.
- non-text 3.0: `control-line` and `accent` on `surface`, `paper`, `sunken`, `hover`, `accent-soft`; `accent-solid` on `surface` and `paper`; `mark-line` on `code-bg`.

Use the WCAG 2.2 formula (sRGB channel `c/12.92` when `c <= 0.04045`, else `((c+0.055)/1.055)^2.4`; luminance `0.2126 R + 0.7152 G + 0.0722 B`; ratio `(L1+0.05)/(L2+0.05)`). Expected result with the values above: 155 pairs, 0 failures (computed for `03-architecture-and-plan.md` Appendix B).

### 9. `theme-check.mjs`

Change only `DARK_PAPER = "rgb(15, 21, 20)"` and `LIGHT_PAPER = "rgb(244, 248, 247)"`.

## Checks and commands

```powershell
Set-Location "D:\otherAndGames\SIDE PROJECTS\Rag orchestrator\DevHiveMain\frontend"
..\backend\.venv\Scripts\python.exe scripts\ui-audit\contrast-tokens.py
npx tsc --noEmit
rg -n "#[0-9a-fA-F]{3,8}\b" app/styles --glob "!tokens.css"
rg -n "#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b" components
$env:NEXT_DIST_DIR = ".next-wp-f01"; npx next build
```

Browser check (no other UI builder runs in Phase 1; ports 3010 and 8010 are yours): start `..\backend\.venv\Scripts\python.exe scripts\ui-audit\journey_backend.py` (port 8010), then the frontend:

```powershell
New-Item -ItemType Directory -Force "$env:TEMP\devhive-wp-F01" | Out-Null
$env:NEXT_DIST_DIR = ".next-wp-f01"; $env:BACKEND_URL = "http://127.0.0.1:8010"
$env:NEXT_SESSION_SECRET = "wp-f01-session-secret-at-least-32-characters"
$env:DATABASE_URL = "file:$($env:TEMP -replace '\\','/')/devhive-wp-F01/ui.db"
npx prisma migrate deploy
npx next dev -p 3010 --hostname 127.0.0.1
```

(`playwright-core` is already in `node_modules`; do not install anything.) In a second shell: `node scripts/ui-audit/journey.mjs` and `node scripts/ui-audit/theme-check.mjs`. Both must pass as they did before this WP (the structure did not change). Check that `frontend\prisma\ui.db`'s modification time did not change (Prisma must have used your temp file). Then stop both servers you started (by port 3010 and 8010 only), delete `.next-wp-f01`, and restore the two Next files from the checkpoint:

```powershell
$cp = "D:\otherAndGames\SIDE PROJECTS\DevHive-checkpoint-2026-11-22-before-redesign\frontend"
Copy-Item "$cp\tsconfig.json" .\tsconfig.json -Force; Copy-Item "$cp\next-env.d.ts" .\next-env.d.ts -Force
```

## Acceptance criteria

- `contrast-tokens.py`: 0 failures.
- No hex literal in `app/styles` outside `tokens.css`; in `components` only `ProviderIcons.tsx` matches.
- The four old CSS files no longer exist; `rg -n "globals.css|ask.css|pages.css|insight.css" frontend/app frontend/components` finds nothing.
- `tsc` has no errors in code files; `next build` succeeds.
- `journey.mjs` and `theme-check.mjs` pass.
- Screenshots in `frontend/screens/` from the journey show teal links and buttons, the tree in the sidebar, light code panels in the light theme.

## Ports and dist dir

Next 3010, backend 8010 (`journey_backend.py` default), `NEXT_DIST_DIR=.next-wp-f01`, temp `%TEMP%\devhive-wp-F01`.

## Build log

Append your section with: selector counts before and after, the list of deleted dead rules, any selector you could not place (now in `components.css`), the contrast result, and the journey and theme-check results.
