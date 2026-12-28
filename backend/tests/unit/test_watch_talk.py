"""The watch's voice route (api/watch_talk.py), with the chat, Parakeet and Kokoro faked.

What is pinned: only an enrolled device on the owner site reaches it, and only with raw 16 kHz
PCM no web page can send; the answer is the desk panel's JT2 stream; a talk is kept under its
id so a turn on a new connection carries it on, bound to the device that began it and to its
limits; each turn runs as jerv light with the owner's own words and the talk's history from
the Watch chat; the box's background work is held while a talk is on; and revoking the watch
ends its stream."""

from __future__ import annotations

import asyncio
import struct
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.api import client_ip, endpoint, panel_agent, panel_stream, watch_talk
from jbrain.auth.service import PrincipalInfo
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore
from tests.unit.test_owner_devices import PHONE, PROXY, FakeOwnerDeviceRepo, _site

_DB = "postgresql+asyncpg://nobody@localhost:1/none"
WATCH = "e" * 64
PCM = "audio/L16;rate=16000;channels=1"
SPEECH = b"\x10\x00" * 16000  # half a second


def parse(body: bytes) -> list[tuple[int, bytes]]:
    assert body[:3] == b"JT2"
    out, i = [], 3
    while i < len(body):
        kind, n = struct.unpack_from("<BH", body, i)
        out.append((kind, body[i + 3 : i + 3 + n]))
        i += 3 + n
    return out


class _Hanging:
    """A live turn that never ends, for a stream the guard has to cut."""

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None

    @property
    def task(self) -> asyncio.Task[None]:
        if self._task is None:
            self._task = asyncio.ensure_future(asyncio.sleep(3600))
        return self._task

    async def stream(self, after: int = 0) -> AsyncIterator[bytes]:
        await asyncio.sleep(3600)
        yield b""


@pytest.fixture
def box(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    auth = FakeAuthRepo()
    devices = FakeOwnerDeviceRepo(auth=auth)
    watch_id = devices.add(WATCH, "Pixel Watch")
    phone_id = devices.add(PHONE)
    store = FakeSettingsStore()
    seen = SimpleNamespace(
        bodies=[],
        history_floors=[],
        heard="what time is it",
        answer="It's four o'clock.",
        live=None,
        devices=devices,
        store=store,
        watch_id=watch_id,
        phone_id=phone_id,
    )

    async def owner_principal(maker: Any, label: str) -> PrincipalInfo:
        return PrincipalInfo(id="owner-1", kind="owner", label=label)

    async def chat_turn(request: Any, owner: PrincipalInfo, body: Any) -> panel_agent.Started:
        seen.bodies.append(body)
        started = panel_agent.Started(
            SessionContext(principal_id=owner.id, principal_kind="owner"),
            body.session_id,
            asyncio.get_running_loop().time(),
        )
        if seen.live is not None:
            started.live = seen.live
        else:
            started.early = started.answer(seen.answer, "end_turn")
        return started

    async def watch_chat(request: Any, owner: SessionContext) -> str:
        return "watch-chat"

    async def newest_seq(request: Any, owner: SessionContext, session_id: str) -> int:
        return 41

    async def history(
        request: Any, owner: SessionContext, session_id: str, floor: int
    ) -> list[tuple[str, str]]:
        seen.history_floors.append(floor)
        return [("user", "is it raining"), ("assistant", "No, it's dry.")]

    async def transcribe(settings: Any, audio: bytes) -> str:
        return seen.heard

    async def speech(settings: Any, words: str, budget: int, voice: Any = None) -> bytes:
        return b"\x01\x00" * 50

    async def voice(store: Any, owner: SessionContext) -> panel_agent.Voice:
        return panel_agent.Voice(params={"voice": "af_heart"}, lexicon={})

    monkeypatch.setattr(panel_agent, "owner_principal", owner_principal)
    monkeypatch.setattr(panel_agent, "chat_turn", chat_turn)
    monkeypatch.setattr(panel_agent, "owner_voice", voice)
    monkeypatch.setattr(watch_talk, "watch_chat", watch_chat)
    monkeypatch.setattr(watch_talk, "_newest_seq", newest_seq)
    monkeypatch.setattr(watch_talk, "talk_history", history)
    monkeypatch.setattr(endpoint, "panel_transcribe", transcribe)
    monkeypatch.setattr(endpoint, "panel_speech", speech)

    app = create_app(Settings(secure_cookies=False, database_url=_DB))
    with client_ip.pinned(proxy=(PROXY,)), TestClient(app, client=(PROXY, 50000)) as c:
        app.state.auth_repo = auth
        app.state.owner_device_repo = devices
        app.state.settings_store = store
        app.state.ws_reauth_interval_s = 0.05
        seen.client = c
        seen.app = app
        yield seen


def _talk(box: SimpleNamespace, talk: str = "", key: str = WATCH, **headers: str) -> Any:
    return box.client.post(
        f"/api/watch/talk?talk={talk}",
        content=SPEECH,
        headers={**_site(key), "content-type": PCM, **headers},
    )


# ---- who may talk --------------------------------------------------------------------------


def test_only_an_enrolled_device_on_the_owner_site_reaches_it(box: SimpleNamespace) -> None:
    # Off the owner site there is no device in the scope, whatever else the request carries.
    off_site = box.client.post("/api/watch/talk", content=SPEECH, headers={"content-type": PCM})
    assert off_site.status_code == 403
    assert _talk(box, key="c" * 64).status_code == 403  # an unknown key never gets past the guard
    box.devices.add("d" * 64, confirmed=False)
    assert _talk(box, key="d" * 64).status_code == 403  # nor does a device not yet confirmed
    assert box.bodies == []


def test_a_web_page_cannot_send_it(box: SimpleNamespace) -> None:
    """The phone's key rides its WebView's requests, so a page is refused by what every page
    sends and what no page can send without a preflight."""
    assert _talk(box, **{"content-type": "application/octet-stream"}).status_code == 415
    assert _talk(box, **{"content-type": "audio/L16;rate=48000"}).status_code == 415
    assert _talk(box, origin="https://evil.example").status_code == 403
    assert _talk(box, **{"sec-fetch-site": "cross-site"}).status_code == 403
    assert box.bodies == []


def test_too_much_speech_and_none_are_refused(box: SimpleNamespace) -> None:
    long = b"\x00" * (watch_talk.UTTERANCE_MAX + 2)
    headers = {**_site(WATCH), "content-type": PCM}
    assert box.client.post("/api/watch/talk", content=long, headers=headers).status_code == 413
    assert box.client.post("/api/watch/talk", content=b"", headers=headers).status_code == 400
    assert box.bodies == [] and watch_talk.talks_of(box.app).talks == {}


# ---- the turn ------------------------------------------------------------------------------


def test_a_turn_is_the_desk_panel_s_stream_from_jerv_light(box: SimpleNamespace) -> None:
    resp = _talk(box)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/x-jpanel-turn"
    assert resp.headers["x-talk-resumed"] == "0" and resp.headers["x-talk-id"]
    recs = parse(resp.content)
    kinds = [k for k, _ in recs]
    assert recs[0] == (panel_stream.HEARD, b"what time is it")
    answer = next(p for k, p in recs if k == panel_stream.ANSWER)
    assert answer == bytes([panel_stream.ANSWER_SPEECH]) + b"It's four o'clock."
    assert panel_stream.SPOKEN in kinds and panel_stream.PCM in kinds
    assert recs[-1] == (panel_stream.END, bytes([panel_stream.END_OK]))
    (body,) = box.bodies
    # The owner's words are the message, so the hand-off records them as his.
    assert body.message == "what time is it" and body.spoken and body.session_id == "watch-chat"
    assert [(m.role, m.content) for m in body.history] == [
        ("user", "is it raining"),
        ("assistant", "No, it's dry."),
    ]


def test_voice_off_sends_only_the_words(box: SimpleNamespace) -> None:
    resp = box.client.post(
        "/api/watch/talk?voice=false",
        content=SPEECH,
        headers={**_site(WATCH), "content-type": PCM},
    )
    assert panel_stream.PCM not in [k for k, _ in parse(resp.content)]


def test_nothing_heard_ends_plainly(box: SimpleNamespace) -> None:
    box.heard = ""
    assert parse(_talk(box).content) == [(panel_stream.END, bytes([panel_stream.END_NOTHING]))]
    assert box.bodies == []


# ---- the talk ------------------------------------------------------------------------------


def test_a_turn_on_a_new_connection_carries_the_talk_on(box: SimpleNamespace) -> None:
    first = _talk(box)
    talk = first.headers["x-talk-id"]
    again = _talk(box, talk)
    assert again.headers["x-talk-id"] == talk and again.headers["x-talk-resumed"] == "1"
    # Both turns read the talk's history from the same place in the Watch chat.
    assert box.history_floors == [41, 41]


def test_a_talk_belongs_to_the_device_that_began_it(box: SimpleNamespace) -> None:
    talk = _talk(box).headers["x-talk-id"]
    other = _talk(box, talk, key=PHONE)
    assert other.status_code == 200 and other.headers["x-talk-id"] != talk
    assert other.headers["x-talk-resumed"] == "0"
    # Another device's DELETE does not end it either.
    box.client.delete(f"/api/watch/talk/{talk}", headers=_site(PHONE))
    assert talk in watch_talk.talks_of(box.app).talks


def test_an_unknown_talk_begins_a_new_one(box: SimpleNamespace) -> None:
    resp = _talk(box, "never-was")
    assert resp.status_code == 200 and resp.headers["x-talk-id"] != "never-was"


def test_a_talk_past_its_length_is_over(box: SimpleNamespace) -> None:
    talk = _talk(box).headers["x-talk-id"]
    watch_talk.talks_of(box.app).talks[talk].started -= watch_talk.TALK_MAX_S + 1
    assert _talk(box, talk).status_code == 410
    assert talk not in watch_talk.talks_of(box.app).talks


def test_the_box_holds_only_so_many_talks(box: SimpleNamespace) -> None:
    talks = watch_talk.talks_of(box.app)
    for i in range(watch_talk.MAX_TALKS):
        talks.open(f"other-{i}", 0.0 + 10**9)
    for t in talks.talks.values():
        t.last = 10**12  # never idle in this test
    assert _talk(box).status_code == 429


def test_talks_idle_out_but_not_while_a_turn_streams() -> None:
    talks = watch_talk.Talks()
    t = talks.open("w", 0.0)
    t.streaming = 1
    talks.sweep(watch_talk.TALK_IDLE_S + 5)
    assert t.id in talks.talks
    t.streaming = 0
    assert talks.resume(t.id, "w", watch_talk.TALK_IDLE_S - 1) is t
    assert talks.resume(t.id, "w", watch_talk.TALK_IDLE_S + 1) is None


def test_a_device_has_one_talk(box: SimpleNamespace) -> None:
    talks = watch_talk.Talks()
    first = talks.open("w", 0.0)
    second = talks.open("w", 1.0)
    assert list(talks.talks) == [second.id] and first.id != second.id


# ---- the box's background work ---------------------------------------------------------------


def test_a_talk_holds_background_work_until_it_ends(box: SimpleNamespace) -> None:
    talk = _talk(box).headers["x-talk-id"]
    _talk(box, talk)  # close behind the first: no second stamp
    assert box.store.values["voice_awake_marks"] == [True]
    assert box.client.delete(f"/api/watch/talk/{talk}", headers=_site(WATCH)).status_code == 204
    assert box.store.values["voice_awake_marks"] == [True, False]
    assert watch_talk.talks_of(box.app).talks == {}


def test_revoking_the_watch_ends_its_stream(
    box: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Driven as ASGI, because the test client hands back a response only once it is whole.
    The owner-site guard holds the check while the turn streams, so the revoke ends it."""
    monkeypatch.setattr(watch_talk, "TURN_CAP_S", 30.0)
    box.live = _Hanging()
    headers = {**_site(WATCH), "content-type": PCM}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/api/watch/talk",
        "raw_path": b"/api/watch/talk",
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": (PROXY, 50000),
        "server": ("box", 8443),
    }
    sent: list[dict[str, Any]] = []
    first_body = asyncio.Event()

    async def go() -> None:
        uploaded = False

        async def receive() -> dict[str, Any]:
            nonlocal uploaded
            if not uploaded:
                uploaded = True
                return {"type": "http.request", "body": SPEECH, "more_body": False}
            await asyncio.Event().wait()
            raise AssertionError

        async def send(message: dict[str, Any]) -> None:
            sent.append(message)
            if message["type"] == "http.response.body" and message.get("body"):
                first_body.set()

        with client_ip.pinned(proxy=(PROXY,)):
            task = asyncio.ensure_future(box.app(scope, receive, send))
            await asyncio.wait_for(first_body.wait(), 5)
            await box.devices.revoke(SessionContext(), box.watch_id)
            await asyncio.wait_for(task, 5)

    asyncio.run(go())
    assert sent[0]["status"] == 200
    got = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert panel_stream.END not in [k for k, _ in parse(got)], "cut off, never answered"


def test_a_reminder_the_reply_set_comes_as_a_chip_before_the_answer(
    box: SimpleNamespace,
) -> None:
    from datetime import UTC, datetime

    from jbrain.agent.reply_fields import SetReminder
    from tests.unit.test_panel_stream import _acc, _Live

    at = datetime(2026, 12, 23, 23, 0, tzinfo=UTC)
    live = _Live([], _acc("Okay, I'll remind you at 6 PM."))
    live.reminders_set = [SetReminder("r1", at, "call Mum", "6:00 PM · call Mum")]  # type: ignore[attr-defined]
    box.live = live
    recs = parse(_talk(box).content)
    kinds = [k for k, _ in recs]
    chip = next(p for k, p in recs if k == panel_stream.REMINDER)
    assert struct.unpack("<Q", chip[:8])[0] == int(at.timestamp())
    assert chip[8:].decode() == "6:00 PM · call Mum"
    assert kinds.index(panel_stream.REMINDER) == kinds.index(panel_stream.ANSWER) - 1


# ---- the watch's report ----------------------------------------------------------------------


def test_the_watch_reports_a_talk_as_numbers_only(
    box: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(watch_talk.log, "info", lambda event, **kw: logged.append(kw))
    sent = box.client.post(
        "/api/watch/talk/report?began=5&short=3&peak=812&played_ms=0&why=quiet"
        "&heard=hello&volume=-1&floor=123456789",
        headers=_site(WATCH),
    )
    assert sent.status_code == 204
    # Nothing outside the known numbers is kept: no words, no negative, no runaway value.
    assert logged == [
        {
            "device": box.watch_id,
            "why": "quiet",
            "began": 5,
            "short": 3,
            "peak": 812,
            "played_ms": 0,
        }
    ]


def test_only_the_watch_can_report(box: SimpleNamespace) -> None:
    assert box.client.post("/api/watch/talk/report?began=1").status_code == 403
    page = box.client.post(
        "/api/watch/talk/report?began=1", headers={**_site(WATCH), "origin": "https://x"}
    )
    assert page.status_code == 403


def test_a_talk_s_first_turn_carries_where_it_began(box: SimpleNamespace) -> None:
    talk = _talk(box).headers["x-talk-id"]
    _talk(box, talk)
    first, second = box.bodies
    assert set(first._user_marker) == {"talk_began"}  # noqa: SLF001
    assert second._user_marker is None  # noqa: SLF001


def test_no_request_can_set_the_marker() -> None:
    from jbrain.api.agent import ChatRequest

    body = ChatRequest.model_validate(
        {"session_id": "s", "message": "hi", "_user_marker": {"talk_began": "x"}}
    )
    assert body._user_marker is None  # noqa: SLF001


def test_each_watch_turn_is_the_owners_own_voice(box: SimpleNamespace) -> None:
    """His enrolled watch, matched by the owner-device guard: the Food log takes its yes as his."""
    talk = _talk(box).headers["x-talk-id"]
    _talk(box, talk)
    assert all(b.spoken and b._owner_voice for b in box.bodies)  # noqa: SLF001


def test_no_request_can_claim_the_owners_voice() -> None:
    from jbrain.api.agent import ChatRequest

    body = ChatRequest.model_validate(
        {"session_id": "s", "message": "yes", "spoken": True, "_owner_voice": True}
    )
    assert body.spoken and body._owner_voice is False  # noqa: SLF001
