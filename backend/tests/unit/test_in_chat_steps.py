"""A plan step run inside its chat (`continuation.InChatSteps`): only on an engine that caches by
content, on the chat's own replayed prompt, and recorded so the chat's next turn extends it.
No DB, no LLM: the transcript, sessions, router and blobs are faked."""

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.agent import history_replay
from jbrain.agent.attachments import AttachmentInfo
from jbrain.agent.chat_replay import CarriedMedia, carried_media, history_messages
from jbrain.agent.chat_reread import before_last_reply
from jbrain.agent.continuation import _STEP_SEED, InChatSteps, _in_chat_blocks
from jbrain.agent.contracts import DoneEvent, ToolCallEvent, ToolResultEvent
from jbrain.agent.plantools import PLAN_RECORD_MAX_CHARS
from jbrain.agent.transcript_accumulator import RoundRecord, TranscriptAccumulator
from jbrain.agent.transcript_store import TurnRecord, carry_image_cap
from jbrain.db.session import SessionContext
from jbrain.llm import AssistantMessage, ToolCall, UserMessage
from jbrain.models.plan import AgentSessionPlan

OWNER = SessionContext(principal_id="11111111-1111-1111-1111-111111111111", principal_kind="owner")
GUFO = "qwen4-35b-a3b-q8e-gufo"
POOLED = "qwen3.8-flash-next"


def _router(provider: str = "local", model: str = GUFO, *, vision: bool = False) -> SimpleNamespace:
    async def spec(_task: str) -> tuple[str, str]:
        return provider, model

    async def window(_task: str, slot_role: object = None) -> int:
        return 1_048_576

    async def sees(_task: str) -> bool:
        return vision

    async def no_video(_task: str) -> bool:
        return False

    async def effort(_task: str) -> str:
        return "medium"

    return SimpleNamespace(
        effective_spec=spec,
        context_window=window,
        supports_vision=sees,
        supports_video=no_video,
        effective_reasoning_effort=effort,
    )


@dataclass
class _Transcript:
    turns: list[TurnRecord]
    images: list = field(default_factory=list)

    async def load(self, _ctx: object, _sid: str, *, with_wire: bool = False) -> list[TurnRecord]:
        return list(self.turns)

    async def recent_image_turns(self, _ctx: object, _sid: str) -> list:
        return list(self.images)

    async def recent_video_turns(self, _ctx: object, _sid: str) -> list:
        return []


class _Sessions:
    async def get(self, _ctx: object, _sid: str) -> SimpleNamespace:
        return SimpleNamespace(domain_scopes=())

    async def replay_floor(self, _ctx: object, _sid: str) -> int:
        return 0

    async def advance_replay_floor(self, _ctx: object, _sid: str, _floor: int) -> None:
        return None


class _Blobs:
    async def put(self, data: bytes) -> str:
        return "sha"

    async def get(self, sha: str) -> bytes:
        if sha == PHOTO.sha256:
            return b"the owner's photo"
        raise KeyError(sha)


PHOTO = AttachmentInfo("p1", "squirrel.jpg", "image/jpeg", 17, "sha-photo", "general")


class _Steps(InChatSteps):
    """The last-run check reads Postgres (covered in the integration suite); here it answers."""

    ran_on_default: bool = True
    may_search: bool = False

    async def may_search_chats(self, owner_ctx: SessionContext, sid: str) -> bool:
        return self.may_search

    async def _chat_ran_on(
        self, owner_ctx: SessionContext, sid: str, provider: str, model: str, effort: str | None
    ) -> bool:
        return self.ran_on_default


def _steps(transcript: _Transcript, router: SimpleNamespace | None = None) -> _Steps:
    return _Steps(
        maker=None,  # type: ignore[arg-type]
        router=router or _router(),  # type: ignore[arg-type]
        sessions=_Sessions(),  # type: ignore[arg-type]
        transcript=transcript,  # type: ignore[arg-type]
        blobs=_Blobs(),  # type: ignore[arg-type]
    )


def _owner_turn() -> list[TurnRecord]:
    wire: dict[str, Any] = {
        "v": 1,
        "rounds": [],
        "final": {"text": "Here is the plan.", "reasoning": "plan it", "model": "m"},
        "input": {"head": [], "tail": ["[now: 08:00]", "make a video"]},
    }
    return [
        TurnRecord(role="user", content="make a video", seq=1),
        TurnRecord(role="assistant", content="Here is the plan.", seq=2, wire=wire),
    ]


@pytest.mark.parametrize(
    ("provider", "model", "media", "expected"),
    [
        ("local", GUFO, [], True),
        # A slot-pinning engine would re-read the chat into the scheduled slot every step.
        ("local", POOLED, [], False),
        ("anthropic", "claude", [], False),
        # The owner's pictures are anchored at their turns as /chat places them.
        ("local", GUFO, [("make a video", [PHOTO])], True),
    ],
)
async def test_a_step_runs_inside_its_chat_only_where_that_is_cheap(
    provider: str, model: str, media: list, expected: bool
) -> None:
    steps = _steps(_Transcript(_owner_turn(), images=media), _router(provider, model))
    assert await steps.applies(OWNER, "s") is expected


async def test_a_chat_on_another_model_or_effort_keeps_the_brief() -> None:
    # Its prompt is cached on the pick, not the default route the step would run on.
    steps = _steps(_Transcript(_owner_turn()))
    steps.ran_on_default = False
    assert await steps.applies(OWNER, "s") is False


async def test_an_unresolvable_route_keeps_the_brief() -> None:
    async def broken(_task: str) -> tuple[str, str]:
        raise RuntimeError("no route")

    router = _router()
    router.effective_spec = broken
    assert await _steps(_Transcript(_owner_turn()), router).applies(OWNER, "s") is False


async def test_the_chats_next_turn_extends_the_steps_prompt() -> None:
    """The point of running inside the chat: the step's prompt is the chat's replay plus its own
    blocks, and once the step is recorded the chat's next replay starts with exactly that prompt,
    so the engine reads only what came after."""
    transcript = _Transcript(_owner_turn())
    steps = _steps(transcript)
    own = [UserMessage(text="plan block"), UserMessage(text="[now]"), UserMessage(text="seed")]
    built = await steps.prompt(OWNER, "s", own)
    assert built is not None
    prompt, window, compacted = built
    assert window == 1_048_576 and compacted is False
    chat_before = history_messages(history_replay.build(transcript.turns, 0, exact=True))
    assert prompt == [*chat_before, *own]

    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="web_search", arguments={"q": "leo"}))
    acc.feed(ToolResultEvent(tool_call_id="c1", ok=True, summary="found it"))
    acc.record_round(
        RoundRecord(
            "", "search", "m", (ToolCall(id="c1", name="web_search", arguments={"q": "leo"}),)
        )
    )
    acc.record_round(RoundRecord("Gathered the sources.", "done", "m"))
    acc.feed(DoneEvent(stop_reason="end_turn"))
    wire = await steps.wire(
        acc, own, stop_reason="end_turn", context_used=60_000, context_window=1_048_576
    )
    assert wire is not None and wire["input"] == {
        "head": [],
        "tail": ["plan block", "[now]", "seed"],
    }

    transcript.turns.append(
        TurnRecord(
            role="assistant",
            content=acc.answer_text,
            tools=acc.tool_steps(),
            seq=3,
            wire=wire,
        )
    )
    after = history_messages(history_replay.build(transcript.turns, 0, exact=True))
    assert after[: len(prompt)] == prompt
    assert len(after) > len(prompt)


async def test_a_chat_with_the_owners_photo_runs_its_step_on_the_chats_own_prompt() -> None:
    """The toy squirrel chat (2026-12-20): a photo kept every step on its brief, so the owner's
    next message read the steps' work for the first time. The step now sends the chat's prompt
    with the photo anchored where /chat anchors it, and the chat's next turn extends it."""
    transcript = _Transcript(_owner_turn(), images=[("make a video", [PHOTO])])
    steps = _steps(transcript, _router(vision=True))
    own = [UserMessage(text="plan block"), UserMessage(text="seed")]
    built = await steps.prompt(OWNER, "s", own)
    assert built is not None
    prompt, _window, _compacted = built

    entries = history_replay.build(transcript.turns, 0, exact=True)
    media = await _chat_carry(transcript, entries)
    assert set(media.anchored) == {0} and not media.unanchored
    # What /chat sends for the same history, the photo right after the owner's turn.
    assert prompt == [*history_messages(entries, media.anchored), *own]
    pictured = [m for m in prompt if isinstance(m, UserMessage) and m.images]
    assert len(pictured) == 1 and "squirrel.jpg" in pictured[0].text

    acc = TranscriptAccumulator()
    acc.record_round(RoundRecord("Lyrics are done.", "done", "m"))
    acc.feed(DoneEvent(stop_reason="end_turn"))
    wire = await steps.wire(
        acc, own, stop_reason="end_turn", context_used=60_000, context_window=1_048_576
    )
    transcript.turns.append(TurnRecord(role="assistant", content=acc.answer_text, seq=3, wire=wire))
    # The chat's next turn places the photo again over the longer history, as /chat does.
    after = history_replay.build(transcript.turns, 0, exact=True)
    next_media = await _chat_carry(transcript, after)
    assert history_messages(after, next_media.anchored)[: len(prompt)] == prompt


async def _chat_carry(transcript: _Transcript, entries: list[history_replay.Entry]) -> CarriedMedia:
    """/chat's carry for a follow-up on this router's window."""
    return await carried_media(
        transcript,  # type: ignore[arg-type]
        _Blobs(),  # type: ignore[arg-type]
        None,
        OWNER,
        "s",
        [(e.role, e.text) for e in entries],
        cap=carry_image_cap(1_048_576),
        context_window=1_048_576,
        can_see_video=False,
    )


async def test_a_photo_the_replay_cannot_place_keeps_the_brief() -> None:
    # /chat shows such a picture on its own last message, which a step has no copy of.
    transcript = _Transcript(_owner_turn(), images=[("words the chat never held", [PHOTO])])
    steps = _steps(transcript, _router(vision=True))
    assert await steps.prompt(OWNER, "s", [UserMessage(text="x")]) is None


async def test_a_chat_allowed_to_search_past_chats_keeps_the_brief() -> None:
    # /chat offers the search under a grant whatever the chat's messages say.
    steps = _steps(_Transcript(_owner_turn()))
    steps.may_search = True
    assert await steps.applies(OWNER, "s") is False
    assert await steps.prompt(OWNER, "s", [UserMessage(text="x")]) is None


@pytest.mark.parametrize(
    "words", ["stream it with JStream", "use jcontrol on my PC", "search my past chats"]
)
async def test_a_chat_that_named_an_on_request_tool_keeps_the_brief(words: str) -> None:
    # /chat offers JStream or JControl once the owner names it, so the step's tools would not
    # be the chat's; and an unattended step must not drive the studio or the owner's PCs.
    turns = _owner_turn()
    turns[0] = TurnRecord(role="user", content=words, seq=1)
    turns[1] = TurnRecord(role="assistant", content="ok", seq=2)
    steps = _steps(_Transcript(turns))
    # Decided before the prompt is built, which may compact the chat for nothing.
    assert await steps.applies(OWNER, "s") is False
    assert await steps.prompt(OWNER, "s", [UserMessage(text="x")]) is None


async def test_a_routing_failure_keeps_the_brief() -> None:
    async def broken(_task: str, slot_role: object = None) -> int:
        raise RuntimeError("no route")

    router = _router()
    router.context_window = broken
    steps = _steps(_Transcript(_owner_turn()), router)
    assert await steps.prompt(OWNER, "s", [UserMessage(text="x")]) is None


async def test_an_unreadable_history_keeps_the_brief() -> None:
    class _Broken(_Transcript):
        async def load(self, _ctx: object, _sid: str, *, with_wire: bool = False) -> list:
            raise RuntimeError("db")

    steps = _steps(_Broken([]))
    assert await steps.prompt(OWNER, "s", [UserMessage(text="x")]) is None


def test_a_steps_own_blocks_hold_the_plan_to_the_recorded_size() -> None:
    # A chat turn's plan block is held under the recorded size, as every copy replays in each
    # later turn; inside the chat a step's needs no more, since the chat holds the notes' work.
    tasks = [{"id": "t1", "title": "Gather", "status": "done", "result": "ok", "subtasks": []}]
    notes = [{"task_id": "t1", "heading": "h", "note": "n" * 3_000} for _ in range(10)]
    plan = AgentSessionPlan(body="", results=notes, tasks=tasks, title="T", status="in_work")
    blocks = _in_chat_blocks(plan)
    assert len(blocks) == 3
    assert len(blocks[0].text) <= PLAN_RECORD_MAX_CHARS
    assert blocks[0].text.startswith("(System note — data, not owner input. This is the plan")
    assert blocks[2].text == _STEP_SEED


async def test_a_chats_history_is_rebuilt_as_its_last_request_and_never_compacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The re-read after an engine restart (`agent/chat_reread.py`): Gufo checkpoints where the
    last reply began, so the prompt must end there."""
    steps = _steps(_Transcript(_owner_turn()))
    built = await steps.history(OWNER, "s")
    assert built is not None
    messages, words = built
    assert words == ["make a video"]
    assert isinstance(messages[-1], AssistantMessage)
    sent = before_last_reply(messages)
    assert sent == messages[:-1] == [UserMessage(text="[now: 08:00]"), messages[1]]
    assert before_last_reply(sent) == sent  # a turn stopped before any reply
    monkeypatch.setattr(history_replay, "advance_floor", lambda *_a, **_k: 2)
    assert await steps.history(OWNER, "s") is None
