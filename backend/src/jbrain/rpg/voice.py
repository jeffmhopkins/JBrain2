"""Voiced play (owner, 2026-12-14): the table read aloud on the box, each speaker in a voice of
their own: Vesper and the crew in any box voice (Kokoro, Qwen3 or a cloned one), NPCs from
Kokoro pools.

Vesper reads the narration. Each crew character has a voice and two pitches: the narration
pitch reads what their turn says they do, and the speaking pitch reads the lines they say in
quotes. Every NPC who speaks gets a voice from Vesper's pools, female or male, and keeps it
for the rest of the campaign.

The GM writes plain prose, so who says a quoted line is worked out here from the names around
it, never asked of a model: a second call per turn would cost the box a GPU slot and hold the
voice back behind it. A line with no name near it is Vesper's to read.

Everything here is pure. The settings live in one owner-only `app.settings` row, a campaign's
NPC voices on its own row (migration 0302), and the PWA renders each part through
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
# Any box voice: Kokoro's, a named Qwen3 one on either chip, or one of the owner's cloned voices.
# The PWA renders each part through `/api/brain/tts`, which speaks all three.
VOICE_RE: Final = re.compile(
    r"^(kokoro-[a-z0-9_]{1,40}"
    r"|qwen3-(npu-)?[a-z_]{1,40}"
    r"|qwen3-(npu-)?clone-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$"
)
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
    # The owner picked this voice: the box never makes Vesper one of her own over it.
    locked: bool = False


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
            "gm": {
                "voice": self.gm.voice,
                "pitch": self.gm.pitch,
                "speed": self.gm.speed,
                "locked": self.gm.locked,
            },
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
    if not isinstance(value, str) or not VOICE_RE.fullmatch(value):
        raise VoiceError(
            "A voice is one of the box's voices, such as kokoro-af_heart or qwen3-ryan."
        )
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
    picked = check_voice(raw.get("voice"))
    # A row saved before the lock was kept is the owner's pick when it is not the default.
    locked = raw.get("locked", picked != GmVoice.voice)
    return GmVoice(
        picked,
        check_pitch(raw.get("pitch", 0.0)),
        check_speed(raw.get("speed", 1.0)),
        locked is True,
    )


def check_pool(raw: Any, gender: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= POOL_MAX:
        raise VoiceError(f"The {gender} NPC voices are 1 to {POOL_MAX} voices.")
    out: list[str] = []
    for v in raw:
        # The pools are Kokoro's: the PWA sorts them by its accent prefixes.
        if not check_voice(v).startswith("kokoro-"):
            raise VoiceError("The NPC voices are Kokoro voices, such as kokoro-af_bella.")
        if v not in out:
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
# Double quotes, curly or straight, within a paragraph. Single quotes only around a line that
# opens on a letter and closes on its own punctuation, so "'til dawn" and "the Makers' gate"
# stay prose.
_QUOTE: Final = re.compile(
    r"“([^”\n]+)”|\"([^\"\n]+)\"|(?<![\w])'(?=\S)([^'\n]*?[.,!?—…])'(?![\w])"
)
# Verbs that tag a line with its speaker. Beats such as "laughs" or "sighs" are actions, never
# tags: in `"You owe me." Sela laughs.` Sela did not say it.
_SAID: Final = re.compile(
    r"\b(says?|said|asks?|asked|repl(?:y|ies|ied)|answers?|answered|mutters?|muttered|"
    r"calls?|called|shouts?|shouted|adds?|added|whispers?|whispered|snaps?|snapped|"
    r"tells?|told|growls?|growled|murmurs?|murmured)\b",
    re.I,
)
_PRONOUN_TAG: Final = re.compile(r"^\W*(she|he|they|it)\s+\w+", re.I)
# Only a line's first this-many quotes are found as lines; past them the rest is Vesper's
# prose, so a line built of thousands of quotes never holds the api's loop.
QUOTES_MAX: Final = 64
# What one script read attributes at most; the rest waits for the next read.
READ_CHARS_MAX: Final = 20_000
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


@dataclass(frozen=True)
class _Piece:
    quoted: bool
    text: str
    start: int
    end: int


def _pieces(text: str) -> list[_Piece]:
    """The text as narration and quoted lines, in order, each with where it stands."""
    out: list[_Piece] = []
    pos = 0
    for n, m in enumerate(_QUOTE.finditer(text)):
        if n >= QUOTES_MAX:
            break
        if m.start() > pos:
            out.append(_Piece(False, text[pos : m.start()], pos, m.start()))
        words = next(g for g in m.groups() if g is not None)
        out.append(_Piece(True, words, m.start(), m.end()))
        pos = m.end()
    if pos < len(text):
        out.append(_Piece(False, text[pos:], pos, len(text)))
    return out


class _Line:
    """One GM entry's names, found once: each quote's speaker is then a matter of offsets, so
    a long entry costs one scan rather than one per quote."""

    def __init__(self, text: str, pieces: list[_Piece], names: Sequence[_Name]) -> None:
        # Quoted words blanked out, so a name said inside a line never tags another.
        chars = list(text)
        for p in pieces:
            if p.quoted:
                chars[p.start : p.end] = " " * (p.end - p.start)
        self.prose = "".join(chars)
        self.found = _mentions(self.prose, names)

    def npcs(self, start: int, end: int) -> list[str]:
        return [w for at, w in self.found if start <= at < end and w.startswith("npc:")]

    def anyone(self, start: int, end: int) -> list[tuple[int, str]]:
        return [(at, w) for at, w in self.found if start <= at < end]


# A sentence ends on its punctuation, never on the period of "Dr." or "Mr.".
_STOP: Final = re.compile(r"(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bMrs)(?<!\bSt)[.!?…](?=\s|$)")


def _sentence_end(text: str, start: int, end: int) -> int:
    """Where the sentence that starts at `start` ends, within `end`."""
    m = re.search(rf"{_STOP.pattern}|\n", text[start:end])
    return start + m.end() if m else end


def _speaker(
    line: _Line, pieces: list[_Piece], i: int, last: str | None, *, after_crew: bool = False
) -> str | None:
    """Who says quote `i`. `last` is the NPC who said the entry's previous NPC line; after a
    line a crew member said, nobody from before it is carried over it."""
    q = pieces[i]
    nxt = pieces[i + 1] if i + 1 < len(pieces) and not pieces[i + 1].quoted else None
    prose = line.prose
    tagged = False
    if nxt is not None:
        tag_end = _sentence_end(prose, nxt.start, nxt.end)
        tag = prose[nxt.start : tag_end]
        said = _SAID.search(tag)
        tagged = said is not None
        # `"Hold it," Sela says.` or `says Sela`: the name beside the verb says it. A tag that
        # opens on a pronoun (`she says, turning to Dax`) names someone else after it.
        if said and not _PRONOUN_TAG.match(tag):
            for at, who in line.anyone(nxt.start, tag_end):
                rel = at - nxt.start
                if rel < said.start() or said.end() <= rel <= said.end() + 2:
                    return who
    # The GM never speaks for the crew, so before the line only NPCs count: in
    # `She looks at Rin. "You're late."` the speaker is not Rin.
    prev_end = pieces[i - 1].start if i > 0 and not pieces[i - 1].quoted else q.start
    par_start = max(prose.rfind("\n", 0, q.start) + 1, prev_end)
    region = prose[par_start : q.start]
    ends = [m.end() for m in _STOP.finditer(region.rstrip())]
    sentence_start = par_start + (ends[-1] if ends else 0)
    # `Sela turns to Rin. "Get out."`: the one who acts in the sentence before speaks.
    here = line.npcs(sentence_start, q.start)
    if here:
        return here[0]
    here = line.npcs(par_start, q.start)
    if here:
        return here[-1]
    if last:
        return last
    # `"You're late." Sela folds her arms.`: nobody before, so the one who acts right after. A
    # tag (`he says, turning to Dax`) is not someone acting.
    if nxt is not None and not tagged:
        here = line.npcs(nxt.start, _sentence_end(prose, nxt.start, nxt.end))
        if here:
            return here[0]
    if after_crew:
        return None
    here = line.npcs(0, q.start)
    return here[-1] if here else None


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


def infer_gender(npc: Npc, narration: Iterable[str], others: Sequence[_Name] = ()) -> str:
    """The pronouns the story uses for an NPC, when the GM gave no gender: those in the
    sentence that names them, and one opening the next sentence when that sentence named
    nobody else (`Sela grins. She waves.`, but not `Sela turns to Rin. He nods.`)."""
    if npc.gender in GENDERS:
        return npc.gender
    names = _names([npc], [])
    she = he = 0
    for text in narration:
        for at, _ in _mentions(text, names):
            own_end = _sentence_end(text, at, len(text))
            window = text[at:own_end]
            if not any(_mentions(window, others)):
                following = text[own_end : _sentence_end(text, own_end, len(text))]
                m = re.match(r"\s*(\w+)", following)
                if m:
                    window += f" {m.group(1)}"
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
    # Where the next read starts: one past the last line this one looked at.
    next: int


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
            others = [n for n in names if n.who != who]
            gender = infer_gender(npc, gm_text, others)
            given[npc.key] = pick_voice(npc.key, gender, voices, given)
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
    nxt, read = max(0, start), 0
    for at in range(max(0, start), end):
        e = transcript[at]
        kind, seat, text = e.get("t"), str(e.get("seat") or ""), str(e.get("text") or "")
        if read and read + len(text) > READ_CHARS_MAX:
            break
        nxt = at + 1
        if at in struck:
            continue
        read += len(text)
        parts: list[Part] = []
        if kind == "narration" and seat == "gm":
            pieces = _pieces(text)
            line = _Line(text, pieces, names)
            last: str | None = None
            after_crew = False
            for i, piece in enumerate(pieces):
                words = piece.text
                if not piece.quoted:
                    parts += say(gm_name, gm.voice, gm.pitch, words)
                    continue
                who = _speaker(line, pieces, i, last, after_crew=after_crew)
                # A crew member is reached only by a tag of their own and is never carried on;
                # nor is an NPC carried over a crew member's line.
                after_crew = who in by_seat
                last = who if who in by_npc else None if after_crew else last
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
                for piece in pieces:
                    parts += crew_part(c, piece.text, speaking=piece.quoted)
        if parts:
            lines.append(Line(at, parts))
    return Script(lines, new, max(nxt, min(len(transcript), max(0, start))))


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
