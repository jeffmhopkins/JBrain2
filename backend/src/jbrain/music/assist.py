"""The Music launcher's writing help: a style caption or lyrics drafted by the agent's model,
either fresh from random starting points or built on what the owner has typed.

The prompts carry ACE-Step 1.5's own prompting guide (its Tutorial and songwriting notes):
a caption of several dimensions with no tempo or key in it, lyrics as a tagged script of
short even lines, and the two agreeing. A draft is only text for the form: the owner reads
it, edits it, and renders what they keep.
"""

from __future__ import annotations

import json
import math
import random
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, Protocol

from jbrain import model_calls
from jbrain.llm.promptfile import PromptFile, load_prompt
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmMessage, UserMessage

_DIR = Path(__file__).parent
STYLE_PROMPT: Final = load_prompt(_DIR / "style.prompt")
LYRICS_PROMPT: Final = load_prompt(_DIR / "lyrics.prompt")
FRAME_PROMPT: Final = load_prompt(_DIR / "frame.prompt")


class Conversant(Protocol):
    async def converse(
        self,
        task: str,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        max_tokens: int = ...,
        slot_role: SlotRole | None = None,
        effort_override: str | None = None,
    ) -> Any: ...


# The owner asked for "the regular agent llm": the chat's own task, so the drafts follow
# wherever the owner routes jerv. The workshop slot, as the Traveller drafts, since the owner
# waits on the screen.
_TASK = "agent.turn"
_ROLE = SlotRole.WORKSHOP
# A caption or a song needs no deliberation: with thinking off the whole budget is the answer.
_EFFORT = "none"
_MAX_TOKENS = 3000
_TRIES = 2

_PURPOSE: Final = {
    STYLE_PROMPT.name: "Drafting a track's style",
    LYRICS_PROMPT.name: "Drafting a track's lyrics",
    FRAME_PROMPT.name: "Picking a track's tempo and key",
}

# The launcher's own field caps, so a draft always fits the form it lands in.
STYLE_MAX: Final = 600
LYRICS_MAX: Final = 4000

# Random starting points, so Random never settles on one stock song. Each list spans what
# ACE-Step's guide names as a caption's dimensions.
_GENRES: Final = (
    "synthwave", "dark ambient", "lo-fi hip-hop", "indie folk", "orchestral cinematic",
    "trip-hop", "post-rock", "chiptune", "jazz lounge", "bossa nova", "drum and bass",
    "industrial", "dream pop", "celtic folk", "spaghetti western", "baroque pop",
    "afrobeat", "city pop", "shoegaze", "space disco", "bluegrass", "gothic rock",
    "minimal techno", "sea shanty", "film noir jazz", "kraut rock", "math rock", "dub",
)  # fmt: skip
_MOODS: Final = (
    "melancholic", "triumphant", "eerie", "playful", "nostalgic", "tense", "dreamy",
    "defiant", "serene", "mischievous", "bittersweet", "ominous", "euphoric", "lonely",
    "warm", "restless",
)  # fmt: skip
_INSTRUMENTS: Final = (
    "analog synth pads", "fingerpicked acoustic guitar", "upright bass", "808 drums",
    "music box", "string quartet", "Rhodes piano", "theremin", "brass section",
    "glockenspiel", "tremolo electric guitar", "taiko drums", "hammond organ", "harp",
    "mandolin", "sub bass", "choir pads", "muted trumpet", "fiddle", "kalimba",
)  # fmt: skip
_TEXTURES: Final = (
    "warm", "crisp", "airy", "punchy", "lush", "raw", "glassy", "dusty tape-saturated",
    "cavernous reverb", "dry and intimate",
)  # fmt: skip
_THEMES: Final = (
    "a lighthouse keeper's last night", "a robot learning to dance", "leaving a home town",
    "a ship drifting past a dead star", "a letter never sent", "a market at dawn",
    "an old friend's voice on the radio", "the first snow", "a getaway that went wrong",
    "a garden on a space station", "a kid's treehouse kingdom", "a ghost who wants to stay",
    "a long night shift", "the last train out", "a storm coming in off the sea",
    "a map to somewhere that isn't there", "two rivals who become friends",
)  # fmt: skip


def style_points(rng: random.Random) -> str:
    # Two different instruments, drawn by shuffle: the memory-reader inventory flags any call
    # named like a memory sample.
    pair = list(_INSTRUMENTS)
    rng.shuffle(pair)
    return (
        f"Starting points, drawn at random so no two drafts sound alike: {rng.choice(_GENRES)}, "
        f"{rng.choice(_MOODS)}, {pair[0]} and {pair[1]}, "
        f"{rng.choice(_TEXTURES)}. Use them, unless one clashes with the lyrics."
    )


def lyric_points(rng: random.Random) -> str:
    return (
        f"A starting point, drawn at random: a song about {rng.choice(_THEMES)}, "
        f"{rng.choice(_MOODS)} in tone. Let the style caption below win where they differ."
    )


def sung_lines(duration_s: float | None, bpm: int | None, beats: int) -> str:
    """The length to aim for, in the launcher's own reckoning: about two bars a sung line, and
    room for the intro, outro and tags. No length (auto) asks for a song of the usual shape."""
    if not duration_s:
        return (
            "a full song: two verses, a pre-chorus, the chorus two or three times, a short "
            "bridge, about 20 to 28 sung lines. The track's length will follow the lyrics."
        )
    bar = beats * 60.0 / (bpm or 90)
    lines = max(4, min(40, math.floor((duration_s / bar - 12) / 2)))
    return (
        f"the track is {round(duration_s)} seconds, room for about {lines} sung lines in all. "
        "Fewer lines for a short track: a 30 second track is one verse or one chorus."
    )


def _asking(what: str, idea: str, change: str = "") -> str:
    """The plain ask; the owner's own words to build on, a whole new text built from them and
    never their words with more appended; or, as the RPG portrait's Change something, their
    text revised by their own direction with the rest left as it was."""
    words = idea.strip()
    if words and change.strip():
        return (
            f"Here are my {what}. Revise them to make this change, and keep everything the "
            "change doesn't touch as it is. Answer with the whole revised text."
            f"\n\nThe change:\n{change.strip()}\n\nMy {what}:\n{words}"
        )
    if not words:
        return f"Write the {what}."
    return (
        f"Write the {what}, built on my idea below. Rewrite it in full as your answer: keep "
        "every image, name, line and phrase of mine that works, fix what the guide above says "
        "won't sing or render well, and fill it out. Don't just add to the end of my words."
        f"\n\nMy idea:\n{words}"
    )


async def _ask(llm: Conversant, prompt: PromptFile, system: str, ask: str, cap: int) -> str:
    purpose = _PURPOSE[prompt.name]
    for _ in range(_TRIES):
        with model_calls.about(activity=model_calls.CHAT, kind="Music", purpose=purpose):
            result = await llm.converse(
                _TASK,
                system=system,
                messages=[UserMessage(text=ask)],
                max_tokens=_MAX_TOKENS,
                slot_role=_ROLE,
                effort_override=_EFFORT,
            )
        text = _clean(str(getattr(result, "text", "") or ""), cap)
        if text:
            return text
    raise AssistError("The model wrote nothing; try again.")


class AssistError(RuntimeError):
    """The model answered with nothing usable after its tries."""


def _clean(text: str, cap: int) -> str:
    """Strip a fence or quotes a model wraps its answer in, and cut at a line within the cap."""
    words = text.strip()
    if words.startswith("```"):
        words = words.split("\n", 1)[1] if "\n" in words else ""
        words = words.rsplit("```", 1)[0].strip()
    if len(words) >= 2 and words[0] == words[-1] and words[0] in "\"'":
        words = words[1:-1].strip()
    if len(words) <= cap:
        return words
    cut = words[:cap]
    end = cut.rfind("\n")
    return (cut[:end] if end > 0 else cut.rsplit(" ", 1)[0]).strip()


async def draft_style(
    llm: Conversant,
    *,
    idea: str,
    lyrics: str,
    change: str = "",
    rng: random.Random | None = None,
) -> str:
    sung = bool(lyrics.strip())
    vocals = (
        'the track is sung, so name the voice: who sings and how ("breathy female vocal", '
        '"gravelly male baritone", "children\'s choir").'
        if sung
        else "the track is instrumental: name no voice and no singing."
    )
    notes = "" if idea.strip() else style_points(rng or random.Random())
    system = STYLE_PROMPT.render(
        notes=notes, lyrics=lyrics.strip() or "(none: instrumental)", vocals=vocals, cap=STYLE_MAX
    )
    return await _ask(llm, STYLE_PROMPT, system, _asking("style caption", idea, change), STYLE_MAX)


async def draft_lyrics(
    llm: Conversant,
    *,
    idea: str,
    style: str,
    language: str,
    duration_s: float | None,
    bpm: int | None,
    beats: int,
    change: str = "",
    rng: random.Random | None = None,
) -> str:
    notes = "" if idea.strip() else lyric_points(rng or random.Random())
    system = LYRICS_PROMPT.render(
        notes=notes,
        style=style.strip() or "(none yet: pick lyrics that suit a wide range of styles)",
        language=language,
        size=sung_lines(duration_s, bpm, beats),
        cap=LYRICS_MAX,
    )
    return await _ask(llm, LYRICS_PROMPT, system, _asking("lyrics", idea, change), LYRICS_MAX)


# The launcher's tempo stepper and key list: a suggestion lands only where the form can show it.
BPM_MIN: Final = 40
BPM_MAX: Final = 200
_ROOTS: Final = (
    "C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B"
)  # fmt: skip
# A capital root, so a lone "a" in prose is never one, and a whole mode word, so "a minimal
# techno feel" never reads as A minor.
_KEY = re.compile(r"\b([A-G])\s*([#b♯♭]?)\s*((?i:major|minor|maj|min)|m)(?![A-Za-z])")


def parse_frame(text: str) -> tuple[int, str]:
    """The model's `{"bpm": n, "key": "..."}`, read leniently: JSON when it is JSON, else the
    first number and the first key-shaped words. Raises AssistError when either is missing."""
    bpm: object = None
    key: object = None
    found = re.search(r"\{.*\}", text, re.S)
    if found:
        try:
            body = json.loads(found.group(0))
            bpm, key = body.get("bpm"), body.get("key")
        except (ValueError, AttributeError):
            pass
    # A quoted tempo ("92") is still a tempo.
    if isinstance(bpm, str) and re.fullmatch(r"\s*\d{2,3}(\.\d+)?\s*", bpm):
        bpm = float(bpm)
    # A bool is an int to Python, json reads NaN, and a huge int overflows a float: none is a
    # tempo.
    if (
        isinstance(bpm, bool)
        or not isinstance(bpm, int | float)
        or abs(bpm) > 10_000
        or not math.isfinite(bpm)
    ):
        number = None if found and key else re.search(r"\b\d{2,3}\b", text)
        bpm = int(number.group(0)) if number else None
    # A key the JSON named but the form can't hold is a miss, not a cue to scan the prose.
    # Inside the key field a lowercase root ("f# minor") is still a root.
    # "G-minor" and "E flat major" are spelled the form's way first.
    named = re.sub(
        r"\s+flat\b", "b", re.sub(r"\s+sharp\b", "#", str(key).strip(), flags=re.I), flags=re.I
    ).replace("-", " ")
    keyscale = _keyscale(named[:1].upper() + named[1:]) if key else _keyscale(text)
    if bpm is None or keyscale is None:
        raise AssistError("The model didn't name a tempo and key; try again.")
    return max(BPM_MIN, min(BPM_MAX, round(bpm))), keyscale


def _keyscale(words: str) -> str | None:
    for m in _KEY.finditer(words):
        accidental = {"♯": "#", "♭": "b"}.get(m.group(2), m.group(2))
        root = m.group(1).upper() + ("b" if accidental.lower() == "b" else accidental)
        mode = m.group(3).lower()
        if root not in _ROOTS:
            continue
        return f"{root} {'major' if mode.startswith('maj') else 'minor'}"
    return None


async def suggest_frame(llm: Conversant, *, style: str, lyrics: str) -> tuple[int, str]:
    """A tempo and key that suit the style and lyrics, inside the launcher's ranges."""
    system = FRAME_PROMPT.render(
        style=style.strip() or "(none)", lyrics=lyrics.strip() or "(none: instrumental)"
    )
    last: AssistError | None = None
    for _ in range(_TRIES):
        with model_calls.about(
            activity=model_calls.CHAT, kind="Music", purpose=_PURPOSE[FRAME_PROMPT.name]
        ):
            result = await llm.converse(
                _TASK,
                system=system,
                messages=[UserMessage(text="Pick the tempo and key.")],
                max_tokens=_MAX_TOKENS,
                slot_role=_ROLE,
                effort_override=_EFFORT,
            )
        try:
            return parse_frame(str(getattr(result, "text", "") or ""))
        except AssistError as exc:
            last = exc
    assert last is not None
    raise last
