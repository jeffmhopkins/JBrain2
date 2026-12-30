"""Every model call narrated for the vitals page (jbrain.model_calls).

The contract the page reads against: a call is recorded when it STARTS, settles with how it
ended (an abandoned one as `stopped`, not left open to age out), carries who asked, and none
of it is ever awaited by the call or able to break it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain import live_hub, model_calls
from jbrain.llm import FakeLlmClient, LlmRouter, live
from jbrain.llm.types import (
    LlmTurn,
    LlmUsage,
    ReasoningChunk,
    TextChunk,
    ToolCallChunk,
    UserMessage,
)

Writes = list[tuple[str, dict[str, Any]]]


@pytest.fixture(autouse=True)
def _unwired() -> Any:
    model_calls.reset()
    yield
    model_calls.reset()


@pytest.fixture
def writes(monkeypatch: pytest.MonkeyPatch) -> Writes:
    """What would be written, with the writer wired to a maker it never touches."""
    captured: Writes = []

    async def fake_write(sql: str, params: dict[str, Any]) -> None:
        captured.append((sql, params))

    monkeypatch.setattr(model_calls, "_write", fake_write)
    model_calls.configure(object(), source="worker")  # type: ignore[arg-type]
    return captured


async def _drain() -> None:
    await asyncio.gather(*model_calls._TASKS)


async def test_a_call_is_opened_when_it_starts_and_settled_when_it_ends(writes: Writes) -> None:
    async with model_calls.track(
        model_calls.CREATURE, "think", model="qwen3-vl", persona_id="p1", robot="gb-a"
    ):
        await asyncio.sleep(0)
        assert len(writes) == 1
        opened = writes[0][1]
        assert (opened["caller"], opened["label"], opened["model"]) == (
            "creature",
            "think",
            "qwen3-vl",
        )
        assert (opened["persona_id"], opened["robot"], opened["source"]) == ("p1", "gb-a", "worker")
    await _drain()
    sql, settled = writes[-1]
    assert "UPDATE" in sql
    assert (settled["id"], settled["status"], settled["error"]) == (opened["id"], "ok", "")
    # Stamped when the call ran, not when the background write got a connection.
    assert settled["ended_at"] >= opened["started_at"]


async def test_the_call_never_waits_on_its_own_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """A database that hangs costs the row, never the reply."""
    gate = asyncio.Event()

    async def stuck_write(sql: str, params: dict[str, Any]) -> None:
        await gate.wait()

    monkeypatch.setattr(model_calls, "_write", stuck_write)
    model_calls.configure(object(), source="api")  # type: ignore[arg-type]
    async with asyncio.timeout(1):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass
    gate.set()
    await _drain()


async def test_a_raised_call_settles_failed_and_still_raises(writes: Writes) -> None:
    with pytest.raises(RuntimeError):
        async with model_calls.track(model_calls.BACKGROUND, "x", model="m"):
            raise RuntimeError("gateway gone")
    await _drain()
    assert writes[-1][1]["status"] == "failed"
    assert "gateway gone" in writes[-1][1]["error"]


async def test_an_in_band_failure_settles_failed(writes: Writes) -> None:
    async with model_calls.track(model_calls.CODE, "coding", model="m") as call:
        call.failed("gateway HTTP 500")
    await _drain()
    settled = writes[-1][1]
    assert (settled["id"], settled["status"], settled["error"]) == (
        writes[0][1]["id"],
        "failed",
        "gateway HTTP 500",
    )


async def test_a_stream_the_owner_stops_settles_stopped(writes: Writes) -> None:
    """The router's Stop path: the consumer closes the generator mid-stream (`aclose`), which
    throws GeneratorExit at the yield inside the tracked block."""

    async def stream() -> AsyncGenerator[int]:
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            for n in range(10):
                yield n

    gen = stream()
    async with contextlib.aclosing(gen):
        async for _ in gen:
            break
    await _drain()
    assert writes[-1][1]["status"] == "stopped"


async def test_a_restart_settles_what_the_last_life_left_open(writes: Writes) -> None:
    await model_calls.settle_orphans()
    sql, params = writes[0]
    assert "ended_at IS NULL" in sql and "'stopped'" in sql
    assert params == {"source": "worker"}


async def test_an_abandoned_call_settles_stopped(writes: Writes) -> None:
    """An owner's Stop or a phone hanging up cancels the call; its row must not sit open."""
    started = asyncio.Event()

    async def call() -> None:
        async with model_calls.track(model_calls.CREATURE, "think", model="m"):
            started.set()
            await asyncio.sleep(60)

    task = asyncio.create_task(call())
    await started.wait()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    await _drain()
    assert writes[-1][1]["status"] == "stopped"


async def test_unwired_records_nothing_and_still_runs_the_call() -> None:
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
        call.failed("ignored")
    assert not model_calls._TASKS


def test_router_tasks_are_listed_in_the_owners_words() -> None:
    assert model_calls.router_caller("agent.turn") == ("assistant", "assistant turn")
    assert model_calls.router_caller("agent.voice_turn") == ("assistant", "jerv light answering")
    assert model_calls.router_caller("pet.thought") == ("pet", "pet daydreaming")
    assert model_calls.router_caller("vision.ocr") == ("background", "reading text in an image")
    # A task added later still lists, by its own name.
    assert model_calls.router_caller("new.thing_x") == ("background", "new thing x")


@pytest.fixture
def tracked(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    @contextlib.asynccontextmanager
    async def fake_track(caller: str, label: str, **kw: Any) -> AsyncIterator[Any]:
        seen.append({"caller": caller, "label": label, **kw})
        yield model_calls.Call({"status": "ok", "error": ""})

    monkeypatch.setattr(model_calls, "track", fake_track)
    return seen


async def test_every_router_entry_point_is_tracked(tracked: list[dict[str, Any]]) -> None:
    fake = FakeLlmClient(["one", "two", "three"])
    router = LlmRouter(
        {"local": fake},
        {"video.summarize": ("local", "test-model"), "agent.turn": ("local", "test-model")},
    )
    await router.complete("video.summarize", system="s", user_text="u")
    await router.converse("agent.turn", system="s", messages=[UserMessage(text="hi")])
    async for _ in router.converse_stream(
        "agent.turn", system="s", messages=[UserMessage(text="hi")]
    ):
        pass
    assert [(t["caller"], t["task"], t["model"], t["local"]) for t in tracked] == [
        ("background", "video.summarize", "test-model", True),
        ("assistant", "agent.turn", "test-model", True),
        ("assistant", "agent.turn", "test-model", True),
    ]


def _creature_turn(tmp_path: Path, gateway_status: int) -> None:
    from tests.unit.test_growbot_llm import _COMPLETIONS, _app, _chat, _Gateway, _Residency

    app, auth, _ = _app(tmp_path, residency=_Residency(), gateway=_Gateway(status=gateway_status))
    headers = {**auth, "X-Growbot-Persona": _PERSONA, "X-Growbot-Robot": "gb-dave1"}
    assert TestClient(app).post(_COMPLETIONS, json=_chat(), headers=headers).status_code == 200


_PERSONA = "0b3c7f1e-1a2b-4c3d-8e9f-0a1b2c3d4e5f"


def test_a_creature_think_is_tracked_with_its_persona(
    tmp_path: Path, tracked: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reading that started this: two Daves thinking, and nothing on the page said so."""
    outcomes: list[dict[str, str]] = []
    real_call = model_calls.Call

    def spy(outcome: dict[str, str]) -> model_calls.Call:
        outcomes.append(outcome)
        return real_call(outcome)

    monkeypatch.setattr(model_calls, "Call", spy)
    _creature_turn(tmp_path, 200)
    (t,) = tracked
    assert (t["caller"], t["label"], t["persona_id"], t["robot"]) == (
        "creature",
        "think",
        _PERSONA,
        "gb-dave1",
    )
    assert outcomes[0]["status"] == "ok"


def test_a_creature_turn_the_gateway_refused_is_tracked_failed(
    tmp_path: Path, tracked: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    outcomes: list[dict[str, str]] = []
    real_call = model_calls.Call

    def spy(outcome: dict[str, str]) -> model_calls.Call:
        outcomes.append(outcome)
        return real_call(outcome)

    monkeypatch.setattr(model_calls, "Call", spy)
    _creature_turn(tmp_path, 500)
    assert (outcomes[0]["status"], outcomes[0]["error"]) == ("failed", "gateway HTTP 500")


# --- what a call says it is, and how fast it ran ---------------------------------------------


async def test_a_call_is_listed_under_the_scope_it_was_made_in(writes: Writes) -> None:
    """A dozen features share `agent.turn`; the scope, not the task, says which one ran."""
    with (
        model_calls.about(
            activity=model_calls.GAMES,
            kind="Campaign GM",
            subject="The Sunken Keep",
            ref="campaign:7",
        ),
        model_calls.about(purpose="Narrating turn 14"),
    ):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass
    async with model_calls.track(model_calls.CODE, "coding", model="m", kind="Code mode"):
        pass
    await _drain()
    gm, code = (p for sql, p in writes if "INSERT" in sql)
    assert (gm["activity"], gm["kind"], gm["subject"], gm["ref"], gm["purpose"]) == (
        "games",
        "Campaign GM",
        "The Sunken Keep",
        "campaign:7",
        "Narrating turn 14",
    )
    # Outside any scope the caller decides the feature, and the call site can name itself.
    assert (code["activity"], code["kind"], code["subject"]) == ("coder", "Code mode", "")


def test_a_scope_is_undone_when_its_block_ends() -> None:
    with model_calls.about(activity=model_calls.CHAT, subject="x"):
        assert model_calls.current().subject == "x"
    assert model_calls.current() == model_calls.About()


async def test_usage_settles_with_the_call_and_a_re_ask_adds_up(writes: Writes) -> None:
    async with model_calls.track(model_calls.BACKGROUND, "x", model="m") as call:
        call.usage(input_tokens=1000, output_tokens=50, cached_tokens=900, prompt_ms=250.0)
        call.usage(input_tokens=1000, output_tokens=40, cached_tokens=None, decode_ms=1000.0)
    await _drain()
    settled = writes[-1][1]
    assert (settled["input_tokens"], settled["output_tokens"], settled["cached_tokens"]) == (
        2000,
        90,
        900,
    )
    assert (settled["prompt_ms"], settled["decode_ms"]) == (250.0, 1000.0)


async def test_a_running_call_writes_its_live_output(
    writes: Writes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page shows a running call's speed, so the row carries what has streamed so far,
    written on a timer rather than per chunk, and cleared when the call settles."""
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.01)
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
        call.progress(12)
        await asyncio.sleep(0.05)
        call.progress(30)
        await asyncio.sleep(0.05)
    await _drain()
    live = [p for sql, p in writes if "live_tokens = :live_tokens" in sql]
    assert [p["live_tokens"] for p in live] == [12, 30]
    assert live[0]["first_token_at"] is not None
    assert writes[-1][1]["first_token_at"] == live[0]["first_token_at"]


def _tapped(chunks: list[bytes]) -> dict[str, Any]:
    outcome: dict[str, Any] = {"status": "ok", "error": "", "live_tokens": None}
    outcome.update(model_calls._NO_USAGE)
    tap = model_calls.Tap(model_calls.Call(outcome))
    for chunk in chunks:
        tap.feed(chunk)
    tap.close()
    return outcome


def test_the_tap_reads_a_proxied_stream_split_anywhere() -> None:
    body = (
        b'data: {"choices":[{"delta":{"reasoning_content":"hmm "}}]}\n\n'
        b'data: {"choices":[{"delta":{"content":"Hello there, friend"}}]}\n\n'
        b'data: {"choices":[],"usage":{"prompt_tokens":2100,"completion_tokens":88,'
        b'"prompt_tokens_details":{"cached_tokens":2000}},'
        b'"timings":{"prompt_ms":240.5,"predicted_ms":2000.0,"cache_n":2000}}\n\n'
        b"data: [DONE]\n\n"
    )
    seen = _tapped([body[i : i + 7] for i in range(0, len(body), 7)])
    assert seen["first_token_at"] is not None
    # Writing began, but no count is made up from the characters (owner, 2026-12-28).
    assert seen["live_tokens"] is None
    assert (seen["input_tokens"], seen["cached_tokens"], seen["output_tokens"]) == (2100, 2000, 88)
    assert (seen["prompt_ms"], seen["decode_ms"]) == (240.5, 2000.0)


def test_the_tap_reads_a_whole_json_body_and_ignores_junk() -> None:
    body = (
        b'{"choices":[{"message":{"content":"ok"}}],'
        b'"usage":{"prompt_tokens":10,"completion_tokens":2}}'
    )
    seen = _tapped([body[:20], body[20:]])
    assert (seen["input_tokens"], seen["output_tokens"]) == (10, 2)
    assert _tapped([b"data: {not json\n\n", b"\x00\xff"])["input_tokens"] is None


def _row(**over: Any) -> Any:
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    start = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
    base = {
        "started_at": start,
        "ended_at": start + timedelta(seconds=12),
        "first_token_at": start + timedelta(seconds=2),
        "input_tokens": 9000,
        "cached_tokens": 1000,
        "output_tokens": 300,
        "live_tokens": None,
        "prompt_ms": None,
        "decode_ms": None,
    }
    return SimpleNamespace(**{**base, **over})


def test_speeds_prefer_the_engines_timings_and_fall_back_on_the_first_token() -> None:
    from datetime import UTC, datetime

    now = datetime(2026, 12, 13, 11, 0, tzinfo=UTC)
    split = model_calls._speeds(_row(), now)
    # 8,000 uncached prompt tokens in the 2 s before the first token; 300 written in 10 s.
    assert (split["prefill_tps"], split["decode_tps"], split["timed_by_engine"]) == (
        4000.0,
        30.0,
        False,
    )
    engine = model_calls._speeds(_row(prompt_ms=4000.0, decode_ms=6000.0), now)
    assert (engine["prefill_tps"], engine["decode_tps"], engine["timed_by_engine"]) == (
        2000.0,
        50.0,
        True,
    )
    # A call still reading its prompt has no speeds yet, rather than a zero.
    waiting = model_calls._speeds(_row(first_token_at=None, ended_at=None), now)
    assert (waiting["prefill_tps"], waiting["decode_tps"]) == (None, None)


async def test_the_router_reports_usage_and_streamed_output(
    writes: Writes,
) -> None:
    fake = FakeLlmClient(["one two three four five six seven eight"])
    router = LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")})
    async for _ in router.converse_stream(
        "agent.turn", system="s", messages=[UserMessage(text="hi")]
    ):
        pass
    await _drain()
    settled = writes[-1][1]
    assert settled["first_token_at"] is not None
    assert (settled["input_tokens"], settled["output_tokens"]) == (7, 1)


def test_the_tap_counts_tokens_from_timings_when_no_usage_was_asked_for() -> None:
    """The creature page streams without asking for usage; llama-server's timings still say
    how much was read fresh, how much came from cache, and how much was written."""
    body = (
        b'data: {"choices":[{"delta":{"content":"hi"}}],'
        b'"timings":{"prompt_n":100,"cache_n":2000,"predicted_n":88,'
        b'"prompt_ms":250.0,"predicted_ms":2000.0}}\n\n'
    )
    seen = _tapped([body])
    assert (seen["input_tokens"], seen["cached_tokens"], seen["output_tokens"]) == (2100, 2000, 88)


async def test_a_call_with_no_reported_usage_keeps_its_streamed_estimate(writes: Writes) -> None:
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
        call.progress(55)
    await _drain()
    assert writes[-1][1]["live_tokens"] == 55
    assert "CAST(:live_tokens AS integer)" in writes[-1][0]


def test_a_long_call_keeps_its_whole_trace_evenly_spaced() -> None:
    from datetime import UTC, datetime, timedelta

    started = datetime(2026, 12, 13, tzinfo=UTC)
    trace = model_calls._Trace(started)  # noqa: SLF001
    for k in range(1800):
        trace.add(started + timedelta(seconds=2 * k), k)
    trace.add(started + timedelta(seconds=3600), 1800, final=True)
    points = trace.points
    assert len(points) <= model_calls._TRACE_MAX  # noqa: SLF001
    # Its start and its end both survive, and the gaps are one step wide throughout, not
    # sparse at the start and dense at the end.
    assert points[0] == [0, 0]
    assert points[-1] == [3_600_000, 1800]
    gaps = {b[0] - a[0] for a, b in zip(points[:-2], points[1:-1], strict=True)}
    assert len(gaps) == 1


def _ended(trace: list[list[int]], reported: int | None, live: int | None = None) -> list:
    t = model_calls._Trace(datetime(2026, 1, 1, tzinfo=UTC))  # noqa: SLF001
    t.points = [list(p) for p in trace]
    model_calls._end_trace(  # noqa: SLF001
        t,
        {
            "ended_at": datetime(2026, 1, 1, 0, 0, 9, tzinfo=UTC),
            "output_tokens": reported,
            "live_tokens": live,
        },
    )
    return t.points


def test_a_settled_trace_ends_on_the_servers_count() -> None:
    # Every point read is the engine's count and is kept as read; the end is the server's.
    assert _ended([[2000, 40], [4000, 100]], 150, 100) == [[2000, 40], [4000, 100], [9000, 150]]
    # A call too short for any read still draws from its first word to its total.
    assert _ended([], 60) == [[9000, 60]]
    # A re-asked stream restarted its count: it ends on its last read, not the summed total.
    assert _ended([[2000, 80], [4000, 20]], 140, 60) == [[2000, 80], [4000, 20], [9000, 60]]
    # A Stop with no usage: the last read stays last, with no flat tail of writing nothing.
    assert _ended([[2000, 40]], None, 40) == [[2000, 40]]


def _slot(prompt: int, decoded: int, ms: float | None = 1000.0, busy: bool = True) -> Any:
    slot: dict[str, object] = {
        "id": 0,
        "is_processing": busy,
        "n_prompt_tokens": prompt,
        "next_token": [{"n_decoded": decoded}],
    }
    if ms is not None:
        slot["predicted_ms"] = ms
    return slot


def test_a_running_call_is_found_by_the_prompt_its_slot_holds() -> None:
    slots = [_slot(900, 0), _slot(2100, 64, 2000.0), _slot(500, 10, busy=False)]
    assert model_calls.slot_for_prompt(slots, 2100) == (64, 2000.0)
    # Still reading (nothing decoded), idle, or no such prompt: not this call's slot.
    assert model_calls.slot_for_prompt(slots, 900) is None
    assert model_calls.slot_for_prompt(slots, 500) is None
    assert model_calls.slot_for_prompt(slots, 1234) is None
    # Two writing slots holding prompts of one size could be either call: neither is claimed.
    assert model_calls.slot_for_prompt([_slot(2100, 5), _slot(2100, 9)], 2100) is None
    # No decode time from the engine is no time, never zero.
    assert model_calls.slot_for_prompt([_slot(2100, 5, None)], 2100) == (5, None)
    assert model_calls.slot_for_prompt([_slot(2100, 5, 0)], 2100) == (5, None)
    # A slot whose total trails by a batch is still found by what it processed and reused.
    trailing = {**_slot(1900, 7), "n_prompt_tokens_processed": 100, "n_prompt_tokens_cache": 2000}
    assert model_calls.slot_for_prompt([trailing], 2100) == (7, 1000.0)
    # No cache count reads as none reused, as `prefill.prompt_size` reads it.
    uncached = {**_slot(1900, 7), "n_prompt_tokens_processed": 2100}
    assert model_calls.slot_for_prompt([uncached], 2100) == (7, 1000.0)


async def test_a_running_call_counts_what_the_engine_counted(
    writes: Writes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The live count and its writing time are the slot's `n_decoded` and `predicted_ms`, so
    the page's running speed is the engine's (owner, 2026-12-28)."""
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.01)
    counts = iter([(16, 500.0), (48, 1500.0)])
    read: list[str] = []

    async def slots(model: str) -> list[dict[str, object]]:
        read.append(model)
        decoded, ms = next(counts, (48, 1500.0))
        return [_slot(2100, decoded, ms), _slot(700, 3)]

    model_calls.configure_slots(slots)
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
        await asyncio.sleep(0.03)  # still reading the prompt: no slot is asked
        assert read == []
        call.prompt_seen(input_tokens=2100, cached_tokens=2000)
        call.first_token()
        await asyncio.sleep(0.05)
    await _drain()
    assert read and set(read) == {"m"}
    live = [p for sql, p in writes if "live_tokens = :live_tokens" in sql]
    assert (live[0]["live_tokens"], live[0]["live_decode_ms"]) == (16, 500.0)
    assert (live[-1]["live_tokens"], live[-1]["live_decode_ms"]) == (48, 1500.0)
    # Settled with no usage, it keeps the engine's last count and that count's writing time.
    sql, settled = writes[-1]
    assert settled["live_tokens"] == 48 and settled["output_tokens"] is None
    assert settled["live_decode_ms"] == 1500.0 and settled["seen_input"] == 2100
    assert "CAST(:live_decode_ms AS double precision), decode_ms)" in sql


async def test_a_call_whose_slot_cannot_be_read_counts_nothing(
    writes: Writes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.01)

    async def broken(model: str) -> list[dict[str, object]]:
        raise RuntimeError("engine down")

    model_calls.configure_slots(broken)
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m", local=True) as call:
        call.prompt_seen(input_tokens=2100, cached_tokens=0)
        call.first_token()
        await asyncio.sleep(0.05)
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m", local=False) as call:
        call.prompt_seen(input_tokens=2100, cached_tokens=0)
        call.first_token()
        await asyncio.sleep(0.05)
    await _drain()
    settles = [p for sql, p in writes if "ended_at = :ended_at" in sql]
    assert [p["live_tokens"] for p in settles] == [None, None]


async def test_a_slow_slot_read_never_holds_the_settle(
    writes: Writes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(model_calls, "_SLOT_READ_TIMEOUT_SECONDS", 30.0)
    reading = asyncio.Event()

    async def slow(model: str) -> list[dict[str, object]]:
        reading.set()
        await asyncio.sleep(30)
        return []

    model_calls.configure_slots(slow)
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
        call.prompt_seen(input_tokens=2100, cached_tokens=0)
        call.first_token()
        await asyncio.wait_for(reading.wait(), 1)
    await asyncio.wait_for(_drain(), 1)
    assert "ended_at = :ended_at" in writes[-1][0]


def test_the_tap_takes_a_proxied_streams_prompt_size_from_its_progress() -> None:
    body = (
        b'data: {"choices":[{"delta":{}}],'
        b'"prompt_progress":{"total":4096,"cache":1024,"processed":2048,"time_ms":850}}\n\n'
    )
    seen = _tapped([body])
    assert (seen["seen_input"], seen["seen_cached"]) == (4096, 1024)


def _traced(model: str, trace: list[list[int]], first_token_s: float | None = None) -> Any:
    started = datetime(2026, 1, 1, tzinfo=UTC)
    return SimpleNamespace(
        model=model,
        started_at=started,
        first_token_at=None
        if first_token_s is None
        else started + timedelta(seconds=first_token_s),
        token_trace=trace,
    )


def test_decode_columns_count_writing_from_the_first_word() -> None:
    """A trace whose first reading came after the first word starts at the first word."""
    t0 = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
    # First word at 0 s, first reading at 10 s with 300 tokens: 30 a second in column 0.
    cols = model_calls._decode_columns(
        [_traced("m", [[10_000, 300], [20_000, 500]], first_token_s=0)], t0, 10, 3
    )
    assert cols["m"] == [30.0, 20.0, None]


def test_decode_columns_sum_concurrent_calls_and_skip_a_restarted_count() -> None:
    t0 = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
    cols = model_calls._decode_columns(
        [
            _traced("m", [[0, 0], [10_000, 400]]),
            _traced("m", [[0, 0], [10_000, 200]]),
            # A re-asked stream restarts its count: that stretch is not timed.
            _traced("n", [[0, 0], [10_000, 500], [20_000, 100]]),
        ],
        t0,
        10,
        2,
    )
    # Two streams writing at once add up: 600 tokens in the 10 s either was writing.
    assert cols["m"] == [60.0, None]
    assert cols["n"] == [50.0, None]


def test_decode_columns_time_staggered_calls_by_the_seconds_any_was_writing() -> None:
    t0 = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
    cols = model_calls._decode_columns(
        [
            # 0-6 s at 50/s, and 4-10 s at 25/s: 450 tokens over the 10 s some call wrote.
            _traced("m", [[0, 0], [6_000, 300]]),
            SimpleNamespace(
                **{
                    **vars(_traced("m", [[0, 0], [6_000, 150]])),
                    "started_at": datetime(2026, 1, 1, 0, 0, 4, tzinfo=UTC),
                }
            ),
        ],
        t0,
        10,
        1,
    )
    assert cols["m"] == [45.0]


def test_decode_columns_leave_a_sliver_of_writing_untimed() -> None:
    t0 = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
    cols = model_calls._decode_columns([_traced("m", [[0, 0], [500, 40]])], t0, 10, 1)
    assert cols["m"] == [None]


class _SpeakingClient(FakeLlmClient):
    """A whole-answer client that streams on the wire, as the real adapters do: it hands its
    parts to the narrator (`llm.live`) before it returns the finished answer."""

    async def complete(self, **kw: Any) -> Any:
        await live.heard(ReasoningChunk(text="a" * 40))
        await live.heard(TextChunk(text="b" * 40))
        return await super().complete(**kw)

    async def converse(self, **kw: Any) -> Any:
        await live.heard(ToolCallChunk(index=0, name="t", text="c" * 80))
        return await super().converse(**kw)


async def test_a_whole_answer_call_is_narrated_like_a_stream(
    writes: Writes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`complete` and `converse` used to settle with no first word and nothing written until
    the answer was whole (owner, 2026-12-16): the tool-use review read "reading the prompt…
    written 0" for its whole run. Their parts now reach the row on the stream's own path."""
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.01)
    router = LlmRouter(
        {"local": _SpeakingClient(["done"])},
        {"agent.tool_review": ("local", "test-model"), "agent.turn": ("local", "test-model")},
    )
    await router.complete("agent.tool_review", system="s", user_text="u")
    await router.converse("agent.turn", system="s", messages=[UserMessage(text="hi")])
    await _drain()
    settles = [p for sql, p in writes if "ended_at = :ended_at" in sql]
    assert len(settles) == 2
    assert all(p["first_token_at"] is not None for p in settles)
    # With no `/slots` to read, nothing is counted: characters are never turned into tokens.
    assert [p["live_tokens"] for p in settles] == [None, None]


async def test_parts_heard_outside_a_narrated_call_go_nowhere() -> None:
    await live.heard(TextChunk(text="x"))


async def test_a_failing_narrator_costs_a_reading_never_the_call() -> None:
    async def broken(_part: Any) -> None:
        raise RuntimeError("boom")

    with live.listening(broken):
        await live.heard(TextChunk(text="x"))


async def test_an_answer_that_arrived_whole_gets_its_first_word_from_the_engine(
    writes: Writes,
) -> None:
    """A proxied client that asked for no stream sees no first word; the engine's own decode
    time puts it that long before the end, so the call is not all prefill on the page."""
    async with model_calls.track(model_calls.EXTERNAL, "x", model="m") as call:
        call.report(input_tokens=900, output_tokens=40, prompt_ms=10.0, decode_ms=20.0)
        await asyncio.sleep(0.05)
    await _drain()
    settled = writes[-1][1]
    assert settled["ended_at"] - settled["first_token_at"] == timedelta(milliseconds=20)


async def test_a_call_with_no_engine_timings_keeps_no_first_word(writes: Writes) -> None:
    async with model_calls.track(model_calls.EXTERNAL, "x", model="m") as call:
        call.report(input_tokens=900, output_tokens=40)
    await _drain()
    assert writes[-1][1]["first_token_at"] is None


async def test_a_first_word_from_timings_never_lands_before_the_call_began(
    writes: Writes,
) -> None:
    async with model_calls.track(model_calls.EXTERNAL, "x", model="m") as call:
        call.report(input_tokens=9, output_tokens=4, decode_ms=60_000.0)
    await _drain()
    settled = writes[-1][1]
    assert settled["first_token_at"] == writes[0][1]["started_at"]


async def test_only_a_watched_stream_opens_a_prefill_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The prefill row feeds the chat's status line; a background `complete` or `converse`
    opening one would read "Reading your prompt…" over the owner's own turn."""
    from jbrain import box_events

    opened: list[str | None] = []

    @contextlib.asynccontextmanager
    async def fake_span(
        _kind: str, _subject: str, *, detail: str | None = None, ref: str = ""
    ) -> AsyncIterator[Any]:
        del ref
        opened.append(detail)

        async def publish(_fraction: float, _rate: float | None = None) -> None: ...

        async def done() -> None: ...

        yield publish, done

    monkeypatch.setattr(box_events, "lazy_span", fake_span)
    router = LlmRouter({"local": FakeLlmClient(["one"])}, {"agent.turn": ("local", "test-model")})
    await router.complete("agent.turn", system="s", user_text="u")
    await router.converse("agent.turn", system="s", messages=[UserMessage(text="hi")])
    assert opened == []
    async for _ in router.converse_stream(
        "agent.turn", system="s", messages=[UserMessage(text="hi")]
    ):
        pass
    assert opened == ["your prompt"]


async def test_a_running_call_writes_the_prompt_the_engine_saw(
    writes: Writes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A local stream's usage comes with its last chunk, so the prompt the slot reported as
    the answer began rides the live writes, and a settle with no usage keeps it."""
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.01)
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
        call.progress(5)
        call.prompt_seen(input_tokens=0, cached_tokens=0)  # no count: nothing to say
        await asyncio.sleep(0.05)
        call.prompt_seen(input_tokens=30_000, cached_tokens=12_000)
        await asyncio.sleep(0.05)
    await _drain()
    live = [p for sql, p in writes if "live_tokens = :live_tokens" in sql]
    assert (live[0]["seen_input"], live[0]["seen_cached"]) == (None, None)
    assert (live[-1]["seen_input"], live[-1]["seen_cached"]) == (30_000, 12_000)
    settle_sql, settled = writes[-1]
    assert settled["input_tokens"] is None
    assert settled["seen_input"] == 30_000
    assert "COALESCE(CAST(:input_tokens AS integer), CAST(:seen_input AS integer)" in settle_sql


async def test_a_local_call_reads_its_prompt_off_the_engine_as_it_begins_answering() -> None:
    """The router's narration reads the slot once, in the background, when the first part
    streams: the stream never waits on it, and a read that fails says nothing."""
    from jbrain.llm import router as router_mod

    outcome: dict[str, Any] = {"status": "ok", "error": "", "live_tokens": None}
    outcome.update(model_calls._NO_USAGE)
    call = model_calls.Call(outcome)
    asked: list[str] = []

    async def probe(model: str) -> list[dict[str, object]]:
        asked.append(model)
        return [
            {
                "id": 2,
                "is_processing": True,
                "n_prompt_tokens": 8000,
                "n_prompt_tokens_cache": 6000,
                "next_token": [{"n_decoded": 1}],
            }
        ]

    async def settle() -> None:
        return None

    reader = router_mod._prompt_reader(probe, "qwen", call)
    assert reader is not None
    live = router_mod._Live(call, settle, lambda: None, reader)
    await live.part(TextChunk(text="Hello"))
    await live.part(TextChunk(text=" there"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    live.close()
    assert asked == ["qwen"]
    assert (outcome["seen_input"], outcome["seen_cached"]) == (8000, 6000)

    async def broken(model: str) -> list[dict[str, object]]:
        raise RuntimeError("gateway gone")

    quiet: dict[str, Any] = {}
    reader = router_mod._prompt_reader(broken, "qwen", model_calls.Call(quiet))
    assert reader is not None
    await reader()
    assert "seen_input" not in quiet
    assert router_mod._prompt_reader(None, "cloud", call) is None


async def test_a_running_call_keeps_none_of_its_words_on_the_row(
    writes: Writes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The words stream to Box vitals (S5), gated per call; the row, host telemetry read
    without that gate, keeps none of them."""
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.01)
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
        call.wrote("Thinking about it. ")
        call.progress(5)
        await asyncio.sleep(0.05)
    await _drain()
    assert all(not p.get("live_text") for _sql, p in writes)


def test_the_tap_streams_what_a_proxied_stream_wrote(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(model_calls.Call, "wrote", lambda _self, text: seen.append(text))
    _tapped(
        [
            b'data: {"choices":[{"delta":{"reasoning_content":"hmm "}}]}\n\n',
            b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n',
            b'data: {"choices":[{"delta":{"tool_calls":[{"function":{"arguments":"{}"}}]}}]}\n',
        ]
    )
    assert "".join(seen) == "hmm Hello{}"


async def test_the_router_narrates_what_a_call_is_writing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []
    monkeypatch.setattr(model_calls.Call, "wrote", lambda _self, text: seen.append(text))
    router = LlmRouter({"local": FakeLlmClient(["ok"])}, {"agent.turn": ("local", "test-model")})
    streamed = [
        part.text
        async for part in router.converse_stream(
            "agent.turn", system="s", messages=[UserMessage(text="hi")]
        )
        if isinstance(part, TextChunk)
    ]
    assert streamed and "".join(seen) == "".join(streamed)


async def test_a_call_says_who_set_it_going(writes: Writes) -> None:
    """A debug-console call is listed as the token holder's: the mark outlives any scope
    opened under it and reaches a task started after it."""

    async def job() -> None:
        with model_calls.about(activity=model_calls.CHAT, kind="Chat"):
            async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
                pass

    async def request() -> None:
        model_calls.mark_via(model_calls.DEBUG_TOKEN)
        await asyncio.create_task(job())

    await asyncio.create_task(request())
    async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
        pass
    await _drain()
    marked, own = (p for sql, p in writes if "INSERT" in sql)
    assert (marked["via"], marked["kind"]) == ("debug token", "Chat")
    # The mark ended with the task that set it: the owner's own calls carry none.
    assert own["via"] == ""


async def test_a_call_carries_the_opening_lines_of_what_it_was_asked(writes: Writes) -> None:
    """Owner, 2026-12-22: a bare "assistant turn" card says nothing of what it is about. Two
    lines are kept, blank ones skipped; an inner scope with no preview keeps the outer one,
    and a route's mark names every call the rest of its task makes."""
    asked = "What's the weather?\n\n  In Port St. John  \nand tomorrow\n"
    with model_calls.about(kind="Chat", preview=asked), model_calls.about(purpose="Answering"):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass

    async def probe() -> None:
        model_calls.mark_preview("Which tool reads my mail?")
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass

    await asyncio.create_task(probe())
    async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
        pass
    await _drain()
    chat, marked, bare = (p for sql, p in writes if "INSERT" in sql)
    assert chat["preview"] == "What's the weather?\nIn Port St. John"
    assert marked["preview"] == "Which tool reads my mail?"
    assert bare["preview"] == ""


async def test_a_call_names_the_turn_that_made_it_and_the_card_it_lists_on(
    writes: Writes,
) -> None:
    """Owner, 2026-12-22: fifty-nine unrelated debug calls read as one "assistant turn". A
    call carries its turn's run, so the page keys a card per turn, a lone assistant call per
    call, and still groups the rest by what they are."""
    with model_calls.about(kind="Chat", turn="run-1"):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass
    await _drain()
    (row,) = (p for sql, p in writes if "INSERT" in sql)
    assert row["turn"] == "run-1"
    assert model_calls._card("run-1", "assistant", "c1") == "turn:run-1"  # noqa: SLF001
    assert model_calls._card("", "assistant", "c1") == "call:c1"  # noqa: SLF001
    assert model_calls._card("", "creature", "c1") == ""  # noqa: SLF001


def test_a_preview_is_clipped_like_every_other_field() -> None:
    assert len(model_calls.preview_of("x" * 5000)) == model_calls._TEXT_MAX  # noqa: SLF001
    assert model_calls.preview_of(" \n\n ") == ""


class _Upstream:
    """A gateway response's body, served in the chunks given."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.read = 0

    async def aiter_raw(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            self.read += 1
            yield chunk


def _relayed(chunks: list[bytes]) -> tuple[bytes, _Upstream, dict[str, Any]]:
    outcome: dict[str, Any] = {"status": "ok", "error": "", "live_tokens": None}
    outcome.update(model_calls._NO_USAGE)
    upstream = _Upstream(chunks)

    async def run() -> bytes:
        tap = model_calls.Tap(model_calls.Call(outcome))
        return b"".join([c async for c in model_calls.relayed(upstream, tap)])  # type: ignore[arg-type]

    return asyncio.run(run()), upstream, outcome


def _delta(**delta: Any) -> bytes:
    import json

    event = {"id": "c-1", "model": "qwen", "created": 7, "choices": [{"delta": delta}]}
    return b"data: " + json.dumps(event).encode() + b"\n\n"


def _ends_cleanly(sent: bytes) -> bool:
    """Every event of `sent` is whole JSON, and the last two are a `length` finish carrying the
    stream's own id and model, then `[DONE]`."""
    import json

    events = [e for e in sent.decode().split("\n\n") if e.strip()]
    datas = ["\n".join(ln[5:].strip() for ln in e.split("\n")) for e in events]
    assert datas[-1] == "[DONE]"
    parsed = [json.loads(d) for d in datas[:-1]]
    stop = parsed[-1]
    assert stop["choices"][0]["finish_reason"] == "length"
    return (stop["id"], stop["model"], stop["object"]) == ("c-1", "qwen", "chat.completion.chunk")


def test_a_relayed_stream_caught_in_a_loop_is_ended_as_cut_short() -> None:
    """Owner, 2026-12-19: the relays answer through the same loop watch as every adapter
    call, so a jcode or GrowBot turn stuck repeating itself no longer runs to its cap."""
    loop = [_delta(content="Let me move caption 2 top-right. Wait, the star is there. ")] * 2_000
    sent, upstream, _ = _relayed(loop)
    assert upstream.read < 500
    assert _ends_cleanly(sent)


def test_a_relayed_tool_argument_caught_in_a_loop_is_ended_too() -> None:
    call = {"index": 0, "function": {"arguments": '<div class=\\"wave\\"></div>'}}
    sent, upstream, _ = _relayed([_delta(tool_calls=[call])] * 2_000)
    assert upstream.read < 500 and _ends_cleanly(sent)


def test_a_relayed_answer_passes_through_verbatim_and_metered() -> None:
    body = [
        _delta(content=f"Panel {i} shows the diver at depth {i * 13} meters. ") for i in range(400)
    ] + [b'data: {"choices":[],"usage":{"prompt_tokens":21,"completion_tokens":8}}\n\n']
    sent, upstream, outcome = _relayed(body)
    assert sent == b"".join(body) and upstream.read == len(body)
    assert (outcome["input_tokens"], outcome["output_tokens"]) == (21, 8)


def test_a_relayed_whole_json_body_is_read_when_it_ends() -> None:
    body = (
        b'{"choices":[{"message":{"content":"ok"}}],'
        b'"usage":{"prompt_tokens":10,"completion_tokens":2}}'
    )
    sent, _, outcome = _relayed([body[:30], body[30:]])
    assert sent == body and (outcome["input_tokens"], outcome["output_tokens"]) == (10, 2)


def test_a_loop_cut_mid_line_never_glues_the_stop_onto_half_an_event() -> None:
    """Review of #2435: a chunk that ends partway into an event must not have the stop chunk
    joined to it, which makes one event of invalid JSON an OpenAI client raises on."""
    looped = b"".join([_delta(content="Let me move caption 2 top-right. Wait, the star. ")] * 400)
    half = _delta(content="the next one")[:17]
    sent, _, _ = _relayed([looped + half] + [_delta(content="never sent")] * 5)
    assert _ends_cleanly(sent)


def test_the_tap_keeps_gufos_cache_verdict() -> None:
    """A proxied Gufo stream's `usage.gufo` says why the prompt missed the cache; the row keeps
    the allowlisted fields of it."""
    body = (
        b'data: {"choices":[],"usage":{"prompt_tokens":182000,"completion_tokens":5,'
        b'"prompt_tokens_details":{"cached_tokens":30000},"gufo":{"cache_hit":false,'
        b'"cache_miss_reason":"no_compatible_boundary","cache_common_prefix_tokens":180000,'
        b'"cache_checkpoint_tokens":30000,"execution_plan":"x"}}}\n\n'
    )
    seen = _tapped([body])
    assert json.loads(seen["cache_trace"]) == {
        "cache_hit": False,
        "cache_miss_reason": "no_compatible_boundary",
        "cache_common_prefix_tokens": 180000,
        "cache_checkpoint_tokens": 30000,
    }


async def test_the_router_hands_the_engines_cache_verdict_to_the_row(writes: Writes) -> None:
    verdict = {"cache_hit": True, "reuse": "live"}
    turn = LlmTurn(
        text="ok", tool_calls=(), stop_reason="end_turn", usage=LlmUsage(7, 1, cache=verdict)
    )
    fake = FakeLlmClient(turns=[turn])
    router = LlmRouter({"local": fake}, {"agent.turn": ("local", "test-model")})
    await router.converse("agent.turn", system="s", messages=[UserMessage(text="hi")])
    await _drain()
    assert json.loads(writes[-1][1]["cache_trace"]) == {"cache_hit": True, "reuse": "live"}


async def test_a_re_asked_round_without_a_verdict_clears_the_first_rounds(
    writes: Writes,
) -> None:
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
        call.usage(input_tokens=10, output_tokens=1, cache={"cache_hit": True})
        call.usage(input_tokens=10, output_tokens=1)
    await _drain()
    assert writes[-1][1]["cache_trace"] is None


def test_a_later_event_with_timings_alone_keeps_the_taps_verdict() -> None:
    first = (
        b'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":1,'
        b'"gufo":{"cache_hit":true}}}\n\n'
    )
    later = b'data: {"choices":[],"timings":{"prompt_n":1,"cache_n":9}}\n\n'
    assert json.loads(_tapped([first, later])["cache_trace"]) == {"cache_hit": True}


def test_a_loop_cut_turns_character_guess_never_reaches_the_row() -> None:
    """A turn cut on a loop carries characters over four as its usage; the row keeps the
    engine's count instead (owner, 2026-12-28)."""
    from jbrain.llm import router as router_mod
    from jbrain.llm.types import LlmUsage

    outcome: dict[str, Any] = {"status": "ok", "error": "", "live_tokens": 40}
    outcome.update(model_calls._NO_USAGE)
    call = model_calls.Call(outcome)
    router_mod._report(call, LlmUsage(900, 333), "repetition")  # noqa: SLF001
    assert outcome["output_tokens"] is None and outcome["live_tokens"] == 40
    router_mod._report(call, LlmUsage(900, 52), "end_turn")  # noqa: SLF001
    assert outcome["output_tokens"] == 52


class _Notified:
    """NOTIFY as the live hub's publisher sends it, kept instead of sent."""

    def __init__(self) -> None:
        self.payloads: list[str] = []

    def __call__(self, *_a: Any, **_k: Any) -> _Notified:
        return self

    async def __aenter__(self) -> _Notified:
        return self

    async def __aexit__(self, *_a: Any) -> bool:
        return False

    async def execute(self, _sql: Any, params: dict[str, Any]) -> None:
        self.payloads.append(params["payload"])


async def test_a_running_call_streams_its_words_under_its_turn_then_ends(
    writes: Writes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Box vitals' writing line follows the call's own words over the live hub (S5), never the
    row's two-second narration."""

    notified = _Notified()
    monkeypatch.setattr(live_hub, "scoped_session", notified)
    monkeypatch.setattr(model_calls, "CALL_LIVE_S", 0.01)
    with model_calls.about(turn="run-1"):
        async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
            call.wrote("Let me ")
            await asyncio.sleep(0.05)
            call.wrote("look 🙂")
            await asyncio.sleep(0.05)
    await _drain()
    pieces = [live_hub.parse(p) for p in notified.payloads]
    assert all(p is not None for p in pieces)
    row = next(p for sql, p in writes if "INSERT" in sql)
    key = model_calls.call_key("run-1", str(row["id"]))
    assert {p.key for p in pieces if p is not None} == {key}
    assert model_calls.call_of(key) == ("run-1", str(row["id"]))
    texts = [p.text for p in pieces if p is not None and not p.end]
    assert "".join(texts) == "Let me look 🙂"
    last = pieces[-1]
    assert last is not None and last.end and last.offset == live_hub.units("Let me look 🙂")


async def test_a_walled_call_keeps_and_streams_none_of_its_words(
    writes: Writes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Host telemetry holds no domain data: a call inside a health, finance or location chat
    shows its numbers on Box vitals and nothing it wrote, live or kept."""

    notified = _Notified()
    monkeypatch.setattr(live_hub, "scoped_session", notified)
    monkeypatch.setattr(model_calls, "CALL_LIVE_S", 0.01)
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.01)
    with model_calls.about(walled=True), model_calls.about(kind="inner", walled=False):
        assert model_calls.current().walled
        async with model_calls.track(model_calls.ASSISTANT, "x", model="m") as call:
            call.first_token()
            call.wrote("your blood pressure")
            await asyncio.sleep(0.05)
    await _drain()
    assert notified.payloads == []
    assert all(not p.get("live_text") for _sql, p in writes)


async def test_a_walled_call_says_so_on_its_row_and_keeps_no_preview(writes: Writes) -> None:
    """The turn peek reads the row's flag to hide what the turn's transcript and mirror say,
    which know nothing of the scope the calls ran under."""
    with model_calls.about(preview="how's my A1C", walled=True):
        async with model_calls.track(model_calls.ASSISTANT, "x", model="m"):
            pass
    with model_calls.about(preview="what's for dinner"):
        async with model_calls.track(model_calls.ASSISTANT, "x", model="m"):
            pass
    await _drain()
    rows = [p for sql, p in writes if "INSERT INTO app.model_calls" in sql]
    assert [(r["walled"], r["preview"]) for r in rows] == [
        (True, ""),
        (False, "what's for dinner"),
    ]


def test_a_hub_key_that_is_not_a_call_s_names_none() -> None:
    call_id = str(uuid.uuid4())
    assert model_calls.call_of(model_calls.call_key("", call_id)) == ("", call_id)
    assert model_calls.call_of("call:t:not-an-id") is None
    assert model_calls.call_of("meal-1") is None


async def test_a_walled_lookup_that_fails_walls_the_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("db down")

    monkeypatch.setattr(model_calls, "_maker", object())
    monkeypatch.setattr(model_calls, "scoped_session", broken)
    assert await model_calls.walled_before("chat:x") is True
    assert await model_calls.walled_before("") is False
