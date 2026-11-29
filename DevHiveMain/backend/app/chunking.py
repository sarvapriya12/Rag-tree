"""Split source files into line-addressed chunks that follow definition boundaries.

A chunk's text is always exactly lines start_line..end_line of the file, so a file can be rebuilt from
its chunks. Everything else about a chunk (its name, the signature of the definition it continues, whether
it is only a licence banner or imports) is carried beside the text, never inside it.
"""

import re
from dataclasses import dataclass


TARGET_LINES = 25
MAX_CHARS = 900
OVERLAP = 3
MIN_DEFINITION_LINES = 6  # a new definition starts a chunk once the current one has this many lines
# Hard limits when no definition or blank line offers a better break. Kept near the target so the
# embedding (about 256 tokens) still sees most of the chunk.
MAX_LINES = TARGET_LINES * 3 // 2
HARD_CHARS = MAX_CHARS * 3 // 2
SIGNATURE_CHARS = 160
PURPOSE_CHARS = 140

# A definition start at column 0 (or an access-free indented method head for classes
# in languages that nest them). The captured group is the symbol name.
_C_FUNC = re.compile(r"^(?:[A-Za-z_][\w:<>,\s\*&~]*?[\s\*&])?((?:[A-Za-z_]\w*::)*~?[A-Za-z_]\w*)\s*\([^;{]*$")
_C_TYPE = re.compile(r"^\s*(?:template\s*<.*>\s*)?(?:class|struct|namespace|enum|union)\s+([A-Za-z_]\w*)")
_OBJC = re.compile(r"^\s*(?:@implementation|@interface|@protocol)\s+([A-Za-z_]\w*)|^[-+]\s*\([^)]*\)\s*([A-Za-z_]\w*)")
_PY = re.compile(r"^(\s*)(?:async\s+)?(def|class)\s+([A-Za-z_]\w*)")
_JS = re.compile(r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\*?|class|interface|type|const|enum)\s+([A-Za-z_$][\w$]*)")
_JAVA = re.compile(r"^\s{0,4}(?:public|private|protected|static|final|abstract|synchronized|\s)*"
                   r"(?:class|interface|enum)\s+([A-Za-z_]\w*)|^\s{1,4}(?:public|private|protected|static|final|synchronized|\s)+"
                   r"[\w<>\[\],\s]+\s+([A-Za-z_]\w*)\s*\([^;]*$")
_GO = re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*[(\[]|^type\s+([A-Za-z_]\w*)\s+(?:struct|interface)\b")
_RUST = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:(?:async|unsafe|const|extern)\s+)*fn\s+([A-Za-z_]\w*)|"
                   r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|mod)\s+([A-Za-z_]\w*)|"
                   r"^impl(?:<[^>]*>)?\s+(?:[\w:<>]+\s+for\s+)?([A-Za-z_]\w*)")
_RUBY = re.compile(r"^\s*def\s+(?:self\.)?([A-Za-z_]\w*[?!]?)|^\s*(?:class|module)\s+([A-Z]\w*)")
_PHP = re.compile(r"^\s*(?:(?:public|private|protected|static|abstract|final)\s+)*function\s+&?([A-Za-z_]\w*)|"
                  r"^\s*(?:abstract\s+|final\s+)?(?:class|interface|trait)\s+([A-Za-z_]\w*)")
_SWIFT = re.compile(r"^\s*(?:(?:public|private|internal|fileprivate|open|static|final|override|mutating)\s+)*"
                    r"(?:func|class|struct|enum|protocol|extension)\s+([A-Za-z_]\w*)")
_MD = re.compile(r"^#{1,4}\s+(.+?)\s*#*\s*$")
_NOT_DEF = {"if", "for", "while", "switch", "return", "else", "catch", "sizeof", "do", "case", "defined"}
_CLASSLIKE = re.compile(r"\b(class|struct|enum|interface|trait|protocol|extension|namespace|module|union|impl|"
                        r"@implementation|@interface|@protocol|type)\b")

C_SUFFIXES = (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx")
OBJC_SUFFIXES = (".m", ".mm")
# Lines that belong to the definition below them: its doc comment and decorators.
_ATTACHED = re.compile(r"^\s*(?://|/\*|\*|@|#(?!include|import|define|pragma|if|endif|else|undef))")
_LICENCE = re.compile(r"licen[sc]e|copyright|all rights reserved|permission is hereby|warranty|spdx|redistribut", re.I)
_IMPORT_LINE = re.compile(r"^\s*(?:#\s*(?:include|import)\b|import\b|from\s+\S+\s+import\b|using\b|package\b|use\b|"
                          r"require\b|const\s+\w+\s*=\s*require\b|extern\s+crate\b)")


@dataclass(frozen=True)
class Chunk:
    start_line: int
    end_line: int
    symbol: str | None
    text: str
    # When the chunk begins inside a definition (a long function split across chunks), that definition's
    # head line, so a reader of this chunk alone still sees what it belongs to.
    signature: str | None = None
    # Only a licence banner or import lines: little to say about what the code does.
    boilerplate: bool = False


@dataclass(frozen=True)
class Definition:
    name: str
    kind: str  # "class", "function" or "heading"
    start_line: int
    end_line: int


def _symbol(path: str, line: str) -> str | None:
    lower = path.lower()
    if lower.endswith((".md", ".markdown")):
        match = _MD.match(line)
        return match.group(1)[:80] if match else None
    if not line.strip() or line.lstrip().startswith(("//", "/*", "*", "#", "--")) and not lower.endswith(".py"):
        return None
    if lower.endswith(".py"):
        match = _PY.match(line)
        return match.group(3) if match else None
    if lower.endswith(OBJC_SUFFIXES):
        match = _OBJC.match(line)
        if match:
            return match.group(1) or match.group(2)
    if lower.endswith(C_SUFFIXES + OBJC_SUFFIXES):
        match = _C_TYPE.match(line)
        if match:
            return match.group(1)
        # Function heads start in column 0 and are not statements.
        if line[:1].isspace() or line.rstrip().endswith(";"):
            return None
        match = _C_FUNC.match(line)
        if match and match.group(1).split("::")[-1] not in _NOT_DEF:
            return match.group(1)
        return None
    if lower.endswith((".java", ".kt", ".cs")):
        match = _JAVA.match(line)
        if match:
            return match.group(1) or match.group(2)
        return None
    if lower.endswith((".ts", ".tsx", ".js", ".jsx")):
        match = _JS.match(line)
        return match.group(1) if match else None
    for suffix, pattern in ((".go", _GO), (".rs", _RUST), (".rb", _RUBY), (".php", _PHP), (".swift", _SWIFT)):
        if lower.endswith(suffix):
            match = pattern.match(line)
            return next((g for g in match.groups() if g), None) if match else None
    return None


def _indent(line: str) -> int:
    return len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())


def _python_symbols(lines: list[str]) -> list[str | None]:
    """Python definitions, with methods named Class.method and nested helper functions left unnamed."""
    symbols: list[str | None] = [None] * len(lines)
    stack: list[tuple[int, str, str]] = []  # (indent, name, "def" or "class")
    for number, line in enumerate(lines):
        match = _PY.match(line)
        if not match:
            continue
        indent, keyword, name = _indent(line), match.group(2), match.group(3)
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if keyword == "def" and stack and stack[-1][2] == "def":
            continue  # a function defined inside a function belongs to its parent
        symbols[number] = ".".join([n for _, n, kind in stack if kind == "class"] + [name])
        stack.append((indent, name, keyword))
    return symbols


def _symbols_for(path: str, lines: list[str]) -> list[str | None]:
    return _python_symbols(lines) if path.lower().endswith(".py") else [_symbol(path, line) for line in lines]


def _attached_start(path: str, lines: list[str], number: int) -> int:
    """First line of the comment block and decorators directly above a definition (no blank line between)."""
    if path.lower().endswith((".md", ".markdown")):
        return number
    start = number
    while start > 0 and lines[start - 1].strip() and _ATTACHED.match(lines[start - 1]):
        start -= 1
    return start


def _comment_text(line: str) -> str:
    return re.sub(r"^\s*(?:///?|/\*+|\*+/?|#+|--|\"\"\"|''')\s?", "", line).rstrip("*/ \t").strip()


def is_boilerplate(text: str) -> bool:
    """True for a chunk that is only a licence/comment banner or only import lines (three or more)."""
    body = [line for line in text.splitlines() if line.strip()]
    if not body:
        return True
    if all(_IMPORT_LINE.match(line) for line in body):
        return len(body) >= 3
    if all(_ATTACHED.match(line) or not line.strip() for line in body):
        return bool(_LICENCE.search(text))
    return False


def file_purpose(path: str, text: str) -> str | None:
    """One line saying what the file is for, taken from its own words: the first comment or docstring block
    that is not a licence banner, or the first heading or sentence of a document. None when it says nothing."""
    lines = text.splitlines()[:80]
    if path.lower().endswith((".md", ".markdown", ".txt", ".rst")):
        for line in lines:
            cleaned = re.sub(r"^[#=\-\*\s]+", "", line).strip()
            if len(cleaned) >= 8 and not _LICENCE.search(cleaned):
                return cleaned[:PURPOSE_CHARS]
        return None
    python = path.lower().endswith(".py")
    blocks: list[list[str]] = []
    current: list[str] = []
    quote = ""  # the triple quote that opened a docstring we are still inside
    for line in lines:
        stripped = line.strip()
        if python and (quote or stripped.startswith(('"""', "'''"))):
            marker = quote or stripped[:3]
            body = stripped[3:] if not quote else stripped
            closed = marker in body
            part = re.sub(r"[\"']{3}.*$", "", body).strip()
            if part:
                current.append(part)
            quote = "" if closed else marker
            if closed and current:
                blocks.append(current)
                current = []
            continue
        if stripped and not stripped.startswith("#!") and _ATTACHED.match(line):
            cleaned = _comment_text(line)
            if cleaned and not re.fullmatch(r"[\W_]+", cleaned):
                current.append(cleaned)
            continue
        if current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    for block in blocks:
        joined = " ".join(block)
        if _LICENCE.search(joined):
            continue
        sentence = re.split(r"(?<=[.!?])\s", joined.strip(), maxsplit=1)[0]
        if len(sentence) >= 8:
            return sentence[:PURPOSE_CHARS]
    return None


def definitions(path: str, text: str) -> list[Definition]:
    """Every named definition with its line range (a definition ends where the next one at the same or a
    shallower indent begins). Feeds the symbol table that answers "where is X" without any search."""
    lines = text.splitlines()
    symbols = _symbols_for(path, lines)
    heading = path.lower().endswith((".md", ".markdown"))
    found = [number for number, name in enumerate(symbols) if name]
    result = []
    for place, number in enumerate(found):
        if heading:
            level = len(re.match(r"#+", lines[number]).group(0))
            stop = next((n for n in found[place + 1:] if len(re.match(r"#+", lines[n]).group(0)) <= level), len(lines))
        else:
            indent = _indent(lines[number])
            stop = next((n for n in found[place + 1:] if _indent(lines[n]) <= indent), len(lines))
        end = stop
        while end > number + 1 and not lines[end - 1].strip():
            end -= 1
        kind = "heading" if heading else ("class" if _CLASSLIKE.search(lines[number]) else "function")
        result.append(Definition(symbols[number], kind, number + 1, end))
    return result


def chunk_source(path: str, text: str) -> list[Chunk]:
    """Return chunks whose text is exactly lines start_line..end_line of the file.

    Chunks prefer to start at a definition (including the comment and decorators above it), stay near
    TARGET_LINES lines and MAX_CHARS characters, and repeat OVERLAP lines of context between neighbours.
    A chunk that starts inside a long definition records that definition's head line as its signature.
    """
    lines = text.splitlines()
    if not lines:
        return []
    symbols = _symbols_for(path, lines)
    total = len(lines)
    breaks = [False] * (total + 1)
    for number, name in enumerate(symbols):
        if name:
            breaks[_attached_start(path, lines, number)] = True
    chunks: list[Chunk] = []
    start = 0
    while start < total:
        end = start
        size = 0
        # Grow until the target is reached, then stop at the next definition or blank line.
        while end < total:
            size += len(lines[end]) + 1
            end += 1
            if end >= total:
                break
            long_enough = end - start >= TARGET_LINES or size >= MAX_CHARS
            if end - start >= MIN_DEFINITION_LINES and breaks[end] and (size >= MAX_CHARS // 3 or long_enough):
                break
            if long_enough and not lines[end].strip():
                break
            if end - start >= MAX_LINES or size >= HARD_CHARS:
                break
        body = "\n".join(lines[start:end])
        # Name the chunk by its first definition, else the nearest one above it.
        first = next((n for n in range(start, end) if symbols[n]), None)
        signature = None
        if first is not None:
            name = symbols[first]
        else:
            earlier = next((n for n in range(start - 1, -1, -1) if symbols[n]), None)
            name = symbols[earlier] if earlier is not None else None
            if earlier is not None:
                signature = " ".join(lines[earlier].split())[:SIGNATURE_CHARS]
        chunks.append(Chunk(start + 1, end, name, body, signature, is_boilerplate(body)))
        if end >= total:
            break
        start = max(end - OVERLAP, start + 1)
    return chunks


CONTINUATION_MARKER = " (cont.) - "


def header_label(chunk: "Chunk") -> str:
    """The text after the path in a stored chunk's first line: ' :: name', plus the signature of the
    definition a continuation chunk belongs to. The first line is metadata; the lines below it are the code."""
    label = f" :: {chunk.symbol}" if chunk.symbol else ""
    if chunk.signature:
        label += f"{CONTINUATION_MARKER}{chunk.signature}"
    return label


def chunk_signature(body: str) -> str | None:
    """The definition head a continuation chunk belongs to, read back from its stored first line."""
    header = body.split("\n", 1)[0]
    return header.split(CONTINUATION_MARKER, 1)[1] if CONTINUATION_MARKER in header else None
