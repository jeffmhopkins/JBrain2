"""A creature's dream pictures, painted on the box (plan U2 in
docs/archive/GROWBOT_UPSTREAM_CATCHUP_PLAN.md).

Upstream's stage (`v3/dream-stage.js`) posts one `/api/dream-art` per dream and growbot.dev paints
it with FLUX.2 [klein] 4B through OpenRouter. The box already runs that model in ComfyUI, so the
picture is painted here, through the render core like every other image: one render at a time,
admitted only beside the language model, never by evicting it. Upstream's prompt is not
published, so the prompt is ours.

A dream must never wait on a song: the stage gives up at 30 s. So a paint carries the time it has
left, a paint that finds another render holding the core answers "busy" at once, and the page
starts a warm as its dream call goes out, so the minute the dream spends being written is the
minute the model spends loading.
"""

from __future__ import annotations

import asyncio
import base64
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

import structlog

from jbrain import model_calls
from jbrain.image_gen.comfyui import ImageGenError
from jbrain.image_gen.render import (
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderBusyError,
    RenderValidationError,
)

log = structlog.get_logger(__name__)

# What a paint answers when it has no picture. busy, no_room, off and cold are an honest "not
# now", which the stage's breaker does not count (apply.py); slow and broken are failures it
# does. cold is a paint that started before the painter was loaded and ran out of time: the
# load goes on, so the next dream's paint is warm, and the breaker (three slow a day turns
# pictures off) must not count a load it can't see.
Refusal = Literal["busy", "no_room", "off", "cold", "slow", "broken"]

# The stage's own caps (dream-stage.js): four beats of up to 120 characters, and the sidecar
# trims to them before it asks.
BEATS_MAX = 4
BEAT_MAX = 120
LINE_MAX = 400
LINES_MAX = 4
SCENE_MAX = 120
# Under the stage's 30 s fetch, and the most a paint waits for another render.
BUDGET_MAX_S = 28.0
LOCK_WAIT_MAX_S = 20.0
# A dream the box dreamt after a visit (plan U3) is painted with nobody watching a stage, and
# always cold (an hour past keep-warm, no warm-up ran): its own deadline covers a cold load.
BUDGET_LATER_MAX_S = 90.0
LOCK_WAIT_LATER_MAX_S = 30.0
# The least a paint keeps for the render itself: its lock wait ends this much before its budget
# does, so a core that never frees answers "busy" (not counted) rather than "slow" (counted).
PAINT_MIN_S = 4.0
# One creature's paints and warms, however its page behaves: the page's own breaker is the
# page's, and a page can be anything.
PAINT_EVERY_S = 20.0
PAINTS_PER_DAY = 60
WARM_EVERY_S = 60.0
# A cell of a 9:16 grid at small is about 210×360: below that the model stops keeping to it
# (U4 measures tiny against it).
RESOLUTION = "small"

_STYLE = (
    "Pixel-art storybook illustration with chunky pixels, a small soft palette and gentle "
    "shapes, like a picture in a children's book. No text, no letters, no words, no captions, "
    "no speech bubbles."
)
_KID = "Soft colors and a cozy mood; nothing frightening, dark, sad or violent."
# The creature itself, as each face growbot-face.js draws looks.
_LOOKS: dict[str, str] = {
    "lantern": "a small round robot whose face is two big glowing lantern eyes",
    "ostrich": "a small friendly ostrich robot with a round body and a long neck",
    "robot": "a small boxy robot with a square screen face",
    "ember": "a small robot whose face is one warm glowing ember",
    "pixel": "a small robot with a blocky pixel face",
}
_ME = re.compile(r"\b(me|myself)\b", re.IGNORECASE)
# The render core's aspects, by width over height.
_CORE_ASPECTS: tuple[tuple[str, float], ...] = (
    ("wide", 16 / 9),
    ("landscape", 4 / 3),
    ("square", 1.0),
    ("portrait", 3 / 4),
    ("tall", 9 / 16),
)
_RATIO = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3})?)\s*[:/x]\s*(\d{1,3}(?:\.\d{1,3})?)\s*$")


def core_aspect(ratio: str) -> str:
    """The render core's aspect nearest the stage's `aspectRatio` ("16:9", "3:4", ...), by how
    far apart their shapes are: its strip crops rather than stretches, so near is enough."""
    m = _RATIO.match(ratio or "")
    w, h = (float(m.group(1)), float(m.group(2))) if m else (1.0, 1.0)
    if w <= 0 or h <= 0:
        w = h = 1.0
    want = math.log(w / h)
    return min(_CORE_ASPECTS, key=lambda a: abs(math.log(a[1]) - want))[0]


def _clip(text: str, cap: int) -> str:
    return " ".join(str(text or "").split())[:cap].strip()


@dataclass(frozen=True)
class Ask:
    """One paint, in the shape the stage sends: a grid of 3-4 beats, one picture, or (from a
    saved custom dream template) the told sentences and their scene words."""

    beats: tuple[str, ...] = ()
    picture: str = ""
    narration: tuple[str, ...] = ()
    scene: str = ""
    aspect: str = "1:1"

    @classmethod
    def of(
        cls,
        *,
        beats: list[str] | None = None,
        picture: str = "",
        narration: list[str] | None = None,
        scene: str = "",
        aspect: str = "1:1",
    ) -> Ask:
        kept = tuple(b for b in (_clip(b, BEAT_MAX) for b in (beats or [])[:BEATS_MAX]) if b)
        lines = tuple(n for n in (_clip(n, LINE_MAX) for n in (narration or [])[:LINES_MAX]) if n)
        return cls(kept, _clip(picture, BEAT_MAX), lines, _clip(scene, SCENE_MAX), aspect)

    @property
    def grid(self) -> bool:
        return len(self.beats) >= 3

    def empty(self) -> bool:
        return not (self.beats or self.picture or self.narration or self.scene)


def _with_look(text: str, look: str) -> str:
    """The beat's "me" (upstream's word for himself) as what he looks like, once."""
    return _ME.sub(look, text, count=1) if _ME.search(text) else text


def build_prompt(ask: Ask, *, face: str, kid: bool) -> tuple[str, str]:
    """(prompt, the render core's aspect) for one paint."""
    look = _LOOKS.get(face, _LOOKS["lantern"])
    tail = [_STYLE] + ([_KID] if kid else [])
    if ask.grid:
        cells = list(ask.beats)
        where = ("Top left", "Top right", "Bottom left", "Bottom right")
        parts = [
            "One tall picture divided into a 2 by 2 grid of four equal panels separated by thin "
            "plain gutters, read left to right, then top to bottom. Each panel is its own small "
            "scene from the same dream, in the same style and colors."
        ]
        for i, beat in enumerate(cells):
            parts.append(f"{where[i]} panel: {_with_look(beat, look)}.")
        if len(cells) == 3:
            parts.append(f"{where[3]} panel: a quiet empty background of the same place.")
        return " ".join(parts + tail), "tall"
    aspect = core_aspect(ask.aspect)
    if ask.picture or (ask.beats and not ask.narration):
        what = ask.picture or " ".join(ask.beats)
        return " ".join([f"A dream picture: {_with_look(what, look)}."] + tail), aspect
    said = " ".join(ask.narration)
    scene = f" The scene: {ask.scene}." if ask.scene else ""
    story = f"A dream picture of this little story: {_with_look(said, look)}" if said else ""
    lead = (story + scene).strip() or "A dream picture."
    return " ".join([lead] + tail), aspect


class Refused(Exception):
    def __init__(self, why: Refusal) -> None:
        super().__init__(why)
        self.why = why


@dataclass
class DreamArt:
    """The box's dream painter, one per api process (app.state.growbot_dream_art)."""

    render: ImageRenderService | None
    clock: Callable[[], float] = time.monotonic
    _warming: asyncio.Task[None] | None = field(default=None, repr=False)
    # persona -> when it last painted or warmed, and its paints in the current day.
    _painted: dict[str, float] = field(default_factory=dict, repr=False)
    _warmed: dict[str, float] = field(default_factory=dict, repr=False)
    _today: dict[str, tuple[int, int]] = field(default_factory=dict, repr=False)

    def allow(self, persona: str, op: Literal["paint", "warm"]) -> bool:
        """Whether this creature may paint (or warm) now, and if so it counts. A refusal is an
        honest "not now" (503 `busy`): a dream told as a storybook, never a counted failure."""
        now = self.clock()
        if op == "warm":
            if now - self._warmed.get(persona, -math.inf) < WARM_EVERY_S:
                return False
            self._warmed[persona] = now
            return True
        if now - self._painted.get(persona, -math.inf) < PAINT_EVERY_S:
            return False
        day = int(time.time() // 86400)
        on, n = self._today.get(persona, (day, 0))
        n = n if on == day else 0
        if n >= PAINTS_PER_DAY:
            return False
        self._painted[persona] = now
        self._today[persona] = (day, n + 1)
        return True

    def model(self) -> str | None:
        """The klein a dream paints on: the 4B, the fast one, or the other when the owner
        switched the 4B off or removed it in Settings. None turns pictures off."""
        # Blank, which prefers the 4B: named, a removed 4B would refuse instead of falling over.
        return self.render.resolved("generate") if self.render is not None else None

    def on(self) -> bool:
        """Whether this box can paint at all: the render core is wired and a klein it may use is
        installed (removing both in the PWA turns pictures off)."""
        return self.model() is not None

    def warm(self) -> Literal["started", "busy", "off"]:
        """Start loading the painter for a dream about to land, and answer at once: the warm
        runs on in the background, so it never holds a sidecar worker."""
        render = self.render
        if render is None or not self.on():
            return "off"
        if self._warming is not None and not self._warming.done():
            return "started"
        if render.busy():
            return "busy"
        self._warming = asyncio.create_task(self._warm(render))
        return "started"

    async def _warm(self, render: ImageRenderService) -> None:
        try:
            with model_calls.about(purpose="Warming up for a creature's dream"):
                await render.warm(self.model())
        except RenderBusyError:
            log.info("growbot.dream_art.warm_busy")
        except NoRoomError as exc:
            log.info("growbot.dream_art.warm_no_room", reason=str(exc))
        except Exception:  # noqa: BLE001 — a warm is a convenience; the paint says what failed
            log.warning("growbot.dream_art.warm_failed", exc_info=True)

    async def paint(
        self,
        ask: Ask,
        *,
        face: str,
        kid: bool,
        budget_s: float,
        later: bool = False,
        resolution: str = RESOLUTION,
    ) -> bytes:
        """The picture's PNG, or Refused. The whole paint, waits included, runs inside
        `budget_s`: past it the render is canceled, which interrupts ComfyUI, so no picture
        keeps painting after the stage has given up."""
        render = self.render
        if render is None or not self.on():
            raise Refused("off")
        budget = max(0.0, min(budget_s, BUDGET_LATER_MAX_S if later else BUDGET_MAX_S))
        wait_max = LOCK_WAIT_LATER_MAX_S if later else LOCK_WAIT_MAX_S
        prompt, aspect = build_prompt(ask, face=face, kid=kid)
        loop = asyncio.get_running_loop()
        start = loop.time()
        warming = self._warming if self._warming is not None and not self._warming.done() else None
        if warming is None and render.busy():
            raise Refused("busy")
        model = self.model()
        cold = warming is not None or model is None or not render.is_warm(model)
        if warming is None and cold and self.warm() == "started":
            # The load runs as a warm, shielded below, so a paint that runs out of time leaves
            # the painter loading rather than canceling the load with it.
            warming = self._warming
        try:
            async with asyncio.timeout(budget):
                if warming is not None:
                    # Shielded: the warm is the next dream's too, whatever happens to this one.
                    # Bounded only by the budget, so a long load is still this paint's ("cold").
                    await asyncio.shield(warming)
                    if model is None or not render.is_warm(model):
                        # The warm loaded nothing (keep-warm 0, no room, a failure): the load is
                        # this paint's own now, and running out of time cancels it, so it is slow.
                        cold = False
                    if render.busy() and (self._warming is None or self._warming.done()):
                        # Our warm is over and something else holds the core now.
                        raise Refused("busy")
                left = budget - (loop.time() - start)
                with model_calls.about(purpose="Painting a creature's dream"):
                    png, _spec, _stats = await render.render_generate(
                        prompt=prompt,
                        aspect=aspect,
                        resolution=resolution,
                        model=model,
                        lock_wait_s=max(0.0, min(wait_max, left - PAINT_MIN_S)),
                    )
        except TimeoutError:
            raise Refused("cold" if cold else "slow") from None
        except RenderBusyError:
            raise Refused("busy") from None
        except NoRoomError as exc:
            log.info("growbot.dream_art.no_room", reason=str(exc))
            raise Refused("no_room") from None
        except (ModelNotInstalledError, RenderValidationError):
            # Not installed, or every klein switched off since the core last read the switches.
            raise Refused("off") from None
        except (ImageGenError, OSError):
            log.warning("growbot.dream_art.failed", exc_info=True)
            raise Refused("broken") from None
        log.info(
            "growbot.dream_art.painted",
            grid=ask.grid,
            aspect=aspect,
            later=later,
            resolution=resolution,
            seconds=round(loop.time() - start, 1),
        )
        return png


def data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
