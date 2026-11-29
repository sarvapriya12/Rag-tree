# DevHive design direction

Read this before changing any style or page. The measurements behind it are in [../UI_AUDIT.md](../UI_AUDIT.md). The theme is teal and white. The logo is a tree. The approach is minimal: show less, and make what is shown easy to read and check.

## What the interface is for

People open DevHive to read: an answer, the code it cites, and the commit that explains it. Everything else (workspaces, roles, sync) exists to get them there and keep it safe. So the interface is built around reading and checking evidence, not around showing features.

## Principles

1. **Reading comes first.** Answers and the Guide are 16px at a 1.65 line height, at about 70 characters per line. Interface text is 14px. Nothing is smaller than 12px.
2. **Code looks like code.** File paths, symbols, commit ids, line ranges and branch names are set in IBM Plex Mono, including inside answers. A person tells evidence from prose at a glance.
3. **One colour means "you can act on this".** Teal (`--accent`) is for links, primary buttons, the current page and the focus ring.
4. **One colour means "this is the evidence".** The marked line colour (`--mark`, `--code-mark`) is only for retrieved code lines and the card that was just cited. State uses green, amber and red, and always comes with words or an icon, never colour alone.
5. **Structure comes from space and hairlines**, not shadows, gradients or nested cards. Controls have a visible border. Cards have a quiet one. Shadows are only for menus, the drawer sheet and toasts.
6. **Every control can be reached and hit.** 36px high on desktop, 32px in dense rows, 28px for compact controls, 44px on touch screens. Nothing interactive is under 24px.
7. **Say it plainly.** No vendor names in the interface (people see "Google", not "Supabase"), no all-caps labels, no marketing words. Errors say what to do next.
8. **Each page is one part of DevHive.** Pages live in the header. A page's features live in its drawer. A drawer never links to another page.

## Tokens

All colours are tokens in `app/styles/tokens.css`. Never write a colour in a component or another stylesheet. If a token is missing, add it to both themes and run `scripts/ui-audit/contrast-tokens.py`. The only hex literals allowed outside `tokens.css` are the Google brand colours in `components/common/ProviderIcons.tsx`.

**Light theme** (`:root`)

| Token | Value | Use |
|---|---|---|
| `--paper` | `#f4f8f7` | Page background |
| `--surface` | `#ffffff` | Header, panels, cards, inputs |
| `--sunken` | `#e8f0ee` | Wells, strips outside code panels |
| `--hover` | `#eef5f3` | Hover fill |
| `--line`, `--line-strong` | `#dbe5e2`, `#c3d1cd` | Decorative dividers, no contrast duty |
| `--control-line` | `#6f8480` | Every control border (3:1) |
| `--ink`, `--ink-2`, `--muted` | `#14201f`, `#33423f`, `#4f5f5c` | Text, secondary text, hints and metadata |
| `--accent` | `#0f766e` | Links, focus ring, current page, logo |
| `--accent-soft` | `#e3f3f0` | Selected rows, current nav item |
| `--accent-line` | `#9fd3ca` | Decorative accent dividers only |
| `--accent-ink` | `#0b5f58` | Text on `--accent-soft`, and success text |
| `--accent-solid`, `--accent-solid-hover`, `--on-accent` | `#0f766e`, `#0b5f58`, `#ffffff` | Primary button fill, hover, text on it |
| `--mark`, `--mark-line`, `--mark-ink` | `#c8ece5`, `#0f766e`, `#14201f` | Cited text in prose |
| `--ok`, `--ok-soft`, `--ok-ink` | accent-ink, accent-soft, accent-ink | Success |
| `--warn`, `--warn-soft`, `--warn-ink` | `#8a5300`, `#fbf0dc`, `#5e3900` | Warning |
| `--danger`, `--danger-soft`, `--danger-ink` | `#b0281f`, `#fbe9e7`, `#7d1d17` | Errors and destructive buttons |
| `--code-bg`, `--code-toolbar`, `--code-mark`, `--code-gutter` | `#f7faf9`, `#eef5f3`, `#dff3ee`, `#5d6e6a` | Code panel (light in the light theme) |
| `--tok-plain`, `--tok-comment`, `--tok-keyword`, `--tok-string` | `#14201f`, `#5d6e6a`, `#0b5f58`, `#7c4a03` | Syntax colours |
| `--tok-number`, `--tok-function`, `--tok-punct`, `--tok-tag` | `#9a3412`, `#5b3a8e`, `#4f5f5c`, `#0b5f58` | Syntax colours |
| `--icon-folder`, `--icon-file` | accent, muted | File tree icons |
| `--overlay`, `--shadow` | `#14201f66`, `#14201f26` | Drawer backdrop; menus, drawer and toasts |

**Dark theme** (`:root[data-theme="dark"]`). Tokens not listed follow the light definitions.

| Token | Value |
|---|---|
| `--paper`, `--surface`, `--sunken`, `--hover` | `#0f1514`, `#151c1b`, `#1d2625`, `#222c2a` |
| `--line`, `--line-strong`, `--control-line` | `#26302e`, `#34403d`, `#7f9490` |
| `--ink`, `--ink-2`, `--muted` | `#e6efed`, `#c3d0cd`, `#98aaa6` |
| `--accent`, `--accent-soft`, `--accent-line`, `--accent-ink` | `#2dd4bf`, `#10312d`, `#1f5a52`, `#5eead4` |
| `--accent-solid`, `--accent-solid-hover`, `--on-accent` | `#2dd4bf`, `#5eead4`, `#04201c` |
| `--mark`, `--mark-line`, `--mark-ink` | `#17403a`, `#2dd4bf`, `#e6efed` |
| `--warn`, `--warn-soft`, `--warn-ink` | `#e8b04a`, `#33260a`, `#f2cd85` |
| `--danger`, `--danger-soft`, `--danger-ink` | `#ff8f85`, `#3a1a17`, `#ffb9b2` |
| `--code-bg`, `--code-toolbar`, `--code-mark`, `--code-gutter` | `#111917`, `#1d2625`, `#17403a`, `#a3b4b0` |
| `--tok-plain`, `--tok-comment`, `--tok-keyword`, `--tok-string` | `#e6efed`, `#a3b4b0`, `#5eead4`, `#f2cd85` |
| `--tok-number`, `--tok-function`, `--tok-punct`, `--tok-tag` | `#ffb59a`, `#c9b8f5`, `#b4c3bf`, `#5eead4` |
| `--overlay`, `--shadow` | `#000000aa`, `#00000088` |

**Rules for colour**

- Text on `--accent-soft` uses `--accent-ink`, never `--accent`.
- Lines never mark a control. `--line`, `--line-strong` and `--accent-line` are decoration. A control border uses `--control-line` (or `--accent` for a selected one).
- Success is never shown by colour alone. It always comes with a check mark or the word.
- The bright teal `#2dd4bf` is for the dark theme only. On white it is 1.86:1.
- In the dark theme the primary button is the bright fill with dark text (9.18:1). A deep fill on the dark surface leaves the button edge too faint.
- Every text pair is checked at 4.5:1 and every control or focus colour at 3:1. `scripts/ui-audit/contrast-tokens.py` checks 150 pairs and reports 0 failures.

Do not add a lighter grey for text.

## Type, space and sizes

| Scale | Values |
|---|---|
| Type | 12 (`--fs-xs`), 13 (`--fs-sm`), 14 (`--fs-body`), 16 (`--fs-read`), 18 (`--fs-lg`, h2), 20 (`--fs-xl`), 24 (`--fs-2xl`, h1). h3 is 16 at weight 600 |
| Space (4px grid) | 4, 8, 12, 16, 24, 32, 48 (`--space-1` to `--space-7`) |
| Radius | 4, 6, 8 |
| Controls | `--control` 36px, `--control-sm` 32px, `--control-xs` 28px, all 44px when `(pointer: coarse)` |
| Layout | `--header-h` 52px, `--context-h` 40px, `--drawer-w` 280px, `--page-max` 1200px |
| Line length | `--measure` 56ch, about 70 characters of running text |

- **Fonts.** IBM Plex Sans (variable, 100 to 700) for the interface and answers. IBM Plex Mono (400, 500) for code and identifiers. Both are self-hosted from `app/fonts/` (SIL Open Font License, see `app/fonts/OFL.txt`), so no request leaves for a font service. If one is ever replaced, replace both and keep the mono.
- **Weights.** 400 body, 500 labels and code, 600 headings and buttons. No 800 and no tracked capitals.
- **Numbers** in lists and tables use `font-variant-numeric: tabular-nums`.
- **Breakpoints.** Three only: 760px, 900px and 1100px. At 1100px and wider the drawer is docked. Below 1100px it is an overlay sheet. At 900px and below Ask shows one pane at a time (a Conversation and Evidence switch). At 760px and below pages are one column, the brand word is hidden and the page nav becomes a Pages menu. There is no other width in the CSS, and no `!important`.
- **Page width.** `--page-max` everywhere except Ask, which uses the full width.
- **Grid children** need `min-width: 0`, or one wide child stretches the whole page.

## The shell

Two thin sticky rows, then the page.

```
header 52px:      [drawer toggle]  (tree) DevHive   Overview  Ask  Guide  History  People  How it works    (avatar)
context bar 40px: Workspace v  >  owner/repo v  >  branch v     * Indexed 5 min ago - 400 of 1,212 files   [Sync]
drawer 280px | page body
```

- **Header.** The drawer toggle (only when the page has a drawer), the tree mark and the word DevHive (links to `/`), the page nav, and the avatar menu. The avatar menu holds Account, the theme (Match system, Light, Dark) and Sign out.
- **Page nav.** Six links with `aria-current="page"`. Ask, Guide and History need a repository: their links go to the one in the address, else the last one opened in this workspace, else the first. With no repository they are not shown.
- **Context bar.** Only inside a workspace, and not on How it works or Account. Workspace switcher, repository switcher, branch select, and the sync control: state text, coverage, a marker when GitHub has newer commits, and the Sync button (or "Read only"). A live region announces only changes (started, finished, failed), never the ageing "5 min ago".
- **Drawer rules.** The drawer holds the features of the current page only. Docked at 1100px and wider as `<aside id="page-drawer">`; an overlay sheet below. Open or closed is remembered per page in `localStorage` as `devhive_drawer_<page>`, only in docked mode. The sheet always starts closed. Defaults: Ask, Guide, History and How it works open; Overview and People closed. In sheet mode it is a modal dialog: focus moves to its heading, Tab is trapped, Escape and the close button close it, focus returns to the toggle, and the header, context bar and page are `inert`. Each feature is a `DrawerSection` with an `h2` and the id `panel-<id>`. `?panel=<id>` opens the drawer and focuses that heading. There are no new keyboard shortcuts, because they clash with screen readers.
- **Scroll.** `html { scroll-padding-top }` equals the two rows, so a focused control is never hidden behind them.

## Pages

- **Every page uses `PageFrame`** (`components/shell/PageFrame.tsx`). It renders the one `<main id="main" tabIndex={-1}>`, the `h1`, the page's drawer and the document title. Mount nothing else outside it except the context bar.
- **One `h1` per page.** Ask's `h1` is visually hidden ("Ask about owner/repo"). On every client navigation, focus moves to the `h1`.
- **Titles.** The root layout sets the template `%s · DevHive`. Workspace and repository pages set theirs in the browser with `useDocumentTitle` (`lib/title.ts`), because names come from the API.

| Route | `document.title` |
|---|---|
| `/login` | Sign in · DevHive |
| `/auth/forgot-password` | Reset your password · DevHive |
| `/auth/reset-password` | Choose a new password · DevHive |
| `/auth/callback` | Signing in · DevHive |
| `/` with no workspace | Welcome · DevHive |
| `/w/:id` | Overview · {workspace} · DevHive |
| `/w/:id/r/:repo/ask`, `guide`, `history` | Ask, Guide or History · {owner/repo} · DevHive |
| `/w/:id/people` | People · {workspace} · DevHive |
| `/how-it-works` | How it works · DevHive |
| `/account` | Account · DevHive |
| unknown address | Page not found · DevHive |
| error | Something went wrong · DevHive |

- **States.** Use `components/common/Status.tsx`: `Loading` (spinner and text, `role="status"`), `ErrorState` (`role="alert"`, a Try again button) and `EmptyState`. Say what happened and what to do.
- **Ask.** The answer is the page. Conversation and evidence sit side by side with a splitter at 901px and wider. Each question is one muted line above its answer. Under each answer: counts, a status note, Show evidence, Copy as Markdown, This helped and This did not help, and a "How this was found" fold. The composer is a prompt on its own row, with the depth control and the Ask button below it, and one line saying which AI answers.
- **Honesty.** A partial index is stated on the page that uses it: the context bar, a banner on Ask, the Guide, and in answers.

## The tree logo

The mark is a tree whose trunk forks into branches that end in round crowns, a quiet nod to git branches. It is one colour (`currentColor`), drawn on a 24 grid with strokes of 2.2 so it survives at 16px. It is `BrandMark` in `components/common/Brand.tsx`, and `app/icon.svg` is the favicon (a white tree on the light-theme teal).

It appears in the header brand (24px, `--accent`), on the sign-in, forgot-password, reset-password and callback cards (32px), on the not-found page (40px), and as the favicon. Nowhere else.

## CSS ownership

All files are imported once, in this order, by `app/layout.tsx`. A selector lives in exactly one file. A page adds rules only to its own page file. If a page needs a shared component changed, change the shared file.

| File | Owns |
|---|---|
| `app/styles/tokens.css` | `:root` and dark tokens, the `(pointer: coarse)` control sizes |
| `app/styles/base.css` | Resets, type, links, focus, form elements, `.sr-only`, `.skip-link`, `.muted`, `.hint`, `.spinner`, reduced motion |
| `app/styles/components.css` | Buttons, panels, cards, chips, menus, dialogs, toasts, empty and error states, avatars, `.md` markdown |
| `app/styles/shell.css` | Header, page nav, avatar menu, context bar, switchers, sync control, drawer, page frame |
| `app/styles/code.css` | `CodeView`, code toolbar, line numbers, marked lines |
| `app/styles/pages/overview.css` | Checklist, repository cards, the AI panel |
| `app/styles/pages/ask.css` | Ask layout, thread, composer, depth, evidence, scope tree, file pane, trace, timeline |
| `app/styles/pages/guide.css`, `history.css`, `people.css`, `account.css`, `how.css` | Those pages |
| `app/styles/pages/auth.css` | Sign-in, forgot, reset and callback screens |

`node scripts/ui-audit/unused-css.mjs` lists classes no component uses and selectors defined twice. The last run found none of either.

## Review checklist for any UI change

1. Run `contrast-tokens.py`, then `measure.mjs` and `summarize.mjs` once for `AUDIT_THEME=light` and once for `dark` (see [../UI_AUDIT.md](../UI_AUDIT.md)). Each must report no target under 24px, no text under 12px, no failing contrast and no sideways scroll.
2. Tab through the screen. Every stop shows a ring. Open and close the drawer by keyboard.
3. Check 390px wide. Nothing scrolls sideways.
4. Squint test: blur a screenshot. Is the primary action still the most obvious thing? Is evidence still distinguishable from prose?
5. Slop test. If the answer to any of these is "any similar page would have it", it is a default and needs a reason: a tracked all-caps label above a heading; decorative numbering; an icon inside a rounded square; a sparkle to mean AI; a gradient; `rounded-2xl` plus a shadow on every card; the same fade-in on every section; generic button words ("Get started", "Learn more"); a vendor or library name shown to the person using the product.
6. Say what changed in the PR description in terms of the measurements, not "cleaner" or "modern".
