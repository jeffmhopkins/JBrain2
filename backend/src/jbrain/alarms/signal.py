"""Tells the owner's phone that its alarms changed, the moment they do.

Every write goes through `SqlAlarmRepo`, but the repo is built in several places (the API,
jerv's tools) with no bus to hand, so writes call `changed()` and main wires the one
watcher that turns that into a signal on the notification stream. One slot, not a list: a
second app in the process (the tests), or one whose shutdown never reached its unwatch,
replaces the last rather than piling up beside it. The phone answers a
signal with `GET /alarms/sync`; a phone that was away syncs on reconnect, which is why the
signal is never stored or shown.
"""

import contextlib
from collections.abc import Callable

from jbrain.notify.bus import Notification, NotifyBus, notify_owner

KIND = "alarms_changed"

_watcher: Callable[[], None] | None = None


def watch(callback: Callable[[], None]) -> Callable[[], None]:
    """Call `callback` after each alarm write, in place of any earlier one; returns the
    unwatch, which clears it only while it is still this callback."""
    global _watcher
    _watcher = callback

    def unwatch() -> None:
        global _watcher
        if _watcher is callback:
            _watcher = None

    return unwatch


def changed() -> None:
    callback = _watcher
    if callback is None:
        return
    # A watcher's failure must never fail the write that already committed.
    with contextlib.suppress(Exception):
        callback()


def to_bus(bus: NotifyBus) -> Callable[[], None]:
    return lambda: notify_owner(bus, Notification(kind=KIND, title="", body="", signal=True))
