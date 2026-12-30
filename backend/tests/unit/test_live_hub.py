"""The live hub's general parts (REAL_STREAMING_PLAN.md S5): taps, a key's end mark, and what
it remembers of each kind of key. The meal sheet's own cases are test_food_live.py's."""

from typing import Any

from jbrain import live_hub as live
from jbrain.db.session import SessionContext

CTX = SessionContext(principal_id="owner-1", principal_kind="owner")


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


def test_a_tap_hears_every_slice_under_its_prefix_and_a_bad_tap_harms_no_one() -> None:
    hub = live.LiveHub(engine=None)  # type: ignore[arg-type]
    heard: list[str] = []

    def broken(_piece: live.Slice) -> None:
        raise RuntimeError("tap fault")

    hub.tap("turn:", broken)
    hub.tap("turn:", lambda piece: heard.append(piece.text))
    for i in range(700):
        hub.deliver(live.Slice("turn:r1", 0, i, "x").payload())
    hub.deliver(live.Slice("meal-1", 0, 0, "not mine").payload())
    # Every slice, past any subscriber queue's bound: a mirror must never lose a frame.
    assert len(heard) == 700


def test_an_end_mark_round_trips_and_carries_no_text() -> None:
    mark = live.Slice("call:-:c1", 0, 12, "", end=True)
    assert live.parse(mark.payload()) == mark
    assert live.parse(live.Slice("m", 0, 0, "a").payload()) == live.Slice("m", 0, 0, "a")


async def test_the_publisher_ends_after_what_it_buffered_and_only_once_it_wrote(
    monkeypatch: Any,
) -> None:
    notified = _Notified()
    monkeypatch.setattr(live, "scoped_session", notified)
    quiet = live.LivePublisher(object(), CTX, "call:-:quiet", 0)  # type: ignore[arg-type]
    await quiet.end()
    assert notified.payloads == []
    publisher = live.LivePublisher(object(), CTX, "call:-:c1", 0, every=10.0)  # type: ignore[arg-type]
    publisher.push(0, "Hello")
    await publisher.end()
    pieces = [live.parse(p) for p in notified.payloads]
    assert pieces == [
        live.Slice("call:-:c1", 0, 0, "Hello"),
        live.Slice("call:-:c1", 0, 5, "", end=True),
    ]


def test_a_call_keeps_only_a_tail_and_a_turn_keeps_nothing() -> None:
    hub = live.LiveHub(engine=None)  # type: ignore[arg-type]
    for i in range(10):
        hub.deliver(live.Slice("call:t:c1", 0, i * 500, "y" * 500).payload())
        hub.deliver(live.Slice("turn:r1", 0, i * 500, "z" * 500).payload())
    kept = hub.recent_under("call:")
    assert sum(len(p.text) for p in kept) <= live.RECENT_CHARS_UNDER["call:"]
    assert kept[-1].offset == 4500
    assert hub.recent_under("turn:") == []
