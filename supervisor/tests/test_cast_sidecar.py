"""The `deploy/cast` sidecar (the jpanel Cast spike), loaded by path like `endpoint`.

The owner's rule is the thing pinned: a notice is cast only over an idle TV or one that
is off, never over anything someone is watching — paused included — and a TV that cannot
be read is refused like a busy one. Then the server: the card is reachable without a
header (a TV cannot send one) and only under its nonce, while every control route fails
closed.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import struct
import sys
import threading
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _load(name: str, filename: str):
    cast_dir = str(DEPLOY / "cast")
    if cast_dir not in sys.path:
        sys.path.insert(0, cast_dir)
    spec = importlib.util.spec_from_file_location(name, DEPLOY / f"cast/{filename}")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# Bare names: server.py imports `gate` and `frame`, so these must be the same modules.
gate = _load("gate", "gate.py")
frame = _load("frame", "frame.py")
media = _load("media", "media.py")
live = _load("live", "live.py")
server = _load("cast_server", "server.py")
tvs = _load("cast_tvs", "tvs.py")


@pytest.fixture(autouse=True)
def _quick_confirm(monkeypatch: pytest.MonkeyPatch) -> None:
    # A cast's wait to see it stay up is real seconds; tests that pin it set their own.
    monkeypatch.setattr(tvs, "CONFIRM_STEADY_S", 0.0)
    monkeypatch.setattr(tvs, "CONFIRM_S", 0.05)
    monkeypatch.setattr(tvs, "CONFIRM_POLL_S", 0.0)


R = gate.Reading
ON = {"connected": True, "has_status": True}


@pytest.mark.parametrize(
    ("reading", "state"),
    [
        (R(**ON), "idle"),
        (R(**ON, app_id=gate.BACKDROP_APP_ID, display_name="Backdrop"), "idle"),
        (R(**ON, is_stand_by=True), "standby"),
        # An open app wins over standby: Parents (a Philips) reported is_stand_by
        # while it played Netflix opened with the remote.
        (R(**ON, is_stand_by=True, app_id="Netflix", display_name="Netflix"), "busy"),
        (
            R(**ON, is_stand_by=True, app_id="CA5E8412", player_state="PLAYING"),
            "busy",
        ),
        (R(**ON, is_stand_by=True, app_id=gate.BACKDROP_APP_ID), "standby"),
        # Standby before the input: every TV that was really off read exactly this
        # (Big TV, Parents, Twins Room), so the other order would never wake one. A lit
        # set on another input is unmeasured.
        (R(**ON, is_stand_by=True, is_active_input=False), "standby"),
        (
            R(**ON, app_id="233637DE", display_name="YouTube", player_state="PLAYING"),
            "busy",
        ),
        (
            R(**ON, app_id="CA5E8412", display_name="Netflix", player_state="PAUSED"),
            "busy",
        ),
        (R(**ON, app_id="CA5E8412", display_name="Netflix"), "busy"),
        (R(**ON, is_active_input=False), "busy"),
        (R(**ON, is_active_input=None), "idle"),
        (R(connected=True), "unknown"),
        (R(has_status=True), "unknown"),
    ],
)
def test_the_gate(reading: Any, state: str) -> None:
    assert gate.verdict(reading)[0] == state


def test_only_idle_and_standby_are_castable() -> None:
    assert [s for s in ("idle", "standby", "busy", "unknown") if gate.castable(s)] == [
        "idle",
        "standby",
    ]


def test_busy_says_what_is_on_in_words() -> None:
    r = R(**ON, app_id="CA5E8412", display_name="Netflix", player_state="PAUSED")
    assert gate.verdict(r) == ("busy", "Netflix · paused")


def test_history_keeps_only_changes_and_reads_since() -> None:
    h = gate.History()
    assert h.record(R(**ON), now=1.0)
    assert not h.record(R(**ON), now=2.0)
    h.note("test_cast", now=3.0, seconds=15)
    assert h.record(R(**ON, is_stand_by=True), now=4.0)
    entries = h.since(0)
    assert [e.get("state") or e.get("event") for e in entries] == [
        "idle",
        "test_cast",
        "standby",
    ]
    assert [e["at"] for e in h.since(2.5)] == [3.0, 4.0]


def test_the_card_is_a_valid_1080p_png() -> None:
    png = frame.png()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == (1920, 1080)
    # The IDAT inflates to exactly one filter byte plus RGB per row: a malformed chunk
    # would fail here rather than as a blank TV.
    idat_len = struct.unpack(">I", png[33:37])[0]
    raw = zlib.decompress(png[41 : 41 + idat_len])
    assert len(raw) == 1080 * (1 + 1920 * 3)


class FakeFleet:
    def __init__(self, refuse: bool = False) -> None:
        self.refuse = refuse
        self.tests: list[tuple[str, str, int]] = []
        self.casts: list[tuple[str, str, int, str]] = []
        self.mimes: list[str] = []
        self.replaces: list[bool | str] = []
        self.clip_loops: list[bool] = []
        self.videos: list[tuple[str, int, bool]] = []
        self.lives: list[tuple[str, str, int, str]] = []
        self.volumes: list[tuple[str, float | None]] = []
        self.controls: list[tuple[str, str, float | None]] = []
        self.loops: list[bool] = []

    def snapshot(self) -> list[dict[str, Any]]:
        return [{"id": TV, "state": "idle"}]

    def ignored(self) -> list[dict[str, Any]]:
        return [{"name": "Kitchen speaker", "cast_type": "audio"}]

    def history(self, key: str, since: float = 0.0) -> list[dict[str, Any]]:
        if key != TV:
            raise KeyError(key)
        return [{"at": since + 1}]

    def host_of(self, key: str) -> str:
        if key != TV:
            raise KeyError(key)
        return "192.168.1.50"

    def test(self, key: str, url: str, seconds: int) -> dict[str, Any]:
        if self.refuse:
            raise gate.Refused("busy", "Netflix · playing")
        self.tests.append((key, url, seconds))
        return {"id": key, "seconds": seconds}

    def cast(
        self,
        key: str,
        url: str,
        seconds: int,
        title: str,
        mime: str = "image/png",
        long: bool = False,
        replace: bool | str = False,
        loop: bool = False,
    ) -> dict[str, Any]:
        self.replaces.append(replace)
        self.clip_loops.append(loop)
        if key != TV:
            raise KeyError(key)
        if self.refuse:
            raise gate.Refused("busy", "Netflix · playing")
        self.casts.append((key, url, seconds, title))
        self.mimes.append(mime)
        return {"id": key, "seconds": seconds, "cast_id": "c1"}

    def live(
        self, key: str, url: str, seconds: int, title: str, replace: bool | str = False
    ) -> dict[str, Any]:
        if key != TV:
            raise KeyError(key)
        if self.refuse:
            raise gate.Refused("busy", "Netflix · playing")
        self.lives.append((key, url, seconds, title))
        return {"id": key, "seconds": seconds, "cast_id": "c1"}

    def youtube(
        self,
        key: str,
        video_id: str,
        seconds: int,
        replace: bool = False,
        loop: bool = False,
    ) -> dict[str, Any]:
        if key != TV:
            raise KeyError(key)
        if self.refuse:
            raise gate.Refused("busy", "Netflix · playing")
        if video_id == "explodes_xx":
            raise RuntimeError("screen id never came")
        self.videos.append((video_id, seconds, replace))
        self.loops.append(loop)
        return {"id": key, "seconds": seconds, "cast_id": "c1"}

    def stop(self, key: str, cast_id: str) -> bool:
        if key != TV:
            raise KeyError(key)
        return cast_id == "c1"

    def control(
        self, key: str, cast_id: str, op: str, seconds: float | None = None
    ) -> dict[str, Any]:
        if key != TV:
            raise KeyError(key)
        self.controls.append((cast_id, op, seconds))
        return {"id": key, "done": True, "player": {}}

    def volume(self, key: str, cast_id: str, level: float | None) -> dict[str, Any]:
        if key != TV:
            raise KeyError(key)
        self.volumes.append((cast_id, level))
        return {"id": key, "set": level is not None, "volume": level or 0.4}


TV = "0f4e6b0a-6c1e-4b0a-9a5e-3f1a2b3c4d5e"
AUTH = "Bearer tok"


def _route(
    method: str,
    target: str,
    *,
    auth: str = AUTH,
    body: bytes = b"",
    fleet=None,
    frames=None,
    streams=None,
) -> tuple[int, str, bytes]:
    return server.route(
        method,
        target,
        auth,
        body,
        fleet or FakeFleet(),
        frames or server.Frames(),
        token=lambda: b"tok",
        address_for=lambda host: "192.168.1.10",
        port=19190,
        streams=streams,
    )


def test_health_needs_no_token() -> None:
    assert _route("GET", "/healthz", auth="")[0] == 200


@pytest.mark.parametrize("auth", ["", "Bearer nope", "Basic tok", "tok"])
def test_control_routes_fail_closed(auth: str) -> None:
    assert _route("GET", "/tvs", auth=auth)[0] == 401


def test_no_token_minted_yet_refuses_even_an_empty_bearer() -> None:
    code, _, _ = server.route(
        "GET", "/tvs", "Bearer ", b"", FakeFleet(), server.Frames(), token=lambda: None
    )
    assert code == 401


def test_tvs_and_history() -> None:
    code, _, raw = _route("GET", "/tvs")
    assert code == 200 and json.loads(raw)["tvs"][0]["id"] == TV
    code, _, raw = _route("GET", f"/tvs/{TV}/history?since=5")
    assert code == 200 and json.loads(raw)["entries"] == [{"at": 6.0}]
    assert _route("GET", f"/tvs/{TV}/history?since=x")[0] == 400
    assert _route("GET", "/tvs/0f4e6b0a-6c1e-4b0a-9a5e-000000000000/history")[0] == 404


def test_a_test_cast_serves_the_card_under_its_nonce_only() -> None:
    fleet, frames = FakeFleet(), server.Frames()
    code, _, raw = _route(
        "POST", f"/tvs/{TV}/test", body=b'{"seconds": 20}', fleet=fleet, frames=frames
    )
    assert code == 202 and json.loads(raw)["seconds"] == 20
    ((_, url, seconds),) = fleet.tests
    assert seconds == 20
    assert url.startswith("http://192.168.1.10:19190/frame/") and url.endswith(".png")
    code, ctype, card = _route("GET", url.split(":19190", 1)[1], auth="", frames=frames)
    assert (code, ctype) == (200, "image/png") and card[:4] == b"\x89PNG"
    assert (
        _route("GET", "/frame/" + "0" * 32 + ".png", auth="", frames=frames)[0] == 404
    )


def test_seconds_are_clamped_before_the_card_is_offered() -> None:
    """The card's URL is unauthenticated and lives for the test plus a grace; the LAN
    control port is not behind the api's validation, so the bound is enforced here."""
    clock = [1000.0]
    fleet, frames = FakeFleet(), server.Frames(now=lambda: clock[0])
    code, _, _ = _route(
        "POST",
        f"/tvs/{TV}/test",
        body=b'{"seconds": 999999}',
        fleet=fleet,
        frames=frames,
    )
    assert code == 202
    ((_, url, seconds),) = fleet.tests
    assert seconds == gate.MAX_TEST_S
    nonce = url.rsplit("/", 1)[1].removesuffix(".png")
    clock[0] += gate.MAX_TEST_S + server.FRAME_GRACE_S + 1
    assert frames.get(nonce) is None
    _route("POST", f"/tvs/{TV}/test", body=b'{"seconds": 0}', fleet=fleet)
    assert fleet.tests[-1][2] == gate.MIN_TEST_S


def test_a_frame_expires() -> None:
    clock = [100.0]
    frames = server.Frames(now=lambda: clock[0])
    nonce = frames.offer(ttl_s=10)
    assert frames.get(nonce) is not None
    clock[0] = 111.0
    assert frames.get(nonce) is None


def test_a_refusal_is_a_409_with_the_verdict() -> None:
    code, _, raw = _route("POST", f"/tvs/{TV}/test", fleet=FakeFleet(refuse=True))
    assert code == 409
    assert json.loads(raw) == {
        "error": "not idle",
        "state": "busy",
        "why": "Netflix · playing",
    }


def test_bad_bodies_and_routes() -> None:
    assert _route("POST", f"/tvs/{TV}/test", body=b"[1]")[0] == 400
    assert _route("POST", f"/tvs/{TV}/test", body=b"{nope")[0] == 400
    assert _route("GET", f"/tvs/{TV}")[0] == 404
    assert _route("GET", f"/tvs/{TV}/test")[0] == 405


PNG = b"\x89PNG\r\n\x1a\n" + b"notice"
JPEG = b"\xff\xd8\xff\xe0" + b"photo"


def _cast_body(png: bytes = PNG, **extra: Any) -> bytes:
    return json.dumps(
        {"image_b64": base64.b64encode(png).decode(), "title": "Dinner", **extra}
    ).encode()


def test_a_notice_is_served_its_own_frame() -> None:
    fleet, frames = FakeFleet(), server.Frames()
    code, _, raw = _route(
        "POST",
        f"/tvs/{TV}/cast",
        body=_cast_body(seconds=30),
        fleet=fleet,
        frames=frames,
    )
    assert code == 202 and json.loads(raw)["cast_id"] == "c1"
    ((_, url, seconds, title),) = fleet.casts
    assert (seconds, title) == (30, "Dinner")
    _, ctype, served = _route("GET", url.split(":19190", 1)[1], auth="", frames=frames)
    assert (ctype, served) == ("image/png", PNG)


def test_a_notice_is_held_to_its_bounds_and_must_be_a_png() -> None:
    fleet = FakeFleet()
    _route("POST", f"/tvs/{TV}/cast", body=_cast_body(seconds=99999), fleet=fleet)
    assert fleet.casts[-1][2] == gate.MAX_NOTICE_S
    assert _route("POST", f"/tvs/{TV}/cast", body=_cast_body(b"GIF89a"))[0] == 400
    assert _route("POST", f"/tvs/{TV}/cast", body=b'{"title": "x"}')[0] == 400
    assert _route("POST", f"/tvs/{TV}/cast", body=b'{"image_b64": "%%"}')[0] == 400
    code, _, raw = _route(
        "POST", f"/tvs/{TV}/cast", body=_cast_body(), fleet=FakeFleet(refuse=True)
    )
    assert code == 409 and json.loads(raw)["state"] == "busy"


def test_a_photo_frame_is_cast_and_served_as_a_jpeg() -> None:
    """A frame the phone drew over a photo comes as a JPEG: a PNG of a photo can run
    past the body cap, and the Default Media Receiver shows either."""
    fleet, frames = FakeFleet(), server.Frames()
    code, _, _ = _route(
        "POST", f"/tvs/{TV}/cast", body=_cast_body(JPEG), fleet=fleet, frames=frames
    )
    assert code == 202 and fleet.mimes == ["image/jpeg"]
    ((_, url, _, _),) = fleet.casts
    assert url.endswith(".jpg")
    _, ctype, served = _route("GET", url.split(":19190", 1)[1], auth="", frames=frames)
    assert (ctype, served) == ("image/jpeg", JPEG)


def test_the_old_png_b64_key_still_casts() -> None:
    fleet = FakeFleet()
    body = json.dumps({"png_b64": base64.b64encode(PNG).decode()}).encode()
    code, _, _ = _route("POST", f"/tvs/{TV}/cast", body=body, fleet=fleet)
    assert code == 202 and fleet.mimes == ["image/png"]


def test_stop_names_the_cast() -> None:
    code, _, raw = _route("POST", f"/tvs/{TV}/stop", body=b'{"cast_id": "c1"}')
    assert code == 200 and json.loads(raw)["stopped"] is True
    code, _, raw = _route("POST", f"/tvs/{TV}/stop", body=b'{"cast_id": "old"}')
    assert json.loads(raw)["stopped"] is False
    assert _route("POST", f"/tvs/{TV}/stop", body=b"{}")[0] == 400


_SPEAKS = {
    tvs.APP_MEDIA_RECEIVER: tvs.MEDIA_NAMESPACE,
    tvs.APP_YOUTUBE: tvs.YOUTUBE_NAMESPACE,
}


class FakeReceiver:
    """pychromecast's receiver controller, as far as asking for a status goes: a TV
    that answers calls back at once; one whose connection is dead never does."""

    def __init__(self) -> None:
        self.dead_for = 0
        self.asked = 0

    def update_status(self, callback_function: Any) -> None:
        self.asked += 1
        if self.dead_for:
            self.dead_for -= 1
            return
        callback_function(True, {})


class FakeCc:
    def __init__(self) -> None:
        from types import SimpleNamespace as NS

        self.status = NS(
            app_id=None,
            display_name=None,
            status_text=None,
            is_stand_by=False,
            is_active_input=True,
            volume_level=0.2,
            volume_muted=False,
            volume_control_type="attenuation",
        )
        self.played: list[tuple[str, str]] = []
        self.quits = 0
        self.media_controller = NS(
            status=NS(
                player_state=None,
                title=None,
                content_id=None,
                adjusted_current_time=None,
                duration=None,
                supports_pause=False,
                supports_seek=False,
            )
        )
        self.media_controller.play_media = self._play
        self.receiver = FakeReceiver()
        self.socket_client = SimpleNamespace(
            receiver_controller=self.receiver, _force_recon=False, app_namespaces=[]
        )
        #: How many asks for a status an app takes to list its own namespace.
        self.ready_after = 0
        self.volume_fails = False
        self.unmute_fails = False

    def start_app(self, app_id: str, timeout: float) -> None:
        # As pychromecast does without force_launch: an app already up is left be.
        if self.status.app_id != app_id:
            self.status.app_id = app_id
            self.media_controller.status.player_state = None
            self.socket_client.app_namespaces = ["urn:x-cast:com.google.cast.cac"]
            pending = self.ready_after
            ask = self.receiver.update_status

            def later(callback_function: Any) -> None:
                nonlocal pending
                if pending:
                    pending -= 1
                if not pending:
                    self.socket_client.app_namespaces = [_SPEAKS[app_id]]
                ask(callback_function)

            if pending:
                self.receiver.update_status = later
            else:
                self.socket_client.app_namespaces = [_SPEAKS[app_id]]

    def _play(self, url: str, _mime: str, title: str, **kw: Any) -> None:
        self.played.append((url, title))
        self.kw = kw
        self.status.app_id = tvs.APP_MEDIA_RECEIVER
        self.media_controller.status.content_id = url

    def quit_app(self) -> None:
        self.quits += 1
        self.status.app_id = None

    def set_volume(self, volume: float, timeout: float) -> float:
        if self.volume_fails:
            raise tvs.PyChromecastError("set volume timed out")
        self.status.volume_level = volume
        return volume

    def set_volume_muted(self, muted: bool, timeout: float) -> None:
        if self.unmute_fails:
            raise tvs.PyChromecastError("mute volume timed out")
        self.status.volume_muted = muted


def _fleet_with_tv() -> tuple[Any, Any]:
    fleet = tvs.Fleet()
    cc = FakeCc()
    tv = tvs.Tv(cc=cc, connected=True)  # type: ignore[arg-type]
    fleet._tvs[TV] = tv
    return fleet, cc


def test_only_the_cast_on_screen_is_ever_quit(monkeypatch: pytest.MonkeyPatch) -> None:
    """A quit (timed or Take it down) ends its own cast and nothing else: not a newer
    notice that replaced it, and not an app somebody opened since."""
    monkeypatch.setattr(
        tvs.threading,
        "Thread",
        lambda **_k: type("T", (), {"start": lambda self: None})(),
    )
    fleet, cc = _fleet_with_tv()
    first = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    # Our own card reads busy, so a second notice waits rather than stacking.
    with pytest.raises(gate.Refused):
        fleet.cast(TV, "http://x/2.png", 30, "Two")
    # The TV went back to idle on its own; a newer cast is now the one on screen.
    cc.status.app_id = None
    second = fleet.cast(TV, "http://x/2.png", 30, "Two")["cast_id"]
    assert [t for _, t in cc.played] == ["One", "Two"]
    assert fleet.stop(TV, first) is False and cc.quits == 0
    assert fleet.stop(TV, second) is True and cc.quits == 1
    third = fleet.cast(TV, "http://x/3.png", 30, "Three")["cast_id"]
    cc.status.app_id = "Netflix"
    assert fleet.stop(TV, third) is False and cc.quits == 1
    # A kid casts their own photo over ours: the same receiver, but not our frame.
    cc.status.app_id = None
    fourth = fleet.cast(TV, "http://x/4.png", 30, "Four")["cast_id"]
    cc.media_controller.status.content_id = "http://phone/cat.jpg"
    assert fleet.stop(TV, fourth) is False and cc.quits == 1


def test_a_cast_can_replace_just_the_one_it_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tvs.threading,
        "Thread",
        lambda **_k: type("T", (), {"start": lambda self: None})(),
    )
    fleet, cc = _fleet_with_tv()
    first = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    with pytest.raises(gate.Refused):
        fleet.cast(TV, "http://x/2.png", 30, "Two", replace="another cast")
    fleet.cast(TV, "http://x/2.png", 30, "Two", replace=first)
    # The first is gone, so naming it again must not take over what replaced it.
    with pytest.raises(gate.Refused):
        fleet.cast(TV, "http://x/3.png", 30, "Three", replace=first)
    assert [t for _, t in cc.played] == ["One", "Two"]


def test_the_cast_route_passes_a_named_replace_through() -> None:
    image = base64.b64encode(frame.png()).decode()
    fleet = FakeFleet()
    for replace in ("c9" * 16, True, 1, None):
        body = json.dumps({"image_b64": image, "replace": replace}).encode()
        assert _route("POST", f"/tvs/{TV}/cast", body=body, fleet=fleet)[0] == 202
    assert fleet.replaces == ["c9" * 16, True, False, False]


def test_a_cast_stopped_before_it_loaded_is_quit_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tvs.threading,
        "Thread",
        lambda **_k: type("T", (), {"start": lambda self: None})(),
    )
    fleet, cc = _fleet_with_tv()
    cast_id = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    # The receiver is up but has not reported our picture yet.
    cc.media_controller.status.content_id = None
    # Not once somebody else's media has been seen there.
    fleet._tvs[TV].foreign = True
    assert fleet.stop(TV, cast_id) is False and cc.quits == 0
    fleet._tvs[TV].foreign = False
    assert fleet.stop(TV, cast_id) is True and cc.quits == 1


def test_a_quit_that_fails_can_be_asked_for_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tvs.threading,
        "Thread",
        lambda **_k: type("T", (), {"start": lambda self: None})(),
    )
    fleet, cc = _fleet_with_tv()
    cast_id = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    quit_app = cc.quit_app

    def lost() -> None:
        raise TimeoutError

    cc.quit_app = lost
    with pytest.raises(TimeoutError):
        fleet.stop(TV, cast_id)
    cc.quit_app = quit_app
    assert fleet.stop(TV, cast_id) is True and cc.quits == 1


def test_only_an_authorised_notice_may_send_a_frame_sized_body() -> None:
    def tok() -> bytes:
        return b"cast-tok"

    cast = f"/tvs/{TV}/cast"
    assert server.body_cap(cast, "Bearer cast-tok", tok) == server.CAST_MAX_BODY
    assert server.body_cap(cast, "Bearer wrong", tok) == server.MAX_BODY
    assert server.body_cap(cast, "", tok) == server.MAX_BODY
    assert server.body_cap(f"/tvs/{TV}/test", "Bearer cast-tok", tok) == server.MAX_BODY


def test_a_notice_is_refused_over_an_open_app() -> None:
    fleet, cc = _fleet_with_tv()
    cc.status.app_id = "Netflix"
    cc.status.display_name = "Netflix"
    with pytest.raises(gate.Refused):
        fleet.cast(TV, "http://x/1.png", 30, "One")
    assert cc.played == []


def test_the_reading_ignores_media_left_behind_by_a_closed_app() -> None:
    from types import SimpleNamespace as NS

    def tv(app_id: str | None, player_state: str) -> Any:
        status = NS(
            app_id=app_id,
            display_name=None,
            status_text=None,
            is_stand_by=False,
            is_active_input=None,
            volume_level=0.3,
            volume_muted=False,
            volume_control_type="attenuation",
        )
        media = NS(
            player_state=player_state,
            title="old",
            adjusted_current_time=None,
            duration=None,
            supports_pause=True,
            supports_seek=True,
        )
        cc = NS(status=status, media_controller=NS(status=media))
        return NS(cc=cc, connected=True, casting=None, loop=None)

    assert tvs.reading(tv(None, "PLAYING")).player_state is None
    assert gate.verdict(tvs.reading(tv(None, "PLAYING")))[0] == "idle"
    assert tvs.reading(tv("CA5E8412", "PAUSED")).player_state == "PAUSED"


class FakeBrowser:
    def __init__(self, devices: dict[Any, Any]) -> None:
        self.devices = devices


def _info(cast_type: str | None, name: str = "Living room") -> Any:
    from types import SimpleNamespace as NS

    return NS(cast_type=cast_type, friendly_name=name, model_name="m", host="10.0.0.9")


@pytest.mark.parametrize("cast_type", ["group", "audio"])
def test_speakers_and_groups_are_set_aside_never_connected(
    monkeypatch: pytest.MonkeyPatch, cast_type: str
) -> None:
    """A group can read idle while a TV in it is busy, so it is never a target."""
    import uuid

    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("connected to a non-screen")

    monkeypatch.setattr(tvs.pychromecast, "get_chromecast_from_cast_info", never)
    fleet = tvs.Fleet()
    key = uuid.uuid4()
    fleet._browser = FakeBrowser({key: _info(cast_type, "Upstairs")})  # type: ignore[assignment]
    fleet._found(key, "svc")
    assert fleet.snapshot() == []
    assert fleet.ignored() == [
        {"id": str(key), "name": "Upstairs", "model": "m", "cast_type": cast_type}
    ]


def test_an_unknown_model_is_asked_what_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    """Discovery leaves cast_type empty for models it does not know (most Android TVs):
    filtering on that would drop every real TV."""
    import uuid

    asked: list[Any] = []

    def get_cast_type(info: Any, _zconf: Any) -> Any:
        asked.append(info)
        return _info("audio", "Soundbar")

    monkeypatch.setattr(tvs, "get_cast_type", get_cast_type)
    fleet = tvs.Fleet()
    key = uuid.uuid4()
    fleet._browser = FakeBrowser({key: _info(None)})  # type: ignore[assignment]
    fleet._found(key, "svc")
    assert len(asked) == 1
    assert fleet.ignored()[0]["cast_type"] == "audio"


def test_every_sidecar_module_is_copied_into_the_image() -> None:
    dockerfile = (DEPLOY / "Dockerfile.cast").read_text()
    for module in sorted((DEPLOY / "cast").glob("*.py")):
        assert f"COPY deploy/cast/{module.name} " in dockerfile, module.name


def test_the_image_pins_the_version_the_suite_tests() -> None:
    pyproject = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert '"PyChromecast==14.0.10"' in pyproject
    assert '"PyChromecast==14.0.10"' in (DEPLOY / "Dockerfile.cast").read_text()


# ---- a clip with sound or motion (K3) ---------------------------------------------

MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 200


def _play(
    target: str = f"/tvs/{TV}/play?seconds=40&title=Song",
    body: bytes = MP4,
    *,
    auth: str = AUTH,
    fleet: Any = None,
    clips: Any = None,
    length: int | None = None,
) -> tuple[tuple[int, str, bytes], Any, Any]:
    import io

    fleet = fleet or FakeFleet()
    clips = clips or media.Media(Path(__import__("tempfile").mkdtemp()))
    reply = server.play(
        target,
        auth,
        len(body) if length is None else length,
        io.BytesIO(body),
        fleet,
        clips,
        token=lambda: b"tok",
        address_for=lambda host: "192.168.1.10",
        port=19190,
    )
    return reply, fleet, clips


def test_a_clip_is_cast_from_disk_and_served_in_ranges() -> None:
    (code, _, raw), fleet, clips = _play()
    assert code == 202, raw
    ((key, url, seconds, title),) = fleet.casts
    assert key == TV and seconds == 40 and title == "Song"
    assert fleet.mimes == ["video/mp4"]
    assert url.startswith("http://192.168.1.10:19190/media/") and url.endswith(".mp4")
    path = url.removeprefix("http://192.168.1.10:19190")
    code, head, clip, start, length = server.media_reply(path, "", clips)
    assert code == 200 and head["Accept-Ranges"] == "bytes" and length == len(MP4)
    assert clip.read_bytes() == MP4
    code, head, _, start, length = server.media_reply(path, "bytes=4-11", clips)
    assert code == 206 and (start, length) == (4, 8)
    assert head["Content-Range"] == f"bytes 4-11/{len(MP4)}"
    code, head, _, start, length = server.media_reply(path, "bytes=-10", clips)
    assert code == 206 and (start, length) == (len(MP4) - 10, 10)
    assert server.media_reply(path, "bytes=9999-", clips)[0] == 416
    assert server.media_reply("/media/" + "0" * 32 + ".mp4", "", clips)[0] == 404


def test_a_clip_lives_only_as_long_as_its_cast() -> None:
    now = [1000.0]
    clips = media.Media(Path(__import__("tempfile").mkdtemp()), now=lambda: now[0])
    nonce = clips.receive(__import__("io").BytesIO(MP4), len(MP4), ttl_s=30)
    assert clips.path(nonce) is not None
    now[0] += 31
    assert clips.path(nonce) is None
    clips.sweep()
    assert not list(clips._root.iterdir())


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"auth": "Bearer wrong"}, 401),
        ({"length": 0}, 413),
        ({"length": media.MAX_BYTES + 1}, 413),
        ({"body": b"not an mp4 at all"}, 400),
        ({"target": f"/tvs/{TV}/play?seconds=soon"}, 400),
        ({"target": "/tvs/00000000-0000-0000-0000-000000000000/play"}, 404),
        ({"target": f"/tvs/{TV}/playlist"}, 404),
    ],
)
def test_a_bad_clip_is_refused_and_nothing_is_kept(
    kw: dict[str, Any], code: int
) -> None:
    (got, _, _), fleet, clips = _play(**kw)
    assert got == code and fleet.casts == []
    assert not list(clips._root.iterdir())


def test_a_short_upload_keeps_nothing() -> None:
    (code, _, raw), fleet, clips = _play(body=MP4[:50], length=len(MP4))
    assert code == 400 and b"early" in raw and fleet.casts == []
    assert not list(clips._root.iterdir())


def test_a_clip_over_an_open_app_is_refused_and_dropped() -> None:
    (code, _, _), _, clips = _play(fleet=FakeFleet(refuse=True))
    assert code == 409 and not list(clips._root.iterdir())


def test_a_clip_may_run_past_a_notices_five_minutes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())

    def seconds(asked: int, mime: str, long: bool) -> int:
        fleet, _ = _fleet_with_tv()
        return fleet.cast(TV, "http://x/1", asked, "T", mime, long=long)["seconds"]

    assert seconds(1200, "video/mp4", True) == 1200
    assert seconds(1200, "image/png", False) == gate.MAX_NOTICE_S
    assert seconds(99999, "video/mp4", True) == gate.MAX_MEDIA_S


class SimpleThread:
    def start(self) -> None:
        return None


def test_the_clips_folder_is_emptied_at_start_and_holds_a_bounded_total(
    tmp_path: Path,
) -> None:
    import io

    root = tmp_path / "clips"
    root.mkdir()
    (root / "left-by-a-crash.mp4").write_bytes(b"old")
    clips = media.Media(root, max_total=len(MP4) * 2)
    assert not list(root.iterdir())
    clips.receive(io.BytesIO(MP4), len(MP4), ttl_s=60)
    clips.receive(io.BytesIO(MP4), len(MP4), ttl_s=60)
    with pytest.raises(media.Full):
        clips.receive(io.BytesIO(MP4), len(MP4), ttl_s=60)
    (code, _, _), fleet, _ = _play(clips=clips)
    assert code == 507 and fleet.casts == []


def test_an_update_replaces_only_the_boxs_own_cast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Our own card reads busy, so a plain cast never stacks on it; `replace` may take
    its place, and still never goes over anything else."""
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    fleet, cc = _fleet_with_tv()
    first = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    with pytest.raises(gate.Refused):
        fleet.cast(TV, "http://x/2.png", 30, "Two")
    out = fleet.cast(TV, "http://x/2.png", 30, "Two", replace=True)
    assert out["replaced"] == first and out["state_before"] == "ours"
    assert cc.played[-1] == ("http://x/2.png", "Two")
    assert fleet.stop(TV, first) is False  # the old cast is no longer ours to quit
    # Somebody's own photo on the same receiver is not ours: no replace goes over it.
    cc.media_controller.status.content_id = "http://phone/cat.jpg"
    with pytest.raises(gate.Refused):
        fleet.cast(TV, "http://x/3.png", 30, "Three", replace=True)
    cc.status.app_id = "Netflix"
    with pytest.raises(gate.Refused):
        fleet.cast(TV, "http://x/4.png", 30, "Four", replace=True)


def test_replace_rides_both_routes() -> None:
    fleet = FakeFleet()
    _route("POST", f"/tvs/{TV}/cast", body=_cast_body(replace=True), fleet=fleet)
    _route("POST", f"/tvs/{TV}/cast", body=_cast_body(replace="yes"), fleet=fleet)
    _play(f"/tvs/{TV}/play?seconds=40&title=S&replace=1", fleet=fleet)
    _play(f"/tvs/{TV}/play?seconds=40&title=S", fleet=fleet)
    assert fleet.replaces == [True, False, True, False]


STARSHIP = "dQw4w9WgXcQ"


def test_a_youtube_video_is_sent_by_its_id_alone() -> None:
    fleet = FakeFleet()
    body = json.dumps({"video_id": STARSHIP, "seconds": 3600, "replace": True})
    code, _, raw = _route("POST", f"/tvs/{TV}/youtube", body=body.encode(), fleet=fleet)
    assert code == 202 and json.loads(raw)["cast_id"] == "c1"
    # No seconds: the ceiling, which the fleet clamps.
    body = json.dumps({"video_id": STARSHIP})
    _route("POST", f"/tvs/{TV}/youtube", body=body.encode(), fleet=fleet)
    assert fleet.videos == [
        (STARSHIP, 3600, True),
        (STARSHIP, gate.MAX_YOUTUBE_S, False),
    ]


@pytest.mark.parametrize(
    "body",
    [
        b"{}",
        b"not json",
        b'{"video_id": "https://evil.example/x"}',
        b'{"video_id": "dQw4w9WgXcQ\\n"}',
        b'{"video_id": "short"}',
        b'{"video_id": "dQw4w9WgXcQ", "seconds": "soon"}',
        b'{"video_id": "dQw4w9WgXcQ", "seconds": Infinity}',
    ],
)
def test_anything_but_a_video_id_is_refused(body: bytes) -> None:
    fleet = FakeFleet()
    code, _, _ = _route("POST", f"/tvs/{TV}/youtube", body=body, fleet=fleet)
    assert code == 400 and fleet.videos == []


def test_a_youtube_cast_keeps_the_gate_and_says_why_it_failed() -> None:
    body = json.dumps({"video_id": STARSHIP}).encode()
    code, _, raw = _route(
        "POST", f"/tvs/{TV}/youtube", body=body, fleet=FakeFleet(refuse=True)
    )
    assert code == 409 and json.loads(raw)["state"] == "busy"
    body = json.dumps({"video_id": "explodes_xx"}).encode()
    code, _, raw = _route("POST", f"/tvs/{TV}/youtube", body=body)
    # The failure's kind, never its text: the lounge API's errors carry session ids.
    error = json.loads(raw)["error"]
    assert code == 502 and "RuntimeError" in error and "screen id" not in error
    other = "/tvs/00000000-0000-0000-0000-000000000000/youtube"
    assert _route("POST", other, body=body)[0] == 404
    assert _route("POST", f"/tvs/{TV}/youtube", auth="Bearer no", body=body)[0] == 401


class FakeYouTube:
    """pychromecast's YouTubeController, as far as the fleet uses it: launching the app
    and starting the video is what the TV then reports."""

    cc: Any = None
    fail = False

    def play_video(self, video_id: str) -> None:
        if FakeYouTube.fail:
            raise RuntimeError("lounge API unreachable")
        FakeYouTube.cc.media_controller.status.content_id = video_id
        FakeYouTube.cc.media_controller.status.player_state = "PLAYING"


def _youtube_fleet(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    monkeypatch.setattr(tvs, "YouTubeController", FakeYouTube)
    fleet, cc = _fleet_with_tv()
    cc.handlers = []
    cc.register_handler = cc.handlers.append
    cc.socket_client.unregister_handler = cc.handlers.remove

    FakeYouTube.cc, FakeYouTube.fail = cc, False
    return fleet, cc


def test_a_youtube_cast_is_quit_only_while_our_video_plays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _youtube_fleet(monkeypatch)
    out = fleet.youtube(TV, STARSHIP, 10**9)
    assert out["seconds"] == gate.MAX_YOUTUBE_S
    # Somebody's phone cast another video to the same YouTube app: not ours to quit.
    cc.media_controller.status.content_id = "otherVideo1"
    assert fleet.stop(TV, out["cast_id"]) is False and cc.quits == 0
    cc.media_controller.status.content_id = STARSHIP
    assert fleet.stop(TV, out["cast_id"]) is True and cc.quits == 1


def test_a_youtube_cast_goes_through_the_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    fleet, cc = _youtube_fleet(monkeypatch)
    cc.status.app_id = "Netflix"
    with pytest.raises(gate.Refused):
        fleet.youtube(TV, STARSHIP, 3600)
    cc.status.app_id = None
    first = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    # An update may put the video in place of the box's own notice, and the notice's
    # timer then leaves the video alone.
    out = fleet.youtube(TV, STARSHIP, 3600, replace=True)
    assert out["replaced"] == first and fleet.stop(TV, first) is False
    assert fleet.stop(TV, out["cast_id"]) is True


def test_a_youtube_launch_that_fails_leaves_the_old_cast_ours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _youtube_fleet(monkeypatch)
    first = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    FakeYouTube.fail = True
    with pytest.raises(RuntimeError):
        fleet.youtube(TV, STARSHIP, 3600, replace=True)
    # The launch's controller is never left registered, and the app it opened over our
    # notice is closed: nothing of ours is left on the screen to quit later.
    assert cc.handlers == [] and cc.quits == 1
    assert fleet.stop(TV, first) is False


def test_a_failed_update_of_our_own_video_leaves_that_video_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _youtube_fleet(monkeypatch)
    first = fleet.youtube(TV, STARSHIP, 3600)["cast_id"]
    FakeYouTube.fail = True
    with pytest.raises(RuntimeError):
        fleet.youtube(TV, "nextVideo01", 3600, replace=True)
    assert cc.quits == 0 and fleet.stop(TV, first) is True


def test_a_failed_launch_closes_the_app_it_opened_on_an_idle_tv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _youtube_fleet(monkeypatch)
    FakeYouTube.fail = True
    with pytest.raises(RuntimeError):
        fleet.youtube(TV, STARSHIP, 3600)
    assert cc.quits == 1 and cc.handlers == []
    notes = [e["event"] for e in fleet.history(TV) if "event" in e]
    assert "youtube_failed" in notes and "youtube_closed" in notes


def _watched(monkeypatch: pytest.MonkeyPatch, states: list[Any]) -> tuple[Any, Any]:
    """Run a YouTube cast's watch to its end, the player reading `states` one look at
    a time (a string is the player state; a tuple is the app id and content id)."""
    fleet, cc = _youtube_fleet(monkeypatch)
    out = fleet.youtube(TV, STARSHIP, 3600)
    looks = iter(states)

    def sleep(_s: float) -> None:
        look = next(looks, "PLAYING")
        if isinstance(look, tuple):
            cc.status.app_id, cc.media_controller.status.content_id = look
        else:
            cc.media_controller.status.player_state = look

    clock = iter(range(1, 10**6, 30))
    monkeypatch.setattr(tvs.time, "sleep", sleep)
    monkeypatch.setattr(tvs.time, "time", lambda: float(next(clock)))
    fleet._watch_youtube(fleet._get(TV), 3600, out["cast_id"], "idle")
    return fleet, cc


def test_a_video_that_ended_is_quit_then_not_at_its_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A moment idle between an ad and the video is not the end; idle twice is.
    _, cc = _watched(monkeypatch, ["PLAYING", "IDLE", "PLAYING", "IDLE", "IDLE"])
    assert cc.quits == 1


def test_a_video_still_loading_is_left_to_run_and_quit_at_its_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, cc = _watched(monkeypatch, [None, "BUFFERING", "PAUSED"])
    assert cc.quits == 1


def test_a_youtube_app_somebody_took_over_is_left_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _watched(monkeypatch, ["PLAYING", (tvs.APP_YOUTUBE, "theirVideo1")])
    assert cc.quits == 0
    assert any(e.get("event") == "youtube_left" for e in fleet.history(TV))


def _looped(
    monkeypatch: pytest.MonkeyPatch, states: list[Any], loop: bool = True
) -> tuple[Any, Any, list[float]]:
    """Run a YouTube cast's watch to its ceiling as the box does, its own relaunch
    included, the player reading `states` one look at a time (a string is the player
    state; a number is where it is, playing, in a 120 s video). The sleeps it asked for
    come back too, and each video handed to the app lands in `cc.plays`."""
    fleet, cc = _youtube_fleet(monkeypatch)
    timers: list[dict[str, Any]] = []

    def thread(**kw: Any) -> SimpleThread:
        timers.append(kw)
        return SimpleThread()

    monkeypatch.setattr(tvs.threading, "Thread", thread)
    cc.plays = []
    original = FakeYouTube.play_video

    def play_video(self: Any, video_id: str) -> None:
        cc.plays.append(video_id)
        original(self, video_id)

    monkeypatch.setattr(FakeYouTube, "play_video", play_video)
    fleet.youtube(TV, STARSHIP, 60, loop=loop)
    st = cc.media_controller.status
    st.duration, st.adjusted_current_time = 120.0, 10.0
    looks = iter(states)
    slept: list[float] = []

    def sleep(s: float) -> None:
        slept.append(s)
        look = next(looks, "PLAYING")
        if isinstance(look, float):
            st.player_state, st.adjusted_current_time = "PLAYING", look
        else:
            st.player_state = look

    clock = iter(range(1, 10**6, 3))
    monkeypatch.setattr(tvs.time, "sleep", sleep)
    monkeypatch.setattr(tvs.time, "time", lambda: float(next(clock)))
    watch = next(t for t in timers if t.get("name") == "cast-youtube")
    watch["target"](*watch["args"])
    return fleet, cc, slept


def test_a_looping_video_that_ends_is_started_over_not_quit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc, slept = _looped(monkeypatch, ["PLAYING", "IDLE", "IDLE", "PLAYING"])
    # Once for the cast, once more when it ended; then quit only at its ceiling.
    assert cc.plays == [STARSHIP, STARSHIP]
    assert cc.quits == 1
    # Looked at every few seconds after its grace, never the half-minute a plain video
    # waits.
    assert slept[0] == tvs.YOUTUBE_LOOP_GRACE_S
    assert set(slept[1:]) == {tvs.YOUTUBE_LOOP_POLL_S}
    looped = [e for e in fleet.history(TV) if e.get("event") == "youtube_looped"]
    assert [e["how"] for e in looped] == ["again"]


def test_a_looping_video_is_seeked_to_its_start_just_short_of_its_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _youtube_fleet(monkeypatch)
    _youtube_up(fleet, cc)
    tv = fleet._tvs[TV]
    tv.loop = "y1"
    st = cc.media_controller.status
    st.adjusted_current_time = 598.0
    slept: list[float] = []
    monkeypatch.setattr(tvs.time, "sleep", slept.append)
    fleet._loop_near_end(tv, "y1", 3600)
    assert slept == [pytest.approx(1.0)]
    assert _seeks(cc.media_controller.sent) == [(0, "PLAYBACK_START")]
    # Far from the end, nothing is sent and nothing waited on.
    st.adjusted_current_time = 300.0
    fleet._loop_near_end(tv, "y1", 3600)
    assert len(cc.media_controller.sent) == 1 and len(slept) == 1


def test_a_loop_turned_off_meanwhile_is_not_seeked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _youtube_fleet(monkeypatch)
    _youtube_up(fleet, cc)
    tv = fleet._tvs[TV]
    tv.loop = "y1"
    cc.media_controller.status.adjusted_current_time = 599.0

    def sleep(_s: float) -> None:
        tv.loop = None

    monkeypatch.setattr(tvs.time, "sleep", sleep)
    fleet._loop_near_end(tv, "y1", 3600)
    assert cc.media_controller.sent == []


def test_a_looping_video_that_will_not_play_again_is_given_up_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Handed over, yet idle again every time: tried a few times, then quit as ended,
    # not relaunched under the TV's lock until its ceiling.
    fleet, cc, _ = _looped(monkeypatch, ["IDLE"] * 40)
    assert len(cc.plays) == 1 + tvs.YOUTUBE_LOOP_TRIES
    assert cc.quits == 1
    quit_ = [e for e in fleet.history(TV) if e.get("event") == "youtube_quit"]
    assert quit_[0]["ended"] is True


def test_a_stop_on_a_looping_videos_end_screen_is_never_undone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _youtube_fleet(monkeypatch)
    out = fleet.youtube(TV, STARSHIP, 3600, loop=True)
    tv = fleet._tvs[TV]
    # Ended and idle: not "ours on the screen", so the stop itself quits nothing...
    cc.media_controller.status.player_state = "IDLE"
    fleet.stop(TV, out["cast_id"])
    # ...but the loop is off, and the watch quits it as ended rather than again.
    assert tv.loop is None and out["cast_id"] in tv.stopped


def test_unloop_is_taken_on_a_looping_videos_end_screen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _youtube_fleet(monkeypatch)
    out = fleet.youtube(TV, STARSHIP, 3600, loop=True)
    cc.media_controller.status.player_state = "IDLE"
    monkeypatch.setattr(tvs, "LOADING_GRACE_S", 0.0)
    assert fleet.control(TV, out["cast_id"], "unloop")["done"] is True
    assert fleet._tvs[TV].loop is None


def test_a_video_not_set_to_loop_still_ends_and_is_quit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, cc, _ = _looped(monkeypatch, ["PLAYING", "IDLE", "IDLE"], loop=False)
    assert cc.plays == [STARSHIP] and cc.quits == 1


def test_the_remote_turns_a_youtube_loop_on_and_off() -> None:
    fleet, cc = _fleet_with_tv()
    cast_id = _youtube_up(fleet, cc)
    tv = fleet._tvs[TV]
    assert tvs.reading(tv).can_loop is True
    out = fleet.control(TV, cast_id, "loop")
    assert out["done"] is True and out["player"]["loop"] is True and tv.loop == cast_id
    out = fleet.control(TV, cast_id, "unloop")
    assert out["done"] is True and out["player"]["loop"] is False and tv.loop is None
    # Nobody else's cast: only ours loops.
    assert fleet.control(TV, "theirs", "loop")["why"] == "not_ours"
    # Nothing was sent to the TV for either: the box's own watch does the looping.
    assert cc.media_controller.sent == []


def test_a_live_stream_or_a_clip_is_never_set_to_loop() -> None:
    fleet, cc = _fleet_with_tv()
    cast_id = _youtube_live(fleet, cc)
    tv = fleet._tvs[TV]
    assert tvs.reading(tv).can_loop is False
    assert fleet.control(TV, cast_id, "loop")["why"] == "cant_loop"
    tv.casting = (cast_id, "abcdefghijk", tvs.APP_MEDIA_RECEIVER)
    cc.status.app_id = tvs.APP_MEDIA_RECEIVER
    assert tvs.reading(tv).can_loop is False
    assert fleet.control(TV, cast_id, "loop")["why"] == "cant_loop"
    assert tv.loop is None


def test_a_loop_ends_with_its_cast_and_never_carries_to_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, _ = _youtube_fleet(monkeypatch)
    out = fleet.youtube(TV, STARSHIP, 3600, loop=True)
    tv = fleet._tvs[TV]
    assert tv.loop == out["cast_id"] and tvs.reading(tv).looping is True
    again = fleet.youtube(TV, STARSHIP, 3600, replace=True)
    assert tv.loop is None and tvs.reading(tv).looping is False
    assert fleet.control(TV, again["cast_id"], "loop")["done"] is True
    assert tv.loop == again["cast_id"]
    assert fleet.stop(TV, again["cast_id"]) is True and tv.loop is None


def test_the_youtube_route_passes_loop_on_only_when_asked() -> None:
    fleet = FakeFleet()
    for loop in (True, "yes", None):
        body = json.dumps({"video_id": STARSHIP, "seconds": 60, "loop": loop})
        path = f"/tvs/{TV}/youtube"
        code, _, _ = _route("POST", path, body=body.encode(), fleet=fleet)
        assert code == 202
    assert fleet.loops == [True, False, False]


def _ended(
    monkeypatch: pytest.MonkeyPatch, at_resend: Any, at_end: Any
) -> tuple[Any, Any]:
    """Run a notice's timer to its end. `at_resend` and `at_end` set what the TV reads
    at each look: a callable given the fake Chromecast."""
    timers: list[dict[str, Any]] = []

    def thread(**kw: Any) -> SimpleThread:
        timers.append(kw)
        return SimpleThread()

    monkeypatch.setattr(tvs.threading, "Thread", thread)
    fleet, cc = _fleet_with_tv()
    fleet.cast(TV, "http://x/1.png", 30, "One")
    looks = iter([at_resend, at_end])
    monkeypatch.setattr(tvs.time, "sleep", lambda _s: next(looks)(cc))
    timers[0]["target"](*timers[0]["args"])
    return fleet, cc


def _lost(cc: Any) -> None:
    # The connection dropped as the TV woke: the receiver is open, our frame never came.
    cc.media_controller.status.content_id = None
    cc.media_controller.status.player_state = "UNKNOWN"


def _shown(cc: Any) -> None:
    cc.media_controller.status.player_state = "PAUSED"


def _events(fleet: Any) -> list[str]:
    return [e["event"] for e in fleet.history(TV) if e.get("kind") == "event"]


def test_a_frame_lost_while_the_tv_woke_is_sent_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _ended(monkeypatch, _lost, _shown)
    assert [u for u, _ in cc.played] == ["http://x/1.png", "http://x/1.png"]
    assert cc.quits == 1 and "notice_resent" in _events(fleet)


def test_a_receiver_left_open_and_empty_is_closed_at_the_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rather than left reading busy, refusing every cast until somebody uses the
    remote."""
    fleet, cc = _ended(monkeypatch, _shown, _lost)
    assert len(cc.played) == 1 and cc.quits == 1
    quit_note = [e for e in fleet.history(TV) if e.get("event") == "notice_quit"]
    assert quit_note[0]["empty"] is True


def test_a_cast_that_ends_while_the_tv_is_unreachable_can_still_be_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    up: list[Any] = []

    def dropped(cc: Any) -> None:
        up.append(cc.status)
        cc.status = None

    fleet, cc = _ended(monkeypatch, _shown, dropped)
    assert cc.quits == 0
    cc.status = up[0]
    assert fleet.stop(TV, fleet._get(TV).casting[0]) is True and cc.quits == 1


def test_somebody_elses_photo_on_the_receiver_is_never_resent_over_or_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def theirs(cc: Any) -> None:
        cc.media_controller.status.content_id = "http://phone/cat.jpg"
        cc.media_controller.status.player_state = "PAUSED"

    fleet, cc = _ended(monkeypatch, theirs, theirs)
    assert len(cc.played) == 1 and cc.quits == 0
    assert "notice_left" in _events(fleet)
    # Later somebody opens the receiver afresh: a late stop must not find it ours.
    assert fleet._get(TV).casting is None


def test_a_receiver_somebody_else_loaded_is_never_ours_to_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Their media showed up after our cast, then the status read empty for a moment
    (a reconnect, or their next load): still theirs."""

    def theirs_then_blank(cc: Any) -> None:
        tv = cc.tv
        cc.media_controller.status.content_id = "http://phone/cat.jpg"
        tvs._Listen(lambda: None, tv).new_media_status(cc.media_controller.status)
        _lost(cc)

    timers: list[dict[str, Any]] = []
    monkeypatch.setattr(
        tvs.threading, "Thread", lambda **kw: timers.append(kw) or SimpleThread()
    )
    fleet, cc = _fleet_with_tv()
    cc.tv = fleet._get(TV)
    fleet.cast(TV, "http://x/1.png", 30, "One")
    # Our own media's status is not somebody else's.
    tvs._Listen(lambda: None, cc.tv).new_media_status(cc.media_controller.status)
    assert cc.tv.foreign is False
    looks = iter([theirs_then_blank, _lost])
    monkeypatch.setattr(tvs.time, "sleep", lambda _s: next(looks)(cc))
    timers[0]["target"](*timers[0]["args"])
    assert len(cc.played) == 1 and cc.quits == 0
    # Our next cast starts the watch afresh.
    fleet._get(TV).cc.status.app_id = None
    fleet.cast(TV, "http://x/2.png", 30, "Two")
    assert cc.tv.foreign is False


def test_stopping_a_cast_drops_its_frame() -> None:
    fleet, frames = FakeFleet(), server.Frames()
    body = json.dumps(
        {"image_b64": base64.b64encode(frame.png()).decode(), "seconds": 300}
    ).encode()
    path = f"/tvs/{TV}/cast"
    assert _route("POST", path, body=body, fleet=fleet, frames=frames)[0] == 202
    shown = "/frame/" + fleet.casts[0][1].rsplit("/", 1)[1]
    assert _route("GET", shown, auth="", frames=frames)[0] == 200
    # Another cast's stop leaves it; its own drops it.
    stop = f"/tvs/{TV}/stop"
    _route("POST", stop, body=b'{"cast_id": "c2"}', fleet=fleet, frames=frames)
    assert _route("GET", shown, auth="", frames=frames)[0] == 200
    _route("POST", stop, body=b'{"cast_id": "c1"}', fleet=fleet, frames=frames)
    assert _route("GET", shown, auth="", frames=frames)[0] == 404


# --- a camera's live picture (live.py, LAN_CAMERAS_PLAN.md W3d) ---


def test_a_live_cast_offers_the_stream_under_a_nonce_and_stop_ends_it() -> None:
    fleet, streams = FakeFleet(), live.Streams(upstream="http://127.0.0.1:1984")
    body = b'{"src": "porch", "seconds": 300, "title": "Porch"}'
    code, _, raw = _route(
        "POST", f"/tvs/{TV}/live", body=body, fleet=fleet, streams=streams
    )
    assert code == 202 and json.loads(raw)["cast_id"] == "c1"
    ((_, url, seconds, title),) = fleet.lives
    assert (seconds, title) == (300, "Porch")
    assert url.startswith("http://192.168.1.10:19190/live/")
    assert url.endswith("/stream.m3u8")
    path = url.split(":19190", 1)[1]
    ask = streams.resolve(path, "src=garage")
    # The stream is the nonce's: a TV's query can't name another camera.
    assert ask is not None
    assert ask.url == "http://127.0.0.1:1984/api/stream.m3u8?src=porch"
    nonce_dir = path.rsplit("/", 1)[0]
    nonce = nonce_dir.rsplit("/", 1)[1]
    # Only once this nonce's own master playlist named the session.
    assert streams.resolve(f"{nonce_dir}/hls/segment.ts", "id=Ab1&n=3") is None
    streams.learn(nonce, b"#EXTM3U\nhls/playlist.m3u8?id=Ab1\n")
    seg = streams.resolve(f"{nonce_dir}/hls/segment.ts", "id=Ab1&n=3")
    assert seg is not None and seg.content_type == "video/mp2t"
    assert seg.url == "http://127.0.0.1:1984/api/hls/segment.ts?id=Ab1&n=3"
    assert (
        _route(
            "POST",
            f"/tvs/{TV}/stop",
            body=b'{"cast_id": "c1"}',
            fleet=fleet,
            streams=streams,
        )[0]
        == 200
    )
    assert streams.resolve(path, "") is None


@pytest.mark.parametrize(
    ("path", "query"),
    [
        ("/live/" + "0" * 32 + "/stream.m3u8", ""),
        ("NONCE/../config", ""),
        ("NONCE/api/streams", ""),
        ("NONCE/hls/segment.ts", "id=Ab1&url=http://evil"),
        ("NONCE/hls/segment.ts", "id=%2F"),
        ("NONCE/hls/segment.ts", "id=Other&n=1"),
        ("NONCE/hls/segment.ts", "id=Ab1&id=Other"),
        ("NONCE/hls/segment.ts", "id=Ab1&n=x"),
        ("NONCE/hls/playlist.m3u8", ""),
        ("NONCE/frame.jpeg", ""),
    ],
)
def test_the_relay_answers_only_go2rtc_hls_leaves_for_a_live_nonce(
    path: str, query: str
) -> None:
    streams = live.Streams(upstream="http://u")
    nonce = streams.offer("porch", ttl_s=60)
    streams.learn(nonce, b"hls/playlist.m3u8?id=Ab1")
    assert streams.resolve(path.replace("NONCE", f"/live/{nonce}"), query) is None
    # The same session, asked for properly, is let through.
    ok = streams.resolve(f"/live/{nonce}/hls/segment.ts", "id=Ab1&n=2")
    assert ok is not None and ok.url == "http://u/api/hls/segment.ts?id=Ab1&n=2"


def test_another_nonces_session_is_not_this_ones() -> None:
    streams = live.Streams(upstream="http://u")
    a, b = streams.offer("porch", ttl_s=60), streams.offer("garage", ttl_s=60)
    streams.learn(b, b"hls/playlist.m3u8?id=Garage1")
    assert streams.resolve(f"/live/{a}/hls/playlist.m3u8", "id=Garage1") is None
    assert streams.resolve(f"/live/{b}/hls/playlist.m3u8", "id=Garage1") is not None


def test_relays_are_counted_per_nonce_and_in_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live, "PER_NONCE", 2)
    monkeypatch.setattr(live, "TOTAL", 3)
    streams = live.Streams(upstream="http://u")
    a, b = streams.offer("porch", ttl_s=60), streams.offer("garage", ttl_s=60)
    assert [streams.enter(a), streams.enter(a), streams.enter(a)] == [
        None,
        None,
        "busy",
    ]
    assert [streams.enter(b), streams.enter(b)] == [None, "busy"]
    streams.leave(a)
    assert streams.enter(b) is None
    assert streams.enter("0" * 32) == "gone"


def test_the_newest_sessions_are_kept_in_the_order_handed_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live, "MAX_SESSIONS", 2)
    streams = live.Streams(upstream="http://u")
    n = streams.offer("porch", ttl_s=60)
    for sid in ("S1", "S2", "S3"):
        streams.learn(n, f"hls/playlist.m3u8?id={sid}".encode())
    seg = f"/live/{n}/hls/playlist.m3u8"
    assert [
        streams.resolve(seg, f"id={i}") is not None for i in ("S1", "S2", "S3")
    ] == [
        False,
        True,
        True,
    ]


def test_a_live_nonce_lapses_with_its_cast() -> None:
    now = [1000.0]
    streams = live.Streams(upstream="http://u", now=lambda: now[0])
    nonce = streams.offer("porch", ttl_s=60)
    assert streams.resolve(f"/live/{nonce}/stream.m3u8", "") is not None
    now[0] += 61
    assert streams.resolve(f"/live/{nonce}/stream.m3u8", "") is None


@pytest.mark.parametrize(
    "body",
    [
        b'{"src": "../porch", "seconds": 60}',
        b'{"src": "a b", "seconds": 60}',
        b'{"seconds": 60}',
        b'{"src": "porch", "seconds": "x"}',
        b"[]",
    ],
)
def test_a_live_cast_refuses_a_bad_body(body: bytes) -> None:
    streams = live.Streams(upstream="http://u")
    code = _route("POST", f"/tvs/{TV}/live", body=body, streams=streams)[0]
    assert code == 400


def test_a_live_cast_to_a_busy_tv_is_refused_and_offers_nothing() -> None:
    streams = live.Streams(upstream="http://u")
    code, _, raw = _route(
        "POST",
        f"/tvs/{TV}/live",
        body=b'{"src": "porch"}',
        fleet=FakeFleet(refuse=True),
        streams=streams,
    )
    assert code == 409 and json.loads(raw)["state"] == "busy"
    assert streams._live == {}


def test_a_live_cast_needs_the_token_and_a_known_tv() -> None:
    streams = live.Streams(upstream="http://u")
    body = b'{"src": "porch"}'
    assert (
        _route("POST", f"/tvs/{TV}/live", auth="", body=body, streams=streams)[0] == 401
    )
    other = "0f4e6b0a-6c1e-4b0a-9a5e-000000000000"
    assert _route("POST", f"/tvs/{other}/live", body=body, streams=streams)[0] == 404
    assert streams._live == {}
    # A sidecar started without the relay has no such route.
    assert _route("POST", f"/tvs/{TV}/live", body=body)[0] == 404


class _Body:
    def __init__(self, data: bytes) -> None:
        self.data, self.closed = data, False

    def read(self, n: int, /) -> bytes:
        out, self.data = self.data[:n], self.data[n:]
        return out

    def close(self) -> None:
        self.closed = True


class _Sink:
    def __init__(self) -> None:
        self.code, self.ctype, self.data = 0, "", b""

    def start(self, code: int, ctype: str, length: int | None) -> _Sink:
        self.code, self.ctype, self.length = code, ctype, length
        return self

    def write(self, b: bytes, /) -> int:
        self.data += b
        return len(b)


def test_relay_learns_the_master_playlists_sessions_and_sends_its_length() -> None:
    master = b"#EXTM3U\nhls/playlist.m3u8?id=x1\n"
    body, sink = _Body(master), _Sink()
    ask = live.Ask("http://u/api/stream.m3u8?src=porch", "a/b", "n1", master=True)
    learned: list[tuple[str, bytes]] = []
    out = live.relay(
        ask, sink.start, lambda url: (200, body), lambda n, b: learned.append((n, b))
    )
    assert out == 200 and sink.data == master and sink.length == len(master)
    assert learned == [("n1", master)] and body.closed


def test_relay_forwards_the_segments_length_and_survives_a_stall() -> None:
    class Stalls(_Body):
        headers: ClassVar[dict[str, str]] = {"Content-Length": "10"}

        def read(self, n: int, /) -> bytes:
            if self.data:
                return super().read(4)
            raise TimeoutError

    body, sink = Stalls(b"x" * 6), _Sink()
    ask = live.Ask("http://u", "video/mp2t")
    code = live.relay(ask, sink.start, lambda url: (200, body))
    # The TV was told 10 and got 6: it reads the segment as cut short.
    assert code == 200 and sink.length == 10 and sink.data == b"x" * 6 and body.closed


def test_relay_caps_a_runaway_upstream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live, "MAX_BYTES", 10)
    body, sink = _Body(b"x" * 100), _Sink()
    live.relay(live.Ask("http://u", "video/mp2t"), sink.start, lambda url: (200, body))
    assert len(sink.data) == 10


def test_relay_says_502_when_the_camera_stream_is_down() -> None:
    def down(url: str) -> Any:
        raise ConnectionRefusedError

    sink = _Sink()
    assert live.relay(live.Ask("http://u", "video/mp2t"), sink.start, down) == 502
    body, sink = _Body(b"nope"), _Sink()
    ask = live.Ask("http://u", "video/mp2t")
    assert live.relay(ask, sink.start, lambda url: (404, body)) == 502
    assert b"nope" not in sink.data and body.closed


def test_relay_reaches_a_real_upstream_with_no_proxy_and_no_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """open_upstream against a local HTTP server, with a proxy set in the environment
    that must be ignored, and a redirect that must not be followed."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            seen.append(self.headers.get("Authorization", ""))
            if self.path.startswith("/api/stream.m3u8"):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"#EXTM3U")
            else:
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/")
                self.end_headers()

    seen: list[str] = []
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        code, body = live.open_upstream(
            f"{base}/api/stream.m3u8?src=porch", token=lambda: "pw"
        )
        assert code == 200 and body.read(100) == b"#EXTM3U"
        body.close()
        # jbrain:pw
        assert seen == ["Basic amJyYWluOnB3"]
        code, body = live.open_upstream(
            f"{base}/api/hls/segment.ts?id=1", token=lambda: "pw"
        )
        assert code == 302
        # No token minted yet: go2rtc is never asked.
        assert live.open_upstream(f"{base}/x", token=lambda: None)[0] == 503
        assert len(seen) == 2
    finally:
        srv.shutdown()


def test_a_live_cast_plays_as_a_live_hls_stream_under_the_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tvs.threading,
        "Thread",
        lambda **_k: type("T", (), {"start": lambda self: None})(),
    )
    fleet, cc = _fleet_with_tv()
    out = fleet.live(TV, "http://x/live/n/stream.m3u8", 99999, "Porch")
    assert out["seconds"] == gate.MAX_LIVE_S
    assert cc.played == [("http://x/live/n/stream.m3u8", "Porch")]
    assert cc.kw == {"stream_type": "LIVE"}
    # Ours on screen reads busy: a second live cast waits, as a notice does.
    with pytest.raises(gate.Refused):
        fleet.live(TV, "http://x/live/m/stream.m3u8", 60, "Porch")
    assert fleet.stop(TV, out["cast_id"]) is True


def test_a_live_cast_that_never_loads_gives_the_tv_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dead camera stream would otherwise hold the TV on an empty receiver."""
    slept: list[float] = []
    monkeypatch.setattr(tvs.time, "sleep", slept.append)
    fleet, cc = _fleet_with_tv()
    tv = fleet._tvs[TV]
    tv.casting = ("c1", "http://x/live/n/stream.m3u8", tvs.APP_MEDIA_RECEIVER)
    tv.ours.append("http://x/live/n/stream.m3u8")
    cc.status.app_id = tvs.APP_MEDIA_RECEIVER
    cc.media_controller.status.content_id = None
    monkeypatch.setattr(fleet, "_empty_receiver", lambda _tv, _id: True)
    fleet._end(tv, 7200, "c1", "live", "idle", start=lambda: None)
    assert slept == [tvs.RESEND_AFTER_S, tvs.LIVE_GIVE_UP_S] and cc.quits == 1


def test_a_live_cast_that_plays_runs_its_time(monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    monkeypatch.setattr(tvs.time, "sleep", slept.append)
    fleet, _cc = _fleet_with_tv()
    tv = fleet._tvs[TV]
    monkeypatch.setattr(fleet, "_empty_receiver", lambda _tv, _id: False)
    monkeypatch.setattr(fleet, "_quit_if_ours", lambda *_a, **_k: True)
    fleet._end(tv, 600, "c1", "live", "idle", start=lambda: None)
    assert sum(slept) == 600


def test_a_cast_that_takes_a_live_ones_place_ends_its_stream() -> None:
    """A still put up over the box's own live camera must not leave that camera's
    unauthenticated stream open until its time runs out."""

    class Replaces(FakeFleet):
        def cast(self, *a: Any, **k: Any) -> dict[str, Any]:
            return {**super().cast(*a, **k), "replaced": "live-1"}

    streams = live.Streams(upstream="http://u")
    nonce = streams.offer("porch", ttl_s=600)
    streams.bind("live-1", nonce)
    body = json.dumps(
        {"image_b64": base64.b64encode(PNG).decode(), "seconds": 30, "title": "t"}
    ).encode()
    code = _route(
        "POST", f"/tvs/{TV}/cast", body=body, fleet=Replaces(), streams=streams
    )[0]
    assert code == 202
    assert streams.resolve(f"/live/{nonce}/stream.m3u8", "") is None


def test_a_live_casts_end_is_told_whatever_ended_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tvs.time, "sleep", lambda _s: None)
    fleet, _cc = _fleet_with_tv()
    ended: list[str] = []
    fleet.on_live_end = ended.append
    monkeypatch.setattr(fleet, "_empty_receiver", lambda _tv, _id: True)
    fleet._end(fleet._tvs[TV], 7200, "c7", "live", "idle", start=lambda: None)
    fleet._end(fleet._tvs[TV], 60, "c8", "notice", "idle", start=lambda: None)
    assert ended == ["c7"]


def _quick_reconnect(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tvs, "ANSWER_S", 0.01)
    monkeypatch.setattr(tvs, "RECONNECT_POLL_S", 0.01)
    monkeypatch.setattr(tvs, "RECONNECT_WAIT_S", 0.2)
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())


def test_a_cast_to_a_tv_whose_connection_died_reconnects_and_lands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A TV left sitting on can hold a connection dead on both ends: the first cast
    used to be written into it and lost. The status ask finds it first."""
    _quick_reconnect(monkeypatch)
    fleet, cc = _fleet_with_tv()
    cc.receiver.dead_for = 2
    out = fleet.cast(TV, "http://x/1.png", 30, "One")
    assert out["state_before"] == "idle"
    assert cc.socket_client._force_recon is True
    assert [u for u, _ in cc.played] == ["http://x/1.png"]
    assert {"reconnecting", "reconnected"} <= set(_events(fleet))


def test_a_cast_waits_for_a_connection_the_box_is_already_redoing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rather than refused as unknown, the TV is given a moment to come back."""
    _quick_reconnect(monkeypatch)
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    tv.connected = False
    tv.lost_at = tvs.time.monotonic()
    answer = cc.receiver.update_status

    def back(callback_function: Any) -> None:
        if cc.receiver.asked >= 2:
            tv.connected = True
        answer(callback_function)

    cc.receiver.update_status = back
    fleet.cast(TV, "http://x/1.png", 30, "One")
    # Not connected when the wait began: nothing to drop, only to wait for.
    assert cc.socket_client._force_recon is False
    assert len(cc.played) == 1


def test_a_tv_that_never_comes_back_is_refused_not_cast_into_the_void(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quick_reconnect(monkeypatch)
    fleet, cc = _fleet_with_tv()
    fleet._get(TV).connected = False
    fleet._get(TV).lost_at = tvs.time.monotonic()
    cc.receiver.dead_for = 10**6
    with pytest.raises(gate.Refused) as refused:
        fleet.cast(TV, "http://x/1.png", 30, "One")
    assert (refused.value.state, refused.value.why) == ("unknown", "not connected")
    assert cc.played == [] and "reconnect_timed_out" in _events(fleet)


def _never_opened(cc: Any) -> None:
    # The cast went into a connection that died as it was sent: no receiver opened.
    cc.status.app_id = None
    cc.media_controller.status.content_id = None


def test_a_cast_lost_before_the_receiver_opened_is_sent_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _ended(monkeypatch, _never_opened, _shown)
    assert [u for u, _ in cc.played] == ["http://x/1.png", "http://x/1.png"]
    resent = [e for e in fleet.history(TV) if e.get("event") == "notice_resent"]
    assert resent[0]["why"] == "never_opened"


def test_a_lost_cast_is_not_sent_again_over_an_app_somebody_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def netflix(cc: Any) -> None:
        cc.status.app_id = "CA5E8412"
        cc.status.display_name = "Netflix"
        cc.media_controller.status.content_id = None

    fleet, cc = _ended(monkeypatch, netflix, netflix)
    assert len(cc.played) == 1 and cc.quits == 0
    assert "notice_resent" not in _events(fleet)


def test_a_lost_cast_is_not_sent_again_over_a_tv_now_on_another_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def console(cc: Any) -> None:
        _never_opened(cc)
        cc.status.is_active_input = False

    fleet, cc = _ended(monkeypatch, console, console)
    assert len(cc.played) == 1
    assert "notice_resent" not in _events(fleet)


def test_a_youtube_cast_is_never_resent_as_lost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only our own receiver's loads are resent; the YouTube watch has its own rules."""
    fleet, _ = _fleet_with_tv()
    tv = fleet._get(TV)
    tv.casting = ("c1", "abcdefghijk", tvs.APP_YOUTUBE)
    assert fleet._never_opened(tv, "c1", "idle") is False


def test_a_tv_gone_for_hours_is_refused_at_once_not_waited_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A notice to every TV must not wait on one that has been unplugged all day."""
    _quick_reconnect(monkeypatch)
    monkeypatch.setattr(tvs, "RECONNECT_WAIT_S", 60.0)
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    tv.connected = False
    tv.lost_at = tvs.time.monotonic() - 3600
    cc.receiver.dead_for = 10**6
    began = tvs.time.monotonic()
    with pytest.raises(gate.Refused):
        fleet.cast(TV, "http://x/1.png", 30, "One")
    assert tvs.time.monotonic() - began < 1 and cc.receiver.asked == 1


def test_the_reconnect_wait_never_holds_the_tv(monkeypatch: pytest.MonkeyPatch) -> None:
    """A take-down asked for meanwhile must not queue behind it."""
    _quick_reconnect(monkeypatch)
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    held: list[bool] = []
    answer = cc.receiver.update_status

    def look(callback_function: Any) -> None:
        held.append(tv.lock._is_owned())  # type: ignore[attr-defined]
        answer(callback_function)

    cc.receiver.update_status = look
    cc.receiver.dead_for = 1
    fleet.cast(TV, "http://x/1.png", 30, "One")
    assert held and not any(held)


def test_a_cast_somebody_dismissed_is_never_resent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It showed, then Back or Home put the TV back on its idle screen."""

    def seen_then_dismissed(cc: Any) -> None:
        tv = cc.tv
        tvs._Listen(lambda: None, tv).new_cast_status(cc.status)
        _never_opened(cc)

    timers: list[dict[str, Any]] = []
    monkeypatch.setattr(
        tvs.threading, "Thread", lambda **kw: timers.append(kw) or SimpleThread()
    )
    fleet, cc = _fleet_with_tv()
    cc.tv = fleet._get(TV)
    fleet.cast(TV, "http://x/1.png", 30, "One")
    looks = iter([seen_then_dismissed, _never_opened])
    monkeypatch.setattr(tvs.time, "sleep", lambda _s: next(looks)(cc))
    timers[0]["target"](*timers[0]["args"])
    assert len(cc.played) == 1 and "notice_resent" not in _events(fleet)


def test_a_cast_stopped_before_it_opened_is_never_resent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timers: list[dict[str, Any]] = []
    monkeypatch.setattr(
        tvs.threading, "Thread", lambda **kw: timers.append(kw) or SimpleThread()
    )
    fleet, cc = _fleet_with_tv()
    out = fleet.cast(TV, "http://x/1.png", 30, "One")
    _never_opened(cc)
    assert fleet.stop(TV, out["cast_id"]) is False
    monkeypatch.setattr(tvs.time, "sleep", lambda _s: _never_opened(cc))
    timers[0]["target"](*timers[0]["args"])
    assert len(cc.played) == 1 and "notice_resent" not in _events(fleet)


def test_a_tv_turned_off_after_an_idle_cast_is_never_woken_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def off(cc: Any) -> None:
        _never_opened(cc)
        cc.status.is_stand_by = True

    fleet, cc = _ended(monkeypatch, off, off)
    assert len(cc.played) == 1 and "notice_resent" not in _events(fleet)


def _quick_apps(monkeypatch: pytest.MonkeyPatch) -> None:
    _quick_reconnect(monkeypatch)
    monkeypatch.setattr(tvs, "APP_READY_S", 0.2)
    monkeypatch.setattr(tvs, "APP_READY_POLL_S", 0.0)


def test_a_cast_waits_for_a_waking_receiver_to_list_its_media_channel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Measured on the Parents set waking from off: the receiver is reported up before
    it speaks media, and a load sent then made the TV close it half a second later."""
    _quick_apps(monkeypatch)
    fleet, cc = _fleet_with_tv()
    cc.status.app_id = None
    cc.ready_after = 2
    fleet.cast(TV, "http://x/1.png", 30, "One")
    assert [u for u, _ in cc.played] == ["http://x/1.png"]
    assert "app_ready_after_wait" in _events(fleet)


def test_a_receiver_that_never_speaks_media_is_closed_not_left_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quick_apps(monkeypatch)
    fleet, cc = _fleet_with_tv()
    cc.status.app_id = None
    cc.ready_after = 10**6
    with pytest.raises(tvs.AppNotReady):
        fleet.cast(TV, "http://x/1.png", 30, "One")
    assert cc.played == [] and cc.quits == 1
    assert {"app_not_ready", "receiver_closed"} <= set(_events(fleet))
    assert fleet._get(TV).casting is None


def test_youtube_waits_for_its_app_to_speak_youtube_before_the_video(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The failed first cast to the Parents TV, 2026-12-22: UnsupportedNamespace."""
    _quick_apps(monkeypatch)
    fleet, cc = _youtube_fleet(monkeypatch)
    cc.ready_after = 2
    fleet.youtube(TV, "abcdefghijk", 600)
    assert cc.media_controller.status.content_id == "abcdefghijk"


def _slow_launch(cc: Any, looks: int | None) -> list[str]:
    """The Parents set, 2026-12-29, lit though it read standby: the launch's reply never
    came in its time and the receiver came up `looks` asks for a status later (never,
    for None). Returns the launches the box asked for."""
    launches: list[str] = []
    start, ask = cc.start_app, cc.receiver.update_status
    left = looks

    def start_app(app_id: str, timeout: float) -> None:
        launches.append(app_id)
        raise tvs.RequestTimeout(f"start app {app_id}", timeout)

    def update_status(callback_function: Any) -> None:
        nonlocal left
        if left is not None and launches:
            left -= 1
            if left <= 0:
                start(launches[-1], 0)
        ask(callback_function)

    cc.start_app, cc.receiver.update_status = start_app, update_status
    return launches


def test_a_receiver_slow_to_open_is_waited_on_and_played_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first press of a briefing cast failed on RequestTimeout after 20 s; the
    receiver opened 10 s later and the box closed it. Now the first press plays."""
    _quick_apps(monkeypatch)
    monkeypatch.setattr(tvs, "LAUNCH_LATE_S", 2.0)
    fleet, cc = _fleet_with_tv()
    cc.status.app_id = None
    cc.status.is_stand_by = True
    launches = _slow_launch(cc, 3)
    fleet.cast(TV, "http://x/1.png", 30, "One")
    assert launches == [tvs.APP_MEDIA_RECEIVER]
    assert [u for u, _ in cc.played] == ["http://x/1.png"]
    events = _events(fleet)
    assert "app_launch_slow" in events and "app_up_late" in events


def test_a_receiver_that_never_opens_fails_without_asking_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quick_apps(monkeypatch)
    monkeypatch.setattr(tvs, "LAUNCH_LATE_S", 0.2)
    fleet, cc = _fleet_with_tv()
    cc.status.app_id = None
    launches = _slow_launch(cc, None)
    with pytest.raises(tvs.RequestTimeout):
        fleet.cast(TV, "http://x/1.png", 30, "One")
    assert launches == [tvs.APP_MEDIA_RECEIVER] and cc.played == []


def test_youtube_slow_to_open_is_waited_on_too(monkeypatch: pytest.MonkeyPatch) -> None:
    _quick_apps(monkeypatch)
    monkeypatch.setattr(tvs, "LAUNCH_LATE_S", 2.0)
    fleet, cc = _youtube_fleet(monkeypatch)
    launches = _slow_launch(cc, 2)
    fleet.youtube(TV, STARSHIP, 600)
    assert launches == [tvs.APP_YOUTUBE]
    assert cc.media_controller.status.content_id == STARSHIP


def _closed_by_waking_tv(cc: Any, times: int) -> list[str]:
    """The TV opens the app, then drops back to its home screen while it wakes, before
    the app has listed its namespace: `times` launches go that way. Returns the launches
    the box asked for."""
    launches: list[str] = []
    start, ask = cc.start_app, cc.receiver.update_status
    left = times

    def start_app(app_id: str, timeout: float) -> None:
        launches.append(app_id)
        if left:
            cc.status.app_id = app_id
            cc.socket_client.app_namespaces = ["urn:x-cast:com.google.cast.cac"]
        else:
            start(app_id, timeout)

    def update_status(callback_function: Any) -> None:
        nonlocal left
        if left and cc.status.app_id is not None:
            left -= 1
            cc.status.app_id = None
            cc.socket_client.app_namespaces = []
        ask(callback_function)

    cc.start_app, cc.receiver.update_status = start_app, update_status
    return launches


def test_youtube_closed_by_a_waking_tv_is_opened_again_and_lands_first_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Parents TV, 2026-12-25: YouTube opened, the screen went dark and back to the
    home screen 2 s later, and the cast waited out its 10 s on an app that was gone."""
    _quick_apps(monkeypatch)
    fleet, cc = _youtube_fleet(monkeypatch)
    cc.status.is_stand_by = True
    launches = _closed_by_waking_tv(cc, 1)
    fleet.youtube(TV, STARSHIP, 600)
    assert launches == [tvs.APP_YOUTUBE, tvs.APP_YOUTUBE]
    assert cc.media_controller.status.content_id == STARSHIP
    assert "app_closed_relaunching" in _events(fleet)


def test_an_app_closed_again_after_its_relaunch_fails_rather_than_looping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quick_apps(monkeypatch)
    fleet, cc = _youtube_fleet(monkeypatch)
    launches = _closed_by_waking_tv(cc, 10**6)
    with pytest.raises(tvs.AppNotReady):
        fleet.youtube(TV, STARSHIP, 600)
    assert len(launches) == 1 + tvs.APP_RELAUNCHES
    assert cc.media_controller.status.content_id is None


def test_a_connection_dropped_after_the_app_opened_is_waited_on_not_relaunched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """pychromecast clears the status when the socket drops; that is not the app
    closing, and a launch into a reconnecting socket would raise NotConnected."""
    _quick_apps(monkeypatch)
    fleet, cc = _youtube_fleet(monkeypatch)
    tv = fleet._get(TV)
    launches: list[str] = []
    status, ask = cc.status, cc.receiver.update_status
    dropped = 0

    def start_app(app_id: str, timeout: float) -> None:
        launches.append(app_id)
        status.app_id = app_id
        cc.socket_client.app_namespaces = []

    def update_status(callback_function: Any) -> None:
        nonlocal dropped
        if launches:
            dropped += 1
            if dropped == 1:
                cc.status, tv.connected = None, False
                return
            cc.status, tv.connected = status, True
            cc.socket_client.app_namespaces = [_SPEAKS[tvs.APP_YOUTUBE]]
        ask(callback_function)

    cc.start_app, cc.receiver.update_status = start_app, update_status
    fleet.youtube(TV, STARSHIP, 600)
    assert launches == [tvs.APP_YOUTUBE] and dropped >= 2
    assert cc.media_controller.status.content_id == STARSHIP


def test_an_app_somebody_opens_over_the_launch_is_never_closed_for_ours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quick_apps(monkeypatch)
    fleet, cc = _youtube_fleet(monkeypatch)
    launches: list[str] = []
    ask = cc.receiver.update_status

    def start_app(app_id: str, timeout: float) -> None:
        launches.append(app_id)
        cc.status.app_id = app_id

    def netflix(callback_function: Any) -> None:
        if cc.status.app_id == tvs.APP_YOUTUBE:
            cc.status.app_id = "Netflix"
        ask(callback_function)

    cc.start_app, cc.receiver.update_status = start_app, netflix
    with pytest.raises(tvs.AppNotReady):
        fleet.youtube(TV, STARSHIP, 600)
    assert launches == [tvs.APP_YOUTUBE] and cc.status.app_id == "Netflix"


def _closes_after_load(cc: Any, times: int) -> None:
    """The TV closes the receiver on the next look after a load, back to its home
    screen, for the first `times` loads."""
    ask = cc.receiver.update_status
    left = times
    loaded = len(cc.played)

    def update_status(callback_function: Any) -> None:
        nonlocal left, loaded
        if left and len(cc.played) > loaded and cc.status.app_id is not None:
            left -= 1
            loaded = len(cc.played)
            cc.status.app_id = None
        ask(callback_function)

    cc.receiver.update_status = update_status


def _steady(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]

    def sleep(seconds: float) -> None:
        clock[0] += max(seconds, 0.5)

    monkeypatch.setattr(tvs, "CONFIRM_STEADY_S", 2.0)
    monkeypatch.setattr(tvs, "CONFIRM_S", 10.0)
    monkeypatch.setattr(tvs.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(tvs.time, "sleep", sleep)


def test_a_clip_the_tv_closes_after_it_played_is_sent_again_and_lands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Parents TV, 2026-12-25 19:31: the clip loaded, played a second, and the TV
    went back to its home screen, after the cast had already answered that it was up."""
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    _steady(monkeypatch)
    fleet, cc = _fleet_with_tv()
    cc.status.is_stand_by = True
    _closes_after_load(cc, 1)
    out = fleet.cast(TV, "http://x/a.mp4", 200, "A video", "video/mp4", long=True)
    assert len(cc.played) == 2 and out["on_tv"] == "playing"
    assert cc.status.app_id == tvs.APP_MEDIA_RECEIVER
    assert "notice_closed_by_tv" in _events(fleet)


def test_a_cast_the_tv_closes_twice_is_not_reported_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timers: list[Any] = []
    monkeypatch.setattr(
        tvs.threading, "Thread", lambda **kw: timers.append(kw) or SimpleThread()
    )
    _steady(monkeypatch)
    fleet, cc = _fleet_with_tv()
    _closes_after_load(cc, 2)
    out = fleet.cast(TV, "http://x/a.mp4", 200, "A video", "video/mp4", long=True)
    assert out["on_tv"] == "closed" and len(cc.played) == 2
    assert fleet._get(TV).casting is None and timers == []


def test_a_cast_never_seen_up_says_it_is_loading_rather_than_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    _steady(monkeypatch)
    fleet, cc = _fleet_with_tv()
    play = cc.media_controller.play_media

    def slow(url: str, mime: str, title: str, **kw: Any) -> None:
        play(url, mime, title=title, **kw)
        cc.media_controller.status.content_id = None

    cc.media_controller.play_media = slow
    out = fleet.cast(TV, "http://x/a.mp4", 200, "A video", "video/mp4", long=True)
    assert out["on_tv"] == "loading" and len(cc.played) == 1
    assert "notice_not_seen_up" in _events(fleet)


def test_a_connection_dropped_as_a_cast_loads_is_not_read_as_the_tv_closing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    _steady(monkeypatch)
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    status, ask = cc.status, cc.receiver.update_status
    looks = 0

    def update_status(callback_function: Any) -> None:
        nonlocal looks
        if cc.played:
            looks += 1
            if looks == 1:
                cc.status, tv.connected = None, False
                return
            cc.status, tv.connected = status, True
        ask(callback_function)

    cc.receiver.update_status = update_status
    out = fleet.cast(TV, "http://x/a.mp4", 200, "A video", "video/mp4", long=True)
    assert out["on_tv"] == "playing" and len(cc.played) == 1


class ClosedFleet(FakeFleet):
    """A fleet whose every cast the TV closed twice (Fleet._confirm's "closed")."""

    def cast(self, *a: Any, **kw: Any) -> dict[str, Any]:
        return {**super().cast(*a, **kw), "on_tv": "closed"}

    def live(self, *a: Any, **kw: Any) -> dict[str, Any]:
        return {**super().live(*a, **kw), "on_tv": "closed"}


def test_nothing_a_closed_cast_served_is_left_on_offer() -> None:
    """Nobody stops a cast reported failed: its camera URL, frame and clip go now."""
    fleet, streams = ClosedFleet(), live.Streams(upstream="http://127.0.0.1:1984")
    body = b'{"src": "porch", "seconds": 300, "title": "Porch"}'
    _route("POST", f"/tvs/{TV}/live", body=body, fleet=fleet, streams=streams)
    path = fleet.lives[0][1].split(":19190", 1)[1]
    assert streams.resolve(path, "") is None
    frames = server.Frames()
    shot = json.dumps(
        {"image_b64": base64.b64encode(frame.png()).decode(), "seconds": 300}
    ).encode()
    _route("POST", f"/tvs/{TV}/cast", body=shot, fleet=fleet, frames=frames)
    shown = "/frame/" + fleet.casts[0][1].rsplit("/", 1)[1]
    assert _route("GET", shown, auth="", frames=frames)[0] == 404
    (code, _, _), _, clips = _play(fleet=ClosedFleet())
    assert code == 202 and clips.held() == 0


def test_a_youtube_video_the_tv_closes_is_reported_not_relaunched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A YouTube resend would run its launch and lounge pairing again under the lock."""
    _steady(monkeypatch)
    fleet, cc = _youtube_fleet(monkeypatch)
    ask = cc.receiver.update_status

    def closes(callback_function: Any) -> None:
        if cc.media_controller.status.content_id == STARSHIP:
            cc.status.app_id = None
        ask(callback_function)

    cc.receiver.update_status = closes
    out = fleet.youtube(TV, STARSHIP, 600)
    assert out["on_tv"] == "closed" and fleet._get(TV).casting is None
    assert "youtube_closed_again" in _events(fleet)


def test_a_replacing_cast_the_tv_closes_leaves_neither_cast_ours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    fleet, cc = _fleet_with_tv()
    first = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    _steady(monkeypatch)
    _closes_after_load(cc, 2)
    out = fleet.cast(TV, "http://x/2.png", 30, "Two", replace=True)
    assert out["on_tv"] == "closed" and out["replaced"] == first
    assert fleet._get(TV).casting is None


def test_a_cast_the_tv_closes_on_another_input_is_not_sent_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Switched to a console, or really off (input inactive): never pulled back."""
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    _steady(monkeypatch)
    fleet, cc = _fleet_with_tv()
    ask = cc.receiver.update_status

    def console(callback_function: Any) -> None:
        if cc.played:
            cc.status.app_id, cc.status.is_active_input = None, False
        ask(callback_function)

    cc.receiver.update_status = console
    out = fleet.cast(TV, "http://x/a.mp4", 200, "A video", "video/mp4", long=True)
    assert out["on_tv"] == "loading" and len(cc.played) == 1


def test_a_stopped_live_cast_ends_its_stream_at_the_first_look_not_its_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timers: list[dict[str, Any]] = []
    monkeypatch.setattr(
        tvs.threading, "Thread", lambda **kw: timers.append(kw) or SimpleThread()
    )
    fleet, _ = _fleet_with_tv()
    ended: list[str] = []
    fleet.on_live_end = ended.append
    out = fleet.live(TV, "http://x/live/n/stream.m3u8", 3600, "Porch")
    assert fleet.stop(TV, out["cast_id"]) is True
    slept: list[float] = []
    monkeypatch.setattr(tvs.time, "sleep", slept.append)
    timers[0]["target"](*timers[0]["args"])
    assert ended == [out["cast_id"]] and sum(slept) <= tvs.RESEND_AFTER_S


def test_the_tv_shows_jbrain_as_who_is_casting_youtube() -> None:
    import importlib

    lounge = importlib.import_module("casttube.YouTubeSession")
    assert lounge.BIND_DATA["name"] == "JBrain"


def test_a_cast_seen_in_the_player_counts_as_opened() -> None:
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    tv.casting = ("c1", "http://x/1.png", tvs.APP_MEDIA_RECEIVER)
    cc.media_controller.status.content_id = "http://x/1.png"
    tvs._Listen(lambda: None, tv).new_media_status(cc.media_controller.status)
    assert tv.opened == "c1"


def test_only_a_live_connection_going_down_reads_as_a_fresh_drop() -> None:
    """pychromecast retries a TV gone for hours forever, each try reporting a failure:
    none of those may make a cast wait on it."""
    fleet, _ = _fleet_with_tv()
    tv = fleet._get(TV)
    listen = tvs._Listen(lambda: None, tv)
    tv.connected = False
    tv.lost_at = None
    for status in ("CONNECTING", "FAILED", "CONNECTING", "FAILED"):
        listen.new_connection_status(SimpleNamespace(status=status))
    assert tv.lost_at is None
    listen.new_connection_status(SimpleNamespace(status="CONNECTED"))
    listen.new_connection_status(SimpleNamespace(status="LOST"))
    assert tv.lost_at is not None


def test_a_second_cast_while_the_first_still_loads_is_refused_not_swapped_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quick_reconnect(monkeypatch)
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    answer = cc.receiver.update_status

    def meanwhile(callback_function: Any) -> None:
        # Another cast went up while this one asked the TV, not yet seen open.
        tv.casting = ("other", "http://x/0.png", tvs.APP_MEDIA_RECEIVER)
        answer(callback_function)

    cc.receiver.update_status = meanwhile
    with pytest.raises(gate.Refused) as refused:
        fleet.cast(TV, "http://x/1.png", 30, "One")
    assert refused.value.why == "another cast is starting"
    assert tv.casting[0] == "other" and cc.played == []


def test_a_stop_that_came_while_the_cast_loaded_takes_it_down_at_the_next_look(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timers: list[dict[str, Any]] = []
    monkeypatch.setattr(
        tvs.threading, "Thread", lambda **kw: timers.append(kw) or SimpleThread()
    )
    fleet, cc = _fleet_with_tv()
    out = fleet.cast(TV, "http://x/1.png", 30, "One")
    # The stop found nothing up: the receiver was still opening.
    fleet._get(TV).stopped.append(out["cast_id"])
    monkeypatch.setattr(tvs.time, "sleep", lambda _s: _shown(cc))
    timers[0]["target"](*timers[0]["args"])
    assert cc.quits == 1 and len(cc.played) == 1


def test_a_tv_still_making_its_first_connection_is_waited_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After every sidecar restart (each update), every TV starts here."""
    _quick_reconnect(monkeypatch)
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    tv.connected = False
    answer = cc.receiver.update_status

    def up(callback_function: Any) -> None:
        if cc.receiver.asked >= 2:
            tv.connected = True
        answer(callback_function)

    cc.receiver.update_status = up
    fleet.cast(TV, "http://x/1.png", 30, "One")
    assert len(cc.played) == 1


def test_a_cast_queued_behind_another_launch_is_refused_not_cast_blind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_thread = threading.Thread
    _quick_reconnect(monkeypatch)
    monkeypatch.setattr(tvs, "LOCK_WAIT_S", 0.05)
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    held = threading.Event()
    done = threading.Event()

    def launching() -> None:
        with tv.lock:
            held.set()
            done.wait(2)

    t = real_thread(target=launching)
    t.start()
    held.wait(2)
    try:
        with pytest.raises(gate.Refused):
            fleet.cast(TV, "http://x/1.png", 30, "One")
    finally:
        done.set()
        t.join()
    assert cc.played == []


def test_a_receiver_holding_somebody_elses_media_is_never_closed_on_failure() -> None:
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    cc.status.app_id = tvs.APP_MEDIA_RECEIVER
    cc.media_controller.status.content_id = "http://phone/cat.jpg"
    fleet._close_if_empty(tv, tvs.APP_MEDIA_RECEIVER)
    tv.foreign = True
    cc.media_controller.status.content_id = None
    fleet._close_if_empty(tv, tvs.APP_MEDIA_RECEIVER)
    assert cc.quits == 0


def test_an_update_whose_app_never_speaks_leaves_our_own_cast_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quick_apps(monkeypatch)
    fleet, cc = _fleet_with_tv()
    first = fleet.cast(TV, "http://x/1.png", 30, "One")
    tvs._Listen(lambda: None, fleet._get(TV)).new_media_status(
        cc.media_controller.status
    )
    cc.media_controller.status.player_state = "PAUSED"
    cc.socket_client.app_namespaces = []
    with pytest.raises(tvs.AppNotReady):
        fleet.cast(TV, "http://x/2.png", 30, "Two", replace=True)
    assert cc.quits == 0 and fleet._get(TV).casting[0] == first["cast_id"]


def test_the_snapshot_says_which_of_our_casts_each_tv_shows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The floating cast button's ground truth: our cast while it plays, unknown while
    the TV can't be read, and nothing once the remote took it off."""
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    cc.cast_info = SimpleNamespace(
        friendly_name="Big TV",
        model_name="m",
        manufacturer="x",
        cast_type="cast",
        host="10.0.0.9",
    )
    assert fleet.snapshot()[0]["on_screen"] is None
    out = fleet.cast(TV, "http://x/1.png", 30, "One")
    tvs._Listen(lambda: None, tv).new_media_status(cc.media_controller.status)
    assert fleet.snapshot()[0]["on_screen"] == out["cast_id"]
    tv.connected = False
    assert fleet.snapshot()[0]["on_screen"] == "unknown"
    tv.connected = True
    # Turned off with the remote: the receiver closed.
    tvs._Listen(lambda: None, tv).new_cast_status(cc.status)
    cc.status.app_id = None
    assert fleet.snapshot()[0]["on_screen"] is None


def test_a_cast_still_loading_reads_as_on_screen_until_the_box_gives_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    out = fleet.cast(TV, "http://x/1.png", 30, "One")
    cc.status.app_id = None
    cc.media_controller.status.content_id = None
    assert fleet._on_screen(tv) == out["cast_id"]
    tv.cast_at -= tvs.LOADING_GRACE_S + 1
    assert fleet._on_screen(tv) is None


def test_a_receiver_open_before_our_media_loads_still_reads_as_ours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The app opening is not the cast showing: until our media is seen, it loads."""
    monkeypatch.setattr(tvs.threading, "Thread", lambda **kw: SimpleThread())
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    out = fleet.cast(TV, "http://x/1.png", 30, "One")
    cc.media_controller.status.content_id = None
    tvs._Listen(lambda: None, tv).new_cast_status(cc.status)
    assert tv.opened == out["cast_id"]
    assert fleet._on_screen(tv) == out["cast_id"]


def test_a_tv_mid_launch_reads_as_unknown_not_as_either_cast() -> None:
    fleet, _ = _fleet_with_tv()
    tv = fleet._get(TV)
    tv.casting = ("new", "http://x/2.png", tvs.APP_MEDIA_RECEIVER)
    held = threading.Event()
    done = threading.Event()

    def launching() -> None:
        with tv.lock:
            held.set()
            done.wait(2)

    t = threading.Thread(target=launching)
    t.start()
    held.wait(2)
    try:
        assert fleet._on_screen(tv) == "unknown"
    finally:
        done.set()
        t.join()


def test_our_app_up_with_its_media_status_reset_is_unknown_not_gone() -> None:
    """A reconnect resets the media status until the TV answers again."""
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    tv.casting = ("c1", "http://x/1.png", tvs.APP_MEDIA_RECEIVER)
    tv.shown = "c1"
    cc.status.app_id = tvs.APP_MEDIA_RECEIVER
    cc.media_controller.status.content_id = None
    assert fleet._on_screen(tv) == "unknown"


def test_our_youtube_video_idle_between_an_ad_and_it_still_reads_as_ours() -> None:
    """The box's own watch decides when a YouTube video has ended, not one idle look."""
    fleet, cc = _fleet_with_tv()
    tv = fleet._get(TV)
    tv.casting = ("y1", "abcdefghijk", tvs.APP_YOUTUBE)
    tv.shown = "y1"
    cc.status.app_id = tvs.APP_YOUTUBE
    cc.media_controller.status.content_id = "abcdefghijk"
    cc.media_controller.status.player_state = "IDLE"
    assert fleet._on_screen(tv) == "y1"
    cc.media_controller.status.content_id = "theirVideo1"
    assert fleet._on_screen(tv) is None


# --- the TV's volume, while our cast is on it ---


def test_the_volume_route_reads_or_sets_and_checks_its_body() -> None:
    fleet = FakeFleet()
    path = f"/tvs/{TV}/volume"
    code, _, raw = _route("POST", path, body=b'{"cast_id": "c1"}', fleet=fleet)
    assert code == 200 and json.loads(raw)["set"] is False
    code, _, raw = _route(
        "POST", path, body=b'{"cast_id": "c1", "level": 0.25}', fleet=fleet
    )
    assert code == 200 and json.loads(raw)["volume"] == 0.25
    assert fleet.volumes == [("c1", None), ("c1", 0.25)]
    for bad in (
        b"{}",
        b'{"cast_id": "c1", "level": 2}',
        b'{"cast_id": "c1", "level": "loud"}',
        b"[]",
        b'{"cast_id": "c1", "level": true}',
    ):
        assert _route("POST", path, body=bad, fleet=fleet)[0] == 400
    other = "/tvs/00000000-0000-0000-0000-000000000000/volume"
    assert _route("POST", other, body=b'{"cast_id": "c1"}', fleet=fleet)[0] == 404


def test_the_volume_moves_only_under_our_own_cast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The volume is the set's, whatever app plays, so it is ours to move only while our
    own cast is on the screen: never under a show somebody else put on."""
    monkeypatch.setattr(
        tvs.threading,
        "Thread",
        lambda **_k: type("T", (), {"start": lambda self: None})(),
    )
    fleet, cc = _fleet_with_tv()
    # Nothing of ours up: read, never set.
    assert fleet.volume(TV, "c0", None)["volume"] == 0.2
    assert fleet.volume(TV, "c0", 0.5) == {
        "id": TV,
        "set": False,
        "volume": 0.2,
        "muted": False,
        "why": "not_ours",
    }
    cast_id = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    cc.status.volume_muted = True
    out = fleet.volume(TV, cast_id, 0.1)
    assert out["set"] is True and out["volume"] == 0.1 and out["muted"] is False
    assert cc.status.volume_level == 0.1 and cc.status.volume_muted is False
    # Another cast's id is refused, even while ours is up.
    assert fleet.volume(TV, "someone-else", 0.9)["why"] == "not_ours"
    cc.volume_fails = True
    assert fleet.volume(TV, cast_id, 0.3)["why"] == "no_answer"
    cc.volume_fails = False
    # The level taken but the unmute lost: said as set, and still muted.
    cc.status.volume_muted = True
    cc.unmute_fails = True
    out = fleet.volume(TV, cast_id, 0.4)
    assert (out["set"], out["volume"], out["muted"]) == (True, 0.4, True)
    cc.unmute_fails = False
    cc.status.volume_muted = False
    cc.status.volume_control_type = "fixed"
    assert fleet.volume(TV, cast_id, 0.3)["why"] == "fixed"
    cc.status.volume_control_type = "attenuation"
    # Somebody opened Netflix over it, still inside the cast's loading grace and with no
    # media status of its own: no longer ours to turn up.
    cc.status.app_id = "Netflix"
    assert fleet.volume(TV, cast_id, 0.9)["why"] == "not_ours"
    assert cc.status.volume_level == 0.4


def test_a_volume_change_waits_only_so_long_behind_a_launch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, _cc = _fleet_with_tv()
    tv = fleet._tvs[TV]
    held = threading.Event()
    done = threading.Event()

    def hold() -> None:
        with tv.lock:
            held.set()
            done.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(5)
    monkeypatch.setattr(tvs, "LOCK_WAIT_S", 0.05)
    try:
        assert fleet.volume(TV, "c1", 0.5) == {"id": TV, "set": False, "why": "busy"}
    finally:
        done.set()
        t.join()


def test_the_volume_follows_a_replace_and_leaves_an_ended_video(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tvs.threading,
        "Thread",
        lambda **_k: type("T", (), {"start": lambda self: None})(),
    )
    fleet, _cc = _fleet_with_tv()
    first = fleet.cast(TV, "http://x/1.png", 30, "One")["cast_id"]
    second = fleet.cast(TV, "http://x/2.png", 30, "Two", replace=first)["cast_id"]
    # The replaced cast's id no longer moves anything; the one in its place does.
    assert fleet.volume(TV, first, 0.5)["why"] == "not_ours"
    assert fleet.volume(TV, second, 0.5)["set"] is True
    # Our YouTube video ended, still loaded in the app: somebody may be browsing.
    tv = fleet._tvs[TV]
    tv.casting = ("y1", "abcdefghijk", tvs.APP_YOUTUBE)
    tv.shown = "y1"
    tv.cc.status.app_id = tvs.APP_YOUTUBE
    tv.cc.media_controller.status.content_id = "abcdefghijk"
    tv.cc.media_controller.status.player_state = "IDLE"
    assert fleet.volume(TV, "y1", 0.9)["why"] == "not_ours"
    tv.cc.media_controller.status.player_state = "PAUSED"
    assert fleet.volume(TV, "y1", 0.9)["set"] is True


# --- a remote for our own cast's player ---


def test_the_control_route_checks_its_body() -> None:
    fleet = FakeFleet()
    path = f"/tvs/{TV}/control"

    def post(body: bytes) -> int:
        return _route("POST", path, body=body, fleet=fleet)[0]

    assert post(b'{"cast_id": "c1", "op": "pause"}') == 200
    assert post(b'{"cast_id": "c1", "op": "seek", "seconds": 90}') == 200
    assert post(b'{"cast_id": "c1", "op": "jump", "seconds": -10}') == 200
    assert fleet.controls == [
        ("c1", "pause", None),
        ("c1", "seek", 90.0),
        ("c1", "jump", -10.0),
    ]
    for bad in (
        b'{"cast_id": "c1"}',
        b'{"op": "play"}',
        b'{"cast_id": "c1", "op": "eject"}',
        b'{"cast_id": "c1", "op": "seek"}',
        b'{"cast_id": "c1", "op": "seek", "seconds": true}',
        b'{"cast_id": "c1", "op": "seek", "seconds": 1e9}',
        b'{"cast_id": "c1", "op": "seek", "seconds": "soon"}',
    ):
        assert post(bad) == 400, bad
    assert len(fleet.controls) == 3


def _youtube_up(fleet: Any, cc: Any) -> str:
    """Our YouTube video, playing at 100 s of 600, as the TV reports it; every media
    command it is sent lands in `cc.media_controller.sent`, answered `cc.answer`."""
    tv = fleet._tvs[TV]
    tv.casting = ("y1", "abcdefghijk", tvs.APP_YOUTUBE)
    tv.shown = "y1"
    cc.status.app_id = tvs.APP_YOUTUBE
    st = cc.media_controller.status
    st.content_id, st.player_state = "abcdefghijk", "PLAYING"
    st.adjusted_current_time, st.duration = 100.0, 600.0
    st.supports_pause = st.supports_seek = True
    sent: list[dict[str, Any]] = []
    cc.media_controller.sent = sent
    cc.answer = {"type": "MEDIA_STATUS"}

    def send(command: dict[str, Any], callback: Any) -> None:
        sent.append(command)
        if cc.answer is not None:
            callback(True, cc.answer)

    cc.media_controller._send_command = send
    return "y1"


def _seeks(sent: list[dict[str, Any]]) -> list[tuple[float, str]]:
    return [(c["currentTime"], c["resumeState"]) for c in sent if c["type"] == "SEEK"]


def test_the_remote_plays_pauses_and_seeks_our_own_video() -> None:
    fleet, cc = _fleet_with_tv()
    cast_id = _youtube_up(fleet, cc)
    sent, st = cc.media_controller.sent, cc.media_controller.status
    assert fleet.control(TV, cast_id, "pause")["done"] is True
    assert fleet.control(TV, cast_id, "play")["done"] is True
    assert [c["type"] for c in sent] == ["PAUSE", "PLAY"]
    out = fleet.control(TV, cast_id, "jump", 30)
    assert out["done"] is True and out["player"]["duration"] == 600.0
    st.adjusted_current_time = 130.0
    fleet.control(TV, cast_id, "jump", -500)
    # Never past the very end: the video would end, and the box would quit the app.
    fleet.control(TV, cast_id, "seek", 9999)
    assert _seeks(sent) == [
        (130.0, "PLAYBACK_START"),
        (0.0, "PLAYBACK_START"),
        (595.0, "PLAYBACK_START"),
    ]
    assert fleet.control(TV, cast_id, "mute")["done"] is True
    assert cc.status.volume_muted is True
    fleet.control(TV, cast_id, "unmute")
    assert cc.status.volume_muted is False


def test_a_paused_video_stays_paused_through_a_seek() -> None:
    fleet, cc = _fleet_with_tv()
    cast_id = _youtube_up(fleet, cc)
    cc.media_controller.status.player_state = "PAUSED"
    fleet.control(TV, cast_id, "jump", -10)
    assert _seeks(cc.media_controller.sent) == [(90.0, "PLAYBACK_PAUSE")]


def test_a_jump_needs_to_know_where_it_is_and_never_goes_backwards() -> None:
    fleet, cc = _fleet_with_tv()
    cast_id = _youtube_up(fleet, cc)
    st = cc.media_controller.status
    st.adjusted_current_time = 598.0
    # Ahead 30 s at 9:58 of 10:00 would land at the 9:55 cap: it stays put.
    assert fleet.control(TV, cast_id, "jump", 30)["done"] is True
    st.adjusted_current_time = None
    assert fleet.control(TV, cast_id, "jump", 30)["why"] == "cant_seek"
    # A seek to a time needs no position.
    fleet.control(TV, cast_id, "seek", 60)
    assert _seeks(cc.media_controller.sent) == [(60.0, "PLAYBACK_START")]


def _youtube_live(fleet: Any, cc: Any) -> str:
    """Our 24/7 live stream as the Big TV's YouTube app reported it (2026-12-25): a
    place 353 h in, a duration fixed an hour past where it started."""
    cast_id = _youtube_up(fleet, cc)
    st = cc.media_controller.status
    st.adjusted_current_time, st.duration = 1272853.0, 1276453.0
    return cast_id


def test_a_live_streams_edge_runs_on_from_where_it_was_first_seen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _fleet_with_tv()
    _youtube_live(fleet, cc)
    tv, st = fleet._tvs[TV], cc.media_controller.status
    clock = [1000.0]
    monkeypatch.setattr(tvs.time, "monotonic", lambda: clock[0])
    r = tvs.reading(tv)
    assert (r.live, r.live_end, r.live_start) == (True, 1272853.0, 1272853.0 - 3600)
    # Paused for two minutes: live went on without it.
    clock[0] += 120
    r = tvs.reading(tv)
    assert r.live_end == 1272973.0 and r.media_position == 1272853.0
    # A place past the pinned edge moves the pin up to it, never past live.
    st.adjusted_current_time = 1273100.0
    assert tvs.reading(tv).live_end == 1273100.0
    # Another video is pinned afresh.
    st.content_id, st.adjusted_current_time = "otherVideo1", 1273000.0
    assert tvs.reading(tv).live_end == 1273000.0


def test_a_live_stream_is_known_by_its_stream_type_or_its_length() -> None:
    fleet, cc = _fleet_with_tv()
    _youtube_up(fleet, cc)
    tv, st = fleet._tvs[TV], cc.media_controller.status
    assert tvs.reading(tv).live is False
    st.stream_type = "LIVE"
    r = tvs.reading(tv)
    assert r.live is True and r.stream_type == "LIVE" and r.live_start == 0.0
    st.stream_type = "BUFFERED"
    st.adjusted_current_time = tvs.LIVE_TELL_S + 1.0
    assert tvs.reading(tv).live is True
    st.adjusted_current_time = None
    assert tvs.reading(tv).live is False


def test_a_young_youtube_stream_is_known_by_its_duration_set_an_hour_ahead() -> None:
    fleet, cc = _fleet_with_tv()
    _youtube_up(fleet, cc)
    tv, st = fleet._tvs[TV], cc.media_controller.status
    # Two hours into a stream: under the 12 h tell, but loaded with the app's lookahead.
    st.content_id = "youngStream"
    st.adjusted_current_time, st.duration = 7200.0, 10800.0
    assert tvs.reading(tv).live is True
    # And it stays live once judged, as the place runs on.
    st.adjusted_current_time = 7300.0
    assert tvs.reading(tv).live is True


def test_a_video_that_passes_an_hour_from_its_end_is_not_live() -> None:
    fleet, cc = _fleet_with_tv()
    _youtube_up(fleet, cc)
    tv, st = fleet._tvs[TV], cc.media_controller.status
    st.duration = 7200.0
    assert tvs.reading(tv).live is False
    st.adjusted_current_time = 3600.0
    assert tvs.reading(tv).live is False
    # pychromecast's run-on place past the end, with the TV's own last place inside it:
    # a status left at PLAYING by a dropped connection, not a stream.
    st.current_time, st.adjusted_current_time = 7190.0, 7300.0
    assert tvs.reading(tv).live is False
    # A place the TV itself puts well past its duration is a stream outrunning it.
    st.current_time = 7300.0
    assert tvs.reading(tv).live is True
    # A new cast is pinned and judged afresh.
    tv.casting, cc.status.app_id, st.player_state = None, None, None
    fleet.cast(TV, "http://x/1.png", 30, "One")
    assert tv.live_mark is None and tv.live_judged is None


def test_a_first_status_with_no_duration_leaves_the_young_stream_tell_unspent() -> None:
    fleet, cc = _fleet_with_tv()
    _youtube_up(fleet, cc)
    tv, st = fleet._tvs[TV], cc.media_controller.status
    st.content_id = "youngStream"
    st.adjusted_current_time, st.duration = 0.0, None
    assert tvs.reading(tv).live is False
    st.adjusted_current_time, st.duration = 7200.0, 10800.0
    assert tvs.reading(tv).live is True


def test_a_camera_is_live_with_nothing_to_rewind() -> None:
    fleet, cc = _fleet_with_tv()
    _youtube_up(fleet, cc)
    tv, st = fleet._tvs[TV], cc.media_controller.status
    cc.status.app_id = tvs.APP_MEDIA_RECEIVER
    st.stream_type, st.adjusted_current_time, st.duration = "LIVE", 42.0, None
    r = tvs.reading(tv)
    assert (r.live, r.live_start, r.live_end) == (True, 42.0, 42.0)


def test_a_stream_that_restarts_from_its_own_start_is_judged_afresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _fleet_with_tv()
    _youtube_live(fleet, cc)
    tv, st = fleet._tvs[TV], cc.media_controller.status
    monkeypatch.setattr(tvs.time, "monotonic", lambda: 1000.0)
    assert tvs.reading(tv).live is True
    # The stream ended and the same id plays as a video from its start.
    st.adjusted_current_time, st.duration = 30.0, 1276453.0
    assert tvs.reading(tv).live is False
    assert tv.live_mark is None


def test_a_live_streams_end_is_live_not_its_duration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _fleet_with_tv()
    cast_id = _youtube_live(fleet, cc)
    st = cc.media_controller.status
    clock = [1000.0]
    monkeypatch.setattr(tvs.time, "monotonic", lambda: clock[0])
    tvs.reading(fleet._tvs[TV])
    # Caught up: ahead 30 s stays put.
    assert fleet.control(TV, cast_id, "jump", 30)["done"] is True
    assert _seeks(cc.media_controller.sent) == []
    # An hour and a half on, past the frozen duration: back a minute, then to live.
    clock[0] += 5400
    st.adjusted_current_time = 1272853.0 + 5400 - 600
    out = fleet.control(TV, cast_id, "jump", -60)
    assert out["player"]["live"] is True
    fleet.control(TV, cast_id, "jump", 3600)
    assert _seeks(cc.media_controller.sent) == [
        (1272853.0 + 5400 - 660, "PLAYBACK_START"),
        (1272853.0 + 5400, "PLAYBACK_START"),
    ]


def test_the_remote_touches_nothing_it_does_not_own() -> None:
    fleet, cc = _fleet_with_tv()
    cast_id = _youtube_up(fleet, cc)
    sent = cc.media_controller.sent
    assert fleet.control(TV, "other", "pause")["why"] == "not_ours"
    st = cc.media_controller.status
    st.supports_seek = False
    assert fleet.control(TV, cast_id, "seek", 10)["why"] == "cant_seek"
    st.supports_pause = False
    assert fleet.control(TV, cast_id, "pause")["why"] == "cant_pause"
    # The video ended and somebody is browsing YouTube's home: hands off.
    st.player_state = "IDLE"
    assert fleet.control(TV, cast_id, "play")["why"] == "not_ours"
    st.player_state = "PLAYING"
    cc.status.volume_control_type = "fixed"
    assert fleet.control(TV, cast_id, "mute")["why"] == "fixed"
    assert sent == []
    with pytest.raises(ValueError):
        fleet.control(TV, cast_id, "eject")


def test_a_remote_button_the_tv_never_answered_or_refused_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc = _fleet_with_tv()
    cast_id = _youtube_up(fleet, cc)
    cc.answer = {"type": "INVALID_REQUEST", "reason": "INVALID_MEDIA_SESSION_ID"}
    assert fleet.control(TV, cast_id, "pause")["why"] == "refused"
    cc.answer = {"type": "INVALID_PLAYER_STATE"}
    assert fleet.control(TV, cast_id, "play")["why"] == "refused"
    cc.answer = None
    monkeypatch.setattr(tvs, "CONTROL_ANSWER_S", 0.05)
    assert fleet.control(TV, cast_id, "pause")["why"] == "no_answer"


def _clip_files(clips: Any) -> list[Path]:
    return sorted(p for p in clips._root.iterdir() if p.suffix == ".mp4")


def test_a_stopped_clip_frees_its_disk_at_once() -> None:
    """A clip can be gigabytes, held until its own end: a stop gives the disk back."""
    (code, _, _), fleet, clips = _play()
    assert code == 202 and len(_clip_files(clips)) == 1
    stop = json.dumps({"cast_id": "c1"}).encode()
    out = server.route(
        "POST",
        f"/tvs/{TV}/stop",
        AUTH,
        stop,
        fleet,
        server.Frames(),
        token=lambda: b"tok",
        clips=clips,
    )
    assert out[0] == 200 and _clip_files(clips) == []


def test_a_clip_put_in_anothers_place_frees_the_one_it_replaced() -> None:
    import io

    class Replaces(FakeFleet):
        def cast(self, *a: Any, **k: Any) -> dict[str, Any]:
            out = super().cast(*a, **k)
            if len(self.casts) == 2:
                return {**out, "cast_id": "c2", "replaced": "c1"}
            return out

    fleet, clips = Replaces(), media.Media(Path(__import__("tempfile").mkdtemp()))
    for replace in ("", "&replace=1"):
        reply = server.play(
            f"/tvs/{TV}/play?seconds=40&title=S{replace}",
            AUTH,
            len(MP4),
            io.BytesIO(MP4),
            fleet,
            clips,
            token=lambda: b"tok",
            address_for=lambda host: "192.168.1.10",
            frames=server.Frames(),
        )
        assert reply[0] == 202
    (left,) = _clip_files(clips)
    assert fleet.casts[1][1].endswith(left.name)


def test_a_full_store_reads_off_the_upload_before_it_answers(tmp_path: Path) -> None:
    """Answered before the body is read, a streamed upload is cut mid-write and the api
    can only call the sidecar unreachable; read off, the api hears the 507."""
    import io

    root = tmp_path / "clips"
    clips = media.Media(root, max_total=len(MP4))
    clips.receive(io.BytesIO(MP4), len(MP4), ttl_s=60)
    body = io.BytesIO(MP4)
    reply = server.play(
        f"/tvs/{TV}/play?seconds=40&title=S",
        AUTH,
        len(MP4),
        body,
        FakeFleet(),
        clips,
        token=lambda: b"tok",
    )
    assert reply[0] == 507 and body.tell() == len(MP4)


# ---- a clip on a loop (2026-12-29) ---------------------------------------------------
# On the box, a song video was meant to loop on the Parents' TV: a reminder recast it
# each time it ended, and the TV, still reading "playing" on its last frame, refused.


def test_the_play_route_passes_loop_and_a_loops_ceiling_only_when_asked() -> None:
    fleet = FakeFleet()
    _play(f"/tvs/{TV}/play?seconds=90000&title=S&loop=1", fleet=fleet)
    _play(f"/tvs/{TV}/play?seconds=90000&title=S", fleet=fleet)
    assert fleet.clip_loops == [True, False]
    assert [c[2] for c in fleet.casts] == [gate.MAX_LOOP_S, gate.MAX_MEDIA_S]


def test_a_clip_cast_to_loop_can_be_looped_and_unlooped_from_the_remote() -> None:
    fleet, cc = _fleet_with_tv()
    out = fleet.cast(
        TV, "http://x/1.mp4", 600, "Song", "video/mp4", long=True, loop=True
    )
    tv = fleet._tvs[TV]
    cc.media_controller.status.player_state = "PLAYING"
    assert tv.loop == out["cast_id"] and tv.loopable == out["cast_id"]
    r = tvs.reading(tv)
    assert r.looping is True and r.can_loop is True
    assert (
        fleet.control(TV, out["cast_id"], "unloop")["done"] is True and tv.loop is None
    )
    assert fleet.control(TV, out["cast_id"], "loop")["done"] is True
    assert tv.loop == out["cast_id"]


def test_a_still_or_a_clip_not_cast_to_loop_never_loops() -> None:
    fleet, cc = _fleet_with_tv()
    still = fleet.cast(TV, "http://x/1.png", 30, "One", loop=True)
    tv = fleet._tvs[TV]
    assert tv.loop is None and tv.loopable is None
    cc.media_controller.status.player_state = "PLAYING"
    assert fleet.control(TV, still["cast_id"], "loop")["why"] == "cant_loop"
    clip = fleet.cast(
        TV, "http://x/2.mp4", 60, "Clip", "video/mp4", long=True, replace=True
    )
    assert fleet.control(TV, clip["cast_id"], "loop")["why"] == "cant_loop"


def _clip_looped(
    monkeypatch: pytest.MonkeyPatch, states: list[Any], loop: bool = True
) -> tuple[Any, Any, list[float]]:
    """A looping clip's run to its ceiling: the player reads `states` one look at a
    time (a string is the player state; a number is where it is, in a 120 s clip)."""
    timers: list[dict[str, Any]] = []

    def thread(**kw: Any) -> SimpleThread:
        timers.append(kw)
        return SimpleThread()

    monkeypatch.setattr(tvs.threading, "Thread", thread)
    fleet, cc = _fleet_with_tv()
    fleet.cast(TV, "http://x/1.mp4", 300, "Song", "video/mp4", long=True, loop=loop)
    st = cc.media_controller.status
    st.duration, st.adjusted_current_time, st.player_state = 120.0, 10.0, "PLAYING"
    sent: list[dict[str, Any]] = []
    cc.media_controller.sent = sent

    def send(command: dict[str, Any], callback: Any) -> None:
        sent.append(command)
        callback(True, {"type": "MEDIA_STATUS"})

    cc.media_controller._send_command = send
    looks = iter(states)
    slept: list[float] = []

    tv = fleet._tvs[TV]

    def sleep(s: float) -> None:
        slept.append(s)
        look = next(looks, "PLAYING")
        tv.connected = look != "BLIP"
        if isinstance(look, float):
            st.player_state, st.adjusted_current_time = "PLAYING", look
        elif look == "BLIP":
            # A Wi-Fi drop, as pychromecast leaves it: an empty media status, no app.
            st.player_state, st.content_id = None, None
        else:
            st.player_state, st.content_id = look, "http://x/1.mp4"

    clock = iter(range(1, 10**6, 3))
    monkeypatch.setattr(tvs.time, "sleep", sleep)
    monkeypatch.setattr(tvs.time, "time", lambda: float(next(clock)))
    run = next(t for t in timers if t.get("name") == "cast-notice")
    run["target"](*run["args"])
    return fleet, cc, slept


def test_a_looping_clip_that_ends_is_played_again_not_left_on_its_last_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc, slept = _clip_looped(monkeypatch, ["PLAYING", "PLAYING", "IDLE", "IDLE"])
    # Once for the cast, once more when it ended; quit only at its ceiling.
    assert [u for u, _ in cc.played] == ["http://x/1.mp4", "http://x/1.mp4"]
    assert cc.quits == 1
    # Its first look is the resend check; then every few seconds, never its length.
    assert slept[0] == tvs.RESEND_AFTER_S and max(slept[1:]) <= tvs.YOUTUBE_LOOP_POLL_S
    looped = [e for e in fleet.history(TV) if e.get("event") == "notice_looped"]
    assert [e["how"] for e in looped] == ["again"]


def test_a_looping_clip_is_seeked_to_its_start_just_short_of_its_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fleet, cc, _ = _clip_looped(monkeypatch, ["PLAYING", 118.0])
    assert _seeks(cc.media_controller.sent)[0] == (0, "PLAYBACK_START")
    assert any(e.get("event") == "notice_looped" for e in fleet.history(TV))


def test_a_clip_whose_loop_was_turned_off_ends_and_is_quit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timers: list[dict[str, Any]] = []
    monkeypatch.setattr(
        tvs.threading, "Thread", lambda **kw: timers.append(kw) or SimpleThread()
    )
    fleet, cc = _fleet_with_tv()
    out = fleet.cast(
        TV, "http://x/1.mp4", 300, "Song", "video/mp4", long=True, loop=True
    )
    st = cc.media_controller.status
    st.player_state = "PLAYING"
    fleet.control(TV, out["cast_id"], "unloop")
    looks = iter(["PLAYING", "IDLE", "IDLE"])
    monkeypatch.setattr(
        tvs.time, "sleep", lambda _s: setattr(st, "player_state", next(looks, "IDLE"))
    )
    run = next(t for t in timers if t.get("name") == "cast-notice")
    run["target"](*run["args"])
    assert len(cc.played) == 1 and cc.quits == 1
    quit_ = [e for e in fleet.history(TV) if e.get("event") == "notice_quit"]
    assert quit_[0]["ended"] is True


def test_a_wifi_blip_never_ends_a_looping_clips_watch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    states = ["PLAYING", "BLIP", "BLIP", "PLAYING", "IDLE", "IDLE"]
    fleet, cc, _ = _clip_looped(monkeypatch, states)
    assert len(cc.played) == 2 and cc.quits == 1
    assert not any(e.get("event") == "notice_left" for e in fleet.history(TV))


def test_a_looping_clips_file_goes_when_its_run_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ended: list[str] = []
    real = tvs.Fleet.__init__

    def init(self: Any) -> None:
        real(self)
        self.on_clip_end = ended.append

    monkeypatch.setattr(tvs.Fleet, "__init__", init)
    fleet, _, _ = _clip_looped(monkeypatch, ["PLAYING"])
    assert ended == [fleet._tvs[TV].loopable]
