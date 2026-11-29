"""Second-stage ranking with a local cross-encoder.

Search ranks by fusing keyword and embedding scores. A cross-encoder reads the question and one chunk
together, which separates "mentions the word" from "answers the question". It is free and runs on the
CPU, but it needs a model download, so it is off until DEVHIVE_RERANK_MODEL names one
(for example cross-encoder/ms-marco-MiniLM-L-6-v2). If the model cannot load, ranking is left as it was.
"""

import logging
from functools import lru_cache
from .config import Settings
from .rag import _vector_id

SEARCH_WEIGHT = 0.35  # the search score (keywords, symbols, embeddings), already scaled 0..1
MODEL_WEIGHT = 0.65   # the cross-encoder's score, scaled 0..1 over the chunks it read
CHUNK_CHARS = 2400
_FAILED: set[str] = set()


@lru_cache(maxsize=2)
def _load(name: str, max_length: int = 1024):
    from sentence_transformers import CrossEncoder
    try:
        return CrossEncoder(name, max_length=max_length, trust_remote_code=True)
    except TypeError:
        return CrossEncoder(name, max_length=max_length)


def get_model(settings: Settings):
    """The cross-encoder, or None when none is configured or it cannot be loaded (logged once)."""
    name = settings.rerank_model
    if not name or name in _FAILED:
        return None
    try:
        return _load(name, settings.rerank_max_length)
    except Exception:  # missing package, offline cache miss, bad name: ranking must still work
        _FAILED.add(name)
        logging.getLogger("devhive").warning("Reranker %s could not be loaded; continuing without it", name, exc_info=True)
        return None


def loaded(settings: Settings) -> bool:
    """Whether the configured cross-encoder is in memory now. Never loads it and never imports the model library."""
    name = settings.rerank_model
    return bool(name) and name not in _FAILED and _load.cache_info().currsize > 0


def rerank(question: str, ranked: list, scores: dict[int, float], settings: Settings, model=None) -> list:
    """Reorder the best `rerank_top` chunks by blending the search score with the cross-encoder's.

    The blend (40% search, 60% model, both scaled 0..1) lets a clearly better answer overtake the search
    order while exact symbol and filename matches still count, since a model that has never seen this
    codebase can be wrong. `scores` is updated in place so folder relevance follows the new order; chunks
    below the cut keep their order and score below every reranked one.
    """
    model = model or get_model(settings)
    head = ranked[:max(2, settings.rerank_top)]
    if model is None or len(head) < 2:
        return ranked
    try:
        raw = model.predict([(question, chunk.body[:CHUNK_CHARS]) for chunk in head])
    except Exception:
        logging.getLogger("devhive").warning("Reranking failed; keeping the search order", exc_info=True)
        return ranked
    low, high = min(float(v) for v in raw), max(float(v) for v in raw)
    span = (high - low) or 1.0
    blended = [SEARCH_WEIGHT * scores.get(_vector_id(chunk), 0.0) + MODEL_WEIGHT * (float(raw[i]) - low) / span
               for i, chunk in enumerate(head)]
    order = sorted(range(len(head)), key=lambda i: (-blended[i], i))
    top = blended[order[0]] or 1.0
    floor = 1.0
    for index in order:
        value = round(blended[index] / top, 4)
        scores[_vector_id(head[index])] = value
        floor = min(floor, value)
    tail = ranked[len(head):]
    for chunk in tail:  # keep the tail strictly below the reranked head
        key = _vector_id(chunk)
        scores[key] = round(scores.get(key, 0.0) * floor * 0.99, 4)
    return [head[i] for i in order] + tail
