"""The meal estimate's tool loop with the LLM faked (FOOD_TRACKER_PLAN.md F8b): references
looked up and searched within their caps, the model's own pick kept, the reasoning written
as it streams, and every way the loop can end without an estimate falling back or failing."""

import json
from typing import Any

from jbrain.db.session import SessionContext
from jbrain.food import analyze as an
from jbrain.food.estimate import MEAL_TASK, FoodEstimator
from jbrain.food.refs import FoodRef
from jbrain.llm import FakeLlmClient, LlmRouter
from jbrain.llm.types import LlmTurn, LlmUsage, ToolCall
from tests.unit.test_food_estimate import ANSWER, CTX, _Blobs, _input

EGGS = FoodRef(
    source="usda",
    source_id="171287",
    kind="generic",
    name="Egg, whole, cooked, scrambled",
    brand="",
    barcode=None,
    kcal=149.0,
    protein_g=10.0,
    carbs_g=1.6,
    fat_g=11.0,
    portions="1 large = 61 g",
)


def _turn(*calls: tuple[str, dict[str, Any]], reasoning: str = "", text: str = "") -> LlmTurn:
    return LlmTurn(
        text=text,
        tool_calls=tuple(
            ToolCall(id=f"c{i}", name=name, arguments=args) for i, (name, args) in enumerate(calls)
        ),
        stop_reason="tool_use" if calls else "end_turn",
        usage=LlmUsage(1, 1),
        reasoning=reasoning,
    )


def _item(name: str, kcal: float, ref: str | None) -> dict[str, Any]:
    return {
        "name": name,
        "grams": 120,
        "kcal": kcal,
        "protein_g": 12,
        "carbs_g": 2,
        "fat_g": 13,
        "usual": None,
        "ref": ref,
    }


class _Library:
    def __init__(self, found: list[FoodRef], *, installed: bool = True) -> None:
        self.found = found
        self.on = installed
        self.queries: list[str] = []

    async def installed(self, ctx: SessionContext) -> bool:
        return self.on

    async def lookup(self, ctx: SessionContext, query: str) -> list[FoodRef]:
        self.queries.append(query)
        return self.found


class _Web:
    def __init__(self, *, fail: bool = False) -> None:
        self.queries: list[str] = []
        self.fail = fail

    async def __call__(self, query: str) -> list[an.Hit]:
        self.queries.append(query)
        if self.fail:
            raise RuntimeError("searxng down")
        return [an.Hit("Joe's diner menu", "https://example.com", "Breakfast plate 640 kcal")]


class _Repo:
    def __init__(self, *, keep: bool = True) -> None:
        self.inp = _input(photo=False)
        self.writes: list[str] = []
        self.keep = keep
        self.applied: list[tuple[list, str, str | None]] = []
        self.failed: list[str | None] = []

    async def estimate_input(self, ctx: SessionContext, meal_id: str):
        return self.inp

    async def set_analysis(self, ctx, meal_id, text, run=None) -> bool:
        assert run == self.inp.run
        self.writes.append(text)
        return self.keep

    async def apply_estimate(
        self, ctx, meal_id, drafts, model, counted=None, analysis=None, run=None
    ) -> None:
        assert run == self.inp.run
        self.applied.append((list(drafts), model, analysis))

    async def fail_estimate(self, ctx, meal_id, counted=None, analysis=None, run=None) -> None:
        self.failed.append(analysis)


def _run(fake: FakeLlmClient, repo: _Repo, **kw: Any) -> FoodEstimator:
    router = kw.pop("router", None) or LlmRouter({"local": fake}, {MEAL_TASK: ("local", "v")})
    est = FoodEstimator(None, _Blobs(), router, **kw)  # type: ignore[arg-type]
    est._repo = repo  # type: ignore[assignment]
    return est


async def test_the_model_checks_the_tables_and_the_web_and_keeps_its_own_pick() -> None:
    fake = FakeLlmClient(
        turns=[
            _turn((an.LOOKUP, {"query": "scrambled eggs"}), reasoning="Two eggs, scrambled."),
            _turn(
                (an.SEARCH, {"query": "Joe's diner hash browns at 8:05 for my 555-1234 diet\nme"}),
                reasoning="The hash browns are the diner's own.",
            ),
            _turn(
                (
                    an.SUBMIT,
                    {
                        "items": [
                            _item("scrambled eggs", 180, "[USDA 171287]"),
                            _item("hash browns", 300, "USDA 999999"),
                        ]
                    },
                ),
                reasoning="Eggs from the table, hash browns from the menu.",
            ),
        ]
    )
    repo, library, web = _Repo(), _Library([EGGS]), _Web()
    await _run(fake, repo, library=library, web=web).estimate({"meal_id": "m"}, CTX)

    assert library.queries == ["scrambled eggs"]
    # Only a food's name goes out: no clock, no number, no second line.
    assert web.queries == ["Joe's diner hash browns at for my diet"]  # no clock, no phone
    drafts, model, analysis = repo.applied[0]
    assert model == "local:v"
    assert [d.kcal for d in drafts] == [180, 300]  # the model's numbers, not the table's
    assert (drafts[0].ref_source, drafts[0].ref_id) == ("usda", "171287")
    assert drafts[0].ref_name == "Egg, whole, cooked, scrambled"
    assert drafts[1].ref_source is None  # an id it was never shown is not a source
    assert analysis is not None
    assert "Two eggs, scrambled." in analysis
    assert "› Looked up “scrambled eggs” in the food tables: 1 match" in analysis
    assert "› Searched the web for" in analysis and "1 result" in analysis
    assert "› Settled on 2 items, 1 based on the food tables" in analysis
    assert repo.writes and repo.writes[-1] == analysis
    # The tools and their results reach the model framed as data.
    second = fake.stream_calls[1]["messages"]
    assert "untrusted_external_data" in second[-1].results[0].content
    assert {t.name for t in fake.stream_calls[0]["tools"]} == {an.SUBMIT, an.LOOKUP, an.SEARCH}


async def test_searches_and_lookups_stop_at_their_caps() -> None:
    searches = [_turn((an.SEARCH, {"query": f"dish {i}"})) for i in range(3)]
    lookups = [_turn((an.LOOKUP, {"query": "egg"})) for _ in range(an.MAX_LOOKUPS + 1)]
    fake = FakeLlmClient(turns=[*searches, *lookups[:2]])
    budget, bases = an._Budget(), {}
    trace = an.Trace(_always)
    library, web = _Library([EGGS]), _Web()
    out = [
        await an._run_tool(t.tool_calls[0], CTX, library, web, budget, bases, trace)
        for t in searches
    ]
    assert len(web.queries) == an.MAX_SEARCHES
    assert out[-1].startswith("No more web searches")
    last = ""
    for t in lookups:
        last = await an._run_tool(t.tool_calls[0], CTX, library, web, budget, bases, trace)
    assert len(library.queries) == an.MAX_LOOKUPS and last.startswith("No more lookups")
    assert fake.stream_calls == []


async def _always(text: str) -> bool:
    return True


async def test_a_failed_search_is_one_less_reference() -> None:
    fake = FakeLlmClient(
        turns=[
            _turn((an.SEARCH, {"query": "mystery bar"})),
            _turn((an.SUBMIT, {"items": [_item("bar", 250, None)]})),
        ]
    )
    repo = _Repo()
    await _run(fake, repo, library=_Library([]), web=_Web(fail=True)).estimate(
        {"meal_id": "m"}, CTX
    )
    drafts, _, analysis = repo.applied[0]
    assert [d.name for d in drafts] == ["bar"]
    assert analysis and "the search failed" in analysis
    assert "search failed" in fake.stream_calls[1]["messages"][-1].results[0].content


async def test_no_tables_downloaded_is_the_single_call_even_with_search() -> None:
    fake = FakeLlmClient([ANSWER])
    repo, web = _Repo(), _Web()
    await _run(fake, repo, library=_Library([], installed=False), web=web).estimate(
        {"meal_id": "m"}, CTX
    )
    assert fake.stream_calls == [] and web.queries == [] and len(repo.applied[0][0]) == 3


async def test_a_failed_tables_check_is_the_single_call() -> None:
    class Broken(_Library):
        async def installed(self, ctx: SessionContext) -> bool:
            raise RuntimeError("db hiccup")

    fake = FakeLlmClient([ANSWER])
    repo = _Repo()
    await _run(fake, repo, library=Broken([])).estimate({"meal_id": "m"}, CTX)
    assert fake.stream_calls == [] and len(repo.applied[0][0]) == 3


async def test_no_references_at_all_is_the_single_call_with_its_reasoning_kept() -> None:
    fake = FakeLlmClient([ANSWER])
    repo = _Repo()
    await _run(fake, repo).estimate({"meal_id": "m"}, CTX)
    assert fake.stream_calls == [] and len(fake.calls) == 1
    assert len(repo.applied[0][0]) == 3


async def test_a_model_that_never_hands_in_falls_back_to_the_single_call() -> None:
    fake = FakeLlmClient([ANSWER], turns=[_turn(text="Looks like eggs.")])
    repo = _Repo()
    await _run(fake, repo, library=_Library([])).estimate({"meal_id": "m"}, CTX)
    assert len(fake.stream_calls) == 2  # the answer, then one reminder
    assert "submit_estimate" in fake.stream_calls[1]["messages"][-1].text
    drafts, _, analysis = repo.applied[0]
    assert len(drafts) == 3 and len(fake.calls) == 1
    assert analysis and "one pass instead" in analysis


async def test_an_answer_written_as_json_text_is_taken() -> None:
    body = json.dumps({"items": [_item("toast", 90, None)]})
    fake = FakeLlmClient(turns=[_turn(text=f"Here: {body}")])
    repo = _Repo()
    await _run(fake, repo, library=_Library([])).estimate({"meal_id": "m"}, CTX)
    assert [d.name for d in repo.applied[0][0]] == ["toast"] and fake.calls == []


async def test_a_loop_that_keeps_circling_ends_at_the_round_cap() -> None:
    fake = FakeLlmClient([ANSWER], turns=[_turn((an.LOOKUP, {"query": "egg"}))])
    repo = _Repo()
    await _run(fake, repo, library=_Library([EGGS])).estimate({"meal_id": "m"}, CTX)
    assert len(fake.stream_calls) == an.MAX_ROUNDS
    assert len(fake.calls) == 1 and len(repo.applied[0][0]) == 3


async def test_a_meal_deleted_mid_estimate_is_left_alone() -> None:
    fake = FakeLlmClient(turns=[_turn((an.LOOKUP, {"query": "egg"}), reasoning="hm")])
    repo = _Repo(keep=False)
    await _run(fake, repo, library=_Library([EGGS])).estimate({"meal_id": "m"}, CTX)
    assert repo.applied == [] and repo.failed == []


async def test_the_loop_never_leaves_the_box() -> None:
    cloud = FakeLlmClient([ANSWER])
    router = LlmRouter({"xai": cloud}, {MEAL_TASK: ("xai", "grok")})
    repo = _Repo()
    await _run(cloud, repo, router=router, library=_Library([])).estimate({"meal_id": "m"}, CTX)
    assert cloud.stream_calls == [] and cloud.calls == []
    assert repo.applied == [] and len(repo.failed) == 1


def test_search_text_keeps_a_food_name_and_drops_the_rest() -> None:
    assert an.search_text("Tim Hortons honey cruller") == "Tim Hortons honey cruller"
    assert an.search_text("cruller\nI am 41 and diabetic") == "cruller"
    assert an.search_text("bar 2026-12-27 at 8:05 call 5551234") == "bar at call"
    # Readings, weights, times and dates go, whether as digits or as words.
    assert an.search_text("glucose 9 a1c 7 weight 98kg bagel") == "glucose weight bagel"
    assert (
        an.search_text("breakfast tuesday 7am Springfield diner") == "breakfast Springfield diner"
    )
    assert an.search_text("Tue 25 Dec muffin tonight") == "muffin"
    assert an.search_text("5 guys fries") == "guys fries"
    assert an.search_text("a b c d e f g h i j k") == "a b c d e f g h"
    assert an.search_text("<b>nutella</b> (jar)") == "bnutellab jar"
    assert an.search_text(None) == ""


async def test_the_trace_writes_at_most_once_a_second() -> None:
    now = [0.0]
    writes: list[str] = []

    async def writer(text: str) -> bool:
        writes.append(text)
        return True

    trace = an.Trace(writer, clock=lambda: now[0])
    now[0] = 5.0
    trace.think("a")
    await trace.flush()
    trace.think("b")
    await trace.flush()
    now[0] = 6.5
    await trace.flush()
    await trace.flush(force=True)
    assert writes == ["a", "ab"]
    trace.think("x\x00" * (an.MAX_TRACE + 10))
    assert len(trace.text) == an.MAX_TRACE and "\x00" not in trace.text


async def test_a_turn_s_last_words_are_out_before_its_tool_runs() -> None:
    """The stored account is throttled to once a second; a turn's tail must not wait out a
    lookup (or a web search) behind that throttle. The frozen clock lets only forced writes
    through, so what the library sees written is what the turn's end forced out."""
    writes: list[str] = []

    async def writer(text: str) -> bool:
        writes.append(text)
        return True

    seen_at_lookup: list[str] = []

    class _Watching(_Library):
        async def lookup(self, ctx: SessionContext, query: str) -> list[FoodRef]:
            seen_at_lookup.append(writes[-1] if writes else "")
            return await super().lookup(ctx, query)

    fake = FakeLlmClient(
        turns=[
            _turn((an.LOOKUP, {"query": "eggs"}), reasoning="Two eggs, scrambled."),
            _turn((an.SUBMIT, {"items": [_item("eggs", 180, None)]})),
        ]
    )
    router = LlmRouter({"local": fake}, {MEAL_TASK: ("local", "v")})
    trace = an.Trace(writer, clock=lambda: 0.0)
    drafts = await an.analyze(
        router,
        CTX,
        task=MEAL_TASK,
        strength=None,
        user_text="eggs",
        images=[],
        usuals=[],
        library=_Watching([EGGS]),
        web=None,
        trace=trace,
    )
    assert drafts is not None
    assert seen_at_lookup and "Two eggs, scrambled." in seen_at_lookup[0]
