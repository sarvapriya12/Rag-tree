"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import FilePane from "@/components/common/FilePane";
import PageFrame, { DrawerSection } from "@/components/shell/PageFrame";
import { isDepth } from "@/lib/depth";
import { DRAWER_DOCK_QUERY, useDrawerToggle } from "@/lib/drawer";
import { scrollBehavior } from "@/lib/motion";
import { useResizable } from "@/lib/panes";
import { useRepository } from "@/lib/repository";
import { covered, normalize } from "@/lib/scope";
import { KEYS, read, write } from "@/lib/storage";
import type { AnswerStyle, Coverage, Depth, QuestionSummary, ScopeTreeData } from "@/types";
import Composer from "./Composer";
import Conversation from "./Conversation";
import EvidencePane from "./EvidencePane";
import RecentQuestions from "./RecentQuestions";
import ScopeTree from "./ScopeTree";
import { useChatJob } from "./useChatJob";

/** `lines=12-30` in the address, as a range to mark in the file. */
function lineRange(value: string | null): { start: number; end: number } | null {
  const found = /^(\d+)-(\d+)$/.exec(value ?? "");
  return found ? { start: Number(found[1]), end: Number(found[2]) } : null;
}

/** Ask: the conversation and its evidence. The scope tree and recent questions are in the drawer. The open file lives
 *  in the address (`?file=`, `?lines=`), so the back button closes it. A new branch starts a new conversation. */
export default function AskPage() {
  const { repo, branch } = useRepository();
  return <AskWorkspace key={`${repo.id}:${branch}`} />;
}

function AskWorkspace() {
  const { repo, branch, access, scopeTree, indexProblem, status, sync, retry } = useRepository();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const drawer = useDrawerToggle();
  const file = params.get("file");
  const focus = lineRange(params.get("lines"));

  const [question, setQuestion] = useState("");
  // `?scope=a,b` (from Guide's "Ask about this folder") presets the scope once; the parameter is then removed.
  const [scope, setScope] = useState<string[]>(() => normalize((params.get("scope") ?? "").split(",").map(path => path.trim()).filter(Boolean)));
  const [depth, setDepth] = useState<Depth>("medium");
  const [style, setStyle] = useState<AnswerStyle>("explain");
  const [maxFiles, setMaxFiles] = useState(40);
  const [selected, setSelected] = useState(0);
  const [flash, setFlash] = useState<string | null>(null);
  const [pane, setPane] = useState<"chat" | "knowledge">("chat");
  const [version, setVersion] = useState(0);
  const input = useRef<HTMLTextAreaElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const timers = useRef<number[]>([]);
  const scopeRead = useRef(false);
  const knowledge = useResizable("devhive_ask_knowledge_w2", 380, 320, 760, -1);
  const runId = params.get("run");
  /** The address with some parameters changed; `null` removes one. */
  const href = useCallback((changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString());
    for (const [key, value] of Object.entries(changes)) { if (value === null) next.delete(key); else next.set(key, value); }
    const query = next.toString();
    return query ? `${pathname}?${query}` : pathname;
  }, [params, pathname]);
  // A Deepest question is a run on the server; its id stays in the address, so a reload or coming back finds it again.
  const setRun = useCallback((id: string | null) => router.replace(href({ run: id }), { scroll: false }), [href, router]);
  const chat = useChatJob(repo.id, runId, setRun, useCallback(() => setVersion(value => value + 1), []));
  const { exchanges } = chat;
  const index = Math.min(selected, exchanges.length - 1);
  const current = exchanges[index]?.answer ?? null;
  const latest = exchanges.at(-1)?.answer ?? null;
  const hits = useMemo(() => new Set((current?.files ?? []).map(item => item.path)), [current]);
  // Coverage comes from the latest answer, else from the file list, else from the last sync.
  const coverage: Coverage | null = latest?.coverage ?? (scopeTree as (ScopeTreeData & { coverage?: Coverage }) | null)?.coverage ?? status?.coverage ?? null;


  useEffect(() => {
    if (scopeRead.current) return;
    scopeRead.current = true;
    if (params.get("scope") !== null) router.replace(href({ scope: null }), { scroll: false });
  }, [href, params, router]);
  useEffect(() => {
    const saved = read(KEYS.depth); if (isDepth(saved)) setDepth(saved);
    const savedStyle = read(KEYS.style); if (savedStyle === "explain" || savedStyle === "structured" || savedStyle === "general") setStyle(savedStyle);
  }, []);
  const shownRun = chat.run;
  useEffect(() => { if (shownRun && branch && shownRun.branch !== branch) setRun(null); }, [shownRun, branch, setRun]);
  useEffect(() => { if (exchanges.length) setSelected(exchanges.length - 1); }, [exchanges.length]);
  useEffect(() => { const pending = timers.current; return () => pending.forEach(window.clearTimeout); }, []);

  /** On a narrow screen the drawer is a sheet over the page: leave it when the person has made their choice. */
  const leaveSheet = useCallback(() => {
    if (drawer.open && !window.matchMedia(DRAWER_DOCK_QUERY).matches) drawer.toggle();
  }, [drawer]);

  const show = useCallback((path: string, range?: { start: number; end: number } | null) => {
    router.push(href({ file: path, lines: range ? `${range.start}-${range.end}` : null }), { scroll: false });
  }, [href, router]);
  // Remember what opened the file, so closing it puts keyboard focus back there.
  const openFile = useCallback((path: string, range?: { start: number; end: number } | null) => {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    leaveSheet();
    show(path, range);
  }, [show, leaveSheet]);
  const closeFile = useCallback(() => {
    router.push(href({ file: null, lines: null }), { scroll: false });
    opener.current?.focus();
  }, [href, router]);

  /** Opens the drawer at "Where to look". The address carries it, so a link can do the same. */
  function openScope() {
    if (params.get("panel") === "scope") { if (!drawer.open) drawer.toggle(); }
    else router.push(href({ panel: "scope" }), { scroll: false });
  }

  function showEvidence(at: number) { setSelected(at); setPane("knowledge"); }
  function cite(label: string, at: number) {
    showEvidence(at);
    setFlash(label);
    timers.current.forEach(window.clearTimeout);
    // The evidence pane re-renders for the chosen answer before the card can be found.
    timers.current = [
      window.setTimeout(() => {
        const card = document.getElementById(`ev-${at}-${label}`);
        card?.closest("details")?.setAttribute("open", "");
        card?.scrollIntoView({ behavior: scrollBehavior(), block: "nearest" });
      }, 40),
      window.setTimeout(() => setFlash(null), 1800),
    ];
  }

  async function ask(text = question, chosenDepth = depth, chosenScope = scope, chosenStyle = style) {
    const message = text.trim();
    if (message.length < 2 || !branch) return;
    setPane("chat");
    if (await chat.ask({ message, branch, depth: chosenDepth, style: chosenStyle, scope: chosenScope, maxFiles: chosenDepth === "very_high" ? maxFiles : undefined })) setQuestion("");
  }
  function pick(saved: QuestionSummary) {
    leaveSheet();
    if (saved.run_id) {  // a Deepest question: open its run instead of asking again
      const at = exchanges.findIndex(row => row.runId === saved.run_id);
      setPane("chat");
      if (at >= 0) setSelected(at); else setRun(saved.run_id);
      return;
    }
    const chosen = normalize(saved.scope);
    setQuestion(saved.question); setDepth(saved.depth); setScope(chosen);
    void ask(saved.question, saved.depth, chosen);
  }
  function chooseDepth(next: Depth) { setDepth(next); write(KEYS.depth, next); }
  function chooseStyle(next: AnswerStyle) { setStyle(next); write(KEYS.style, next); }

  const canSync = access.sync_repository ? () => void sync() : undefined;
  const notSynced = status?.state === "never" && (scopeTree?.total_files ?? 0) === 0;
  return <PageFrame page="ask" title={`Ask about ${repo.full_name}`} titleHidden documentTitle={["Ask", repo.full_name]}
    drawerLabel="Ask tools" defaultDrawerOpen wide drawer={<>
      <DrawerSection id="scope" title="Where to look">
        <ScopeTree files={scopeTree?.files ?? []} selected={scope} onChange={setScope} hits={hits} ready={scopeTree?.profile_ready ?? true}
          onOpen={path => openFile(path, null)} problem={indexProblem} onRetry={retry} />
      </DrawerSection>
      <DrawerSection id="recent" title="Recent questions">
        <RecentQuestions repoId={repo.id} branch={branch} version={version} busy={chat.busy} onPick={pick} />
      </DrawerSection>
    </>}>
    <section className="ask" data-pane={pane} aria-label="Ask" style={{ "--ask-knowledge": `${knowledge.width}px` } as CSSProperties}>
      <div className="ask__switch" role="group" aria-label="Show">
        <button type="button" aria-pressed={pane === "chat"} onClick={() => setPane("chat")}>Conversation</button>
        <button type="button" aria-pressed={pane === "knowledge"} onClick={() => setPane("knowledge")}>Evidence</button>
      </div>
      <div className="ask__chat">
        <Conversation exchanges={exchanges} selected={index} busy={chat.busy} live={chat.live} announcement={chat.announcement}
          needsReindex={status?.needs_reindex ?? false} notSynced={notSynced} onSync={canSync}
          onExample={text => { setQuestion(text); input.current?.focus(); }} onShowEvidence={showEvidence} onCite={cite}
          onOpenFile={openFile} onRated={() => setVersion(value => value + 1)} />
        <Composer question={question} onQuestion={setQuestion} onSubmit={() => void ask()} busy={chat.busy} canAsk={Boolean(branch)}
          depth={depth} onDepth={chooseDepth} style={style} onStyle={chooseStyle} maxFiles={maxFiles} onMaxFiles={setMaxFiles} scope={scope} onRemoveScope={path => setScope(rows => rows.filter(row => row !== path))}
          onOpenScope={openScope} openFile={file && !covered(file, scope) ? file : undefined}
          onSearchOnlyFile={() => file && setScope(rows => normalize([...rows, file]))}
          coverage={coverage} branch={branch} error={chat.error} workspaceOff={latest?.llm_status === "workspace_off"} inputRef={input} />
      </div>
      <div className="ask__splitter" aria-label="Resize the evidence panel" {...knowledge.handle} />
      <aside className="ask__knowledge" aria-label="Evidence">
        <div className="knowledge__head"><h2>Code, history and sources</h2></div>
        <EvidencePane answer={current} index={Math.max(index, 0)} flash={flash} onOpenFile={openFile}
          onCite={label => cite(label, Math.max(index, 0))}
          onPickFolder={path => setScope(rows => covered(path, rows) ? rows : normalize([...rows, path]))} />
      </aside>
    </section>
    {file && branch && <FilePane repoId={repo.id} branch={branch} path={file} focus={focus} onOpen={path => show(path)} onClose={closeFile}
      canWriteNotes={access.write_tcc !== false} />}
  </PageFrame>;
}
