"""The meal estimate over the photos and the owner's note, clamped and snapped to the owner's
usuals, written back as the meal's lines (docs/plans/FOOD_TRACKER_PLAN.md §4, F8b).

With the food tables downloaded, the estimate is `food.analyze`'s tool loop (the tables, and
a couple of web searches beside them), its reasoning written to the meal and streamed to the
open sheet as it lands (`food.live`). Without them,
or when the loop ends without an estimate, it is one `vision.meal` call, whose reasoning is
kept the same way.

Runs as the `food_estimate` worker action, narrowed to the meal's domain (`general` since F5), so
the job can read nothing outside it. A failure marks the meal `failed` rather than
retrying on its own: the sheet's Try again is the retry, and the owner is watching it.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext
from jbrain.food.analyze import Gone, Library, Trace, WebSearch, analyze
from jbrain.food.leftovers import FoodLeftovers
from jbrain.food.live import LivePublisher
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
    if not inp.photos:
        parts.append("There is no photo: estimate from the note alone.")
    elif len(inp.photos) > 1:
        parts.append(
            f"There are {len(inp.photos)} photos of this one meal: other foods, other angles or"
            " a label of what was eaten. Count each food once, even when it shows in more than"
            " one photo."
        )
    if inp.usuals:
        listed = "\n".join(f"- {u.name}: {u.grams:g} g, {u.kcal:g} kcal" for u in inp.usuals)
        parts.append(
            "The owner's usual foods. When an item is one of these, name it exactly as"
            f" listed and use its numbers:\n{listed}"
        )
    return "\n\n".join(parts)


def _images(inp: EstimateInput, photos: Sequence[bytes]) -> list[LlmImage]:
    """Each picture downscaled for the vision model, in the meal's order."""
    out: list[LlmImage] = []
    for (_, media), raw in zip(inp.photos, photos, strict=True):
        data, media_type = downscale_for_vision(raw, media or "image/jpeg")
        out.append(LlmImage(media_type=media_type, data=base64.b64encode(data).decode("ascii")))
    return out


async def estimate_items(
    router: LlmRouter,
    inp: EstimateInput,
    photos: Sequence[bytes],
) -> list[ItemDraft]:
    return (await _single(router, inp, _images(inp, photos)))[0]


async def _single(
    router: LlmRouter, inp: EstimateInput, images: list[LlmImage]
) -> tuple[list[ItemDraft], str]:
    """The one-call estimate and the reasoning the model gave for it."""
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
    return parse_estimate(result.parsed, inp.usuals), result.reasoning


class FoodEstimator:
    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        blobs: BlobStore,
        router: LlmRouter,
        *,
        library: Library | None = None,
        web: WebSearch | None = None,
    ) -> None:
        self._maker = maker
        self._repo = FoodRepo(maker)
        self._blobs = blobs
        self._router = router
        self._library = library
        self._web = web
        self._leftovers = FoodLeftovers(maker, blobs, router)

    async def _work_out(
        self, ctx: SessionContext, inp: EstimateInput, images: list[LlmImage], trace: Trace
    ) -> list[ItemDraft]:
        library = self._library
        if library is not None:
            try:
                installed = await library.installed(ctx)
            except Exception as exc:  # noqa: BLE001 — no tables is the single call, not a failed meal
                log.warning("food.refs_check_failed", meal_id=inp.meal_id, error=repr(exc))
                installed = False
            library = library if installed else None
        # The web is a reference beside the tables, not instead of them: with no tables the
        # loop would be rounds of searching for what the single call already guesses.
        if library is not None:
            try:
                drafts = await analyze(
                    self._router,
                    ctx,
                    task=MEAL_TASK,
                    strength=MEAL_STRENGTH,
                    user_text=user_text(inp),
                    images=images,
                    usuals=inp.usuals,
                    library=library,
                    web=self._web,
                    trace=trace,
                )
            except Gone:
                raise
            except Exception as exc:  # noqa: BLE001 — the loop is the better estimate, not the only one
                log.warning("food.analyze_failed", meal_id=inp.meal_id, error=repr(exc))
                drafts = None
            if drafts is not None:
                return drafts
            trace.step("Estimating from the photo and note in one pass instead")
            await trace.flush(force=True)
        drafts, reasoning = await _single(self._router, inp, images)
        trace.think(reasoning)
        return drafts

    async def estimate(self, payload: dict[str, Any], ctx: SessionContext) -> None:
        meal_id = str(payload["meal_id"])
        inp = await self._repo.estimate_input(ctx, meal_id)
        if inp is None:
            log.info("food.estimate_skipped", meal_id=meal_id, reason="meal gone")
            return
        trace = Trace(
            lambda text: self._repo.set_analysis(ctx, meal_id, text, inp.run),
            live=LivePublisher(self._maker, ctx, inp.meal_id, inp.run or 0),
        )
        try:
            photos = [await self._blobs.get(sha) for sha, _ in inp.photos]
            drafts = await self._work_out(ctx, inp, _images(inp, photos), trace)
            provider, model = await self._router.effective_spec(MEAL_TASK, MEAL_STRENGTH)
        except Gone:
            log.info("food.estimate_skipped", meal_id=meal_id, reason="meal gone or re-asked")
            return
        except Exception as exc:  # noqa: BLE001 — any failure is the sheet's Try again, not a retry loop
            log.warning("food.estimate_failed", meal_id=meal_id, error=repr(exc))
            await self._repo.fail_estimate(ctx, meal_id, inp.note_text, trace.text, inp.run)
            return
        # The words it counted from: a retext while the model ran makes this answer stale.
        meal = await self._repo.apply_estimate(
            ctx,
            meal_id,
            drafts,
            f"{provider}:{model}",
            inp.note_text,
            analysis=trace.text,
            run=inp.run,
        )
        # A recount of a meal that has an after photo: its new lines are judged against it in
        # this same job, so the meal never sits counted whole when part of it was left.
        if meal is not None and meal.leftovers_status == "estimating":
            await self._leftovers.work_out(ctx, meal_id)
