"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useLoad } from "@/lib/useLoad";
import { useProject } from "@/lib/project";
import { useRepository } from "@/lib/repository";
import { qs } from "@/lib/query";
import { explainRunKey, read, write } from "@/lib/storage";
import FilePane from "@/components/common/FilePane";
import { ErrorState, Loading } from "@/components/common/Status";
import ExplainLauncher from "@/components/explain/ExplainLauncher";
import RecentRuns from "@/components/explain/RecentRuns";
import { useExplainRun } from "@/components/explain/useExplainRun";
import GuideBody from "@/components/guide/GuideBody";
import GuideContents from "@/components/guide/GuideContents";
import GuideExport from "@/components/guide/GuideExport";
import GuideWalkthrough from "@/components/guide/GuideWalkthrough";
import { guideSections, type GuideWithCoverage } from "@/components/guide/types";
import PageFrame, { DrawerSection } from "@/components/shell/PageFrame";
import { useNotify } from "@/lib/notify";
import type { RunStart } from "@/types";

/** Guide: what this repository is, where to start reading, how to have it explained, what each folder is for. A file
 *  opens in place (`?file=` in the address, so Back closes it). A walkthrough is a run on the server: its id is in the
 *  address (`?run=`) and remembered for the branch, so coming back later shows it again. */
export default function GuidePage() {
  const { project } = useProject();
  const { repo, branch, access, status, freshness, syncing, sync, version } = useRepository();
  const notify = useNotify();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const opener = useRef<HTMLElement | null>(null);
  const file = params.get("file");
  const runId = params.get("run");
  const remembered = explainRunKey(repo.id, branch);
  const [scope, setScope] = useState<string[]>([]);
  const [listVersion, setListVersion] = useState(0);

  const { data: guide, error, loading, retry } = useLoad<GuideWithCoverage>(
    () => api<GuideWithCoverage>(`/repositories/${repo.id}/guide${qs({ branch })}`), [repo.id, branch, version]);
  const walk = useExplainRun(repo.id, runId);

  /** The address with some parameters set (or removed when null). */
  const href = useCallback((changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString());
    for (const [key, value] of Object.entries(changes)) { if (value === null) next.delete(key); else next.set(key, value); }
    const query = next.toString();
    return query ? `${pathname}?${query}` : pathname;
  }, [params, pathname]);
  // Remember what opened the file, so closing it puts keyboard focus back there.
  const openFile = useCallback((path: string, range?: { start: number; end: number } | null) => {
    if (!opener.current || file === null) opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    router.push(href({ file: path, lines: range ? `${range.start}-${range.end}` : null }), { scroll: false });
  }, [file, href, router]);
  const closeFile = useCallback(() => {
    router.push(href({ file: null, lines: null }), { scroll: false });
    opener.current?.focus();
    opener.current = null;
  }, [href, router]);

  const showRun = useCallback((id: string) => {
    write(remembered, id);
    router.replace(href({ run: id }), { scroll: false });
  }, [href, remembered, router]);
  const hideRun = useCallback(() => {
    write(remembered, null);
    router.replace(href({ run: null }), { scroll: false });
  }, [href, remembered, router]);
  // Coming back to a branch with a walkthrough: show the one last opened. A run of another branch is not shown here.
  const restored = useRef(false);
  useEffect(() => {
    if (restored.current || runId) return;
    restored.current = true;
    const saved = read(remembered);
    if (saved) router.replace(href({ run: saved }), { scroll: false });
  }, [href, remembered, router, runId]);
  const { run, gone } = walk;
  useEffect(() => { if (run && run.branch !== branch) hideRun(); }, [run, branch, hideRun]);
  useEffect(() => { if (gone) write(remembered, null); }, [gone, remembered]);
  const settled = run?.status;
  useEffect(() => { if (settled) setListVersion(value => value + 1); }, [settled]);

  function started({ run: made, outcome }: RunStart) {
    showRun(made.id);
    setListVersion(value => value + 1);
    notify.ok(outcome === "joined" ? "A walkthrough of this is already running. You are watching it."
      : outcome === "reused" ? "You already have this walkthrough. Showing it." : "Walkthrough started. It keeps going if you leave this page.");
    window.setTimeout(() => document.getElementById("guide-walkthrough")?.focus(), 400);
  }
  function explainFolder(folder: string) {
    setScope([folder]);
    const heading = document.getElementById("guide-explain");
    heading?.focus();
    heading?.scrollIntoView({ block: "start" });
  }

  const stale = status?.needs_reindex ? "This index was built by an older version of DevHive. Sync again to rebuild it."
    : freshness?.behind === true ? "New commits on GitHub are not in this guide yet." : null;
  const open = Boolean(file && branch);
  const shown = run && run.branch === branch ? run : null;
  const lines = /^(\d+)-(\d+)$/.exec(params.get("lines") ?? "");

  const drawer = <>
    <DrawerSection id="contents" title="Contents"><GuideContents sections={guideSections(guide, Boolean(runId))} /></DrawerSection>
    <DrawerSection id="walkthroughs" title="Walkthroughs">
      <RecentRuns repoId={repo.id} branch={branch} mode="walkthrough" version={listVersion} current={runId}
        onOpen={row => { showRun(row.id); window.setTimeout(() => document.getElementById("guide-walkthrough")?.focus(), 400); }}
        onDeleted={row => { if (row.id === runId) hideRun(); }} />
    </DrawerSection>
    <DrawerSection id="export" title="Export">
      <GuideExport repoId={repo.id} repoName={repo.full_name} branch={branch} guide={guide} walkthrough={shown} /></DrawerSection>
  </>;

  return <PageFrame page="guide" title={`Guide to ${repo.full_name}`} documentTitle={["Guide", repo.full_name]}
    drawer={drawer} drawerLabel="Guide tools" defaultDrawerOpen wide={open}>
    <div className={`guide-layout${open ? " guide-layout--file" : ""}`}>
      <div className="guide-layout__body">
        {error ? <ErrorState message={error} onRetry={retry} />
          : loading || !guide ? <Loading label="Loading the guide…" />
          : <GuideBody guide={guide} projectId={project.id} repoId={repo.id} branch={branch} stale={stale}
              canSync={Boolean(access.sync_repository)} syncing={syncing} onSync={() => void sync()} onOpenFile={path => openFile(path)}
              onExplainFolder={explainFolder}
              explain={<>
                <ExplainLauncher repoId={repo.id} branch={branch} scope={scope} onScope={setScope} onStarted={started}
                  folders={guide.folders.map(row => row.folder)} />
                {runId && <GuideWalkthrough run={shown} gone={gone} reconnecting={walk.reconnecting} busy={walk.busy} problem={walk.problem}
                  onCancel={() => void walk.cancel().then(() => setListVersion(value => value + 1))}
                  onResume={replan => void walk.resume(replan).then(() => setListVersion(value => value + 1))}
                  onHide={hideRun} onOpenFile={openFile} />}
              </>} />}
      </div>
      {open && <FilePane key={branch} repoId={repo.id} branch={branch} path={file!} focus={lines ? { start: Number(lines[1]), end: Number(lines[2]) } : null}
        onOpen={path => router.push(href({ file: path, lines: null }), { scroll: false })} onClose={closeFile} />}
    </div>
  </PageFrame>;
}
