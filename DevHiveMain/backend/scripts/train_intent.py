"""Train the intent head (a logistic regression on the question embedding plus ten rule bits). numpy only.

Run from the backend folder:
    .\\.venv\\Scripts\\python.exe scripts/train_intent.py [--embedding-model sentence-transformers/all-MiniLM-L6-v2]
        [--data data/intents/train.tsv] [--out app/data/intent_head.json] [--holdout 0.2] [--epochs 400]
        [--l2 0.001] [--seed 7]

Pass --embedding-model "" to train on the lexical hashed embedding (no model needed). The head only loads when its
embedding profile equals the one DevHive runs with, so retrain whenever DEVHIVE_EMBEDDING_MODEL changes.

The holdout is split by template family (the `family` column of train.tsv), never by row: every question from one
template lands on the same side, so the holdout never contains a template the model trained on. Paraphrased templates
and shared names still make the holdout number optimistic, and the data is synthetic (see make_intent_data.py), so the
number printed here and stored in the artifact is a synthetic-data result, not real-world accuracy.

Training is deterministic: zero start, full-batch gradient descent, a fixed seed for the shuffle order. The same data
and settings give the same weights (only the trained_at time differs).
"""

import argparse
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import numpy as np  # noqa: E402
from app import intent_model, rag  # noqa: E402
from app.config import Settings  # noqa: E402

LABELS = list(intent_model.LABELS)
LEARNING_RATE = 0.5
HOLDOUT_NOTE = ("optimistic: held-out template families, but synthetic, paraphrase-heavy data written by the builder, "
                "with names shared between train and holdout; not real-world accuracy")


def read_rows(path: Path) -> list[dict]:
    """Rows of a TSV: question, label, and optionally source and family. `#` lines and the header are skipped.
    Without a family column every row is its own family."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("\t")
        if cells[0] == "question" and cells[1:2] == ["label"]:
            continue
        if len(cells) < 2 or cells[1].strip() not in LABELS:
            raise ValueError(f"bad row (need question<TAB>label with a known label): {line[:80]!r}")
        question, label = cells[0].strip(), cells[1].strip()
        source = cells[2].strip() if len(cells) > 2 else "unknown"
        family = cells[3].strip() if len(cells) > 3 and cells[3].strip() else f"row:{len(rows)}"
        rows.append({"question": question, "label": label, "source": source, "family": family})
    return rows


def split_by_family(rows: list[dict], fraction: float, seed: int) -> tuple[list[int], list[int]]:
    """(train indexes, holdout indexes). Whole families go to the holdout, label by label, in a seeded shuffle, until
    about `fraction` of that label's rows are held out (at least one family when the label has two or more)."""
    if fraction <= 0:
        return list(range(len(rows))), []
    rng = random.Random(seed)
    holdout: set[str] = set()
    for label in LABELS:
        sizes: dict[str, int] = {}
        for row in rows:
            if row["label"] == label:
                sizes[row["family"]] = sizes.get(row["family"], 0) + 1
        families = sorted(sizes)
        rng.shuffle(families)
        target, taken = max(round(fraction * sum(sizes.values())), 1), 0
        for family in families[:-1]:  # the last family stays in training, so no label loses all its rows
            if taken >= target:
                break
            holdout.add(family)
            taken += sizes[family]
    train = [i for i, row in enumerate(rows) if row["family"] not in holdout]
    held = [i for i, row in enumerate(rows) if row["family"] in holdout]
    return train, held


def fit(x: "np.ndarray", y: "np.ndarray", epochs: int, l2: float, seed: int) -> tuple["np.ndarray", "np.ndarray"]:
    """Multinomial logistic regression: full-batch gradient descent on softmax cross-entropy plus l2 * ||W||^2.
    Starts from zero; `seed` only fixes the order the rows are visited in each epoch."""
    count, width = x.shape
    classes = len(LABELS)
    weights, bias = np.zeros((classes, width)), np.zeros(classes)
    onehot = np.eye(classes)[y]
    rng = np.random.RandomState(seed)
    for _ in range(epochs):
        order = rng.permutation(count)
        xs, ys = x[order], onehot[order]
        logits = xs @ weights.T + bias
        logits -= logits.max(axis=1, keepdims=True)
        odds = np.exp(logits)
        error = odds / odds.sum(axis=1, keepdims=True) - ys
        weights -= LEARNING_RATE * (error.T @ xs / count + 2 * l2 * weights)
        bias -= LEARNING_RATE * error.mean(axis=0)
    return weights, bias


def predict(x: "np.ndarray", weights: "np.ndarray", bias: "np.ndarray") -> list[str]:
    return [LABELS[i] for i in np.argmax(x @ weights.T + bias, axis=1)]


def featurize(rows: list[dict], settings: Settings) -> "np.ndarray":
    vectors = rag.embed_many([row["question"] for row in rows], settings)
    return np.array([intent_model.features(row["question"], vector) for row, vector in zip(rows, vectors)])


def write_artifact(path: Path, data: dict) -> None:
    """JSON with one key per line, so a diff shows which key changed (the weights stay on one line per label)."""
    lines = [f" {json.dumps(key)}: {json.dumps(value)}" for key, value in data.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", default=str(BACKEND / "data" / "intents" / "train.tsv"))
    parser.add_argument("--out", default=str(BACKEND / "app" / "data" / "intent_head.json"))
    # nargs="?": PowerShell can drop an empty "" argument, which must still mean the lexical embedding.
    parser.add_argument("--embedding-model", nargs="?", const="", default="sentence-transformers/all-MiniLM-L6-v2")
    parser.add_argument("--holdout", type=float, default=0.2)
    parser.add_argument("--epochs", type=int, default=400)
    parser.add_argument("--l2", type=float, default=0.001)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)

    rows = read_rows(Path(args.data))
    if len(rows) < 10:
        print(f"Need at least 10 training rows, found {len(rows)} in {args.data}")
        return 2
    settings = Settings(database_url="sqlite://", secret="x" * 40, embedding_model=args.embedding_model)
    try:
        x = featurize(rows, settings)
    except Exception as problem:  # a missing or uncached model: say how to train without it
        print(f"Could not load the embedding model {args.embedding_model!r} ({type(problem).__name__}: {problem}).\n"
              'Train on the lexical embedding instead with:  --embedding-model ""')
        return 2
    y = np.array([LABELS.index(row["label"]) for row in rows])

    train, held = split_by_family(rows, args.holdout, args.seed)
    holdout = {"rows": len(held), "macro_f1": None, "false_skip_rate": None, "note": HOLDOUT_NOTE}
    if held and train:
        weights, bias = fit(x[train], y[train], args.epochs, args.l2, args.seed)
        truth, guess = [rows[i]["label"] for i in held], predict(x[held], weights, bias)
        holdout["macro_f1"] = round(intent_model.macro_f1(truth, guess), 4)
        skip = intent_model.false_skip_rate(truth, guess)
        holdout["false_skip_rate"] = None if skip is None else round(skip, 4)
    weights, bias = fit(x, y, args.epochs, args.l2, args.seed)  # the shipped head learns from every row

    out = Path(args.out)
    write_artifact(out, {
        "format": intent_model.FORMAT, "labels": LABELS, "embedding_profile": rag.embedding_profile(settings),
        "features": intent_model.FEATURES, "weights": np.round(weights, 6).tolist(), "bias": np.round(bias, 6).tolist(),
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "train_rows": len(rows),
        "seed": args.seed, "l2": args.l2, "epochs": args.epochs, "template_holdout": holdout})

    counts = {label: sum(1 for row in rows if row["label"] == label) for label in LABELS}
    print(f"rows: {len(rows)} {counts}")
    print(f"embedding profile: {rag.embedding_profile(settings)}")
    print(f"holdout split by template family: {len(train)} rows trained on, {len(held)} rows held out "
          f"({len({rows[i]['family'] for i in held})} families)")
    print(f"holdout macro-F1 {holdout['macro_f1']}, false-skip rate {holdout['false_skip_rate']} "
          f"(OPTIMISTIC, synthetic data, n={len(held)}; not real-world accuracy)")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
