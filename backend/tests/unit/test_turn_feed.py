"""A turn with no live handle in the api, published through the live hub and mirrored there
(REAL_STREAMING_PLAN.md S5): what the worker writes is what a reattaching screen is served."""

import asyncio
import json
import uuid
from typing import Any

from jbrain import live_hub
from jbrain.agent import turn_feed
from jbrain.agent.contracts import DoneEvent, ReasoningDelta, TextDelta
from jbrain.agent.run_bus import RunBus
from jbrain.db.session import SessionContext

CTX = SessionContext(principal_id="owner-1", principal_kind="owner")
RUN = str(uuid.uuid4())
CHAT = str(uuid.uuid4())


class _Notified:
    def __init__(self) -> None:
        self.payloads: list[str] = []

    def __call__(self, *_a: Any, **_k: Any) -> "_Notified":
        return self

    async def __aenter__(self) -> "_Notified":
        return self

    async def __aexit__(self, *_a: Any) -> bool:
        return False

    async def execute(self, _sql: Any, params: dict[str, Any]) -> None:
        self.payloads.append(params["payload"])


def _slices(notified: _Notified) -> list[live_hub.Slice]:
    pieces = [live_hub.parse(p) for p in notified.payloads]
    assert all(p is not None for p in pieces)
    return [p for p in pieces if p is not None]


def _text(head: dict[str, Any], *frames: str, end: bool = True) -> str:
    text = f": turn {json.dumps(head)}\n\n" + "".join(f"data: {f}\n\n" for f in frames)
    return text + (": end\n\n" if end else "")


def _head() -> dict[str, Any]:
    return {"session": CHAT, "principal": "owner-1", "question": "Read my note"}


def _hear(remote: turn_feed.RemoteTurns, text: str, *, cut: int = 7, run: str = RUN) -> None:
    """`text` as the hub would deliver it: in slices that cut frames anywhere."""
    offset = 0
    for i in range(0, len(text), cut):
        piece = text[i : i + cut]
        remote.hear(live_hub.Slice(turn_feed.key(run), 0, offset, piece))
        offset += live_hub.units(piece)


async def test_the_feed_publishes_the_turn_s_frames_between_its_header_and_end(
    monkeypatch: Any,
) -> None:
    notified = _Notified()
    monkeypatch.setattr(live_hub, "scoped_session", notified)
    feed = turn_feed.TurnFeed(object(), CTX, run_id=RUN, session_id=CHAT, question="hi")  # type: ignore[arg-type]
    async with feed:
        feed.emit(ReasoningDelta(text="Thinking"))
        await asyncio.sleep(live_hub.LIVE_S * 2)
        feed.emit(TextDelta(text="Hello 👋"))
    slices = _slices(notified)
    assert {s.key for s in slices} == {turn_feed.key(RUN)}
    whole = ""
    for piece in slices:
        assert piece.offset == live_hub.units(whole)
        whole += piece.text
    head, *frames, end, tail = whole.split("\n\n")
    assert json.loads(head.removeprefix(": turn ")) == {
        "session": CHAT,
        "principal": "owner-1",
        "question": "hi",
    }
    assert [json.loads(f.removeprefix("data: "))["type"] for f in frames] == [
        "reasoning_delta",
        "text_delta",
    ]
    assert end.startswith(": end ") and json.loads(end.removeprefix(": end "))["session"] == CHAT
    assert tail == ""


async def test_what_the_feed_publishes_the_mirror_serves(monkeypatch: Any) -> None:
    notified = _Notified()
    monkeypatch.setattr(live_hub, "scoped_session", notified)
    bus = RunBus()
    heard = bus.subscribe("owner-1")
    remote = turn_feed.RemoteTurns(bus)
    feed = turn_feed.TurnFeed(object(), CTX, run_id=RUN, session_id=CHAT)  # type: ignore[arg-type]
    async with feed:
        feed.emit(TextDelta(text="The note says "))
        feed.emit(TextDelta(text="three things."))
        feed.emit(DoneEvent(stop_reason="end_turn"))
    for piece in _slices(notified):
        remote.hear(piece)
    live = remote.get(RUN)
    assert live is not None and live.done
    assert live.session_id == CHAT
    assert live.acc is not None and live.acc.render_snapshot()["content"] == (
        "The note says three things."
    )
    frames = [f async for f in live.stream(0)]
    assert [json.loads(f.decode()[6:])["type"] for f in frames] == [
        "text_delta",
        "text_delta",
        "done",
    ]
    assert [heard.get_nowait().wire()["type"] for _ in range(heard.qsize())] == [
        "run_started",
        "run_ended",
    ]


def test_a_frame_cut_across_slices_is_whole_on_the_mirror() -> None:
    remote = turn_feed.RemoteTurns()
    _hear(remote, _text(_head(), TextDelta(text="ok 🙂 done").model_dump_json(), end=False), cut=3)
    live = remote.get(RUN)
    assert live is not None and not live.done
    assert live.frame_index == 1
    assert live.question == "Read my note"
    assert remote.for_session(CHAT) == (RUN, live)


def test_a_repeated_slice_adds_nothing_and_a_gap_ends_the_mirror() -> None:
    remote = turn_feed.RemoteTurns()
    text = _text(_head(), TextDelta(text="one").model_dump_json(), end=False)
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, 0, text))
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, 0, text))
    live = remote.get(RUN)
    assert live is not None and live.frame_index == 1
    lost = live_hub.units(text) + 10
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, lost, "data: {}\n\n"))
    assert live.done
    assert remote.for_session(CHAT) is None


def test_a_turn_joined_midway_or_off_a_bad_key_is_not_mirrored() -> None:
    remote = turn_feed.RemoteTurns()
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, 40, "data: {}\n\n"))
    remote.hear(live_hub.Slice("turn:not-a-run", 0, 0, _text(_head())))
    assert remote.get(RUN) is None


def test_a_turn_without_a_good_header_names_no_chat_to_serve() -> None:
    remote = turn_feed.RemoteTurns()
    _hear(remote, ': turn {"session": "nope"}\n\n' + "data: {}\n\n")
    assert remote.get(RUN) is None
    other = str(uuid.uuid4())
    _hear(remote, "data: {}\n\n", run=other)
    assert remote.get(other) is None


def test_a_frame_that_is_not_a_chat_event_is_dropped() -> None:
    remote = turn_feed.RemoteTurns()
    _hear(remote, _text(_head(), '{"type": "nonsense"}', end=False))
    live = remote.get(RUN)
    assert live is not None and live.frame_index == 0


def test_an_ended_or_stale_mirror_is_swept_and_the_count_is_bounded() -> None:
    now = [0.0]
    remote = turn_feed.RemoteTurns(clock=lambda: now[0])
    _hear(remote, _text(_head()))
    stale = str(uuid.uuid4())
    _hear(remote, _text(_head(), end=False), run=stale)
    now[0] = turn_feed.STALE_S + 1
    _hear(remote, _text(_head(), end=False), run=str(uuid.uuid4()))
    assert remote.get(RUN) is None
    assert remote.get(stale) is None
    for _ in range(turn_feed.MAX_TURNS + 3):
        _hear(remote, _text(_head(), end=False), run=str(uuid.uuid4()))
    assert len(remote._turns) <= turn_feed.MAX_TURNS


def test_a_run_log_without_a_database_streams_nothing() -> None:
    assert turn_feed.feed_for(object(), CTX, run_id=RUN, session_id=CHAT) is None


def test_an_api_that_joined_midway_still_tells_the_chat_the_turn_ended() -> None:
    # It restarted mid-pass: nothing to mirror, but the open note must still re-read.
    bus = RunBus()
    heard = bus.subscribe("owner-1")
    remote = turn_feed.RemoteTurns(bus)
    end = f": end {json.dumps(_head())}\n\n"
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, 900, "data: {}\n\n" + end))
    assert remote.get(RUN) is None
    assert heard.get_nowait().wire() == {"type": "run_ended", "session_id": CHAT, "run_id": RUN}
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, 900, ': end {"session": "x"}\n\n'))
    assert heard.empty()


def test_a_mirror_that_goes_silent_ends_and_one_kept_alive_does_not() -> None:
    now = [0.0]
    remote = turn_feed.RemoteTurns(clock=lambda: now[0])
    quiet, kept = str(uuid.uuid4()), str(uuid.uuid4())
    _hear(remote, _text(_head(), end=False), run=quiet)
    text = _text(_head(), end=False)
    remote.hear(live_hub.Slice(turn_feed.key(kept), 0, 0, text))
    now[0] = turn_feed.SILENT_S - 1
    remote.hear(live_hub.Slice(turn_feed.key(kept), 0, live_hub.units(text), ": alive\n\n"))
    now[0] = turn_feed.SILENT_S + 5
    remote._sweep(now[0])
    assert remote.get(quiet) is not None and remote.get(quiet).done  # type: ignore[union-attr]
    assert not remote.get(kept).done  # type: ignore[union-attr]


async def test_a_quiet_feed_says_it_is_still_there(monkeypatch: Any) -> None:
    notified = _Notified()
    monkeypatch.setattr(live_hub, "scoped_session", notified)
    monkeypatch.setattr(turn_feed, "ALIVE_S", 0.0)
    async with turn_feed.TurnFeed(object(), CTX, run_id=RUN, session_id=CHAT):  # type: ignore[arg-type]
        await asyncio.sleep(live_hub.LIVE_S * 2)
    assert ": alive\n\n" in "".join(p.text for p in _slices(notified))


async def test_the_sweeper_runs_until_closed(monkeypatch: Any) -> None:
    monkeypatch.setattr(turn_feed, "SWEEP_S", 0.01)
    now = [0.0]
    remote = turn_feed.RemoteTurns(clock=lambda: now[0])
    _hear(remote, _text(_head(), end=False))
    remote.start()
    now[0] = turn_feed.SILENT_S + 1
    await asyncio.sleep(0.05)
    live = remote.get(RUN)
    assert live is not None and live.done
    await remote.close()


def test_after_a_lost_slice_the_turn_s_real_end_is_still_told_once() -> None:
    bus = RunBus()
    heard = bus.subscribe("owner-1")
    remote = turn_feed.RemoteTurns(bus)
    text = _text(_head(), end=False)
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, 0, text))
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, live_hub.units(text) + 50, "data: {}\n\n"))
    # The pass is still running: a gap must not tell the note screen it is over.
    assert [heard.get_nowait().wire()["type"] for _ in range(heard.qsize())] == ["run_started"]
    end = f": end {json.dumps(_head())}\n\n"
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, live_hub.units(text) + 90, end))
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, live_hub.units(text) + 90, end))
    assert [heard.get_nowait().wire()["type"] for _ in range(heard.qsize())] == ["run_ended"]


def test_a_full_mirror_sheds_a_finished_turn_before_a_running_one() -> None:
    remote = turn_feed.RemoteTurns()
    running = str(uuid.uuid4())
    _hear(remote, _text(_head(), end=False), run=running)
    for _ in range(turn_feed.MAX_TURNS - 1):
        _hear(remote, _text(_head()), run=str(uuid.uuid4()))
    _hear(remote, _text(_head(), end=False), run=str(uuid.uuid4()))
    live = remote.get(running)
    assert live is not None and not live.done


def test_a_mirror_kept_alive_is_still_dropped_once_stale() -> None:
    now = [0.0]
    remote = turn_feed.RemoteTurns(clock=lambda: now[0])
    text = _text(_head(), end=False)
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, 0, text))
    now[0] = turn_feed.STALE_S + 1
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, live_hub.units(text), ": alive\n\n"))
    remote._sweep(now[0])
    assert remote.get(RUN) is None


def test_a_frame_that_cannot_be_written_costs_the_frame_not_the_turn() -> None:
    feed = turn_feed.TurnFeed(object(), CTX, run_id=RUN, session_id=CHAT)  # type: ignore[arg-type]
    feed.emit(TextDelta(text="a\ud83db"))
    feed.emit(TextDelta(text="fine"))
    assert feed._sent == live_hub.units(f"data: {TextDelta(text='fine').model_dump_json()}\n\n")


def _broken(remote: turn_feed.RemoteTurns, run: str) -> int:
    """A running turn whose mirror lost a slice; returns where its stream stands."""
    text = _text(_head(), end=False)
    remote.hear(live_hub.Slice(turn_feed.key(run), 0, 0, text))
    at = live_hub.units(text) + 50
    remote.hear(live_hub.Slice(turn_feed.key(run), 0, at, "data: {}\n\n"))
    return at + live_hub.units("data: {}\n\n")


def test_a_full_mirror_drops_a_turn_that_lost_a_slice_without_telling_it_ended() -> None:
    bus = RunBus()
    heard = bus.subscribe("owner-1")
    remote = turn_feed.RemoteTurns(bus)
    at = _broken(remote, RUN)
    for _ in range(turn_feed.MAX_TURNS):
        _hear(remote, _text(_head(), end=False), run=str(uuid.uuid4()))
    assert remote.get(RUN) is None
    told = [heard.get_nowait().wire() for _ in range(heard.qsize())]
    assert [t["run_id"] for t in told if t["type"] == "run_ended"] == []
    # Its real end, when it comes, is told once.
    end = f": end {json.dumps(_head())}\n\n"
    remote.hear(live_hub.Slice(turn_feed.key(RUN), 0, at, end))
    told = [heard.get_nowait().wire() for _ in range(heard.qsize())]
    assert [(t["type"], t["run_id"]) for t in told] == [("run_ended", RUN)]


def test_a_turn_that_lost_a_slice_and_went_silent_is_told_ended_once() -> None:
    now = [0.0]
    bus = RunBus()
    heard = bus.subscribe("owner-1")
    remote = turn_feed.RemoteTurns(bus, clock=lambda: now[0])
    _broken(remote, RUN)
    # Kept past the finished turn's window: it may still be running.
    now[0] = turn_feed.DONE_KEEP_S + 1
    remote._sweep(now[0])
    assert remote._turns.get(RUN) is not None
    now[0] = turn_feed.SILENT_S + 1
    remote._sweep(now[0])
    now[0] += turn_feed.SILENT_S + 1
    remote._sweep(now[0])
    told = [heard.get_nowait().wire()["type"] for _ in range(heard.qsize())]
    assert told == ["run_started", "run_ended"]
    assert remote._turns.get(RUN) is None


async def test_a_sweep_that_fails_does_not_stop_the_sweeper(monkeypatch: Any) -> None:
    monkeypatch.setattr(turn_feed, "SWEEP_S", 0.01)
    remote = turn_feed.RemoteTurns()
    swept: list[float] = []

    def sweep(now: float) -> None:
        swept.append(now)
        raise RuntimeError("boom")

    monkeypatch.setattr(remote, "_sweep", sweep)
    remote.start()
    await asyncio.sleep(0.06)
    await remote.close()
    assert len(swept) >= 2
