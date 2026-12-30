"""The Brain chat's home Wi-Fi reads (agent/lantools.py, LAN_DEVICES_PLAN.md L7).

Handler-level with a faked store: the location gate refuses every principal that may not read
location BEFORE any read, the paused and failing watch hide the present and keep the past,
times go out in the owner's zone, a device is picked by name, and only the Brain chat (the
curator) is offered the two."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from jbrain.agent import agents, lantools
from jbrain.agent import tools as tool_dir
from jbrain.agent.lantools import build_lan_handlers, pick_device
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.toolfile import load_tool
from jbrain.agent.toolregistry import RegisteredTool, ToolRegistry
from jbrain.db.session import SessionContext
from jbrain.lanwatch.devices import Device, Span
from jbrain.locations.appsource import Sharing

NAMES = ("wifi_devices", "wifi_device_history")
NOW = datetime.now(UTC)
TZ = "America/New_York"

CHAT = ToolContext(
    session=SessionContext(
        principal_kind="owner",
        principal_id="p1",
        owner_scoped=True,
        domain_scopes=("general", "location"),
    ),
    scopes=("general", "location"),
    timezone=TZ,
)
GENERAL_CHAT = ToolContext(
    session=SessionContext(
        principal_kind="owner", principal_id="p1", owner_scoped=True, domain_scopes=("general",)
    ),
    scopes=("general",),
)
DEVICE_KEY = ToolContext(
    session=SessionContext(principal_kind="device_key", domain_scopes=("location",)),
    scopes=("location",),
)
GUEST = ToolContext(session=SessionContext(principal_kind="capability_token"), scopes=())


@pytest.fixture(autouse=True)
def _pinned_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    # NOW is read at import; a run that starts minutes later must still measure from it.
    monkeypatch.setattr(lantools, "_now", lambda: NOW)


def _device(name: str, **kw: object) -> Device:
    base: dict[str, object] = {
        "id": f"id-{name}",
        "name": name,
        "mac": "6a:00:00:00:00:01",
        "last_ip": "192.168.1.54",
        "offline_after_s": 120,
        "notify_offline": True,
        "notify_online": False,
        "online": True,
        "state_since": NOW - timedelta(hours=2),
        "last_seen_at": NOW - timedelta(seconds=10),
        "created_at": NOW - timedelta(days=30),
    }
    base.update(kw)
    return Device(**base)  # type: ignore[arg-type]


class FakeStore:
    def __init__(self, devices: list[Device], spans: dict[str, list[Span]] | None = None):
        self.devices = devices
        self._spans = spans or {}
        self.reads: list[SessionContext] = []

    async def list(self, ctx: SessionContext) -> list[Device]:
        self.reads.append(ctx)
        return self.devices

    async def spans(
        self,
        ctx: SessionContext,
        device_id: str,
        *,
        since: datetime,
        until: datetime | None = None,
        limit: int = 500,
    ) -> list[Span]:
        self.reads.append(ctx)
        rows = [
            s
            for s in self._spans.get(device_id, [])
            if (s.offline_at is None or s.offline_at >= since)
            and (until is None or s.online_at < until)
        ]
        return sorted(rows, key=lambda s: s.online_at, reverse=True)[:limit]


@dataclass
class Report:
    state: str
    at: datetime
    checked_at: datetime | None


class FakeSharing:
    def __init__(self, state: str) -> None:
        self.state = state

    async def sharing(self, ctx: SessionContext, now: datetime) -> Sharing:
        return Sharing(state=self.state, until=None, changed_at=None)  # type: ignore[arg-type]


def _closed(on: timedelta, off: timedelta, wait: int = 120) -> Span:
    return Span(
        online_at=NOW - on,
        last_seen_at=NOW - off,
        offline_at=NOW - off,
        closed_at=NOW - off + timedelta(seconds=wait),
    )


def _open(on: timedelta) -> Span:
    return Span(online_at=NOW - on, last_seen_at=NOW, offline_at=None, closed_at=None)


Handler = Callable[[dict[str, Any], ToolContext], Awaitable[ToolOutput]]


def _typed(handlers: dict[str, Any]) -> dict[str, Handler]:
    """The gate returns a `str` by its type; every answer here is a ToolOutput."""

    def one(h: Any) -> Handler:
        async def run(arguments: dict[str, Any], ctx: ToolContext) -> ToolOutput:
            out = await h(arguments, ctx)
            assert isinstance(out, ToolOutput)
            return out

        return run

    return {name: one(h) for name, h in handlers.items()}


def _handlers(
    store: FakeStore, report: Report | None = None, sharing: str = "on"
) -> dict[str, Handler]:
    ok = report or Report("ok", NOW - timedelta(seconds=5), NOW - timedelta(seconds=5))
    return _typed(build_lan_handlers(store, lambda: ok, FakeSharing(sharing)))


@pytest.mark.parametrize("ctx", [GENERAL_CHAT, DEVICE_KEY, GUEST])
@pytest.mark.parametrize("name", NAMES)
async def test_a_principal_without_location_is_refused_before_any_read(
    ctx: ToolContext, name: str
) -> None:
    store = FakeStore([_device("Pixel")])
    out = await _handlers(store)[name]({"device": "Pixel"}, ctx)
    assert isinstance(out, ToolOutput) and out.failed
    assert "Location isn't available in this chat" in out and "say so plainly" in out
    assert store.reads == []


async def test_a_location_chat_reads_as_the_full_owner() -> None:
    store = FakeStore([_device("Pixel")])
    await _handlers(store)["wifi_devices"]({}, CHAT)
    assert store.reads and all(not c.owner_scoped for c in store.reads)
    assert all(c.principal_kind == "owner" for c in store.reads)


async def test_the_devices_now_with_shares_and_the_watch() -> None:
    pixel = _device("Jeff's Pixel")
    tv = _device(
        "TV",
        online=False,
        state_since=NOW - timedelta(hours=4),
        last_seen_at=NOW - timedelta(hours=4),
        created_at=NOW - timedelta(days=2),
    )
    new = _device("Printer", online=None, state_since=None, last_seen_at=None)
    spans = {
        pixel.id: [_open(timedelta(hours=2)), _closed(timedelta(hours=14), timedelta(hours=8))],
        tv.id: [_closed(timedelta(hours=27), timedelta(hours=4))],
    }
    out = await _handlers(FakeStore([pixel, tv, new], spans))["wifi_devices"]({}, CHAT)
    assert out.result_brief == "1 of 3 online"
    assert "The watch is ok" in out
    # 2 h + 6 h of the last 24 h.
    assert "Jeff's Pixel: online since" in out and "online 33% of the last 24 h" in out
    assert "offline since" in out and "(since watching began)" in out
    assert "TV: offline" in out and "online 83% of the last 24 h" in out
    assert "Printer: not seen yet" in out
    assert "pushes on leaving" in out and "counts as offline after 2m unheard" in out
    # The owner's zone, not UTC.
    local = (NOW - timedelta(hours=2)).astimezone(ZoneInfo(TZ))
    assert local.strftime("%Y-%m-%d %H:%M") in out
    # No hardware address in the answer.
    assert "6a:00" not in out


async def test_a_device_that_missed_its_check() -> None:
    d = _device("Pixel", last_seen_at=NOW - timedelta(seconds=100))
    out = await _handlers(FakeStore([d]))["wifi_devices"]({}, CHAT)
    assert "missed its last check" in out and "counts as offline at" in out


async def test_paused_sharing_hides_the_present_and_stops_the_shares() -> None:
    d = _device("Pixel", created_at=NOW - timedelta(days=30))
    checked = NOW - timedelta(hours=12)
    spans = {d.id: [_open(timedelta(hours=18))]}
    report = Report("ok", NOW - timedelta(seconds=5), NOW - timedelta(seconds=5))
    out = await _typed(
        build_lan_handlers(FakeStore([d], spans), lambda: report, FakeSharing("off"))
    )["wifi_devices"]({}, CHAT)
    assert out.result_brief == "watch paused"
    assert "location sharing is off" in out and "Pixel: not checked now" in out
    assert "online since" not in out
    # The watch's own report says paused too, and the share stops at its last good check.
    paused = Report("paused", NOW, checked)
    out = await _handlers(FakeStore([d], spans), paused)["wifi_devices"]({}, CHAT)
    assert "not checked now" in out and "online 50% of the last 24 h" in out


async def test_a_chat_turns_switch_note_is_enough() -> None:
    out = await _handlers(FakeStore([_device("Pixel")]))["wifi_devices"](
        {}, replace(CHAT, location_note="The owner has turned location sharing off")
    )
    assert out.result_brief == "watch paused"


async def test_a_failing_or_stale_watch_says_so() -> None:
    d = _device("Pixel")
    failed = Report("failed", NOW, NOW - timedelta(minutes=10))
    out = await _handlers(FakeStore([d]), failed)["wifi_devices"]({}, CHAT)
    assert out.result_brief == "watch failed" and "Pixel: unknown now" in out
    assert "restart lanwatch from Ops" in out
    stale = Report("ok", NOW - timedelta(minutes=5), NOW - timedelta(minutes=5))
    out = await _handlers(FakeStore([d]), stale)["wifi_devices"]({}, CHAT)
    assert out.result_brief == "watch failed"


async def test_no_report_yet_and_none_watched() -> None:
    out = await _typed(build_lan_handlers(FakeStore([_device("Pixel")])))["wifi_devices"]({}, CHAT)
    assert "no report from the watch" in out and "Pixel: not known now, last seen" in out
    assert "online since" not in out and out.result_brief == "watch unknown"
    out = await _handlers(FakeStore([]))["wifi_devices"]({}, CHAT)
    assert out.result_brief == "none watched" and "Home network screen" in out
    out = await _handlers(FakeStore([]))["wifi_device_history"]({"device": "x"}, CHAT)
    assert out.result_brief == "none watched"


async def test_a_devices_comings_and_goings_over_a_window() -> None:
    d = _device("Jeff's Pixel")
    spans = {
        d.id: [
            _open(timedelta(hours=1)),
            _closed(timedelta(hours=6), timedelta(hours=3)),
            _closed(timedelta(days=3), timedelta(days=2)),
        ]
    }
    store = FakeStore([d, _device("TV")], spans)
    out = await _handlers(store)["wifi_device_history"]({"device": "pixel", "hours": 24}, CHAT)
    assert out.result_brief == "2 stretches"
    assert out.startswith("Jeff's Pixel, ")
    assert "Comings and goings (2 back, 1 left)" in out
    assert "left (last seen then; the box noticed" in out
    assert "still online" in out and "Online 17% of the time watched" in out
    # A week back reaches the older stretch.
    out = await _handlers(store)["wifi_device_history"]({"device": "pixel", "hours": 168}, CHAT)
    assert out.result_brief == "3 stretches"


async def test_the_window_is_held_to_31_days() -> None:
    d = _device("Pixel", created_at=NOW - timedelta(days=90))
    spans = {d.id: [_closed(timedelta(days=60), timedelta(days=59))]}
    out = await _handlers(FakeStore([d], spans))["wifi_device_history"](
        {"device": "Pixel", "hours": 5000}, CHAT
    )
    assert out.result_brief == "0 stretches" and "No comings or goings" in out


async def test_the_first_check_is_not_a_return() -> None:
    d = _device("Pixel", created_at=NOW - timedelta(hours=2))
    spans = {d.id: [_open(timedelta(hours=2) - timedelta(seconds=20))]}
    out = await _handlers(FakeStore([d], spans))["wifi_device_history"]({}, CHAT)
    assert "No comings or goings" in out and "Watched since" in out


async def test_history_while_paused_stops_at_the_last_check() -> None:
    d = _device("Pixel")
    spans = {d.id: [_open(timedelta(hours=6))]}
    paused = Report("paused", NOW, NOW - timedelta(hours=2))
    out = await _handlers(FakeStore([d], spans), paused)["wifi_device_history"]({}, CHAT)
    assert "online when the box last looked" in out and "still online" not in out
    assert "The watch is paused" in out


async def test_which_device() -> None:
    store = FakeStore([_device("Jeff's Pixel"), _device("Amy's Pixel"), _device("TV")])
    h = _handlers(store)["wifi_device_history"]
    out = await h({"device": "pixel"}, CHAT)
    assert out.failed and out.startswith("Which device?") and "Amy's Pixel" in out
    out = await h({"device": "toaster"}, CHAT)
    assert out.failed and out.startswith("No watched device is named like that.")
    out = await h({}, CHAT)
    assert out.failed and out.startswith("Which device?")
    out = await h({"device": "tv"}, CHAT)
    assert not out.failed and out.startswith("TV, ")


def test_picking_by_name() -> None:
    devices = [_device("Jeff’s Pixel"), _device("Living room TV"), _device("Amy's iPhone")]
    names = lambda want: [d.name for d in pick_device(devices, want)[0]]  # noqa: E731
    assert names("jeff's pixel") == ["Jeff’s Pixel"]
    assert names("pixel jeff") == ["Jeff’s Pixel"]
    assert names("the living room tv") == ["Living room TV"]
    assert names("room") == ["Living room TV"]
    assert names("liv") == []
    assert names("kitchen speaker") == []
    assert names("living room") == ["Living room TV"]
    # A near spelling is only offered, never picked.
    assert names("Amys iphone") == []
    assert pick_device(devices, "Amys iphone")[1] == ["Amy's iPhone"]
    assert names("amy iphone") == ["Amy's iPhone"]
    assert names("") == []


async def _noop(*_: object) -> None:
    return None


REVIEW_DEVICES = ["Pi", "Jeff's Pixel", "iPod", "Al's Laptop"]


@pytest.mark.parametrize(
    ("want", "suggested"),
    [("Pixel 8", "Jeff's Pixel"), ("ipad", "iPod"), ("Jeff's phone", "Jeff's Pixel")],
)
async def test_a_vague_name_never_picks_a_device(want: str, suggested: str) -> None:
    devices = [_device(n) for n in REVIEW_DEVICES]
    picked, near = pick_device(devices, want)
    assert picked == [] and suggested in near
    out = await _handlers(FakeStore(devices))["wifi_device_history"]({"device": want}, CHAT)
    assert out.failed and out.startswith(f"No watched device named {want}. Did you mean")
    assert suggested in out and "Al's Laptop" in out


async def test_a_past_window_ends_at_its_end() -> None:
    d = _device("Pixel", created_at=NOW - timedelta(days=30))
    today = NOW.astimezone(ZoneInfo(TZ)).date()
    # An open stretch that began three days back, and one that began today.
    spans = {
        d.id: [
            Span(NOW - timedelta(hours=1), NOW, None, None),
            _closed(timedelta(days=3, hours=1), timedelta(hours=2)),
        ]
    }
    day = (today - timedelta(days=2)).isoformat()
    out = await _handlers(FakeStore([d], spans))["wifi_device_history"](
        {"device": "Pixel", "to": day}, CHAT
    )
    assert out.result_brief == "1 stretch"
    assert "Online 100% of the time watched" in out
    assert f"{day} 00:00 to {(today - timedelta(days=1)).isoformat()} 00:00" in out
    still = {d.id: [_open(timedelta(days=3))]}
    out = await _handlers(FakeStore([d], still))["wifi_device_history"](
        {"device": "Pixel", "to": day}, CHAT
    )
    assert "still online at the end of the window" in out and "still online (" not in out


async def test_a_window_in_the_future_starts_no_later_than_now() -> None:
    d = _device("Pixel")
    tomorrow = (NOW.astimezone(ZoneInfo(TZ)).date() + timedelta(days=1)).isoformat()
    out = await _handlers(FakeStore([d], {d.id: [_open(timedelta(hours=1))]}))[
        "wifi_device_history"
    ]({"device": "Pixel", "from": tomorrow, "to": tomorrow}, CHAT)
    assert out.result_brief == "0 stretches"
    assert out.startswith(f"Pixel, {NOW.astimezone(ZoneInfo(TZ)).strftime('%Y-%m-%d %H:%M')}")


async def test_no_report_ends_open_stretches_where_last_seen() -> None:
    d = _device("Pixel", last_seen_at=NOW - timedelta(hours=6))
    spans = {d.id: [Span(NOW - timedelta(hours=12), NOW - timedelta(hours=6), None, None)]}
    h = _typed(build_lan_handlers(FakeStore([d], spans), None, FakeSharing("off")))
    out = await h["wifi_device_history"]({"device": "Pixel"}, CHAT)
    assert "online when last seen" in out and "not known since" in out
    assert "left (" not in out and "Online 25% of the time watched" in out
    out = await h["wifi_devices"]({}, CHAT)
    assert "online 25% of the last 24 h" in out


async def test_the_earlier_events_line_comes_first() -> None:
    d = _device("Pixel")
    many = [_closed(timedelta(minutes=10 * k + 5), timedelta(minutes=10 * k)) for k in range(1, 70)]
    out = await _handlers(FakeStore([d], {d.id: many}))["wifi_device_history"]({}, CHAT)
    lines = out.splitlines()
    head = next(i for i, line in enumerate(lines) if line.startswith("Comings and goings"))
    assert lines[head + 1].endswith("earlier ones not listed.)")


def _registry() -> ToolRegistry:
    folder = Path(str(tool_dir.__file__)).parent
    return ToolRegistry(
        [RegisteredTool(toolfile=load_tool(folder / f"{n}.tool"), handler=_noop) for n in NAMES]
    )


def test_only_the_brain_chat_is_offered_them() -> None:
    registry = _registry()
    curator = agents.AGENTS["curator"]
    assert curator.tools is None
    held = registry.allowed_names(("general", "location"), curator.tools, curator.extra_tools)
    assert held == set(NAMES)
    # A Brain chat without the location domain doesn't see them.
    assert registry.allowed_names(("general",), curator.tools, curator.extra_tools) == set()
    # Every closed-list persona (Jerv, its helpers, the guest intake, the sandboxed ones)
    # is offered neither, whatever its scopes.
    for name, profile in agents.AGENTS.items():
        if profile.tools is None:
            continue
        got = registry.allowed_names(("general", "location"), profile.tools, profile.extra_tools)
        assert got == set(), name


def test_a_share_with_a_minute_down_never_reads_100() -> None:
    # Four minutes off in a day rounds to 100%; the screens say 99%, and so do the tools.
    assert lantools._pct((1 - 240 / 86400, 240.0)) == "99%"
    # Under a minute down is no downtime the screens show: it rounds as it is.
    assert lantools._pct((1 - 30 / 86400, 30.0)) == "100%"
    assert lantools._pct((1.0, 0.0)) == "100%"
    assert lantools._pct((0.43, 9000.0)) == "43%"
    assert lantools._pct(None) == "no share yet"


def test_the_seconds_before_the_first_check_are_not_downtime() -> None:
    added = NOW - timedelta(hours=4)
    first = Span(added + timedelta(seconds=40), NOW, None, None)
    share = lantools._share([first], added, NOW - timedelta(days=1), NOW)
    assert share is not None and share[1] == 0
    assert lantools._pct(share) == "100%"
    # A first stretch long after adding it (the box was down) is time away.
    late = Span(added + timedelta(hours=1), NOW, None, None)
    share = lantools._share([late], added, NOW - timedelta(days=1), NOW)
    assert share is not None and lantools._pct(share) == "75%"
