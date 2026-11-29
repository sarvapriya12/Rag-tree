"""Understanding a question before any search or AI call.

Rules only, no model: what kind of question it is, whether it is too vague to search with, and what
words like "this" or "its code" refer to. The kind decides how it is answered (some questions need no
AI at all); the search text is what retrieval ranks with, while the model still sees the original question.
"""

import re
from dataclasses import dataclass
from .rag import STOPWORDS
from .retrieval import BROAD_QUESTION

INTENTS = ("show", "history", "overview", "explain")
SHOW = re.compile(r"^\s*(please\s+|can you\s+|could you\s+)?(show|display|print|open|find|locate|where|list|"
                  r"which\s+(file|function|class|method|module)|give\s+me|get\s+me)\b", re.I)
EXPLAIN_WORDS = re.compile(r"\b(how|why|explain|works?|working|what\s+(does|is|are|happens)|describe|summar\w*|"
                           r"understand|purpose|differ\w*|compare|walk\s*through|responsible)\b", re.I)
FLOW = re.compile(r"\b(flow|pipeline|end[- ]to[- ]end|lifecycle|sequence|call\s+chain|interacts?|"
                  r"calls?\s+which|depends?\s+on)\b", re.I)
HISTORY_VERB = (r"(changed|change|changes|wrote|written|added|removed|deleted|introduced|touched|authored|"
                r"committed|modified|edited|renamed|refactored|last\s+(changed|touched|edited|modified))")
# "who/when" is a history question only with a history verb: "who changed X", "when was X added".
HISTORY_START = re.compile(rf"^\s*(who|when)\b.*\b{HISTORY_VERB}\b", re.I)
# These are about how the code behaves, not about its history: "who calls X", "when does the job run".
NOT_HISTORY = re.compile(r"^\s*(who\s+(calls|uses|imports|owns|handles|creates|reads|depends|triggers|invokes)\b"
                         r"|when\s+(does|do|is|are|will|should|can)\b)", re.I)
HISTORY_WORDS = re.compile(r"\b(contributors?|authors?|commit\s+history|git\s+history|blame|last\s+changed|"
                           r"changelog|recent\s+(changes|commits)|who\s+(wrote|changed|added|worked))\b", re.I)
HISTORY_WHY = re.compile(r"\bwhy\b.*\b(changed|added|removed|introduced|written|wrote|created|deleted)\b", re.I)
DEICTIC = re.compile(r"\b(this|that|it|its|these|those|them|snippet|above|previous|same)\b", re.I)
# Names that point at a specific thing: camelCase, snake_case, file names and paths.
SPECIFIC = re.compile(r"[a-z][A-Za-z0-9]*[A-Z]\w*|\w+_\w+|\w+\.\w{1,5}\b|/")
FILLER = frozenset("""tell show give me about this that these those it its code snippet thing things everything anything
please can could you would let know see look folder file files project repo repository branch here there
what is are the of to and do does a an in on for with""".split())
MAX_REWRITE_CHARS = 200

REWRITE_SYSTEM = (
    "You help search a code repository. Reply with ONE line of 8 to 20 words: likely identifiers (function, "
    "class and file names) and technical terms that code answering the question would contain. "
    "No sentences, no quotes, no explanation."
)


@dataclass(frozen=True)
class Understanding:
    intent: str          # one of INTENTS
    search_text: str     # what retrieval ranks with (the question, plus what "it" refers to)
    vague: bool          # nothing specific to search for: describe what is in scope instead
    followup: bool       # the question leans on an earlier answer ("its code", "the snippet")


def _content_words(question: str) -> list[str]:
    return [word for word in re.findall(r"[a-z_][a-z0-9_]*", question.lower())
            if word not in FILLER and word not in STOPWORDS]


def classify(question: str) -> str:
    """The kind of question. History is strict (who/when with a history verb, contributors, commit history) so
    "how does commit hashing work" or "who calls parse" is not mistaken for one. Flow questions are explain
    questions; FLOW only stops them being treated as "show"."""
    explain = bool(EXPLAIN_WORDS.search(question))
    history = not NOT_HISTORY.search(question) and bool(
        HISTORY_START.search(question) or HISTORY_WHY.search(question) or (HISTORY_WORDS.search(question) and not explain))
    if history:
        return "history"
    if BROAD_QUESTION.search(question):
        return "overview"
    if SHOW.search(question) and not explain and not FLOW.search(question):
        return "show"
    return "explain"


def understand(question: str, context_paths: list[str] | None = None) -> Understanding:
    """Classify the question and resolve "this"/"it" using the files of the previous answer.

    Context only enriches the search text; it never changes which folders the answer may use. That is
    the scope's job alone.
    """
    context = [path for path in (context_paths or []) if path][:4]
    words = question.split()
    followup = bool(DEICTIC.search(question)) and len(words) <= 9 and not SPECIFIC.search(question)
    # "show me the snippet" is empty on its own, but after an answer it points at that answer's files.
    vague = not _content_words(question) and not (followup and context)
    search = question
    if followup and context:
        names = " ".join(re.sub(r"\.\w+$", "", path.rsplit("/", 1)[-1]) for path in context)
        search = f"{question} {names}"
    intent = "overview" if vague else classify(question)
    return Understanding(intent=intent, search_text=search, vague=vague, followup=followup)


def skips_ai(intent: str, depth: str) -> bool:
    """Show-me and who/when questions at Low and Medium are answered from the index alone. A person who asks
    for High or Very high wants the depth, so those still go to the model."""
    return intent in {"show", "history"} and depth in {"low", "medium"}


def rewrite(plan, question: str) -> str:
    """Ask the fast model for identifiers and terms the answering code probably contains.

    Added to the search text so a plain-language question can find code that shares none of its words.
    Returns "" when no provider can help; retrieval then simply uses the question.
    """
    text, status = plan.ask("rewrite", REWRITE_SYSTEM, f"Question: {question[:300]}", 80, "low", 6)
    if not text:
        return ""
    line = re.sub(r"[^\w\s./-]", " ", text.splitlines()[0])
    return re.sub(r"\s+", " ", line).strip()[:MAX_REWRITE_CHARS]
