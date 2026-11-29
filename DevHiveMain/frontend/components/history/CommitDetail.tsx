"use client";

import { useEffect, useState } from "react";
import { ago, count } from "@/lib/format";
import { qs } from "@/lib/query";
import BeforeAfterFileView from "@/components/history/BeforeAfterFileView";
import CodeView from "@/components/common/CodeView";
import { Loading } from "@/components/common/Status";
import type { CctbFields, FeedCommit, FeedFile } from "@/types";

type LiveFile = FeedFile & { patch: string };
type Live =
  | { state: "loading" }
  | { state: "ready"; message: string; files: LiveFile[] }
  | { state: "down" }                                  // GitHub could not be reached (502, 503 or no answer)
  | { state: "error"; text: string };                  // anything else, with the server's words

const PATCH_CUT = 4000;  // the backend cuts each patch here

/** One changed file's patch. The code view is built only when the file is opened, so a commit with many files stays light. */
function Patch({ file }: { file: LiveFile }) {
  const [open, setOpen] = useState(false);
  return <details className="history-patch" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary><span className="history-file__status">{file.status}</span> <code>{file.name}</code>
      <span className="history-file__delta"> +{file.additions} −{file.deletions}</span></summary>
    {open && (file.patch
      ? <>
          <CodeView code={file.patch} path={file.name} startLine={null} compact />
          {file.patch.length >= PATCH_CUT && <p className="hint">Long changes are cut at {PATCH_CUT.toLocaleString()} characters. Open the commit on GitHub for the rest.</p>}
        </>
      : <p className="hint">No changes are shown for this file (it may be binary, too large, or only renamed).</p>)}
  </details>;
}

/** What a commit changed: the full message, the note, the files from the last sync, and (live from GitHub) the
 *  changes themselves. When GitHub cannot be reached the stored file list stays. */
export default function CommitDetail({ repoId, branch, sha, commit, note, cctb, onClose }: {
  repoId: string; branch: string; sha: string; commit: FeedCommit | null; note: FeedCommit["note"];
  cctb?: CctbFields | null; onClose: () => void;
}) {
  const [live, setLive] = useState<Live>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [showCompare, setShowCompare] = useState(false);

  useEffect(() => {
    let active = true;
    setLive({ state: "loading" });
    fetch(`/api/backend/repositories/${repoId}/history/${sha}${qs({ branch })}`, { cache: "no-store" })
      .then(async response => {
        if (!active) return;
        if (response.ok) { const body = await response.json(); if (active) setLive({ state: "ready", message: body.message ?? "", files: body.files ?? [] }); return; }
        if (response.status === 502 || response.status === 503) { setLive({ state: "down" }); return; }
        const body = await response.json().catch(() => null);
        if (active) setLive({ state: "error", text: typeof body?.detail === "string" ? body.detail : `The changes could not be read (${response.status}).` });
      })
      .catch(() => { if (active) setLive({ state: "down" }); });
    return () => { active = false; };
  }, [repoId, branch, sha, attempt]);

  // The stored commit is the usual source; a commit opened by address that is not in the list falls back to GitHub's text.
  const message = commit?.message ?? (live.state === "ready" ? live.message : "");
  const lines = message.split("\n");
  const title = commit?.title ?? lines[0] ?? "";
  const rest = lines.slice(1).join("\n").trim();
  const stored = commit?.files ?? [];

  return <section className="history-detail" aria-labelledby="history-detail-title">
    <div className="history-detail__head">
      <h3 id="history-detail-title" tabIndex={-1}>{title || `Commit ${sha.slice(0, 9)}`}</h3>
      <button type="button" className="button button-secondary" onClick={onClose}>Close<span className="sr-only"> commit details</span></button>
    </div>
    <p className="hint"><code>{sha.slice(0, 9)}</code>
      {commit?.url && <> · <a href={commit.url} target="_blank" rel="noreferrer">View on GitHub<span className="sr-only"> (opens in a new tab)</span></a></>}</p>
    {rest && <p className="history-detail__message">{rest}</p>}

    {cctb ? (
      <div className="history-detail__note">
        <h4>CCTB</h4>
        <p><strong>Thought:</strong> {cctb.thought}</p>
        {(cctb.business_before || cctb.business_after) && (
          <div className="cctb-business-grid">
            <div className="cctb-business-box before"><span>Business before</span><p>{cctb.business_before || "—"}</p></div>
            <div className="cctb-business-box after"><span>Business after</span><p>{cctb.business_after || "—"}</p></div>
          </div>
        )}
        <small>{cctb.author} · {ago(cctb.created_at) ?? "date unknown"}</small>
      </div>
    ) : note && (
      <div className="history-detail__note">
        <h4>Note</h4>
        <p>{note.body}</p>
        <small>{note.author} · {ago(note.created_at) ?? "date unknown"}</small>
      </div>
    )}

    <div className="cctb-card__actions">
      <button type="button" className="button button-secondary" onClick={() => setShowCompare(v => !v)}>
        {showCompare ? "Hide Before & After Edited File" : "Code & Comments (Before / After Edited File)"}
      </button>
    </div>
    {showCompare && <BeforeAfterFileView repoId={repoId} branch={branch} sha={sha} cctb={cctb} initialFiles={stored} />}

    {live.state === "ready" ? <div>
      <h4>Changes</h4>
      {live.files.length ? live.files.map(file => <Patch key={file.name} file={file} />) : <p className="hint">This commit changed no files.</p>}
    </div> : <>
      {stored.length > 0 && <div>
        <h4>Files{commit && commit.files_total > stored.length ? ` (${stored.length} of ${commit.files_total})` : ` (${stored.length})`}</h4>
        <ul className="history-files">{stored.map(file => <li key={file.name}>
          <span className="history-file__status">{file.status}</span> <code>{file.name}</code>
          <span className="history-file__delta"> +{file.additions} −{file.deletions}</span></li>)}</ul>
        {commit && commit.files_total > stored.length && <p className="hint">and {count(commit.files_total - stored.length, "more file", "more files")}</p>}
      </div>}
      {live.state === "loading" && <Loading label="Loading the changes from GitHub…" />}
      {live.state === "down" && <p className="muted" role="status">GitHub could not be reached, so the changes in this commit cannot be shown.{stored.length > 0 && " The list of files is from the last sync."}{" "}
        <button type="button" className="text-button" onClick={() => setAttempt(value => value + 1)}>Try again</button></p>}
      {live.state === "error" && <p className="error" role="alert">{live.text}{" "}
        <button type="button" className="text-button" onClick={() => setAttempt(value => value + 1)}>Try again</button></p>}
    </>}
  </section>;
}
