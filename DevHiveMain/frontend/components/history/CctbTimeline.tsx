"use client";

import { FormEvent, useState } from "react";
import { api } from "@/lib/api";
import { ago, count } from "@/lib/format";
import { useNotify } from "@/lib/notify";
import { asDate } from "@/lib/query";
import BeforeAfterFileView from "@/components/history/BeforeAfterFileView";
import type { CctbRevision, TimelinePoint } from "@/types";

function RevisionHistoryDrawer({ repoId, recordId }: { repoId: string; recordId: string }) {
  const [revisions, setRevisions] = useState<CctbRevision[] | null>(null);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);

  if (!loaded && !error) {
    setLoaded(true);
    api<{ revisions: CctbRevision[] }>(`/repositories/${repoId}/cctb/${recordId}/revisions`)
      .then(data => setRevisions(data.revisions ?? []))
      .catch(() => setError("Could not load revision history."));
  }

  if (error) return <p className="hint">{error}</p>;
  if (!revisions) return <p className="muted">Loading revisions…</p>;
  if (!revisions.length) return <p className="hint">No revision entries recorded.</p>;

  return (
    <div className="stack" aria-label="CCTB revision trail">
      {revisions.map(rev => (
        <div key={rev.id} className="cctb-business-box before">
          <span>
            v{rev.version} · {rev.source === "desktop_widget" ? "Original (Desktop Widget)" : rev.source === "web_edit" ? "Edited in Web UI" : rev.source}
            {" · "}by {rev.edited_by} ({ago(rev.created_at) ?? "just now"})
          </span>
          <p><strong>Thought:</strong> {rev.thought}</p>
          {(rev.business_before || rev.business_after) && (
            <p className="hint">Business: {rev.business_before || "—"} → {rev.business_after || "—"}</p>
          )}
        </div>
      ))}
    </div>
  );
}

function EditCctbInline({
  point,
  onSaved,
  onCancel,
}: {
  point: TimelinePoint;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const notify = useNotify();
  const [thought, setThought] = useState(point.cctb.thought);
  const [businessBefore, setBusinessBefore] = useState(point.cctb.business_before);
  const [businessAfter, setBusinessAfter] = useState(point.cctb.business_after);
  const [code, setCode] = useState(point.cctb.code || point.cctb.change_summary);
  const [comment, setComment] = useState(point.cctb.comment);
  const [filePath, setFilePath] = useState(point.cctb.file_path ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (thought.trim().length < 2 || busy) return;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`/api/backend/repositories/${point.repository_id}/cctb/${point.cctb.id}`, {
        method: "PUT",
        cache: "no-store",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          thought: thought.trim(),
          code: code.trim(),
          comment: comment.trim(),
          change_summary: point.cctb.change_summary,
          business_before: businessBefore.trim(),
          business_after: businessAfter.trim(),
          file_path: filePath.trim() || null,
          source: "web_edit",
        }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        setError(typeof body?.detail === "string" ? body.detail : `Could not update CCTB (${response.status}).`);
        return;
      }
      notify.ok("CCTB entry updated.");
      onSaved();
    } catch {
      setError("Could not update CCTB. Check your connection and try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="cctb-edit-form" onSubmit={submit}>
      <label>
        Thought (why this logic)
        <textarea value={thought} onChange={e => setThought(e.target.value)} rows={3} maxLength={5000} required />
      </label>
      <div className="cctb-business-inputs">
        <label>
          Business before implementation
          <textarea value={businessBefore} onChange={e => setBusinessBefore(e.target.value)} rows={2} maxLength={3000}
            placeholder="Optional: baseline behavior or company pain point before change" />
        </label>
        <label>
          Business after implementation
          <textarea value={businessAfter} onChange={e => setBusinessAfter(e.target.value)} rows={2} maxLength={3000}
            placeholder="Optional: business goal reached or metric/outcome after shipping" />
        </label>
      </div>
      {point.files.length > 0 && (
        <label>
          Primary edited file
          <select value={filePath} onChange={e => setFilePath(e.target.value)}>
            <option value="">First changed file ({point.files[0].name})</option>
            {point.files.map(f => <option key={f.name} value={f.name}>{f.name}</option>)}
          </select>
        </label>
      )}
      <label>
        Code notes
        <textarea value={code} onChange={e => setCode(e.target.value)} rows={2} maxLength={8000}
          placeholder="Optional: key code change summary or snippet" />
      </label>
      <label>
        Comments in code
        <textarea value={comment} onChange={e => setComment(e.target.value)} rows={2} maxLength={5000}
          placeholder="Optional: inline code comments or invariants" />
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="cctb-edit-actions">
        <button type="submit" className="button button-primary" disabled={busy || thought.trim().length < 2}>
          {busy ? "Saving…" : "Save changes"}
        </button>
        <button type="button" className="button button-secondary" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

/** Visual chronological CCTB timeline highlighting Thought and Business Before/After, with clickable Code & Comments. */
export default function CctbTimeline({
  points,
  showRepo = false,
  onSelectCommit,
  onUpdated,
}: {
  points: TimelinePoint[];
  showRepo?: boolean;
  onSelectCommit?: (sha: string, repoId: string) => void;
  onUpdated?: () => void;
}) {
  const [openCodeId, setOpenCodeId] = useState<string | null>(null);
  const [openRevId, setOpenRevId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);

  if (!points.length) {
    return (
      <div className="empty-card">
        <p>No CCTB timeline points match yet. Add a CCTB note to any commit to plot your team&apos;s engineering reasoning and business impact over time.</p>
      </div>
    );
  }

  return (
    <ol className="cctb-timeline">
      {points.map(point => {
        const isCodeOpen = openCodeId === point.id;
        const isRevOpen = openRevId === point.id;
        const isEditing = editingId === point.id;
        const hasBusiness = Boolean(point.cctb.business_before.trim() || point.cctb.business_after.trim());
        const when = point.committed_at ?? point.cctb.created_at;
        const revCount = point.cctb.revision_count ?? 1;
        const changedFiles = point.cctb.files_changed ?? [];

        return (
          <li key={point.id} className="cctb-node">
            <span className="cctb-node__dot" aria-hidden="true" />
            <article className="cctb-card">
              <header className="cctb-card__head">
                <div className="cctb-card__meta">
                  <time dateTime={when ?? undefined} title={when ? asDate(when).toLocaleString() : undefined}>
                    {ago(when) ?? "date unknown"}
                  </time>
                  <code>{point.cctb.commit_range || point.short}</code>
                  {showRepo && <span className="cctb-pill">{point.repository_name}</span>}
                  <span className="cctb-pill">{point.branch}</span>
                  {point.cctb.source === "desktop_widget" && <span className="cctb-pill">Desktop Widget</span>}
                  {revCount > 1 && <span className="cctb-pill">v{revCount}</span>}
                  <span>by {point.cctb.author}</span>
                  <span>({count(changedFiles.length || point.files_total, "file", "files")})</span>
                </div>
                <h3>{point.title || `Commit ${point.short}`}</h3>
              </header>

              {isEditing ? (
                <EditCctbInline
                  point={point}
                  onSaved={() => { setEditingId(null); onUpdated?.(); }}
                  onCancel={() => setEditingId(null)}
                />
              ) : (
                <>
                  <section className="cctb-thought" aria-label="Engineering thought">
                    <h4>Thought (why this logic)</h4>
                    <p>{point.cctb.thought}</p>
                  </section>

                  <section className="cctb-business" aria-label="Business impact">
                    <h4>Business impact</h4>
                    {hasBusiness ? (
                      <div className="cctb-business-grid">
                        <div className="cctb-business-box before">
                          <span>Before implementation</span>
                          <p>{point.cctb.business_before || <em className="muted">Not recorded</em>}</p>
                        </div>
                        <div className="cctb-business-box after">
                          <span>After implementation</span>
                          <p>{point.cctb.business_after || <em className="muted">Not recorded</em>}</p>
                        </div>
                      </div>
                    ) : (
                      <p className="hint">No business goal change recorded for this commit.</p>
                    )}
                  </section>

                  <div className="cctb-card__actions">
                    <button
                      type="button"
                      className={`button ${isCodeOpen ? "button-primary" : "button-secondary"}`}
                      aria-expanded={isCodeOpen}
                      onClick={() => setOpenCodeId(isCodeOpen ? null : point.id)}
                    >
                      {isCodeOpen ? "Hide Code & Comments" : "Code & Comments (Before / After File)"}
                    </button>
                    {onSelectCommit && (
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => onSelectCommit(point.sha, point.repository_id)}
                      >
                        Inspect commit
                      </button>
                    )}
                    {point.cctb.can_edit && (
                      <button type="button" className="text-button" onClick={() => setEditingId(point.id)}>
                        Edit CCTB
                      </button>
                    )}
                    <button
                      type="button"
                      className="text-button"
                      aria-expanded={isRevOpen}
                      onClick={() => setOpenRevId(isRevOpen ? null : point.id)}
                    >
                      {isRevOpen ? "Hide Revisions" : `Revisions (${revCount})`}
                    </button>
                    <a className="text-button" href={point.url} target="_blank" rel="noreferrer">
                      GitHub ↗<span className="sr-only"> (opens in a new tab)</span>
                    </a>
                  </div>

                  {changedFiles.length > 0 && (
                    <div className="composer-scope" style={{ marginTop: "0.5rem" }}>
                      <span className="composer-scope__label">Git tracked files:</span>
                      {changedFiles.slice(0, 6).map(f => (
                        <span key={f.path} className="scope-chip">{f.path} (+{f.additions} −{f.deletions})</span>
                      ))}
                    </div>
                  )}

                  {isRevOpen && (
                    <div style={{ marginTop: "0.75rem" }}>
                      <RevisionHistoryDrawer repoId={point.repository_id} recordId={point.cctb.id} />
                    </div>
                  )}

                  {isCodeOpen && (
                    <BeforeAfterFileView
                      repoId={point.repository_id}
                      branch={point.branch}
                      sha={point.sha}
                      cctb={point.cctb}
                      initialFiles={point.files}
                    />
                  )}
                </>
              )}
            </article>
          </li>
        );
      })}
    </ol>
  );
}
