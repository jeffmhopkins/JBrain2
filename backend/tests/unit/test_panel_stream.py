"""JT2: the desk panel's turn as a stream (firmware-c6 0.0.12), with the agent, Whisper and
Kokoro faked.

What is pinned: the bytes (so the firmware's parser has a fixed target), the status lines a
tool run turns into, keep-alives through every silence, the whole answer and its speech
sentence by sentence, the cap, and — the property that matters most — a panel going away
stops the synthesis and never touches the agent's turn.
"""

from __future__ import annotations

import asyncio
import json
import re
import struct
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from jbrain.api import panel_agent, panel_stream
from jbrain.api.panel_labels import ING, STEP_LABELS
from jbrain.models.note_conversation import AWAITING_OWNER

_SUMMARY_TS = Path(__file__).resolve().parents[3] / "frontend" / "src" / "agent" / "toolSummary.ts"


def parse(body: bytes) -> list[tuple[int, bytes]]:
    """The reader the firmware implements, in Python: magic, then type/u16/payload records."""
    assert body[:3] == b"JT2"
    out, i = [], 3
    while i < len(body):
        kind, n = struct.unpack_from("<BH", body, i)
        assert n <= panel_stream.MAX_RECORD
        out.append((kind, body[i + 3 : i + 3 + n]))
        i += 3 + n
    assert i == len(body), "no record is cut short"
    return out


async def collect(gen: AsyncIterator[bytes]) -> bytes:
    return b"".join([chunk async for chunk in gen])


# ---- the bytes ---------------------------------------------------------------------------------


def test_a_record_is_type_length_payload() -> None:
    assert panel_stream.record(panel_stream.ALIVE) == b"\x03\x00\x00"
    assert panel_stream.text_record(panel_stream.HEARD, "hé") == b"\x01\x03\x00h\xc3\xa9"
    with pytest.raises(ValueError):
        panel_stream.record(panel_stream.PCM, b"\x00" * (panel_stream.MAX_RECORD + 1))


def test_a_status_is_one_line_cut_on_a_character() -> None:
    rec = panel_stream.status_record("Searching the web: " + "é" * 60)
    assert rec[0] == panel_stream.STATUS
    text = rec[3:].decode("utf-8")
    assert len(rec[3:]) <= panel_stream.STATUS_BYTES and text.endswith("…")


def test_speech_goes_in_even_records_no_longer_than_the_panel_takes() -> None:
    recs = panel_stream.pcm_records(b"\x01" * 9001)
    sizes = [struct.unpack_from("<H", r, 1)[0] for r in recs]
    assert sizes == [4096, 4096, 808] and all(r[0] == panel_stream.PCM for r in recs)


def test_a_finished_turn_is_the_same_records_a_live_one_ends_with() -> None:
    recs = parse(panel_stream.whole("hi", "Hello there.", b"\x00\x00" * 10))
    assert [k for k, _ in recs] == [
        panel_stream.HEARD,
        panel_stream.ANSWER,
        panel_stream.PCM,
        panel_stream.END,
    ]
    assert recs[1][1] == bytes([panel_stream.ANSWER_SPEECH]) + b"Hello there."
    assert recs[3][1] == bytes([panel_stream.END_OK])
    silent = parse(panel_stream.whole("hi", "x" * 1500, b""))
    assert silent[1][1][0] == panel_stream.ANSWER_CUT, "cut, and no speech follows"
    assert len(silent[1][1]) - 1 <= panel_stream.TEXT_BYTES


# ---- what the agent is doing -------------------------------------------------------------------


def test_the_labels_are_the_pwa_s_own() -> None:
    """`panel_labels.STEP_LABELS` is the PWA's map verbatim, and every verb has a present."""
    src = _SUMMARY_TS.read_text(encoding="utf-8")
    start = src.index("const STEP_LABELS: Record<string, string> = {")
    body = src[start : src.index("\n};", start)]
    pwa = dict(re.findall(r'^\s*(\w+): "([^"]+)"', body, re.MULTILINE))
    assert pwa == STEP_LABELS, "toolSummary.ts STEP_LABELS changed: copy it to panel_labels.py"
    missing = {label.split()[0] for label in pwa.values()} - set(ING)
    assert not missing, f"give these verbs a present tense in panel_labels.ING: {missing}"


def test_a_tool_reads_as_what_it_is_doing() -> None:
    label = panel_stream.progress_label
    assert label("web_search", {"query": "high tide Port St John FL"}) == (
        "Searching the web: high tide Port St John FL…"
    )
    assert label("weather") == "Checking the weather…"
    assert label("web_fetch", {"url": "https://www.tides.example/x/y"}) == (
        "Reading a web page: tides.example…"
    )
    assert label("lookup_tide_tables") == "Checking tide tables…"
    assert label("brand_new_tool") == "Working…"
    for name in STEP_LABELS:
        assert label(name).endswith("…") and not label(name)[0].islower()


def _frame(event: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(event)}\n\n".encode()


def test_progress_says_each_change_once() -> None:
    p = panel_stream.Progress()
    seen = [
        p.feed(_frame({"type": "reasoning_delta", "text": "hm"})),
        p.feed(_frame({"type": "tool_call", "id": "1", "name": "web_search", "arguments": {}})),
        p.feed(_frame({"type": "tool_result", "tool_call_id": "1"})),
        p.feed(_frame({"type": "reasoning_delta", "text": "so"})),
        p.feed(_frame({"type": "reasoning_delta", "text": "and"})),
        p.feed(_frame({"type": "tool_progress", "tool_call_id": "2", "label": "Frame 3/9"})),
        p.feed(_frame({"type": "text_delta", "text": "High"})),
        p.feed(_frame({"type": "text_delta", "text": " tide"})),
        p.feed(b": keepalive\n\n"),
        p.feed(b"data: not json\n\n"),
        p.feed(b"data: [1]\n\n"),
    ]
    assert seen == [
        None,
        "Searching the web…",
        None,
        "Thinking…",
        None,
        "Frame 3/9…",
        "Writing the answer…",
        None,
        None,
        None,
        None,
    ]
    assert p.tools == 1


# ---- the speech ---------------------------------------------------------------------------------


def test_the_first_group_is_one_sentence_then_longer_groups() -> None:
    text = "First one. " + " ".join(f"Sentence {i} is here." for i in range(60))
    groups = panel_stream.speech_groups(text)
    assert groups[0] == "First one."
    assert all(len(g) <= panel_stream.GROUP_CHARS for g in groups[1:])
    assert " ".join(groups) == text.strip()
    huge = panel_stream.speech_groups("word " * 400)
    assert all(len(g) <= panel_stream.SENTENCE_CHARS for g in huge)
    assert panel_stream.speech_groups("   ") == []


def _pcm(n: int) -> bytes:
    return b"\x01\x00" * n


def test_speech_is_every_group_in_order_one_synthesised_ahead() -> None:
    order: list[str] = []

    async def synth(words: str, budget: int) -> bytes:
        order.append(words)
        return _pcm(3000)

    async def go() -> tuple[bytes, dict[str, Any]]:
        stats: dict[str, Any] = {}
        body = await collect(panel_stream.speech("One. Two. Three.", synth, stats))
        return body, stats

    body, stats = asyncio.run(go())
    assert order == ["One.", "Two. Three."]
    assert stats["speech_bytes"] == 12000 and stats["groups"] == 2
    # Each 6,000-byte group in two records of ≤ 4,096, after its 8-byte SPOKEN mark (0.0.21).
    assert len(body) == 12000 + 4 * 3 + 2 * (3 + 8)


def test_each_group_s_speech_says_which_part_of_the_text_it_is() -> None:
    """SPOKEN (0.0.21): the panel's Listen ring fills by how much of the answer has been said,
    so each group's PCM is preceded by where it starts and ends in the text and its length."""

    async def synth(words: str, budget: int) -> bytes:
        return _pcm(len(words) * 10)

    text = "One. " + "Two and three are longer. " * 3
    body = asyncio.run(collect(panel_stream.speech(text.strip(), synth, {})))
    recs = parse(b"JT2" + body)
    marks = [struct.unpack("<HHI", p) for k, p in recs if k == panel_stream.SPOKEN]
    groups = panel_stream.speech_groups(text.strip())
    assert len(marks) == len(groups) == 2
    assert marks[0][0] == 0 and marks[-1][1] == 1000
    assert marks[0][1] == marks[1][0], "the marks tile the text with no gap"
    for (_, _, n), g in zip(marks, groups, strict=True):
        assert n == len(g) * 20  # the bytes of PCM that follow it
    # Every mark comes right before its own PCM.
    kinds = [k for k, _ in recs]
    assert kinds[0] == panel_stream.SPOKEN and kinds[1] == panel_stream.PCM
    assert panel_stream.group_marks([]) == []


def test_listen_is_magic_the_speech_and_end() -> None:
    async def synth(words: str, budget: int) -> bytes:
        return _pcm(100)

    async def broken(words: str, budget: int) -> bytes:
        raise RuntimeError("kokoro down")

    stats: dict[str, Any] = {}
    recs = parse(
        asyncio.run(collect(panel_stream.listen("Low at 14:52. High at 21:07.", synth, stats)))
    )
    kinds = [k for k, _ in recs]
    assert kinds[0] == panel_stream.SPOKEN and kinds[-1] == panel_stream.END
    assert recs[-1][1] == bytes([panel_stream.END_OK])
    assert panel_stream.HEARD not in kinds and panel_stream.ANSWER not in kinds
    assert stats["groups"] == 2
    failed = parse(asyncio.run(collect(panel_stream.listen("A.", broken, {}))))
    assert failed[-1][0] == panel_stream.END and failed[-1][1][0] == panel_stream.END_FAILED


def test_speech_stops_at_the_cap_and_after_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(panel_stream, "SPEECH_CAP_S", 0.1)  # 3,200 bytes

    async def synth(words: str, budget: int) -> bytes:
        return _pcm(2000)

    async def broken(words: str, budget: int) -> bytes:
        raise RuntimeError("kokoro down")

    async def go() -> tuple[dict[str, Any], dict[str, Any]]:
        capped: dict[str, Any] = {}
        await collect(panel_stream.speech("A. B. C. D.", synth, capped))
        failed: dict[str, Any] = {}
        assert await collect(panel_stream.speech("A. B.", broken, failed)) == b""
        return capped, failed

    capped, failed = asyncio.run(go())
    assert capped["speech_bytes"] == 3200 and capped["speech_capped"]
    assert failed["speech_failed"]


def test_a_slow_group_is_covered_by_keep_alives(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(panel_stream, "ALIVE_S", 0.01)

    async def synth(words: str, budget: int) -> bytes:
        await asyncio.sleep(0.05)
        return _pcm(10)

    body = asyncio.run(collect(panel_stream.speech("Slow.", synth, {})))
    assert body.startswith(panel_stream.record(panel_stream.ALIVE))


def test_a_panel_going_away_stops_the_synthesis() -> None:
    cancelled: list[str] = []

    async def synth(words: str, budget: int) -> bytes:
        try:
            if words != "One.":
                await asyncio.sleep(10)
            return _pcm(100)
        except asyncio.CancelledError:
            cancelled.append(words)
            raise

    async def go() -> None:
        gen = panel_stream.speech("One. Two.", synth, {})
        await gen.__anext__()  # the first group's record, the second already synthesizing
        await asyncio.sleep(0.01)
        await gen.aclose()  # the panel went away

    asyncio.run(go())
    assert cancelled == ["Two."]


# ---- the turn -----------------------------------------------------------------------------------


class _Live:
    """The PWA turn's live broker, as far as the stream uses it: `stream(after)` and `task`."""

    def __init__(self, frames: list[bytes], acc: Any, gap: float = 0.0, hang: bool = False) -> None:
        self.frames, self.acc, self.gap, self.hang = frames, acc, gap, hang
        self._task: asyncio.Task[None] | None = None

    @property
    def task(self) -> asyncio.Task[None]:
        if self._task is None:

            async def run() -> None:
                await asyncio.sleep(3600 if self.hang else self.gap * (len(self.frames) + 1))

            self._task = asyncio.ensure_future(run())
        return self._task

    async def stream(self, after: int = 0) -> AsyncIterator[bytes]:
        for frame in self.frames:
            await asyncio.sleep(self.gap)
            yield frame
        if self.hang:
            await asyncio.sleep(3600)
        await self.task


def _acc(text: str, stop: str = "end_turn", steps: list[dict[str, Any]] | None = None) -> Any:
    return SimpleNamespace(answer_text=text, stop_reason=stop, tool_steps=lambda: steps or [])


def _turn(
    live: Any = None,
    *,
    heard: str = "high tide at Port St John",
    voice: bool = True,
    early: panel_agent.Answer | None = None,
    stt_fails: bool = False,
    synth_log: list[str] | None = None,
    cap_s: float = 5.0,
    steps: bool = False,
    fillers: bool = False,
) -> panel_stream.Turn:
    async def transcribe() -> str:
        if stt_fails:
            raise RuntimeError("whisper down")
        return heard

    async def start(words: str) -> panel_agent.Started:
        s = panel_agent.Started(
            panel_agent.SessionContext(), "session-1", asyncio.get_running_loop().time()
        )
        s.live = live
        if early is not None:
            s.early = early
        return s

    async def synth(started: panel_agent.Started) -> panel_stream.Synth:
        async def say(words: str, budget: int) -> bytes:
            if synth_log is not None:
                synth_log.append(words)
            return _pcm(100)

        return say

    return panel_stream.Turn(
        transcribe=transcribe,
        start=start,
        synth=synth,
        agent="jerv",
        voice=voice,
        cap_s=cap_s,
        steps=steps,
        fillers=fillers,
    )


def _run(turn: panel_stream.Turn) -> list[tuple[int, bytes]]:
    return parse(asyncio.run(collect(panel_stream.agent_turn(turn))))


def test_a_tool_run_streams_status_then_the_whole_answer_and_its_speech() -> None:
    frames = [
        _frame(
            {"type": "tool_call", "id": "1", "name": "web_search", "arguments": {"query": "tides"}}
        ),
        _frame({"type": "tool_call", "id": "2", "name": "web_fetch", "arguments": {}}),
        _frame({"type": "text_delta", "text": "High"}),
    ]
    answer = "**High tide** is at 4:12 pm. Low tide is at 10:30 pm. " + "More detail. " * 120
    said: list[str] = []
    recs = _run(_turn(_Live(frames, _acc(answer)), synth_log=said))
    kinds = [k for k, _ in recs]
    assert kinds[:5] == [
        panel_stream.HEARD,
        panel_stream.STATUS,
        panel_stream.STATUS,
        panel_stream.STATUS,
        panel_stream.STATUS,
    ]
    assert recs[0][1] == b"high tide at Port St John"
    assert [p.decode() for k, p in recs if k == panel_stream.STATUS] == [
        "Thinking…",
        "Searching the web: tides…",
        "Reading a web page…",
        "Writing the answer…",
    ]
    (flags, text) = next((p[0], p[1:]) for k, p in recs if k == panel_stream.ANSWER)
    assert flags == panel_stream.ANSWER_SPEECH | panel_stream.ANSWER_CUT
    assert text.decode().startswith("High tide is at 4:12 pm.") and text.decode().endswith("…")
    assert len(text) <= panel_stream.TEXT_BYTES
    # The speech is the WHOLE answer, past what the screen keeps.
    assert said[0] == "High tide is at 4:12 pm." and " ".join(said).count("More detail.") == 120
    assert kinds[-1] == panel_stream.END and recs[-1][1] == bytes([panel_stream.END_OK])
    assert panel_stream.PCM in kinds


def _slow_search() -> list[bytes]:
    return [
        _frame({"type": "tool_call", "id": "1", "name": "web_search", "arguments": {"query": "x"}}),
        _frame({"type": "tool_result", "tool_call_id": "1"}),
        _frame({"type": "text_delta", "text": "Here"}),
    ]


def test_a_long_look_up_says_it_is_still_at_it_before_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(panel_stream, "FILLER_AFTER_S", 0.05)
    monkeypatch.setattr(panel_stream, "FILLER_EVERY_S", 10.0)
    said: list[str] = []
    recs = _run(
        _turn(_Live(_slow_search(), _acc("Here it is."), gap=1.0), synth_log=said, fillers=True)
    )
    kinds = [k for k, _ in recs]
    assert said[0] == "Still searching for that, one moment."
    assert said[1:] == ["Here it is."], "one filler, then only the answer's own voice"
    assert panel_stream.PCM in kinds[: kinds.index(panel_stream.ANSWER)]


def test_a_slow_call_beside_a_quick_one_still_gets_its_filler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(panel_stream, "FILLER_AFTER_S", 0.05)
    frames = [
        _frame(
            {
                "type": "tool_call",
                "id": "a",
                "name": "web_fetch",
                "arguments": {"url": "https://a.com/x"},
            }
        ),
        _frame(
            {
                "type": "tool_call",
                "id": "b",
                "name": "web_fetch",
                "arguments": {"url": "https://apnews.com/y"},
            }
        ),
        _frame({"type": "tool_result", "tool_call_id": "a"}),
        _frame({"type": "tool_result", "tool_call_id": "b"}),
        _frame({"type": "text_delta", "text": "Here"}),
    ]
    said: list[str] = []
    _run(_turn(_Live(frames, _acc("Here it is."), gap=0.3), synth_log=said, fillers=True))
    assert said[0].startswith("Still reading") and said[-1] == "Here it is."


def test_a_quick_answer_and_the_desk_panel_say_no_filler(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(panel_stream, "FILLER_AFTER_S", 0.05)
    quick: list[str] = []
    _run(_turn(_Live(_slow_search(), _acc("Here it is."), gap=0.0), synth_log=quick, fillers=True))
    assert quick == ["Here it is."]
    panel: list[str] = []
    _run(_turn(_Live(_slow_search(), _acc("Here it is."), gap=0.4), synth_log=panel))
    assert panel == ["Here it is."]


def test_filler_lines_fit_the_look_up_and_vary() -> None:
    assert (
        panel_stream.filler_line("web_fetch", "apnews.com", 0)
        == "Still reading apnews.com, one moment."
    )
    assert panel_stream.filler_line("web_fetch", "", 0) == "Still reading it, one moment."
    assert panel_stream.filler_line("news_search", "SpaceX", 1) == "Still looking that up, hang on."
    lines = {panel_stream.filler_line("weather", "", n) for n in range(3)}
    assert len(lines) == 3


def test_voice_off_sends_the_words_and_no_speech() -> None:
    recs = _run(_turn(_Live([], _acc("Done.")), voice=False))
    answer = next(p for k, p in recs if k == panel_stream.ANSWER)
    assert answer == b"\x00Done."
    assert panel_stream.PCM not in [k for k, _ in recs]


def test_nothing_heard_and_a_deaf_box_end_plainly() -> None:
    assert _run(_turn(heard="")) == [(panel_stream.END, bytes([panel_stream.END_NOTHING]))]
    end = _run(_turn(stt_fails=True))[-1]
    assert end[0] == panel_stream.END and end[1][0] == panel_stream.END_FAILED


def test_a_busy_thread_answers_at_once_without_pointing_at_the_app() -> None:
    busy = panel_agent.Answer(panel_agent.BUSY, "busy", "s", 0, panel_agent.BUSY_STREAM)
    recs = _run(_turn(early=busy, voice=False))
    assert next(p for k, p in recs if k == panel_stream.ANSWER)[1:] == (
        panel_agent.BUSY_STREAM.encode()
    )
    assert "app" not in panel_agent.BUSY_STREAM


def test_a_finished_turn_names_its_question_and_answer_after_the_words() -> None:
    """IDS (0.0.21): the turn's two `seq`s, right after ANSWER, so the panel names the bubbles it
    just made to Listen and Load earlier; never for a turn still running or answered early."""
    asked: list[str] = []

    async def ids(started: panel_agent.Started) -> tuple[int, int] | None:
        asked.append(started.session_id)
        return (41, 42)

    turn = _turn(_Live([], _acc("Low at 14:52.")))
    turn.ids = ids
    recs = _run(turn)
    kinds = [k for k, _ in recs]
    at = kinds.index(panel_stream.IDS)
    assert kinds[at - 1] == panel_stream.ANSWER and kinds[at + 1] == panel_stream.SPOKEN
    assert struct.unpack("<QQ", recs[at][1]) == (41, 42) and asked == ["session-1"]

    busy = panel_agent.Answer(panel_agent.BUSY, "busy", "s", 0, panel_agent.BUSY_STREAM)
    early = _turn(early=busy, voice=False)
    early.ids = ids
    assert panel_stream.IDS not in [k for k, _ in _run(early)]

    async def none(started: panel_agent.Started) -> tuple[int, int] | None:
        return None

    async def broken(started: panel_agent.Started) -> tuple[int, int] | None:
        raise RuntimeError("db down")

    for named in (none, broken):
        quiet = _turn(_Live([], _acc("Done.")), voice=False)
        quiet.ids = named
        recs = _run(quiet)
        assert panel_stream.IDS not in [k for k, _ in recs]
        assert recs[-1] == (panel_stream.END, bytes([panel_stream.END_OK]))


def test_a_question_says_what_it_is() -> None:
    steps = [{"name": "ask_owner", "args": {"questions": [{"question": "Which beach?"}]}}]
    recs = _run(_turn(_Live([], _acc("I need to check.", AWAITING_OWNER, steps)), voice=False))
    text = next(p for k, p in recs if k == panel_stream.ANSWER)[1:].decode()
    assert text == "I need to check. Jerv asks: Which beach? Answer it in the app."


def test_a_staged_change_says_what_waits() -> None:
    steps = [{"name": "manage_appointment", "proposal": {"kind": "appointment"}}]
    recs = _run(_turn(_Live([], _acc("", steps=steps)), voice=False))
    text = next(p for k, p in recs if k == panel_stream.ANSWER)[1:].decode()
    assert text == "Jerv wants to change your calendar. Confirm it in the app."


def test_quiet_stretches_are_kept_alive_and_the_cap_leaves_the_turn_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(panel_stream, "ALIVE_S", 0.01)

    async def go() -> tuple[list[tuple[int, bytes]], _Live]:
        live = _Live([], _acc("late"), hang=True)
        body = await collect(panel_stream.agent_turn(_turn(live, voice=False, cap_s=0.08)))
        assert not live.task.done(), "the panel's cap never ends the owner's turn"
        live.task.cancel()
        return parse(body), live

    recs, _ = asyncio.run(go())
    kinds = [k for k, _ in recs]
    assert kinds.count(panel_stream.ALIVE) >= 3
    text = next(p for k, p in recs if k == panel_stream.ANSWER)[1:].decode()
    assert text == panel_agent.STILL_WORKING_STREAM


def test_a_panel_going_away_mid_turn_leaves_the_turn_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(panel_stream, "ALIVE_S", 0.01)

    async def go() -> bool:
        live = _Live(
            [_frame({"type": "tool_call", "id": "1", "name": "weather"})], _acc("x"), hang=True
        )
        gen = panel_stream.agent_turn(_turn(live))
        seen = b""
        while b"Checking the weather" not in seen:
            seen += await gen.__anext__()
        await gen.aclose()
        alive = not live.task.done()
        live.task.cancel()
        return alive

    assert asyncio.run(go()), "BOOT on the panel never cancels the owner's turn"


def test_a_turn_that_never_starts_is_an_answer_too() -> None:
    async def start(words: str) -> panel_agent.Started:
        raise RuntimeError("no owner")

    turn = _turn()
    turn.start = start
    recs = _run(turn)
    assert recs[-1][0] == panel_stream.END and recs[-1][1][0] == panel_stream.END_FAILED
    assert next(p for k, p in recs if k == panel_stream.ANSWER)[1:] == panel_agent.FAILED.encode()


def test_frames_that_say_nothing_still_get_keep_alives(monkeypatch: pytest.MonkeyPatch) -> None:
    """A sub-agent fan or a long reasoning phase streams frames that make no status line; the
    gap between records SENT must stay near ALIVE_S or the panel's idle timeout fires (#1687)."""
    monkeypatch.setattr(panel_stream, "ALIVE_S", 0.05)
    chatter = _frame({"type": "subagent_delta", "child_id": "c1", "text": "x"})
    live = _Live([chatter] * 150, _acc("done"), gap=0.004)

    async def go() -> list[float]:
        started = panel_agent.Started(
            panel_agent.SessionContext(), "session-1", asyncio.get_running_loop().time()
        )
        started.live = live
        loop = asyncio.get_running_loop()
        stamps = [loop.time()]
        async for _ in panel_stream._follow(started, 5.0, {}):
            stamps.append(loop.time())
        stamps.append(loop.time())
        return stamps

    stamps = asyncio.run(go())
    gaps = [b - a for a, b in zip(stamps, stamps[1:], strict=False)]
    assert len(stamps) > 6, "keep-alives flow while non-status frames stream"
    assert max(gaps) < 0.05 * 2.5


# ---- the steps (firmware-c6 0.0.14) ---------------------------------------------------------


def test_a_step_record_is_an_index_and_a_one_line_label() -> None:
    rec = panel_stream.step_start_record(3, "web_search · " + "tide " * 40)
    assert rec[0] == panel_stream.STEP_START and rec[3] == 3
    label = rec[4:]
    assert len(label) <= panel_stream.STEP_BYTES and label.decode().endswith("…")
    assert panel_stream.step_start_record(0, "web_fetch · a.example")[4:] == (
        "web_fetch · a.example".encode()
    )
    assert panel_stream.step_done_record(7, True) == b"\x08\x02\x00\x07\x01"
    assert panel_stream.step_done_record(7, False)[-1] == 0


def test_a_step_reads_as_the_tool_s_shorthand_and_its_target() -> None:
    label = panel_stream.step_label
    assert label("web_search", {"query": "tide  Port St John"}) == "web_search · tide Port St John"
    assert label("web_fetch", {"url": "https://www.tide-forecast.com/x"}) == (
        "web_fetch · tide-forecast.com"
    )
    assert label("weather") == "weather" and label("") == "tool"


def test_steps_start_finish_and_keep_the_phase_between_them() -> None:
    st = panel_stream.Steps()
    out = [
        st.feed(_frame({"type": "reasoning_delta", "text": "hm"})),
        st.feed(
            _frame(
                {"type": "tool_call", "id": "a", "name": "web_search", "arguments": {"query": "x"}}
            )
        ),
        st.feed(_frame({"type": "tool_progress", "tool_call_id": "a", "label": "page 2"})),
        st.feed(_frame({"type": "tool_progress", "tool_call_id": "zz", "label": "stray"})),
        st.feed(_frame({"type": "tool_result", "tool_call_id": "a", "ok": True})),
        st.feed(_frame({"type": "tool_call", "id": "b", "name": "web_fetch", "arguments": {}})),
        st.feed(_frame({"type": "tool_result", "tool_call_id": "b", "ok": False})),
        st.feed(_frame({"type": "tool_result", "tool_call_id": "b", "ok": True})),
        st.feed(_frame({"type": "text_delta", "text": "High"})),
        st.feed(_frame({"type": "text_delta", "text": " tide"})),
        st.feed(_frame({"type": "tool_call", "id": "c", "name": "weather", "arguments": {}})),
        st.feed(b": keepalive\n\n"),
    ]
    assert out[0] == [] and out[3] == [] and out[7] == [] and out[9] == [] and out[11] == []
    assert out[1] == [panel_stream.step_start_record(0, "web_search · x")]
    assert out[2] == [panel_stream.step_start_record(0, "web_search · x · page 2")]
    assert out[4] == [panel_stream.step_done_record(0, True)]
    assert out[5] == [panel_stream.step_start_record(1, "web_fetch")]
    assert out[6] == [panel_stream.step_done_record(1, False)]
    assert out[8] == [panel_stream.status_record(panel_stream.WRITING)]
    assert out[10] == [
        panel_stream.step_start_record(2, "weather"),
        panel_stream.status_record(panel_stream.THINKING),
    ], "a tool after the writing began puts the phase back to thinking"
    assert st.tools == 3


def test_a_turn_with_more_tools_than_an_index_holds_reuses_the_last() -> None:
    st = panel_stream.Steps()
    recs: list[bytes] = []
    for i in range(panel_stream.STEP_MAX + 3):
        recs = st.feed(_frame({"type": "tool_call", "id": str(i), "name": "t", "arguments": {}}))
    assert recs[0][3] == panel_stream.STEP_MAX


def test_a_panel_that_asks_for_steps_gets_them_and_no_tool_status() -> None:
    frames = [
        _frame(
            {"type": "tool_call", "id": "1", "name": "web_search", "arguments": {"query": "tides"}}
        ),
        _frame({"type": "tool_result", "tool_call_id": "1", "ok": True}),
        _frame({"type": "text_delta", "text": "High"}),
    ]
    recs = _run(_turn(_Live(frames, _acc("High tide at 4.")), steps=True))
    kinds = [k for k, _ in recs]
    assert kinds[:5] == [
        panel_stream.HEARD,
        panel_stream.STATUS,
        panel_stream.STEP_START,
        panel_stream.STEP_DONE,
        panel_stream.STATUS,
    ]
    assert [p.decode() for k, p in recs if k == panel_stream.STATUS] == [
        "Thinking…",
        "Writing the answer…",
    ]
    assert recs[2][1] == b"\x00web_search \xc2\xb7 tides" and recs[3][1] == b"\x00\x01"
    assert kinds[-1] == panel_stream.END


def test_a_repeated_progress_label_is_said_once() -> None:
    st = panel_stream.Steps()
    st.feed(_frame({"type": "tool_call", "id": "a", "name": "web_search", "arguments": {}}))
    tick = _frame({"type": "tool_progress", "tool_call_id": "a", "label": "Writing"})
    assert st.feed(tick) == [panel_stream.step_start_record(0, "web_search · Writing")]
    assert st.feed(tick) == []  # the next preview frame of the same phase
    nxt = _frame({"type": "tool_progress", "tool_call_id": "a", "label": "Revising"})
    assert st.feed(nxt) == [panel_stream.step_start_record(0, "web_search · Revising")]


def test_the_desk_panel_s_stream_hears_what_parakeet_heard(monkeypatch: pytest.MonkeyPatch) -> None:
    """`endpoint._agent_stream` hands the transcript on as it is: it unpacked a tuple the
    transcriber never returned, so every JT2 turn ended "the box could not hear"."""
    from jbrain.api import endpoint

    async def transcribe(settings: Any, audio: bytes) -> str:
        return "high tide"

    async def start_turn(*_a: Any, **_k: Any) -> panel_agent.Started:
        s = panel_agent.Started(
            panel_agent.SessionContext(), "s", asyncio.get_running_loop().time()
        )
        s.early = s.answer("At four.", "end_turn")
        return s

    monkeypatch.setattr(endpoint, "_panel_transcribe", transcribe)
    monkeypatch.setattr(panel_agent, "start_turn", start_turn)
    state = SimpleNamespace(settings=SimpleNamespace(), settings_store=None, session_maker=None)
    request: Any = SimpleNamespace(app=SimpleNamespace(state=state))
    principal: Any = SimpleNamespace()

    async def go() -> bytes:
        resp = endpoint._agent_stream(  # noqa: SLF001
            principal,
            request,
            b"\x00\x00" * 800,
            0.0,
            agent="jerv",
            voice=False,
            fresh=False,
        )
        return b"".join([cast(bytes, c) async for c in resp.body_iterator])

    recs = parse(asyncio.run(go()))
    assert recs[0] == (panel_stream.HEARD, b"high tide")
    assert recs[-1] == (panel_stream.END, bytes([panel_stream.END_OK]))


def test_a_reminder_record_is_its_time_and_its_chip_on_one_line() -> None:
    ((kind, payload),) = parse(
        panel_stream.MAGIC + panel_stream.reminder_record(1766530800, "6:00 PM ·\ncall Mum")
    )
    assert kind == panel_stream.REMINDER
    assert struct.unpack("<Q", payload[:8])[0] == 1766530800
    assert payload[8:].decode() == "6:00 PM · call Mum"
    long = parse(panel_stream.MAGIC + panel_stream.reminder_record(-5, "x" * 200))[0][1]
    assert struct.unpack("<Q", long[:8])[0] == 0 and len(long) - 8 == panel_stream.STEP_BYTES


def test_extras_go_just_before_the_answer_and_a_broken_one_costs_only_itself() -> None:
    turn = _turn(_Live([], _acc("Done.")), voice=False)
    turn.extras = lambda started: [panel_stream.reminder_record(1, "chip")]
    kinds = [k for k, _ in _run(turn)]
    assert kinds[kinds.index(panel_stream.ANSWER) - 1] == panel_stream.REMINDER

    def broken(started: panel_agent.Started) -> list[bytes]:
        raise RuntimeError("no chips")

    turn = _turn(_Live([], _acc("Done.")), voice=False)
    turn.extras = broken
    recs = _run(turn)
    assert panel_stream.REMINDER not in [k for k, _ in recs]
    assert recs[-1] == (panel_stream.END, bytes([panel_stream.END_OK]))


# ---- speech while it is still being written (`early=1`, firmware-c6 0.0.28) -------------------


def test_a_sentence_ends_at_its_stop_never_in_a_name_code_or_before_a_lowercase_word() -> None:
    ends = panel_stream.sentence_ends
    text = "Dr. Ruiz is in. See St. Augustine! Use e.g. this one. Done"
    assert [text[:e] for e in ends(text)] == [
        "Dr. Ruiz is in.",
        "Dr. Ruiz is in. See St. Augustine!",
        "Dr. Ruiz is in. See St. Augustine! Use e.g. this one.",
    ]
    code = "Run this:\n```\nx = 1. y = 2. z\n```\nThat is all. "
    assert [code[:e].rsplit("\n", 1)[-1] for e in ends(code)][-1] == "That is all."
    assert all(code.count("```", 0, e) % 2 == 0 for e in ends(code)), "never inside the fence"
    assert ends('He said "stop." Then') == [len('He said "stop."')]


def test_a_long_first_sentence_is_voiced_from_its_first_clause() -> None:
    long = "High tide at Port St John is at 4:12 pm, and the low is at 10:30 tonight."
    assert panel_stream.speech_groups(long) == [
        "High tide at Port St John is at 4:12 pm,",
        "and the low is at 10:30 tonight.",
    ]
    # Too few words before the comma, or too few after it, and the sentence goes whole.
    assert panel_stream.speech_groups("Yes, it is.") == ["Yes, it is."]
    assert panel_stream.first_clause("It is four o'clock, now.") == 0
    assert panel_stream.first_clause("Done. Then it rains, and so on and on.") == 0


def _deltas(*parts: str) -> list[bytes]:
    return [_frame({"type": "text_delta", "text": p}) for p in parts]


def _early_run(
    frames: list[bytes], answer: str, *, gap: float = 0.05, **kw: Any
) -> tuple[list[tuple[int, bytes]], list[str], dict[str, Any]]:
    said: list[str] = []
    turn = _turn(_Live(frames, _acc(answer, **kw), gap=gap), synth_log=said, steps=True)
    turn.early_speech = True

    async def ids(started: panel_agent.Started) -> tuple[int, int] | None:
        return (7, 8)

    turn.ids = ids
    return _run(turn), said, turn.stats


def test_each_sentence_is_spoken_as_it_is_written_and_the_last_answer_is_the_whole() -> None:
    parts = ["High tide is", " at 4:12 pm. ", "Low tide is at", " 10:30 pm. ", "Sleep well."]
    answer = "".join(parts)
    recs, said, stats = _early_run(_deltas(*parts), answer)
    kinds = [k for k, _ in recs]
    answers = [(p[0], p[1:].decode()) for k, p in recs if k == panel_stream.ANSWER]
    more = panel_stream.ANSWER_SPEECH | panel_stream.ANSWER_MORE
    # The first ANSWER carries the first sentence, and its speech follows it at once, long
    # before the turn is over.
    assert answers[0] == (more, "High tide is at 4:12 pm.")
    assert kinds[kinds.index(panel_stream.ANSWER) + 1] == panel_stream.SPOKEN
    assert all(flags == more for flags, _ in answers[:-1])
    # Each MORE answer is the words said so far; the last is the whole answer, as without early.
    assert answers[1][1] == "High tide is at 4:12 pm. Low tide is at 10:30 pm."
    assert answers[-1] == (panel_stream.ANSWER_SPEECH, answer.strip())
    assert said == ["High tide is at 4:12 pm.", "Low tide is at 10:30 pm.", "Sleep well."]
    # IDS follows the last ANSWER; the speech still owed follows IDS.
    last = len(kinds) - 1 - kinds[::-1].index(panel_stream.ANSWER)
    assert kinds[last + 1] == panel_stream.IDS and kinds[-1] == panel_stream.END
    assert panel_stream.PCM in kinds[last:]
    # The ring only moves forward, and ends full.
    marks = [struct.unpack("<HHI", p)[:2] for k, p in recs if k == panel_stream.SPOKEN]
    assert [lo for lo, _ in marks] == sorted(lo for lo, _ in marks)
    assert all(lo <= hi for lo, hi in marks) and marks[-1][1] == 1000
    assert stats["early_pieces"] == 2 and "voice_ms" in stats and "voice_at" not in stats


def test_what_is_written_before_a_tool_is_said_while_the_tool_runs() -> None:
    frames = [
        *_deltas("Let me check the weather"),
        _frame({"type": "tool_call", "id": "1", "name": "weather", "arguments": {}}),
        _frame({"type": "tool_result", "tool_call_id": "1"}),
        *_deltas("It is 72 and sunny."),
    ]
    recs, said, _ = _early_run(frames, "Let me check the weatherIt is 72 and sunny.", gap=0.2)
    kinds = [k for k, _ in recs]
    assert said == ["Let me check the weather.", "It is 72 and sunny."]
    # Its speech went out before the tool's step did: the voice covers the wait.
    assert kinds.index(panel_stream.PCM) < kinds.index(panel_stream.STEP_DONE)


def test_words_taken_back_before_they_are_said_never_are_and_what_waits_is_said_last() -> None:
    frames = [
        *_deltas("Here is the plan. ", "loop loop loop"),
        _frame({"type": "reasoning_reclassify", "text": "loop loop loop"}),
        *_deltas("Thing one is done."),
    ]
    steps = [{"name": "ask_owner", "args": {"questions": [{"question": "Which day?"}]}}]
    recs, said, _ = _early_run(
        frames, "Here is the plan. Thing one is done.", stop=AWAITING_OWNER, steps=steps
    )
    assert "loop" not in " ".join(said)
    assert said[0] == "Here is the plan."
    assert said[-1] == "Thing one is done. Jerv asks: Which day? Answer it in the app."
    final = [p[1:].decode() for k, p in recs if k == panel_stream.ANSWER][-1]
    assert final.endswith("Answer it in the app.")


def test_an_answer_rewritten_after_some_was_said_is_not_said_again() -> None:
    recs, said, _ = _early_run(_deltas("First part. ", "Second part. "), "Something else entirely.")
    assert said[0] == "First part." and "Something else entirely." not in said
    assert [p[1:].decode() for k, p in recs if k == panel_stream.ANSWER][-1] == (
        "Something else entirely."
    )


def test_a_turn_done_before_its_first_sentence_is_the_same_bytes_as_without_early() -> None:
    def go(early: bool) -> bytes:
        turn = _turn(_Live([], _acc("Done. All of it.")))
        turn.early_speech = early
        return asyncio.run(collect(panel_stream.agent_turn(turn)))

    assert go(True) == go(False)


def test_a_voice_that_fails_before_its_first_word_falls_back_to_the_whole_answer() -> None:
    calls: list[str] = []

    async def synth(started: panel_agent.Started) -> panel_stream.Synth:
        async def say(words: str, budget: int) -> bytes:
            calls.append(words)
            if len(calls) == 1:
                raise RuntimeError("kokoro hiccup")
            return _pcm(100)

        return say

    turn = _turn(
        _Live(_deltas("One thing. ", "Two things."), _acc("One thing. Two things."), gap=0.1)
    )
    turn.synth = synth
    turn.early_speech = True
    recs = _run(turn)
    answers = [p for k, p in recs if k == panel_stream.ANSWER]
    assert len(answers) == 1 and answers[0][0] == panel_stream.ANSWER_SPEECH
    assert calls[0] == "One thing." and calls[1:] == ["One thing.", "Two things."]
    assert recs[-1] == (panel_stream.END, bytes([panel_stream.END_OK]))


def test_a_panel_that_goes_away_mid_answer_stops_the_voice_and_not_the_turn() -> None:
    cancelled: list[str] = []
    live = _Live(
        _deltas("One. ", "Two. ", "Three. ", "Four."), _acc("One. Two. Three. Four."), gap=0.05
    )

    async def synth(started: panel_agent.Started) -> panel_stream.Synth:
        async def say(words: str, budget: int) -> bytes:
            try:
                await asyncio.sleep(0.2 if words == "One." else 5.0)
                return _pcm(100)
            except asyncio.CancelledError:
                cancelled.append(words)
                raise

        return say

    turn = _turn(live)
    turn.synth = synth
    turn.early_speech = True

    async def go() -> bool:
        gen = panel_stream.agent_turn(turn)
        async for chunk in gen:
            if chunk[:1] == bytes([panel_stream.PCM]):
                break
        await asyncio.sleep(0.1)
        await gen.aclose()
        return live.task.cancelled()

    assert asyncio.run(go()) is False, "the agent's turn is never touched"
    assert cancelled, "the piece being synthesized was let go"


def test_an_answer_said_whole_while_written_still_fills_the_ring() -> None:
    parts = ["One thing. ", "Two things.\n"]
    recs, said, _ = _early_run(_deltas(*parts), "".join(parts))
    marks = [struct.unpack("<HHI", p) for k, p in recs if k == panel_stream.SPOKEN]
    assert said == ["One thing.", "Two things."]
    assert marks[-1][1] == 1000 and marks[-1][2] == 0, "a last mark with no speech fills it"


def test_a_piece_that_fails_mid_answer_is_said_again_with_the_rest_after_the_turn() -> None:
    calls: list[str] = []

    async def synth(started: panel_agent.Started) -> panel_stream.Synth:
        async def say(words: str, budget: int) -> bytes:
            calls.append(words)
            if words == "Two things.":
                await asyncio.sleep(0.05)
                raise RuntimeError("kokoro hiccup")
            return _pcm(100)

        return say

    answer = "One thing. Two things. Three things. Four."
    # Two sentences in one delta: one cut, two pieces, the second failing.
    parts = ["One thing. ", "Three things. Two things. ", "Four."]
    answer = "".join(parts)
    turn = _turn(_Live(_deltas(*parts), _acc(answer), gap=0.02))
    turn.synth = synth
    turn.early_speech = True
    recs = _run(turn)
    early = [p[1:].decode() for k, p in recs if k == panel_stream.ANSWER][:-1]
    assert early == ["One thing.", "One thing. Three things."]
    # The failed words lead the speech owed at the end, and nothing said is said again.
    assert calls[:3] == ["One thing.", "Three things.", "Two things."]
    assert calls[3:] == ["Two things. Four."]
    kinds = [k for k, _ in recs]
    last = len(kinds) - 1 - kinds[::-1].index(panel_stream.ANSWER)
    assert panel_stream.PCM in kinds[last:], "the owed speech went out"
    assert recs[-1] == (panel_stream.END, bytes([panel_stream.END_OK]))


def test_early_speech_waits_out_a_route_whose_narration_is_thinking() -> None:
    async def go(provider: str, model: str) -> bool:
        class Router:
            async def effective_spec(self, task: str, strength: str | None = None) -> Any:
                assert task == "agent.turn"
                return provider, model

        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(llm_router=Router())))
        return await panel_agent.narration_is_answer(cast(Any, request))

    assert asyncio.run(go("anthropic", "claude-x")) is True
    assert asyncio.run(go("local", "gpt-oss-120b")) is False, (
        "harmony: its tool rounds are thinking"
    )
