"""Checks the colour tokens in app/styles/tokens.css against WCAG 2.2 contrast (standard library only).

Reads the `:root {` block and the `:root[data-theme="dark"] {` block (dark values override light ones; var(--x) is
resolved), then prints PASS or FAIL with the ratio for every pair below, and `FAILURES <n>`.
Exit code 1 when any pair fails.

    python scripts/ui-audit/contrast-tokens.py
"""
import re
import sys
from pathlib import Path

TOKENS = Path(__file__).resolve().parents[2] / "app" / "styles" / "tokens.css"

BACKGROUNDS = ["paper", "surface", "sunken", "hover", "accent-soft"]
CODE_BACKGROUNDS = ["code-bg", "code-mark", "code-toolbar"]
CODE_TEXT = ["tok-plain", "tok-comment", "tok-keyword", "tok-string", "tok-number", "tok-function", "tok-punct", "tok-tag", "code-gutter"]


def text_pairs():
    pairs = [(fg, bg) for fg in ("ink", "ink-2", "muted", "accent") for bg in BACKGROUNDS]
    pairs += [("accent-ink", bg) for bg in ("accent-soft", "surface", "paper", "hover")]
    pairs += [("on-accent", "accent-solid"), ("on-accent", "accent-solid-hover"), ("mark-ink", "mark")]
    for state in ("warn", "danger"):
        pairs += [(state, "surface"), (state, "paper"), (state, f"{state}-soft"), (f"{state}-ink", f"{state}-soft")]
    pairs += [(fg, bg) for fg in CODE_TEXT for bg in CODE_BACKGROUNDS]
    return pairs


def non_text_pairs():
    pairs = [(fg, bg) for fg in ("control-line", "accent") for bg in BACKGROUNDS]
    pairs += [("accent-solid", "surface"), ("accent-solid", "paper"), ("mark-line", "code-bg")]
    return pairs


def block(css, opener):
    """The declarations between `opener {` and its closing brace."""
    start = css.index(opener) + len(opener)
    return css[start:css.index("}", start)]


def declarations(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return dict(re.findall(r"--([a-z0-9-]+)\s*:\s*([^;]+);", text))


def resolve(name, values, seen=()):
    value = values[name].strip()
    match = re.fullmatch(r"var\(--([a-z0-9-]+)\)", value)
    if match:
        if match.group(1) in seen:
            raise ValueError(f"--{name} refers to itself")
        return resolve(match.group(1), values, seen + (name,))
    return value


def rgb(hex_value):
    digits = hex_value.lstrip("#")
    if len(digits) in (3, 4):
        digits = "".join(c * 2 for c in digits)
    return tuple(int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4))  # alpha, if any, is ignored


def luminance(colour):
    def channel(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in colour)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    la, lb = sorted((luminance(rgb(a)), luminance(rgb(b))), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def main():
    css = TOKENS.read_text(encoding="utf-8")
    light = declarations(block(css, ":root {"))
    dark = {**light, **declarations(block(css, ':root[data-theme="dark"] {'))}
    failures = 0
    total = 0
    for theme, values in (("LIGHT", light), ("DARK", dark)):
        print(f"== {theme} ==")
        for kind, pairs, needed in (("text", text_pairs(), 4.5), ("non-text", non_text_pairs(), 3.0)):
            for fg, bg in pairs:
                value = ratio(resolve(fg, values), resolve(bg, values))
                ok = value >= needed
                total += 1
                failures += not ok
                print(f"{'PASS' if ok else 'FAIL'} {value:5.2f} (needs {needed}) {kind}: {fg} on {bg}")
    print(f"PAIRS {total}")
    print(f"FAILURES {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
