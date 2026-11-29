"""Measure the intent head against a labelled question file (default: the owner's held-out set).

Run from the backend folder:
    .\\.venv\\Scripts\\python.exe scripts/eval_intent.py [--file data/intents/owner.tsv] [--artifact app/data/intent_head.json]
        [--embedding-model <name or "">] [--threshold 0.8] [--depth medium]

The file has one question per line: the question, a TAB, then direct_show, direct_history or needs_model. Lines starting
with # and the header line are ignored. Below 50 rows it prints NOT ENOUGH OWNER DATA and no numbers: a handful of
questions cannot show a false-skip rate under 2%.

Three ways of deciding are compared on the same questions:
  rules  answer without AI when query.skips_ai(intent, depth) says so (this is what DevHive does today)
  head   the head's label alone (for comparison only; DevHive never lets the head create a no-AI answer)
  veto   a no-AI answer only when the rules choose it AND the head agrees with confidence >= the threshold
"""

import argparse
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app import intent_model, query, rag  # noqa: E402
from app.config import Settings  # noqa: E402

LABELS = intent_model.LABELS
NEEDED = 50
DEPTHS = ("low", "medium", "high", "very_high")


def read_rows(path: Path) -> tuple[list[tuple[str, str]], int]:
    """(question, label) rows, and how many lines were skipped for an unknown label."""
    rows, skipped = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("\t")
        if cells[0] == "question" and cells[1:2] == ["label"]:
            continue
        if len(cells) >= 2 and cells[1].strip() in LABELS and cells[0].strip():
            rows.append((cells[0].strip(), cells[1].strip()))
        else:
            skipped += 1
    return rows, skipped


def model_of(profile: str) -> str:
    return profile.split(":", 1)[1] if profile.startswith("semantic-v6:") else ""


def percent(part: int, whole: int) -> str:
    return f"{part}/{whole} = {100 * part / whole:.1f}%" if whole else "n/a (no needs_model rows)"


def report(name: str, truth: list[str], guess: list[str]) -> None:
    print(f"  {name:<22} macro-F1 {intent_model.macro_f1(truth, guess):.3f}   "
          f"false-skip {percent(sum(1 for t, g in zip(truth, guess) if t == 'needs_model' and g != 'needs_model'), truth.count('needs_model'))}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", default=str(BACKEND / "data" / "intents" / "owner.tsv"))
    parser.add_argument("--artifact", default=str(BACKEND / "app" / "data" / "intent_head.json"))
    # Default: the model named in the artifact's own profile. nargs="?": PowerShell can drop an empty "" argument.
    parser.add_argument("--embedding-model", nargs="?", const="", default=None)
    parser.add_argument("--threshold", type=float, default=0.8)
    parser.add_argument("--depth", default="medium", choices=DEPTHS)
    args = parser.parse_args(argv)

    path = Path(args.file)
    rows, skipped = read_rows(path)
    if len(rows) < NEEDED:
        print(f"NOT ENOUGH OWNER DATA (n={len(rows)}, need {NEEDED})")
        print(f"Write about 100 questions in {path} (instructions at the top of that file), then run this again. "
              "No numbers are printed for fewer than 50 questions." + (f" ({skipped} line(s) skipped: unknown label.)" if skipped else ""))
        return 0

    head = intent_model.load_path(Path(args.artifact))
    if head is None:
        print(f"No usable intent head at {args.artifact} (missing, corrupt or another format). Train one with scripts/train_intent.py.")
        return 2
    model = model_of(head.profile) if args.embedding_model is None else args.embedding_model
    settings = Settings(database_url="sqlite://", secret="x" * 40, embedding_model=model)
    if rag.embedding_profile(settings) != head.profile:
        print(f"The artifact was trained on {head.profile} but --embedding-model gives {rag.embedding_profile(settings)}. "
              "Use the same embedding model, or retrain.")
        return 2
    try:
        vectors = rag.embed_many([question for question, _ in rows], settings)
    except Exception as problem:
        print(f"Could not load the embedding model {model!r} ({type(problem).__name__}: {problem}).")
        return 2

    truth = [label for _, label in rows]
    rules, alone, veto, vetoed = [], [], [], []
    for (question, label), vector in zip(rows, vectors):
        understood = query.understand(question)
        direct = intent_model.DIRECT.get(understood.intent) if query.skips_ai(understood.intent, args.depth) else None
        rules.append(direct or "needs_model")
        guess, confidence = head.predict(intent_model.features(question, vector))
        alone.append(guess)
        kept = direct if direct and guess == direct and confidence >= args.threshold else "needs_model"
        veto.append(kept)
        if direct and kept == "needs_model":
            vetoed.append(label)

    counts = {label: truth.count(label) for label in LABELS}
    print(f"file: {path}   rows: {len(rows)} {counts}   depth: {args.depth}   threshold: {args.threshold}")
    print(f"head: {head.profile}")
    if path.name != "owner.tsv":
        print("CAUTION: this is not the owner's held-out set. If these questions (or their templates) were used to train "
              "the head the numbers below are a synthetic-data result and overstate real-world accuracy.")
    train = BACKEND / "data" / "intents" / "train.tsv"
    if train.exists() and path.resolve() != train.resolve():
        trained_on = {question.lower().rstrip("?") for question, _ in read_rows(train)[0]}
        overlap = sum(1 for question, _ in rows if question.lower().rstrip("?") in trained_on)
        print(f"{overlap} of {len(rows)} questions also appear word for word in data/intents/train.tsv (leakage if above 0).")
    report("rules", truth, rules)
    report("head alone", truth, alone)
    report("veto (rules + head)", truth, veto)
    sent = len(vetoed)
    print(f"model calls added by the veto: {percent(sent, len(rows))} of all questions were sent to the model although "
          f"the rules would have answered without AI")
    print(f"  of those, {vetoed.count('needs_model')} really needed the model (false skips prevented) and "
          f"{sent - vetoed.count('needs_model')} did not (model calls spent for nothing)")
    print(f"Sample size is {len(rows)}. Switch the head on only when the false-skip rate of 'veto' is under 2% on at least "
          f"{NEEDED} of the owner's own questions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
