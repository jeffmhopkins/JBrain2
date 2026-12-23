import asyncio

from jbrain.alarms import signal
from jbrain.api.notifications import wire
from jbrain.notify.bus import Notification, NotifyBus


class _Store:
    def __init__(self) -> None:
        self.appended: list[Notification] = []

    async def append(self, note: Notification) -> Notification:
        self.appended.append(note)
        return note


async def test_a_change_reaches_the_phone_as_an_unstored_signal() -> None:
    store = _Store()
    bus = NotifyBus(store=store)
    runner = asyncio.create_task(bus.run())
    await asyncio.sleep(0)
    q = bus.subscribe()
    unwatch = signal.watch(signal.to_bus(bus))
    try:
        signal.changed()
        note = await asyncio.wait_for(q.get(), 1)
    finally:
        unwatch()
        runner.cancel()
    assert note.kind == signal.KIND
    assert note.signal and note.seq == 0
    assert wire(note)["signal"] is True
    assert store.appended == []


def test_a_failing_watcher_does_not_stop_the_others() -> None:
    seen: list[str] = []

    def boom() -> None:
        raise RuntimeError("no")

    unwatch_a = signal.watch(boom)
    unwatch_b = signal.watch(lambda: seen.append("b"))
    try:
        signal.changed()
    finally:
        unwatch_a()
        unwatch_b()
    signal.changed()
    assert seen == ["b"]


def test_unwatch_twice_is_harmless() -> None:
    unwatch = signal.watch(lambda: None)
    unwatch()
    unwatch()
