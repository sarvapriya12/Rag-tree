"use client";

import { usePathname, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { DRAWER_DOCK_QUERY, useDrawerToggle } from "@/lib/drawer";
import { message } from "@/lib/format";
import { useProject } from "@/lib/project";
import { useRepository } from "@/lib/repository";
import { qs } from "@/lib/query";
import { ErrorState, Loading } from "@/components/common/Status";
import DesktopCaptureStatus from "@/components/history/DesktopCaptureStatus";
import CctbTimeline from "@/components/history/CctbTimeline";
import CommitDetail from "@/components/history/CommitDetail";
import CommitFeed from "@/components/history/CommitFeed";
import HistoryFilters, { type FilterChange } from "@/components/history/HistoryFilters";
import NotesList from "@/components/history/NotesList";
import PullRequestList from "@/components/history/PullRequestList";
import PageFrame, { DrawerSection } from "@/components/shell/PageFrame";
import type { FeedData, NotesData, PullRequest, TimelineData } from "@/types";

const PAGE = 50;       // commits per request
const MOST = 100;      // the most one request may ask for

/** Loads `load` when `deps` change. Unlike `useLoad`, `reload` keeps what is on screen until the new answer
 *  arrives, so a form beside the data does not flicker or lose what was typed. */
function useRecord<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(load);
  latest.current = load;
  const quiet = useRef(false);
  useEffect(() => {
    let active = true;
    if (!quiet.current) { setData(null); setError(""); }
    quiet.current = false;
    latest.current().then(found => { if (active) { setData(found); setError(""); } })
      .catch(problem => { if (active) setError(message(problem, "Something went wrong")); });
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `deps` is the caller's list of what the load depends on
  }, [...deps, attempt]);
  const reload = useCallback(() => { quiet.current = true; setAttempt(value => value + 1); }, []);
  const retry = useCallback(() => setAttempt(value => value + 1), []);
  return { data, error, reload, retry };
}

/** Folders and files of the indexed branch, folders first, for the path box's suggestions. */
function pathSuggestions(files: { path: string }[] | undefined): string[] {
  if (!files) return [];
  const folders = new Set<string>();
  for (const { path } of files) {
    const parts = path.split("/");
    for (let i = 1; i < parts.length; i++) folders.add(parts.slice(0, i).join("/") + "/");
  }
  return [...[...folders].sort(), ...files.map(file => file.path).sort()].slice(0, 600);
}

/** History: how and why the code changed. One feed of the commits DevHive imported, filters and the selected commit
 *  in the address (`?author=`, `?path=`, `?notes=1`, `?commit=`), the notes people left, and open pull requests
 *  (read only). DevHive reads GitHub here; it never writes to it. */
export default function HistoryPage() {
  const { project } = useProject();
  const { repo, branch, access, scopeTree, freshness, syncing, sync, version } = useRepository();
  const pathname = usePathname();
  const params = useSearchParams();
  const drawer = useDrawerToggle();
  const author = params.get("author") ?? "";
  const path = params.get("path") ?? "";
  const notesOnly = params.get("notes") === "1";
  const commit = params.get("commit") ?? "";
  const view = params.get("view") === "timeline" ? "timeline" : "commits";
  const filtered = Boolean(author || path || notesOnly);

  /** Pushes the address with these changes (a null removes the key), so Back and links work. The page reads its
   *  state from the address and fetches from the backend itself, so the browser's own history is enough: Next
   *  follows it, and no round trip to the server is made for a filter. */
  const go = useCallback((changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString());
    for (const [key, value] of Object.entries(changes)) { if (value) next.set(key, value); else next.delete(key); }
    const query = next.toString();
    window.history.pushState(null, "", query ? `${pathname}?${query}` : pathname);
  }, [params, pathname]);
  const filter = (change: FilterChange) => go({ ...change, commit: null });
  const clear = () => go({ author: null, path: null, notes: null, commit: null });

  // ---- the feed: first page, then "Load more" appends. `token` drops answers that arrive after the filters changed.
  const [feed, setFeed] = useState<FeedData | null>(null);
  const [feedError, setFeedError] = useState("");
  const [more, setMore] = useState({ busy: false, error: "" });
  const token = useRef(0);
  const feedNow = useRef<FeedData | null>(null);
  feedNow.current = feed;
  const read = useCallback((limit: number, offset: number) => api<FeedData>(`/repositories/${repo.id}/feed${qs({
    branch, author, path, notes_only: notesOnly ? "true" : undefined, limit, offset })}`), [repo.id, branch, author, path, notesOnly]);

  const loadFirst = useCallback(async (limit: number, quiet: boolean) => {
    const mine = ++token.current;
    if (!quiet) { setFeed(null); setFeedError(""); setMore({ busy: false, error: "" }); }
    try {
      const data = await read(limit, 0);
      if (mine === token.current) { setFeed(data); setFeedError(""); }
    } catch (problem) {
      if (mine === token.current && !quiet) setFeedError(message(problem, "Could not load the history"));
    }
  }, [read]);
  const drop = useCallback(() => { token.current++; }, []);   // answers still on their way are ignored
  useEffect(() => { void loadFirst(PAGE, false); return drop; }, [loadFirst, drop, version]);
  /** After a note is saved: read again, as far as the person has scrolled, without clearing the list. */
  const refresh = useCallback(() => {
    void loadFirst(Math.min(MOST, Math.max(PAGE, feedNow.current?.commits.length ?? PAGE)), true);
  }, [loadFirst]);

  async function loadMore() {
    const current = feedNow.current;
    if (!current) return;
    const mine = token.current;
    setMore({ busy: true, error: "" });
    try {
      const data = await read(PAGE, current.commits.length);
      if (mine === token.current) setFeed(previous => previous && { ...data, offset: 0, commits: [...previous.commits, ...data.commits] });
      setMore({ busy: false, error: "" });
    } catch (problem) { setMore({ busy: false, error: message(problem, "Could not load more commits") }); }
  }

  // ---- notes and pull requests
  const notes = useRecord<NotesData>(() => api<NotesData>(`/repositories/${repo.id}/notes${qs({ branch })}`), [repo.id, branch, version]);
  const timeline = useRecord<TimelineData>(() => api<TimelineData>(`/repositories/${repo.id}/timeline${qs({
    branch, author: author || undefined, limit: 100 })}`), [repo.id, branch, author, version]);
  const pulls = useRecord<PullRequest[]>(() => api<PullRequest[]>(`/repositories/${repo.id}/pulls`), [repo.id, version]);
  const saved = () => { notes.reload(); timeline.reload(); refresh(); };

  // ---- the selected commit
  const picked = feed?.commits.find(item => item.sha === commit) ?? null;







  const closeCommit = () => {
    const sha = commit;
    go({ commit: null });
    // The row stays on the page, so keyboard focus goes back to the button that opened the detail.
    window.setTimeout(() => document.querySelector<HTMLElement>(`[data-sha="${sha}"] .history-row`)?.focus(), 0);
  };
  const focusDetail = useRef(false);
  const selectFromDrawer = (sha: string) => {
    focusDetail.current = true;
    // Below 1100px the drawer is a sheet over the page: close it so the commit can be seen.
    if (!window.matchMedia(DRAWER_DOCK_QUERY).matches && drawer.open) drawer.toggle();
    go({ commit: sha });
  };
  useEffect(() => {
    if (!commit || !focusDetail.current || !feed) return;
    const timer = window.setTimeout(() => {
      const heading = document.getElementById("history-detail-title");
      if (!heading) return;
      focusDetail.current = false;
      heading.focus();
      heading.scrollIntoView({ block: "start" });
    }, 80);
    return () => window.clearTimeout(timer);
  }, [commit, feed]);

  const noteFor = (sha: string) => {
    const found = notes.data?.notes.find(item => item.sha === sha);
    return found ? { id: found.id, body: found.body, author: found.author, created_at: found.created_at } : null;
  };
  const selectedCctb = timeline.data?.points.find(item => item.sha === commit)?.cctb ?? null;
  const detail = commit ? <CommitDetail key={`${branch}:${commit}`} repoId={repo.id} branch={branch} sha={commit}
    commit={picked} note={picked ? picked.note : noteFor(commit)} cctb={selectedCctb} onClose={closeCommit} /> : null;


  const canSync = Boolean(access.sync_repository);
  const syncButton = canSync && <button type="button" className="button button-primary" disabled={syncing} onClick={() => void sync()}>
    {syncing ? "Syncing…" : `Sync ${branch}`}</button>;
  const empty = feed !== null && !filtered && feed.total === 0;

  const suggestions = useMemo(() => pathSuggestions(scopeTree?.files), [scopeTree]);
  const drawerContent = <>
    <DrawerSection id="filters" title="Filters">
      <HistoryFilters authors={feed?.authors ?? []} author={author} path={path} notesOnly={notesOnly}
        suggestions={suggestions} onChange={filter} onClear={clear} />
    </DrawerSection>
    <DrawerSection id="notes" title="Notes">
      {notes.error ? <div><p className="error" role="alert">{notes.error}</p>
          <button type="button" className="text-button" onClick={notes.retry}>Try again</button></div>
        : !notes.data ? <Loading label="Loading notes…" />
        : <NotesList notes={notes.data.notes} projectId={project.id} repoId={repo.id} branch={branch} onSelectCommit={selectFromDrawer} />}
    </DrawerSection>
    <DrawerSection id="desktop-capture" title="Desktop CCTB Capture">
      <DesktopCaptureStatus repoId={repo.id} branch={branch} />

    </DrawerSection>
  </>;

  return <PageFrame page="history" title={`History of ${branch}`} documentTitle={["History", repo.full_name]}
    drawer={drawerContent} drawerLabel="History tools" defaultDrawerOpen>
    <div className="history">
      {pulls.data && pulls.data.length > 0 && <PullRequestList pulls={pulls.data} />}
      {pulls.error && <p className="hint">Pull requests could not be loaded from GitHub.</p>}

      <section className="history-section" aria-labelledby="history-commits">
        <div className="history-section__head">
          <h2 id="history-commits">{view === "timeline" ? "CCTB Timeline" : "Commits"}</h2>
          <div className="history-view-tabs" role="tablist" aria-label="History view">
            <button type="button" role="tab" aria-selected={view === "commits"}
              className={`history-view-tab ${view === "commits" ? "active" : ""}`}
              onClick={() => go({ view: null })}>Commits</button>
            <button type="button" role="tab" aria-selected={view === "timeline"}
              className={`history-view-tab ${view === "timeline" ? "active" : ""}`}
              onClick={() => go({ view: "timeline", commit: null })}>
              CCTB Timeline{timeline.data ? ` (${timeline.data.total})` : ""}
            </button>
          </div>
        </div>
        {view === "timeline" ? (
          timeline.error ? <ErrorState message={timeline.error} onRetry={timeline.retry} />
            : !timeline.data ? <Loading label="Loading CCTB timeline…" />
            : <CctbTimeline points={timeline.data.points} onUpdated={saved}
                onSelectCommit={sha => go({ view: null, commit: sha })} />
        ) : (
          <>
        {freshness?.behind === true && !empty && <p className="history-stale" role="status">
          GitHub has newer commits than the ones imported here. {canSync ? "Sync to read them." : "Someone who can sync this branch can bring them in."}
          {canSync && <> <button type="button" className="text-button" disabled={syncing} onClick={() => void sync()}>{syncing ? "Syncing…" : `Sync ${branch}`}</button></>}</p>}
        {feedError ? <ErrorState message={feedError} onRetry={() => void loadFirst(PAGE, false)} />
          : !feed ? <Loading label="Loading history…" />
          : empty ? <div className="empty-card">
              <p>No commits are imported for this branch yet. {canSync ? "Sync it to read the history." : "Ask someone who can sync it."}</p>
              {syncButton && <div className="empty-card__action">{syncButton}</div>}</div>
          : <>
              {commit && !picked && <div className="history-outside">{detail}<p className="hint">This commit is not in the list below{filtered ? " with these filters" : " yet"}.</p></div>}
              <CommitFeed feed={feed} branch={branch} author={author} path={path} notesOnly={notesOnly}
                selected={picked ? commit : ""} detail={detail} moreBusy={more.busy} moreError={more.error}
                onSelect={sha => go({ commit: sha === commit ? null : sha })} onMore={() => void loadMore()} onClear={clear} />
            </>}

          </>
        )}

      </section>
    </div>
  </PageFrame>;
}
