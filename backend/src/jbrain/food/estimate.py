"""The meal estimate: one `vision.meal` call over the photo and the owner's note,
clamped and snapped to the owner's usuals, written back as the meal's lines
(docs/plans/FOOD_TRACKER_PLAN.md §4).

Runs as the `food_estimate` worker action, narrowed to the meal's domain (`general` since F5), so
the job can read nothing outside it. A failure marks the meal `failed` rather than
retrying on its own: the sheet's Try again is the retry, and the owner is watching it.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext
from jbrain.food.logic import ItemDraft, local_time, parse_estimate
from jbrain.food.repo import EstimateInput, FoodRepo
from jbrain.ingest.imageprep import downscale_for_vision
from jbrain.llm import LlmImage, LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.storage import BlobStore
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger()

_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "vision_meal.prompt")
MEAL_TASK = _PROMPT.name
MEAL_STRENGTH = _PROMPT.strength
MEAL_SCHEMA = _PROMPT.output_schema
_MAX_TOKENS = int(_PROMPT.config.get("max_tokens", 6144))

FOOD_ESTIMATE_KIND = "food_estimate"

# In-code only, like `emr_parse`: the API enqueues it directly, no trigger seeds it.
FOOD_ESTIMATE_SPEC = ActionSpec(
    name=FOOD_ESTIMATE_KIND,
    version=1,
    handler=FOOD_ESTIMATE_KIND,
    domain_optional=False,
    mutating=True,
    cost_class="standard",
    dedup_key_expr="meal_id",
    description="Estimate a meal's foods and calories from its photo and note.",
    category="note",
)


def user_text(inp: EstimateInput) -> str:
    local = local_time(inp.eaten_at, inp.tz_offset_minutes)
    parts = [f"Eaten at {local:%A %H:%M} local time."]
    if inp.note_text:
        parts.append(f"The owner's note:\n<note>\n{inp.note_text}\n</note>")
    else:
        parts.append("The owner typed no note.")
    if inp.photo_sha256 is None:
        parts.append("There is no photo: estimate from the note alone.")
    if inp.usuals:
        listed = "\n".join(f"- {u.name}: {u.grams:g} g, {u.kcal:g} kcal" for u in inp.usuals)
        parts.append(
            "The owner's usual foods. When an item is one of these, name it exactly as"
            f" listed and use its numbers:\n{listed}"
        )
    return "\n\n".join(parts)


async def estimate_items(
    router: LlmRouter,
    inp: EstimateInput,
    photo: bytes | None,
) -> list[ItemDraft]:
    images: list[LlmImage] = []
    if photo is not None:
        data, media_type = downscale_for_vision(photo, inp.photo_media_type or "image/jpeg")
        images.append(LlmImage(media_type=media_type, data=base64.b64encode(data).decode("ascii")))
    result = await router.complete(
        MEAL_TASK,
        system=_PROMPT.render(),
        user_text=user_text(inp),
        images=images,
        json_schema=MEAL_SCHEMA,
        max_tokens=_MAX_TOKENS,
        strength=MEAL_STRENGTH,
        # A meal photo is of the owner's home and plate: refuse a route that would send it
        # off the box, rather than follow one somebody moved to a cloud model.
        local_only=True,
    )
    return parse_estimate(result.parsed, inp.usuals)


class FoodEstimator:
    def __init__(
        self, maker: async_sessionmaker[AsyncSession], blobs: BlobStore, router: LlmRouter
    ) -> None:
        self._repo = FoodRepo(maker)
        self._blobs = blobs
        self._router = router

    async def estimate(self, payload: dict[str, Any], ctx: SessionContext) -> None:
        meal_id = str(payload["meal_id"])
        inp = await self._repo.estimate_input(ctx, meal_id)
        if inp is None:
            log.info("food.estimate_skipped", meal_id=meal_id, reason="meal gone")
            return
        try:
            photo = await self._blobs.get(inp.photo_sha256) if inp.photo_sha256 else None
            drafts = await estimate_items(self._router, inp, photo)
            provider, model = await self._router.effective_spec(MEAL_TASK, MEAL_STRENGTH)
        except Exception as exc:  # noqa: BLE001 — any failure is the sheet's Try again, not a retry loop
            log.warning("food.estimate_failed", meal_id=meal_id, error=repr(exc))
            await self._repo.fail_estimate(ctx, meal_id, inp.note_text)
            return
        # The words it counted from: a retext while the model ran makes this answer stale.
        await self._repo.apply_estimate(ctx, meal_id, drafts, f"{provider}:{model}", inp.note_text)
