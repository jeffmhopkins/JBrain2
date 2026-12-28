"""The Coder desktop viewer's ticket and socket (CODER_SESSIONS_PLAN §5 C6b). A security path:
the viewer's frame is opaque and cookieless, so a one-time ticket minted by the owner's
session is its only credential: bound to one sid, to the minting token and device, short-lived
and redeemed once as the first message. The upstream is a desktop session's gateway `/vnc`
opened with a bounded `max_size` and `max_queue`, browser frames must be binary and under the
cap, and at most two viewers are open per session. Fakes for the upstream and auth."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jbrain.api import ws_reauth
from jbrain.api.deps import owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.coder import vnc_bridge
from jbrain.coder.secrets import relay_secret
from tests.unit.test_coder_pty import Browser, Upstream
from tests.unit.test_coder_sessions import GW_IP, KEY, OWNER, FakeRepo, _row, make_deps

SID = "abcdefghijk"
URL = f"/api/coder/sessions/{SID}/vnc"


def _desktop(state: str = "running", **kw: Any) -> Any:
    return replace(_row(state), gateway_ip=GW_IP, desktop=True, **kw)


# --- the ticket store ---------------------------------------------------------------------


def test_a_ticket_is_redeemed_once_for_its_own_session() -> None:
    tickets = vnc_bridge.Tickets()
    t = tickets.mint(SID, OWNER, "tok", "dev")
    assert tickets.redeem(t, "zzzzzzzzzzz") is None
    t = tickets.mint(SID, OWNER, "tok", "dev")
    found = tickets.redeem(t, SID)
    assert found is not None and (found.owner_id, found.token, found.device) == (
        OWNER,
        "tok",
        "dev",
    )
    assert tickets.redeem(t, SID) is None
    assert tickets.redeem("", SID) is None
    assert tickets.redeem("x" * (vnc_bridge.TICKET_CHARS + 1), SID) is None
    # Only digests are kept.
    t = tickets.mint(SID, OWNER, "tok", None)
    assert t not in repr(tickets.__dict__)


def test_a_ticket_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(vnc_bridge.time, "monotonic", lambda: now[0])
    tickets = vnc_bridge.Tickets()
    t = tickets.mint(SID, OWNER, "tok", None)
    now[0] += vnc_bridge.TICKET_TTL_S
    assert tickets.redeem(t, SID) is None
    # An expired one is pruned by the next mint.
    tickets.mint(SID, OWNER, "tok", None)
    assert len(tickets._by_digest) == 1


def test_a_session_keeps_only_its_newest_tickets() -> None:
    tickets = vnc_bridge.Tickets()
    minted = [tickets.mint(SID, OWNER, "tok", None) for _ in range(vnc_bridge.MAX_TICKETS + 2)]
    other = tickets.mint("zzzzzzzzzzz", OWNER, "tok", None)
    assert [tickets.redeem(t, SID) is not None for t in minted[:2]] == [False, False]
    assert all(tickets.redeem(t, SID) is not None for t in minted[2:])
    assert tickets.redeem(other, "zzzzzzzzzzz") is not None


# --- the bridge -----------------------------------------------------------------------------


async def _noop() -> None:
    return None


async def test_bytes_pass_both_ways_and_input_counts_as_activity() -> None:
    touched: list[int] = []

    async def on_input() -> None:
        touched.append(1)

    browser = Browser(
        [
            {"type": "websocket.receive", "bytes": b"\x03\x01"},
            {"type": "websocket.receive"},
            {"type": "websocket.disconnect"},
        ]
    )
    up = Upstream([b"RFB 003.008\n"], hang=True)
    await vnc_bridge.bridge(browser, up, on_input)
    assert up.got == [b"\x03\x01"] and touched == [1]
    assert browser.sent == [b"RFB 003.008\n"]


async def test_a_text_frame_either_way_is_refused() -> None:
    up = Upstream(hang=True)
    with pytest.raises(vnc_bridge.FrameRefused) as info:
        await vnc_bridge.bridge(Browser([{"type": "websocket.receive", "text": "x"}]), up, _noop)
    assert info.value.code == 1003 and up.got == []
    browser = Browser([])
    with pytest.raises(vnc_bridge.FrameRefused) as info:
        await vnc_bridge.bridge(browser, Upstream(["text"], hang=True), _noop)
    assert info.value.code == 1003 and browser.sent == []


async def test_an_oversized_frame_is_refused() -> None:
    up = Upstream(hang=True)
    big = {"type": "websocket.receive", "bytes": b"x" * (vnc_bridge.MAX_FRAME + 1)}
    with pytest.raises(vnc_bridge.FrameRefused) as info:
        await vnc_bridge.bridge(Browser([big]), up, _noop)
    assert info.value.code == 1009 and up.got == []


async def test_the_upstream_ending_ends_the_bridge() -> None:
    browser = Browser([])
    await vnc_bridge.bridge(browser, Upstream([b"bye"]), _noop)
    assert browser.sent == [b"bye"]


# --- the routes -----------------------------------------------------------------------------


class Connect:
    def __init__(self, behaviour: str = "ok") -> None:
        self.behaviour = behaviour
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, url: str, **kw: Any) -> Any:
        self.calls.append((url, kw))
        outer = self

        @contextlib.asynccontextmanager
        async def ctx() -> AsyncIterator[Upstream]:
            if outer.behaviour == "fail":
                raise OSError("refused")
            if outer.behaviour == "text":
                yield Upstream(["text"], hang=True)
                return
            yield Upstream([b"RFB 003.008\n"], hang=outer.behaviour == "hang")

        return ctx()


class Rig:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        repo: FakeRepo | None = None,
        connect: Connect | None = None,
        origin_ok: bool = True,
        wired: bool = True,
    ) -> None:
        self.app = FastAPI()
        self.app.include_router(vnc_bridge.router, prefix="/api")
        self.app.state.settings = SimpleNamespace()
        self.app.state.auth_repo = object()
        self.repo = repo or FakeRepo([_desktop(relay_generation=3)])
        self.deps = make_deps(repo=self.repo)
        if wired:
            self.app.state.coder_deps = self.deps
        self.connect = connect or Connect()
        # What the minting session authenticates as now (None: signed out).
        self.kind: str | None = "owner"
        self.principal_id = OWNER
        self.device: str | None = None
        self.seen: list[tuple[Any, Any]] = []
        self.revoked: list[Any] = []

        async def authenticate(
            repo: Any, token: Any, *, device: Any, internet: bool
        ) -> PrincipalInfo | None:
            self.seen.append((token, device))
            if self.kind is None:
                return None
            return PrincipalInfo(id=self.principal_id, kind=self.kind, label="x")

        async def until_revoked(ws: Any, auth: Any, work: Any) -> None:
            self.revoked.append(auth)
            await work

        self.app.dependency_overrides[owner_only] = lambda: PrincipalInfo(
            id=OWNER, kind="owner", label="x"
        )
        monkeypatch.setattr(vnc_bridge, "origin_allowed", lambda ws: origin_ok)
        monkeypatch.setattr(vnc_bridge.service, "authenticate", authenticate)
        monkeypatch.setattr(vnc_bridge, "session_token", lambda conn, s: "owner-token")
        monkeypatch.setattr(vnc_bridge, "device_key", lambda conn: self.device)
        # The viewer's handshake has no cookie: what SocketAuth would read off it is empty.
        monkeypatch.setattr(ws_reauth, "session_token", lambda conn, s: "")
        monkeypatch.setattr(ws_reauth, "device_key", lambda conn: None)
        monkeypatch.setattr(vnc_bridge, "run_until_revoked", until_revoked)
        monkeypatch.setattr(vnc_bridge.websockets, "connect", self.connect)
        self.client = TestClient(self.app)

    def ticket(self, sid: str = SID) -> str:
        response = self.client.post(f"/api/coder/sessions/{sid}/vnc-ticket")
        assert response.status_code == 200, response.text
        return response.json()["ticket"]

    def close_code(self, first: str | bytes | None, *, origin: str = "null") -> int:
        with (
            pytest.raises(WebSocketDisconnect) as info,
            self.client.websocket_connect(URL, headers={"origin": origin}) as ws,
        ):
            if isinstance(first, bytes):
                ws.send_bytes(first)
            elif first is not None:
                ws.send_text(first)
            ws.receive_bytes()
            ws.receive_bytes()
        return info.value.code


def test_a_ticket_opens_the_desktops_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch, connect=Connect("hang"))
    rig.device = "phone"
    ticket = rig.ticket()
    with rig.client.websocket_connect(URL, headers={"origin": "null"}) as ws:
        ws.send_text(ticket)
        assert ws.receive_bytes() == b"RFB 003.008\n"
        ws.send_bytes(b"\x03\x01")
    url, kw = rig.connect.calls[0]
    assert url == f"ws://{GW_IP}:8090/vnc"
    assert kw["additional_headers"] == {"X-Coder-Relay": relay_secret(KEY, SID, 3)}
    assert kw["max_size"] == vnc_bridge.MAX_FRAME and kw["max_queue"] == vnc_bridge.MAX_QUEUE
    # The minting session is what is checked, now and on every re-check.
    assert rig.seen == [("owner-token", "phone")]
    auth = rig.revoked[0]
    assert isinstance(auth, vnc_bridge.TicketAuth)
    assert (auth._token, auth._device) == ("owner-token", "phone")
    assert rig.repo.touched == [SID]
    assert vnc_bridge._open_of(rig.app) == {}


def test_a_ticket_works_once(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    ticket = rig.ticket()
    assert rig.close_code(ticket) == 1000
    assert rig.close_code(ticket) == 4401
    assert len(rig.connect.calls) == 1


def test_no_ticket_no_upstream(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    assert rig.close_code("not-a-ticket") == 4401
    assert rig.close_code(b"bytes") == 4401
    assert rig.close_code("") == 4401
    assert rig.connect.calls == []


def test_a_silent_viewer_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    monkeypatch.setattr(vnc_bridge, "FIRST_MESSAGE_S", 0.05)
    assert rig.close_code(None) == 4401
    assert rig.connect.calls == []


def test_the_minting_session_must_still_be_the_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    ticket = rig.ticket()
    rig.kind = None
    assert rig.close_code(ticket) == 4401
    rig.kind = "device_key"
    assert rig.close_code(rig.ticket()) == 4401
    rig.kind, rig.principal_id = "owner", "someone-else"
    assert rig.close_code(rig.ticket()) == 4401
    assert rig.connect.calls == []


def test_a_ticket_is_bound_to_its_device(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    rig.device = "phone"
    ticket = rig.ticket()
    rig.device = "laptop"
    assert rig.close_code(ticket) == 4401
    assert rig.connect.calls == []


def test_a_foreign_origin_is_refused_before_the_accept(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch, origin_ok=False)
    ticket = rig.ticket()
    assert rig.close_code(ticket, origin="https://evil.example") == 4403
    # The app's own origin passes the gate like the opaque frame's does.
    rig = Rig(monkeypatch, origin_ok=True)
    assert rig.close_code(rig.ticket(), origin="https://box.example") == 1000


@pytest.mark.parametrize(
    "row",
    [
        None,
        replace(_row("stopped"), gateway_ip=GW_IP, desktop=True),
        replace(_row("running"), gateway_ip=GW_IP, desktop=False),
    ],
)
def test_only_a_running_desktop_gets_a_ticket(monkeypatch: pytest.MonkeyPatch, row: Any) -> None:
    rig = Rig(monkeypatch, repo=FakeRepo([row] if row else []))
    response = rig.client.post(f"/api/coder/sessions/{SID}/vnc-ticket")
    assert response.status_code == 409


def test_a_ticket_needs_coder_and_a_real_sid(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch, wired=False)
    assert rig.client.post(f"/api/coder/sessions/{SID}/vnc-ticket").status_code == 404
    rig = Rig(monkeypatch)
    assert rig.client.post("/api/coder/sessions/BAD/vnc-ticket").status_code == 404


def test_a_session_that_stopped_after_the_ticket_is_4404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    ticket = rig.ticket()
    rig.repo.rows[SID] = replace(rig.repo.rows[SID], state="stopped")
    assert rig.close_code(ticket) == 4404
    rig.repo.rows[SID] = replace(_desktop(), gateway_ip="192.168.1.10")
    assert rig.close_code(rig.ticket()) == 4404
    rig.repo.rows[SID] = _desktop()
    ticket = rig.ticket()
    del rig.app.state.coder_deps
    assert rig.close_code(ticket) == 4404
    assert rig.connect.calls == []


def test_a_third_viewer_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    counts = vnc_bridge._open_of(rig.app)
    counts[SID] = vnc_bridge.MAX_VNCS
    assert rig.close_code(rig.ticket()) == 4429 and rig.connect.calls == []
    counts[SID] = vnc_bridge.MAX_VNCS - 1
    assert rig.close_code(rig.ticket()) == 1000
    assert counts[SID] == vnc_bridge.MAX_VNCS - 1


def test_upstream_failures_close_the_viewer(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch, connect=Connect("fail"))
    assert rig.close_code(rig.ticket()) == 1011
    rig = Rig(monkeypatch, connect=Connect("text"))
    assert rig.close_code(rig.ticket()) == 1003


def test_a_text_frame_from_the_viewer_closes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch, connect=Connect("hang"))
    ticket = rig.ticket()
    with (
        pytest.raises(WebSocketDisconnect) as info,
        rig.client.websocket_connect(URL, headers={"origin": "null"}) as ws,
    ):
        ws.send_text(ticket)
        assert ws.receive_bytes() == b"RFB 003.008\n"
        ws.send_text("hello")
        ws.receive_bytes()
    assert info.value.code == 1003


def test_strangers_waiting_to_sign_in_are_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    setattr(rig.app.state, vnc_bridge._PENDING_ATTR, vnc_bridge.MAX_PENDING)
    assert rig.close_code(rig.ticket()) == 4429
    assert getattr(rig.app.state, vnc_bridge._PENDING_ATTR) == vnc_bridge.MAX_PENDING
    setattr(rig.app.state, vnc_bridge._PENDING_ATTR, vnc_bridge.MAX_PENDING - 1)
    assert rig.close_code(rig.ticket()) == 1000
    assert getattr(rig.app.state, vnc_bridge._PENDING_ATTR) == vnc_bridge.MAX_PENDING - 1
    assert len(rig.connect.calls) == 1


async def test_a_viewer_that_hangs_up_first_gets_no_answer() -> None:
    class Gone:
        async def receive(self) -> dict[str, Any]:
            return {"type": "websocket.disconnect", "code": 1001}

    assert await vnc_bridge._first_message(Gone()) is None  # type: ignore[arg-type]


def test_no_ticket_without_a_session_cookie(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    monkeypatch.setattr(vnc_bridge, "session_token", lambda conn, s: "")
    response = rig.client.post(f"/api/coder/sessions/{SID}/vnc-ticket")
    assert response.status_code == 401
