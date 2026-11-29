"""End-to-end check of DevHive retrieval against a real public GitHub repository.

Run from the backend folder:
    .\\.venv\\Scripts\\python.exe scripts/eval_repo.py [--repo URL] [--branch master] [--db PATH]
        [--depth low,medium,high,very_high]

It uses a throwaway SQLite database (never your dev database), the model and Groq settings from
backend/.env, and the real GitHub API. Set DEVHIVE_GITHUB_TOKEN for a full 29+ commit import;
anonymous runs are limited by GitHub to 60 requests per hour.

--retrieval-only blanks every AI key, so nothing is spent and no model is called: it measures search and
routing alone (what is found, how many folders a pointed answer touches, what needs no AI).

Four kinds of check run at every requested depth:
  * pointed questions: the expected file must be among the first three distinct files (low and medium);
  * coverage questions: an overview must give code from every top-level folder at every depth (the
    scope sets the source; depth only sets how much is read per folder, printed as code/folder);
  * a scoped question: every result must lie inside the selected folder;
  * focus: a pointed question may touch at most FOCUS_FOLDERS folders, and a vague question about a scope
    must still return code from inside that scope.
It ends with ranking metrics (recall@3, MRR) and the average evidence size.
--compare hint|rerank replaces those checks with a comparison of search arms (off, symbols, remote hint,
local hint; or reranker off and on): the pointed questions are asked once per arm on a fresh app over the
same database, with the answer-writing model stubbed out, and the script prints recall@3, MRR, folders per
pointed question, p50 and p95 request time, and the expected file's rank per question and arm.
Very high (Deepest) is an explain run: POST /repositories/{id}/explain-runs, then GET until it is done. It reads
every related file one step at a time and can take many minutes on the free Groq tier.
"""

import argparse
import math
import os
import secrets
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

QUESTIONS = [
    ("How does the cartoonifier detect edges and make the image look like a cartoon?", "cartoon.cpp"),
    ("Where is bundle adjustment implemented?", "BundleAdjuster.cpp"),
    ("How is the OCR classifier for number plates trained?", "trainOCR.cpp"),
    ("How is a face preprocessed before recognition?", "preprocessFace.cpp"),
    ("Where is the fluid solver for the Kinect wall?", "FluidSolver.cpp"),
    ("Which file detects markers in the iPhone AR chapter?", "MarkerDetector.cpp"),
    ("Who contributed to face recognition and when?", None),
]
# (question, minimum distinct top-level folders with code). Every depth covers the whole scope, so the
# overview questions must reach all 10 folders (9 chapters and the root) at Low just as at Very high.
COVERAGE = [
    ("What does each chapter of this repository do?", 10),
    ("Give an overview of the repository structure", 10),
    ("Which chapters use machine learning such as SVM, PCA or neural networks?", 3),
]
SCOPED = ("Chapter5_NumberPlateRecognition", "How is the OCR trained?", "trainOCR.cpp")
# Questions that need no AI at Low and Medium: (question, expected file, expected route).
# (question, expected file, expected route, text the quoted code must contain)
ROUTED = [
    ("Where is bundle adjustment implemented?", "BundleAdjuster.cpp", "show", "adjustBundle("),
    ("Show me the code of the fluid solver", "FluidSolver.cpp", "show", "FluidSolver"),
    ("Where is MarkerDetector::findContours defined?", "MarkerDetector.cpp", "show", "findContours("),
]
# A vague question about one folder should land on the file the folder is about, not a licence banner.
VAGUE = ("Chapter1_AndroidCartoonifier", "tell me abbout it", "cartoon.cpp")
FOCUS_FOLDERS = 3
POLL_SECONDS = 2
JOB_TIMEOUT = 900  # a Deepest run waits for the provider's per-minute limit, so it can take a while


def folders_of(files: list[dict]) -> set[str]:
    return {f["path"].split("/", 1)[0] if "/" in f["path"] else "(root)" for f in files}


def ask(client, repo_id: str, headers: dict, branch: str, message: str, depth: str, scope=None):
    """POST /chat, or an explain run for Very high. Returns (answer dict or None, seconds, problem)."""
    body = {"message": message, "branch": branch, "depth": depth, **({"scope": scope} if scope else {})}
    started = time.perf_counter()
    if depth != "very_high":
        reply = client.post(f"/repositories/{repo_id}/chat", json=body, headers=headers)
        took = time.perf_counter() - started
        return (reply.json(), took, "") if reply.status_code == 200 else (None, took, f"HTTP {reply.status_code} {reply.text[:300]}")
    # Deepest is a durable explain run. `fresh` makes sure an earlier identical run is not handed back.
    base = f"/repositories/{repo_id}/explain-runs"
    start = client.post(base, json={"branch": branch, "question": message, "fresh": True, **({"scope": scope} if scope else {})},
                        headers=headers)
    if start.status_code not in (200, 202):
        return None, time.perf_counter() - started, f"HTTP {start.status_code} {start.text[:300]}"
    run_id = start.json()["run"]["id"]
    while time.perf_counter() - started < JOB_TIMEOUT:
        run = client.get(f"{base}/{run_id}", headers=headers).json()
        if run["status"] in {"done", "partial"} and run.get("result"):
            return run["result"], time.perf_counter() - started, ""
        if run["status"] in {"failed", "cancelled", "paused", "partial"}:  # a paused run waits for a person, not for time
            return None, time.perf_counter() - started, f"run {run['status']}: {run.get('error') or run.get('status_reason') or ''}"
        time.sleep(POLL_SECONDS)
    client.post(f"{base}/{run_id}/cancel", headers=headers)
    return None, time.perf_counter() - started, "run timed out"


def summary(data: dict) -> str:
    stats = data.get("retrieval", {})
    return (f"tool={data['tool_used']} llm={data['llm_status']} windows={stats.get('windows')} "
            f"folders={stats.get('folders_covered')}/{stats.get('folders_in_scope')} "
            f"with_code={stats.get('folders_with_code')} code/folder={stats.get('avg_excerpt_chars')} "
            f"calls={stats.get('llm_calls')} candidates={stats.get('candidates')}")


def percentile(values: list[float], share: float) -> float:
    """Nearest-rank percentile (0 for an empty list). With a handful of questions p95 is simply the slowest."""
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(share * len(ordered)) - 1))] if ordered else 0.0


def build_arms(kind: str, base, depth: str, rerank_model: str) -> tuple[dict, dict[str, str]]:
    """The settings of each arm of a comparison, and why an arm was left out. Every arm starts with no AI key,
    no local model, no expansion and no reranker, so each one differs from "off" by exactly one thing."""
    from app import local_models, rerank
    quiet = replace(base, groq_api_key="", gemini_api_key="", warm_model=False, query_expansion="off",
                    rerank_model="", local_tasks=())
    arms, skipped = {"off": quiet}, {}
    if kind == "rerank":
        arm = replace(quiet, rerank_model=rerank_model)
        if rerank.get_model(arm) is None:  # offline cache miss, missing package or bad name: nothing to measure
            skipped["on"] = "the reranker could not be loaded (see the warning above; no download is attempted here)"
        else:
            arms["on"] = arm
        return arms, skipped
    arms["symbols"] = replace(quiet, query_expansion="symbols")
    hint_depth = depth in {"high", "very_high"}  # the remote and local hints exist only from High
    if not hint_depth:
        skipped["remote"] = skipped["local"] = f"a search hint is added only at high or very_high, not at {depth}"
        return arms, skipped
    if base.groq_api_key or base.gemini_api_key:
        arms["remote"] = replace(quiet, groq_api_key=base.groq_api_key, gemini_api_key=base.gemini_api_key)
    else:
        skipped["remote"] = "no Groq or Gemini key in the environment (and not --retrieval-only)"
    local = replace(quiet, local_tasks=("rewrite",))
    if not base.ollama_model:
        skipped["local"] = "DEVHIVE_OLLAMA_MODEL is not set"
    elif not local_models.is_ready(local, "fast"):
        skipped["local"] = "the local model is not ready (Ollama not running, or the model is not pulled)"
    else:
        arms["local"] = local
    return arms, skipped


def run_arm(name: str, arm, args, credentials: dict, depth: str) -> dict:
    """Ask every pointed question once on a fresh app over the same database. The model that writes the answer is
    stubbed out: only retrieval (and the optional hint call) is measured, so nothing is spent on answers."""
    from fastapi.testclient import TestClient
    from app import rag
    from app.main import create_app
    pointed = [(question, expected) for question, expected in QUESTIONS if expected]
    out = {"ranks": {}, "folders": [], "seconds": [], "expanded": 0, "hinted": 0, "problems": []}
    rag.embed("warm up", arm)  # the embedding model loads before the clock starts
    application = create_app(arm)
    try:
        with patch("app.routes.memory.explain", lambda *a, **k: (None, "skipped")), TestClient(application) as client:
            session = client.post("/auth/login", json=credentials).json()
            headers = {"Authorization": f"Bearer {session['token']}"}
            project = client.get("/projects", headers=headers).json()[0]
            repo = client.get(f"/projects/{project['id']}/repositories", headers=headers).json()[0]
            ask(client, repo["id"], headers, args.branch, pointed[0][0], depth)  # untimed: builds the in-process caches
            for question, expected in pointed:
                data, took, problem = ask(client, repo["id"], headers, args.branch, question, depth)
                if data is None:
                    out["problems"].append(f"{question[:40]}: {problem}")
                    out["ranks"][question] = None
                    continue
                every = list(dict.fromkeys(f["path"] for f in data["files"]))
                place = next((i for i, path in enumerate(every) if expected in path), None)
                out["ranks"][question] = None if place is None else place + 1
                out["folders"].append(len(folders_of(data["files"])))
                out["seconds"].append(took)
                trace = data.get("trace") or {}
                out["expanded"] += bool(trace.get("expansion"))
                out["hinted"] += bool(trace.get("hint_used"))
    finally:
        application.state.engine.dispose()
    return out


def compare_arms(kind: str, base, args, credentials: dict) -> int:
    """`--compare hint|rerank`: the pointed questions once per arm, then a table of the expected file's rank."""
    from app import rerank
    depth = args.compare_depth or ("high" if kind == "hint" else "medium")
    arms, skipped = build_arms(kind, base, depth, args.rerank_model)
    pointed = [(question, expected) for question, expected in QUESTIONS if expected]
    print(f"\n=== compare {kind} at depth {depth}: {len(pointed)} pointed questions, one untimed warm-up question per arm ===")
    for name, why in skipped.items():
        print(f"arm '{name}' SKIPPED: {why}")
    results = {name: run_arm(name, arm, args, credentials, depth) for name, arm in arms.items()}
    off = results["off"]
    print(f"\n{'arm':<9}{'n':>3} {'recall@3':>9} {'MRR':>6} {'folders':>8} {'p50 s':>7} {'p95 s':>7} {'expanded':>9} {'hint':>5}")
    scored = {}
    for name, res in results.items():
        ranks = [res["ranks"][question] for question, _ in pointed]
        recip = [1 / rank if rank else 0.0 for rank in ranks]
        recall = sum(rank is not None and rank <= 3 for rank in ranks) / len(ranks)
        mrr = sum(recip) / len(recip)
        scored[name] = (recall, mrr)
        folders = sum(res["folders"]) / len(res["folders"]) if res["folders"] else 0.0
        print(f"{name:<9}{len(ranks):>3} {recall:>9.2f} {mrr:>6.2f} {folders:>8.1f} {percentile(res['seconds'], .5):>7.2f} "
              f"{percentile(res['seconds'], .95):>7.2f} {res['expanded']:>6}/{len(ranks)} {res['hinted']:>2}/{len(ranks)}")
        for problem in res["problems"]:
            print(f"  problem: {problem}")
    names = list(results)
    print("\nrank of the expected file among the distinct files returned (- = not returned); * = worse than 'off'")
    print(f"{'question':<52}{'expected':<20}" + "".join(f"{name:>9}" for name in names))
    worse = {name: 0 for name in names}
    for question, expected in pointed:
        cells = []
        for name in names:
            rank, base_rank = results[name]["ranks"][question], off["ranks"][question]
            bad = name != "off" and (rank or math.inf) > (base_rank or math.inf)
            worse[name] += bad
            cells.append(f"{(str(rank) if rank else '-') + ('*' if bad else ''):>9}")
        print(f"{question[:50]:<52}{expected[:18]:<20}" + "".join(cells))
    print(f"\nSample: {len(pointed)} questions from one repository. One question is {100 / len(pointed):.0f} points of recall, "
          "so small differences are noise.")
    if not any(scored[name][1] for name in names):
        print("No arm returned any expected file: the repository does not match these questions, so there is nothing to compare.")
        return 1
    if kind == "hint":
        print("Plan rule (hint and symbols): switch on only when recall@3 and MRR are not lower than 'off' and at most one question is worse.")
        for name in names[1:]:
            ok = scored[name][0] >= scored["off"][0] and scored[name][1] >= scored["off"][1] and worse[name] <= 1
            print(f"  {name}: {'meets' if ok else 'does NOT meet'} the rule ({worse[name]} question(s) worse)")
    else:
        print("Plan rule (reranker): switch on only when MRR is at least 0.03 higher and p95 is under 1 s on this CPU.")
        if "on" in results:
            added = percentile(results["on"]["seconds"], .95) - percentile(off["seconds"], .95)
            ok = scored["on"][1] - scored["off"][1] >= 0.03 and added < 1.0
            print(f"  on: {'meets' if ok else 'does NOT meet'} the rule (MRR {scored['on'][1] - scored['off'][1]:+.2f}, "
                  f"p95 {added:+.2f} s vs off)")
        print(f"reranker loaded after the run: {rerank.loaded(arms['on']) if 'on' in arms else False}")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default="https://github.com/MasteringOpenCV/code")
    parser.add_argument("--branch", default="master")
    parser.add_argument("--db", default=str(Path(tempfile.gettempdir()) / "devhive_eval.db"))
    parser.add_argument("--anon-commits", type=int, default=30)
    parser.add_argument("--depth", default="low,medium",
                        help="comma-separated depths to run: low, medium, high, very_high")
    parser.add_argument("--retrieval-only", action="store_true",
                        help="blank every AI key: measure search and routing without spending anything")
    parser.add_argument("--resync", action="store_true",
                        help="reuse the existing eval database and force a fresh file index")
    parser.add_argument("--skip-sync", action="store_true",
                        help="reuse the existing eval database and its index without calling GitHub "
                             "(for retrieval-only changes, or when GitHub is rate limiting)")
    parser.add_argument("--compare", choices=["none", "hint", "rerank"], default="none",
                        help="none (default): the checks above. hint: run the pointed questions once per search arm "
                             "(off, symbols, remote hint, local hint). rerank: arms off and on (needs --rerank-model). "
                             "Each arm runs on a fresh app over the same --db; only retrieval is measured")
    parser.add_argument("--rerank-model", default="",
                        help="cross-encoder name for the 'on' arm of --compare rerank (it must already be in the local cache)")
    parser.add_argument("--compare-depth", choices=["low", "medium", "high"], default="",
                        help="depth for --compare (default: high for hint, medium for rerank); Deepest is an explain run, "
                             "which a comparison with no AI key cannot start")
    args = parser.parse_args()
    if args.compare == "rerank" and not args.rerank_model:
        parser.error("--compare rerank needs --rerank-model NAME")
    if args.skip_sync:
        args.resync = True  # same login path; the sync itself is skipped below
    depths = [d.strip() for d in args.depth.split(",") if d.strip()]
    if not set(depths) <= {"low", "medium", "high", "very_high"}:
        parser.error("--depth takes low, medium, high and/or very_high")
    if args.compare != "none":
        depths = []  # a comparison replaces the per-depth checks

    if not args.resync:
        for suffix in ("", "-journal"):
            Path(args.db + suffix).unlink(missing_ok=True)
    os.environ.setdefault("DEVHIVE_SECRET", secrets.token_urlsafe(48))
    os.environ["DEVHIVE_DATABASE_URL"] = f"sqlite:///{Path(args.db).as_posix()}"
    os.environ["DEVHIVE_WEEKLY_SYNC_ENABLED"] = "false"
    if args.retrieval_only:  # an empty value in the environment wins over .env
        os.environ["DEVHIVE_GROQ_API_KEY"] = ""
        os.environ["DEVHIVE_GEMINI_API_KEY"] = ""

    from fastapi.testclient import TestClient
    from app import syncing
    from app.config import Settings
    from app.main import create_app

    syncing.ANON_COMMIT_LIMIT = args.anon_commits
    settings = Settings.from_env()
    print(f"model={settings.embedding_model or 'lexical'} "
          f"llm={'shared key' if settings.groq_api_key else 'none'}/{settings.groq_model} "
          f"github={'token' if settings.github_token else 'anonymous'} depths={depths}")
    failures = 0
    ranks: list[float] = []      # reciprocal rank of the expected file, per pointed question
    folder_counts: list[int] = []
    evidence: list[int] = []
    with TestClient(create_app(settings)) as client:
        credentials = {"email": "eval@example.com", "password": "correct horse battery staple"}
        if args.resync:
            session = client.post("/auth/login", json=credentials).json()
            headers = {"Authorization": f"Bearer {session['token']}"}
            project = client.get("/projects", headers=headers).json()[0]
            repo = client.get(f"/projects/{project['id']}/repositories", headers=headers).json()[0]
            from app.models import BranchSnapshot
            with client.app.state.session_factory() as db:  # force the file index to rebuild
                row = db.get(BranchSnapshot, (repo["id"], args.branch))
                if row is not None and not args.skip_sync:
                    db.delete(row)
                    db.commit()
        else:
            registered = client.post("/auth/register", json={**credentials, "name": "Eval User"}).json()
            headers = {"Authorization": f"Bearer {registered['token']}"}
            project = client.post("/projects", json={"name": "Eval"}, headers=headers).json()
            linked = client.post(f"/projects/{project['id']}/repositories/from-url",
                                 json={"url": args.repo}, headers=headers)
            if linked.status_code != 201:
                print("link failed", linked.status_code, linked.text[:300])
                return 1
            repo = linked.json()
        if args.skip_sync:
            print("sync skipped: using the existing index")
        else:
            started = time.perf_counter()
            synced = client.post(f"/repositories/{repo['id']}/sync",
                                 params={"branch": args.branch, "limit": 200}, headers=headers)
            print(f"sync {synced.status_code} in {time.perf_counter() - started:.1f}s: {synced.text[:400]}")
            if synced.status_code != 200:
                return 1
        tree = client.get(f"/repositories/{repo['id']}/scope-tree", params={"branch": args.branch},
                          headers=headers).json()
        top_folders = sorted({f["path"].split("/", 1)[0] for f in tree["files"] if "/" in f["path"]})
        print(f"scope tree: {tree['total_files']} files, {tree['total_chunks']} sections, "
              f"{len(top_folders)} folders: {', '.join(top_folders)}")

        for depth in depths:
            print(f"\n=== depth: {depth} ===")
            if depth in {"low", "medium"}:  # pointed questions; skipped above medium to spare the Groq budget
                for question, expected in QUESTIONS:
                    data, took, problem = ask(client, repo["id"], headers, args.branch, question, depth)
                    if data is None:
                        print(f"\nQ: {question}\n  HTTP problem: {problem}")
                        failures += 1
                        continue
                    top = [f"{f['path'].rsplit('/', 1)[-1]}:{f['start_line']}-{f['end_line']}"
                           f"{' ' + f['symbol'] if f.get('symbol') else ''}" for f in data["files"]]
                    # Count distinct files: two windows of one file are still one file to the reader.
                    distinct = list(dict.fromkeys(f["path"] for f in data["files"]))[:3]
                    found = expected is None or any(expected in path for path in distinct)
                    failures += not found
                    if expected is not None:
                        every = list(dict.fromkeys(f["path"] for f in data["files"]))
                        place = next((i for i, path in enumerate(every) if expected in path), None)
                        ranks.append(1 / (place + 1) if place is not None else 0.0)
                        spread = len(folders_of(data["files"]))
                        folder_counts.append(spread)
                        if spread > FOCUS_FOLDERS:  # a pointed question must stay focused
                            print(f"  MISS focus: {spread} folders for a pointed question")
                            failures += 1
                    evidence.append(data.get("retrieval", {}).get("evidence_chars", 0))
                    print(f"\nQ: {question}\n  {'OK ' if found else 'MISS'} {took:.1f}s {summary(data)} files={top}")
                    first = data["files"][0] if data["files"] else None
                    if first and first["history"]:
                        h = first["history"][0]
                        print(f"  latest change: {h['sha'][:7]} {h['author']} {str(h['committed_at'])[:10]} {h['message'][:70]}")
                    print("  " + data["answer"][:600].replace("\n", "\n  "))
            if depth in {"low", "medium"}:
                for question, expected, route, quoted in ROUTED:
                    data, took, problem = ask(client, repo["id"], headers, args.branch, question, depth)
                    if data is None:
                        print(f"\nROUTED Q: {question}\n  problem: {problem}")
                        failures += 1
                        continue
                    routed = data.get("retrieval", {}).get("routed")
                    found = any(expected in f["path"] for f in data["files"][:3])
                    ok = routed == route and found and data["llm_status"] == "not_needed" and quoted in data["answer"]
                    failures += not ok
                    print(f"\nROUTED Q: {question}\n  {'OK ' if ok else 'MISS'} {took:.1f}s routed={routed} "
                          f"llm={data['llm_status']} found={found}")
            for question, minimum in COVERAGE:
                data, took, problem = ask(client, repo["id"], headers, args.branch, question, depth)
                if data is None:
                    print(f"\nCOVERAGE Q: {question}\n  problem: {problem}")
                    failures += 1
                    continue
                reached = folders_of(data["files"])
                ok = len(reached) >= minimum
                failures += not ok
                print(f"\nCOVERAGE Q: {question}\n  {'OK ' if ok else 'MISS'} {took:.1f}s "
                      f"{summary(data)} folders={len(reached)} (need {minimum}): {', '.join(sorted(reached))}")
                print("  " + data["answer"][:500].replace("\n", "\n  "))
            scope, question, expected = SCOPED
            data, took, problem = ask(client, repo["id"], headers, args.branch, question, depth, [scope])
            if data is None:
                print(f"\nSCOPED Q: {question}\n  problem: {problem}")
                failures += 1
            else:
                inside = all(f["path"].startswith(scope + "/") for f in data["files"])
                found = any(expected in path for path in list(dict.fromkeys(f["path"] for f in data["files"]))[:3])
                failures += not (inside and found)
                print(f"\nSCOPED Q ({scope}): {question}\n  {'OK ' if inside and found else 'MISS'} {took:.1f}s "
                      f"{summary(data)} inside={inside} found={found}")
            folder, question, central = VAGUE
            data, took, problem = ask(client, repo["id"], headers, args.branch, question, depth, [folder])
            if data is None:
                print(f"\nVAGUE Q ({folder}): {question}\n  problem: {problem}")
                failures += 1
            else:
                inside = bool(data["files"]) and all(f["path"].startswith(folder + "/") for f in data["files"])
                inside = inside and any(central in f["path"] for f in data["files"])
                failures += not inside
                print(f"\nVAGUE Q ({folder}): {question}\n  {'OK ' if inside else 'MISS'} {took:.1f}s {summary(data)} "
                      f"files={[f['path'].rsplit('/', 1)[-1] for f in data['files']]}")
    if args.compare != "none":  # the first app is closed: each arm opens its own over the same database
        client.app.state.engine.dispose()
        return compare_arms(args.compare, settings, args, credentials)
    if ranks:
        print(f"\nranking over {len(ranks)} pointed questions: recall@3={sum(r >= 1 / 3 for r in ranks) / len(ranks):.2f} "
              f"MRR={sum(ranks) / len(ranks):.2f} avg folders touched={sum(folder_counts) / len(folder_counts):.1f} "
              f"avg evidence budget={sum(evidence) / max(1, len(evidence)):.0f} chars")
    print(f"\nfailures: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
