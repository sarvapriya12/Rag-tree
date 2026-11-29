"""Write the training questions for the intent head: backend/data/intents/train.tsv.

Run from the backend folder (needs no network, no model):
    .\\.venv\\Scripts\\python.exe scripts/make_intent_data.py [--out data/intents/train.tsv]

HOW THE ROWS ARE MADE (this is the provenance; it is also written at the top of the file)
  template   a question written below for one kind of intent, filled with real names found by scanning DevHive's own
             source (functions, classes, components, file and folder names). The label is the intent the template
             was written for, not the output of the rules. The templates were written by an AI builder who had
             read query.py, so they are NOT independent of the rules and NOT human ground truth.
  rules_file the questions in tests/data/intent_rules.tsv, with the intent listed there. Those labels were chosen
             so that the rules pass the file, so they agree with the rules by construction.
  eval_seed  the questions in scripts/eval_repo.py, labelled by hand below (by the same builder).
The family column names the template (or the single question) a row came from; train_intent.py keeps a family
entirely on one side of the train/holdout split. Nothing here is a real user question or a human-labelled set.
"""

import argparse
import random
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent  # DevHiveMain
sys.path.insert(0, str(BACKEND))

from app.chunking import definitions  # noqa: E402

LABELS = ("direct_show", "direct_history", "needs_model")
SOURCES = ("template", "rules_file", "eval_seed")
ROWS_PER_INTENT = 75
SEED = 7
INTENT_LABEL = {"show": "direct_show", "history": "direct_history", "explain": "needs_model", "overview": "needs_model"}
NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,}$")  # no leading underscore: private helpers are not what people ask about
IDENTIFIER_SHAPE = re.compile(r"[a-z][A-Z]|^[A-Z][a-z]+[A-Z]|_")  # snake_case or camelCase, not a plain word like "features"
SCANNED = (("backend/app", "*.py"), ("frontend/components", "*.tsx"))

# Plain-English things in DevHive, written by hand, for questions that name a feature and not an identifier.
TOPICS = ["the login handler", "the sync lock", "the answer cache", "the weekly scheduler", "the rate limiter",
          "the chunking code", "the permission checks", "the GitHub client", "the question log", "the embedding step",
          "the usage meter", "the sign-in page", "the navigation drawer", "the repository switcher",
          "the retrieval ranking", "the commit import"]

TEMPLATES = {
    "show": [
        "where is {sym} defined", "show me {sym}", "open {file}", "which file has {sym}", "find {sym}",
        "list the functions in {file}", "where is the code for {sym}", "give me {sym}", "show me the code for {topic}",
        "where is {topic} implemented", "pull up {sym}", "which file contains {topic}", "locate {sym} in the repo",
        "display {file}", "what file is {sym} in", "I want to see {sym}", "point me to {topic}",
        "print the source of {sym}", "list the classes in {file}", "can you show me where {sym} lives",
        "find the file for {topic}"],
    "history": [
        "who changed {file}", "who wrote {sym}", "when was {sym} added", "who last changed {folder}",
        "recent commits to {folder}", "why was {sym} changed", "who modified {file} recently", "who introduced {sym}",
        "when did {file} last change", "which commit added {sym}", "show the commit history of {file}",
        "who are the contributors to {folder}", "what changed in {file} last week", "who touched {sym}",
        "list recent changes to {folder}", "when was {file} removed", "who is the author of {sym}",
        "has anyone edited {file} lately", "who worked on {topic}", "who last edited {topic}"],
    "explain": [
        "how does {sym} work", "why does {sym} return early", "who calls {sym}", "when does {sym} run",
        "what happens when {sym} fails", "explain {file}", "compare {sym} and {sym2}", "is {sym} thread safe",
        "what does {sym} do with errors", "how does {topic} work", "why is {sym} needed",
        "what is the purpose of {file}", "walk me through {sym}", "what would break if {sym} was removed",
        "how does {file} talk to the database", "what does {sym} return when the input is empty",
        "how is {topic} tested", "why does {topic} sometimes fail", "what is the difference between {sym} and {sym2}",
        "trace the request flow through {topic}", "who uses {sym}", "where is {sym} called from and why",
        "when is {topic} triggered"],
    "overview": [
        "what does each folder do", "give an overview of {folder}", "summarise the structure of this repository",
        "what are the main modules", "what does each file in {folder} do", "describe the architecture of {folder}",
        "summarise {folder}", "what is this project about", "give me a high level tour of the codebase",
        "what does every package in {folder} do", "how is {folder} organised", "what are all the folders for",
        "explain the whole architecture", "what are the key parts of {folder}",
        "give a summary of each module in {folder}", "tell me about this repository", "what does the whole project do"],
}

# The questions in scripts/eval_repo.py (QUESTIONS, COVERAGE, SCOPED, ROUTED, VAGUE), copied and labelled BY HAND here
# by the builder from what each question asks for: where to see code, who touched it, or an explanation.
EVAL_SEED = [
    ("How does the cartoonifier detect edges and make the image look like a cartoon?", "needs_model"),
    ("Where is bundle adjustment implemented?", "direct_show"),
    ("How is the OCR classifier for number plates trained?", "needs_model"),
    ("How is a face preprocessed before recognition?", "needs_model"),
    ("Where is the fluid solver for the Kinect wall?", "direct_show"),
    ("Which file detects markers in the iPhone AR chapter?", "direct_show"),
    ("Who contributed to face recognition and when?", "direct_history"),
    ("What does each chapter of this repository do?", "needs_model"),
    ("Give an overview of the repository structure", "needs_model"),
    ("Which chapters use machine learning such as SVM, PCA or neural networks?", "needs_model"),
    ("How is the OCR trained?", "needs_model"),
    ("Show me the code of the fluid solver", "direct_show"),
    ("Where is MarkerDetector::findContours defined?", "direct_show"),
    ("tell me abbout it", "needs_model"),
]


def names() -> tuple[list[str], list[str], list[str]]:
    """(symbols, file names, folder names) found in DevHive's own source, sorted so the result is stable."""
    symbols, files, folders = set(), set(), {"backend", "frontend"}
    for base, pattern in SCANNED:
        top = ROOT / base
        folders.update(item.name for item in top.iterdir() if item.is_dir() and not item.name.startswith(("_", ".")))
        for path in sorted(top.rglob(pattern)):
            if "__pycache__" in path.parts:
                continue
            files.add(path.name)
            relative = path.relative_to(ROOT).as_posix()
            for found in definitions(relative, path.read_text(encoding="utf-8", errors="replace")):
                if found.kind != "heading" and NAME.match(found.name) and IDENTIFIER_SHAPE.search(found.name):
                    symbols.add(found.name)
    return sorted(symbols), sorted(files), sorted(folders)


def fill(template: str, rng: random.Random, symbols: list[str], files: list[str], folders: list[str]) -> str:
    sym = rng.choice(symbols)
    values = {"sym": sym, "sym2": rng.choice([s for s in symbols if s != sym]), "file": rng.choice(files),
              "folder": rng.choice(folders), "topic": rng.choice(TOPICS)}
    text = template.format(**values)
    # Surface variety that does not change the meaning: a capital letter and a question mark, or neither.
    if rng.random() < 0.5:
        text = text[0].upper() + text[1:]
    return text + "?" if rng.random() < 0.5 else text


def template_rows(rng: random.Random, symbols, files, folders) -> list[tuple[str, str, str, str]]:
    rows, seen = [], set()
    for intent, templates in TEMPLATES.items():
        made, attempts = 0, 0
        while made < ROWS_PER_INTENT and attempts < ROWS_PER_INTENT * 60:
            template = templates[attempts % len(templates)]  # every template gets rows before any gets a second go
            attempts += 1
            question = fill(template, rng, symbols, files, folders)
            if question.lower().rstrip("?") in seen:
                continue
            seen.add(question.lower().rstrip("?"))
            rows.append((question, INTENT_LABEL[intent], "template", f"{intent}:{template}"))
            made += 1
    return rows


def seed_rows() -> list[tuple[str, str, str, str]]:
    rows = []
    rules = BACKEND / "tests" / "data" / "intent_rules.tsv"
    for number, line in enumerate(rules.read_text(encoding="utf-8").splitlines()):
        if not line.strip() or line.startswith("#") or line.startswith("question\t"):
            continue
        question, intent = line.split("\t")
        rows.append((question.strip(), INTENT_LABEL[intent.strip()], "rules_file", f"rules_file:{number}"))
    for number, (question, label) in enumerate(EVAL_SEED):
        rows.append((question, label, "eval_seed", f"eval_seed:{number}"))
    return rows


def build() -> list[tuple[str, str, str, str]]:
    symbols, files, folders = names()
    rng = random.Random(SEED)
    rows, seen = [], set()
    for row in seed_rows() + template_rows(rng, symbols, files, folders):  # a repeated question keeps its first source
        key = row[0].lower().rstrip("?").strip()
        if key not in seen:
            seen.add(key)
            rows.append(row)
    return rows


HEADER = """# Training questions for the intent head. GENERATED by scripts/make_intent_data.py (seed 7); do not edit by hand.
# Provenance: source=template rows come from templates written by an AI builder who had read the rules (so they are not
# independent of them), filled with names scanned from DevHive's source; the label is the template's intent, not the rules' output.
# source=rules_file are the questions in tests/data/intent_rules.tsv (labels agree with the rules by construction).
# source=eval_seed are the questions in scripts/eval_repo.py, labelled by the builder.
# None of this is human ground truth and none is a real user question. The family column keeps a template's rows together
# when train_intent.py splits train from holdout. Accuracy on these rows is a synthetic-data result, not real-world accuracy.
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(BACKEND / "data" / "intents" / "train.tsv"))
    args = parser.parse_args(argv)
    rows = build()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [HEADER + "question\tlabel\tsource\tfamily"] + ["\t".join(row) for row in rows]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    for label in LABELS:
        counts = {source: sum(1 for r in rows if r[1] == label and r[2] == source) for source in SOURCES}
        print(f"{label}: {sum(counts.values())} rows {counts}")
    print(f"wrote {len(rows)} rows to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
