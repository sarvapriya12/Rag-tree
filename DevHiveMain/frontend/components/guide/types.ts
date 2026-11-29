import type { Coverage, GuideData } from "@/types";

/** What `GET /repositories/{id}/guide` returns: the guide plus how much of the branch the index covers. */
export type GuideWithCoverage = GuideData & { coverage?: Coverage };

/** The sections the page can show, in order. Contents links to the ones that exist. */
export type GuideSection = { id: string; label: string };

export function guideSections(guide: GuideWithCoverage | null, walkthrough = false): GuideSection[] {
  if (!guide?.available) return [];
  const sections: GuideSection[] = [{ id: "guide-what", label: "What this is" }];
  if (guide.reading_order.length) sections.push({ id: "guide-start", label: "Start here" });
  sections.push({ id: "guide-explain", label: "Explain this code" });
  if (walkthrough) sections.push({ id: "guide-walkthrough", label: "The walkthrough" });
  if (guide.folders.length) sections.push({ id: "guide-folders", label: "What each folder is for" });
  return sections;
}

/** "Built from 400 of 1,212 files on main." or, when the counts are not known, "Built from part of the files on main."
 *  Null when the index covers the whole branch. */
export function coverageLine(coverage: Coverage | undefined, branch: string): string | null {
  if (!coverage?.partial) return null;
  return coverage.known && coverage.indexed_files !== null && coverage.eligible_files !== null
    ? `Built from ${coverage.indexed_files.toLocaleString()} of ${coverage.eligible_files.toLocaleString()} files on ${branch}.`
    : `Built from part of the files on ${branch}.`;
}
