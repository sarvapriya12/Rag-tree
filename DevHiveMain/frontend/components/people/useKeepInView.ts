"use client";

import { useEffect } from "react";

/** A `?panel=` link focuses its section's heading, but the sections above it (the Add form, its suggestions) fill in a
 *  moment later and push the heading out of sight. While the heading still has focus, scroll it back into view each
 *  time a section changes size. It stops at the first key press or click, or after a few seconds. */
export function useKeepInView(panel: string | null, open: boolean) {
  useEffect(() => {
    if (!panel || !open) return;
    const drawer = document.getElementById("page-drawer");
    if (!drawer) return;
    const keep = () => {
      const heading = document.getElementById(`panel-${panel}-title`);
      if (heading && document.activeElement === heading) heading.scrollIntoView({ block: "start" });
    };
    const observer = new ResizeObserver(keep);
    drawer.querySelectorAll(".drawer__section").forEach(section => observer.observe(section));
    const stop = () => observer.disconnect();
    const timer = window.setTimeout(stop, 4000);
    window.addEventListener("keydown", stop, { once: true });
    window.addEventListener("pointerdown", stop, { once: true });
    return () => {
      stop(); window.clearTimeout(timer);
      window.removeEventListener("keydown", stop); window.removeEventListener("pointerdown", stop);
    };
  }, [panel, open]);
}
