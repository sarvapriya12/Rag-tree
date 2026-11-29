"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { usePageDrawer, type PageKey } from "@/lib/drawer";
import { useDocumentTitle } from "@/lib/title";

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** One feature of a page's drawer. The id builds `#panel-<id>`, which `?panel=<id>` in the address opens and focuses. */
export function DrawerSection({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return <section id={`panel-${id}`} className="drawer__section" aria-labelledby={`panel-${id}-title`}>
    <h2 id={`panel-${id}-title`} tabIndex={-1}>{title}</h2>
    {children}
  </section>;
}

/** The frame every page sits in: an optional drawer of that page's features (docked beside the page from 1100px,
 *  a sheet over it below), and the page heading with its actions. It also sets the document title.
 *  It renders the page's `<main id="main">`, so the sticky header and context bar sit outside it. */
export default function PageFrame({ page, title, titleHidden = false, documentTitle, drawer, drawerLabel,
  defaultDrawerOpen = false, actions, wide = false, children }: {
  page: PageKey; title: string; titleHidden?: boolean;
  documentTitle: (string | null | undefined)[];  // ["Ask", "team/alpha"] -> "Ask · team/alpha · DevHive"
  drawer?: ReactNode;                              // DrawerSection elements; omit for a page without a drawer
  drawerLabel?: string;                            // "Ask tools"
  defaultDrawerOpen?: boolean; actions?: ReactNode; wide?: boolean; children: ReactNode;
}) {
  const hasDrawer = Boolean(drawer);
  const label = drawerLabel ?? "Page tools";
  const { open, docked, setOpen } = usePageDrawer(page, label, defaultDrawerOpen, hasDrawer);
  const overlay = hasDrawer && !docked;
  const sheet = overlay && open;
  const panel = useSearchParams().get("panel");
  const [wanted, setWanted] = useState<string | null>(null);
  const drawerRef = useRef<HTMLElement>(null);
  useDocumentTitle(documentTitle);

  // A sheet over the page: focus its heading, make everything behind it inert, and give focus back to the toggle.
  useEffect(() => {
    if (!sheet) return;
    const behind = Array.from(document.querySelectorAll(".app-header, .context-bar, #main"));
    behind.forEach(element => element.setAttribute("inert", ""));
    document.getElementById("page-drawer-title")?.focus();
    return () => {
      behind.forEach(element => element.removeAttribute("inert"));
      document.querySelector<HTMLElement>('[aria-controls="page-drawer"]')?.focus();
    };
  }, [sheet]);

  // `?panel=<id>` opens the drawer (without changing what is remembered) and moves focus to that section.
  useEffect(() => {
    if (!panel || !hasDrawer) return;
    setOpen(true, false);
    setWanted(panel);
  }, [panel, hasDrawer, setOpen]);
  useEffect(() => {
    if (!wanted || !open) return;
    const heading = document.getElementById(`panel-${wanted}-title`);
    if (heading) { heading.focus(); heading.scrollIntoView({ block: "nearest" }); }
    setWanted(null);
  }, [wanted, open]);

  // While the sheet is open: Escape closes it, and Tab goes round inside it instead of out to the page behind.
  useEffect(() => {
    if (!sheet) return;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") { event.preventDefault(); setOpen(false); return; }
      if (event.key !== "Tab") return;
      const items = Array.from(drawerRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? []).filter(item => item.offsetParent !== null);
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1], active = document.activeElement;
      if (event.shiftKey && (active === first || !items.includes(active as HTMLElement))) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && active === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [sheet, setOpen]);

  const heading = <h1 tabIndex={-1} className={titleHidden ? "sr-only" : undefined}>{title}</h1>;
  const dockedOpen = hasDrawer && docked && open;
  return <div className={`page-layout${wide ? " page-layout--wide" : ""}${dockedOpen ? " page-layout--drawer" : ""}`} data-page={page}>
    {hasDrawer && <aside ref={drawerRef} id="page-drawer" hidden={!open} className={`drawer${overlay ? " drawer--overlay" : ""}`}
      {...(overlay ? { role: "dialog", "aria-modal": true, "aria-labelledby": "page-drawer-title" } : { "aria-label": label })}>
      <div className="drawer__head">
        <h2 id="page-drawer-title" className="drawer__title" tabIndex={-1}>{label}</h2>
        <button type="button" className="icon-button" aria-label={`Close ${label}`} onClick={() => setOpen(false)}><span aria-hidden="true">×</span></button>
      </div>
      {drawer}
    </aside>}
    {sheet && (
      // The sheet's own close button and Escape are the keyboard routes; the backdrop is for the pointer.
      <div className="drawer-backdrop" aria-hidden="true" onClick={() => setOpen(false)} />
    )}
    <main id="main" tabIndex={-1} className="page-main">
      {titleHidden && !actions ? heading : <div className="page-head">{heading}<div className="page-head__actions">{actions}</div></div>}
      {children}
    </main>
  </div>;
}
