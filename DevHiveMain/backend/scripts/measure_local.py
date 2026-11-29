"""Measure a local model against the remote one on DevHive's own jobs. Run from the backend folder:

    .\\.venv\\Scripts\\python.exe scripts/measure_local.py summaries --db PATH --repo-id ID --branch main \\
        --files 30 --out FOLDER [--seed 7]

summaries: asks the same file-summary prompt that app/summaries.py uses (the top files by importance) twice,
once to the local model (Ollama; DEVHIVE_OLLAMA_MODEL and DEVHIVE_LOCAL_TASKS=summarize must be set and the
model ready) and once to the remote models (Gemini, then Groq; the keys come from the environment, never
from the database). It reports how many answers parse, how long each call took, how many words of each
sentence are not in the code it was shown (a rough guess at invention), and writes a blind A/B sheet to rate
by hand plus the key to it. It never writes to the database: give it a COPY (--db has no default).

Every number comes from a real call made now. If the local server turns out to be scripts/fake_ollama.py
the script says so and the numbers measure the fake, not a model.
"""

import argparse
import json
import math
import os
import random
import re
import secrets
import sqlite3
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
CODE_SHAPED = re.compile(r"_|[a-z][A-Z]|\d")  # snake_case, camelCase or a digit: looks like a name from code
FAKE_MARKER = "Canned local"                   # what scripts/fake_ollama.py writes
SNIPPET_SHOWN = 400
RULE = "enable summarize locally when parse success >= 90% and the blind rating is within one point of remote"


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(share * len(ordered)) - 1))] if ordered else 0.0


def readonly_engine(path: Path):
    """A SQLite engine that cannot write: the file is opened with mode=ro."""
    from sqlalchemy import create_engine
    uri = path.resolve().as_uri() + "?mode=ro"
    return create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True))


def invented_words(sentence: str, seen: str) -> tuple[list[str], list[str]]:
    """(every word of 4+ letters of the sentence that is not in the text the model was shown, the code-shaped ones among them).
    Plain English words ("handles", "reads") count in the first list, so it overstates; the second is the stricter guess.
    A word counts as shown when it appears anywhere in the text, even inside a longer name."""
    shown = seen.lower()
    missing = [word for word in IDENTIFIER.findall(sentence) if word.lower() not in shown]
    return missing, [word for word in missing if CODE_SHAPED.search(word)]


def plan_for(settings):
    """A Plan that uses only the keys in the environment (it never reads the database for personal keys)."""
    from app import providers
    from app.router import Plan
    plan = Plan(None, settings, SimpleNamespace(id="measure-local"))
    for name, provider in providers.PROVIDERS.items():
        key = provider.workspace_key(settings)
        plan._keys[name] = (key, "shared") if key else (None, "none")
    return plan


def run_side(label: str, settings, batches: list[list[tuple[str, str]]]) -> dict:
    """One real call per batch, as summaries.upgrade makes them. Returns what came back and how long it took."""
    from app import summaries
    plan = plan_for(settings)
    out = {"label": label, "asked": 0, "parsed": {}, "seconds": [], "failed_calls": 0, "status": [], "tokens": 0}
    if not plan.routes("summarize"):
        out["status"].append("no provider can answer 'summarize' (check keys, DEVHIVE_LOCAL_TASKS and Ollama)")
        out["asked"] = sum(len(batch) for batch in batches)
        return out
    for batch in batches:
        started = time.perf_counter()
        text, status = plan.ask("summarize", summaries.FILE_SYSTEM, "\n".join(part for _, part in batch),
                                80 * len(batch) + 100, "low", 30)
        took = time.perf_counter() - started
        out["asked"] += len(batch)
        if text is None:
            out["failed_calls"] += 1
            out["status"].append(status)
            continue
        out["seconds"].append(took)
        out["parsed"].update(summaries._parse_lines(text, {path for path, _ in batch}))
    out["tokens"] = sum(item["tokens"] for item in plan.usage.values())
    out["provider"] = plan.last_provider
    return out


def describe(side: dict, seen: dict[str, str]) -> None:
    parsed = side["parsed"]
    rate = len(parsed) / side["asked"] if side["asked"] else 0.0
    missing = [invented_words(sentence, seen[path]) for path, sentence in parsed.items()]
    words = sum(len(IDENTIFIER.findall(sentence)) for sentence in parsed.values())
    print(f"\n{side['label']}: {len(parsed)} of {side['asked']} files parsed = {rate:.0%} "
          f"({side['failed_calls']} failed call(s)) provider={side.get('provider') or '-'} tokens={side['tokens']}")
    if side["seconds"]:
        print(f"  {len(side['seconds'])} real call(s): p50 {percentile(side['seconds'], .5):.1f} s, "
              f"slowest {max(side['seconds']):.1f} s, total {sum(side['seconds']):.1f} s "
              f"(the first call may include loading the model)")
    if parsed:
        print(f"  words in the sentences that are not in the code shown: {sum(len(a) for a, _ in missing)} of {words} "
              f"(code-shaped names only: {sum(len(b) for _, b in missing)}); plain English words are counted in the first "
              f"figure, so read the second as the stricter guess")
    for status in dict.fromkeys(side["status"]):
        print(f"  problem: {status}")


def summaries_command(args) -> int:
    from app import local_models, summaries
    from app.config import Settings
    from app.models import FileMeta
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    db_path = Path(args.db)
    if not db_path.is_file():
        print(f"error: --db {args.db} is not a file", file=sys.stderr)
        return 2
    os.environ.setdefault("DEVHIVE_SECRET", secrets.token_urlsafe(48))
    base = Settings.from_env()
    local = replace(base, groq_api_key="", gemini_api_key="")
    remote = replace(base, local_tasks=())
    if "summarize" not in base.local_tasks or not local_models.is_ready(local):
        print("error: the local side is not ready. Set DEVHIVE_OLLAMA_MODEL and DEVHIVE_LOCAL_TASKS=summarize, start "
              "Ollama and pull the model; then run this again. Nothing was called.", file=sys.stderr)
        return 2
    if not plan_for(remote).routes("summarize"):
        print("error: the remote side has no key (DEVHIVE_GEMINI_API_KEY or DEVHIVE_GROQ_API_KEY). Nothing was called.",
              file=sys.stderr)
        return 2
    engine = readonly_engine(db_path)
    try:
        with Session(engine) as db:
            metas = db.execute(select(FileMeta).where(FileMeta.repository_id == args.repo_id, FileMeta.branch == args.branch)
                               .order_by(FileMeta.importance.desc(), FileMeta.path).limit(args.files)).scalars().all()
            if not metas:
                print(f"error: no indexed files for repository {args.repo_id} on branch {args.branch} in this database",
                      file=sys.stderr)
                return 2
            snippets = summaries._snippets(db, args.repo_id, args.branch, [m.path for m in metas])
            already = sum(m.summary_source == "ai" for m in metas)
    finally:
        engine.dispose()
    items = []
    for meta in metas:
        code = snippets.get(meta.path, "")
        if summaries.SECRET_VALUE.search(code):
            continue
        items.append((meta.path, f"### {meta.path}\n{meta.summary or ''}\n{code}\n"))
    batches = list(summaries._batches(items))
    seen = dict(items)
    print(f"{len(items)} files in {len(batches)} batch(es), top by importance; {already} already carry a model-written summary "
          f"(it is part of the prompt). Local model: {base.ollama_model}. This calls both sides for real.")
    local_side = run_side("local", local, batches)
    remote_side = run_side("remote", remote, batches)
    fake = "fake" in (base.ollama_model or "").lower() or any(FAKE_MARKER in s for s in local_side["parsed"].values())
    if fake:
        print("\nWARNING: the local side is the FAKE Ollama server (scripts/fake_ollama.py). Everything reported for "
              "'local' below measures the fake, not a model.")
    describe(local_side, seen)
    describe(remote_side, seen)
    both = sorted(set(local_side["parsed"]) & set(remote_side["parsed"]))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    chooser, key = random.Random(args.seed), {}
    sheet = ["# Summaries: blind rating", "",
             "Rate each sentence from 1 (wrong or useless) to 5 (accurate and clear), judging it against the code shown. "
             "Do not open summaries-key.json until every file is rated.", ""]
    if fake:
        sheet += ["NOTE: side 'local' of this sheet came from the fake server, not a model.", ""]
    for number, path in enumerate(both, 1):
        sides = ["local", "remote"]
        chooser.shuffle(sides)
        key[path] = {"A": sides[0], "B": sides[1]}
        sentences = {"local": local_side["parsed"][path], "remote": remote_side["parsed"][path]}
        code = seen[path].split("\n", 2)[-1].strip()[:SNIPPET_SHOWN]
        sheet += [f"## {number}. {path}", "", "```", code, "```", "",
                  f"A: {sentences[sides[0]]}", "", f"B: {sentences[sides[1]]}", "",
                  "Rating A: __ / 5    Rating B: __ / 5", ""]
    (out / "summaries-blind.md").write_text("\n".join(sheet), encoding="utf-8")
    (out / "summaries-key.json").write_text(json.dumps({
        "seed": args.seed, "files": key, "measuring_fake": fake, "local_model": base.ollama_model,
        "parse_success": {"local": len(local_side["parsed"]) / max(1, local_side["asked"]),
                          "remote": len(remote_side["parsed"]) / max(1, remote_side["asked"])},
        "files_asked": local_side["asked"]}, indent=2), encoding="utf-8")
    print(f"\nWrote {out / 'summaries-blind.md'} ({len(both)} files with a sentence from both sides) and "
          f"{out / 'summaries-key.json'}.")
    print(f"Rule: {RULE}. Parse success is above; the blind rating is yours to fill in.")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Measure a local model against the remote one.")
    commands = parser.add_subparsers(dest="command", required=True)
    summ = commands.add_parser("summaries", help="compare local and remote file summaries")
    summ.add_argument("--db", required=True, help="path of a SQLite database COPY (no default, never written to)")
    summ.add_argument("--repo-id", required=True)
    summ.add_argument("--branch", required=True)
    summ.add_argument("--files", type=int, default=30, help="how many of the most important files (default 30)")
    summ.add_argument("--out", required=True, help="folder for summaries-blind.md and summaries-key.json")
    summ.add_argument("--seed", type=int, default=7, help="seed for the A/B order")
    args = parser.parse_args()
    if args.files < 1:
        parser.error("--files must be at least 1")
    return summaries_command(args)


if __name__ == "__main__":
    raise SystemExit(main())
