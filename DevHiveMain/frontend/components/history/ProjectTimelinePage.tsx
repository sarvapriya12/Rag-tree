"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { message } from "@/lib/format";
import { useProject } from "@/lib/project";
import { qs } from "@/lib/query";
import { ErrorState, Loading } from "@/components/common/Status";
import CctbTimeline from "@/components/history/CctbTimeline";
import PageFrame, { DrawerSection } from "@/components/shell/PageFrame";
import type { TimelineData } from "@/types";

/** Whole-project CCTB timeline aggregating engineering thoughts and business impact across every accessible repository. */
export default function ProjectTimelinePage() {
  const { project } = useProject();
  const router = useRouter();
  const [repoId, setRepoId] = useState("");
  const [author, setAuthor] = useState("");
  const [search, setSearch] = useState("");
  const [businessOnly, setBusinessOnly] = useState(false);
  const [order, setOrder] = useState<"desc" | "asc">("desc");
  const [data, setData] = useState<TimelineData | null>(null);
  const [error, setError] = useState("");
  const [reloadTick, setReloadTick] = useState(0);

  const load = useCallback(async () => {
    setError("");
    try {
      const result = await api<TimelineData>(
        `/projects/${project.id}/timeline${qs({
          repo_id: repoId || undefined,
          author: author || undefined,
          q: search.trim() || undefined,
          business_only: businessOnly ? "true" : undefined,
          order,
          limit: 100,
        })}`,
      );
      setData(result);
    } catch (problem) {
      setError(message(problem, "Could not load the project timeline"));
    }
  }, [project.id, repoId, author, search, businessOnly, order]);

  useEffect(() => {
    void load();
  }, [load, reloadTick]);

  const drawer = (
    <DrawerSection id="timeline-filters" title="Filter timeline">
      <div className="history-filters">
        <label>
          Repository
          <select value={repoId} onChange={e => setRepoId(e.target.value)}>
            <option value="">All repositories</option>
            {(data?.repositories ?? []).map(repo => (
              <option key={repo.id} value={repo.id}>{repo.full_name}</option>
            ))}
          </select>
        </label>
        <label>
          Author
          <select value={author} onChange={e => setAuthor(e.target.value)}>
            <option value="">All authors</option>
            {(data?.authors ?? []).map(person => (
              <option key={person} value={person}>{person}</option>
            ))}
          </select>
        </label>
        <label>
          Search thoughts or business impact
          <input type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="Filter keywords…" />
        </label>
        <label className="history-check">
          <input type="checkbox" checked={businessOnly} onChange={e => setBusinessOnly(e.target.checked)} />
          <span>Only changes with business Before/After</span>
        </label>
        <label>
          Sort order
          <select value={order} onChange={e => setOrder(e.target.value as "desc" | "asc")}>
            <option value="desc">Newest first</option>
            <option value="asc">Oldest first (chronological)</option>
          </select>
        </label>
      </div>
    </DrawerSection>
  );

  return (
    <PageFrame
      page="timeline"
      title={`Timeline · ${project.name}`}
      documentTitle={["Timeline", project.name]}
      drawer={drawer}
      drawerLabel="Timeline filters"
      defaultDrawerOpen
    >
      <div className="history">
        <p className="history-count">
          Chronological CCTB milestones across {project.name}: every node highlights why the logic was written (Thought) and how it changed the business (Before → After). Click <strong>Code &amp; Comments</strong> on any point to view the Before &amp; After edited file.
        </p>
        {error ? (
          <ErrorState message={error} onRetry={() => setReloadTick(t => t + 1)} />
        ) : !data ? (
          <Loading label="Loading project timeline…" />
        ) : (
          <CctbTimeline
            points={data.points}
            showRepo
            onUpdated={() => setReloadTick(t => t + 1)}
            onSelectCommit={(sha, targetRepoId) =>
              router.push(`/w/${project.id}/r/${targetRepoId}/history${qs({ commit: sha, view: "commits" })}`)
            }
          />
        )}
      </div>
    </PageFrame>
  );
}
