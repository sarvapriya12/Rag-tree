"use client";

import { useEffect, type ReactNode } from "react";
import Flow from "@/components/how/Flow";
import RepoMap from "@/components/how/RepoMap";
import { ACCESS, ACCESS_INTRO, ASK, ASK_INTRO, DATA, LEDE, LIMITS, MAP_INTRO, MODEL, SECTIONS, SYNC, SYNC_INTRO, YOU } from "@/components/how/content";
import PageFrame, { DrawerSection } from "@/components/shell/PageFrame";
import { DRAWER_DOCK_QUERY, useDrawerToggle } from "@/lib/drawer";

const IDS: readonly string[] = SECTIONS.map(section => section.id);

/** Moves focus to a section's heading and scrolls it into view. */
function goTo(id: string) {
  const heading = document.getElementById(id);
  if (!heading) return;
  heading.focus();
  heading.scrollIntoView({ block: "start" });
}

/** Jump links to each section. Each one moves focus to that section's heading, so a keyboard or screen-reader user
 *  lands where the page scrolls. Below 1100px the drawer is a sheet over the page: it closes first. */
function Contents() {
  const { toggle } = useDrawerToggle();
  function jump(id: string) {
    const sheet = !window.matchMedia(DRAWER_DOCK_QUERY).matches;
    if (sheet) toggle();
    // Closing the sheet gives focus back to the drawer button, so the heading takes it a moment later.
    window.setTimeout(() => goTo(id), sheet ? 50 : 0);
  }
  return <nav aria-label="Sections of this page">
    <ul className="how-contents">{SECTIONS.map(section => <li key={section.id}>
      <a href={`#${section.id}`} onClick={event => { event.preventDefault(); jump(section.id); }}>{section.title}</a></li>)}</ul>
  </nav>;
}

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return <section className="how__section">
    <h2 id={id} tabIndex={-1}>{title}</h2>
    {children}
  </section>;
}

/** How it works: how DevHive reads, indexes, answers and guards, as text, three flows and a map of the code.
 *  Static: the page makes no request. */
export default function HowPage() {
  // A link such as /how-it-works#limits lands on that section's heading. The shell moves focus to the h1 after a
  // client navigation, so this waits a moment and takes it back.
  useEffect(() => {
    const id = window.location.hash.slice(1);
    if (!IDS.includes(id)) return;
    const timer = window.setTimeout(() => goTo(id), 150);
    return () => window.clearTimeout(timer);
  }, []);

  const drawer = <DrawerSection id="contents" title="Contents"><Contents /></DrawerSection>;
  return <PageFrame page="how" title="How it works" documentTitle={["How it works"]} drawer={drawer} drawerLabel="Contents" defaultDrawerOpen>
    <div className="how">
      <p className="how__lede">{LEDE}</p>

      <Section id="model" title="DevHive in five lines">
        <ol className="how__model">
          {MODEL.map(line => <li key={line.name}><strong>{line.name}</strong> {line.text}</li>)}
        </ol>
      </Section>

      <Section id="sync" title="How a sync works">
        <p className="how__text">{SYNC_INTRO}</p>
        <Flow id="sync-flow" title="A sync, step by step" steps={SYNC} />
      </Section>

      <Section id="ask" title="How a question is answered">
        <p className="how__text">{ASK_INTRO}</p>
        <Flow id="ask-flow" title="A question, step by step" steps={ASK} />
      </Section>

      <Section id="access" title="Who can see what">
        <p className="how__text">{ACCESS_INTRO}</p>
        <Flow id="access-flow" title="An access check, step by step" steps={ACCESS} />
      </Section>

      <Section id="map" title="The code">
        <p className="how__text">{MAP_INTRO}</p>
        <RepoMap />
      </Section>

      <Section id="data" title="What leaves this machine">
        {DATA.map(text => <p key={text} className="how__text">{text}</p>)}
      </Section>

      <Section id="limits" title="Limits">
        {LIMITS.map(text => <p key={text} className="how__text">{text}</p>)}
      </Section>

      <Section id="you" title="What DevHive keeps about you">
        <ul className="how__list">{YOU.map(text => <li key={text}>{text}</li>)}</ul>
      </Section>
    </div>
  </PageFrame>;
}
