"""A counted meal corrected in words (FOOD_TRACKER_PLAN.md F9b).

The owner tells the meal what the count got wrong ("I used ground turkey instead of beef"),
and this pass shows the vision model the meal's photos, its note, the numbered lines as served
and the correction, and asks for the meal's lines again with only that change made. Lines it
hands back unchanged keep their own rows, so the owner's fixes survive (`FoodRepo.apply_adjust`);
a meal with an after photo is then judged against the new lines in the same job, so it never
sits counted whole when part of it was left.

One `vision.meal` call, `local_only` like the estimate: the photos never leave the box. Runs as
the `food_adjust` worker action, narrowed to the tracker's domain. A failure marks the pass
`failed` (the sheet's Try again) and leaves the lines as they were, still counted on the day.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext
from jbrain.food.leftovers import FoodLeftovers
from jbrain.food.logic import local_time, parse_adjust
from jbrain.food.repo import AdjustInput, FoodRepo
from jbrain.ingest.imageprep import downscale_for_vision
from jbrain.llm import LlmImage, LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.storage import BlobStore
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger()

_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "vision_meal_adjust.prompt")
ADJUST_TASK = _PROMPT.name
_MAX_TOKENS = int(_PROMPT.config.get("max_tokens", 6144))

FOOD_ADJUST_KIND = "food_adjust"

# In-code only, like `food_estimate`: the API enqueues it directly, no trigger seeds it.
FOOD_ADJUST_SPEC = ActionSpec(
    name=FOOD_ADJUST_KIND,
    version=1,
    handler=FOOD_ADJUST_KIND,
    domain_optional=False,
    mutating=True,
    cost_class="standard",
    dedup_key_expr="meal_id",
    description="Recount a meal's foods from the owner's correction in words.",
    category="note",
)


def user_text(inp: AdjustInput) -> str:
    local = local_time(inp.eaten_at, inp.tz_offset_minutes)
    parts = [f"Eaten at {local:%A %H:%M} local time."]
    if not inp.photos:
        parts.append("There is no photo of this meal.")
    if inp.note_text:
        parts.append(f"The owner's original note:\n<note>\n{inp.note_text}\n</note>")
    listed = "\n".join(
        f"{n}. {line.name}: {line.served.grams:g} g, {line.served.kcal:g} kcal,"
        f" {line.served.protein_g:g} g protein, {line.served.carbs_g:g} g carbs,"
        f" {line.served.fat_g:g} g fat"
        + (" (weighed by the owner)" if line.source == "owner" else "")
        for n, line in enumerate(inp.lines, start=1)
    )
    parts.append(f"The foods as counted:\n{listed}")
    if inp.usuals:
        usuals = "\n".join(f"- {u.name}: {u.grams:g} g, {u.kcal:g} kcal" for u in inp.usuals)
        parts.append(
            "The owner's usual foods. When an item is one of these, name it exactly as"
            f" listed and use its numbers:\n{usuals}"
        )
    parts.append(f"The owner's correction:\n<correction>\n{inp.text}\n</correction>")
    return "\n\n".join(parts)


def _image(raw: bytes, media: str) -> LlmImage:
    data, media_type = downscale_for_vision(raw, media or "image/jpeg")
    return LlmImage(media_type=media_type, data=base64.b64encode(data).decode("ascii"))


class FoodAdjuster:
    def __init__(
        self, maker: async_sessionmaker[AsyncSession], blobs: BlobStore, router: LlmRouter
    ) -> None:
        self._repo = FoodRepo(maker)
        self._blobs = blobs
        self._router = router
        self._leftovers = FoodLeftovers(maker, blobs, router)

    async def run(self, payload: dict[str, Any], ctx: SessionContext) -> None:
        meal_id = str(payload["meal_id"])
        inp = await self._repo.adjust_input(ctx, meal_id)
        if inp is None:
            log.info("food.adjust_skipped", meal_id=meal_id)
            return
        try:
            images = [_image(await self._blobs.get(sha), media) for sha, media in inp.photos]
            result = await self._router.complete(
                ADJUST_TASK,
                system=_PROMPT.render(),
                user_text=user_text(inp),
                images=images,
                json_schema=_PROMPT.output_schema,
                max_tokens=_MAX_TOKENS,
                strength=_PROMPT.strength,
                # The owner's plate and words: refuse a route that would send them off the box.
                local_only=True,
            )
            parsed = parse_adjust(result.parsed, len(inp.lines), inp.usuals)
            if parsed is None:
                raise ValueError("the answer had no lines")
            drafts, note = parsed
            meal = await self._repo.apply_adjust(ctx, inp, drafts, note)
        except Exception as exc:  # noqa: BLE001 — any failure is the sheet's Try again
            log.warning("food.adjust_failed", meal_id=meal_id, error=repr(exc))
            # Never left `estimating`: the sheet would wait on a pass that is not coming.
            await self._repo.fail_adjust(ctx, inp)
            return
        if meal is not None and meal.leftovers_status == "estimating":
            await self._leftovers.work_out(ctx, meal_id)
