"""Reshape a YuE2 song's ABC score without a model (YUE2_MUSIC_PLAN Y6): transpose it to another
key, set its tempo, or add bars at its end (owner, 2026-12-18, "All 8"). Each is a rewrite of the
score's text that a test can pin note for note, so a key change never moves a melody the owner
didn't ask to move, the way a model rewriting the score could.

Transposing in ABC is more than shifting letters: a note's pitch depends on the key signature and
on any accidental written earlier in its bar, and the result has to be spelled in the new key, or
a song moved from C to D reads as a page of sharps. So every note's sounding pitch is worked out
from the old key and bar, moved, and written back against the new key and bar, with an accidental
only where the new key doesn't already give that pitch.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass

_LETTERS = "CDEFGAB"
_NATURAL = (0, 2, 4, 5, 7, 9, 11)
# Each letter's place on the circle of fifths from C: a sharp on the tonic adds seven, a flat
# takes seven away, and that count is the key's signature (+ sharps, - flats).
_FIFTHS = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F": -1}
_SHARP_ORDER = "FCGDAEB"
# Each mode as (diatonic steps, semitones) above the major key whose signature it shares.
_MODES = {
    "": (0, 0),
    "maj": (0, 0),
    "ion": (0, 0),
    "m": (5, 9),
    "min": (5, 9),
    "aeo": (5, 9),
    "dor": (1, 2),
    "phr": (2, 4),
    "lyd": (3, 5),
    "mix": (4, 7),
    "loc": (6, 11),
}
_MINOR_MODES = {"m", "min", "aeo", "dor", "phr", "loc"}
_ACC_TEXT = {-2: "__", -1: "_", 0: "=", 1: "^", 2: "^^"}
_ACC_VALUE = {"__": -2, "_": -1, "=": 0, "^": 1, "^^": 2}
# A semitone move is kept within an octave each way: further is a different song to sing.
MAX_SEMITONES = 12
MAX_LONGER_BARS = 32
# The seam's half-width at its widest (`splice._MAX_SEAM_S` / 2) and a margin: the bar a longer
# song carries on from must end this far inside the old audio.
_SEAM_ROOM_S = 0.2

_FIELD_LINE = re.compile(r"^([A-Za-z]):(?![|:])")
_KEY_VALUE = re.compile(r"^(\s*)([A-Ga-g])([#b]?)(\s*)([A-Za-z]*)(.*)$", re.DOTALL)
_NOTE = re.compile(r"(\^\^|\^|__|_|=)?([A-Ga-g])([',]*)")
_REST = re.compile(r"([zx])|([ZX])(\d*)")
_BARLINE = re.compile(r"\[\|\]?|:*\|[\]|]?:*|::")
_VOLTA = re.compile(r"\[(\d)")
_INLINE_FIELD = re.compile(r"\[([A-Za-z]):([^\]]*)\]")
_CHORD_ROOT = re.compile(r"([A-G])([#b]?)")
_TEMPO_VALUE = re.compile(r"(?:(\d+)\s*/\s*(\d+)\s*=\s*)?(\d+(?:\.\d+)?)")
_KEY_NAME = re.compile(r"^\s*([A-Ga-g])\s*([#b]?)\s*((?i:major|minor|maj|min)|M|m)?\s*$")
_SHIFT = re.compile(r"^\s*([+-])\s*(\d+)\s*$")


class ReshapeError(Exception):
    """A reshape this score can't take, in words the owner can act on."""


class NothingToChange(ReshapeError):
    """The reshape asked for is the song as it already is (its key, its tempo)."""


@dataclass(frozen=True)
class _Key:
    """A key as the score spells it: tonic letter and accidental, mode, and the signature."""

    letter: int
    acc: int
    mode: str
    signature: tuple[int, ...]

    @property
    def pitch(self) -> int:
        return (_NATURAL[self.letter] + self.acc) % 12

    @property
    def minor(self) -> bool:
        return self.mode in _MINOR_MODES


def _signature(fifths: int) -> tuple[int, ...]:
    """Each letter's accidental (C..B) in the key with `fifths` sharps (negative: flats)."""
    if abs(fifths) > 7:
        raise ReshapeError("That key would need more than seven sharps or flats.")
    sig = [0] * 7
    order = _SHARP_ORDER if fifths > 0 else _SHARP_ORDER[::-1]
    for name in order[: abs(fifths)]:
        sig[_LETTERS.index(name)] = 1 if fifths > 0 else -1
    return tuple(sig)


def _make_key(letter: int, acc: int, mode: str) -> _Key:
    steps, semis = _MODES[mode]
    major_letter = (letter - steps) % 7
    major_acc = (_NATURAL[letter] + acc - semis - _NATURAL[major_letter]) % 12
    major_acc = major_acc - 12 if major_acc > 6 else major_acc
    fifths = _FIFTHS[_LETTERS[major_letter]] + 7 * major_acc
    return _Key(letter, acc, mode, _signature(fifths))


def _mode_stem(word: str) -> str | None:
    word = word.lower()
    if word in _MODES:
        return word
    stem = word[:3]
    return stem if len(word) >= 3 and stem in _MODES else None


_NO_KEY = _Key(0, 0, "", (0,) * 7)


def _parse_key(value: str) -> tuple[_Key, re.Match[str] | None]:
    """The key a `K:` value names, and its match for rewriting. `K:none` (or a field with no
    tonic, such as a clef alone) has no signature: its notes are spelled as if in C."""
    match = _KEY_VALUE.match(value)
    if match is None:
        return _NO_KEY, None
    _, root, accidental, gap, word, rest = match.groups()
    mode = _mode_stem(word)
    if mode is None:
        if not gap and rest.startswith("="):
            # `K:clef=bass`: a modifier, no tonic.
            return _NO_KEY, None
        if not gap:
            raise ReshapeError(f"The score's key K:{value.strip()} isn't one this can move.")
        # A spaced word that is no mode is the next modifier (`K:C treble`): the key is major.
        mode, rest = "", f"{word}{rest}"
    if re.search(r"(?:^|\s)(?:exp\s|[_^=][a-gA-G])", rest):
        raise ReshapeError("The score's key carries its own accidentals, which this can't move.")
    acc = {"#": 1, "b": -1}.get(accidental, 0)
    return _make_key(_LETTERS.index(root.upper()), acc, mode), match


def _target_key(source: _Key, semitones: int) -> _Key:
    """The new key spelled with the fewest sharps or flats (D, not C##; Bb, not A#)."""
    pitch = (source.pitch + semitones) % 12
    best: tuple[tuple[int, bool], _Key] | None = None
    for letter in range(7):
        acc = (pitch - _NATURAL[letter]) % 12
        acc = acc - 12 if acc > 6 else acc
        if abs(acc) > 1:
            continue
        try:
            candidate = _make_key(letter, acc, source.mode)
        except ReshapeError:
            continue
        # Fewest accidentals; between F# and Gb (six each), the flats.
        rank = (sum(abs(a) for a in candidate.signature), sum(candidate.signature) >= 0)
        if best is None or rank < best[0]:
            best = (rank, candidate)
    if best is None:
        raise ReshapeError("That key can't be written with the score's mode.")
    return best[1]


def _steps(source: _Key, target: _Key, semitones: int) -> int:
    """The diatonic steps the letters move: congruent to the tonic's letter move, and the
    octave chosen so the step count tracks the semitones (+12 is seven steps up, not zero)."""
    d = (target.letter - source.letter) % 7
    want = semitones * 7 / 12
    return min((d + 7 * k for k in range(-3, 4)), key=lambda s: abs(s - want))


def shift_for(score: str, key: str) -> int:
    """The semitones a `key` argument asks for: "+2" or "-3", or a key name such as "E minor"
    or "Bb", reached by the shorter way (a fifth up is a fourth down). A key name must keep the
    song's major or minor: moving between them rewrites the melody, which no transpose does."""
    shift = _SHIFT.match(key)
    if shift is not None:
        value = int(shift[2]) * (1 if shift[1] == "+" else -1)
        if abs(value) > MAX_SEMITONES:
            raise ReshapeError(f"Move the key by at most {MAX_SEMITONES} semitones each way.")
        return value
    named = _KEY_NAME.match(key)
    if named is None:
        raise ReshapeError(
            f'{key!r} isn\'t a key: give one like "E minor" or "Bb", or semitones like "+2".'
        )
    root, accidental, quality = named.groups()
    minor = quality is not None and (quality == "m" or quality.lower().startswith("min"))
    source = _score_key(score)
    if source is _NO_KEY:
        raise ReshapeError('The score names no key; give the move in semitones, like "+2".')
    if minor != source.minor:
        have = "minor" if source.minor else "major"
        raise ReshapeError(
            f"The song is in a {have} key, and a key change keeps it {have}: name a {have} key,"
            ' or give the move in semitones, like "+2".'
        )
    pitch = (_NATURAL[_LETTERS.index(root.upper())] + {"#": 1, "b": -1}.get(accidental, 0)) % 12
    up = (pitch - source.pitch) % 12
    return up if up <= 5 else up - 12


def _score_key(score: str) -> _Key:
    for raw in score.splitlines():
        line = raw.strip()
        if line.startswith("K:"):
            return _parse_key(line[2:])[0]
    raise ReshapeError("The score has no K: line, so it has no key to move from.")


# The tokens of one line of music. Everything that isn't a note, a rest, a barline or an
# inline field is copied as it stands.
@dataclass(frozen=True)
class _Token:
    kind: str
    text: str


def _tokens(line: str) -> Iterator[_Token]:
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "%":
            yield _Token("comment", line[i:])
            return
        if ch in '"!+':
            close = line.find(ch, i + 1)
            if close >= 0:
                yield _Token("string" if ch == '"' else "deco", line[i : close + 1])
                i = close + 1
                continue
        if ch == "[":
            field = _INLINE_FIELD.match(line, i)
            if field is not None:
                yield _Token("field", field[0])
                i = field.end()
                continue
            volta = _VOLTA.match(line, i)
            if volta is not None:
                yield _Token("volta", volta[0])
                i = volta.end()
                continue
        bar = _BARLINE.match(line, i)
        if bar is not None and ch in "[|:":
            yield _Token("bar", bar[0])
            i = bar.end()
            continue
        note = _NOTE.match(line, i)
        if note is not None:
            yield _Token("note", note[0])
            i = note.end()
            continue
        rest = _REST.match(line, i)
        if rest is not None:
            yield _Token("rest", rest[0])
            i = rest.end()
            continue
        yield _Token("other", ch)
        i += 1


class _Transposer:
    """Moves every note, chord symbol and key of a score by one interval, keeping the bar's
    accidentals on both sides: what the old bar meant, and what the new bar already says."""

    def __init__(self, source: _Key, semitones: int):
        self.semitones = semitones
        self.bar_in: dict[tuple[int, int], int] = {}
        self.bar_out: dict[tuple[int, int], int] = {}
        self._set(source)

    def _set(self, key: _Key) -> None:
        self.old_key = key
        if key is _NO_KEY:
            # No signature to follow: the notes are spelled as a move from C would spell them.
            self.new_key = _NO_KEY
            c = _make_key(0, 0, "")
            self.steps = _steps(c, _target_key(c, self.semitones), self.semitones)
        else:
            self.new_key = _target_key(key, self.semitones)
            self.steps = _steps(key, self.new_key, self.semitones)
        self.new_bar()

    def new_bar(self) -> None:
        self.bar_in.clear()
        self.bar_out.clear()

    def key_value(self, value: str) -> str:
        """A `K:` value moved to the new key, its mode word and modifiers kept as written."""
        key, match = _parse_key(value)
        self._set(key)
        if match is None:
            return value
        lead, _, _, gap, word, rest = match.groups()
        new = self.new_key
        accidental = {1: "#", -1: "b"}.get(new.acc, "")
        return f"{lead}{_LETTERS[new.letter]}{accidental}{gap}{word}{rest}"

    def note(self, text: str) -> str:
        match = _NOTE.fullmatch(text)
        assert match is not None
        written, name, marks = match.groups()
        letter = _LETTERS.index(name.upper())
        octave = (1 if name.islower() else 0) + marks.count("'") - marks.count(",")
        place = (letter, octave)
        if written is not None:
            acc = _ACC_VALUE[written]
            self.bar_in[place] = acc
        else:
            acc = self.bar_in.get(place, self.old_key.signature[letter])
        pitch = 12 * octave + _NATURAL[letter] + acc + self.semitones
        index = 7 * octave + letter + self.steps
        new_octave, new_letter = divmod(index, 7)
        need = pitch - 12 * new_octave - _NATURAL[new_letter]
        if abs(need) > 2:
            raise ReshapeError(f"The note {text} can't be spelled in the new key.")
        new_place = (new_letter, new_octave)
        implied = self.bar_out.get(new_place, self.new_key.signature[new_letter])
        mark = ""
        if written is not None or need != implied:
            mark = _ACC_TEXT[need]
            self.bar_out[new_place] = need
        return mark + _spell(new_letter, new_octave)

    def chord(self, text: str) -> str:
        """A chord symbol ("Am7/G") moved: its root and any bass note, spelled by the same
        letter move as the notes so the chords read in the new key."""
        inner = text[1:-1]
        if not inner or inner[0] not in _LETTERS:
            return text
        return '"' + _CHORD_ROOT.sub(self._chord_root, inner) + '"'

    def _chord_root(self, match: re.Match[str]) -> str:
        # Only a root (at the start) or a bass (after a slash) is a pitch; the "b" of "sus"
        # and "add" can't match here, and a letter inside a word isn't a root.
        start = match.start()
        text = match.string
        if start != 0 and text[start - 1] != "/":
            return match[0]
        letter = _LETTERS.index(match[1])
        acc = {"#": 1, "b": -1}.get(match[2], 0)
        new_letter = (letter + self.steps) % 7
        need = (_NATURAL[letter] + acc + self.semitones - _NATURAL[new_letter]) % 12
        need = need - 12 if need > 6 else need
        if abs(need) > 2:
            raise ReshapeError(f"The chord {match[0]} can't be spelled in the new key.")
        return _LETTERS[new_letter] + ("#" * need if need > 0 else "b" * -need)


def _spell(letter: int, octave: int) -> str:
    if octave >= 1:
        return _LETTERS[letter].lower() + "'" * (octave - 1)
    return _LETTERS[letter] + "," * -octave


def _body_start(lines: list[str]) -> int:
    """The index of the line after the header's `K:` (the header ends at its first `K:`)."""
    for i, raw in enumerate(lines):
        if raw.strip().startswith("K:"):
            return i + 1
    raise ReshapeError("The score has no K: line, so it has no header to read.")


def transpose(score: str, semitones: int) -> str:
    """The score moved by `semitones` (-12 to 12): its key lines, notes and chord symbols. The
    words, the bar lines and everything else are copied exactly."""
    if abs(semitones) > MAX_SEMITONES:
        raise ReshapeError(f"Move the key by at most {MAX_SEMITONES} semitones each way.")
    if semitones == 0:
        return score
    lines = score.split("\n")
    move = _Transposer(_score_key(score), semitones)
    start = _body_start(lines)
    out: list[str] = []
    for i, raw in enumerate(lines):
        field = _FIELD_LINE.match(raw.lstrip())
        if field is not None:
            if field[1] == "K":
                lead = raw[: len(raw) - len(raw.lstrip())]
                out.append(f"{lead}K:{move.key_value(raw.lstrip()[2:])}")
            else:
                if field[1] == "V":
                    move.new_bar()
                out.append(raw)
            continue
        if i < start:
            out.append(raw)
            continue
        out.append(_transpose_line(raw, move))
    return "\n".join(out)


def _transpose_line(line: str, move: _Transposer) -> str:
    parts: list[str] = []
    for token in _tokens(line):
        if token.kind == "note":
            parts.append(move.note(token.text))
        elif token.kind == "string":
            parts.append(move.chord(token.text))
        elif token.kind == "bar":
            move.new_bar()
            parts.append(token.text)
        elif token.kind == "field" and token.text[1] == "K":
            parts.append(f"[K:{move.key_value(token.text[3:-1])}]")
        else:
            if token.kind == "field" and token.text[1] == "V":
                move.new_bar()
            parts.append(token.text)
    return "".join(parts)


def _quarters(num: str | None, den: str | None, value: str) -> float | None:
    beat = float(value)
    if num is None or den is None:
        return beat
    if int(den) == 0:
        return None
    return beat * int(num) / int(den) * 4


def score_bpm(score: str) -> float | None:
    """The header's tempo in quarter notes a minute, or None with no readable `Q:` line."""
    for raw in score.split("\n")[: _body_start(score.split("\n"))]:
        line = raw.strip()
        if line.startswith("Q:"):
            match = _TEMPO_VALUE.search(re.sub(r'"[^"]*"', "", line[2:]))
            if match is not None:
                return _quarters(*match.groups())
    return None


def retempo(score: str, bpm: int, default_bpm: float) -> str:
    """The score at `bpm` quarter notes a minute: the header's `Q:` set to it, and any tempo
    change inside the song scaled by the same ratio, so a slower bridge stays slower. A score
    with no `Q:` was played at `default_bpm` (the stored tempo); it gains a `Q:1/4=` line."""
    lines = score.split("\n")
    start = _body_start(lines)
    old = score_bpm(score)
    ratio = bpm / (old or default_bpm)

    def scaled(text: str, exact: bool) -> str:
        def one(match: re.Match[str]) -> str:
            num, den, value = match.groups()
            if exact:
                unit = int(num) / int(den) * 4 if num and den and int(den) else 1.0
                new = round(bpm / unit)
            else:
                new = round(float(value) * ratio)
            beat = f"{num}/{den}=" if num and den else ""
            return f"{beat}{max(1, new)}"

        quoted = re.split(r'("[^"]*")', text)
        return "".join(
            part if part.startswith('"') else _TEMPO_VALUE.sub(one, part, count=1)
            for part in quoted
        )

    header_done = False
    for i, raw in enumerate(lines):
        stripped = raw.lstrip()
        if stripped.startswith("Q:"):
            exact = i < start and not header_done
            header_done = header_done or i < start
            lead = raw[: len(raw) - len(stripped)]
            lines[i] = f"{lead}Q:{scaled(stripped[2:], exact)}"
        elif i >= start and "[Q:" in raw:
            lines[i] = _INLINE_FIELD.sub(
                lambda m: f"[Q:{scaled(m[2], False)}]" if m[1] == "Q" else m[0], raw
            )
    if old is None:
        # Added after the rewrite, so the new line is never scaled as a later tempo change.
        lines.insert(start - 1, f"Q:1/4={bpm}")
    return "\n".join(lines)


@dataclass
class _Voice:
    name: str
    bars: list[str]
    sung: bool = False
    played: int = 0
    # The line its music last appears on, where its final bar line is.
    last_line: int = 0


def _voices(lines: list[str], start: int) -> list[_Voice]:
    """The score's voices in order of first appearance, each with its bars as text (the
    tokens between bar lines, voltas dropped) and how many bars it plays with repeats."""
    voices: dict[str, _Voice] = {}
    order: list[str] = []
    current = ""
    counters: dict[str, _BarCount] = {}

    def voice(name: str) -> _Voice:
        if name not in voices:
            voices[name] = _Voice(name, [])
            order.append(name)
            counters[name] = _BarCount()
        return voices[name]

    for at, raw in enumerate(lines[start:], start):
        stripped = raw.strip()
        field = _FIELD_LINE.match(stripped)
        if field is not None:
            if field[1] == "V":
                current = stripped[2:].split()[0] if stripped[2:].split() else ""
            elif field[1] == "w" and (order or current):
                voice(current).sung = True
            continue
        if not stripped:
            continue
        for token in _tokens(raw):
            if token.kind == "field" and token.text[1] == "V":
                current = token.text[3:-1].split()[0] if token.text[3:-1].split() else ""
                continue
            if token.kind != "comment":
                voice(current).last_line = at
            counters[current].feed(token)
    for name in order:
        voices[name].bars = counters[name].finish()
        voices[name].played = counters[name].played
    return [voices[name] for name in order if voices[name].bars]


class _BarCount:
    """One voice's bars as text and the bars it plays: a `|: :|` repeat plays its bars twice,
    a first ending once, and a multi-bar rest `Z4` is four bars."""

    def __init__(self) -> None:
        self.bars: list[str] = []
        self.text: list[str] = []
        self.content = 0
        self.played = 0
        self.repeat_from = 0
        self.first_ending: int | None = None
        self.after_bar = False

    def feed(self, token: _Token) -> None:
        after_bar, self.after_bar = self.after_bar, token.kind == "bar"
        if after_bar and token.kind == "other" and token.text.isdigit():
            # `|1`: a first ending written on the bar line.
            if token.text == "1":
                self.first_ending = self.played
            return
        if token.kind == "bar":
            self._close()
            if token.text.startswith(":"):
                common = (self.first_ending if self.first_ending is not None else self.played) - (
                    self.repeat_from
                )
                self.played += max(0, common)
                self.repeat_from = self.played
                self.first_ending = None
            if token.text.endswith(":"):
                self.repeat_from = self.played
            return
        if token.kind == "volta":
            if token.text[1] == "1":
                self.first_ending = self.played
            return
        if token.kind in ("note", "rest"):
            rest = _REST.fullmatch(token.text)
            many = int(rest[3]) if rest is not None and rest[2] and rest[3] else 1
            self.content = max(self.content, many)
        if token.kind != "comment" and token.text != "\\":
            self.text.append(token.text)

    def _close(self) -> None:
        body = "".join(self.text).strip()
        if self.content:
            self.bars.append(body)
            self.played += self.content
        self.text = []
        self.content = 0

    def finish(self) -> list[str]:
        self._close()
        return self.bars


def bars_played(score: str) -> int:
    """How many bars the song plays, repeats counted: the bar its end falls on."""
    lines = score.split("\n")
    voices = _voices(lines, _body_start(lines))
    if not voices:
        raise ReshapeError("The score has no bars of music to count.")
    return max(v.played for v in voices)


def lengthen(score: str, bars: int) -> str:
    """The score with `bars` more at its end: its own closing bars played again as an
    instrumental tag. Every voice repeats its last bars; a sung voice rests through them when
    another voice carries the music, since a tag has no words. The old final bar line becomes
    a plain one, so the song no longer ends there."""
    if not 1 <= bars <= MAX_LONGER_BARS:
        raise ReshapeError(f"Add between 1 and {MAX_LONGER_BARS} bars.")
    lines = score.rstrip("\n").split("\n")
    start = _body_start(lines)
    voices = _voices(lines, start)
    if not voices:
        raise ReshapeError("The score has no bars of music to repeat.")
    for at in {v.last_line for v in voices}:
        head, mark, tail = lines[at].rpartition("|]")
        if mark:
            lines[at] = f"{head}|{tail}"
    carried = any(not v.sung for v in voices)
    named = len(voices) > 1 or voices[0].name != ""
    tag: list[str] = []
    for v in voices:
        if v.sung and carried:
            music = f"Z{bars}" if bars > 1 else "Z"
        else:
            repeat = [v.bars[(len(v.bars) - bars + k) % len(v.bars)] for k in range(bars)]
            music = " | ".join(re.sub(r"\s+", " ", b) for b in repeat)
        if named:
            tag.append(f"V:{v.name}")
        tag.append(f"{music} |]")
    return "\n".join(lines + tag) + "\n"


@dataclass(frozen=True)
class Reshaped:
    """A reshaped score, and for a longer song the second its new bars start at in the take
    the owner has: everything before it stays sample for sample."""

    score: str
    steps: list[str]
    extend_from_s: float | None


def reshape(
    score: str,
    *,
    key: str | None,
    tempo: int | None,
    longer: int | None,
    bpm: float,
    quarters_per_bar: float,
    duration_s: float,
    max_s: float,
    bpm_range: tuple[int, int],
    written: str | None = None,
) -> Reshaped:
    """Apply a key, a tempo and a longer to the song's score, in that order. `longer` keeps
    the start as the exact take, so it can't come with a key or tempo change, which renders
    every bar anew. `bpm`, `quarters_per_bar` and `duration_s` are the stored song's, which
    place the bar the new music starts on. `written` is a longer score whose new bars someone
    wrote (an outro with its own melody), used in place of the repeated closing bars."""
    if longer is not None and (key is not None or tempo is not None):
        raise ReshapeError(
            "Making it longer keeps the song's start as it is, so it can't change the key or"
            " tempo in the same edit: do those first, then make that version longer."
        )
    steps: list[str] = []
    if key is not None:
        semitones = shift_for(score, key)
        if semitones:
            before = _score_key(score)
            score = transpose(score, semitones)
            after = _score_key(score)
            way = "up" if semitones > 0 else "down"
            plural = "s" if abs(semitones) != 1 else ""
            moved = f"Move it {way} {abs(semitones)} semitone{plural}"
            if before is not _NO_KEY:
                moved += f", from {_name(before)} to {_name(after)}"
            steps.append(moved)
    if tempo is not None:
        low, high = bpm_range
        if not low <= tempo <= high:
            raise ReshapeError(f"The tempo must be between {low} and {high} BPM.")
        was = score_bpm(score) or bpm
        if round(was) != tempo:
            score = retempo(score, tempo, bpm)
            steps.append(f"Play it at {tempo} BPM instead of {round(was)}")
    extend_from = None
    if longer is not None:
        # The bar is the score's own, unrounded: the stored BPM is rounded and clamped, and
        # the seam lands wherever this says a bar line is.
        bar_s = (
            (score_quarters_per_bar(score) or quarters_per_bar) * 60.0 / (score_bpm(score) or bpm)
        )
        end_bars = bars_played(score)
        # The new take starts a bar before the old end, so the old ending (its cadence and
        # its fade) gives way to the take carrying on, and the seam has room inside the audio.
        heard = math.floor((duration_s - _SEAM_ROOM_S) / bar_s + 1e-6)
        start_bar = min(end_bars - 1, heard)
        if start_bar < 1:
            raise ReshapeError("The song is too short to carry on from: it needs two bars.")
        if written is None:
            score = lengthen(score, longer)
            what = "the closing bars again as an instrumental tag"
        else:
            _same_start(score, written)
            added = bars_played(written) - end_bars
            if added > MAX_LONGER_BARS:
                raise ReshapeError(f"Add between 1 and {MAX_LONGER_BARS} bars.")
            if added < 1:
                raise ReshapeError(
                    "The longer score has no more bars than the song: add the new bars at its"
                    " end, and keep every bar before them as it is."
                )
            longer, score, what = added, written, "the new bars written into the score"
        if (end_bars + longer) * bar_s > max_s:
            room = max(0, math.floor(max_s / bar_s) - end_bars)
            raise ReshapeError(
                f"{longer} more bars would run past YuE2's longest song ({max_s:g} s):"
                f" there is room for {room}."
            )
        extend_from = start_bar * bar_s
        steps.append(f"Add {longer} bar{'s' if longer != 1 else ''} at the end: {what}")
    if not steps:
        raise NothingToChange("That's the song as it is already: nothing to change.")
    return Reshaped(score=score, steps=steps, extend_from_s=extend_from)


_MODE_NAMES = {"dor": "dorian", "phr": "phrygian", "lyd": "lydian", "mix": "mixolydian",
               "loc": "locrian"}  # fmt: skip


def _same_start(score: str, written: str) -> None:
    """A longer score someone wrote must be the song up to its old end: the same header (the
    seam is placed on the old score's bar grid) and every old bar as it was."""
    old_lines, new_lines = score.split("\n"), written.split("\n")
    if _header(old_lines) != _header(new_lines):
        raise ReshapeError(
            "The longer score changes the song's tempo, metre, note length or key: keep the"
            " header as it is and add bars only at the end."
        )
    old = {v.name: v.bars for v in _voices(old_lines, _body_start(old_lines))}
    new = {v.name: v.bars for v in _voices(new_lines, _body_start(new_lines))}
    for name, bars in old.items():
        if new.get(name, [])[: len(bars)] != bars:
            raise ReshapeError(
                "The longer score changes bars the song already has: keep every bar before"
                " the new ones exactly as it is."
            )


def _header(lines: list[str]) -> list[str]:
    return [
        line.strip()
        for line in lines[: _body_start(lines)]
        if line.strip()[:2] in ("Q:", "M:", "L:", "K:")
    ]


def score_quarters_per_bar(score: str) -> float | None:
    """Quarter notes in a bar of the header's `M:` (6/8 is three, C| is four), or None."""
    for raw in score.split("\n")[: _body_start(score.split("\n"))]:
        line = raw.strip()
        if line.startswith("M:"):
            value = line[2:].strip()
            if value in ("C", "C|"):
                return 4.0
            match = re.fullmatch(r"(\d+)\s*/\s*(\d+)", value)
            if match and int(match[2]):
                return int(match[1]) * 4 / int(match[2])
            return None
    return None


def _name(key: _Key) -> str:
    accidental = {1: "#", -1: "b"}.get(key.acc, "")
    mode = _MODE_NAMES.get(key.mode) or ("minor" if key.minor else "major")
    return f"{_LETTERS[key.letter]}{accidental} {mode}"
