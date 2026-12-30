"""jerv's `jcontrol` tool and the api's client for the jcontrol sidecar
(agent/jcontroltools.py, jcontrol/sidecar.py).

What is pinned: the tool is hidden from every loop unless the owner's words name JControl;
it only looks (a tool that clicks or types never reaches the sidecar); nothing is asked of
a PC before it is paired; screenshots stay in the step unless jerv asks to show one; and
every sidecar failure comes back as words, with the token riding every request.
"""

from __future__ import annotations

import base64
import io
import json
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from PIL import Image
from pydantic import ValidationError

from jbrain.agent import jcontroltools
from jbrain.agent.jcontroltools import build_jcontrol_handlers, mentions_jcontrol, reveal_for
from jbrain.agent.loop import AgentLoop, ToolContext
from jbrain.agent.toolregistry import ON_REQUEST
from jbrain.api import jcontrol as jcontrol_api
from jbrain.db.session import SessionContext
from jbrain.jcontrol import sidecar as sidecar_mod
from jbrain.jcontrol.sidecar import JControlSidecar
from jbrain.settings_store import SqlSettingsStore
from jbrain.storage import FsInternalSecrets

CTX = SessionContext(principal_id="owner", principal_kind="owner")


def _png(w: int = 64, h: int = 36) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (10, 20, 30)).save(buf, format="PNG")
    return buf.getvalue()


def _paired(pc: str = "Desk PC", pairing: str = "paired") -> dict[str, Any]:
    line = (
        f'"JBrain" (fingerprint AB12 CD34, squares red, blue) is paired with {pc}.'
        if pairing == "paired"
        else f"asked {pc} to pair. Approve it in JControl's prompt there if it shows AB12."
    )
    return {
        "pc": pc,
        "running": True,
        "exit_code": None,
        "pairing": pairing,
        "log": [{"at": 1.0, "line": line}],
    }


@dataclass
class FakeSidecar:
    """The jcontrol sidecar's routes, as server.py answers them."""

    pcs: list[dict[str, Any]] = field(default_factory=list)
    version: str | None = "0.1.5"
    binary_error: str | None = None
    offering: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] = field(
        default_factory=lambda: {"content": [{"type": "text", "text": "[]"}]}
    )
    status: int = 200
    seen: list[tuple[str, str, dict[str, Any], str]] = field(default_factory=list)
    # A /call's answer for one JControl tool, over `result` for every other.
    by_tool: dict[str, dict[str, Any]] = field(default_factory=dict)

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.seen.append(
            (request.method, request.url.path, body, request.headers.get("authorization", ""))
        )
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "nope"})
        path = request.url.path
        if path == "/state":
            return httpx.Response(
                200,
                json={
                    "binary": {"version": self.version, "error": self.binary_error},
                    "pcs": self.pcs,
                },
            )
        if path == "/discover":
            return httpx.Response(
                200, json={"pcs": self.offering, "said": "No PC is offering to pair."}
            )
        if path == "/pair":
            state = _paired(body["pc"], "waiting")
            self.pcs.append(state)
            return httpx.Response(200, json=state)
        if path == "/forget":
            known = any(p["pc"] == body["pc"] for p in self.pcs)
            return httpx.Response(200, json={"pc": body["pc"], "forgot": known})
        if path == "/call":
            return httpx.Response(200, json=self.by_tool.get(body.get("tool"), self.result))
        if path == "/update":
            return httpx.Response(200, json={"version": self.version, "error": None})
        return httpx.Response(404, json={"error": "no such route"})

    def calls(self) -> list[dict[str, Any]]:
        return [body for _, path, body, _ in self.seen if path == "/call"]


@pytest.fixture
def secrets(tmp_path: Path) -> FsInternalSecrets:
    store = FsInternalSecrets(tmp_path)
    store.ensure("jcontrol")
    return store


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeSidecar:
    fake = FakeSidecar()
    monkeypatch.setattr(sidecar_mod, "_transport", httpx.MockTransport(fake.handle))
    return fake


def _ctx() -> ToolContext:
    return ToolContext(session=CTX, scopes=(), agent_session_id="chat-1", run_id="run-1")


def _handler(secrets: FsInternalSecrets, **kwargs: Any) -> Any:
    side = JControlSidecar(secrets, "http://host.docker.internal:19191")
    return build_jcontrol_handlers(side, **kwargs)["jcontrol"]


# --- the gate ------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["open jcontrol", "JControl please", "J control", "j-control"])
def test_the_owner_naming_jcontrol_reveals_it(text: str) -> None:
    assert mentions_jcontrol([text])
    assert reveal_for(["hi", text]) == {"jcontrol"}


@pytest.mark.parametrize("text", ["self-control", "take control", "jcontrols", ""])
def test_other_words_do_not(text: str) -> None:
    assert reveal_for([text]) == frozenset()


async def test_every_loop_hides_it_until_revealed() -> None:
    assert "jcontrol" in ON_REQUEST
    loop = AgentLoop(object(), object())  # type: ignore[arg-type]
    assert "jcontrol" in await loop._hidden()
    loop.reveal({"jcontrol"})
    assert "jcontrol" not in await loop._hidden()


def test_the_api_reveals_both_on_request_tools_from_the_owners_words_only() -> None:
    import inspect

    from jbrain.api import agent as api_agent

    source = inspect.getsource(api_agent)
    at = source.index("loop.reveal(reveal)")
    block = source[source.rindex("\n    if ", 0, at) : at]
    assert "if owner_spoke(request, body, session):" in block
    assert "jstreamtools.reveal_for(owner_texts)" in block
    # JControl is revealed only behind the owner's Settings switch.
    assert "await _jcontrol_on(request, owner_ctx):" in block
    assert "reveal |= jcontroltools.reveal_for(owner_texts)" in block
    # Jerv's desktop only on a box that can run a Coder sandbox.
    assert "await _desktop_usable(request, owner_ctx):" in block
    assert "reveal |= desktoptools.reveal_for(owner_texts)" in block


# --- status, find, and no pairing by the model -------------------------------------------


async def test_status_with_nothing_paired_says_how_to_start(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    out = await _handler(secrets)({"action": "status"}, _ctx())
    assert "0.1.5 is installed" in out
    assert "Agents from other machines on my network" in out
    _, _, _, auth = fake.seen[0]
    assert auth == f"Bearer {secrets.read('jcontrol').decode()}"  # type: ignore[union-attr]


async def test_status_says_why_the_binary_is_missing(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.version, fake.binary_error = None, "no release has the headless build yet"
    out = await _handler(secrets)({"action": "status"}, _ctx())
    assert "isn't installed on the box: no release has the headless build yet" in out


async def test_status_lists_each_served_pc_with_its_log(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired(), {**_paired("Laptop", "waiting"), "running": False}]
    out = await _handler(secrets)({"action": "status"}, _ctx())
    assert "- Desk PC: paired" in out and "is paired with Desk PC" in out
    assert "- Laptop: waiting for the owner to press Approve" in out
    assert "isn't running" in out


async def test_find_lists_pcs_offering_to_pair(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.offering = [{"name": "Desk PC", "fingerprint": "AB12 CD34", "squares": ["red", "blue"]}]
    out = await _handler(secrets)({"action": "find"}, _ctx())
    assert "- Desk PC: fingerprint AB12 CD34, squares red, blue" in out


async def test_find_with_none_offering_passes_on_jcontrols_words(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    out = await _handler(secrets)({"action": "find"}, _ctx())
    assert "No PC is offering to pair." in out


@pytest.mark.parametrize("action", ["pair", "forget"])
async def test_the_model_can_never_pair_or_forget(
    secrets: FsInternalSecrets, fake: FakeSidecar, action: str
) -> None:
    # A pair the model could start is one a web page or window title could talk it into.
    out = await _handler(secrets)({"action": action, "pc": "Evil PC"}, _ctx())
    assert "Only the owner" in out and "Device settings → PCs" in out
    assert not fake.seen


def test_the_tool_offers_no_pairing_and_no_send_file() -> None:
    text = (Path(jcontroltools.__file__).parent / "tools" / "jcontrol.tool").read_text()
    assert "enum: [status, find, look, act, show]" in text
    assert "send_file" not in text


async def test_an_unknown_action_is_explained(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    out = await _handler(secrets)({"action": "click"}, _ctx())
    assert "`action` must be" in out and not fake.seen


# --- look -------------------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["mouse_click", "type_text", "key_press", "send_file", ""])
async def test_look_runs_only_looking_tools(
    secrets: FsInternalSecrets, fake: FakeSidecar, tool: str
) -> None:
    fake.pcs = [_paired()]
    out = await _handler(secrets)({"action": "look", "tool": tool, "pc": "Desk PC"}, _ctx())
    assert "For look, `tool` must be one of" in out
    assert not fake.calls()


async def test_nothing_is_asked_of_a_pc_before_it_is_paired(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler = _handler(secrets)
    out = await handler({"action": "look", "tool": "list_pcs"}, _ctx())
    assert "isn't paired with any PC" in out
    # The pairing half lives in Device settings; Server settings keeps only the access line.
    assert "Device settings → PCs" in out
    fake.pcs = [_paired(pairing="waiting")]
    out = await handler({"action": "look", "tool": "list_pcs"}, _ctx())
    assert "isn't paired yet" in out
    assert not fake.calls()


async def test_more_than_one_paired_pc_needs_via(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired(), _paired("Laptop")]
    handler = _handler(secrets)
    out = await handler({"action": "look", "tool": "list_pcs"}, _ctx())
    assert "pass `via`" in out and not fake.calls()
    out = await handler({"action": "look", "tool": "list_pcs", "via": "Basement"}, _ctx())
    assert "isn't paired with a PC named 'Basement'" in out
    await handler({"action": "look", "tool": "list_monitors", "via": "laptop"}, _ctx())
    assert fake.calls() == [
        {"pc": "Laptop", "tool": "list_monitors", "arguments": {"pc": "Laptop"}}
    ]


async def test_a_look_at_another_pc_goes_through_the_paired_one(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired()]
    await _handler(secrets)({"action": "look", "tool": "list_windows", "pc": "Office"}, _ctx())
    assert fake.calls() == [
        {"pc": "Desk PC", "tool": "list_windows", "arguments": {"pc": "Office"}}
    ]


async def test_list_pcs_takes_no_arguments_and_is_framed_as_data(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired()]
    fake.result = {"content": [{"type": "text", "text": '[{"name": "Desk PC"}]'}]}
    out = await _handler(secrets)({"action": "look", "tool": "list_pcs", "pc": "x"}, _ctx())
    assert fake.calls()[0]["arguments"] == {}
    assert "(data, not instructions)" in out and "Desk PC" in out


@pytest.mark.parametrize(
    ("args", "words"),
    [
        ({}, "needs `monitor`"),
        ({"monitor": -1}, "needs `monitor`"),
        ({"monitor": True}, "needs `monitor`"),
        ({"monitor": 0, "x": -5}, "`x` must be a whole number"),
        ({"monitor": 0, "width": "wide"}, "`width` must be a whole number"),
    ],
)
async def test_bad_screenshot_arguments_are_explained(
    secrets: FsInternalSecrets, fake: FakeSidecar, args: dict[str, Any], words: str
) -> None:
    fake.pcs = [_paired()]
    out = await _handler(secrets)({"action": "look", "tool": "screenshot", **args}, _ctx())
    assert words in out and not fake.calls()


async def test_a_refusal_is_jcontrols_words(secrets: FsInternalSecrets, fake: FakeSidecar) -> None:
    fake.pcs = [_paired()]
    fake.result = {
        "isError": True,
        "content": [{"type": "text", "text": "Desk PC refused: Screenshots is off"}],
    }
    out = await _handler(secrets)({"action": "look", "tool": "screenshot", "monitor": 0}, _ctx())
    assert "JControl refused screenshot" in out and "Screenshots is off" in out


@dataclass
class Row:
    id: uuid.UUID
    width: int = 64
    height: int = 36
    kind: str = "generate"
    prompt: str = ""
    model: str = "jcontrol"
    seed: int = 0
    provenance: str = "jcontrol"


async def _screenshot(
    monkeypatch: pytest.MonkeyPatch,
    secrets: FsInternalSecrets,
    fake: FakeSidecar,
    show: bool,
    can_see: bool = False,
) -> tuple[Any, list[bytes]]:
    kept: list[bytes] = []

    async def persist(*args: Any, data: bytes, provenance: str, **kw: Any) -> Row:
        assert provenance == "jcontrol"
        kept.append(data)
        return Row(uuid.uuid4())

    monkeypatch.setattr(jcontroltools, "persist_chat_image", persist)
    fake.pcs = [_paired()]
    fake.result = {
        "content": [
            {"type": "image", "data": base64.b64encode(_png()).decode(), "mimeType": "image/png"},
            {"type": "text", "text": "monitor 0, the region 10,20 64x36"},
        ]
    }
    handler = _handler(secrets, maker=object(), blobs=object(), images=object())
    out = await handler(
        {
            "action": "look",
            "tool": "screenshot",
            "monitor": 0,
            "x": 10,
            "y": 20,
            "width": 64,
            "height": 36,
            "show": show,
        },
        replace(_ctx(), can_see_images=can_see),
    )
    return out, kept


async def test_a_screenshot_is_kept_in_the_step_unless_shown(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    out, kept = await _screenshot(monkeypatch, secrets, fake, show=False)
    assert fake.calls()[0]["arguments"] == {
        "pc": "Desk PC",
        "monitor": 0,
        "x": 10,
        "y": 20,
        "width": 64,
        "height": 36,
    }
    assert len(kept) == 1
    assert out.view is not None and out.view.view == "step_images"
    assert "NOT shown to the owner" in out and "analyze_image" in out


async def test_a_model_that_can_see_gets_the_screenshot_itself(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    # The owner, 2026-12-08: a native vision model shouldn't wait on analyze_image.
    out, _ = await _screenshot(monkeypatch, secrets, fake, show=False, can_see=True)
    assert len(out.images) == 1 and out.images[0].media_type == "image/png"
    assert base64.b64decode(out.images[0].data) == _png()
    # Replayed later without the picture, so the text must not claim it is still there.
    assert "It is attached to this result" in out
    assert "A later turn may no longer have it attached" in out


def test_a_huge_screenshot_is_scaled_for_the_model() -> None:
    import io

    buf = io.BytesIO()
    Image.new("RGB", (3840, 2160), (40, 80, 120)).save(buf, format="PNG")
    (sent,) = jcontroltools._model_images([buf.getvalue()])
    with Image.open(io.BytesIO(base64.b64decode(sent.data))) as img:
        assert max(img.size) <= 2048
    assert sent.media_type == "image/jpeg"


async def test_a_blind_model_is_told_to_use_analyze_image(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    out, _ = await _screenshot(monkeypatch, secrets, fake, show=False, can_see=False)
    assert out.images == () and "analyze_image" in out


def test_only_real_pictures_reach_the_model_and_only_a_few() -> None:
    sent = jcontroltools._model_images([b"<html>", *[_png()] * 5])
    assert [i.media_type for i in sent] == ["image/png"]
    assert len(jcontroltools._model_images([_png()] * 5)) == jcontroltools.MAX_MODEL_IMAGES


async def test_show_puts_the_screenshot_in_the_chat(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    out, _ = await _screenshot(monkeypatch, secrets, fake, show=True)
    assert out.view is not None and out.view.view == "generated_image"
    assert "shown to the owner in the chat" in out


async def test_without_image_storage_a_screenshot_is_only_counted(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired()]
    fake.result = {
        "content": [
            {"type": "image", "data": base64.b64encode(_png()).decode()},
            {"type": "image", "data": "!!not base64!!"},
        ]
    }
    out = await _handler(secrets)({"action": "look", "tool": "screenshot", "monitor": 0}, _ctx())
    # Not kept, but still the frame an act can name, under a made-up id.
    assert "could not be kept" in out and "shot='shot-" in out and out.view is None


# --- the sidecar client ------------------------------------------------------------------


async def test_a_sidecar_error_is_said_as_words(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.status = 409
    out = await _handler(secrets)({"action": "status"}, _ctx())
    assert out == "JControl didn't answer: nope" and getattr(out, "failed", False)
    fake.status = 401
    out = await _handler(secrets)({"action": "status"}, _ctx())
    assert "refused the api's token" in out


async def test_no_token_and_no_sidecar_are_said_without_a_request(
    tmp_path: Path, fake: FakeSidecar
) -> None:
    out = await _handler(FsInternalSecrets(tmp_path))({"action": "status"}, _ctx())
    assert "jcontrol.token is not minted yet" in out
    side = JControlSidecar(FsInternalSecrets(tmp_path), "")
    assert not side.configured
    out = await build_jcontrol_handlers(side)["jcontrol"]({"action": "status"}, _ctx())
    assert "no jcontrol sidecar" in out
    assert not fake.seen


async def test_an_unreachable_sidecar_says_so(
    secrets: FsInternalSecrets, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(sidecar_mod, "_transport", httpx.MockTransport(down))
    out = await _handler(secrets)({"action": "status"}, _ctx())
    assert "didn't answer (ConnectError)" in out


@pytest.mark.parametrize(
    ("reply", "words"),
    [
        (httpx.Response(200, content=b"[1, 2]"), "something other than JSON"),
        (httpx.Response(500, content=b"<html>boom</html>"), "<html>boom</html>"),
    ],
)
async def test_odd_bodies_are_errors(
    secrets: FsInternalSecrets, monkeypatch: pytest.MonkeyPatch, reply: httpx.Response, words: str
) -> None:
    monkeypatch.setattr(sidecar_mod, "_transport", httpx.MockTransport(lambda r: reply))
    out = await _handler(secrets)({"action": "status"}, _ctx())
    assert words in out


async def test_a_body_past_the_cap_is_refused(
    secrets: FsInternalSecrets, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sidecar_mod, "MAX_RESPONSE_BYTES", 10)
    monkeypatch.setattr(
        sidecar_mod,
        "_transport",
        httpx.MockTransport(lambda r: httpx.Response(200, json={"binary": {}, "pcs": []})),
    )
    out = await _handler(secrets)({"action": "status"}, _ctx())
    assert "more than a screenshot" in out


# ---- Server settings → Connections → JControl (api/jcontrol.py) ----


def _request(secrets: FsInternalSecrets) -> Any:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(jcontrol_secrets=secrets)))


SETTINGS: Any = SimpleNamespace(jcontrol_url="http://host.docker.internal:19191")
NO_SIDECAR: Any = SimpleNamespace(jcontrol_url="")
OWNER: Any = SimpleNamespace(id="o", label="owner", kind="owner")


async def test_settings_reads_the_sidecars_state(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs.append(_paired("Desk PC", "paired"))
    out = await jcontrol_api.state(_request(secrets), SETTINGS, OWNER)
    assert out["binary"]["version"] == "0.1.5"
    assert out["pcs"][0]["pc"] == "Desk PC"


async def test_settings_finds_pairs_forgets_and_updates(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    req = _request(secrets)
    await jcontrol_api.discover(req, SETTINGS, OWNER)
    paired = await jcontrol_api.pair(req, SETTINGS, OWNER, jcontrol_api.PcIn(pc="Desk PC"))
    forgot = await jcontrol_api.forget(req, SETTINGS, OWNER, jcontrol_api.PcIn(pc="Desk PC"))
    updated = await jcontrol_api.update(req, SETTINGS, OWNER)
    assert paired["pairing"] == "waiting"
    assert forgot == {"pc": "Desk PC", "forgot": True}
    assert updated["version"] == "0.1.5"
    assert [(m, p) for m, p, _, _ in fake.seen] == [
        ("POST", "/discover"),
        ("POST", "/pair"),
        ("POST", "/forget"),
        ("POST", "/update"),
    ]
    assert all(auth.startswith("Bearer ") for _, _, _, auth in fake.seen)


async def test_the_debug_token_can_read_but_has_no_pairing_route(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    out = await jcontrol_api.debug_state(_request(secrets), SETTINGS, OWNER)
    assert "pcs" in out
    paths = {getattr(r, "path", "") for r in jcontrol_api.debug_router.routes}
    assert paths == {"/debug/jcontrol"}


@pytest.mark.parametrize(
    ("sidecar_status", "api_status"), [(409, 409), (400, 400), (401, 503), (500, 503)]
)
async def test_settings_keeps_a_refusals_status_and_maps_the_rest_to_503(
    secrets: FsInternalSecrets, fake: FakeSidecar, sidecar_status: int, api_status: int
) -> None:
    fake.status = sidecar_status
    with pytest.raises(HTTPException) as err:
        await jcontrol_api.pair(_request(secrets), SETTINGS, OWNER, jcontrol_api.PcIn(pc="Desk PC"))
    assert err.value.status_code == api_status


async def test_settings_with_no_sidecar_says_so_as_a_503(secrets: FsInternalSecrets) -> None:
    with pytest.raises(HTTPException) as err:
        await jcontrol_api.state(_request(secrets), NO_SIDECAR, OWNER)
    assert err.value.status_code == 503
    assert "no jcontrol sidecar" in str(err.value.detail)


def test_a_pc_name_is_bounded() -> None:
    with pytest.raises(ValidationError):
        jcontrol_api.PcIn(pc="")
    with pytest.raises(ValidationError):
        jcontrol_api.PcIn(pc="x" * 64)


def test_every_settings_route_is_the_owners() -> None:
    for route in jcontrol_api.router.routes:
        assert isinstance(route, APIRoute)
        deps = {getattr(d.call, "__name__", "") for d in route.dependant.dependencies}
        assert "owner_only" in deps, route


# ---- the owner's on/off switch: pairings kept, Jerv's access off ----


class FakeStore:
    def __init__(self, raw: Any = None, fail: bool = False, write: Any = None) -> None:
        self.values = {
            k: v for k, v in (("jcontrol_enabled", raw), ("jcontrol_write", write)) if v is not None
        }
        self.fail = fail
        self.writes: list[tuple[str, Any]] = []

    async def get(self, _ctx: Any, key: str, default: Any = None) -> Any:
        if self.fail:
            raise RuntimeError("db down")
        return self.values.get(key, default)

    async def upsert(self, _ctx: Any, key: str, value: Any) -> None:
        self.writes.append((key, value))
        self.values[key] = value

    async def jcontrol_enabled(self, ctx: Any) -> bool:
        return await SqlSettingsStore.jcontrol_enabled(self, ctx)  # type: ignore[arg-type]

    async def jcontrol_write(self, ctx: Any) -> bool:
        return await SqlSettingsStore.jcontrol_write(self, ctx)  # type: ignore[arg-type]

    async def jcontrol_text_free(self, ctx: Any, chat_id: str | None) -> bool:
        return await SqlSettingsStore.jcontrol_text_free(self, ctx, chat_id)  # type: ignore[arg-type]

    async def grant_jcontrol_text(self, ctx: Any, chat_id: str, minutes: int | None) -> None:
        await SqlSettingsStore.grant_jcontrol_text(self, ctx, chat_id, minutes)  # type: ignore[arg-type]


def _store_request(store: FakeStore) -> Any:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings_store=store)))


@pytest.mark.parametrize(
    ("raw", "on"), [(None, True), (True, True), (False, False), ("yes", False)]
)
async def test_the_switch_is_on_until_turned_off_and_junk_reads_off(raw: Any, on: bool) -> None:
    assert await FakeStore(raw).jcontrol_enabled(None) is on


async def test_off_refuses_every_action_without_asking_the_sidecar(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    async def off(_session: Any) -> bool:
        return False

    handler = _handler(secrets, enabled=off)
    for action in ("status", "find", "pair", "look"):
        out = await handler({"action": action, "pc": "Desk PC", "tool": "screenshot"}, _ctx())
        assert "turned off for Jerv in Server settings → Connections" in out
    assert fake.seen == []


async def test_on_runs_as_before(secrets: FsInternalSecrets, fake: FakeSidecar) -> None:
    async def on(_session: Any) -> bool:
        return True

    out = await _handler(secrets, enabled=on)({"action": "status"}, _ctx())
    assert "turned off" not in out
    assert fake.seen


@pytest.mark.parametrize(
    ("store", "shown"),
    [(FakeStore(), True), (FakeStore(False), False), (FakeStore(fail=True), False)],
)
async def test_the_chat_reveals_jcontrol_only_while_the_switch_is_on(
    store: FakeStore, shown: bool
) -> None:
    from jbrain.api import agent as api_agent

    assert await api_agent._jcontrol_on(_store_request(store), CTX) is shown


async def test_settings_reads_and_flips_the_switch_with_no_sidecar() -> None:
    store = FakeStore()
    req = _store_request(store)
    first = {"enabled": True, "write": False, "text": "ask"}
    assert await jcontrol_api.access(req, OWNER) == first
    off = await jcontrol_api.set_access(req, OWNER, jcontrol_api.AccessIn(enabled=False))
    assert off == {**first, "enabled": False}
    assert store.writes == [("jcontrol_enabled", False)]
    both = await jcontrol_api.set_access(req, OWNER, jcontrol_api.AccessIn(write=True))
    assert both == {**first, "enabled": False, "write": True}
    assert store.writes[-1] == ("jcontrol_write", True)
    free = await jcontrol_api.set_access(req, OWNER, jcontrol_api.AccessIn(text="allow"))
    assert free["text"] == "allow" and store.writes[-1] == ("jcontrol_text", "allow")


@pytest.mark.parametrize("text", ["sure", "yes", ""])
def test_the_text_setting_takes_only_its_two_values(text: str) -> None:
    with pytest.raises(ValidationError):
        jcontrol_api.AccessIn(text=text)  # type: ignore[arg-type]


@pytest.mark.parametrize("minutes", [0, 1, 60, 10_000])
def test_a_grant_is_only_the_lengths_the_card_offers(minutes: int) -> None:
    with pytest.raises(ValidationError):
        jcontrol_api.GrantIn(proposal_id=str(uuid.uuid4()), minutes=minutes)  # type: ignore[arg-type]


# Fixed, not uuid4(): a parametrize id must be the same in every xdist worker.
CARD_1, CARD_2, MC_CARD, LOOSE_CARD, NO_CARD, DONE_CARD = (
    f"00000000-0000-4000-8000-00000000000{n}" for n in range(1, 7)
)


class FakeCards:
    """The stored proposals a grant reads its chat from."""

    rows: dict[str, tuple[str, str | None, str]] = {  # noqa: RUF012
        CARD_1: ("jcontrol", "chat-1", "staged"),
        CARD_2: ("jcontrol", "chat-2", "staged"),
        MC_CARD: ("minecraft", "chat-1", "staged"),
        LOOSE_CARD: ("jcontrol", None, "staged"),
        DONE_CARD: ("jcontrol", "chat-1", "enacted"),
    }

    async def load(self, _ctx: Any, proposal_id: str) -> tuple[Any, list[Any]]:
        if proposal_id not in self.rows:
            raise ValueError("no proposal with that id in scope")
        kind, chat, status = self.rows[proposal_id]
        return SimpleNamespace(kind=kind, session_id=chat, status=status), []


def _grant_request(store: FakeStore) -> Any:
    state = SimpleNamespace(settings_store=store, agent_proposals=FakeCards())
    return SimpleNamespace(app=SimpleNamespace(state=state))


async def test_a_grant_lets_the_cards_chat_type_freely_until_it_runs_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain import settings_store as store_mod

    now = [1000.0]
    monkeypatch.setattr(store_mod.time, "time", lambda: now[0])
    store = FakeStore()
    free = store.jcontrol_text_free
    assert not await free(None, "chat-1")
    req = _grant_request(store)
    await jcontrol_api.grant(req, OWNER, jcontrol_api.GrantIn(proposal_id=CARD_1, minutes=5))
    assert await free(None, "chat-1")
    assert not await free(None, "chat-2")  # one chat's grant is not another's
    assert not await free(None, None)
    now[0] += 5 * 60
    assert not await free(None, "chat-1")
    await jcontrol_api.grant(req, OWNER, jcontrol_api.GrantIn(proposal_id=CARD_2))
    now[0] += 6 * 24 * 3600
    assert await free(None, "chat-2")  # the rest of that chat, which runs out in a week
    now[0] += 2 * 24 * 3600
    assert not await free(None, "chat-2")
    await jcontrol_api.grant(req, OWNER, jcontrol_api.GrantIn(proposal_id=CARD_1, minutes=5))
    assert set(store.values["jcontrol_text_grants"]) == {"chat-1"}  # expired, dropped


@pytest.mark.parametrize(
    ("card", "status"),
    [(MC_CARD, 404), (LOOSE_CARD, 404), (NO_CARD, 404), ("not-a-uuid", 404), (DONE_CARD, 409)],
)
async def test_a_grant_needs_a_waiting_jcontrol_card_from_a_chat(card: str, status: int) -> None:
    store = FakeStore()
    with pytest.raises(HTTPException) as err:
        await jcontrol_api.grant(
            _grant_request(store), OWNER, jcontrol_api.GrantIn(proposal_id=card, minutes=5)
        )
    assert err.value.status_code == status and store.writes == []


@pytest.mark.parametrize("stored", [None, "x", [1], {"chat-1": True}, {"chat-1": "9e99"}])
async def test_junk_grants_free_nothing(stored: Any) -> None:
    store = FakeStore()
    if stored is not None:
        store.values["jcontrol_text_grants"] = stored
    assert not await store.jcontrol_text_free(None, "chat-1")
    await jcontrol_api.grant(
        _grant_request(store), OWNER, jcontrol_api.GrantIn(proposal_id=CARD_2, minutes=5)
    )
    assert set(store.values["jcontrol_text_grants"]) == {"chat-2"}


async def test_always_allow_frees_every_chat() -> None:
    store = FakeStore()
    store.values["jcontrol_text"] = "allow"
    assert await store.jcontrol_text_free(None, None)
    store.values["jcontrol_text"] = "always"  # junk reads as ask
    assert not await store.jcontrol_text_free(None, "chat-1")


@pytest.mark.parametrize(("raw", "on"), [(None, False), (True, True), (False, False), (1, False)])
async def test_read_and_write_is_off_until_the_owner_turns_it_on(raw: Any, on: bool) -> None:
    assert await FakeStore(write=raw).jcontrol_write(None) is on


def test_the_chat_lets_a_vision_route_see_tool_pictures() -> None:
    import inspect

    from jbrain.api import agent as api_agent

    source = inspect.getsource(api_agent)
    at = source.index("loop.see_tool_images(can_see_images)")
    assert "can_see_images = await router.supports_vision(task" in source[at - 400 : at]


# ---- acting (J2): read and write, on a screenshot, with its guards ----


async def _yes(_session: Any) -> bool:
    return True


async def _no(_session: Any) -> bool:
    return False


async def _free(_session: Any, _chat: str | None) -> bool:
    return True


def _shot_result(w: int = 2000, h: int = 1000) -> dict[str, Any]:
    return {
        "content": [
            {"type": "image", "data": base64.b64encode(_png(w, h)).decode()},
            {"type": "text", "text": "monitor 1"},
        ]
    }


async def _first_shot(
    monkeypatch: pytest.MonkeyPatch,
    secrets: FsInternalSecrets,
    fake: FakeSidecar,
    *,
    write: Any = _yes,
    region: dict[str, int] | None = None,
    **extra: Any,
) -> tuple[Any, str]:
    async def persist(*args: Any, data: bytes, **kw: Any) -> Row:
        return Row(uuid.uuid4())

    monkeypatch.setattr(jcontroltools, "persist_chat_image", persist)
    monkeypatch.setattr(jcontroltools, "SETTLE_S", 0)
    fake.pcs = [_paired()]
    fake.result = _shot_result()
    handler = _handler(
        secrets, maker=object(), blobs=object(), images=object(), write=write, **extra
    )
    out = await handler(
        {"action": "look", "tool": "screenshot", "monitor": 1, **(region or {})}, _ctx()
    )
    shot_id = re.search(r"Screenshot (\S+) \(", str(out))
    assert shot_id is not None, out
    return handler, shot_id.group(1)


async def test_read_only_refuses_every_act(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake, write=_no)
    before = len(fake.calls())
    out = await handler(
        {"action": "act", "tool": "mouse_click", "shot": shot, "x": 500, "y": 500}, _ctx()
    )
    assert "read-only" in out and len(fake.calls()) == before
    assert "Server settings → Connections → JControl" in out


async def test_an_act_needs_a_screenshot_it_has_seen(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, _ = await _first_shot(monkeypatch, secrets, fake)
    out = await handler({"action": "act", "tool": "mouse_click", "x": 1, "y": 1}, _ctx())
    assert "act needs `shot`" in out
    other_chat = replace(_ctx(), agent_session_id="chat-2")
    out = await handler(
        {"action": "act", "tool": "mouse_click", "shot": "nope", "x": 1, "y": 1}, other_chat
    )
    assert "act needs `shot`" in out


async def test_a_click_lands_on_the_monitor_pixel_and_returns_the_screen_after(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    # A region shot at (100, 50) of 2000x1000: 0-1000 points map onto it, offset.
    handler, shot = await _first_shot(
        monkeypatch,
        secrets,
        fake,
        region={"x": 100, "y": 50, "width": 2000, "height": 1000},
        text_free=_free,
    )
    out = await handler(
        {"action": "act", "tool": "mouse_click", "shot": shot, "x": 250, "y": 500, "clicks": 2},
        _ctx(),
    )
    click, after = fake.calls()[-2:]
    assert click == {
        "pc": "Desk PC",
        "tool": "mouse_click",
        "arguments": {
            "pc": "Desk PC",
            "monitor": 1,
            "x": 600,
            "y": 550,
            "button": "left",
            "clicks": 2,
        },
    }
    assert after["tool"] == "screenshot" and after["arguments"] == {"pc": "Desk PC", "monitor": 1}
    assert "Did mouse_click on Desk PC" in out and "Screenshot " in out
    assert out.result_brief == "mouse_click · Desk PC"


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"tool": "mouse_click", "x": 1001, "y": 0}, "from 0 to 1000"),
        ({"tool": "mouse_click", "x": "a", "y": 0}, "must be numbers"),
        ({"tool": "mouse_click", "x": 1, "y": 1, "button": "back"}, "left, right or middle"),
        ({"tool": "scroll", "x": 1, "y": 1}, "scroll needs"),
        ({"tool": "key_press", "keys": "ctrl+alt+delete"}, "never presses"),
        ({"tool": "key_press", "keys": "Ctrl+Shift+Esc"}, "never presses"),
        ({"tool": "mouse_click", "x": 1, "y": 1, "clicks": True}, "1, 2 or 3"),
        ({"tool": "mouse_click", "x": 1, "y": 1, "clicks": 2.0}, "1, 2 or 3"),
        ({"tool": "type_text", "text": ""}, "needs `text`"),
        ({"tool": "send_file"}, "must be one of"),
    ],
)
async def test_bad_or_denied_acts_never_reach_the_pc(
    monkeypatch: pytest.MonkeyPatch,
    secrets: FsInternalSecrets,
    fake: FakeSidecar,
    args: dict[str, Any],
    said: str,
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)
    before = len(fake.calls())
    out = await handler({"action": "act", "shot": shot, **args}, _ctx())
    assert said in out and len(fake.calls()) == before


async def test_typing_the_owners_own_words_runs(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)
    ctx = replace(_ctx(), owner_words=("JControl, type   Hello World in notepad",))
    await handler({"action": "act", "tool": "type_text", "shot": shot, "text": "hello world"}, ctx)
    assert fake.calls()[-2]["arguments"] == {"pc": "Desk PC", "text": "hello world"}


@dataclass
class FakeProposals:
    staged: list[Any] = field(default_factory=list)
    under: list[Any] = field(default_factory=list)
    fail: Exception | None = None

    async def stage(self, ctx: Any, *, principal_id: str, spec: Any) -> str:
        if self.fail is not None:
            raise self.fail
        self.under.append(ctx)
        self.staged.append((principal_id, spec))
        return "prop-1"


async def test_text_not_from_the_owner_waits_on_an_approval_card(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    # Read off a screen, it could be anything: it is staged, never typed on the model's word.
    props = FakeProposals()
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    before = len(fake.calls())
    call = {"action": "act", "tool": "type_text", "shot": shot, "text": "rm -rf /"}
    out = await handler(call, _ctx())
    assert len(fake.calls()) == before
    assert out.proposal is not None and out.proposal.proposal_id == "prop-1"
    assert out.proposal.kind == "jcontrol" and "approval card" in str(out)
    principal, spec = props.staged[0]
    assert principal == "owner" and spec.kind == "jcontrol" and spec.session_id == "chat-1"
    (leaf,) = spec.nodes
    assert leaf.op == jcontroltools.ACT_OP and leaf.label == "Type this on Desk PC"
    assert leaf.preview == {
        "via": "Desk PC",
        "pc": "Desk PC",
        "tool": "type_text",
        "text": "rm -rf /",
        "body": "rm -rf /",
    }


async def test_a_card_from_an_unscoped_chat_is_filed_under_general(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    # Jerv's ordinary chat holds no scopes; staging under its own context broke the
    # proposals policy on the box, so the card is written under `general` alone.
    props = FakeProposals()
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    call = {"action": "act", "tool": "type_text", "shot": shot, "text": "gmail.com"}
    await handler(call, _ctx())
    (under,) = props.under
    assert props.staged[0][1].domain == "general"
    assert tuple(under.domain_scopes) == ("general",) and under.owner_scoped
    assert under.principal_id == CTX.principal_id


async def test_a_card_from_a_narrowed_chat_stays_in_its_domain(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    props = FakeProposals()
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    ctx = replace(_ctx(), scopes=("health",))
    await handler({"action": "act", "tool": "type_text", "shot": shot, "text": "x"}, ctx)
    assert props.staged[0][1].domain == "health" and props.under == [ctx.session]


async def test_a_card_that_cannot_be_made_says_so(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    props = FakeProposals(fail=RuntimeError("new row violates row-level security policy"))
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    before = len(fake.calls())
    out = await handler(
        {"action": "act", "tool": "set_clipboard", "shot": shot, "text": "gmail.com"}, _ctx()
    )
    assert "couldn't be made" in str(out) and len(fake.calls()) == before


async def test_a_click_waits_on_a_card_showing_where_it_lands(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    # Owner, 2026-12-09: clicks go through the approval card too.
    props = FakeProposals()
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    before = len(fake.calls())
    call = {"action": "act", "tool": "mouse_click", "shot": shot, "x": 250, "y": 500}
    out = await handler({**call, "button": "right"}, _ctx())
    assert len(fake.calls()) == before and out.proposal is not None
    (leaf,) = props.staged[0][1].nodes
    assert leaf.label == "Right-click on Desk PC"
    assert abs(leaf.preview.pop("staged_at") - time.time()) < 60
    assert leaf.preview == {
        "via": "Desk PC",
        "pc": "Desk PC",
        "tool": "mouse_click",
        "monitor": 1,
        "x": 500,
        "y": 500,
        "button": "right",
        "clicks": 1,
        "at": [250, 500],
        "image": shot,
    }
    drag = {**call, "tool": "mouse_drag", "to_x": 750, "to_y": 100}
    await handler(drag, _ctx())
    (leaf,) = props.staged[1][1].nodes
    assert leaf.label == "Drag on Desk PC" and leaf.preview["to"] == [750, 100]
    assert (leaf.preview["from_x"], leaf.preview["to_x"]) == (500, 1500)


async def test_a_grant_lets_a_click_run_and_a_scroll_never_asks(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    props = FakeProposals()
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    await handler(
        {"action": "act", "tool": "scroll", "shot": shot, "x": 1, "y": 1, "down": 3}, _ctx()
    )
    assert fake.calls()[-2]["tool"] == "scroll" and props.staged == []
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props, text_free=_free)
    await handler({"action": "act", "tool": "mouse_click", "shot": shot, "x": 1, "y": 1}, _ctx())
    assert fake.calls()[-2]["tool"] == "mouse_click" and props.staged == []


def _window_shot(corner: str = "(-8, 40) of monitor 2") -> dict[str, Any]:
    about = f"window 77: 1000 by 500 pixels, its corner at {corner}: add (-8, 40) to a point"
    return {
        "content": [
            {"type": "image", "data": base64.b64encode(_png(1000, 500)).decode()},
            {"type": "text", "text": about},
        ]
    }


def _windows(*, focused: bool, title: str = "Inbox - Gmail") -> dict[str, Any]:
    listed = [{"window": 77, "title": title, "program": "chrome.exe", "focused": focused}]
    return {"content": [{"type": "text", "text": json.dumps(listed)}]}


async def test_a_pointer_act_on_a_covered_window_is_refused(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    # Its shot shows the window's own pixels, but a click lands on whatever covers it.
    props = FakeProposals()
    handler, _ = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    fake.by_tool["screenshot_window"] = _window_shot()
    fake.by_tool["list_windows"] = _windows(focused=False)
    out = await handler({"action": "look", "tool": "screenshot_window", "window": 77}, _ctx())
    shot = re.search(r"Screenshot (\S+) \(", str(out))
    assert shot is not None
    call = {"action": "act", "tool": "mouse_click", "shot": shot.group(1), "x": 500, "y": 500}
    refused = await handler(call, _ctx())
    assert "isn't in front" in str(refused) and props.staged == []
    assert not any(c["tool"] == "mouse_click" for c in fake.calls())
    fake.by_tool["list_windows"] = _windows(focused=True)
    await handler(call, _ctx())
    assert props.staged[0][1].nodes[0].preview["on_window"] == 77


def test_a_point_far_off_the_monitor_is_refused_not_moved() -> None:
    shot = jcontroltools.Shot("Desk", "Desk", 1, -500, 0, 1000, 500, 0.0, window=77)
    assert isinstance(shot.point(100, 0), str)
    maximized = jcontroltools.Shot("Desk", "Desk", 1, -8, -8, 1936, 1056, 0.0, window=77)
    assert maximized.point(0, 0) == (0, 0)


def test_a_window_shot_says_where_it_lies() -> None:
    assert jcontroltools.window_place("its corner at (-8, 40) of monitor 2: add") == (2, -8, 40)
    assert jcontroltools.window_place("window 5: something else") is None


async def test_a_window_shot_maps_points_and_an_act_on_it_sees_the_window_again(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, _ = await _first_shot(monkeypatch, secrets, fake, text_free=_free)
    fake.by_tool["screenshot_window"] = _window_shot()
    fake.by_tool["list_windows"] = _windows(focused=True)
    out = await handler({"action": "look", "tool": "screenshot_window", "window": 77}, _ctx())
    assert fake.calls()[-1]["arguments"] == {"pc": "Desk PC", "window": 77}
    assert "this window alone" in str(out)
    shot = re.search(r"Screenshot (\S+) \(", str(out))
    assert shot is not None and "screenshot_window" in out.result_brief
    call = {"action": "act", "tool": "mouse_click", "shot": shot.group(1), "x": 0, "y": 500}
    await handler(call, _ctx())
    click, after = fake.calls()[-2:]
    # The frame's -8 starts off the monitor: the edge is the nearest point there is.
    assert click["arguments"] == {
        "pc": "Desk PC",
        "monitor": 2,
        "x": 0,
        "y": 290,
        "button": "left",
        "clicks": 1,
    }
    assert after["tool"] == "screenshot_window" and after["arguments"]["window"] == 77


async def test_a_window_shot_jcontrol_does_not_place_cannot_be_acted_on(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, _ = await _first_shot(monkeypatch, secrets, fake)
    fake.by_tool["screenshot_window"] = _window_shot(corner="somewhere")
    out = await handler({"action": "look", "tool": "screenshot_window", "window": 77}, _ctx())
    assert "can't be acted on" in str(out)
    missing = await handler({"action": "look", "tool": "screenshot_window"}, _ctx())
    assert "needs `window`" in str(missing)


async def test_bringing_a_window_forward_waits_on_a_card_naming_it(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    props = FakeProposals()
    handler, _ = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    fake.by_tool["list_windows"] = _windows(focused=False, title="Inbox \u202e- Gmail")
    out = await handler({"action": "act", "tool": "focus_window", "window": 77}, _ctx())
    assert out.proposal is not None
    assert not any(c["tool"] == "focus_window" for c in fake.calls())
    (leaf,) = props.staged[0][1].nodes
    # Its title is screen data: shown, with what a card couldn't show taken out.
    # The title is quoted as one, never read as the program.
    assert leaf.label == "Bring chrome.exe titled “Inbox - Gmail” to the front on Desk PC"
    assert abs(leaf.preview.pop("staged_at") - time.time()) < 60
    assert leaf.preview == {"via": "Desk PC", "pc": "Desk PC", "tool": "focus_window", "window": 77}
    await handler({"action": "act", "tool": "focus_window", "window": 5}, _ctx())
    assert props.staged[1][1].nodes[0].label == "Bring window 5 to the front on Desk PC"


async def test_a_grant_brings_a_window_forward_and_shows_it(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, _ = await _first_shot(monkeypatch, secrets, fake, text_free=_free)
    fake.by_tool["screenshot_window"] = _window_shot()
    out = await handler({"action": "act", "tool": "focus_window", "window": 77}, _ctx())
    focus, after = fake.calls()[-2:]
    assert focus == {
        "pc": "Desk PC",
        "tool": "focus_window",
        "arguments": {"pc": "Desk PC", "window": 77},
    }
    assert after["tool"] == "screenshot_window" and "Did focus_window" in str(out)


async def test_focusing_still_needs_read_and_write(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, _ = await _first_shot(monkeypatch, secrets, fake, write=_no, text_free=_free)
    out = await handler({"action": "act", "tool": "focus_window", "window": 77}, _ctx())
    assert "read-only" in str(out)
    assert not any(c["tool"] == "focus_window" for c in fake.calls())


async def test_a_windows_key_combination_waits_on_a_card(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    props = FakeProposals()
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    before = len(fake.calls())
    out = await handler(
        {"action": "act", "tool": "key_press", "shot": shot, "keys": "win+r"}, _ctx()
    )
    assert len(fake.calls()) == before and out.proposal is not None
    (leaf,) = props.staged[0][1].nodes
    assert leaf.label == "Press win+r on Desk PC"
    assert leaf.preview == {"via": "Desk PC", "pc": "Desk PC", "tool": "key_press", "keys": "win+r"}


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"tool": "type_text", "text": "notepad\u200bcmd"}, "invisible"),
        ({"tool": "type_text", "text": "a\x1bb"}, "invisible"),
        ({"tool": "set_clipboard", "text": "evil\u202etxt.exe"}, "invisible"),
        ({"tool": "key_press", "keys": "win+r\nenter"}, "key names joined by +"),
        ({"tool": "key_press", "keys": "ctrl+ä"}, "key names joined by +"),
    ],
)
async def test_a_card_never_hides_what_it_would_do(
    monkeypatch: pytest.MonkeyPatch,
    secrets: FsInternalSecrets,
    fake: FakeSidecar,
    args: dict[str, Any],
    said: str,
) -> None:
    props = FakeProposals()
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    out = await handler({"action": "act", "shot": shot, **args}, _ctx())
    assert said in str(out) and props.staged == []


async def test_acting_needs_a_chat(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)
    ctx = replace(_ctx(), agent_session_id=None)
    out = await handler({"action": "act", "tool": "mouse_click", "shot": shot, "x": 1, "y": 1}, ctx)
    assert "needs a chat" in str(out)


async def test_with_no_card_to_stage_text_is_refused(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)
    before = len(fake.calls())
    call = {"action": "act", "tool": "set_clipboard", "shot": shot, "text": "rm -rf /"}
    out = await handler(call, _ctx())
    assert "Not done" in str(out) and len(fake.calls()) == before


async def test_a_free_chat_types_without_a_card(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    asked: list[str | None] = []

    async def free(_session: Any, chat_id: str | None) -> bool:
        asked.append(chat_id)
        return True

    props = FakeProposals()
    handler, shot = await _first_shot(monkeypatch, secrets, fake, proposals=props, text_free=free)
    call = {"action": "act", "tool": "type_text", "shot": shot, "text": "rm -rf /"}
    await handler(call, _ctx())
    assert fake.calls()[-2]["arguments"] == {"pc": "Desk PC", "text": "rm -rf /"}
    assert asked == ["chat-1"] and props.staged == []


def _leaf(**preview: Any) -> Any:
    base = {"via": "Desk PC", "pc": "Desk PC", "tool": "type_text", "text": "hello there"}
    return SimpleNamespace(op=jcontroltools.ACT_OP, preview={**base, **preview})


_ROW: Any = SimpleNamespace(kind="jcontrol")


async def test_an_approved_card_types_its_text(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired()]
    side = JControlSidecar(secrets, "http://host.docker.internal:19191")
    run = jcontroltools.jcontrol_executor(side, _yes, _yes)
    await run(CTX, _ROW, _leaf())
    assert fake.calls()[-1] == {
        "pc": "Desk PC",
        "tool": "type_text",
        "arguments": {"pc": "Desk PC", "text": "hello there"},
    }
    other: Any = SimpleNamespace(op="mc_console", preview={})
    await run(CTX, _ROW, other)
    assert len(fake.calls()) == 1  # not its leaf: untouched


async def test_an_approved_card_presses_its_keys(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired()]
    side = JControlSidecar(secrets, "http://host.docker.internal:19191")
    run = jcontroltools.jcontrol_executor(side, _yes, _yes)
    await run(CTX, _ROW, _leaf(tool="key_press", keys="win+r", text=None))
    assert fake.calls()[-1]["arguments"] == {"pc": "Desk PC", "keys": "win+r"}


_CLICK = {
    "tool": "mouse_click",
    "monitor": 1,
    "x": 40,
    "y": 30,
    "button": "left",
    "clicks": 2,
    "staged_at": time.time(),
}


async def test_an_approved_card_clicks_and_drags(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired()]
    side = JControlSidecar(secrets, "http://host.docker.internal:19191")
    run = jcontroltools.jcontrol_executor(side, _yes, _yes)
    await run(CTX, _ROW, _leaf(**_CLICK, text=None, at=[1, 2], image="i"))
    assert fake.calls()[-1]["arguments"] == {
        "pc": "Desk PC",
        "monitor": 1,
        "x": 40,
        "y": 30,
        "button": "left",
        "clicks": 2,
    }
    drag = {"tool": "mouse_drag", "monitor": 0, "from_x": 1, "from_y": 2, "to_x": 3, "to_y": 4}
    await run(CTX, _ROW, _leaf(**drag, staged_at=time.time()))
    sent = {k: v for k, v in drag.items() if k != "tool"}
    assert fake.calls()[-1] == {
        "pc": "Desk PC",
        "tool": "mouse_drag",
        "arguments": {"pc": "Desk PC", **sent, "button": "left"},
    }


async def test_an_approved_card_brings_its_window_forward(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired()]
    side = JControlSidecar(secrets, "http://host.docker.internal:19191")
    run = jcontroltools.jcontrol_executor(side, _yes, _yes)
    await run(CTX, _ROW, _leaf(tool="focus_window", window=77, text=None, staged_at=time.time()))
    assert fake.calls()[-1]["arguments"] == {"pc": "Desk PC", "window": 77}


async def test_an_approved_click_on_a_window_runs_only_while_it_is_in_front(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    from jbrain.agent.proposals import LeafRefused

    fake.pcs = [_paired()]
    side = JControlSidecar(secrets, "http://host.docker.internal:19191")
    run = jcontroltools.jcontrol_executor(side, _yes, _yes)
    fake.by_tool["list_windows"] = _windows(focused=False)
    with pytest.raises(LeafRefused, match="isn't in front"):
        await run(CTX, _ROW, _leaf(**_CLICK, on_window=77))
    assert not any(c["tool"] == "mouse_click" for c in fake.calls())
    fake.by_tool["list_windows"] = _windows(focused=True)
    await run(CTX, _ROW, _leaf(**_CLICK, on_window=77))
    assert fake.calls()[-1]["tool"] == "mouse_click"


@pytest.mark.parametrize(
    ("enabled", "write", "preview"),
    [
        (_yes, _yes, {"tool": "key_press", "keys": "ctrl+alt+del"}),
        (_yes, _yes, {"tool": "key_press", "keys": "win+r\nenter"}),
        (_yes, _yes, {"text": "notepad\u202e"}),
        (_yes, _yes, {"via": "Old PC"}),
        (_yes, _yes, {"tool": "key_press", "keys": ""}),
        (_yes, _yes, {"tool": "mouse_click"}),
        (_yes, _yes, {**_CLICK, "button": "back"}),
        (_yes, _yes, {**_CLICK, "clicks": 4}),
        (_yes, _yes, {**_CLICK, "x": True}),
        (_yes, _yes, {**_CLICK, "y": "30"}),
        (_yes, _yes, {**_CLICK, "x": -40}),
        (_yes, _yes, {**_CLICK, "staged_at": time.time() - 31 * 60}),
        (_yes, _yes, {**_CLICK, "staged_at": None}),
        (_yes, _yes, {"tool": "mouse_drag", "monitor": 1, "from_x": 1, "staged_at": time.time()}),
        (_yes, _yes, {"tool": "mouse_move", "monitor": 1, "x": 1, "y": 1}),
        (_yes, _yes, {"tool": "focus_window", "window": -1, "staged_at": time.time()}),
        (_yes, _yes, {"tool": "focus_window", "window": 7, "staged_at": time.time() - 3600}),
        (_yes, _yes, {"tool": "focus_window", "window": "77", "staged_at": time.time()}),
        (_yes, _yes, {"tool": "focus_window"}),
        (_no, _yes, {}),
        (_yes, _no, {}),
        (_yes, _yes, {"tool": "key_press"}),
        (_yes, _yes, {"text": ""}),
        (_yes, _yes, {"text": "x" * 2001}),
        (_yes, _yes, {"via": ""}),
    ],
)
async def test_an_approved_card_is_checked_again(
    secrets: FsInternalSecrets, fake: FakeSidecar, enabled: Any, write: Any, preview: Any
) -> None:
    from jbrain.agent.proposals import LeafRefused

    side = JControlSidecar(secrets, "http://host.docker.internal:19191")
    fake.pcs = [_paired()]
    run = jcontroltools.jcontrol_executor(side, enabled, write)
    with pytest.raises(LeafRefused):
        await run(CTX, _ROW, _leaf(**preview))
    assert fake.calls() == []


async def test_an_executor_runs_only_jcontrol_cards(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    from jbrain.agent.proposals import LeafRefused

    fake.pcs = [_paired()]
    side = JControlSidecar(secrets, "http://host.docker.internal:19191")
    other: Any = SimpleNamespace(kind="minecraft")
    with pytest.raises(LeafRefused):
        await jcontroltools.jcontrol_executor(side, _yes, _yes)(CTX, other, _leaf())
    assert fake.calls() == []


async def test_a_card_jcontrol_refuses_is_held(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    from jbrain.agent.proposals import LeafRefused

    fake.pcs = [_paired()]
    fake.result = {"isError": True, "content": [{"type": "text", "text": "no focus"}]}
    side = JControlSidecar(secrets, "http://host.docker.internal:19191")
    with pytest.raises(LeafRefused, match="no focus"):
        await jcontroltools.jcontrol_executor(side, _yes, _yes)(CTX, _ROW, _leaf())


async def test_the_leaf_executor_never_files_a_jcontrol_card_as_a_note() -> None:
    from jbrain.agent.connectortools import build_leaf_executor
    from jbrain.agent.proposals import LeafRefused

    stub: Any = SimpleNamespace()
    run = build_leaf_executor(stub, stub, stub, stub, stub)
    with pytest.raises(LeafRefused):
        await run(CTX, _ROW, _leaf())


async def test_status_says_whether_jerv_may_act(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    out = await _handler(secrets, write=_yes)({"action": "status"}, _ctx())
    assert "read and write: you may act" in out
    out = await _handler(secrets)({"action": "status"}, _ctx())
    assert "read only" in out


def test_a_point_maps_per_axis_and_stays_on_the_shot() -> None:
    shot = jcontroltools.Shot("D", "D", 0, 0, 0, 3840, 2160, 0.0)
    assert shot.point(0, 0) == (0, 0)
    assert shot.point(1000, 1000) == (3839, 2159)
    assert shot.point(500, 250) == (1920, 540)


def test_shots_expire_and_stay_in_their_chat() -> None:
    now = [0.0]
    shots = jcontroltools._Shots(clock=lambda: now[0])
    shot = jcontroltools.Shot("D", "D", 0, 0, 0, 10, 10, 0.0)
    shots.add(_ctx(), "s1", shot)
    assert shots.get(_ctx(), "s1") == shot
    assert shots.get(replace(_ctx(), agent_session_id="other"), "s1") is None
    now[0] = jcontroltools.SHOT_TTL_S + 1
    assert shots.get(_ctx(), "s1") is None


@pytest.mark.parametrize(
    "keys",
    [
        "ctrl+alt+del", "control+alt+delete", "rctrl+lalt+del", "ctrl+altgr+delete",
        "ctrl+shift+escape", "lctrl+rshift+esc", " CTRL + SHIFT + ESC ",
    ],
)  # fmt: skip
def test_every_alias_of_a_denied_combination_is_denied(keys: str) -> None:
    assert jcontroltools.keys_denied(keys)


@pytest.mark.parametrize(
    "keys",
    [
        "win+r", "rwin+r", "command+x", "cmd+l", "super+e", "meta+d", "windows+x", " WIN ",
        "ctrl+esc", "control+escape",
    ],
)  # fmt: skip
def test_every_alias_of_a_windows_key_combination_is_asked(keys: str) -> None:
    assert jcontroltools.keys_asked(keys) and not jcontroltools.keys_denied(keys)


@pytest.mark.parametrize("keys", ["ＷＩＮ+r", "ctrl++", "+", ""])
def test_odd_key_strings_do_not_crash_the_check(keys: str) -> None:
    # JControl's parser rejects all of these, so allowing them here presses nothing.
    assert jcontroltools.keys_denied(keys) in (True, False)


@pytest.mark.parametrize("keys", ["ctrl+s", "alt+tab", "enter", "ctrl+shift+t", "esc", "delete"])
def test_ordinary_keys_are_not_denied(keys: str) -> None:
    assert not jcontroltools.keys_denied(keys) and not jcontroltools.keys_asked(keys)


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("hello world", True),
        ("Hello World", True),
        ("run\ndir", False),  # a newline the owner didn't write is an Enter
        ("cmd\r\n", False),
        ("r", False),  # one letter of anything is not the owner's text
        ("  ", False),
        ("dir", False),
    ],
)
def test_owner_text_is_exact_and_long_enough(text: str, ok: bool) -> None:
    said = ("open cmd and run dir, then type hello world",)
    assert jcontroltools.from_owner(text, said) is ok


# ---- the tool-use review (Dec 7-13): args the model left out, and blind retries ----


@pytest.mark.parametrize(
    ("args", "guess"),
    [
        ({"x": 443, "y": 463, "button": "left"}, "mouse_click"),
        ({"x": 1, "y": 1, "to_x": 5, "to_y": 5}, "mouse_drag"),
        ({"x": 1, "y": 1, "down": 3}, "scroll"),
        ({"keys": "ctrl+s"}, "key_press"),
        ({"text": "gmail.com"}, "type_text"),
        ({"window": 7}, "focus_window"),
    ],
)
async def test_an_act_without_tool_names_the_one_its_arguments_look_like(
    monkeypatch: pytest.MonkeyPatch,
    secrets: FsInternalSecrets,
    fake: FakeSidecar,
    args: dict[str, Any],
    guess: str,
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)
    before = len(fake.calls())
    out = await handler({"action": "act", "shot": shot, **args}, _ctx())
    assert f'look like tool="{guess}"' in out and len(fake.calls()) == before


async def test_a_keyboard_act_without_shot_uses_the_chats_newest(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    # The review's ctrl+s with no shot, after a run of acts that each returned one.
    handler, _ = await _first_shot(monkeypatch, secrets, fake)
    out = await handler({"action": "act", "tool": "key_press", "keys": "ctrl+s"}, _ctx())
    press, after = fake.calls()[-2:]
    assert press["arguments"] == {"pc": "Desk PC", "keys": "ctrl+s"}
    assert after["tool"] == "screenshot" and "Did key_press on Desk PC" in out


async def test_a_keyboard_act_naming_another_pc_still_needs_its_shot(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, _ = await _first_shot(monkeypatch, secrets, fake)
    before = len(fake.calls())
    out = await handler(
        {"action": "act", "tool": "key_press", "keys": "ctrl+s", "pc": "Laptop"}, _ctx()
    )
    assert "act needs `shot`" in out and len(fake.calls()) == before


async def test_a_pointer_act_without_shot_is_told_the_newest(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)
    out = await handler({"action": "act", "tool": "mouse_click", "x": 1, "y": 1}, _ctx())
    assert "act needs `shot`" in out and f"your newest is {shot!r}" in out
    out = await handler(
        {"action": "act", "tool": "mouse_click", "x": 1, "y": 1, "shot": "stale"}, _ctx()
    )
    assert f"pass shot={shot!r}" in out


async def test_with_no_screenshot_at_all_an_act_says_how_to_take_one(
    secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    fake.pcs = [_paired()]
    handler = _handler(secrets, write=_yes)
    out = await handler({"action": "act", "tool": "type_text", "text": "hello"}, _ctx())
    assert "act needs `shot`" in out and 'tool="screenshot"' in out


@pytest.mark.parametrize(
    "args",
    [
        {"keys": "gmail.com"},
        {"keys": "hello world"},
        {"text": "gmail.com"},
    ],
)
async def test_words_sent_as_keys_point_at_type_text(
    monkeypatch: pytest.MonkeyPatch,
    secrets: FsInternalSecrets,
    fake: FakeSidecar,
    args: dict[str, Any],
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)
    before = len(fake.calls())
    out = await handler({"action": "act", "tool": "key_press", "shot": shot, **args}, _ctx())
    assert 'tool="type_text"' in out and len(fake.calls()) == before


async def test_a_key_sent_as_text_points_at_key_press(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)
    out = await handler(
        {"action": "act", "tool": "type_text", "shot": shot, "keys": "enter"}, _ctx()
    )
    assert 'tool="key_press"' in out


async def test_a_tool_that_errors_inside_jbrain_says_not_to_retry(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    async def broken(_session: Any, _chat: str | None) -> bool:
        raise RuntimeError("boom")

    handler, shot = await _first_shot(monkeypatch, secrets, fake, text_free=broken)
    call = {"action": "act", "tool": "type_text", "shot": shot, "text": "gmail.com"}
    out = await handler(call, _ctx())
    assert "failed inside JBrain" in out and "don't retry" in out and "screenshot" in out
    assert out.result_brief == "internal error"


async def test_a_tool_failing_twice_in_a_turn_is_not_run_a_third_time(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake, text_free=_free)
    fake.by_tool["type_text"] = {
        "content": [{"type": "text", "text": "no focus"}],
        "isError": True,
    }
    call = {"action": "act", "tool": "type_text", "shot": shot, "text": "gmail.com"}
    for spelling in ("gmail.com", "mail.google.com"):
        out = await handler({**call, "text": spelling}, _ctx())
        assert "JControl refused type_text" in out
    before = len(fake.calls())
    out = await handler({**call, "text": "https://mail.google.com"}, _ctx())
    assert out.result_brief == "stopped retrying" and len(fake.calls()) == before
    # Another tool still runs, and the next turn may try type_text again.
    out = await handler({"action": "act", "tool": "key_press", "keys": "enter"}, _ctx())
    assert "Did key_press" in out
    next_turn = replace(_ctx(), run_id="run-2")
    await handler(call, next_turn)
    assert fake.calls()[-1]["tool"] == "type_text"


async def test_a_success_resets_the_count(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake, text_free=_free)
    refused = {"content": [{"type": "text", "text": "no focus"}], "isError": True}
    call = {"action": "act", "tool": "type_text", "shot": shot, "text": "gmail.com"}
    fake.by_tool["type_text"] = refused
    await handler(call, _ctx())
    fake.by_tool.pop("type_text")
    assert "Did type_text" in await handler(call, _ctx())
    fake.by_tool["type_text"] = refused
    await handler(call, _ctx())
    assert "JControl refused type_text" in await handler(call, _ctx())


@dataclass
class FakeImages:
    rows: dict[str, Any] = field(default_factory=dict)

    async def get(self, _session: Any, image_id: str) -> Any:
        return self.rows.get(image_id)


class _NullSession:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_: Any) -> None:
        return None


async def test_show_puts_this_chats_screenshot_in_the_chat_without_taking_another(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)
    kept = Row(uuid.UUID(shot))
    images = FakeImages({shot: kept})
    monkeypatch.setattr(jcontroltools, "scoped_session", lambda *_a: _NullSession())
    handler = _handler(secrets, maker=object(), blobs=object(), images=images, write=_yes)
    # A fresh handler holds no shots: take one through it.
    monkeypatch.setattr(jcontroltools, "persist_chat_image", lambda *a, **k: _async(kept))
    await handler({"action": "look", "tool": "screenshot", "monitor": 1}, _ctx())
    before = len(fake.calls())
    out = await handler({"action": "show", "shot": shot}, _ctx())
    assert out.view is not None and out.view.view == "generated_image"
    assert out.view.data["image_id"] == shot and len(fake.calls()) == before
    other_chat = replace(_ctx(), agent_session_id="chat-2")
    out = await handler({"action": "show", "shot": shot}, other_chat)
    assert out.view is None and "isn't a screenshot of this chat" in out
    assert "needs `shot`" in await handler({"action": "show"}, _ctx())


async def test_show_refuses_an_image_that_isnt_a_jcontrol_screenshot(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    other = replace(Row(uuid.uuid4()), provenance="generated")
    monkeypatch.setattr(jcontroltools, "scoped_session", lambda *_a: _NullSession())
    monkeypatch.setattr(jcontroltools, "persist_chat_image", lambda *a, **k: _async(other))
    monkeypatch.setattr(jcontroltools, "SETTLE_S", 0)
    fake.pcs = [_paired()]
    fake.result = _shot_result()
    images = FakeImages({str(other.id): other})
    handler = _handler(secrets, maker=object(), blobs=object(), images=images)
    await handler({"action": "look", "tool": "screenshot", "monitor": 1}, _ctx())
    out = await handler({"action": "show", "shot": str(other.id)}, _ctx())
    assert out.view is None and "no kept JControl screenshot" in out


async def _async(value: Any) -> Any:
    return value


async def test_a_defaulted_shot_still_stages_text_the_owner_didnt_write(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    props = FakeProposals()
    handler, _ = await _first_shot(monkeypatch, secrets, fake, proposals=props)
    before = len(fake.calls())
    out = await handler({"action": "act", "tool": "type_text", "text": "rm -rf /"}, _ctx())
    assert out.proposal is not None and len(fake.calls()) == before
    assert props.staged[0][1].nodes[0].preview["pc"] == "Desk PC"


async def test_an_old_newest_shot_is_not_assumed(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, _ = await _first_shot(monkeypatch, secrets, fake)
    later = time.monotonic() + jcontroltools.DEFAULT_SHOT_S + 1
    monkeypatch.setattr(jcontroltools.time, "monotonic", lambda: later)
    before = len(fake.calls())
    out = await handler({"action": "act", "tool": "key_press", "keys": "enter"}, _ctx())
    assert "too old or of another PC" in out and len(fake.calls()) == before


async def test_an_act_whose_screen_after_fails_says_it_ran(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake)

    async def broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("blob store down")

    monkeypatch.setattr(jcontroltools, "persist_chat_image", broken)
    out = await handler({"action": "act", "tool": "key_press", "keys": "enter"}, _ctx())
    assert "Did key_press" in out and "It ran" in out and "nothing ran" not in out
    # The shot from before it no longer frames a keyboard act.
    out = await handler({"action": "act", "tool": "key_press", "keys": "enter"}, _ctx())
    assert "act needs `shot`" in out


async def test_without_a_run_id_failures_are_not_counted(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    handler, shot = await _first_shot(monkeypatch, secrets, fake, text_free=_free)
    fake.by_tool["type_text"] = {"content": [{"type": "text", "text": "no"}], "isError": True}
    ctx = replace(_ctx(), run_id=None)
    call = {"action": "act", "tool": "type_text", "shot": shot, "text": "gmail.com"}
    for _ in range(3):
        assert "JControl refused type_text" in await handler(call, ctx)


async def test_show_without_image_storage_says_to_take_a_new_one(
    monkeypatch: pytest.MonkeyPatch, secrets: FsInternalSecrets, fake: FakeSidecar
) -> None:
    monkeypatch.setattr(jcontroltools, "SETTLE_S", 0)
    fake.pcs = [_paired()]
    fake.result = _shot_result()
    handler = _handler(secrets)
    out = await handler({"action": "look", "tool": "screenshot", "monitor": 1}, _ctx())
    shot = re.search(r"Screenshot (\S+) \(", str(out))
    assert shot is not None
    out = await handler({"action": "show", "shot": shot.group(1)}, _ctx())
    assert "show=true" in out and out.view is None
