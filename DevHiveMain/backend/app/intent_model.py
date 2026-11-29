"""A small trained check on the rules' choice to answer without AI (see scripts/train_intent.py).
Off unless DEVHIVE_INTENT_MODEL is shadow or on, and only when the artifact matches the embedding model in use.

The head can only veto: when the rules chose a no-AI answer and the head disagrees (or is unsure), the question
goes to the model. It never turns a model answer into a no-AI answer. Shadow mode only records what it would do.
"""

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from . import query, rag
from .retrieval import BROAD_QUESTION

try:  # numpy ships with the retrieval extras; without it the head stays off.
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

ARTIFACT = Path(__file__).parent / "data" / "intent_head.json"
FORMAT = "devhive-intent-head/1"
LABELS = ("direct_show", "direct_history", "needs_model")
RULE_FEATURES = ("rule_show", "rule_history", "explain_words", "flow_words", "broad", "vague",
                 "has_identifier", "starts_who_when", "short", "long")
FEATURES = [f"emb:{rag.DIM}", *RULE_FEATURES]
WIDTH = rag.DIM + len(RULE_FEATURES)
STARTS_WHO_WHEN = re.compile(r"^\s*(who|when)\b", re.I)
SHORT_WORDS, LONG_WORDS = 5, 15
DIRECT = {"show": "direct_show", "history": "direct_history"}
_log = logging.getLogger("devhive")
_cache: dict[tuple, "Head | None"] = {}  # (path, modified time, size) -> the parsed artifact, or None if unusable


@dataclass(frozen=True, eq=False)
class Head:
    labels: tuple[str, ...]
    weights: "np.ndarray"
    bias: "np.ndarray"
    profile: str

    def predict(self, features: list[float]) -> tuple[str, float]:
        """Softmax over the three labels: the most likely label and its probability."""
        if len(features) != self.weights.shape[1]:
            raise ValueError(f"expected {self.weights.shape[1]} features, got {len(features)}")
        logits = self.weights @ np.asarray(features, dtype=float) + self.bias
        odds = np.exp(logits - logits.max())
        probability = odds / odds.sum()
        best = int(np.argmax(probability))
        return self.labels[best], float(probability[best])


def rule_bits(question: str) -> list[float]:
    """The ten rule features, in RULE_FEATURES order, each 1.0 or 0.0."""
    words = len(question.split())
    understood = query.understand(question)
    bits = (query.SHOW.search(question), query.classify(question) == "history", query.EXPLAIN_WORDS.search(question),
            query.FLOW.search(question), BROAD_QUESTION.search(question), understood.vague,
            query.SPECIFIC.search(question), STARTS_WHO_WHEN.search(question), words <= SHORT_WORDS,
            words >= LONG_WORDS)
    return [1.0 if bit else 0.0 for bit in bits]


def features(question: str, vector: list[float]) -> list[float]:
    """The question embedding followed by the rule bits: what the head was trained on."""
    return [float(x) for x in vector] + rule_bits(question)


def _read(path: Path) -> Head | None:
    try:
        if np is None:
            raise ValueError("numpy is not installed")
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("format") != FORMAT:
            raise ValueError(f"unknown format {data.get('format')!r}")
        if tuple(data.get("labels") or ()) != LABELS or data.get("features") != FEATURES:
            raise ValueError("labels or features differ from this version of the code")
        weights, bias = np.asarray(data["weights"], dtype=float), np.asarray(data["bias"], dtype=float)
        if weights.shape != (len(LABELS), WIDTH) or bias.shape != (len(LABELS),) or not np.isfinite(weights).all() \
                or not np.isfinite(bias).all():
            raise ValueError("weights or bias have the wrong shape or hold a non-number")
        profile = data["embedding_profile"]
        if not isinstance(profile, str) or not profile:
            raise ValueError("no embedding profile")
        return Head(LABELS, weights, bias, profile)
    except Exception as problem:  # a missing, corrupt or foreign file switches the head off; it never breaks answers
        _log.warning("Intent head not used (%s): %s", path.name, problem)
        return None


def load_path(path: Path) -> Head | None:
    """Parse an artifact file (no mode or profile check); cached by path, modified time and size. None if unusable."""
    try:
        info = path.stat()
    except OSError:
        return None
    stamp = (str(path), info.st_mtime_ns, info.st_size)
    if stamp not in _cache:
        for old in [key for key in _cache if key[0] == stamp[0]]:
            del _cache[old]
        _cache[stamp] = _read(path)
    return _cache[stamp]


def load(settings) -> Head | None:
    """The head, or None when the mode is off, the file is missing or unusable, or it was trained on another embedding."""
    if settings.intent_model not in {"shadow", "on"}:
        return None
    head = load_path(ARTIFACT)
    if head is None or head.profile != rag.embedding_profile(settings):
        return None
    return head


def judge(settings, question: str, rules_intent: str, depth: str) -> dict | None:
    """Run the head when enabled. Returns {"mode", "label", "confidence", "agrees"} or None.

    agrees: the head's label equals the rules' direct choice (show->direct_show, history->direct_history),
    or both say the model is needed. Embeds `question` itself, so it works whatever search text the pipeline built.
    """
    head = load(settings)
    if head is None:
        return None
    try:
        label, confidence = head.predict(features(question, rag.embed(question, settings)))
    except Exception:  # an unavailable embedding model leaves the rules in charge
        _log.warning("Intent head skipped: could not embed the question", exc_info=True)
        return None
    rules_label = DIRECT[rules_intent] if rules_intent in DIRECT and query.skips_ai(rules_intent, depth) else "needs_model"
    return {"mode": settings.intent_model, "label": label, "confidence": round(confidence, 4),
            "agrees": label == rules_label}


def macro_f1(truth: list[str], predicted: list[str]) -> float:
    """Unweighted mean of the per-label F1 over the three labels (a label with no true or predicted rows scores 0)."""
    scores = []
    for label in LABELS:
        hit = sum(1 for t, p in zip(truth, predicted) if t == p == label)
        wrong_guess = sum(1 for t, p in zip(truth, predicted) if p == label and t != label)
        missed = sum(1 for t, p in zip(truth, predicted) if t == label and p != label)
        scores.append(2 * hit / (2 * hit + wrong_guess + missed) if hit else 0.0)
    return sum(scores) / len(scores)


def false_skip_rate(truth: list[str], predicted: list[str]) -> float | None:
    """The share of needs_model rows predicted as a no-AI answer. None when there are no needs_model rows."""
    needed = [p for t, p in zip(truth, predicted) if t == "needs_model"]
    return sum(1 for p in needed if p != "needs_model") / len(needed) if needed else None
