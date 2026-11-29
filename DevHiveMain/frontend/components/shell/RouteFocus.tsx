"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";

/** After every navigation (not the first load) focus moves to the page's h1. Focusing a heading is how a screen
 *  reader learns that the page changed, so nothing else is announced. A page that is still loading has no heading
 *  yet: wait for it for a few seconds, unless the person has already moved on. */
export default function RouteFocus() {
  const pathname = usePathname();
  const first = useRef(true);

  useEffect(() => {
    if (first.current) { first.current = false; return; }
    let done = false;
    const stop = () => { done = true; observer.disconnect(); window.clearTimeout(timer); window.removeEventListener("keydown", stop, true); window.removeEventListener("pointerdown", stop, true); };
    const focusHeading = () => {
      const heading = document.querySelector<HTMLElement>("#main h1") ?? document.querySelector<HTMLElement>("h1");
      if (!heading || done) return;
      if (!heading.hasAttribute("tabindex")) heading.tabIndex = -1;
      heading.focus({ preventScroll: false });
      stop();
    };
    const observer = new MutationObserver(focusHeading);
    const timer = window.setTimeout(stop, 4000);
    observer.observe(document.body, { childList: true, subtree: true });
    window.addEventListener("keydown", stop, true);
    window.addEventListener("pointerdown", stop, true);
    focusHeading();
    return stop;
  }, [pathname]);

  return null;
}
