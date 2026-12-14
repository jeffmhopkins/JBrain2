"""Voiced play (owner, 2026-12-14): the table read aloud on the box's Kokoro, each speaker in a
voice of their own.

Vesper reads the narration. Each crew character has a voice and two pitches: the narration
pitch reads what their turn says they do, and the speaking pitch reads the lines they say in
quotes. Every NPC who speaks gets a voice from Vesper's pools, female or male, and keeps it
for the rest of the campaign.

The GM writes plain prose, so who says a quoted line is worked out here from the names around
it, never asked of a model: a second call per turn would cost the box a GPU slot and hold the
voice back behind it. A line with no name near it is Vesper's to read.

Everything here is pure. The settings live in one owner-only `app.settings` row, a campaign's
NPC voices on its own row (migration 0301), and the PWA renders each part through
`/api/brain/tts`, which already applies the owner's pronunciations.
"""

from __future__ import annotations

import contextlib
import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from jbrain.rpg.table import taken_back

KEY: Final = "rpg_voices"
VOICE_RE: Final = re.compile(r"^kokoro-[a-z0-9_]{1,40}$")
PITCH_MIN: Final = -12.0
PITCH_MAX: Final = 12.0
SPEED_MIN: Final = 0.5
SPEED_MAX: Final = 2.0
POOL_MAX: Final = 16
# The longest stretch sent as one render: short enough that the first words come back quickly,
# long enough that a sentence is never cut.
PART_MAX: Final = 300
# How many transcript lines one script read covers: a poll asks only for what landed since.
LINES_MAX: Final = 60
GENDERS: Final = ("female", "male")


class VoiceError(ValueError):
    """A setting the routes refuse."""


@dataclass(frozen=True)
class GmVoice:
    voice: str = "kokoro-bf_emma"
    pitch: float = 0.0
    speed: float = 1.0


@dataclass(frozen=True)
class CrewVoice:
    voice: str
    narration_pitch: float = 0.0
    speaking_pitch: float = 0.0


DEFAULT_POOLS: Final[dict[str, tuple[str, ...]]] = {
    "female": (
        "kokoro-af_bella",
        "kokoro-bf_isabella",
        "kokoro-af_sarah",
        "kokoro-bf_alice",
        "kokoro-af_kore",
        "kokoro-af_aoede",
    ),
    "male": (
        "kokoro-am_michael",
        "kokoro-bm_george",
        "kokoro-am_fenrir",
        "kokoro-bm_daniel",
        "kokoro-am_eric",
        "kokoro-bm_lewis",
    ),
}


@dataclass(frozen=True)
class Voices:
    gm: GmVoice = GmVoice()
    pools: dict[str, tuple[str, ...]] = field(default_factory=lambda: dict(DEFAULT_POOLS))
    # By roster character id. A character with none set still speaks, in `crew_default`.
    crew: dict[int, CrewVoice] = field(default_factory=dict)

    def for_character(self, character_id: int | None) -> CrewVoice:
        if character_id is not None and character_id in self.crew:
            return self.crew[character_id]
        return CrewVoice(crew_default(self, character_id))

    def to_dict(self) -> dict[str, Any]:
        return {
            "gm": {"voice": self.gm.voice, "pitch": self.gm.pitch, "speed": self.gm.speed},
            "npc": {g: list(self.pools[g]) for g in GENDERS},
            "characters": {
                str(k): {
                    "voice": v.voice,
                    "narration_pitch": v.narration_pitch,
                    "speaking_pitch": v.speaking_pitch,
                }
                for k, v in sorted(self.crew.items())
            },
        }


def crew_default(voices: Voices, character_id: int | None) -> str:
    """A character nobody has voiced yet: one of the NPC voices that is not Vesper's, the same
    one each time, so a crew member sounds like themself before the owner picks."""
    pool = [v for g in GENDERS for v in voices.pools[g] if v != voices.gm.voice]
    if not pool:
        return voices.gm.voice
    return pool[(character_id or 0) % len(pool)]


def check_voice(value: Any) -> str:
    if not isinstance(value, str) or not VOICE_RE.match(value):
        raise VoiceError("A voice is one of the box's Kokoro voices, such as kokoro-af_heart.")
    return value


def _number(value: Any, low: float, high: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise VoiceError(f"{what} is a number from {low:g} to {high:g}.")
    if not low <= float(value) <= high:
        raise VoiceError(f"{what} is a number from {low:g} to {high:g}.")
    return round(float(value), 2)


def check_pitch(value: Any) -> float:
    return _number(value, PITCH_MIN, PITCH_MAX, "A pitch")


def check_speed(value: Any) -> float:
    return _number(value, SPEED_MIN, SPEED_MAX, "A speed")


def check_gm(raw: Any) -> GmVoice:
    if not isinstance(raw, dict):
        raise VoiceError("Vesper's voice is a voice, a pitch and a speed.")
    return GmVoice(
        check_voice(raw.get("voice")),
        check_pitch(raw.get("pitch", 0.0)),
        check_speed(raw.get("speed", 1.0)),
    )


def check_pool(raw: Any, gender: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= POOL_MAX:
        raise VoiceError(f"The {gender} NPC voices are 1 to {POOL_MAX} voices.")
    out: list[str] = []
    for v in raw:
        if check_voice(v) not in out:
            out.append(v)
    return tuple(out)


def check_crew(raw: Any) -> CrewVoice:
    if not isinstance(raw, dict):
        raise VoiceError("A character's voice is a voice and two pitches.")
    return CrewVoice(
        check_voice(raw.get("voice")),
        check_pitch(raw.get("narration_pitch", 0.0)),
        check_pitch(raw.get("speaking_pitch", 0.0)),
    )


def parse(raw: Any) -> Voices:
    """The stored row as Voices, keeping each part that still passes the checks: a bad part
    falls back to its default rather than silencing the table."""
    if not isinstance(raw, dict):
        return Voices()
    gm = GmVoice()
    with contextlib.suppress(VoiceError):
        gm = check_gm(raw.get("gm"))
    pools = dict(DEFAULT_POOLS)
    got = raw.get("npc")
    npc: dict[str, Any] = got if isinstance(got, dict) else {}
    for g in GENDERS:
        try:
            pools[g] = check_pool(npc.get(g), g)
        except VoiceError:
            continue
    crew: dict[int, CrewVoice] = {}
    chars = raw.get("characters")
    for k, v in chars.items() if isinstance(chars, dict) else ():
        try:
            crew[int(k)] = check_crew(v)
        except (VoiceError, ValueError):
            continue
    return Voices(gm, pools, crew)


# ---------- who says what ----------


@dataclass(frozen=True)
class Npc:
    key: str
    name: str
    # "female", "male", or "" when neither the GM nor the story has said.
    gender: str = ""


@dataclass(frozen=True)
class Crew:
    seat: str
    name: str
    character_id: int | None


@dataclass(frozen=True)
class Part:
    who: str
    voice: str
    pitch: float
    speed: float
    text: str


@dataclass(frozen=True)
class Line:
    at: int
    parts: list[Part]


# Words that open many names and name nobody on their own.
_TITLES: Final = frozenset(
    {
        *("captain", "doctor", "dr", "mr", "mrs", "ms", "miss", "sir", "lady", "lord"),
        *("old", "young", "the", "chief", "officer", "sergeant", "commander", "inspector"),
        *("agent", "mister", "madam", "professor", "brother", "sister", "father", "mother"),
    }
)
# Double quotes, curly or straight; single quotes only where they stand apart from a word, so
# "can't" and "the crew's" stay prose.
_QUOTE: Final = re.compile(r"“([^”\n]+)”|\"([^\"\n]+)\"|(?<![\w])'(.+?)'(?![\w])", re.S)
_SAID: Final = re.compile(
    r"\b(says?|said|asks?|asked|repl(?:y|ies|ied)|answers?|answered|mutters?|muttered|"
    r"calls?|called|shouts?|shouted|adds?|added|whispers?|whispered|snaps?|snapped|"
    r"tells?|told|growls?|growled|laughs?|sighs?|murmurs?|murmured)\b",
    re.I,
)
_SHE: Final = re.compile(r"\b(she|her|hers|herself)\b", re.I)
_HE: Final = re.compile(r"\b(he|him|his|himself)\b", re.I)
_SENTENCE_END: Final = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class _Name:
    pattern: re.Pattern[str]
    who: str
    full: bool


def _names(npcs: Sequence[Npc], crew: Sequence[Crew]) -> list[_Name]:
    """Each speaker's full name, and each word of it that names only them, as patterns; full
    names first, so "Sela Vunn" is matched whole before "Sela"."""
    owners: dict[str, set[str]] = {}
    people = [(f"npc:{n.key}", n.name) for n in npcs] + [(f"seat:{c.seat}", c.name) for c in crew]
    for who, name in people:
        for word in re.findall(r"[^\W\d_][\w'-]*", name):
            if len(word) >= 3 and word[0].isupper() and word.casefold() not in _TITLES:
                owners.setdefault(word, set()).add(who)
    out: list[_Name] = []
    for who, name in people:
        if name.strip():
            out.append(_Name(re.compile(rf"(?<!\w){re.escape(name.strip())}(?!\w)"), who, True))
    for word, whos in owners.items():
        if len(whos) == 1:
            only = next(iter(whos))
            out.append(_Name(re.compile(rf"(?<!\w){re.escape(word)}(?!\w)"), only, False))
    return out


def _mentions(text: str, names: Sequence[_Name]) -> list[tuple[int, str]]:
    """Who is named in `text`, by where; a word inside a full name already matched is not a
    second mention."""
    taken: list[tuple[int, int]] = []
    found: list[tuple[int, str]] = []
    for n in sorted(names, key=lambda n: not n.full):
        for m in n.pattern.finditer(text):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            found.append((m.start(), n.who))
    return sorted(found)


def _pieces(text: str) -> list[tuple[bool, str]]:
    """The text as narration and quoted lines, in order: (quoted, words)."""
    out: list[tuple[bool, str]] = []
    pos = 0
    for m in _QUOTE.finditer(text):
        if m.start() > pos:
            out.append((False, text[pos : m.start()]))
        out.append((True, next(g for g in m.groups() if g is not None)))
        pos = m.end()
    if pos < len(text):
        out.append((False, text[pos:]))
    return out


def _speaker(
    pieces: list[tuple[bool, str]], i: int, names: Sequence[_Name], last: str | None
) -> str | None:
    quote = pieces[i][1].rstrip()
    after = pieces[i + 1][1] if i + 1 < len(pieces) and not pieces[i + 1][0] else ""
    window = after[:60].split("\n")[0]
    tagged = _mentions(window, names)
    # `"Hold it," Sela says.`: a name in the tag right after the line says it.
    if tagged and (quote.endswith((",", "?", "!", "—", "-", "…")) or _SAID.search(window)):
        return tagged[0][1]
    # The GM never speaks for the crew, so only a tag names a crew member; before the line,
    # only NPCs count: in `She looks at Rin. "You're late."` the speaker is not Rin.
    before = "".join(w for q, w in pieces[:i] if not q)
    paragraph = (pieces[i - 1][1] if i > 0 and not pieces[i - 1][0] else "").split("\n")[-1]
    sentences = [s for s in _SENTENCE_END.split(paragraph) if s.strip()]
    # `Sela turns to Rin. "Get out."`: the one who acts in the sentence before speaks.
    here = _npcs_in(sentences[-1] if sentences else "", names)
    if here:
        return here[0]
    here = _npcs_in(paragraph, names)
    if here:
        return here[-1]
    if last:
        return last
    here = _npcs_in(before, names)
    return here[-1] if here else None


def _npcs_in(text: str, names: Sequence[_Name]) -> list[str]:
    return [w for _, w in _mentions(text, names) if w.startswith("npc:")]


def _chunks(text: str) -> list[str]:
    """`text` cut at sentence ends into renders of up to PART_MAX characters."""
    out: list[str] = []
    for raw in re.split(r"\n+", text):
        cur = ""
        for s in _SENTENCE_END.split(raw.strip()):
            s = s.strip()
            while len(s) > PART_MAX:
                cut = s.rfind(" ", 0, PART_MAX)
                cut = cut if cut > 0 else PART_MAX
                if cur:
                    out.append(cur)
                    cur = ""
                out.append(s[:cut])
                s = s[cut:].strip()
            if not s:
                continue
            if cur and len(cur) + 1 + len(s) > PART_MAX:
                out.append(cur)
                cur = s
            else:
                cur = f"{cur} {s}" if cur else s
        if cur:
            out.append(cur)
    return [c for c in out if re.search(r"\w", c)]


def infer_gender(npc: Npc, narration: Iterable[str]) -> str:
    """The pronouns the story uses right after an NPC is named, when the GM gave no gender:
    the stretch from their name to the end of the next sentence."""
    if npc.gender in GENDERS:
        return npc.gender
    names = _names([npc], [])
    she = he = 0
    for text in narration:
        for at, _ in _mentions(text, names):
            rest = text[at:]
            ends = [m.end() for m in _SENTENCE_END.finditer(rest)][:2]
            window = rest[: ends[1]] if len(ends) == 2 else rest[:240]
            she += len(_SHE.findall(window))
            he += len(_HE.findall(window))
    if she > he:
        return "female"
    if he > she:
        return "male"
    return ""


def pick_voice(key: str, gender: str, voices: Voices, assigned: Mapping[str, str]) -> str:
    """A new NPC's voice: the least-used one in their pool in this campaign, or in both pools
    when their gender is unknown; ties broken by their key, so the pick does not depend on
    the order NPCs happen to speak in on a given read."""
    pool = (
        list(voices.pools[gender])
        if gender in GENDERS
        else [v for g in GENDERS for v in voices.pools[g]]
    )
    pool = [v for v in pool if v != voices.gm.voice] or pool
    used = Counter(assigned.values())
    least = min(used.get(v, 0) for v in pool)
    choices = [v for v in pool if used.get(v, 0) == least]
    seed = int(hashlib.sha256(key.encode()).hexdigest()[:8], 16)
    return choices[seed % len(choices)]


@dataclass
class Script:
    lines: list[Line]
    # NPCs who spoke for the first time in these lines, with the voice each was given.
    new_npc_voices: dict[str, str]


def script(
    transcript: Sequence[dict[str, Any]],
    start: int,
    *,
    voices: Voices,
    gm_name: str,
    crew: Sequence[Crew],
    npcs: Sequence[Npc],
    assigned: Mapping[str, str],
) -> Script:
    """The lines from `start` on, as parts to render one after another, each in its speaker's
    voice. Struck lines, rolls, table talk and thinking are not read."""
    names = _names(npcs, crew)
    by_npc = {f"npc:{n.key}": n for n in npcs}
    by_seat = {f"seat:{c.seat}": c for c in crew}
    struck = taken_back(transcript)
    gm_text = [
        str(e.get("text") or "")
        for e in transcript
        if e.get("t") == "narration" and e.get("seat") == "gm"
    ]
    given = dict(assigned)
    new: dict[str, str] = {}
    gm = voices.gm

    def npc_voice(who: str) -> str:
        npc = by_npc[who]
        if npc.key not in given:
            given[npc.key] = pick_voice(npc.key, infer_gender(npc, gm_text), voices, given)
            new[npc.key] = given[npc.key]
        return given[npc.key]

    def say(who: str, voice: str, pitch: float, words: str) -> list[Part]:
        return [Part(who, voice, pitch, gm.speed, t) for t in _chunks(words)]

    def crew_part(c: Crew, words: str, *, speaking: bool) -> list[Part]:
        v = voices.for_character(c.character_id)
        pitch = v.speaking_pitch if speaking else v.narration_pitch
        return say(c.name, v.voice, pitch, words)

    lines: list[Line] = []
    end = min(len(transcript), max(0, start) + LINES_MAX)
    for at in range(max(0, start), end):
        e = transcript[at]
        if at in struck:
            continue
        kind, seat, text = e.get("t"), str(e.get("seat") or ""), str(e.get("text") or "")
        parts: list[Part] = []
        if kind == "narration" and seat == "gm":
            pieces = _pieces(text)
            last: str | None = None
            for i, (quoted, words) in enumerate(pieces):
                if not quoted:
                    parts += say(gm_name, gm.voice, gm.pitch, words)
                    continue
                who = _speaker(pieces, i, names, last)
                last = who
                if who in by_npc:
                    parts += say(by_npc[who].name, npc_voice(who), 0.0, words)
                elif who in by_seat:
                    parts += crew_part(by_seat[who], words, speaking=True)
                else:
                    parts += say(gm_name, gm.voice, gm.pitch, words)
        elif kind == "speech" and f"seat:{seat}" in by_seat:
            c = by_seat[f"seat:{seat}"]
            pieces = _pieces(text)
            if len(pieces) == 1 and e.get("said"):
                parts = crew_part(c, text, speaking=True)
            else:
                for quoted, words in pieces:
                    parts += crew_part(c, words, speaking=quoted)
        if parts:
            lines.append(Line(at, parts))
    return Script(lines, new)


def crew_of(state: Mapping[str, Any]) -> list[Crew]:
    """The game's crew seats as speakers: each character's name on its sheet."""
    out: list[Crew] = []
    for s in state.get("seats") or []:
        if not isinstance(s, dict) or s.get("seat") == "gm":
            continue
        name = str((s.get("sheet") or {}).get("name") or "").strip()
        if not name:
            continue
        cid = s.get("character_id")
        out.append(Crew(str(s.get("seat")), name, cid if isinstance(cid, int) else None))
    return out


def npcs_of(notes: Iterable[Any]) -> list[Npc]:
    """The campaign's roster NPCs from its notes, one per key, with the gender the GM gave."""
    found: dict[str, Npc] = {}
    for n in notes:
        if getattr(n, "kind", "") != "npc":
            continue
        body = n.body if isinstance(n.body, dict) else {}
        key = str(body.get("npc") or "")
        if not key:
            continue
        had = found.get(key)
        name = str(body.get("name") or (had.name if had else "") or "").strip()
        gender = str(body.get("voice") or "")
        gender = gender if gender in GENDERS else (had.gender if had else "")
        found[key] = Npc(key, name, gender)
    return [n for n in found.values() if n.name]
