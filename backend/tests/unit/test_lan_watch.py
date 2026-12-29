"""The watched devices' check (jbrain.lanwatch.watch), against a fake store and sidecar.

What is pinned: a device answering is online and one missing past its own wait is offline,
closed at when it was last seen; a check the sidecar couldn't run changes nothing; the first
check after adding only learns the state; the unicast-first then sweep order; and the push
says when the box noticed, only for a device whose switch is on.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.db.session import SessionContext
from jbrain.lanwatch import watch
from jbrain.lanwatch.devices import Device, Span, online_seconds
from jbrain.lanwatch.mac import normal_mac
from jbrain.lanwatch.sidecar import LanwatchError
from jbrain.notify import channels

CTX = SessionContext(principal_id="owner", principal_kind="owner")
NOW = datetime(2026, 12, 29, 1, 0, 0, tzinfo=UTC)
MAC = "6a:00:00:00:00:01"
TV = "00:11:22:33:44:55"


def _device(mac: str = MAC, **kw: Any) -> Device:
    base = Device(
        id="d-" + mac[-2:],
        name="Jeff's Pixel",
        mac=mac,
        last_ip="192.168.1.54",
        offline_after_s=120,
        notify_offline=True,
        notify_online=True,
        online=True,
        state_since=NOW - timedelta(hours=1),
        last_seen_at=NOW - timedelta(seconds=30),
        created_at=NOW - timedelta(days=1),
    )
    return replace(base, **kw)


class Store:
    def __init__(self, *devices: Device) -> None:
        self.devices = list(devices)
        self.calls: list[tuple[str, str, Any]] = []

    async def list(self, ctx: SessionContext) -> list[Device]:
        return self.devices

    async def seen(self, ctx: SessionContext, d: Device, *, ip: str, at: datetime) -> None:
        self.calls.append(("seen", d.mac, ip))

    async def gone(self, ctx: SessionContext, d: Device, *, at: datetime) -> None:
        self.calls.append(("gone", d.mac, at))

    async def first_absent(self, ctx: SessionContext, d: Device, *, at: datetime) -> None:
        self.calls.append(("first_absent", d.mac, at))


class Car:
    def __init__(self, *answers: dict[str, str] | Exception) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[list[str], list[str], bool]] = []
        self.how: list[tuple[float | None, bool]] = []

    async def presence(
        self,
        macs: list[str],
        hints: list[str] | None = None,
        *,
        sweep: bool = True,
        settle: float | None = None,
        wait: bool = True,
    ) -> dict[str, Any]:
        self.asked.append((macs, hints or [], sweep))
        self.how.append((settle, wait))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return {
            "ok": True,
            "devices": [{"mac": m, "present": m in a, "ip": a.get(m)} for m in macs],
        }


async def _check(store: Store, car: Car) -> list[watch.Change] | None:
    return await watch.check_once(store, car, CTX, now=NOW)  # pyright: ignore[reportArgumentType]


async def test_an_answer_keeps_it_online_without_news() -> None:
    store, car = Store(_device()), Car({MAC: "192.168.1.54"})
    assert await _check(store, car) == []
    assert store.calls == [("seen", MAC, "192.168.1.54")]
    assert car.asked == [([MAC], ["192.168.1.54"], False)]


async def test_coming_back_is_news_and_a_new_address_is_found_by_sweeping() -> None:
    store = Store(_device(online=False))
    car = Car({}, {MAC: "192.168.1.77"})
    changes = await _check(store, car) or []
    assert [(c.transition, c.noticed_at) for c in changes] == [("online", NOW)]
    assert store.calls == [("seen", MAC, "192.168.1.77")]
    assert [a[2] for a in car.asked] == [False, True]


async def test_missing_within_its_wait_is_still_online() -> None:
    store = Store(_device(last_seen_at=NOW - timedelta(seconds=90)))
    assert await _check(store, Car({}, {})) == []
    assert store.calls == []


async def test_missing_past_its_wait_goes_offline_from_when_last_seen() -> None:
    seen = NOW - timedelta(seconds=150)
    store = Store(_device(last_seen_at=seen))
    changes = await _check(store, Car({}, {})) or []
    assert [(c.transition, c.last_seen_at) for c in changes] == [("offline", seen)]
    assert store.calls == [("gone", MAC, NOW)]


async def test_the_first_check_only_learns() -> None:
    store = Store(_device(online=None, last_ip=None, last_seen_at=None), _device(TV, online=None))
    car = Car({}, {TV: "192.168.1.30"})
    assert await _check(store, car) == []
    assert ("first_absent", MAC, NOW) in store.calls and ("seen", TV, "192.168.1.30") in store.calls
    # A device with no address yet goes straight to the sweep.
    assert car.asked[0] == ([TV], ["192.168.1.54"], False)


@pytest.mark.parametrize("fail_at", [0, 1])
async def test_a_check_that_could_not_run_changes_nothing(fail_at: int) -> None:
    gone = NOW - timedelta(hours=1)
    store = Store(_device(last_seen_at=gone))
    answers: list[dict[str, str] | Exception] = [{}, {}]
    answers[fail_at] = LanwatchError("down")
    assert await _check(store, Car(*answers)) is None
    assert store.calls == []


async def test_nothing_watched_asks_nothing() -> None:
    car = Car()
    assert await _check(Store(), car) == []
    assert car.asked == []


def test_the_push_says_when_the_box_noticed() -> None:
    d = _device()
    left = watch.note_for(
        watch.Change(d, "offline", NOW, NOW - timedelta(minutes=2)), "America/New_York"
    )
    assert left.title == "Jeff's Pixel left the Wi-Fi"
    assert left.body == "Last seen at 7:58:00 PM. The box noticed at 8:00:00 PM."
    back = watch.note_for(watch.Change(d, "online", NOW, NOW), "Nowhere/Bogus")
    assert back.title == "Jeff's Pixel is on the Wi-Fi"
    assert back.body == "The box noticed at 1:00:00 AM."
    assert left.collapse == "" and channels.routed(left).channel == "reminders"
    unknown = watch.note_for(watch.Change(d, "offline", NOW, None), None)
    assert "Last seen at unknown" in unknown.body


def test_announce_only_for_a_device_with_its_switch_on() -> None:
    sent: list[Any] = []

    class Bus:
        def publish(self, note: Any) -> None:
            sent.append(note)

    quiet = watch.Change(_device(TV, notify_offline=False, name="TV"), "offline", NOW, NOW)
    loud = watch.Change(_device(), "online", NOW, NOW)
    watch.announce(Bus(), [quiet, loud], "UTC")  # pyright: ignore[reportArgumentType]
    assert [n.title for n in sent] == ["Jeff's Pixel is on the Wi-Fi"]


def test_each_way_pushes_only_with_its_own_switch_on() -> None:
    sent: list[Any] = []

    class Bus:
        def publish(self, note: Any) -> None:
            sent.append(note)

    only_leaving = _device(notify_online=False)
    only_back = _device(TV, notify_offline=False, name="TV")
    changes = [
        watch.Change(only_leaving, "online", NOW, NOW),
        watch.Change(only_leaving, "offline", NOW, NOW),
        watch.Change(only_back, "offline", NOW, NOW),
        watch.Change(only_back, "online", NOW, NOW),
    ]
    watch.announce(Bus(), changes, "UTC")  # pyright: ignore[reportArgumentType]
    assert [n.title for n in sent] == ["Jeff's Pixel left the Wi-Fi", "TV is on the Wi-Fi"]


async def test_the_loop_survives_a_blip_and_reports_changes(monkeypatch) -> None:
    seen: list[list[watch.Change]] = []
    rounds = {"n": 0}

    async def fake_check(store: Any, car: Any, ctx: Any, **kw: Any) -> list[watch.Change]:
        rounds["n"] += 1
        if rounds["n"] == 1:
            raise RuntimeError("blip")
        return [watch.Change(_device(notify_online=False), "online", NOW, NOW)]

    class Done(Exception):
        pass

    async def stop(_s: float) -> None:
        if rounds["n"] >= 2:
            raise Done

    async def owner() -> SessionContext:
        return CTX

    async def tz(_c: SessionContext) -> str:
        return "UTC"

    async def changed(_c: SessionContext, ch: list[watch.Change]) -> None:
        seen.append(ch)

    monkeypatch.setattr(watch, "check_once", fake_check)
    monkeypatch.setattr(watch.asyncio, "sleep", stop)
    with pytest.raises(Done):
        await watch.run_loop(
            Store(),  # pyright: ignore[reportArgumentType]
            lambda: Car(),
            owner,
            bus=None,
            timezone=tz,
            on_changes=changed,
        )
    assert len(seen) == 1


async def test_the_loop_rests_while_location_sharing_is_paused(monkeypatch) -> None:
    checked: list[bool] = []
    statuses: list[watch.WatchStatus] = []
    rounds = {"n": 0}

    class Done(Exception):
        pass

    async def fake_check(store: Any, car: Any, ctx: Any, **kw: Any) -> list[watch.Change] | None:
        checked.append(kw["sweep_all"])
        # The first check couldn't look, so the next one sweeps again.
        return None if len(checked) == 1 else []

    async def stop(_s: float) -> None:
        rounds["n"] += 1
        if rounds["n"] >= 4:
            raise Done

    async def owner() -> SessionContext:
        return CTX

    async def tz(_c: SessionContext) -> str:
        return "UTC"

    sharing = iter([False, True, True, True])

    async def allowed(_c: SessionContext, _now: datetime) -> bool:
        return next(sharing)

    ticks = iter([0.0, 0.0, 10.0, 10.0, 40.0, 40.0, 70.0, 70.0])
    monkeypatch.setattr(watch, "check_once", fake_check)
    monkeypatch.setattr(watch.asyncio, "sleep", stop)
    with pytest.raises(Done):
        await watch.run_loop(
            Store(),  # pyright: ignore[reportArgumentType]
            lambda: Car(),
            owner,
            bus=None,
            timezone=tz,
            allowed=allowed,
            on_status=statuses.append,
            clock=lambda: next(ticks),
        )
    # Paused: no check. A first check that couldn't look, so the next sweeps again; then
    # 30 s later it doesn't.
    assert checked == [True, True, False]
    # The screen reads each round: paused, failed (never looked yet), then looked.
    assert [s.state for s in statuses] == ["paused", "failed", "ok", "ok"]
    assert statuses[1].checked_at is None and statuses[2].checked_at is not None


async def test_an_offline_device_is_swept_for_only_now_and_then() -> None:
    away = _device(online=False, last_seen_at=NOW - timedelta(hours=3))
    car = Car({})
    assert await watch.check_once(Store(away), car, CTX, now=NOW, sweep_all=False) == []  # pyright: ignore[reportArgumentType]
    assert [a[2] for a in car.asked] == [False]


async def test_one_device_failing_to_write_keeps_the_others_change() -> None:
    class Flaky(Store):
        async def seen(self, ctx: SessionContext, d: Device, *, ip: str, at: datetime) -> None:
            if d.mac == TV:
                raise RuntimeError("removed mid-check")
            await super().seen(ctx, d, ip=ip, at=at)

    store = Flaky(_device(TV, online=False), _device(online=False))
    car = Car({TV: "192.168.1.30", MAC: "192.168.1.54"})
    changes = await _check(store, car) or []
    assert [c.device.mac for c in changes] == [MAC]


def test_online_seconds() -> None:
    spans = [
        Span(NOW - timedelta(hours=1), NOW, None, None),
        Span(NOW - timedelta(hours=5), NOW - timedelta(hours=4), NOW - timedelta(hours=4), NOW),
        Span(NOW - timedelta(days=3), NOW - timedelta(days=3), NOW - timedelta(days=3), NOW),
    ]
    assert online_seconds(spans, NOW - timedelta(hours=4, minutes=30), NOW) == 5400


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("6A-8A-0A-4F-A0-F0", "6a:8a:0a:4f:a0:f0"),
        ("6a8a0a4fa0f0", "6a:8a:0a:4f:a0:f0"),
        ("6a:8a:0a:4f:a0", None),
        ("zz:8a:0a:4f:a0:f0", None),
        (12, None),
    ],
)
def test_normal_mac_matches_the_sidecars(raw: Any, want: str | None) -> None:
    assert normal_mac(raw) == want


async def test_a_check_meeting_a_discover_is_busy_not_failed(monkeypatch) -> None:
    from jbrain.lanwatch.sidecar import LanwatchError

    busy = LanwatchError("a check is already running", 429)
    with pytest.raises(watch.Busy):
        await watch.check_once(Store(_device()), Car(busy), CTX, now=NOW)  # pyright: ignore[reportArgumentType]
    # Any other refusal still reads as a check that couldn't look.
    down = LanwatchError("The lanwatch sidecar didn't answer", None)
    assert await watch.check_once(Store(_device()), Car(down), CTX, now=NOW) is None  # pyright: ignore[reportArgumentType]

    statuses: list[watch.WatchStatus] = []
    rounds = {"n": 0}

    class Done(Exception):
        pass

    answers = iter(["busy", "boom", "ok"])

    async def fake_check(store: Any, car: Any, ctx: Any, **kw: Any) -> list[watch.Change]:
        what = next(answers)
        if what == "busy":
            raise watch.Busy("a check is already running")
        if what == "boom":
            raise RuntimeError("the database blinked")
        return []

    async def stop(_s: float) -> None:
        rounds["n"] += 1
        if rounds["n"] >= 3:
            raise Done

    async def owner() -> SessionContext:
        return CTX

    async def tz(_c: SessionContext) -> str:
        return "UTC"

    monkeypatch.setattr(watch, "check_once", fake_check)
    monkeypatch.setattr(watch.asyncio, "sleep", stop)
    with pytest.raises(Done):
        await watch.run_loop(
            Store(),  # pyright: ignore[reportArgumentType]
            lambda: Car(),
            owner,
            bus=None,
            timezone=tz,
            on_status=statuses.append,
        )
    # Busy says nothing; a round that blew up says it failed; then it looked.
    assert [s.state for s in statuses] == ["failed", "ok"]


async def test_a_hook_failing_after_the_check_keeps_its_ok(monkeypatch) -> None:
    statuses: list[watch.WatchStatus] = []
    rounds = {"n": 0}

    class Done(Exception):
        pass

    async def fake_check(store: Any, car: Any, ctx: Any, **kw: Any) -> list[watch.Change]:
        return [watch.Change(_device(notify_online=False), "online", NOW, NOW)]

    async def stop(_s: float) -> None:
        rounds["n"] += 1
        if rounds["n"] >= 1:
            raise Done

    async def owner() -> SessionContext:
        return CTX

    async def tz(_c: SessionContext) -> str:
        return "UTC"

    async def changed(_c: SessionContext, _ch: list[watch.Change]) -> None:
        raise RuntimeError("the task runner blinked")

    monkeypatch.setattr(watch, "check_once", fake_check)
    monkeypatch.setattr(watch.asyncio, "sleep", stop)
    with pytest.raises(Done):
        await watch.run_loop(
            Store(),  # pyright: ignore[reportArgumentType]
            lambda: Car(),
            owner,
            bus=None,
            timezone=tz,
            on_changes=changed,
            on_status=statuses.append,
        )
    # The check looked, so the round stays ok; the hook's error is only logged.
    assert [s.state for s in statuses] == ["ok"]


async def test_sharing_allows_fails_closed_without_a_source() -> None:
    class Source:
        def __init__(self, on: bool) -> None:
            self.on = on

        async def sharing(self, ctx: Any, now: Any) -> Any:
            return SimpleNamespace(allows=lambda _at: self.on)

    assert await watch.sharing_allows(Source(True), CTX, NOW) is True
    assert await watch.sharing_allows(Source(False), CTX, NOW) is False
    assert await watch.sharing_allows(None, CTX, NOW) is False


# The fast lane: offline devices asked about every ~2 s, at their last address only.


class Applied(Store):
    """A store whose writes land, so a second look sees what the first applied."""

    async def seen(self, ctx: SessionContext, d: Device, *, ip: str, at: datetime) -> None:
        await super().seen(ctx, d, ip=ip, at=at)
        self.devices = [
            replace(x, online=True, last_seen_at=at, last_ip=ip) if x.id == d.id else x
            for x in self.devices
        ]


async def test_the_fast_look_asks_only_at_the_offline_devices_last_address() -> None:
    store = Applied(_device(online=False), _device(TV), _device("aa:00:00:00:00:09", online=False))
    car = Car({MAC: "192.168.1.54"})
    changes = await watch.fast_once(store, car, CTX, now=NOW) or []  # pyright: ignore[reportArgumentType]
    assert [(c.device.mac, c.transition) for c in changes] == [(MAC, "online")]
    assert car.asked == [([MAC, "aa:00:00:00:00:09"], ["192.168.1.54", "192.168.1.54"], False)]
    assert car.how == [(watch.FAST_SETTLE_S, False)]
    # One still away is left for the 30 s round to judge: nothing written for it.
    assert store.calls == [("seen", MAC, "192.168.1.54")]


async def test_the_fast_look_asks_nothing_with_none_offline_or_sharing_off() -> None:
    car = Car()
    assert await watch.fast_once(Store(_device()), car, CTX) == []  # pyright: ignore[reportArgumentType]

    async def paused(_c: SessionContext, _now: datetime) -> bool:
        return False

    away = Store(_device(online=False))
    assert await watch.fast_once(away, car, CTX, allowed=paused) == []  # pyright: ignore[reportArgumentType]
    assert car.asked == [] and away.calls == []


async def test_a_fast_look_meeting_a_check_is_busy_and_a_failure_is_none() -> None:
    away = Store(_device(online=False))
    with pytest.raises(watch.Busy):
        await watch.fast_once(away, Car(LanwatchError("running", 429)), CTX)  # pyright: ignore[reportArgumentType]
    assert await watch.fast_once(away, Car(LanwatchError("down")), CTX) is None  # pyright: ignore[reportArgumentType]
    assert away.calls == []


async def test_the_fast_lane_and_the_round_apply_a_return_once() -> None:
    store = Applied(_device(online=False))
    first = await watch.fast_once(store, Car({MAC: "192.168.1.54"}), CTX, now=NOW)  # pyright: ignore[reportArgumentType]
    assert [c.transition for c in first or []] == ["online"]
    # The round after it reads the device online: an answer is no news.
    assert await _check(store, Car({MAC: "192.168.1.54"})) == []
    # And the fast lane has no offline device left to ask about.
    car = Car()
    assert await watch.fast_once(store, car, CTX) == []  # pyright: ignore[reportArgumentType]
    assert car.asked == []


class Done(Exception):
    pass


def _stop_after(n: int):
    ticks = {"n": 0}

    async def stop(_s: float) -> None:
        ticks["n"] += 1
        if ticks["n"] >= n:
            raise Done

    return stop


async def _owner() -> SessionContext:
    return CTX


async def _tz(_c: SessionContext) -> str:
    return "UTC"


async def test_the_fast_lane_pushes_and_wakes_the_tasks(monkeypatch) -> None:
    sent: list[Any] = []
    woke: list[list[watch.Change]] = []

    class Bus:
        def publish(self, n: Any) -> None:
            sent.append(n)

    async def changed(_c: SessionContext, ch: list[watch.Change]) -> None:
        woke.append(ch)

    monkeypatch.setattr(watch.asyncio, "sleep", _stop_after(1))
    monkeypatch.setattr(watch, "notify_owner", lambda _b, n: sent.append(n))
    store = Applied(_device(online=False))
    with pytest.raises(Done):
        await watch.run_fast_loop(
            store,  # pyright: ignore[reportArgumentType]
            lambda: Car({MAC: "192.168.1.54"}),
            _owner,
            bus=Bus(),  # pyright: ignore[reportArgumentType]
            timezone=_tz,
            lock=asyncio.Lock(),
            on_changes=changed,
        )
    assert [n.title for n in sent] == ["Jeff's Pixel is on the Wi-Fi"]
    assert [c.transition for c in woke[0]] == ["online"]


async def test_the_fast_lane_skips_a_tick_while_the_round_holds_the_lock(monkeypatch) -> None:
    car = Car({MAC: "192.168.1.54"})
    lock = asyncio.Lock()
    await lock.acquire()
    monkeypatch.setattr(watch.asyncio, "sleep", _stop_after(1))
    with pytest.raises(Done):
        await watch.run_fast_loop(
            Applied(_device(online=False)),  # pyright: ignore[reportArgumentType]
            lambda: car,
            _owner,
            bus=None,
            timezone=_tz,
            lock=lock,
        )
    assert car.asked == []


async def test_the_fast_lane_never_reports_and_survives_a_busy_sidecar(monkeypatch) -> None:
    car = Car(LanwatchError("running", 429), {MAC: "192.168.1.54"})
    store = Applied(_device(online=False))
    monkeypatch.setattr(watch.asyncio, "sleep", _stop_after(2))
    with pytest.raises(Done):
        await watch.run_fast_loop(
            store,  # pyright: ignore[reportArgumentType]
            lambda: car,
            _owner,
            bus=None,
            timezone=_tz,
            lock=asyncio.Lock(),
        )
    # The busy tick is skipped; the next one finds it back.
    assert store.calls == [("seen", MAC, "192.168.1.54")]


async def test_a_round_skipped_busy_keeps_an_ok_watch_fresh(monkeypatch) -> None:
    statuses: list[watch.WatchStatus] = []
    answers = iter(["ok", "busy"])

    async def fake_check(store: Any, car: Any, ctx: Any, **kw: Any) -> list[watch.Change]:
        if next(answers) == "busy":
            raise watch.Busy("a discover is running")
        return []

    monkeypatch.setattr(watch, "check_once", fake_check)
    monkeypatch.setattr(watch.asyncio, "sleep", _stop_after(2))
    with pytest.raises(Done):
        await watch.run_loop(
            Store(),  # pyright: ignore[reportArgumentType]
            lambda: Car(),
            _owner,
            bus=None,
            timezone=_tz,
            on_status=statuses.append,
        )
    assert [s.state for s in statuses] == ["ok", "ok"]
    assert statuses[1].at >= statuses[0].at


async def test_the_round_lets_the_fast_lane_in_between_unicast_and_sweep() -> None:
    held: list[bool] = []
    lock = asyncio.Lock()

    class Watching(Car):
        async def presence(self, macs: list[str], *a: Any, **kw: Any) -> dict[str, Any]:
            held.append(lock.locked())
            return await super().presence(macs, *a, **kw)

    class Between(Applied):
        """The fast lane finds the device back while the round has let go of the lock."""

        reads = 0

        async def list(self, ctx: SessionContext) -> list[Device]:
            self.reads += 1
            if self.reads == 2:
                await self.seen(ctx, self.devices[0], ip="192.168.1.77", at=NOW)
            return self.devices

    store = Between(_device(online=False))
    car = Watching({}, {MAC: "192.168.1.77"})
    changes = await watch.check_once(store, car, CTX, now=NOW, lock=lock)  # pyright: ignore[reportArgumentType]
    assert held == [True, True]
    # The sweep found it too, but it already reads online: no second push.
    assert changes == []
    assert not lock.locked()


async def test_the_fast_lane_keeps_its_pace(monkeypatch) -> None:
    waits: list[float] = []
    ticks = iter([0.0, 1.5, 2.0, 2.2])

    async def sleep(s: float) -> None:
        waits.append(s)
        if len(waits) >= 2:
            raise Done

    monkeypatch.setattr(watch.asyncio, "sleep", sleep)
    with pytest.raises(Done):
        await watch.run_fast_loop(
            Store(_device()),  # pyright: ignore[reportArgumentType]
            lambda: Car(),
            _owner,
            bus=None,
            timezone=_tz,
            lock=asyncio.Lock(),
            clock=lambda: next(ticks),
        )
    assert waits == [pytest.approx(0.5), pytest.approx(1.8)]


# The listener (L5): the sidecar hears a device's DHCP or ARP as it rejoins.


class Ear:
    def __init__(self, *answers: dict[str, Any] | Exception) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[list[str], int, float]] = []

    async def seen(self, macs: list[str], since: int, wait_s: float) -> dict[str, Any]:
        self.asked.append((macs, since, wait_s))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def _heard(
    mac: str = MAC,
    ip: str | None = "192.168.1.54",
    ago: float = 0.4,
    cursor: int = 1,
    frame_ago: float | None = 0.1,
):
    return {
        "ok": True,
        "cursor": cursor,
        "sightings": [{"mac": mac, "ip": ip, "ago_s": ago}],
        "listener": {"frames_seen": 40, "last_frame_ago_s": frame_ago},
    }


async def test_a_sighting_of_an_offline_device_is_applied_once() -> None:
    store = Applied(_device(online=False), _device(TV))
    ear = Ear(_heard(ip="192.168.1.77"))
    out = await watch.seen_once(store, ear, CTX, cursor=0, lock=asyncio.Lock(), now=NOW)  # pyright: ignore[reportArgumentType]
    assert out is not None
    assert [(c.device.mac, c.transition) for c in out.changes] == [(MAC, "online")]
    assert (out.cursor, out.heard, out.away) == (1, 1, frozenset({MAC}))
    # Only the offline device is asked about; its new address is kept.
    assert ear.asked == [([MAC], 0, watch.SEEN_WAIT_S)]
    assert store.calls == [("seen", MAC, "192.168.1.77")]
    # The round and the fast lane then read it online: no second push from either.
    assert await _check(store, Car({MAC: "192.168.1.77", TV: "192.168.1.54"})) == []
    assert await watch.fast_once(store, Car(), CTX) == []  # pyright: ignore[reportArgumentType]
    # And a second sighting of it is no news either: it isn't offline to ask about.
    again = await watch.seen_once(store, Ear(_heard()), CTX, cursor=1, lock=asyncio.Lock())  # pyright: ignore[reportArgumentType]
    assert again is None


async def test_a_sighting_waits_for_the_round_and_reads_the_devices_again() -> None:
    store = Applied(_device(online=False))
    lock = asyncio.Lock()
    await lock.acquire()
    task = asyncio.create_task(
        watch.seen_once(store, Ear(_heard()), CTX, cursor=0, lock=lock, now=NOW)  # pyright: ignore[reportArgumentType]
    )
    await asyncio.sleep(0.01)
    assert not task.done()
    # The round applies the return while the sighting waits for the lock.
    await store.seen(CTX, store.devices[0], ip="192.168.1.54", at=NOW)
    lock.release()
    out = await task
    assert out is not None and out[0] == []


async def test_an_old_sighting_or_a_stranger_changes_nothing() -> None:
    store = Applied(_device(online=False))
    ear = Ear(_heard(ago=watch.SEEN_FRESH_S + 1), _heard(mac=TV))
    for _ in range(2):
        out = await watch.seen_once(store, ear, CTX, cursor=0, lock=asyncio.Lock())  # pyright: ignore[reportArgumentType]
        assert out is not None and out[0] == []
    assert store.calls == []


async def test_a_sighting_rests_while_location_sharing_is_off() -> None:
    async def paused(_c: SessionContext, _now: datetime) -> bool:
        return False

    ear = Ear(_heard())
    store = Applied(_device(online=False))
    out = await watch.seen_once(
        store,  # pyright: ignore[reportArgumentType]
        ear,
        CTX,
        cursor=0,
        lock=asyncio.Lock(),
        allowed=paused,
    )
    assert out is None
    assert ear.asked == [] and store.calls == []
    # Switched off during the poll: what it heard is not applied.
    flips = iter([True, False])

    async def flipping(_c: SessionContext, _now: datetime) -> bool:
        return next(flips)

    out = await watch.seen_once(
        store,  # pyright: ignore[reportArgumentType]
        ear,
        CTX,
        cursor=0,
        lock=asyncio.Lock(),
        allowed=flipping,
    )
    assert out is None
    assert store.calls == []


async def test_nothing_offline_asks_the_listener_nothing() -> None:
    ear = Ear()
    assert await watch.seen_once(Store(_device()), ear, CTX, cursor=0, lock=asyncio.Lock()) is None  # pyright: ignore[reportArgumentType]
    assert ear.asked == []


async def test_the_listener_loop_pushes_and_sets_the_fast_lanes_pace(monkeypatch) -> None:
    sent: list[Any] = []
    waits: list[float] = []
    monkeypatch.setattr(watch, "notify_owner", lambda _b, n: sent.append(n))

    async def sleep(s: float) -> None:
        waits.append(s)
        raise Done

    monkeypatch.setattr(watch.asyncio, "sleep", sleep)
    hearing = watch.Hearing()
    assert hearing.fast_interval() == watch.FAST_INTERVAL_S
    store = Applied(_device(online=False))
    # The second poll finds nothing offline any more, so the loop rests.
    ear = Ear(_heard())
    with pytest.raises(Done):
        await watch.run_seen_loop(
            store,  # pyright: ignore[reportArgumentType]
            lambda: ear,
            _owner,
            bus=None,
            timezone=_tz,
            lock=asyncio.Lock(),
            hearing=hearing,
        )
    assert [n.title for n in sent] == ["Jeff's Pixel is on the Wi-Fi"]
    assert waits == [watch.SEEN_IDLE_S]
    assert hearing.fast_interval() == watch.FAST_BACKUP_INTERVAL_S


async def test_a_deaf_listener_is_asked_again_a_minute_later(monkeypatch) -> None:
    waits: list[float] = []

    async def sleep(s: float) -> None:
        waits.append(s)
        raise Done

    monkeypatch.setattr(watch.asyncio, "sleep", sleep)
    hearing = watch.Hearing()
    with pytest.raises(Done):
        await watch.run_seen_loop(
            Applied(_device(online=False)),  # pyright: ignore[reportArgumentType]
            lambda: Ear(LanwatchError("no CAP_NET_RAW", 503)),
            _owner,
            bus=None,
            timezone=_tz,
            lock=asyncio.Lock(),
            hearing=hearing,
        )
    assert waits == [watch.SEEN_DEAF_S]
    assert hearing.fast_interval() == watch.FAST_INTERVAL_S


def test_the_fast_lane_backs_off_only_after_a_sighting_in_the_last_day() -> None:
    t = {"v": 0.0}
    hearing = watch.Hearing(lambda: t["v"])
    assert hearing.fast_interval() == watch.FAST_INTERVAL_S
    hearing.heard()
    t["v"] = watch.HEARD_TRUST_S - 1
    hearing.listener({"frames_seen": 9, "last_frame_ago_s": 1.0})
    assert hearing.fast_interval() == watch.FAST_BACKUP_INTERVAL_S
    t["v"] = watch.HEARD_TRUST_S + 1
    assert hearing.fast_interval() == watch.FAST_INTERVAL_S


def test_a_listener_hearing_no_frames_is_not_trusted() -> None:
    t = {"v": 0.0}
    hearing = watch.Hearing(lambda: t["v"])
    hearing.heard()
    assert hearing.fast_interval() == watch.FAST_BACKUP_INTERVAL_S
    # Ten minutes of no frame at all on the LAN: back to 2 s, though it heard one today.
    t["v"] = watch.LISTENER_QUIET_S + 1
    assert hearing.fast_interval() == watch.FAST_INTERVAL_S
    hearing.listener({"frames_seen": 9, "last_frame_ago_s": 2.0})
    assert hearing.fast_interval() == watch.FAST_BACKUP_INTERVAL_S
    hearing.listener({"frames_seen": 9, "last_frame_ago_s": watch.LISTENER_QUIET_S})
    assert hearing.fast_interval() == watch.FAST_INTERVAL_S
    for bad in (None, {}, {"last_frame_ago_s": None}, {"last_frame_ago_s": True}):
        hearing.listener({"frames_seen": 9, "last_frame_ago_s": 2.0})
        hearing.listener(bad)
        assert hearing.fast_interval() == watch.FAST_INTERVAL_S, bad
    hearing.listener({"frames_seen": 9, "last_frame_ago_s": 2.0})
    hearing.deaf()
    assert hearing.fast_interval() == watch.FAST_INTERVAL_S


async def test_a_device_newly_offline_asks_from_the_start() -> None:
    store = Applied(_device(online=False), _device(TV, online=False))
    ear = Ear(
        {"ok": True, "cursor": 7, "sightings": []}, {"ok": True, "cursor": 7, "sightings": []}
    )
    out = await watch.seen_once(
        store,  # pyright: ignore[reportArgumentType]
        ear,
        CTX,
        cursor=7,
        lock=asyncio.Lock(),
        away_before=frozenset({MAC}),
    )
    assert out is not None and out.away == frozenset({MAC, TV})
    # The same devices still away: the cursor holds.
    await watch.seen_once(
        store,  # pyright: ignore[reportArgumentType]
        ear,
        CTX,
        cursor=7,
        lock=asyncio.Lock(),
        away_before=out.away,
    )
    assert [since for _m, since, _w in ear.asked] == [0, 7]


async def test_a_sighting_from_before_the_device_went_offline_is_no_news() -> None:
    store = Applied(_device(online=False, state_since=NOW - timedelta(seconds=5)))
    ear = Ear(_heard(ago=10), _heard(ago=2))
    out = await watch.seen_once(store, ear, CTX, cursor=0, lock=asyncio.Lock(), now=NOW)  # pyright: ignore[reportArgumentType]
    assert out is not None and out.changes == []
    out = await watch.seen_once(store, ear, CTX, cursor=0, lock=asyncio.Lock(), now=NOW)  # pyright: ignore[reportArgumentType]
    assert out is not None and [c.transition for c in out.changes] == ["online"]


async def test_the_fast_lane_follows_its_pace(monkeypatch) -> None:
    waits: list[float] = []

    async def sleep(s: float) -> None:
        waits.append(s)
        raise Done

    monkeypatch.setattr(watch.asyncio, "sleep", sleep)
    with pytest.raises(Done):
        await watch.run_fast_loop(
            Store(_device()),  # pyright: ignore[reportArgumentType]
            lambda: Car(),
            _owner,
            bus=None,
            timezone=_tz,
            lock=asyncio.Lock(),
            clock=lambda: 0.0,
            pace=lambda: 15.0,
        )
    assert waits == [15.0]
