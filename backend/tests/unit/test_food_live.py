"""The meal estimate's live stream, without a database (FOOD_TRACKER_PLAN.md F8b): slices that
fit a NOTIFY, a publisher that batches and never breaks the estimate, a trace that publishes
exactly what it keeps, and a hub that hands each sheet only its own meal."""

import asyncio
from typing import Any

import pytest

from jbrain import live_hub as live
from jbrain.food import analyze as an
from tests.unit.test_food_estimate import CTX


def test_a_slice_too_big_for_one_notify_splits_in_order() -> None:
    big = live.Slice("m", 2, 100, 'é\n"' * 3000)
    parts = live.split(big)
    assert len(parts) > 1
    assert all(len(p.payload().encode()) <= live.MAX_PAYLOAD_BYTES for p in parts)
    assert "".join(p.text for p in parts) == big.text
    offsets = [p.offset for p in parts]
    assert offsets[0] == 100
    assert all(b == a + len(p.text) for a, b, p in zip(offsets, offsets[1:], parts, strict=False))
    assert [live.parse(p.payload()) for p in parts] == parts


def test_a_malformed_payload_is_dropped() -> None:
    assert live.parse("not json") is None
    assert live.parse('{"m": "x"}') is None
    for bad in (
        '{"m":"x","r":1,"o":-1,"t":"a"}',
        '{"m":"x","r":"1","o":0,"t":"a"}',
        '{"m":"x","r":true,"o":0,"t":"a"}',
        '{"m":"x","r":1,"o":1e400,"t":"a"}',
        '{"m":"x","r":1,"o":0,"t":5}',
        '{"m":"x","r":1,"o":' + "9" * 5000 + ',"t":"a"}',
    ):
        assert live.parse(bad) is None, bad
    assert live.parse('{"m":"x","r":1,"o":0,"t":"a"}') == live.Slice("x", 1, 0, "a")


class _Notified:
    def __init__(self, fail: bool = False) -> None:
        self.payloads: list[str] = []
        self.fail = fail

    def __call__(self, *_a: Any, **_k: Any) -> "_Notified":
        return self

    async def __aenter__(self) -> "_Notified":
        if self.fail:
            raise ConnectionError("db down")
        return self

    async def __aexit__(self, *_a: Any) -> bool:
        return False

    async def execute(self, _sql: Any, params: dict[str, Any]) -> None:
        assert params["channel"] == live.CHANNEL
        self.payloads.append(params["payload"])


def _publisher(monkeypatch: Any, notified: _Notified, now: list[float]) -> live.LivePublisher:
    monkeypatch.setattr(live, "scoped_session", notified)
    return live.LivePublisher(object(), CTX, "meal-1", 3, clock=lambda: now[0])  # type: ignore[arg-type]


async def test_the_publisher_batches_within_its_cadence_and_keeps_offsets(
    monkeypatch: Any,
) -> None:
    notified, now = _Notified(), [10.0]
    pub = _publisher(monkeypatch, notified, now)
    pub.push(0, "Two ")
    await pub.flush()
    pub.push(4, "eggs")
    await pub.flush()
    now[0] += live.LIVE_S / 2
    pub.push(8, ", toast")
    await pub.flush()
    now[0] += live.LIVE_S
    await pub.flush()
    await pub.flush(force=True)
    got = [live.parse(p) for p in notified.payloads]
    assert got == [
        live.Slice("meal-1", 3, 0, "Two "),
        live.Slice("meal-1", 3, 4, "eggs, toast"),
    ]


async def test_a_failed_publish_never_reaches_the_estimate(monkeypatch: Any) -> None:
    notified, now = _Notified(fail=True), [0.0]
    pub = _publisher(monkeypatch, notified, now)
    pub.push(0, "x")
    await pub.flush(force=True)
    pub.push(1, "y")
    await pub.flush(force=True)
    assert notified.payloads == []


class _Sink:
    def __init__(self) -> None:
        self.pushed: list[tuple[int, str]] = []
        self.flushes = 0

    def push(self, offset: int, piece: str) -> None:
        self.pushed.append((offset, piece))

    async def flush(self, *, force: bool = False) -> None:
        self.flushes += 1


async def _always(_text: str) -> bool:
    return True


async def test_the_trace_publishes_exactly_what_it_keeps() -> None:
    sink = _Sink()
    trace = an.Trace(_always, live=sink)
    trace.think("Looks like eggs.")
    trace.step("Looked up eggs")
    trace.think("x\x00" * (an.MAX_TRACE + 10))
    await trace.flush()
    rebuilt = ""
    for offset, piece in sink.pushed:
        assert offset == len(rebuilt)
        rebuilt += piece
    assert rebuilt == trace.text and len(rebuilt) == an.MAX_TRACE
    # The live view is flushed on every flush, not only when the stored account is written.
    await trace.flush()
    assert sink.flushes == 2


def test_the_hub_hands_each_sheet_only_its_own_meal() -> None:
    hub = live.LiveHub(engine=None, maxsize=2)  # type: ignore[arg-type]
    mine: asyncio.Queue[live.Slice] = asyncio.Queue(maxsize=2)
    other: asyncio.Queue[live.Slice] = asyncio.Queue(maxsize=2)
    hub._subscribers[mine] = "meal-1"
    hub._subscribers[other] = "meal-2"
    for i in range(3):
        hub.deliver(live.Slice("meal-1", 1, i, str(i)).payload())
    hub.deliver("garbage")
    assert other.empty()
    # A slow sheet loses its oldest slices, never the newest.
    assert [mine.get_nowait().text for _ in range(mine.qsize())] == ["1", "2"]
    hub.unsubscribe(mine)
    assert hub.subscriber_count == 1


def test_the_hub_remembers_a_meal_s_current_run_for_a_late_sheet() -> None:
    hub = live.LiveHub(engine=None)  # type: ignore[arg-type]
    hub.deliver(live.Slice("m", 1, 0, "old run").payload())
    hub.deliver(live.Slice("m", 2, 0, "Two ").payload())
    hub.deliver(live.Slice("m", 2, 4, "eggs").payload())
    # A straggler from the run a retext replaced changes nothing.
    hub.deliver(live.Slice("m", 1, 7, " late").payload())
    assert [p.text for p in hub.recent("m", 2)] == ["Two ", "eggs"]
    assert hub.recent("m", 1) == [] and hub.recent("other", 2) == []


def test_the_hub_s_memory_is_bounded() -> None:
    hub = live.LiveHub(engine=None)  # type: ignore[arg-type]
    chunk = "x" * 1000
    for i in range(live.RECENT_CHARS // 1000 + 10):
        hub.deliver(live.Slice("m", 1, i * 1000, chunk).payload())
    kept = hub.recent("m", 1)
    assert sum(len(p.text) for p in kept) <= live.RECENT_CHARS
    assert kept[-1].offset == (live.RECENT_CHARS // 1000 + 9) * 1000
    for i in range(live.RECENT_KEYS + 3):
        hub.deliver(live.Slice(f"meal-{i}", 1, 0, "a").payload())
    assert hub.recent("m", 1) == []
    assert hub.recent(f"meal-{live.RECENT_KEYS + 2}", 1)


def test_offsets_are_counted_the_way_the_sheet_counts() -> None:
    """The sheet is JavaScript, whose strings are UTF-16: "🍕" is one character here and two
    there. Every offset on the wire is in its units, so an emoji cannot shift a merge."""
    assert live.units("🍕 pizza") == 8 and len("🍕 pizza") == 7
    parts = live.split(live.Slice("m", 1, 0, "🍕" * 3000 + " pizza"))
    assert len(parts) > 1
    for a, b in zip(parts, parts[1:], strict=False):
        assert b.offset == a.offset + live.units(a.text)
        # Python strings hold no lone surrogate, and each slice round-trips through UTF-16.
        assert a.text.encode("utf-16-le").decode("utf-16-le") == a.text


async def test_the_publisher_advances_in_utf16_units(monkeypatch: Any) -> None:
    notified, now = _Notified(), [0.0]
    pub = _publisher(monkeypatch, notified, now)
    pub.push(0, "🍕 pizza")
    await pub.flush(force=True)
    pub.push(8, ", more")
    await pub.flush(force=True)
    assert [live.parse(p).offset for p in notified.payloads] == [0, 8]  # type: ignore[union-attr]


async def test_the_trace_hands_the_live_view_utf16_offsets() -> None:
    sink = _Sink()
    trace = an.Trace(_always, live=sink)
    trace.think("🍕 pizza")
    trace.think(", two slices")
    assert sink.pushed == [(0, "🍕 pizza"), (8, ", two slices")]
    assert trace.text == "🍕 pizza, two slices"


def test_a_lone_surrogate_counts_as_its_one_unit() -> None:
    """A model's pair cut in two is still one JavaScript unit, not an encode error."""
    assert live.units("a\ud83c") == 2


class _Driver:
    def __init__(self, unlisten_hangs: bool) -> None:
        self.unlisten_hangs = unlisten_hangs
        self.on_close: Any = None
        self.unlistened = False

    async def add_listener(self, _channel: str, _cb: Any) -> None:
        return None

    def add_termination_listener(self, cb: Any) -> None:
        self.on_close = cb

    def remove_termination_listener(self, _cb: Any) -> None:
        return None

    async def remove_listener(self, _channel: str, _cb: Any) -> None:
        self.unlistened = True
        if self.unlisten_hangs:
            await asyncio.Event().wait()


class _Conn:
    def __init__(self, driver: _Driver) -> None:
        self.driver = driver
        self.invalidated = False

    async def __aenter__(self) -> "_Conn":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def get_raw_connection(self) -> Any:
        return type("Raw", (), {"driver_connection": self.driver})()

    async def invalidate(self) -> None:
        self.invalidated = True


class _Engine:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn

    def connect(self) -> _Conn:
        return self.conn


async def test_a_lost_listen_socket_is_never_unlistened_over() -> None:
    """UNLISTEN on a dead socket could hang forever and hold the relisten up."""
    driver = _Driver(unlisten_hangs=True)
    conn = _Conn(driver)
    hub = live.LiveHub(_Engine(conn))  # type: ignore[arg-type]
    hub._persistent = True
    held = asyncio.create_task(hub._hold())
    await hub.ready(1)
    driver.on_close(None)
    with pytest.raises(ConnectionError):
        await asyncio.wait_for(held, 2)
    assert not driver.unlistened and conn.invalidated


async def test_a_hung_unlisten_on_a_live_socket_gives_up(monkeypatch: Any) -> None:
    monkeypatch.setattr(live, "RELISTEN_S", 0.05)
    driver = _Driver(unlisten_hangs=True)
    conn = _Conn(driver)
    hub = live.LiveHub(_Engine(conn))  # type: ignore[arg-type]
    hub._subscribers[asyncio.Queue()] = "m"
    held = asyncio.create_task(hub._hold())
    await hub.ready(1)
    hub._subscribers.clear()
    await asyncio.wait_for(held, 2)
    assert driver.unlistened and not conn.invalidated
