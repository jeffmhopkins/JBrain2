"""A stray foreign-script word in a streamed answer is held back and repaired before the owner
sees it (agent/script_guard.py), and the agent loop streams the repaired text."""

import asyncio

import pytest

from jbrain.agent import script_guard
from jbrain.agent.contracts import ReasoningReclassify, TextDelta
from jbrain.agent.loop import AgentLoop, ToolContext
from jbrain.agent.script_guard import (
    TASK,
    ScriptGuard,
    asked_scripts,
    foreign_runs,
    has_foreign,
    make_repairer,
    script_of,
)
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.db.session import SessionContext
from jbrain.llm import FakeLlmClient, LlmRouter, LlmTurn, LlmUsage, ToolCall, UserMessage
from jbrain.llm.slot_roles import SlotRole

ROUTES = {"agent.turn": ("local", "test-model"), TASK: ("local", "test-model")}
SLIP = "If you want, I can make it a圣诞-scarfed penguin to match the Christmas tree one."
FIXED = "If you want, I can make it a Christmas-scarfed penguin to match the Christmas tree one."


class Repairs:
    """A scripted repairer that records what it was asked."""

    def __init__(self, answer: list[str] | None | Exception):
        self.answer = answer
        self.calls: list[tuple[str, int, str]] = []

    async def __call__(self, passage: str, count: int, question: str) -> list[str] | None:
        self.calls.append((passage, count, question))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def guard(
    repairs: Repairs, *, owner_text: str = "add a penguin", sources: list[str] | None = None
) -> ScriptGuard:
    return ScriptGuard(repairs, owner_text=owner_text, question=owner_text, sources=sources or [])


async def stream(g: ScriptGuard, chunks: list[str]) -> list[str]:
    out = [await g.feed(c) for c in chunks]
    out.append(await g.flush())
    return out


def test_scripts_are_told_apart() -> None:
    assert script_of("圣") == "han"
    assert script_of("한") == "hangul"
    assert script_of("カ") == "kana"
    assert script_of("ж") == "cyrillic"
    assert script_of("ก") == "thai"
    for ch in "aé—€🙂ñ":
        assert script_of(ch) is None
    assert foreign_runs("a圣诞-b 한국 c") == [(1, 3), (6, 8)]
    assert not has_foreign("café — naïve 🙂")


async def test_a_slip_is_held_and_never_streamed() -> None:
    repairs = Repairs([" Christmas"])
    out = await stream(
        guard(repairs),
        [
            "If you want, I can make it a",
            "圣",
            "诞-scarfed penguin",
            " to match the Christmas tree one.",
        ],
    )
    assert "".join(out) == FIXED
    # Nothing from the held stretch went out before the repair answered.
    assert out[0] == "If you want, I can make it a"
    assert not any(has_foreign(part) for part in out)
    passage, count, question = repairs.calls[0]
    assert count == 1 and question == "add a penguin"
    assert "make it a⟦圣诞⟧-scarfed" in passage


async def test_a_stretch_closes_once_enough_clean_text_follows() -> None:
    repairs = Repairs([" Christmas"])
    g = guard(repairs)
    assert await g.feed("I can make it a圣诞-scarfed") == "I can make it a"
    released = await g.feed(" penguin to match the Christmas tree one.\n")
    assert released == " Christmas-scarfed penguin to match the Christmas tree one.\n"
    assert await g.flush() == ""


async def test_clean_text_streams_untouched_with_no_call() -> None:
    repairs = Repairs([])
    chunks = ["Plain ", "English, ", "café 🙂."]
    assert await stream(guard(repairs), chunks) == [*chunks, ""]
    assert repairs.calls == []


async def test_a_script_the_owner_wrote_is_meant() -> None:
    repairs = Repairs(["x"])
    text = "You wrote 圣诞快乐, which means Merry Christmas."
    out = await stream(guard(repairs, owner_text="what does 圣诞快乐 mean?"), [text])
    assert "".join(out) == text
    assert repairs.calls == []


async def test_a_run_quoted_from_a_tool_result_is_meant() -> None:
    repairs = Repairs(["x"])
    text = "The store is called 大和 and opens at nine tomorrow morning."
    out = await stream(guard(repairs, sources=["Store: 大和 (Yamato), opens 9am"]), [text])
    assert "".join(out) == text
    assert repairs.calls == []


async def test_code_fences_are_left_alone() -> None:
    repairs = Repairs(["x"])
    chunks = ["```python\n", 'print("你好")\n', "```\n", "Done."]
    out = await stream(guard(repairs), chunks)
    assert "".join(out) == "".join(chunks)
    assert repairs.calls == []


@pytest.mark.parametrize(
    "answer",
    [None, [], [" Christmas", "extra"], ["圣诞节"], RuntimeError("slot busy")],
    ids=["nothing", "too-few", "too-many", "still-foreign", "raises"],
)
async def test_an_unusable_repair_keeps_the_original(answer: list[str] | None | Exception) -> None:
    out = await stream(guard(Repairs(answer)), [SLIP])
    assert "".join(out) == SLIP


async def test_a_translation_the_owner_asked_for_stays_with_no_call() -> None:
    repairs = Repairs(["x"])
    text = "In Japanese you say ありがとう (arigatou) to thank someone politely."
    out = await stream(guard(repairs, owner_text="how to say thanks in Japanese"), [text])
    assert "".join(out) == text
    assert repairs.calls == []


async def test_an_unquoted_word_the_owner_asked_for_in_english_stays() -> None:
    repairs = Repairs([" crossing"])
    text = "You say 穿越 (chuānyuè) for crossing through a place, or 过 for a street."
    out = await stream(guard(repairs, owner_text="how do you say crossing in Chinese?"), [text])
    assert "".join(out) == text
    assert repairs.calls == []


@pytest.mark.parametrize(
    ("owner_text", "scripts"),
    [
        ("how do you say crossing in Chinese?", {"han", "cjk"}),
        ("translate this sign to Japanese please", {"kana", "han", "cjk"}),
        ("what's the Korean word for tree", {"hangul", "han", "cjk"}),
        ("write my name in kanji", {"kana", "han", "cjk"}),
        ("how is that spelled in Russian?", {"cyrillic"}),
        ("teach me some common Japanese phrases", {"kana", "han", "cjk"}),
        ("what's the Chinese symbol for luck", {"han", "cjk"}),
        ("how do Japanese people say thanks", {"kana", "han", "cjk"}),
        ("The aircraft is owned by a Chinese company. Who flew it?", set()),
        ("Japanese restaurants near me", set()),
        ("I took a class in Chinese history", set()),
        ("we got Chinese for dinner", set()),
        ("I'm interested in Japanese culture", set()),
        ("what is popular in japanese anime", set()),
        ("translate it and send to chinese suppliers", set()),
        ("is there a Chinese version of the app", set()),
    ],
)
def test_asking_for_a_language_is_told_from_talking_about_one(
    owner_text: str, scripts: set[str]
) -> None:
    assert asked_scripts(owner_text) == scripts


# The slips seen on the box (2026-12-14..26) and the meant runs beside them.
REAL_SLIPS = [
    ("I can make it a圣诞-scarfed penguin, or drop both into one diorama.", " Christmas"),
    ("with zero tool calls in the turn, or a turn以\n", " where"),
    ("his silence isn't empty — it's *full*,压 pressing against the inside of him.", " pressure"),
    ("whether it was innocent穿越 or something more sinister) is still speculation.", " trespass"),
]


@pytest.mark.parametrize(("text", "word"), REAL_SLIPS)
async def test_the_slips_seen_on_the_box_are_repaired(text: str, word: str) -> None:
    repairs = Repairs([word])
    out = await guard(repairs, owner_text="I was told there was a reddit page?").repair_text(text)
    assert not has_foreign(out)
    assert len(repairs.calls) == 1


@pytest.mark.parametrize(
    "text",
    [
        "Source: Tokyo Metropolitan Government (東京都), Population Statistics Section.",
        "Demarcated (区画) aquaculture rights are granted by prefectural governments.",
        "The exit sign reads 「出口」 above the door at the end of the platform.",
        'The plaque says "勇気" in brushed gold letters on the wall.',
    ],
)
async def test_a_quoted_or_bracketed_run_is_meant(text: str) -> None:
    repairs = Repairs(["x"])
    assert await guard(repairs, owner_text="tell me more").repair_text(text) == text
    assert repairs.calls == []


@pytest.mark.parametrize(
    "text",
    [
        "Use `ありがとう` as the key name in the config file you showed me.",
        "Here the map key is `greeting = ありがとう` and it stays as written.",
        "You say **ありがとう** (arigatou) to thank someone who helped you.",
        "The banner read “圣诞 快乐” across the front of the whole shop.",
    ],
)
async def test_inline_code_bold_and_a_quoted_phrase_are_meant(text: str) -> None:
    repairs = Repairs(["x"])
    assert await guard(repairs, owner_text="tell me more").repair_text(text) == text
    assert repairs.calls == []


@pytest.mark.parametrize(
    "text",
    [
        'He muttered "it was innocent穿越" and left the hangar without a word.',
        "(温度 will drop tonight, so bring the plants inside before dark.)",
        "Nobody expected the 价格’s rise to land this hard on the small shops.",
    ],
)
async def test_a_mark_on_one_side_only_is_still_a_slip(text: str) -> None:
    repairs = Repairs(["word"])
    out = await guard(repairs, owner_text="tell me more").repair_text(text)
    assert not has_foreign(out)
    assert len(repairs.calls) == 1


async def test_a_slip_beside_a_meant_run_does_not_ride_on_its_evidence() -> None:
    repairs = Repairs([" a weight"])
    text = "Source (東京都) 压 pressing on the population figures this year."
    out = await guard(repairs, owner_text="tell me more").repair_text(text)
    assert out == "Source (東京都)  a weight pressing on the population figures this year."
    assert repairs.calls[0][1] == 1 and "(東京都) ⟦压⟧" in repairs.calls[0][0]


async def test_a_quote_opened_in_already_streamed_text_counts() -> None:
    repairs = Repairs(["x"])
    g = guard(repairs, owner_text="tell me more")
    assert await g.feed("The sign said “") == "The sign said “"
    out = await g.feed("出口” in big red letters above the platform door.\n")
    assert out == "出口” in big red letters above the platform door.\n"
    assert repairs.calls == []


async def test_a_slow_repair_times_out_to_the_original(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(script_guard, "_TIMEOUT_S", 0.01)

    async def slow(passage: str, count: int, question: str) -> list[str] | None:
        await asyncio.sleep(1)
        return [" Christmas"]

    g = ScriptGuard(slow, owner_text="", question="")
    assert "".join(await stream(g, [SLIP])) == SLIP


async def test_a_long_foreign_stretch_is_released_without_waiting_for_the_end() -> None:
    repairs = Repairs(["x"])
    out = await guard(repairs).feed("Here: " + "汉" * 900)
    # Released at the hold cap, and a stretch that long in one script is meant, not a slip.
    assert out == "Here: " + "汉" * 900
    assert repairs.calls == []


async def test_the_repairer_runs_the_task_in_the_small_slot_on_the_chat_model() -> None:
    fake = FakeLlmClient(responses=['{"replacements": [" Christmas"]}'])
    router = LlmRouter({"local": fake}, ROUTES)
    repair = make_repairer(router)
    assert await repair("make it a⟦圣诞⟧-scarfed", 1, "add a penguin") == [" Christmas"]
    call = fake.calls[0]
    assert call["model"] == "test-model"
    assert call["json_schema"] is not None
    assert "add a penguin" in call["user_text"] and "⟦圣诞⟧" in call["user_text"]
    assert TASK == "agent.script_repair"


async def test_the_repairer_returns_none_on_a_malformed_reply() -> None:
    fake = FakeLlmClient(responses=['{"replacements": "Christmas"}'])
    router = LlmRouter({"local": fake}, ROUTES)
    assert await make_repairer(router)("a⟦圣诞⟧", 1, "q") is None


def test_the_task_is_a_small_slot_follower() -> None:
    from jbrain.llm.router import _FOLLOW_PRIMARY_MODEL, TASK_DEFAULTS
    from jbrain.llm.slot_roles import TASK_ROLES

    assert TASK in TASK_DEFAULTS and TASK in _FOLLOW_PRIMARY_MODEL
    assert TASK_ROLES[TASK] is SlotRole.SMALL


async def test_a_script_the_owner_writes_streams_live() -> None:
    repairs = Repairs(["x"])
    g = guard(repairs, owner_text="今天天气怎么样？")
    chunks = ["今天", "天气", "很好，", "适合散步。"]
    assert await stream(g, chunks) == [*chunks, ""]
    assert repairs.calls == []


async def test_a_fenced_run_is_kept_even_when_repaired_whole() -> None:
    repairs = Repairs(["X"])
    text = "Here:\n```python\nprint('你好')\n```\n"
    assert await guard(repairs).repair_text(text) == text
    assert repairs.calls == []


async def test_runs_split_only_by_spaces_are_one_phrase() -> None:
    repairs = Repairs([" Merry Christmas"])
    out = await guard(repairs).repair_text("Wishing you a 圣诞 快乐 from all of us here today.")
    assert out == "Wishing you a  Merry Christmas from all of us here today."
    assert repairs.calls[0][1] == 1


async def test_a_reply_mostly_in_one_script_is_meant() -> None:
    repairs = Repairs(["x"])
    text = "Перевод: Привет, как дела? Всё хорошо, спасибо."
    assert await guard(repairs).repair_text(text) == text
    assert repairs.calls == []


async def test_a_script_the_owner_asked_for_streams_live() -> None:
    repairs = Repairs(["x"])
    g = guard(repairs, owner_text="say thanks in Japanese")
    assert await g.feed("Or どうも for short.") == "Or どうも for short."
    assert repairs.calls == []


async def test_a_run_handed_back_unchanged_is_kept_and_opens_nothing() -> None:
    # The repair model can no longer wave a slip through as meant: an echo keeps the original
    # (a failed repair), and the next slip in that script is still caught.
    repairs = Repairs(["穿越"])
    g = guard(repairs)
    text = "whether it was innocent穿越 or something more sinister is still open."
    assert await g.repair_text(text) == text
    await g.repair_text(text)
    assert len(repairs.calls) == 2


async def test_a_failure_stops_repairs_for_the_rest_of_the_turn() -> None:
    repairs = Repairs(RuntimeError("slot busy"))
    g = guard(repairs)
    assert "".join(await stream(g, [SLIP])) == SLIP
    assert "".join(await stream(g, [SLIP])) == SLIP
    assert len(repairs.calls) == 1


async def test_repairs_per_turn_are_capped() -> None:
    repairs = Repairs([" Christmas"])
    g = guard(repairs)
    for _ in range(5):
        await stream(g, [SLIP])
    assert len(repairs.calls) == script_guard._MAX_CALLS


@pytest.mark.parametrize("answer", ["a whole new sentence that says a lot more", "two\nlines"])
async def test_a_rewrite_instead_of_a_word_is_refused(answer: str) -> None:
    assert await guard(Repairs([answer])).repair_text(SLIP) == SLIP


async def test_a_disabled_guard_passes_everything_through() -> None:
    repairs = Repairs([" Christmas"])
    g = ScriptGuard(repairs, owner_text="", question="", enabled=False)
    assert "".join(await stream(g, [SLIP])) == SLIP
    assert await g.repair_text(SLIP) == SLIP
    assert repairs.calls == []


# --- the agent loop ---------------------------------------------------------------------------

QWEN = "qwen3.8-flash-next"
OWNER = SessionContext(principal_kind="owner")
ASK = [UserMessage(text="put a penguin on her hand")]
REPAIRED = ['{"replacements": [" Christmas"]}']


def local_router(fake: FakeLlmClient, model: str = QWEN) -> LlmRouter:
    return LlmRouter(
        {"local": fake},
        {"agent.turn": ("local", model), TASK: ("local", model)},
        pinned=frozenset({"agent.turn", TASK}),
    )


async def events_of(loop: AgentLoop, *, buffer_retry: bool = False) -> list:
    return [
        e
        async for e in loop.run_stream(
            session=OWNER, scopes=("general",), conversation=ASK, buffer_retry=buffer_retry
        )
    ]


def answer(events: list) -> str:
    return "".join(e.text for e in events if isinstance(e, TextDelta))


async def test_the_loop_streams_the_repaired_answer() -> None:
    fake = FakeLlmClient(
        turns=[LlmTurn(SLIP, (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[
            [
                "If you want, I can make it a",
                "圣诞",
                "-scarfed penguin",
                " to match the Christmas tree one.",
            ]
        ],
        responses=REPAIRED,
    )
    events = await events_of(AgentLoop(local_router(fake), ToolRegistry([])))
    assert answer(events) == FIXED
    assert not any(has_foreign(e.text) for e in events if isinstance(e, TextDelta))
    assert "put a penguin on her hand" in fake.calls[0]["user_text"]


async def test_a_stretch_still_held_at_the_end_of_the_round_is_flushed() -> None:
    fake = FakeLlmClient(
        turns=[LlmTurn("Merry 圣诞", (), "end_turn", LlmUsage(1, 1))],
        stream_chunks=[["Merry ", "圣诞"]],
        responses=['{"replacements": ["Christmas"]}'],
    )
    events = await events_of(AgentLoop(local_router(fake), ToolRegistry([])))
    assert answer(events) == "Merry Christmas"


USE = LlmUsage(1, 1)


async def _noop(arguments: dict, ctx: ToolContext) -> str:
    return "ok"


async def test_a_reclassified_tool_round_names_exactly_what_it_streamed() -> None:
    from tests.unit.test_agent_loop import make_tool

    turns = [
        LlmTurn(
            "Let me check the 圣诞 tree", (ToolCall("c1", "look", {}),), "tool_use", LlmUsage(1, 1)
        ),
        LlmTurn("Done.", (), "end_turn", LlmUsage(1, 1)),
    ]
    fake = FakeLlmClient(
        turns=turns,
        stream_chunks=[["Let me check the ", "圣诞 tree"], ["Done."]],
        responses=['{"replacements": ["Christmas"]}'],
    )
    loop = AgentLoop(local_router(fake, "gpt-oss-120b"), ToolRegistry([make_tool("look", _noop)]))
    events = await events_of(loop)
    reclassified = [e.text for e in events if isinstance(e, ReasoningReclassify)]
    assert reclassified == ["Let me check the Christmas tree"]
    streamed = answer(events)
    assert streamed.startswith("Let me check the Christmas tree")
    assert streamed.endswith("Done.")


async def test_the_buffered_path_repairs_the_answer_but_not_its_code() -> None:
    text = SLIP + "\n```python\nprint('你好')\n```\n"
    fake = FakeLlmClient(turns=[LlmTurn(text, (), "end_turn", LlmUsage(1, 1))], responses=REPAIRED)
    events = await events_of(AgentLoop(local_router(fake), ToolRegistry([])), buffer_retry=True)
    assert answer(events) == FIXED + "\n```python\nprint('你好')\n```\n"
