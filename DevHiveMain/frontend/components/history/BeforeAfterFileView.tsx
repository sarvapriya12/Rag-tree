"use client";

import { useEffect, useState } from "react";
import { qs } from "@/lib/query";
import CodeView from "@/components/common/CodeView";
import { Loading } from "@/components/common/Status";
import type { CctbFields, FeedFile, FileCompareData } from "@/types";

type CompareState =
  | { state: "loading" }
  | { state: "ready"; data: FileCompareData }
  | { state: "error"; text: string };

/** Code & Comments panel + Before/After edited file viewer for a commit or CCTB timeline node. */
export default function BeforeAfterFileView({
  repoId,
  branch,
  sha,
  cctb,
  initialFiles = [],
}: {
  repoId: string;
  branch: string;
  sha: string;
  cctb?: Pick<CctbFields, "code" | "comment" | "change_summary" | "file_path"> | null;
  initialFiles?: FeedFile[];
}) {
  const [selectedPath, setSelectedPath] = useState<string>(cctb?.file_path ?? initialFiles[0]?.name ?? "");
  const [mode, setMode] = useState<"split" | "patch">("split");
  const [attempt, setAttempt] = useState(0);
  const [compare, setCompare] = useState<CompareState>({ state: "loading" });

  useEffect(() => {
    setSelectedPath(cctb?.file_path ?? initialFiles[0]?.name ?? "");
  }, [sha, branch, cctb?.file_path, initialFiles]);

  useEffect(() => {
    let active = true;
    setCompare({ state: "loading" });
    fetch(
      `/api/backend/repositories/${repoId}/history/${sha}/file-compare${qs({ branch, path: selectedPath || undefined })}`,
      { cache: "no-store" },
    )
      .then(async response => {
        if (!active) return;
        const body = await response.json().catch(() => null);
        if (!response.ok) {
          setCompare({
            state: "error",
            text: typeof body?.detail === "string" ? body.detail : `Could not load file comparison (${response.status}).`,
          });
          return;
        }
        setCompare({ state: "ready", data: body as FileCompareData });
      })
      .catch(() => {
        if (active) setCompare({ state: "error", text: "Could not reach the server to load the file comparison." });
      });
    return () => { active = false; };
  }, [repoId, branch, sha, selectedPath, attempt]);

  const codeNote = (cctb?.code || cctb?.change_summary || "").trim();
  const commentNote = (cctb?.comment || "").trim();
  const files = compare.state === "ready" && compare.data.files.length ? compare.data.files : initialFiles;
  const activePath = compare.state === "ready" ? (compare.data.path ?? selectedPath) : selectedPath;

  return (
    <div className="cctb-code-panel">
      {(codeNote || commentNote) && (
        <div className="cctb-cc-summary">
          {codeNote && (
            <div className="cctb-cc-box">
              <h5>Code notes</h5>
              <p>{codeNote}</p>
            </div>
          )}
          {commentNote && (
            <div className="cctb-cc-box">
              <h5>Comments in code</h5>
              <p>{commentNote}</p>
            </div>
          )}
        </div>
      )}

      <div className="cctb-compare-bar">
        {files.length > 0 && (
          <div className="cctb-file-tabs" role="tablist" aria-label="Edited files in this commit">
            {files.map(file => {
              const current = file.name === activePath;
              return (
                <button
                  key={file.name}
                  type="button"
                  role="tab"
                  aria-selected={current}
                  className={`cctb-file-tab ${current ? "active" : ""}`}
                  onClick={() => setSelectedPath(file.name)}
                >
                  <code>{file.name}</code>
                  <span className="history-file__delta"> +{file.additions} −{file.deletions}</span>
                </button>
              );
            })}
          </div>
        )}
        <div className="cctb-mode-tabs" role="group" aria-label="Comparison view">
          <button
            type="button"
            className={`cctb-mode-btn ${mode === "split" ? "active" : ""}`}
            onClick={() => setMode("split")}
          >
            Before &amp; After
          </button>
          <button
            type="button"
            className={`cctb-mode-btn ${mode === "patch" ? "active" : ""}`}
            onClick={() => setMode("patch")}
          >
            Patch diff
          </button>
        </div>
      </div>

      {compare.state === "loading" && <Loading label="Loading before and after file snapshots…" />}
      {compare.state === "error" && (
        <p className="error" role="alert">
          {compare.text}{" "}
          <button type="button" className="text-button" onClick={() => setAttempt(v => v + 1)}>
            Try again
          </button>
        </p>
      )}
      {compare.state === "ready" && (
        <>
          {compare.data.fallback_reason && (
            <p className="hint" role="status">
              Showing stored commit info ({compare.data.fallback_reason}).
            </p>
          )}
          {mode === "split" ? (
            <div className="cctb-split-grid">
              <div className="cctb-split-pane">
                <div className="cctb-split-head">
                  <strong>Before</strong>
                  <code>{compare.data.parent_sha ? compare.data.parent_sha.slice(0, 9) : "none"}</code>
                </div>
                {compare.data.before_content !== null && compare.data.before_content !== "" ? (
                  <CodeView code={compare.data.before_content} path={activePath || "before.txt"} compact />
                ) : (
                  <p className="hint cctb-empty-pane">
                    {compare.data.before_note ?? "Before snapshot is not available."}
                  </p>
                )}
              </div>
              <div className="cctb-split-pane">
                <div className="cctb-split-head">
                  <strong>After</strong>
                  <code>{compare.data.sha.slice(0, 9)}</code>
                </div>
                {compare.data.after_content !== null && compare.data.after_content !== "" ? (
                  <CodeView code={compare.data.after_content} path={activePath || "after.txt"} compact />
                ) : (
                  <p className="hint cctb-empty-pane">
                    {compare.data.after_note ?? "After snapshot is not available."}
                  </p>
                )}
              </div>
            </div>
          ) : compare.data.patch ? (
            <CodeView code={compare.data.patch} path={activePath || "changes.diff"} startLine={null} compact />
          ) : (
            <p className="hint">No patch diff stored for this file.</p>
          )}
        </>
      )}
    </div>
  );
}
