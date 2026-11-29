"""Likely identifiers for a question, found in the branch's own symbols and file names. No model, no network.

"Where is the week claimed?" also searches for claim_week. Off unless DEVHIVE_QUERY_EXPANSION=symbols.
It only ever adds names that already exist in the branch's symbol table or file list, at most MAX_NAMES of
them, and returns nothing when no word of the question matches a part of a name.
"""

import re
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from .models import FileMeta, Symbol
from .query import FILLER
from .rag import STOPWORDS, _stem

MAX_NAMES = 6
MAX_SYMBOLS = 20_000     # above this many names only symbols in files named after a question word are read
MAX_PATH_WORDS = 12
MAX_NAME_CHARS = 64
PREFIX_MIN = 5           # a question word this long also counts (half a point) when a name part starts with it
_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_.:$~]*")


def parts(name: str) -> set[str]:
    """The lower-case words inside a name: snake_case, camelCase, dots and slashes split it; parts under 3 characters go."""
    found: set[str] = set()
    for piece in re.split(r"[^A-Za-z0-9]+", name):
        found.update(word.lower() for word in _WORD.findall(piece))
    return {word for word in found if len(word) >= 3}


def question_stems(question: str) -> set[str]:
    """The stemmed words of the question that say something: no stop words, no filler, letters only."""
    words = {word for word in parts(question) if word.isalpha() and word not in STOPWORDS and word not in FILLER}
    return {_stem(word) for word in words}


def score(name: str, stems: set[str]) -> float:
    """One point for each question word that equals a part of the name, half a point for each long question
    word that a part only starts with."""
    own = parts(name)
    own_stems = {_stem(word) for word in own}
    exact = sum(1 for stem in stems if stem in own_stems)
    prefix = sum(1 for word in own if _stem(word) not in stems
                 and any(len(stem) >= PREFIX_MIN and word.startswith(stem) for stem in stems))
    return exact + 0.5 * prefix


def _usable(name: str) -> bool:
    return 3 <= len(name) <= MAX_NAME_CHARS and _IDENTIFIER.fullmatch(name) is not None


def _in_question(name: str, question: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", question, re.I) is not None


def _candidates(db: Session, repo_id: str, branch: str, stems: set[str]) -> set[str]:
    """Symbol names and file stems of the branch. A branch with a huge symbol table is read through the files
    whose path holds a question word, so the work stays bounded."""
    symbols = select(Symbol.name).where(Symbol.repository_id == repo_id, Symbol.branch == branch)
    files = select(FileMeta.path).where(FileMeta.repository_id == repo_id, FileMeta.branch == branch)
    names = db.execute(symbols.distinct().limit(MAX_SYMBOLS + 1)).scalars().all()
    if len(names) > MAX_SYMBOLS:
        near = sorted(stems)[:MAX_PATH_WORDS]  # letters only (see question_stems), so safe inside a LIKE
        names = db.execute(symbols.where(or_(*[Symbol.path.ilike(f"%{word}%") for word in near])).distinct()
                           .limit(MAX_SYMBOLS)).scalars().all()
        files = files.where(or_(*[FileMeta.path.ilike(f"%{word}%") for word in near]))
    paths = db.execute(files.limit(MAX_SYMBOLS)).scalars().all()
    stems_of_files = {path.rsplit("/", 1)[-1].rsplit(".", 1)[0] for path in paths}
    return {name for name in [*names, *stems_of_files] if _usable(name)}


def expand(db: Session, repo_id: str, branch: str, question: str, limit: int = MAX_NAMES) -> list[str]:
    """Up to `limit` identifiers of this branch that the question's words point at, best first.

    A name scores by how many question words equal a part of it (snake_case and camelCase are split, plurals
    and -ing/-ed endings are folded); only scores of 1 or more count. A name already in the question is not
    returned. Empty when nothing matches, so the question is searched as it was asked.
    """
    stems = question_stems(question)
    if not stems or limit <= 0:
        return []
    scored: dict[str, tuple[float, str]] = {}
    for name in _candidates(db, repo_id, branch, stems):
        value = score(name, stems)
        if value >= 1 and not _in_question(name, question):
            known = scored.get(name.lower())
            if known is None or (-value, len(name), name) < (-known[0], len(known[1]), known[1]):
                scored[name.lower()] = (value, name)
    ranked = sorted(scored.values(), key=lambda item: (-item[0], len(item[1]), item[1]))
    return [name for _, name in ranked[:limit]]
