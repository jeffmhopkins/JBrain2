"""A widget's research helper: the declaration, the fill's shape, and what the widget's code reads
(WIDGET_HELPERS_PLAN.md §3, W2b).

A widget may declare one `research` block, approved with its sources: what the helper looks for
(`brief`, a few starting `queries`) and the exact shape it hands back (`fields`, `rows`). On the
widget's schedule a research sub-agent searches and reads the web for it; one tool-less call then
fills the declared shape from what it found, and the box checks every value: types, lengths and
counts, each string normalized with control, bidi and zero-width characters and anything naming a
site removed, and each row citing a page the run itself reached (the box writes that page's host,
never the model). The widget's code reads the result as one more file beside its sources, so its
runs stay LLM-free: the helper fills the tank and the run reads it.

W2b builds `agent` mode only, in `general` chats (the owner's default there, 2026-12-30). A
health, finance or location widget gets `fixed` mode in W3, so a block in such a chat is refused
until then rather than run with a searching model inside the firewall.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final
from urllib.parse import urlsplit

from jbrain.agent.url_provenance import names_a_site

MODES: Final = ("agent", "fixed")
MAX_HELPERS: Final = 8
MAX_QUERIES: Final = 3
QUERY_CHARS: Final = 120
BRIEF_CHARS: Final = 400
MAX_FIELDS: Final = 12
MAX_ROWS: Final = 25
STRING_MAX: Final = 300
DEFAULT_STRING_MAX: Final = 120
# A `text` field is a write-up (a summary, an outlook) where a `string` is a label: 300 characters
# held nothing the owner would read as one (owner, 2027-01-02).
TEXT_MAX: Final = 4_000
DEFAULT_TEXT_MAX: Final = 2_000
MAX_TEXT_FIELDS: Final = 2
# Every write-up of a fill together, rows times their `max`: what one fill call can write as JSON
# within its output budget (widgethelper.FILL_TEXT_MAX_TOKENS), so a block past it is refused at
# the save rather than cut mid-JSON on every run.
TEXT_BUDGET: Final = 24_000
MAX_ENUM: Final = 12
ENUM_CHARS: Final = 40
NOTE_CHARS: Final = 300
MAX_AGE_H: Final = 72
DEFAULT_AGE_H: Final = 24
# The pages a fill may cite: the run's own web reach, numbered, at most this many.
MAX_PAGES: Final = 40
# The helper's run: the loop's step cap for its persona, and a wall clock.
MAX_STEPS: Final = 10
MAX_COST_TOKENS: Final = 200_000
WALL_SECONDS: Final = 360
# The owner's Update now, at most this often per widget.
UPDATE_EVERY: Final = timedelta(minutes=15)
FILL_REASONING_CHARS: Final = 8_000
TYPES: Final = ("string", "text", "number", "integer", "boolean", "enum")

_KEY_RE: Final = re.compile(r"[a-z][a-z0-9_]{0,23}")
_NAME_RE: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,40}\.json")
# Keys the box writes on each row itself.
_RESERVED: Final = frozenset({"src", "source"})
_WEB_TOOLS: Final = frozenset({"web_search", "web_fetch", "news"})


class ResearchError(ValueError):
    """A block that can't be kept, in words the model can fix it from."""


class FillError(ValueError):
    """A fill the box refuses: a wrong type, a missing field, a row citing a page it never read."""


@dataclass(frozen=True)
class Field:
    key: str
    type: str
    max: int = DEFAULT_STRING_MAX
    values: tuple[str, ...] = ()

    def stored(self) -> dict[str, Any]:
        out: dict[str, Any] = {"key": self.key, "type": self.type}
        if self.type in ("string", "text"):
            out["max"] = self.max
        if self.type == "enum":
            out["values"] = list(self.values)
        return out


@dataclass(frozen=True)
class Research:
    name: str
    brief: str
    fields: tuple[Field, ...]
    queries: tuple[str, ...] = ()
    rows: int = 5
    max_age_h: int = DEFAULT_AGE_H
    mode: str = "agent"

    def stored(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mode": self.mode,
            "queries": list(self.queries),
            "brief": self.brief,
            "fields": [f.stored() for f in self.fields],
            "rows": self.rows,
            "max_age_h": self.max_age_h,
        }

    def words(self) -> str:
        """The block as Dave and the approval card read it."""
        shape = ", ".join(f.key for f in self.fields)
        return f"{self.rows} rows of ({shape}) into {self.name}: {self.brief}"


def _line(raw: object, limit: int) -> str:
    # Stripped after the cut, so a stored block parses back to itself.
    return " ".join(str(raw or "").split())[:limit].rstrip()


def _plain(text: str, what: str) -> str:
    """`text` as the owner read it on the card, or refused: a character the card draws as
    nothing (a control, a bidi or zero-width mark, a tag letter, an unassigned or private one)
    could carry words the helper reads and the owner never saw, so it is refused, not dropped."""
    for ch in text:
        if unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cn", "Cs"):
            raise ResearchError(f"{what} must be plain text, with no hidden characters.")
    return text


def _field(raw: object) -> Field:
    if not isinstance(raw, Mapping):
        raise ResearchError('each field is an object like {"key": "headline", "type": "string"}.')
    key = str(raw.get("key") or "").strip()
    if not _KEY_RE.fullmatch(key) or key in _RESERVED:
        raise ResearchError(
            f"field key {key!r} must be lowercase letters, digits and _ (24 at most), not src."
        )
    kind = str(raw.get("type") or "").strip().lower()
    if kind not in TYPES:
        raise ResearchError(f"field {key}'s type must be one of {', '.join(TYPES)}.")
    if kind == "string":
        cap = raw.get("max", DEFAULT_STRING_MAX)
        if isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= STRING_MAX:
            raise ResearchError(f"field {key}'s max is 1 to {STRING_MAX} characters.")
        return Field(key, kind, max=cap)
    if kind == "text":
        cap = raw.get("max", DEFAULT_TEXT_MAX)
        if isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= TEXT_MAX:
            raise ResearchError(f"field {key}'s max is 1 to {TEXT_MAX} characters.")
        return Field(key, kind, max=cap)
    if kind == "enum":
        given = raw.get("values")
        values = tuple(dict.fromkeys(_line(v, ENUM_CHARS) for v in given or () if _line(v, 1)))
        if not isinstance(given, list) or not 2 <= len(values) <= MAX_ENUM:
            raise ResearchError(f"field {key} needs 2 to {MAX_ENUM} values.")
        for v in values:
            _plain(v, f"field {key}'s values")
        if any(_sitey(w) for v in values for w in v.split()):
            raise ResearchError(f"field {key}'s values must name no site.")
        return Field(key, kind, values=values)
    return Field(key, kind)


def parse(raw: object, *, domain: str) -> Research:
    """A block from a save. A `general` chat's widget gets `agent` by default; every other
    domain gets only `fixed`, whose approved queries are the only words that leave the box."""
    if not isinstance(raw, Mapping):
        raise ResearchError("research is an object: name, brief, fields, and optional queries.")
    general = domain == "general"
    mode = str(raw.get("mode") or ("agent" if general else "fixed")).strip().lower()
    if mode not in MODES:
        raise ResearchError("research mode is agent or fixed.")
    if mode == "agent" and not general:
        raise ResearchError(
            "a health, finance or location widget's helper is mode fixed: the box runs only the"
            " queries the owner approves word for word, and no model picks what to search."
        )
    name = str(raw.get("name") or "").strip().lower()
    if not _NAME_RE.fullmatch(name) or name in ("meta.json", "controls.json", "widget.json"):
        raise ResearchError(
            'research name is the file the code reads, like "outlook.json" (letters, digits, - and'
            " _, ending .json)."
        )
    brief = _line(raw.get("brief"), BRIEF_CHARS + 1)
    if not brief or len(brief) > BRIEF_CHARS:
        raise ResearchError(f"research needs a brief of 1 to {BRIEF_CHARS} characters.")
    given = raw.get("queries") or []
    if not isinstance(given, list) or len(given) > MAX_QUERIES:
        raise ResearchError(f"research takes up to {MAX_QUERIES} starting queries.")
    queries = tuple(dict.fromkeys(_line(q, QUERY_CHARS) for q in given if _line(q, 1)))
    if mode == "fixed" and not queries:
        raise ResearchError("a fixed helper needs 1 to 3 queries: they are all it searches.")
    _plain(brief, "research's brief")
    for q in queries:
        _plain(q, "a research query")
    # The frame reads as the owner's words, so a site in it would be one the helper may fetch:
    # the helper finds its own pages by searching, never from an address in the block.
    if any(_sitey(w) for text in (brief, *queries) for w in text.split()):
        raise ResearchError("research's brief and queries must name no site or address.")
    raw_fields = raw.get("fields")
    if not isinstance(raw_fields, list) or not 1 <= len(raw_fields) <= MAX_FIELDS:
        raise ResearchError(f"research needs 1 to {MAX_FIELDS} fields.")
    fields = tuple(_field(f) for f in raw_fields)
    if len({f.key for f in fields}) != len(fields):
        raise ResearchError("each field key is named once.")
    if sum(f.type == "text" for f in fields) > MAX_TEXT_FIELDS:
        raise ResearchError(f"research takes at most {MAX_TEXT_FIELDS} text fields.")
    rows = raw.get("rows", 5)
    if isinstance(rows, bool) or not isinstance(rows, int) or not 1 <= rows <= MAX_ROWS:
        raise ResearchError(f"research rows is 1 to {MAX_ROWS}.")
    written = rows * sum(f.max for f in fields if f.type == "text")
    if written > TEXT_BUDGET:
        raise ResearchError(
            f"research's write-ups come to {written:,} characters (rows times each text field's"
            f" max); keep it to {TEXT_BUDGET:,}, with fewer rows or a smaller max."
        )
    age = raw.get("max_age_h", DEFAULT_AGE_H)
    if isinstance(age, bool) or not isinstance(age, int) or not 1 <= age <= MAX_AGE_H:
        raise ResearchError(f"research max_age_h is 1 to {MAX_AGE_H} hours.")
    return Research(
        name=name,
        brief=brief,
        fields=fields,
        queries=queries,
        rows=rows,
        max_age_h=age,
        mode=mode,
    )


def stored(raw: Mapping[str, Any] | None) -> Research | None:
    """The row's block, or None for none or one that no longer reads."""
    if not raw:
        return None
    try:
        return parse(raw, domain="general")
    except ResearchError:
        return None


# --- the fill ------------------------------------------------------------------------------


def fill_schema(research: Research) -> dict[str, Any]:
    """The fill's JSON schema, compiled per widget: every property required and nothing extra,
    since the local engine refuses a strict schema with an optional property; a field the pages
    don't give is null, never absent."""
    props: dict[str, Any] = {}
    for f in research.fields:
        if f.type == "enum":
            props[f.key] = {"enum": [*f.values, None]}
        elif f.type == "text":
            props[f.key] = {"type": ["string", "null"]}
        else:
            props[f.key] = {"type": [f.type, "null"]}
    props["src"] = {"type": "integer"}
    item = {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": item},
            "note": {"type": ["string", "null"]},
        },
        "required": ["items", "note"],
        "additionalProperties": False,
    }


@dataclass(frozen=True)
class Page:
    url: str
    title: str

    @property
    def host(self) -> str:
        return (urlsplit(self.url).hostname or "").removeprefix("www.")


def gathered(steps: Sequence[Mapping[str, Any]]) -> list[Page]:
    """The pages the run's web tools reached, in order, once each: the box's record of its reach
    (each source is captured from the tool call itself, never from the model's prose)."""
    out: dict[str, Page] = {}
    for step in steps:
        if step.get("name") not in _WEB_TOOLS:
            continue
        # A web tool's reach is its `web_sources` (`TranscriptAccumulator`); its `sources` are
        # note cards, which a web tool leaves empty.
        for src in step.get("web_sources") or ():
            url = str(src.get("url") or "") if isinstance(src, Mapping) else ""
            if url.lower().startswith("https://") and url not in out:
                out[url] = Page(url, _line(src.get("title"), 160))
            if len(out) >= MAX_PAGES:
                return list(out.values())
    return list(out.values())


_URLISH: Final = re.compile(r"(?i)(?:[a-z][a-z0-9+.-]*:|//|\bwww\.)\S*")
# Dots a page can spell a site with that a reader still reads as one.
_DOTS: Final = str.maketrans({"\u3002": ".", "\uff0e": ".", "\uff61": ".", "\u2024": "."})


def _sitey(word: str) -> bool:
    """Whether a word reads as a site, an address or a mail address, in any spelling a reader
    would still follow: an international name is checked folded to ASCII too."""
    if "@" in word or "/" in word:
        return True
    dotted = unicodedata.normalize("NFKC", word).translate(_DOTS)
    folded = unicodedata.normalize("NFKD", dotted).encode("ascii", "ignore").decode()
    parts = (word, dotted, folded, *_PARTS.split(dotted), *_PARTS.split(folded))
    return any(names_a_site(p) for p in parts if p)


# What a site can hide behind inside one word: `site:evil.com`, `(evil.com)`, `q=evil.com`.
_PARTS: Final = re.compile(r"[:=,;()\[\]<>\"'*!?]+")


def clean_text(text: object, limit: int) -> str:
    """A write-up as the card may draw it: `clean` line by line, so its paragraphs survive; the
    cut counts the line breaks it keeps."""
    lines = [clean(line, limit) for line in str(text).replace("\r\n", "\n").split("\n")]
    cut = "\n".join(line for line in lines if line)[:limit]
    # Checked again after the cut, as `clean` does: a word cut short could read as a site.
    return "\n".join(
        " ".join(w for w in line.split() if not _sitey(w)) for line in cut.split("\n")
    ).strip()


def clean(text: object, limit: int) -> str:
    """A model's string as the card may draw it: NFKC (full-width letters and dots folded), with
    control and format (bidi, zero-width) characters gone, and every word that names a site, a
    path or a mail address dropped; cut first, so the cut can't join two halves into one."""
    value = unicodedata.normalize("NFKC", str(text)).translate(_DOTS)
    value = "".join(
        " " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in value
    )
    value = _URLISH.sub(" ", value)
    words = [w for w in value.split() if not _sitey(w)]
    cut = " ".join(words)[:limit]
    return " ".join(w for w in cut.split() if not _sitey(w))


def _value(f: Field, raw: object, row: int) -> object:
    if raw is None:
        return None
    if f.type in ("string", "text"):
        if not isinstance(raw, str):
            raise FillError(f"row {row}'s {f.key} is a string or null.")
        return (clean_text if f.type == "text" else clean)(raw, f.max) or None
    if f.type == "boolean":
        if not isinstance(raw, bool):
            raise FillError(f"row {row}'s {f.key} is true, false or null.")
        return raw
    if f.type == "integer":
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise FillError(f"row {row}'s {f.key} is a whole number or null.")
        return raw
    if f.type == "number":
        if isinstance(raw, bool) or not isinstance(raw, int | float) or not math.isfinite(raw):
            raise FillError(f"row {row}'s {f.key} is a number or null.")
        return raw
    if raw not in f.values:
        raise FillError(f"row {row}'s {f.key} is one of {', '.join(f.values)} or null.")
    return raw


@dataclass(frozen=True)
class Filled:
    items: list[dict[str, Any]]
    note: str | None
    hosts: list[str]


def check_fill(research: Research, parsed: object, pages: Sequence[Page]) -> Filled:
    """The fill as the widget may read it, or FillError naming what is wrong. Each row keeps its
    declared fields and gains `source`, the host of the page it cites, written by the box."""
    if not isinstance(parsed, Mapping) or not isinstance(parsed.get("items"), list):
        raise FillError('the fill is {"items": [...], "note": ...}.')
    items: list[dict[str, Any]] = []
    for n, raw in enumerate(parsed["items"][: research.rows], start=1):
        if not isinstance(raw, Mapping):
            raise FillError(f"row {n} is an object.")
        src = raw.get("src")
        if isinstance(src, bool) or not isinstance(src, int) or not 1 <= src <= len(pages):
            # Never the value itself: a model's string must not ride the error to the owner.
            raise FillError(f"row {n} cites a page this run didn't read.")
        missing = [f.key for f in research.fields if f.key not in raw]
        if missing:
            raise FillError(f"row {n} lacks {', '.join(missing)} (null when unknown).")
        row = {f.key: _value(f, raw[f.key], n) for f in research.fields}
        row["source"] = pages[src - 1].host
        items.append(row)
    note = parsed.get("note")
    kept_note = clean(note, NOTE_CHARS) or None if isinstance(note, str) else None
    hosts = sorted({r["source"] for r in items if r["source"]})
    return Filled(items=items, note=kept_note, hosts=hosts)


def numbered(pages: Sequence[Page]) -> str:
    """The pages as the fill reads them: numbered, title and host only (the run's findings carry
    what they said)."""
    return "\n".join(f"[{n}] {p.title or '(untitled)'} ({p.host})" for n, p in enumerate(pages, 1))


def shape_words(research: Research) -> str:
    """The declared fields in words, for the helper's frame and the fill."""
    parts = []
    for f in research.fields:
        if f.type == "string":
            parts.append(f"{f.key}: text, {f.max} characters at most")
        elif f.type == "text":
            parts.append(f"{f.key}: a write-up in full sentences, {f.max} characters at most")
        elif f.type == "enum":
            parts.append(f"{f.key}: one of {', '.join(f.values)}")
        else:
            parts.append(f"{f.key}: {f.type}")
    return "; ".join(parts)


# --- what the widget's code reads -----------------------------------------------------------


def push_safe(research: Research | None, value: str) -> bool:
    """Whether a value may fill a push slot on a widget with a helper: a number, a yes or no, or
    one of the block's own enum words, never free text a page could have written."""
    if research is None:
        return True
    if _NUMBERISH.fullmatch(value) or value in ("true", "false", "True", "False"):
        return True
    return any(value in f.values for f in research.fields if f.type == "enum")


# A reading, not a phone number: at most 9 digits in all, so no page can put a number to call
# on the owner's phone.
_NUMBERISH: Final = re.compile(r"(?=(?:\D*\d){1,9}\D*$)-?\d+(?:[.,]\d+)*%?", re.ASCII)
# What the snapshot keeps within its CHECK: the fill's reasoning is dropped first.
SNAPSHOT_BYTES: Final = 120_000


def fits(snap: Mapping[str, Any]) -> dict[str, Any]:
    """The snapshot cut to fit its column: the reasoning goes, then rows from the end."""
    kept = dict(snap)
    while len(json.dumps(kept, ensure_ascii=False).encode()) > SNAPSHOT_BYTES:
        if kept.get("fill_reasoning"):
            kept["fill_reasoning"] = ""
        elif kept.get("items"):
            kept["items"] = list(kept["items"])[:-1]
        else:
            break
    return kept


def snapshot(filled: Filled, *, now: datetime, run_id: str | None) -> dict[str, Any]:
    return {
        "items": filled.items,
        "note": filled.note,
        "hosts": filled.hosts,
        "produced_at": now.isoformat(),
        "tried_at": now.isoformat(),
        "run_id": run_id,
        "error": None,
    }


def failed_snapshot(
    before: Mapping[str, Any] | None, *, now: datetime, run_id: str | None, error: str
) -> dict[str, Any]:
    """A failed run's facts on the snapshot: the last good result stays for the code to read."""
    kept = dict(before or {})
    kept.update({"tried_at": now.isoformat(), "run_id": run_id, "error": error[:200]})
    kept.setdefault("items", [])
    return kept


def _when(stamp: object) -> datetime | None:
    if not isinstance(stamp, str):
        return None
    try:
        return datetime.fromisoformat(stamp)
    except ValueError:
        return None


def tried_at(snap: Mapping[str, Any] | None) -> datetime | None:
    """When the helper last ran, done or failed."""
    return _when((snap or {}).get("tried_at"))


def shelf_file(research: Research, snap: Mapping[str, Any] | None, now: datetime) -> bytes:
    """The research file the widget's code reads beside its sources."""
    produced = _when((snap or {}).get("produced_at"))
    body = {
        "items": list((snap or {}).get("items") or []) if produced is not None else [],
        "note": (snap or {}).get("note") if produced is not None else None,
        "hosts": list((snap or {}).get("hosts") or []) if produced is not None else [],
        "produced_at": produced.isoformat() if produced is not None else None,
    }
    return json.dumps(body, ensure_ascii=False).encode()


def meta_facts(research: Research, snap: Mapping[str, Any] | None, now: datetime) -> dict:
    """`meta.json`'s research facts: when it was produced, whether it is past its age, whether
    there is none yet, and whether a library copy's helper is gone (`research_stopped`), so the
    code decides what to draw."""
    produced = _when((snap or {}).get("produced_at"))
    return {
        "research_at": produced.isoformat() if produced is not None else None,
        "stale": produced is None or now - produced > timedelta(hours=research.max_age_h),
        "research_missing": produced is None,
        "research_stopped": bool((snap or {}).get("stopped")),
    }


def label(snap: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The box's own words for research shown off the chat (a share page): the cited hosts
    and when it was produced, from the snapshot, never anything the model wrote."""
    produced = _when((snap or {}).get("produced_at"))
    if produced is None:
        return None
    hosts = [str(h) for h in (snap or {}).get("hosts") or [] if isinstance(h, str)][:3]
    return {
        "hosts": hosts,
        "at": produced.isoformat(),
        "stopped": bool((snap or {}).get("stopped")),
    }
