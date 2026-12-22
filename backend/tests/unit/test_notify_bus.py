"""The NotifyBus in-process fan-out (notify/bus.py): fan-out to all subscribers,
overflow drops the oldest, unsubscribe stops delivery, and notify_owner is a safe no-op
without a bus. No DB, no I/O."""

import asyncio

from jbrain.notify import Notification, NotifyBus, notify_owner
from jbrain.notify import bus as bus_module

NOTE = Notification(kind="task_run", title="Task ready", body="done", ref="sess-1")
SID = "8f1c6f2e-6f7a-4d1b-9a5e-2c3b4d5e6f70"


def test_fan_out_to_every_subscriber() -> None:
    bus = NotifyBus()
    a, b = bus.subscribe(), bus.subscribe()
    bus.publish(NOTE)
    assert a.get_nowait() is NOTE
    assert b.get_nowait() is NOTE


def test_unsubscribe_stops_delivery() -> None:
    bus = NotifyBus()
    q = bus.subscribe()
    bus.unsubscribe(q)
    bus.publish(NOTE)
    assert q.empty()
    assert bus.subscriber_count == 0


def test_overflow_drops_the_oldest() -> None:
    bus = NotifyBus(maxsize=2)
    q = bus.subscribe()
    first = Notification(kind="task_run", title="1", body="", ref="")
    second = Notification(kind="task_run", title="2", body="", ref="")
    third = Notification(kind="task_run", title="3", body="", ref="")
    bus.publish(first)
    bus.publish(second)
    bus.publish(third)  # full → the oldest (first) is dropped to make room
    assert [q.get_nowait().title for _ in range(2)] == ["2", "3"]
    assert q.empty()


def test_notify_owner_is_a_safe_noop_without_a_bus() -> None:
    # No bus configured → no error, nothing delivered.
    notify_owner(None, NOTE)


def test_notify_owner_publishes_to_a_bus() -> None:
    bus = NotifyBus()
    q = bus.subscribe()
    notify_owner(bus, NOTE)
    assert q.get_nowait() is NOTE


def test_subscriber_count_tracks_lifecycle() -> None:
    bus = NotifyBus()
    assert bus.subscriber_count == 0
    q1 = bus.subscribe()
    q2 = bus.subscribe()
    assert bus.subscriber_count == 2
    bus.unsubscribe(q1)
    bus.unsubscribe(q2)
    assert bus.subscriber_count == 0


def test_queue_is_asyncio_queue() -> None:
    # The SSE endpoint awaits q.get(); confirm the subscribe() handle is awaitable-shaped.
    bus = NotifyBus()
    q = bus.subscribe()
    assert isinstance(q, asyncio.Queue)


class _Store:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.seen: list[Notification] = []

    async def append(self, note: Notification) -> Notification:
        if self.fail:
            raise RuntimeError("db down")
        self.seen.append(note)
        return Notification(**{**note.__dict__, "seq": len(self.seen), "id": f"n{len(self.seen)}"})


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def _running(bus: NotifyBus) -> asyncio.Task[None]:
    task = asyncio.create_task(bus.run())
    await _settle()
    return task


async def test_a_stored_bus_writes_first_then_fans_out_with_the_seq() -> None:
    store = _Store()
    bus = NotifyBus(store=store)
    task = await _running(bus)
    q = bus.subscribe()
    bus.publish(NOTE)
    assert q.empty()  # nothing goes out before the write
    await _settle()
    task.cancel()
    got = q.get_nowait()
    assert (got.seq, got.id, got.title) == (1, "n1", "Task ready")
    assert store.seen == [NOTE]


async def test_a_failed_write_still_reaches_a_live_phone() -> None:
    bus = NotifyBus(store=_Store(fail=True))
    task = await _running(bus)
    q = bus.subscribe()
    bus.publish(NOTE)
    await _settle()
    task.cancel()
    assert q.get_nowait().title == NOTE.title


async def test_an_unstored_chat_event_goes_out_routed_and_private() -> None:
    bus = NotifyBus(store=_Store(fail=True))
    task = await _running(bus)
    q = bus.subscribe()
    chat = Notification(kind="reply", title="Vet", body="your results", ref=SID)
    bus.publish(chat)
    await _settle()
    task.cancel()
    got = q.get_nowait()
    assert (got.title, got.private, got.channel, got.open) == (
        "Vet",
        True,
        "replies",
        f"chat:{SID}",
    )


async def test_a_hung_write_gives_up_and_goes_out(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    class _Hung:
        async def append(self, note: Notification) -> Notification:
            await asyncio.sleep(60)
            return note

    monkeypatch.setattr(bus_module, "_STORE_TIMEOUT_S", 0.01)
    bus = NotifyBus(store=_Hung())
    task = await _running(bus)
    q = bus.subscribe()
    bus.publish(NOTE)
    got = await asyncio.wait_for(q.get(), timeout=2)
    task.cancel()
    assert got.title == "Task ready" and got.seq == 0


async def test_before_the_writer_starts_and_after_it_stops_events_go_straight_out() -> None:
    bus = NotifyBus(store=_Store())
    q = bus.subscribe()
    bus.publish(NOTE)  # no writer yet
    assert q.get_nowait().title == NOTE.title
    task = await _running(bus)
    task.cancel()
    await _settle()
    bus.publish(NOTE)  # writer stopped
    assert q.get_nowait().title == NOTE.title


async def test_a_backed_up_store_falls_back_to_live_only(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    bus = NotifyBus(store=_Store())
    task = await _running(bus)
    task.cancel()
    await _settle()
    bus._running = True  # as if the writer were alive but stuck  # noqa: SLF001
    monkeypatch.setattr(bus, "_pending", asyncio.Queue(maxsize=1))
    q = bus.subscribe()
    bus.publish(NOTE)  # fills the store queue
    second = Notification(kind="task_run", title="2", body="", ref="")
    bus.publish(second)  # no room: straight out, unstored
    assert q.get_nowait().title == "2"
