"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

export type MenuItem =
  | { kind: "link"; label: string; href: string; current?: boolean }
  | { kind: "action"; label: string; onSelect: () => void; danger?: boolean }
  | { kind: "radio"; label: string; checked: boolean; onSelect: () => void }
  | { kind: "separator" }
  | { kind: "heading"; label: string; detail?: string };

/** A menu button (WAI-ARIA menu button pattern): Enter, Space or Down opens it on the first item, Up on the last;
 *  arrows, Home and End move; Escape closes and returns to the button; Tab and a click outside close it. */
export default function Menu({ label, buttonContent, items, align = "start", className }: {
  label: string;               // accessible name of the button, e.g. "Workspace: Payments"
  buttonContent: ReactNode;    // what the button shows
  items: MenuItem[];
  align?: "start" | "end";
  className?: string;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [start, setStart] = useState<"first" | "last">("first");
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);

  const entries = useCallback(() => Array.from(list.current?.querySelectorAll<HTMLElement>('[role^="menuitem"]') ?? []), []);
  const close = useCallback((restoreFocus: boolean) => {
    setOpen(false);
    if (restoreFocus) button.current?.focus();
  }, []);

  // Move focus into the list each time it opens.
  useEffect(() => {
    if (!open) return;
    const rows = entries();
    (start === "first" ? rows[0] : rows[rows.length - 1])?.focus();
  }, [open, start, entries]);

  // A click or touch outside closes it without stealing focus from where the person went.
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => { if (!wrap.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);

  function openWith(where: "first" | "last") { setStart(where); setOpen(true); }

  function onButtonKey(event: KeyboardEvent) {
    if (event.key === "ArrowDown") { event.preventDefault(); openWith("first"); }
    else if (event.key === "ArrowUp") { event.preventDefault(); openWith("last"); }
    else if (event.key === "Escape" && open) { event.preventDefault(); close(true); }
  }

  function onListKey(event: KeyboardEvent) {
    const rows = entries();
    const index = rows.indexOf(document.activeElement as HTMLElement);
    const go = (next: number) => { event.preventDefault(); rows[(next + rows.length) % rows.length]?.focus(); };
    if (event.key === "ArrowDown") go(index + 1);
    else if (event.key === "ArrowUp") go(index - 1);
    else if (event.key === "Home") go(0);
    else if (event.key === "End") go(rows.length - 1);
    else if (event.key === "Escape") { event.preventDefault(); close(true); }
    else if (event.key === "Tab") setOpen(false);
    else if (event.key === " " && document.activeElement?.tagName === "A") { event.preventDefault(); (document.activeElement as HTMLElement).click(); }
  }

  return <div ref={wrap} className={`menu${className ? ` ${className}` : ""}`}>
    <button ref={button} type="button" id={`${id}-button`} className="menu__button" aria-label={label}
      aria-haspopup="menu" aria-expanded={open} aria-controls={`${id}-list`}
      onClick={() => (open ? close(false) : openWith("first"))} onKeyDown={onButtonKey}>{buttonContent}</button>
    {open && <div ref={list} id={`${id}-list`} role="menu" tabIndex={-1} aria-labelledby={`${id}-button`} className={`menu__list menu__list--${align}`} onKeyDown={onListKey}>
      {items.map((item, index) => {
        if (item.kind === "separator") return <div key={index} role="separator" className="menu__separator" />;
        if (item.kind === "heading") return <div key={index} role="presentation" className="menu__heading">
          <strong>{item.label}</strong>{item.detail && <span>{item.detail}</span>}</div>;
        if (item.kind === "link") return <Link key={index} href={item.href} role="menuitem" tabIndex={-1} className="menu__item"
          aria-current={item.current ? "page" : undefined} onClick={() => close(true)}>{item.label}</Link>;
        if (item.kind === "radio") return <button key={index} type="button" role="menuitemradio" aria-checked={item.checked} tabIndex={-1}
          className="menu__item" onClick={() => { item.onSelect(); close(true); }}>
          <span className="menu__check" aria-hidden="true">{item.checked ? "✓" : ""}</span>{item.label}</button>;
        return <button key={index} type="button" role="menuitem" tabIndex={-1} className={`menu__item${item.danger ? " menu__item--danger" : ""}`}
          onClick={() => { item.onSelect(); close(true); }}>{item.label}</button>;
      })}
    </div>}
  </div>;
}
