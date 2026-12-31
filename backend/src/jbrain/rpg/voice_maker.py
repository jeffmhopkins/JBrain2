"""Voices made for the table (owner, 2026-12-31: "RPG voices should go through the new engine
and we should be able to auto-generate using the described voices to make NPCs and characters").

Anyone at a voiced table who has no voice of their own gets one made from who they are:
Vesper from her part as the narrator, a crew character from their sheet's voice and look, an
NPC from their note. The language model describes the voice (`voice_describe`), Qwen3-TTS
VoiceDesign speaks a sample in it, and the sample is kept as one of the owner's voices
(`app.voice_clones`), so from then on Base speaks them in that exact voice. Every made voice
renders on the same Base model, so a table of them never waits on a model swap.

Until theirs is made, each speaks in the Kokoro voice they had, which runs on the CPU beside
Qwen3 without swapping it. A voice the owner picked is never replaced: Vesper's lock, a crew
character's own row, and an NPC voice the owner changed while one was being made.

One voice is made at a time, under the puppets' hold (`puppet_gen.claim`), so VoiceDesign and
the painter never load over each other. A voice that could not be made is not tried again
until the process restarts: the owner can still describe or record one by hand.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final, Literal

import structlog

from jbrain import voice_describe
from jbrain.audio import voice_clones as vc
from jbrain.db.session import SessionContext
from jbrain.llm import LlmRouter
from jbrain.rpg.store import SqlRpg
from jbrain.rpg.voice import GENDERS, Crew, CrewVoice, Line, Npc, Voices
from jbrain.video import puppet_gen

log = structlog.get_logger(__name__)

VESPER_IDEA: Final = (
    "Vesper, the narrator of a science-fiction tabletop game: a woman in her forties with a "
    "warm, low voice, calm and wry, who reads a long story aloud without tiring the ear."
)
# How long a voice waits for the puppets' hold before it is tried on the next read instead.
HOLD_WAIT_S: Final = 300.0
_HOLD_POLL_S: Final = 5.0
# At most this many voices wait to be made; more speakers past it are asked again next read.
QUEUE_MAX: Final = 12
# Past this many made voices in the owner's list the box stops making more: a long campaign's
# crowd would otherwise fill Settings → Voice. The owner can still make one by hand.
MADE_MAX: Final = 60
_MADE_SUFFIX: Final = " (RPG)"


@dataclass(frozen=True)
class Want:
    """One speaker who needs a voice. `stand_in` is the voice an NPC speaks in now: theirs is
    replaced only while they still do."""

    kind: Literal["gm", "crew", "npc"]
    key: str
    name: str
    idea: str
    campaign: int = 0
    stand_in: str = ""

    @property
    def target(self) -> str:
        return f"{self.kind}:{self.campaign}:{self.key}"


def _clip(text: Any, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def character_idea(name: str, story: Mapping[str, Any]) -> str:
    """A crew character's voice grown from their sheet: how they speak, then how they look."""
    said = _clip(story.get("voice"), 300)
    look = _clip(story.get("look"), 300)
    parts = [f"The speaking voice of {_clip(name, 80)}, a character in a science-fiction game."]
    if said:
        parts.append(f"How they speak: {said}")
    if look:
        parts.append(f"How they look: {look}")
    return " ".join(parts)[: voice_describe.IDEA_MAX]


def npc_idea(name: str, gender: str, bodies: Sequence[Mapping[str, Any]]) -> str:
    """An NPC's voice from their notes: their gender, what the crew knows, and how they look."""
    known = next((_clip(b.get("known"), 200) for b in bodies if b.get("known")), "")
    look = next((_clip(b.get("look"), 200) for b in bodies if b.get("look")), "")
    who = {"female": "a woman", "male": "a man"}.get(gender, "a person")
    parts = [f"The voice of {_clip(name, 80)}, {who} in a science-fiction game."]
    if known:
        parts.append(f"Who they are: {known}")
    if look:
        parts.append(f"How they look: {look}")
    return " ".join(parts)[: voice_describe.IDEA_MAX]


def gm_idea(name: str) -> str:
    if name == "Vesper":
        return VESPER_IDEA
    return (
        f"{_clip(name, 80)}, the narrator of a science-fiction tabletop game, with a voice that "
        "reads a long story aloud without tiring the ear."
    )


def wants(
    lines: list[Line],
    *,
    voices: Voices,
    gm_name: str,
    crew: list[Crew],
    npcs: list[Npc],
    assigned: Mapping[str, str],
    stories: Mapping[int, Mapping[str, Any]],
    npc_bodies: Mapping[str, Sequence[Mapping[str, Any]]],
    campaign: int,
    picked: frozenset[str] | set[str] = frozenset(),
) -> list[Want]:
    """Who spoke in these lines with no voice of their own: Vesper while her voice is not
    locked, a crew character with no row of their own, and an NPC still on the pool voice they
    were given (`picked` are the NPCs whose voice the owner chose). Pure, for the tests."""
    spoke = {p.who for ln in lines for p in ln.parts}
    out: list[Want] = []
    if gm_name in spoke and not voices.gm.locked and not vc.parse_clone_id(voices.gm.voice):
        out.append(Want("gm", "gm", gm_name, gm_idea(gm_name)))
    for c in crew:
        if c.name in spoke and c.character_id is not None and c.character_id not in voices.crew:
            story = stories.get(c.character_id, {})
            out.append(Want("crew", str(c.character_id), c.name, character_idea(c.name, story)))
    pooled = {v for g in GENDERS for v in voices.pools[g]}
    for n in npcs:
        now = assigned.get(n.key, "")
        if n.name in spoke and now in pooled and n.key not in picked:
            idea = npc_idea(n.name, n.gender, npc_bodies.get(n.key, []))
            out.append(Want("npc", n.key, n.name, idea, campaign=campaign, stand_in=now))
    return out


def voice_name(name: str) -> str:
    """The kept voice's name in Settings → Voice, so the owner knows where it came from."""
    return f"{_clip(name, vc.NAME_MAX - len(_MADE_SUFFIX))}{_MADE_SUFFIX}"


class VoiceMaker:
    def __init__(
        self,
        *,
        llm: LlmRouter,
        clones: vc.VoiceCloneRepo,
        rpg: SqlRpg,
        tts_base: str,
        ready: Callable[[], bool],
    ) -> None:
        self._llm = llm
        self._clones = clones
        self._rpg = rpg
        self._base = tts_base.rstrip("/")
        # Whether VoiceDesign and Base are both installed, asked per read.
        self._ready = ready
        self._queue: list[tuple[SessionContext, Want]] = []
        self._pending: set[str] = set()
        self._failed: set[str] = set()
        self._task: asyncio.Task[None] | None = None

    def ready(self) -> bool:
        return bool(self._base) and self._ready()

    def making(self) -> set[str]:
        """The targets waiting or being made, for the Cast sheet's "Making a voice…"."""
        return set(self._pending)

    def want(self, ctx: SessionContext, wants: list[Want]) -> None:
        if not self._base or not wants or not self._ready():
            return
        for w in wants:
            t = w.target
            if t in self._pending or t in self._failed or len(self._queue) >= QUEUE_MAX:
                continue
            self._pending.add(t)
            self._queue.append((ctx, w))
        if self._queue and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        while self._queue:
            ctx, w = self._queue.pop(0)
            try:
                await self._make(ctx, w)
            except Exception as exc:  # noqa: BLE001 - a voice not made is no voice, not a crash
                log.warning("rpg.voice_make_failed", kind=w.kind, error=type(exc).__name__)
                self._failed.add(w.target)
            finally:
                self._pending.discard(w.target)

    async def _make(self, ctx: SessionContext, w: Want) -> None:
        made_so_far = sum(c.name.endswith(_MADE_SUFFIX) for c in await self._clones.list(ctx))
        if made_so_far >= MADE_MAX:
            log.info("rpg.voice_make_capped", made=made_so_far)
            self._failed.add(w.target)
            return
        waited = 0.0
        while not puppet_gen.claim():
            if waited >= HOLD_WAIT_S:
                log.info("rpg.voice_make_deferred", kind=w.kind)
                return
            await asyncio.sleep(_HOLD_POLL_S)
            waited += _HOLD_POLL_S
        try:
            description = await voice_describe.describe(self._llm, w.idea)
            if not description:
                raise vc.DesignFailed("no description")
            audio, seconds = await vc.design_sample(self._base, description)
        finally:
            puppet_gen.release()
        clone = await self._clones.add(ctx, voice_name(w.name), vc.DESIGN_SCRIPT, audio, seconds)
        made = vc.clone_ids(clone.id)[0]
        given = False
        try:
            given = await self._give(ctx, w, made)
        finally:
            if not given:
                await self._drop(ctx, clone.id)
        if not given:
            # The owner picked a voice while this one was made: theirs stands.
            return
        log.info("rpg.voice_made", kind=w.kind, seconds=round(seconds, 1))

    async def _drop(self, ctx: SessionContext, clone_id: str) -> None:
        # A made voice nobody speaks in is taken back out of the owner's list.
        with contextlib.suppress(Exception):
            await self._clones.delete(ctx, clone_id)

    async def _give(self, ctx: SessionContext, w: Want, made: str) -> bool:
        if w.kind == "npc":
            return await self._rpg.set_npc_voice(ctx, w.campaign, w.key, made, replacing=w.stand_in)
        given = False

        def change(v: Voices) -> Voices:
            nonlocal given
            if w.kind == "gm":
                if v.gm.locked:
                    return v
                given = True
                return replace(v, gm=replace(v.gm, voice=made, locked=True))
            cid = int(w.key)
            if cid in v.crew:
                return v
            given = True
            return replace(v, crew={**v.crew, cid: CrewVoice(made)})

        await self._rpg.update_voices(ctx, change)
        return given
