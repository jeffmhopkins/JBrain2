#!/usr/bin/env python3
"""American English spelling gate: flags British spellings in the words people read.

The owner asked for American spelling on everything (2026-12-28), so this runs in CI
and fails on a British spelling in prose: docs, prompts and tool text whole, and in
code only comments, prose string literals and JSX text. Identifiers, single-word
string literals, `code spans`, YAML keys and flow lists are left alone, because
those are where stored values and outside contracts live (a `cancelled` status in
the database, `CancelledError`, `aria-labelledby`, a tool's parameter name), and
renaming one breaks data rather than wording.

    python3 scripts/american_spelling.py          # report, exit 1 on any hit
    python3 scripts/american_spelling.py --fix    # rewrite the hits in place

A line that must keep a British spelling (a quoted title, text matched against a
British web page) carries `spelling-ok` anywhere on it. Stdlib only, so the CI job
needs no install.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORDS = Path(__file__).with_name("american_spelling_words.tsv")

# Upstream code we import and patch rather than write (its spelling is upstream's),
# merged migrations (history, never edited), and data files whose words are
# someone else's names (Unicode emoji names, a third-party tool schema).
EXCLUDE = (
    "backend/migrations/",
    "growbot/site/",
    "growbot/patches/",
    "growbot/firmware/",
    "android/keyboard/app/",
    "android/keyboard/futo-swipe/",
    "deploy/patches/",
    "scratchpad/",
    "backend/src/jbrain/schema/defs/",
    "backend/src/jbrain/coder/opencode_tools.json",
    "firmware-c6/components/ui_kit/emoji/",
    "scripts/american_spelling_words.tsv",
    # Samples of outside text (EMR exports) that parsers read as they arrive.
    "backend/tests/fixtures/",
    # Pin the upstream robot app's own words in growbot/site.
    "backend/tests/unit/test_growbot_site.py",
    "backend/tests/unit/test_growbot_camtest.py",
    # Traveller is a British game: its rules text, table keys (`armour`) and the tools
    # the referee calls with them all spell it the book's way.
    "backend/src/jbrain/rpg/",
    "backend/tests/unit/test_rpg_",
    "backend/tests/integration/test_rpg_",
    "frontend/src/rpg/",
    "docs/mocks/traveller/",
    # Hash-pinned to its recorded tool schemas (scripts/coder-record-tools.sh).
    "deploy/coder/shell/shell_mcp.py",
    # The gate's own examples and tests are British on purpose.
    "scripts/american_spelling.py",
    "supervisor/tests/test_american_spelling.py",
    # The Traveller book's own rule and section names.
    "docs/reference/TRAVELLER_RULINGS.md",
)

TICKS_ARE_CODE = {".py", ".c", ".h", ".kt", ".sh", ".yaml", ".yml", ".tool", ".toml", ".prompt"}
PROSE = {".md", ".txt", ".prompt", ".rst"}
YAMLISH = {".yaml", ".yml", ".tool", ".toml"}
LINE_COMMENT = {
    ".py": "#",
    ".sh": "#",
    ".bash": "#",
    ".ts": "//",
    ".tsx": "//",
    ".js": "//",
    ".mjs": "//",
    ".jsx": "//",
    ".c": "//",
    ".h": "//",
    ".cpp": "//",
    ".kt": "//",
    ".kts": "//",
    ".java": "//",
    ".gradle": "//",
    ".scad": "//",
    ".css": "",
}

WORD = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z]+)(?![A-Za-z0-9_])")
STRING = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|`(?:[^`\\]|\\.)*`')
BAD_PREV = set("-.$#@/\\=&`{%")
# Words a person reads or hears even when they are one word: a button's accessible name.
LABEL_ATTR = re.compile(r'\b(?:aria-label|title|placeholder|alt)="([^"]*)"')
CLASS_ATTR = re.compile(r"class(?:Name)?=\\?[\"']([^\"'\\]*)")


def load_words() -> dict[str, str]:
    pairs = {}
    for line in WORDS.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            british, american = line.split("\t")
            pairs[british] = american
    return pairs


def recase(src: str, dst: str) -> str | None:
    if src.islower():
        return dst
    if src[0].isupper() and src[1:].islower():
        return dst[0].upper() + dst[1:]
    return None  # ALL CAPS is a constant far more often than a shouted word


def plain_word(line: str, start: int, end: int, kind: str) -> bool:
    """Whether the word stands as prose rather than as part of a name or a value."""
    prev = line[start - 1] if start else " "
    nxt = line[end] if end < len(line) else " "
    after = line[end + 1] if end + 1 < len(line) else " "
    if prev in BAD_PREV or prev == "|" or nxt in "(=/[{}|":
        return False
    if line[start - 2 : start] == "%(":  # a %-format key
        return False
    if nxt in ".-" and (after.isalnum() or after == "_"):
        return False
    if prev in "\"'" and nxt == prev:
        return False
    if kind == "yaml":
        if nxt == ":" and after in " \n":
            return False
        if "[" in line[:start] and "]" in line[end:]:
            return False
        if re.match(r"^\s*(- )?[A-Za-z_]+:\s*(\S+)\s*$", line):
            return False
        if re.match(r"^\s*- \S+\s*$", line):  # an enum's item in a block list
            return False
    return True


def _prose_in_string(at: int, inner: str) -> list[tuple[int, int]]:
    """A string literal's prose, minus its `{...}` holes (f-strings, `${}` templates)
    and minus a bare class list ("ldot grey"), whose words are CSS names."""
    if not re.search(r"[A-Za-z]{2,}[^\sA-Za-z]* +\S", inner):
        return []
    if re.fullmatch(r"[a-z0-9 _-]+", inner) and any(
        w in CSS_CLASSES for w in inner.split()
    ):
        return []
    spans, start = [], 0
    for hole in re.finditer(r"\{[^{}]*\}", inner):
        spans.append((at + start, at + hole.start()))
        start = hole.end()
    spans.append((at + start, at + len(inner)))
    return spans


def css_classes() -> set[str]:
    """Every class a stylesheet selects, so a class list in a string stays as written."""
    names: set[str] = set()
    for rel in tracked_files():
        if rel.endswith((".css", ".html")):
            text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
            names.update(re.findall(r"\.([a-z][a-z0-9_-]*)", text))
    return names


CSS_CLASSES: set[str] = set()  # filled in main() with the British words styled as classes


def code_spans(lines: list[str], ext: str) -> list[list[tuple[int, int]]]:
    """Per line, the spans that are prose: comments, strings with spaces, JSX text."""
    marker = LINE_COMMENT.get(ext, "")
    in_block = False
    triple = ""
    out = []
    for line in lines:
        spans: list[tuple[int, int]] = []
        i, n = 0, len(line)
        if in_block:
            j = line.find("*/")
            if j < 0:
                out.append([(0, n)])
                continue
            spans.append((0, j))
            i, in_block = j + 2, False
        if triple:
            j = line.find(triple)
            if j < 0:
                out.append([(0, n)])
                continue
            spans.append((0, j))
            i, triple = j + 3, ""
        while i < n:
            if ext == ".py" and line.startswith(('"""', "'''"), i):
                quote = line[i : i + 3]
                j = line.find(quote, i + 3)
                if j < 0:
                    spans.append((i + 3, n))
                    triple = quote
                    break
                spans.append((i + 3, j))
                i = j + 3
                continue
            if ext not in (".py", ".sh", ".bash") and line.startswith("/*", i):
                j = line.find("*/", i + 2)
                if j < 0:
                    spans.append((i, n))
                    in_block = True
                    break
                spans.append((i, j))
                i = j + 2
                continue
            if marker and line.startswith(marker, i):
                spans.append((i, n))
                break
            m = STRING.match(line, i)
            if m:
                spans.extend(_prose_in_string(m.start() + 1, m.group(0)[1:-1]))
                i = m.end()
                continue
            i += 1
        if ext in (".tsx", ".jsx"):
            for m in re.finditer(r">([^<>{}]*[A-Za-z][^<>{}]*)(?:<|$)", line):
                spans.append((m.start(1), m.end(1)))
            text = line.strip()
            if not re.search(r"[<>{}()=;]", text) and re.search(r"\w+ \w+ \w+", text):
                spans.append((0, n))
        out.append(spans)
    return out


def html_spans(lines: list[str]) -> list[list[tuple[int, int]]]:
    script = code_spans(lines, ".js")
    out = []
    in_code = False
    for i, line in enumerate(lines):
        low = line.lower()
        if "<script" in low or "<style" in low:
            in_code = True
        if in_code:
            out.append(script[i])
        else:
            spans = [(m.start(1), m.end(1)) for m in re.finditer(r">([^<>]+)<", line)]
            text = line.strip()
            if text and not any(c in text for c in "<>{;"):
                spans.append((0, len(line)))
            out.append(spans)
        if "</script" in low or "</style" in low:
            in_code = False
    return out


def prose_spans(lines: list[str]) -> list[list[tuple[int, int]]]:
    """A prose file whole, minus fenced code blocks and `code spans`."""
    out: list[list[tuple[int, int]]] = []
    fenced = False
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            out.append([])
            continue
        if fenced:
            out.append([])
            continue
        spans, start = [], 0
        for code in re.finditer(r"`[^`]*`", line):
            spans.append((start, code.start()))
            start = code.end()
        spans.append((start, len(line)))
        out.append(spans)
    return out


def spans_for(lines: list[str], ext: str) -> tuple[str, list[list[tuple[int, int]]]] | None:
    whole = [[(0, len(line))] for line in lines]
    if ext in PROSE:
        return "prose", prose_spans(lines)
    if ext in YAMLISH:
        return "yaml", whole
    if ext == ".json":
        found = [
            [(m.start() + 1, m.end() - 1) for m in STRING.finditer(ln) if " " in m.group(0)]
            for ln in lines
        ]
        return "json", found
    if ext in (".html", ".htm"):
        return "html", html_spans(lines)
    if ext in LINE_COMMENT:
        return "code", code_spans(lines, ext)
    return None


def tracked_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [f for f in out.split("\0") if f and not f.startswith(EXCLUDE)]


def check_file(rel: str, words: dict[str, str], fix: bool) -> Iterator[str]:
    path = ROOT / rel
    ext = os.path.splitext(rel)[1].lower()
    try:
        with path.open(encoding="utf-8", newline="") as fh:
            text = fh.read()
    except (UnicodeDecodeError, OSError):
        return
    lines = text.split("\n")
    shaped = spans_for(lines, ext)
    if shaped is None:
        return
    kind, spans = shaped
    hits: list[str] = []
    fixed = []
    for no, line in enumerate(lines, 1):
        allowed = spans[no - 1]
        labels = [m.span(1) for m in LABEL_ATTR.finditer(line)] if kind == "code" else []
        if not (allowed or labels) or "spelling-ok" in line:
            fixed.append(line)
            continue

        class_attrs = [m.span(1) for m in CLASS_ATTR.finditer(line)]
        if ext in TICKS_ARE_CODE:  # `code` in a comment or docstring names a thing
            class_attrs += [m.span() for m in re.finditer(r"`[^`]*`", line)]

        def swap(m: re.Match[str], line: str = line, allowed=allowed, no: int = no) -> str:
            word = m.group(1)
            american = words.get(word.lower())
            if american is None:
                return word
            label = any(a <= m.start(1) and m.end(1) <= b for a, b in labels)
            if not label and not any(a <= m.start(1) and m.end(1) <= b for a, b in allowed):
                return word
            if any(a <= m.start(1) < b for a, b in class_attrs):
                return word
            new = recase(word, american)
            if new is None or not (label or plain_word(line, m.start(1), m.end(1), kind)):
                return word
            hits.append(f"{rel}:{no}: {word} -> {new}")
            return new

        fixed.append(WORD.sub(swap, line))
    if hits and fix:
        with path.open("w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(fixed))
    yield from hits


def main() -> int:
    fix = "--fix" in sys.argv[1:]
    words = load_words()
    CSS_CLASSES.update(css_classes() & words.keys())
    hits = [h for f in tracked_files() for h in check_file(f, words, fix)]
    for hit in hits:
        print(hit)
    if hits and not fix:
        print(
            f"\n{len(hits)} British spelling(s). Fix with "
            "`python3 scripts/american_spelling.py --fix`, or mark a line that must keep "
            "one with `spelling-ok`.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
