import { asDate } from "@/lib/query";
import { coverageLine, type GuideWithCoverage } from "@/components/guide/types";
import { scopeText } from "@/lib/explain";
import type { ExplainRun, FeedAuthor } from "@/types";

/** The hand-over document: what the repository is, what to read first, what each folder is for, and who to ask.
 *  Built from the same index the answers use, so it is always about the code as last synced.
 *  `people` are the authors of the branch's stored commits; null means they could not be read. */
export function handoverMarkdown(repoName: string, branch: string, guide: GuideWithCoverage, people: FeedAuthor[] | null): string {
  const lines = [`# ${repoName}: hand-over document`, "",
    `Branch \`${branch}\`${guide.head_sha ? `, commit \`${guide.head_sha.slice(0, 9)}\`` : ""}. Generated ${new Date().toLocaleDateString()} by DevHive` +
      `${guide.source === "ai" ? " (summaries written by an AI model, checked against the code index)" : " (summaries taken from the code itself)"}.`, ""];
  const partial = coverageLine(guide.coverage, branch);
  if (partial) lines.push(`${partial} Files that were not read are not described here.`, "");
  lines.push("## What this is", "", guide.overview || "No overview is available yet.", "", "## Read these first", "");
  guide.reading_order.forEach((item, index) => lines.push(`${index + 1}. [\`${item.path}\`](${item.github_url})${item.reason ? `: ${item.reason}` : ""}`));
  lines.push("", "## What each folder is for", "");
  if (guide.folders.length) for (const row of guide.folders) lines.push(`- **${row.folder}**: ${row.summary}`);
  else lines.push("No folder summaries yet.");
  lines.push("", "## Who knows this code", "");
  if (people === null) lines.push("The commit history could not be read.");
  else if (people.length) for (const person of people.slice(0, 10)) lines.push(`- ${person.person}: ${person.commits} commit${person.commits === 1 ? "" : "s"}${person.last_at ? `, last active ${asDate(person.last_at).toLocaleDateString()}` : ""}`);
  else lines.push("Commit history has not been imported yet.");
  lines.push("", "## Keep asking", "", "Open this repository in DevHive and ask in plain English. Every answer cites the file and lines it came from.", "");
  return lines.join("\n");
}

export function handoverFileName(repoName: string, branch: string): string {
  return `${repoName.replace("/", "-")}-${branch.replace(/[^\w.-]+/g, "-")}-handover.md`;
}

/** A finished walkthrough as a document: the explanation, a note on every file by folder, and what was not covered
 *  (listed again from the files only when the explanation does not already end with it). */
export function walkthroughMarkdown(repoName: string, branch: string, run: ExplainRun): string {
  const read = run.progress.files_done + run.progress.files_reused;
  const lines = [`# ${repoName}: walkthrough of ${scopeText(run.scope)}`, "",
    `Branch \`${branch}\`, commit \`${run.head_sha.slice(0, 9)}\`. Generated ${new Date().toLocaleDateString()} by DevHive from ${read} of ${run.progress.files_total} files.` +
      `${run.answer_status === "partial" ? " Some files could not be read; they are listed under Not covered." : ""}`, "",
    (run.answer ?? "").trim() || "No explanation was written.", "", "## File by file", ""];
  const groups = new Map<string, typeof run.files>();
  for (const file of run.files) groups.set(file.group || "(root)", [...(groups.get(file.group || "(root)") ?? []), file]);
  for (const [group, files] of groups) {
    lines.push(`### ${group}`, "");
    for (const file of files) lines.push(`#### \`${file.path}\` [${file.label}]`, "", file.text?.trim() || (file.status === "skipped" ? "Left out on purpose." : "No note was written for this file."), "");
  }
  if (!/\*\*Not covered\*\*/.test(run.answer ?? "")) {
    const missing = run.files.filter(file => file.status === "failed" || file.status === "skipped" || file.status === "pending");
    if (missing.length) lines.push("## Not covered", "", ...missing.map(file => `- \`${file.path}\`: ${file.status === "skipped" ? "left out on purpose" : file.status === "failed" ? "not explained" : "not read"}`), "");
  }
  return lines.join("\n");
}

export function walkthroughFileName(repoName: string, branch: string): string {
  return `${repoName.replace("/", "-")}-${branch.replace(/[^\w.-]+/g, "-")}-walkthrough.md`;
}
