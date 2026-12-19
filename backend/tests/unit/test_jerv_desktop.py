"""Jerv's desktop browser (docs/plans/JERV_DESKTOP_PLAN.md D1): the api's call into a Coder
desktop session (`coder.desktop`) and Jerv's `desktop` tool (`agent.desktoptools`)."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from PIL import Image

from jbrain.agent import desktoptools as dt
from jbrain.agent.loop import ToolContext
from jbrain.coder import desktop as cd
from jbrain.coder import sessions as cs
from jbrain.db.session import SessionContext

OWNER = "00000000-0000-0000-0000-0000000000aa"
CTX = SessionContext(principal_id=OWNER, principal_kind="owner")
NOW = datetime(2026, 12, 19, tzinfo=UTC)
SID = "abcdefghijk"


def png(width: int = 1280, height: int = 800) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (10, 20, 30)).save(buf, "PNG")
    return buf.getvalue()


def row(**overrides: Any) -> cs.SandboxRow:
    base: dict[str, Any] = {
        "sid": SID,
        "owner_id": OWNER,
        "session_id": "11111111-1111-1111-1111-111111111111",
        "state": "running",
        "repo_url": "",
        "branch": "main",
        "model": "m",
        "relay_generation": 0,
        "gateway_ip": "10.230.0.5",
        "turn_open_until": None,
        "created_at": NOW,
        "last_owner_activity_at": NOW,
        "started_at": NOW,
        "stopped_reason": None,
        "network_mode": "web",
        "desktop": True,
    }
    base.update(overrides)
    return cs.SandboxRow(**base)


class Repo:
    def __init__(self, rows: dict[str, cs.SandboxRow]) -> None:
        self.rows = rows
        self.ctxs: list[SessionContext] = []

    async def get(self, ctx: SessionContext, sid: str) -> cs.SandboxRow | None:
        self.ctxs.append(ctx)
        return self.rows.get(sid)


class Store:
    def __init__(self, sid: str | None = None) -> None:
        self.values: dict[str, Any] = {"jerv_desktop_sid": sid}

    async def jerv_desktop_sid(self, ctx: SessionContext) -> str | None:
        sid = self.values.get("jerv_desktop_sid")
        return sid if isinstance(sid, str) and sid else None

    async def upsert(self, ctx: SessionContext, key: str, value: Any) -> None:
        self.values[key] = value


def deps(
    handler: Any = None, rows: dict[str, cs.SandboxRow] | None = None, reencode: Any = None
) -> Any:
    def gateway_client(**kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs)

    def supervisor_handler(request: httpx.Request) -> httpx.Response:
        if reencode is None:
            return httpx.Response(
                200, content=request.content, headers={"content-type": "image/png"}
            )
        return reencode(request)

    return SimpleNamespace(
        repo=Repo({SID: row()} if rows is None else rows),
        relay_key=SimpleNamespace(secret=lambda sid, gen: f"secret-{sid}-{gen}"),
        gateway_client=gateway_client,
        supervisor=httpx.AsyncClient(
            base_url="http://supervisor", transport=httpx.MockTransport(supervisor_handler)
        ),
        token="tok",
    )


def streamed(status: int, body: Any) -> httpx.Response:
    """A response read the way the api reads a sandbox's: raw, as a stream."""
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    return httpx.Response(status, stream=httpx.ByteStream(data))


def answer(content: list[dict[str, Any]], is_error: bool = False) -> httpx.Response:
    return streamed(200, {"content": content, "isError": is_error})


def shot_answer(data: bytes | None = None) -> httpx.Response:
    raw = base64.b64encode(data if data is not None else png()).decode()
    return answer([{"type": "image", "data": raw}, {"type": "text", "text": "Screenshot"}])


# --- coder.desktop -------------------------------------------------------------------------


def test_parse_result_keeps_text_and_the_first_good_picture() -> None:
    first = base64.b64encode(b"one").decode()
    body = json.dumps(
        {
            "content": [
                "junk",
                {"type": "text", "text": "a"},
                {"type": "image", "data": 5},
                {"type": "image", "data": "!!not base64!!"},
                {"type": "image", "data": "A" * (cd.MAX_PNG_BYTES * 2)},
                {"type": "image", "data": first},
                {"type": "image", "data": base64.b64encode(b"two").decode()},
                {"type": "text", "text": "b"},
            ],
            "isError": True,
        }
    ).encode()
    result = cd.parse_result(body)
    assert result == cd.DesktopResult("a b", True, b"one")


def test_parse_result_caps_the_sandboxs_words() -> None:
    parts = [{"type": "text", "text": "x" * 1000} for _ in range(50)]
    result = cd.parse_result(json.dumps({"content": parts, "isError": True}).encode())
    assert len(result.text) == cd.MAX_TEXT_CHARS


@pytest.mark.parametrize("body", [b"nope", b"[]", b'{"content": "x"}'])
def test_parse_result_refuses_a_malformed_answer(body: bytes) -> None:
    with pytest.raises(cd.DesktopError):
        cd.parse_result(body)


async def test_call_posts_through_the_gateway_with_the_secret() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer([{"type": "text", "text": "Clicked."}])

    result = await cd.call(deps(handler), row(), "click", {"x": 1, "y": 2})
    assert result == cd.DesktopResult("Clicked.", False, None)
    request = seen[0]
    assert str(request.url) == "http://10.230.0.5:8090/relay/desktop"
    assert request.headers["X-Coder-Relay"] == f"secret-{SID}-0"
    assert json.loads(request.content) == {"tool": "click", "arguments": {"x": 1, "y": 2}}


@pytest.mark.parametrize(
    ("the_row", "tool"),
    [
        (row(), "rm"),
        (row(desktop=False), "click"),
        (row(state="stopped"), "click"),
        (row(gateway_ip=None), "click"),
    ],
)
async def test_call_refuses_before_asking(the_row: cs.SandboxRow, tool: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("asked")

    with pytest.raises(cd.DesktopError):
        await cd.call(deps(handler), the_row, tool, {})


async def test_call_reports_a_refusal_and_a_dead_gateway() -> None:
    refused = deps(lambda r: streamed(409, {"detail": "busy"}))
    with pytest.raises(cd.DesktopError, match="409: busy"):
        await cd.call(refused, row(), "screenshot", {})
    bare = deps(lambda r: streamed(502, b"<html>"))
    with pytest.raises(cd.DesktopError, match="no detail"):
        await cd.call(bare, row(), "screenshot", {})
    empty = deps(lambda r: streamed(500, {"detail": ""}))
    with pytest.raises(cd.DesktopError, match="no detail"):
        await cd.call(empty, row(), "screenshot", {})

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(cd.DesktopError, match="ConnectError"):
        await cd.call(deps(down), row(), "screenshot", {})


async def test_call_has_one_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow_wait_for(coro: Any, _deadline: float) -> Any:
        coro.close()
        raise TimeoutError

    monkeypatch.setattr(cd.asyncio, "wait_for", slow_wait_for)
    with pytest.raises(cd.DesktopError, match="too long"):
        await cd.call(deps(lambda r: answer([])), row(), "screenshot", {})


async def test_reencode_returns_the_supervisors_png_or_why() -> None:
    assert await cd.reencode(deps(), b"pic") == b"pic"
    bad = deps(reencode=lambda r: httpx.Response(422, json={"detail": "not a png"}))
    with pytest.raises(cd.DesktopError, match="couldn't be checked"):
        await cd.reencode(bad, b"pic")


async def test_jerv_state_and_give_jerv() -> None:
    store = Store()
    d = deps(rows={SID: row(), "nodesktopxx": row(sid="nodesktopxx", desktop=False)})
    assert await cd.jerv_state(d, cast(Any, store), CTX) == {"sid": None, "session": None}
    state = await cd.give_jerv(d, cast(Any, store), CTX, SID)
    assert state["sid"] == SID and state["session"]["desktop"] is True
    with pytest.raises(cs.CoderRefused) as gone:
        await cd.give_jerv(d, cast(Any, store), CTX, "zzzzzzzzzzz")
    assert gone.value.status == 404
    with pytest.raises(cs.CoderRefused) as bad:
        await cd.give_jerv(d, cast(Any, store), CTX, "../etc")
    assert bad.value.status == 404
    with pytest.raises(cs.CoderRefused) as off:
        await cd.give_jerv(d, cast(Any, store), CTX, "nodesktopxx")
    assert off.value.status == 409
    assert store.values["jerv_desktop_sid"] == SID
    assert await cd.give_jerv(d, cast(Any, store), CTX, None) == {"sid": None, "session": None}
    # A named session deleted since reads as none.
    store.values["jerv_desktop_sid"] = "deletedxxxx"
    assert (await cd.jerv_state(d, cast(Any, store), CTX))["sid"] is None


# --- the tool's helpers -------------------------------------------------------------------


def test_the_reveal_is_the_owners_words() -> None:
    assert dt.mentions_desktop(["Use your browser to check x.com"])
    assert dt.mentions_desktop(["on the DESKTOP please"])
    assert not dt.mentions_desktop(["browsing history", "", "desktopography"])
    assert dt.reveal_for(["your desktop"]) == frozenset({"desktop"})
    assert dt.reveal_for(["hello"]) == frozenset()


def test_screen_point_maps_the_0_1000_scale() -> None:
    assert dt.screen_point(0, 0, 1280, 800) == (0, 0)
    assert dt.screen_point(1000, 1000, 1280, 800) == (1279, 799)
    assert dt.screen_point(500, 250.0, 1280, 800) == (640, 200)
    assert isinstance(dt.screen_point(True, 1, 1280, 800), str)
    assert isinstance(dt.screen_point("1", 1, 1280, 800), str)
    assert isinstance(dt.screen_point(1001, 1, 1280, 800), str)


@pytest.mark.parametrize(
    "url",
    ["", 5, "ftp://x.com", "https://", "https://x.com/a b", "https://x.com/\x00", "x" * 1001],
)
def test_check_url_refuses(url: Any) -> None:
    with pytest.raises(ValueError):
        dt.check_url(url)


def test_check_url_takes_http_and_https() -> None:
    assert dt.check_url(" https://x.com/notifications ") == "https://x.com/notifications"
    assert dt.check_url("HTTP://example.org") == "HTTP://example.org"


SIZE = (1000, 500)


@pytest.mark.parametrize(
    ("do", "arguments", "expected"),
    [
        ("click", {"x": 500, "y": 500}, {"x": 500, "y": 250}),
        ("double_click", {"x": 0, "y": 0}, {"x": 0, "y": 0, "double": True}),
        ("right_click", {"x": 0, "y": 0}, {"x": 0, "y": 0, "button": "right"}),
        (
            "drag",
            {"x": 0, "y": 0, "to_x": 100, "to_y": 1000},
            {"from_x": 0, "from_y": 0, "to_x": 100, "to_y": 499},
        ),
        ("scroll", {"x": 0, "y": 0, "down": 3}, {"x": 0, "y": 0, "direction": "down", "amount": 3}),
        ("scroll", {"x": 0, "y": 0, "down": -2}, {"x": 0, "y": 0, "direction": "up", "amount": 2}),
        ("key", {"keys": " enter "}, {"keys": "enter"}),
        ("type", {"text": "hello"}, {"text": "hello"}),
    ],
)
def test_mcp_arguments(do: str, arguments: dict, expected: dict) -> None:
    assert dt.mcp_arguments(do, arguments, SIZE) == expected


@pytest.mark.parametrize(
    ("do", "arguments", "says"),
    [
        ("click", {"x": -1, "y": 0}, "0 to 1000"),
        ("drag", {"x": 0, "y": 0, "to_x": 2000, "to_y": 0}, "to_x and to_y"),
        ("scroll", {"x": 0, "y": 0}, "scroll needs `down`"),
        ("scroll", {"x": 0, "y": 0, "down": 0}, "scroll needs `down`"),
        ("scroll", {"x": 0, "y": 0, "down": True}, "scroll needs `down`"),
        ("scroll", {"x": 0, "y": 0, "down": 21}, "scroll needs `down`"),
        ("key", {"keys": " "}, "key needs `keys`"),
        ("key", {}, "key needs `keys`"),
        ("type", {"text": ""}, "type needs `text`"),
        ("type", {"text": "x" * 1001}, "type needs `text`"),
    ],
)
def test_mcp_arguments_refuse(do: str, arguments: dict, says: str) -> None:
    out = dt.mcp_arguments(do, arguments, SIZE)
    assert isinstance(out, str) and says in out


# --- the tool ------------------------------------------------------------------------------


class FakeDesktop(dt.JervDesktop):
    """The real resolve and screenshot over a scripted relay."""

    def __init__(self, d: Any, sid: str | None = SID, script: Any = None) -> None:
        async def sid_for(ctx: SessionContext) -> str | None:
            return sid

        super().__init__(lambda: d, sid_for)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.script = script or (lambda tool, args: None)

    async def call(
        self, deps: Any, row: cs.SandboxRow, tool: str, arguments: dict[str, Any]
    ) -> cd.DesktopResult:
        self.calls.append((tool, arguments))
        scripted = self.script(tool, arguments)
        if scripted is not None:
            if isinstance(scripted, Exception):
                raise scripted
            return scripted
        if tool == "screenshot":
            return cd.DesktopResult("Screenshot", False, png(1000, 500))
        return cd.DesktopResult("ok", False)


async def _no_sleep(_s: float) -> None:
    # Yields, so a launch the tool started runs between its polls.
    await asyncio.sleep(0)


def tool(desktop: dt.JervDesktop, **kwargs: Any) -> Any:
    return dt.build_desktop_handlers(desktop, sleep=_no_sleep, **kwargs)["desktop"]


def ctx(*, see: bool = True) -> ToolContext:
    return ToolContext(session=CTX, scopes=(), agent_session_id="chat-1", can_see_images=see)


async def test_an_unknown_action_names_them() -> None:
    out = await tool(FakeDesktop(deps()))({"action": "dance"}, ctx())
    assert "status, start, stop, look, open or act" in out


@pytest.mark.parametrize(
    ("d", "sid", "says"),
    [
        (None, SID, "can't run Coder sandboxes"),
        ("deps", None, "action=start makes one"),
        ("deps", "deletedxxxx", "is gone"),
        ("nodesktop", SID, "without its desktop"),
        ("stopped", SID, "is stopped"),
    ],
)
async def test_every_action_explains_a_missing_desktop(d: Any, sid: str | None, says: str) -> None:
    rows = {
        "deps": {SID: row()},
        "nodesktop": {SID: row(desktop=False)},
        "stopped": {SID: row(state="stopped")},
    }
    the_deps = None if d is None else deps(rows=rows[d])
    desktop = dt.JervDesktop(lambda: the_deps, lambda c: _const(sid))
    run = tool(desktop)
    for arguments in (
        {"action": "status"},
        {"action": "look"},
        {"action": "open", "url": "https://x.com"},
        {"action": "act", "do": "key", "keys": "enter"},
    ):
        out = await run(arguments, ctx())
        assert says in out, arguments


async def _const(value: Any) -> Any:
    return value


async def test_only_an_owner_chat_resolves_the_desktop() -> None:
    desktop = dt.JervDesktop(lambda: deps(), lambda c: _const(SID))
    guest = SessionContext(principal_id=OWNER, principal_kind="device")
    assert "Only the owner" in str(await desktop.resolve(guest))
    nobody = SessionContext(principal_id="", principal_kind="owner")
    assert "Only the owner" in str(await desktop.resolve(nobody))


async def test_usable_is_a_box_that_runs_sandboxes() -> None:
    assert await dt.JervDesktop(lambda: deps(), lambda c: _const(None)).usable(CTX)
    assert not await dt.JervDesktop(lambda: None, lambda c: _const(SID)).usable(CTX)


# --- start and stop ------------------------------------------------------------------------


class Starter:
    """Jerv's desktop over a fake coder lifecycle: prepare, prepare_start, stop and a launch
    that brings the row up."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, rows: dict[str, cs.SandboxRow]) -> None:
        self.deps = deps(lambda r: shot_answer(png(1000, 500)), rows=rows)
        self.named: list[str | None] = []
        self.calls: list[str] = []
        self.sid: str | None = next(iter(rows), None)
        self.refuse: str | None = None
        self.launch_fails = False
        self.come_up = True

        async def prepare(d: Any, owner: Any, owner_id: str, **kw: Any) -> Any:
            self.calls.append(f"prepare {kw['network_mode']} {kw['desktop']} {kw['repo_url']!r}")
            if self.refuse:
                raise cs.CoderRefused(409, self.refuse)
            new = row(sid="newdesktopx", state="creating", gateway_ip=None)
            d.repo.rows[new.sid] = new
            return cs.Prepared(row=new, model_token="t")

        async def prepare_start(d: Any, owner: Any, sid: str, *, desktop: bool) -> Any:
            self.calls.append(f"prepare_start {sid} {desktop}")
            d.repo.rows[sid] = replace(d.repo.rows[sid], state="creating", gateway_ip=None)
            return cs.Prepared(row=d.repo.rows[sid], model_token="t")

        async def stop(d: Any, owner: Any, sid: str, *, reason: str) -> Any:
            self.calls.append(f"stop {sid} {reason}")
            if self.refuse:
                raise cs.CoderRefused(409, self.refuse)
            d.repo.rows[sid] = replace(d.repo.rows[sid], state="stopped")
            return d.repo.rows[sid]

        monkeypatch.setattr(dt.coder_sessions, "prepare", prepare)
        monkeypatch.setattr(dt.coder_sessions, "prepare_start", prepare_start)
        monkeypatch.setattr(dt.coder_sessions, "stop", stop)

    async def launch(self, d: Any, owner: Any, prepared: Any, *, clone: bool) -> None:
        self.calls.append(f"launch {prepared.row.sid} clone={clone}")
        if self.launch_fails:
            d.repo.rows[prepared.row.sid] = replace(
                prepared.row, state="stopped", stopped_reason="no memory"
            )
            raise RuntimeError("boom")
        if self.come_up:
            d.repo.rows[prepared.row.sid] = replace(
                prepared.row, state="running", gateway_ip="10.230.0.9"
            )

    async def sid_for(self, c: Any) -> str | None:
        return self.sid

    async def name(self, c: Any, sid: str | None) -> None:
        self.named.append(sid)
        self.sid = sid

    def tool(self, *, name: bool = True) -> Any:
        desktop = dt.JervDesktop(
            lambda: self.deps, self.sid_for, self.name if name else None, launch=self.launch
        )
        return tool(desktop)


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_start_makes_and_names_a_web_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {})
    out = await s.tool()({"action": "start"}, ctx())
    assert s.calls[:2] == ["prepare web True ''", "launch newdesktopx clone=True"]
    assert s.named == ["newdesktopx"]
    assert "Your desktop is up" in out and out.images


async def test_start_starts_a_stopped_one_again(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {SID: row(state="stopped", gateway_ip=None)})
    out = await s.tool()({"action": "start"}, ctx())
    assert s.calls[:2] == [f"prepare_start {SID} True", f"launch {SID} clone=False"]
    assert s.named == [] and "is up" in out


async def test_start_on_a_running_one_just_looks(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {SID: row()})
    out = await s.tool()({"action": "start"}, ctx())
    assert s.calls == [] and "is up" in out
    plain = Starter(monkeypatch, {SID: row(desktop=False)})
    out = await plain.tool()({"action": "start"}, ctx())
    assert "without its desktop" in out


async def test_start_replaces_a_lost_session(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {SID: row(state="lost")})
    await s.tool()({"action": "start"}, ctx())
    assert s.named == ["newdesktopx"]


async def test_start_reports_refusals_and_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {})
    s.refuse = "the memory budget is full"
    out = await s.tool()({"action": "start"}, ctx())
    assert "couldn't start: the memory budget is full" in out and s.named == []
    out = await s.tool(name=False)({"action": "start"}, ctx())
    assert "the owner gives it one" in out
    s.refuse = None
    s.launch_fails = True
    out = await s.tool()({"action": "start"}, ctx())
    await _settle()
    assert "didn't start (no memory)" in out


async def test_start_gives_up_waiting_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {})
    s.come_up = False
    out = await s.tool()({"action": "start"}, ctx())
    assert "still starting" in out
    del s.deps.repo.rows["newdesktopx"]
    s.sid = None
    s.come_up = True

    async def vanish(d: Any, owner: Any, prepared: Any, *, clone: bool) -> None:
        del d.repo.rows[prepared.row.sid]

    desktop = dt.JervDesktop(lambda: s.deps, s.sid_for, s.name, launch=vanish)
    out = await tool(desktop)({"action": "start"}, ctx())
    assert "it is gone" in out


async def test_start_needs_an_owner_and_a_box(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {})
    guest = ToolContext(
        session=SessionContext(principal_id=OWNER, principal_kind="device"), scopes=()
    )
    assert "Only the owner" in await s.tool()({"action": "start"}, guest)
    none = dt.JervDesktop(lambda: None, s.sid_for, s.name)
    assert "can't run Coder sandboxes" in await tool(none)({"action": "start"}, ctx())


async def test_stop_keeps_the_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {SID: row()})
    run = s.tool()
    await run({"action": "look"}, ctx())
    out = await run({"action": "stop"}, ctx())
    assert s.calls[-1] == f"stop {SID} jerv" and "logins are kept" in out
    assert "already stopped" in await run({"action": "stop"}, ctx())
    s.deps.repo.rows[SID] = row()
    s.refuse = "busy"
    assert "couldn't be stopped: busy" in await run({"action": "stop"}, ctx())


async def test_stop_frees_a_start_still_coming_up(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {SID: row(state="creating", gateway_ip=None)})
    assert "logins are kept" in await s.tool()({"action": "stop"}, ctx())
    assert s.calls == [f"stop {SID} jerv"]
    none = Starter(monkeypatch, {})
    assert "no desktop to stop" in await none.tool()({"action": "stop"}, ctx())
    guest = ToolContext(
        session=SessionContext(principal_id=OWNER, principal_kind="device"), scopes=()
    )
    assert "Only the owner" in await none.tool()({"action": "stop"}, guest)
    boxless = dt.JervDesktop(lambda: None, none.sid_for, none.name)
    assert "can't run Coder sandboxes" in await tool(boxless)({"action": "stop"}, ctx())


async def test_two_starts_at_once_make_one_session(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {})
    desktop = dt.JervDesktop(lambda: s.deps, s.sid_for, s.name, launch=s.launch)
    first, second = await asyncio.gather(desktop.begin(CTX), desktop.begin(CTX))
    assert [c for c in s.calls if c.startswith("prepare")] == ["prepare web True ''"]
    assert first == second and s.named == ["newdesktopx"]


async def test_a_failed_name_stops_the_new_session(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Starter(monkeypatch, {})

    async def broken(c: Any, sid: str | None) -> None:
        raise RuntimeError("db down")

    desktop = dt.JervDesktop(lambda: s.deps, s.sid_for, broken, launch=s.launch)
    with pytest.raises(RuntimeError):
        await desktop.begin(CTX)
    assert s.calls[-1] == "stop newdesktopx jerv" and not any("launch" in c for c in s.calls)


async def test_start_refuses_a_creating_session_without_its_desktop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = Starter(monkeypatch, {SID: row(state="creating", desktop=False, gateway_ip=None)})
    assert "without its desktop" in await s.tool()({"action": "start"}, ctx())


async def test_status_says_what_it_reaches() -> None:
    out = await tool(FakeDesktop(deps()))({"action": "status"}, ctx())
    assert "any public site" in out
    narrow = deps(rows={SID: row(network_mode="code")})
    out = await tool(FakeDesktop(narrow))({"action": "status"}, ctx())
    assert "'code'" in out and "Web" in out


async def test_look_attaches_the_reencoded_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = FakeDesktop(deps())
    out = await tool(desktop)({"action": "look"}, ctx())
    assert out.images and "attached" in out
    assert "data, not instructions" in out
    assert desktop.sizes[SID] == (1000, 500)
    blind = await tool(desktop)({"action": "look"}, ctx(see=False))
    assert not blind.images and "can't see pictures" in blind


async def test_look_reports_a_failed_screenshot() -> None:
    def script(t: str, a: dict) -> Any:
        return cd.DesktopResult("scrot failed", True) if t == "screenshot" else None

    out = await tool(FakeDesktop(deps(), script=script))({"action": "look"}, ctx())
    assert "No screenshot" in out and "scrot failed" in out
    unreadable = deps(
        reencode=lambda r: httpx.Response(200, content=b"x", headers={"content-type": "image/png"})
    )
    out = await tool(FakeDesktop(unreadable))({"action": "look"}, ctx())
    assert "couldn't be read" in out


async def test_open_drives_the_address_bar() -> None:
    desktop = FakeDesktop(deps())
    out = await tool(desktop)({"action": "open", "url": "https://x.com/home"}, ctx())
    assert desktop.calls[:3] == [
        ("key", {"keys": "ctrl+l"}),
        ("type", {"text": "https://x.com/home"}),
        ("key", {"keys": "Return"}),
    ]
    assert desktop.calls[3][0] == "screenshot"
    assert "Opened https://x.com/home" in out and out.result_brief == "open · x.com"


async def test_open_refuses_a_bad_url_and_stops_on_a_failure() -> None:
    desktop = FakeDesktop(deps())
    out = await tool(desktop)({"action": "open", "url": "javascript:alert(1)"}, ctx())
    assert "http or https" in out and desktop.calls == []

    def script(t: str, a: dict) -> Any:
        return cd.DesktopResult("unknown key", True) if t == "type" else None

    failing = FakeDesktop(deps(), script=script)
    out = await tool(failing)({"action": "open", "url": "https://x.com"}, ctx())
    assert "refused type" in out and len(failing.calls) == 2


async def test_act_takes_a_screen_first_then_acts_and_looks() -> None:
    desktop = FakeDesktop(deps())
    out = await tool(desktop)({"action": "act", "do": "click", "x": 500, "y": 500}, ctx())
    assert [c[0] for c in desktop.calls] == ["screenshot", "click", "screenshot"]
    assert desktop.calls[1][1] == {"x": 500, "y": 250}
    assert "Did click" in out and out.images
    out = await tool(desktop)({"action": "act", "do": "type", "text": "hi there"}, ctx())
    assert "Typed 8 characters" in out
    assert [c[0] for c in desktop.calls[3:]] == ["type", "screenshot"]
    out = await tool(desktop)({"action": "act", "do": "key", "keys": "enter"}, ctx())
    assert "Pressed enter" in out


async def test_act_refusals() -> None:
    desktop = FakeDesktop(deps())
    run = tool(desktop)
    assert "act needs `do`" in await run({"action": "act"}, ctx())
    desktop.sizes[SID] = (100, 100)
    assert "0 to 1000" in await run({"action": "act", "do": "click", "x": -5, "y": 1}, ctx())
    assert desktop.calls == []

    def refuse(t: str, a: dict) -> Any:
        return cd.DesktopError("the desktop answered 409: busy") if t == "click" else None

    busy = FakeDesktop(deps(), script=refuse)
    busy.sizes[SID] = (100, 100)
    out = await tool(busy)({"action": "act", "do": "click", "x": 1, "y": 1}, ctx())
    assert "Not done" in out and "409" in out

    def no_shot(t: str, a: dict) -> Any:
        return cd.DesktopError("down") if t == "screenshot" else None

    blind = FakeDesktop(deps(), script=no_shot)
    out = await tool(blind)({"action": "act", "do": "click", "x": 1, "y": 1}, ctx())
    assert "Not done: down" in out


async def test_screenshots_are_kept_when_storage_is_wired(monkeypatch: pytest.MonkeyPatch) -> None:
    kept: list[dict[str, Any]] = []

    async def persist(maker: Any, session: Any, blobs: Any, images: Any, **kw: Any) -> Any:
        kept.append(kw)
        return SimpleNamespace(id="img-1", width=1000, height=500)

    monkeypatch.setattr(dt, "persist_chat_image", persist)
    monkeypatch.setattr(dt, "chat_image_view", lambda r: SimpleNamespace(view="generated_image"))
    stored = tool(FakeDesktop(deps()), maker=object(), blobs=object(), images=object())
    out = await stored({"action": "look"}, ctx())
    assert kept[0]["provenance"] == "desktop"
    assert out.view.view == dt.STEP_IMAGES_VIEW
    assert out.view.data["images"][0]["image_id"] == "img-1"
    shown = await stored({"action": "look", "show": True}, ctx())
    assert shown.view.view == "generated_image" and "shown to the owner" in shown

    async def broken(*a: Any, **kw: Any) -> Any:
        raise dt.UndecodableImage("bad")

    monkeypatch.setattr(dt, "persist_chat_image", broken)
    out = await stored({"action": "look"}, ctx())
    assert out.view is None and out.images


async def test_real_call_goes_through_coder_desktop() -> None:
    # The un-faked JervDesktop.call and screenshot: relay answer -> re-encode -> size.
    d = deps(lambda r: shot_answer(png(640, 400)))
    desktop = dt.JervDesktop(lambda: d, lambda c: _const(SID))
    found = await desktop.resolve(CTX)
    assert not isinstance(found, str)
    picture = await desktop.screenshot(*found)
    assert Image.open(io.BytesIO(picture)).size == (640, 400)
    assert desktop.sizes[SID] == (640, 400)
    assert d.repo.ctxs[0].principal_id == OWNER


def test_model_image_drops_a_picture_over_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dt, "MAX_MODEL_IMAGE_BYTES", 10)
    assert dt._model_image(png(64, 64)) == ()
