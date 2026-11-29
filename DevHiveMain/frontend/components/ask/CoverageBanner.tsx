import Link from "next/link";
import type { Coverage } from "@/types";

/** Shown above the question box when the index covers only part of the branch. A note, not an alert: it does not interrupt. */
export default function CoverageBanner({ coverage, branch }: { coverage: Coverage | null; branch: string }) {
  if (!coverage?.partial) return null;
  const { indexed_files: indexed, eligible_files: eligible } = coverage;
  return <div className="coverage-note" role="note">
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 3 2.5 20h19z" /><path d="M12 10v5M12 18h.01" /></svg>
    <p>{indexed !== null && eligible !== null
      ? `This index covers ${indexed.toLocaleString()} of ${eligible.toLocaleString()} files on ${branch}. Questions about other files may find nothing.`
      : `This index may not cover every file on ${branch}. Sync again to measure it.`}
      {" "}<Link href="/how-it-works#limits">Why</Link></p>
  </div>;
}
