"use client";

import { DRAWER_DOCK_QUERY, useDrawerToggle } from "@/lib/drawer";
import type { GuideSection } from "@/components/guide/types";

/** Jump links to the sections of the guide. Each one moves focus to that section's heading, so a keyboard or
 *  screen-reader user lands where the page scrolls. Below 1100px the drawer is a sheet over the page: it closes first. */
export default function GuideContents({ sections }: { sections: GuideSection[] }) {
  const { toggle } = useDrawerToggle();
  if (!sections.length) return <p className="muted">The sections appear once the branch has a guide.</p>;

  function jump(id: string) {
    const sheet = !window.matchMedia(DRAWER_DOCK_QUERY).matches;
    if (sheet) toggle();
    // Closing the sheet gives focus back to the drawer button, so the heading takes it a moment later.
    window.setTimeout(() => {
      const heading = document.getElementById(id);
      if (!heading) return;
      heading.focus();
      heading.scrollIntoView({ block: "start" });
    }, sheet ? 50 : 0);
  }

  return <nav aria-label="Contents of this guide">
    <ul className="guide-contents">{sections.map(section => <li key={section.id}>
      <a href={`#${section.id}`} onClick={event => { event.preventDefault(); jump(section.id); }}>{section.label}</a></li>)}</ul>
  </nav>;
}
