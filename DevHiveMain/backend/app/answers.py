"""Answers built straight from the index, with no AI: verbatim code and commit history.

Used for questions that only ask to be shown something ("where is X", "show me the snippet") or who/when.
The text is quoted from the retrieved evidence, so it cannot be wrong about what the code says.
"""

FENCE_LANG = {".py": "python", ".ts": "ts", ".tsx": "tsx", ".js": "js", ".jsx": "jsx", ".cpp": "cpp", ".cc": "cpp",
              ".c": "c", ".h": "cpp", ".hpp": "cpp", ".java": "java", ".kt": "kotlin", ".go": "go", ".rs": "rust",
              ".rb": "ruby", ".cs": "csharp", ".m": "objectivec", ".mm": "objectivec", ".swift": "swift",
              ".php": "php", ".sql": "sql", ".json": "json", ".yml": "yaml", ".yaml": "yaml", ".md": "markdown",
              ".sh": "bash", ".css": "css", ".html": "html"}
MAX_CODE_CHARS = 2500


def _language(path: str) -> str:
    dot = path.rfind(".")
    return FENCE_LANG.get(path[dot:].lower(), "") if dot != -1 else ""


def _place(row: dict) -> str:
    place = f"`{row['path']}`" + (f" · `{row['symbol']}`" if row.get("symbol") else "")
    if row.get("start_line"):
        place += f" · lines {row['start_line']}-{row.get('end_line') or row['start_line']}"
    if row.get("signature"):  # the excerpt starts inside a long definition: say which one
        place += f" · inside `{row['signature']}`"
    return place


def show_answer(branch: str, files: list[dict], limit: int = 3) -> str:
    """The best matching code, verbatim, one block per file, best first. Empty when there is no code."""
    blocks, seen = [], set()
    for row in sorted(files, key=lambda item: -(item.get("score") or 0.0)):
        if row["path"] in seen:
            continue
        code = str(row.get("excerpt") or row.get("code") or "").rstrip()[:MAX_CODE_CHARS]
        if not code:
            continue
        seen.add(row["path"])
        fence = "````" if "```" in code else "```"
        link = f" · [GitHub]({row['github_url']})" if row.get("github_url") else ""
        blocks.append(f"**{_place(row)}**{link}\n{fence}{_language(row['path'])}\n{code}\n{fence}")
        if len(blocks) >= limit:
            break
    if not blocks:
        return ""
    return f"Closest match{'es' if len(blocks) > 1 else ''} on `{branch}`:\n\n" + "\n\n".join(blocks)


def history_answer(branch: str, files: list[dict], team: list[dict] | None, per_file: int = 5) -> str:
    """Who changed the matching files and when, from imported commits. Empty when the index has no history."""
    parts, seen = [], set()
    for row in sorted(files, key=lambda item: -(item.get("score") or 0.0)):
        if row["path"] in seen or len(seen) >= 2:
            continue
        seen.add(row["path"])
        history = row.get("history") or []
        if not history:
            continue
        lines = [f"- `{str(change.get('sha', ''))[:7]}` {str(change.get('message') or '').splitlines()[0][:110] if change.get('message') else ''}"
                 f" — {change.get('author', 'unknown')}, {str(change.get('committed_at') or '')[:10]}"
                 f" (+{change.get('additions', 0)}/-{change.get('deletions', 0)})" for change in history[:per_file]]
        block = f"**Changes to {_place(row)}** (newest first):\n" + "\n".join(lines)
        people = row.get("contributors") or []
        if people:
            block += "\n\n**Contributors to this file:** " + ", ".join(f"{p['person']} ({p['commits']})" for p in people[:6])
        parts.append(block)
    if team:
        parts.append(f"**People on `{branch}` in this scope:** " + "; ".join(
            f"{p['person']} — {p['commits']} commits ({str(p.get('first_at') or '')[:10]} to {str(p.get('last_at') or '')[:10]})"
            for p in team[:6]))
    return "\n\n".join(parts)
