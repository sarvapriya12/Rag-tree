"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { qs } from "@/lib/query";
import type { CctbStatus } from "@/types";

/** Read-only cadence monitor in the web History drawer: new CCTB records are captured in the Desktop Widget,
 *  while existing records can be analyzed and edited on the CCTB Timeline. */
export default function DesktopCaptureStatus({ repoId, branch }: { repoId: string; branch: string }) {
  const [status, setStatus] = useState<CctbStatus | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setError("");
    api<CctbStatus>(`/repositories/${repoId}/cctb/status${qs({ branch })}`)
      .then(data => { if (active) setStatus(data); })
      .catch(() => { if (active) setError("Could not read push cadence status right now."); });
    return () => { active = false; };
  }, [repoId, branch]);

  return (
    <div className="stack">
      <p className="muted">
        New CCTB records are captured by developers directly in the floating <strong>DevHive Desktop Widget</strong> (<code>python -m desktop</code>). Use <strong>Edit CCTB</strong> on the Timeline to refine or enrich existing entries.
      </p>
      {error && <p className="hint">{error}</p>}
      {status && (
        <div className="cctb-business-box before">
          <span>Push cadence on <code>{status.branch}</code></span>
          <p>
            Developer pushes: <strong>{status.dev_pushes}/{status.dev_push_threshold}</strong>
            {" · "}Branch pushes: <strong>{status.repo_pushes}/{status.repo_push_threshold}</strong>
            {status.pending_files.length > 0 && ` · ${status.pending_files.length} changed file${status.pending_files.length === 1 ? "" : "s"} queued`}
          </p>
        </div>
      )}
    </div>
  );
}
