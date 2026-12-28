"""The meal estimate with the LLM faked: what the vision call is sent, how its answer
becomes lines, and that any failure parks the meal as `failed` for Try again."""

import io
import json
from datetime import UTC, datetime
from typing import Any

from PIL import Image

from jbrain.db.session import SessionContext
from jbrain.food.estimate import MEAL_TASK, FoodEstimator, estimate_items, user_text
from jbrain.food.logic import ItemDraft, UsualRef
from jbrain.food.repo import EstimateInput
from jbrain.llm import FakeLlmClient, LlmRouter

CTX = SessionContext(principal_id="p", principal_kind="owner", domain_scopes=("health",))
TOAST = UsualRef(
    id="00000000-0000-0000-0000-0000000000aa",
    name="Toast with butter",
    grams=45.0,
    kcal=160.0,
    protein_g=4.0,
    carbs_g=20.0,
    fat_g=7.0,
)


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "orange").save(buf, format="PNG")
    return buf.getvalue()


def _input(
    *, photo: bool = True, note: str | None = "2 eggs", usuals=(TOAST,), photos: int = 1
) -> EstimateInput:
    return EstimateInput(
        meal_id="00000000-0000-0000-0000-000000000001",
        domain="health",
        note_text=note,
        eaten_at=datetime(2026, 12, 26, 14, 5, tzinfo=UTC),
        tz_offset_minutes=-360,
        photos=[(f"abc{i}", "image/png") for i in range(photos)] if photo else [],
        usuals=list(usuals),
    )


def _router(fake: FakeLlmClient) -> LlmRouter:
    return LlmRouter({"local": fake}, {MEAL_TASK: ("local", "test-vision")})


ANSWER = json.dumps(
    {
        "items": [
            {
                "name": "fried eggs",
                "grams": 100,
                "kcal": 180,
                "protein_g": 12,
                "carbs_g": 1,
                "fat_g": 14,
                "usual": None,
            },
            {
                "name": "toast",
                "grams": 30,
                "kcal": 90,
                "protein_g": 3,
                "carbs_g": 15,
                "fat_g": 1,
                "usual": "toast with butter",
            },
            {
                "name": "giant",
                "grams": 50000,
                "kcal": 99999,
                "protein_g": 1,
                "carbs_g": 1,
                "fat_g": 1,
            },
        ]
    }
)


async def test_photo_meal_sends_the_image_schema_and_usuals() -> None:
    fake = FakeLlmClient([ANSWER])
    drafts = await estimate_items(_router(fake), _input(), [_png()])
    call = fake.calls[0]
    assert len(call["images"]) == 1
    assert call["json_schema"]["required"] == ["items"]
    assert "Toast with butter: 45 g, 160 kcal" in call["user_text"]
    assert "2 eggs" in call["user_text"]
    # 14:05 UTC at UTC-6 is 08:05 on the owner's clock.
    assert "Saturday 08:05" in call["user_text"]
    assert [d.name for d in drafts] == ["fried eggs", "Toast with butter", "giant"]
    assert drafts[1].source == "usual" and drafts[1].kcal == 160.0
    assert drafts[2].grams == 3000.0 and drafts[2].kcal == 5000.0


async def test_a_note_only_meal_is_estimated_from_text_alone() -> None:
    fake = FakeLlmClient([json.dumps({"items": []})])
    drafts = await estimate_items(_router(fake), _input(photo=False, usuals=()), [])
    call = fake.calls[0]
    assert call["images"] == []
    assert "no photo" in call["user_text"]
    assert "usual foods" not in call["user_text"]
    assert drafts == []


async def test_every_photo_of_a_meal_goes_to_the_model_in_order() -> None:
    fake = FakeLlmClient([json.dumps({"items": []})])
    await estimate_items(_router(fake), _input(photos=3), [_png(), _png(), _png()])
    call = fake.calls[0]
    assert len(call["images"]) == 3
    assert "3 photos of this one meal" in call["user_text"]
    assert "Count each food once" in call["user_text"]
    # The schema is the strict one either way: every property required (#2970).
    item = call["json_schema"]["properties"]["items"]["items"]
    assert set(item["required"]) == set(item["properties"])


def test_one_photo_says_nothing_of_several() -> None:
    assert "photos of this one meal" not in user_text(_input())


def test_user_text_says_when_there_is_no_note() -> None:
    assert "typed no note" in user_text(_input(note=None))


class _Blobs:
    def __init__(self) -> None:
        self.read: list[str] = []

    async def get(self, sha256: str) -> bytes:
        self.read.append(sha256)
        return _png()


class _Repo:
    def __init__(self, inp: EstimateInput | None) -> None:
        self.inp = inp
        self.statuses: list[str] = []
        self.applied: list[tuple[list[ItemDraft], str]] = []
        # The words each job counted from, passed back so a retext can make it stale.
        self.counted: list[object] = []

    async def estimate_input(self, ctx: SessionContext, meal_id: str) -> EstimateInput | None:
        assert ctx is CTX
        return self.inp

    async def fail_estimate(
        self,
        ctx: SessionContext,
        meal_id: str,
        counted: object,
        analysis: str | None = None,
        run: int | None = None,
    ) -> None:
        self.statuses.append("failed")
        self.counted.append(counted)

    async def apply_estimate(
        self,
        ctx: SessionContext,
        meal_id: str,
        drafts: list[ItemDraft],
        model: str,
        counted: object,
        analysis: str | None = None,
        run: int | None = None,
    ) -> None:
        self.applied.append((list(drafts), model))
        self.counted.append(counted)


def _estimator(fake: FakeLlmClient, repo: _Repo, blobs: _Blobs) -> FoodEstimator:
    est = FoodEstimator(None, blobs, _router(fake))  # type: ignore[arg-type]
    est._repo = repo  # type: ignore[assignment]
    return est


async def test_handler_reads_every_photo_of_the_meal() -> None:
    fake = FakeLlmClient([ANSWER])
    repo, blobs = _Repo(_input(photos=2)), _Blobs()
    await _estimator(fake, repo, blobs).estimate({"meal_id": "m"}, CTX)
    assert blobs.read == ["abc0", "abc1"]
    assert len(fake.calls[0]["images"]) == 2


async def test_handler_writes_the_estimate_and_the_model_it_ran_on() -> None:
    repo, blobs = _Repo(_input()), _Blobs()
    await _estimator(FakeLlmClient([ANSWER]), repo, blobs).estimate({"meal_id": "m"}, CTX)
    assert blobs.read == ["abc0"]
    assert repo.statuses == []
    drafts, model = repo.applied[0]
    assert len(drafts) == 3 and model == "local:test-vision"
    assert repo.counted == [_input().note_text]


async def test_handler_marks_failed_when_the_model_answer_is_unusable() -> None:
    repo = _Repo(_input(photo=False))
    payload: dict[str, Any] = {"meal_id": "m"}
    await _estimator(FakeLlmClient(['{"nope": 1}']), repo, _Blobs()).estimate(payload, CTX)
    assert repo.statuses == ["failed"] and repo.applied == []
    assert repo.counted == [_input(photo=False).note_text]


async def test_handler_marks_failed_when_the_call_raises() -> None:
    repo = _Repo(_input(photo=False))
    await _estimator(FakeLlmClient(["not json at all"]), repo, _Blobs()).estimate(
        {"meal_id": "m"}, CTX
    )
    assert repo.statuses == ["failed"]


async def test_handler_skips_a_meal_that_is_gone() -> None:
    repo, fake = _Repo(None), FakeLlmClient([ANSWER])
    await _estimator(fake, repo, _Blobs()).estimate({"meal_id": "m"}, CTX)
    assert fake.calls == [] and repo.statuses == [] and repo.applied == []


async def test_the_estimate_never_leaves_the_box() -> None:
    """Health photos: a route moved to a cloud model is refused, not followed."""
    cloud = FakeLlmClient([ANSWER])
    router = LlmRouter({"xai": cloud}, {MEAL_TASK: ("xai", "grok")})
    repo = _Repo(_input(photo=False))
    est = FoodEstimator(None, _Blobs(), router)  # type: ignore[arg-type]
    est._repo = repo  # type: ignore[assignment]
    await est.estimate({"meal_id": "m"}, CTX)
    assert cloud.calls == [] and repo.statuses == ["failed"]
