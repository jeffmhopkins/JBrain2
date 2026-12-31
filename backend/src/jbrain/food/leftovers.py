"""What was left on the plate: the after photo's pass over a counted meal (FOOD_TRACKER_PLAN.md
F9).

The owner photographs a meal before eating it and, when they don't finish it, again after.
The meal is already counted line by line from the before pictures; this pass shows the vision
model those pictures, the after one and the numbered lines as served, and asks only what share
of each line is still on the plate. Each line is then scaled to what was eaten, keeping what
was served beside it (`FoodRepo.apply_leftovers`), so the owner's own fixes to a line survive
and a second after photo starts again from the plate as served.

One `vision.meal` call, `local_only` like the estimate: the photos never leave the box. Runs as
the `food_leftovers` worker action, narrowed to the tracker's domain; a failure marks the pass
`failed` (the sheet's Try again) and leaves the lines counted whole.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext
from jbrain.food.logic import parse_leftovers
from jbrain.food.repo import FoodRepo, LeftoversInput
from jbrain.ingest.imageprep import downscale_for_vision
from jbrain.llm import LlmImage, LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.storage import BlobStore
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger()

_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "vision_leftovers.prompt")
LEFTOVERS_TASK = _PROMPT.name
_MAX_TOKENS = int(_PROMPT.config.get("max_tokens", 4096))

FOOD_LEFTOVERS_KIND = "food_leftovers"

# In-code only, like `food_estimate`: the API enqueues it directly, no trigger seeds it.
FOOD_LEFTOVERS_SPEC = ActionSpec(
    name=FOOD_LEFTOVERS_KIND,
    version=1,
    handler=FOOD_LEFTOVERS_KIND,
    domain_optional=False,
    mutating=True,
    cost_class="standard",
    dedup_key_expr="meal_id",
    description="Work out how much of a meal was left from the photo taken after it.",
    category="note",
)


def user_text(inp: LeftoversInput) -> str:
    parts: list[str] = []
    if inp.before:
        shown = "photo" if len(inp.before) == 1 else f"{len(inp.before)} photos"
        parts.append(
            f"The first {shown} show the meal before eating. The LAST photo was taken after"
            " eating: it shows what was left."
        )
    else:
        parts.append(
            "There is no photo from before eating: the one photo was taken after eating and"
            " shows what was left. Judge against the amounts served below."
        )
    if inp.note_text:
        parts.append(f"What the owner said they had:\n<note>\n{inp.note_text}\n</note>")
    if inp.after_note:
        parts.append(
            "What the owner said, after eating, about what they ate or left. Where it and the"
            f" after photo disagree, go by what they said:\n<after>\n{inp.after_note}\n</after>"
        )
    listed = "\n".join(
        f"{n}. {line.name}: {line.grams:g} g served, {line.kcal:g} kcal"
        for n, line in enumerate(inp.lines, start=1)
    )
    parts.append(f"The foods as served:\n{listed}")
    return "\n\n".join(parts)


def _image(raw: bytes, media: str) -> LlmImage:
    data, media_type = downscale_for_vision(raw, media or "image/jpeg")
    return LlmImage(media_type=media_type, data=base64.b64encode(data).decode("ascii"))


class FoodLeftovers:
    def __init__(
        self, maker: async_sessionmaker[AsyncSession], blobs: BlobStore, router: LlmRouter
    ) -> None:
        self._repo = FoodRepo(maker)
        self._blobs = blobs
        self._router = router

    async def run(self, payload: dict[str, Any], ctx: SessionContext) -> None:
        await self.work_out(ctx, str(payload["meal_id"]))

    async def work_out(self, ctx: SessionContext, meal_id: str) -> None:
        inp = await self._repo.leftovers_input(ctx, meal_id)
        if inp is None:
            log.info("food.leftovers_skipped", meal_id=meal_id)
            return
        try:
            images = [_image(await self._blobs.get(sha), media) for sha, media in inp.before]
            images.append(_image(await self._blobs.get(inp.after[0]), inp.after[1]))
            result = await self._router.complete(
                LEFTOVERS_TASK,
                system=_PROMPT.render(),
                user_text=user_text(inp),
                images=images,
                json_schema=_PROMPT.output_schema,
                max_tokens=_MAX_TOKENS,
                strength=_PROMPT.strength,
                # The owner's plate, twice: refuse a route that would send it off the box.
                local_only=True,
            )
            parsed = parse_leftovers(result.parsed, len(inp.lines))
            if parsed is None:
                raise ValueError("the answer had no list of lines")
            shares, note = parsed
            await self._repo.apply_leftovers(
                ctx,
                inp,
                {inp.lines[place].item_id: left for place, left in shares.items()},
                note,
            )
        except Exception as exc:  # noqa: BLE001 — any failure is the sheet's Try again
            log.warning("food.leftovers_failed", meal_id=meal_id, error=repr(exc))
            # Never left `estimating`: the sheet would wait on a pass that is not coming.
            await self._repo.fail_leftovers(ctx, inp)
