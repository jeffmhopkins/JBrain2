"""A chat's per-camera switches (DOOR_TALK_PLAN.md A1b): the row and its windows, the gate in
front of camera_look and camera_move (a switched-off camera asks with a card, a switched-on one
runs), the card's executor switching it on, the Settings tab's routes (off also takes back the
microphone and speaker), and a task run's window."""

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.agent.cameraaudiotools import camera_talk_executor
from jbrain.agent.camerachat import (
    CAMERA_SEE_OP,
    CAMERA_TALK_OP,
    CAMERA_TALK_PROPOSAL_KIND,
    ChatCameraGate,
)
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.proposals import NodeRow, ProposalRow
from jbrain.api import camera_audio as api
from jbrain.api.deps import PrincipalInfo
from jbrain.cameras.chat_switches import CAMERA_CHAT_KEY, ChatCameras, RunCameraOpener
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.talk_grants import TalkGrants
from jbrain.db.session import SessionContext
from jbrain.settings_store import CAMERAS_KEY
from tests.unit.fakes import FakeSettingsStore

CTX = SessionContext(principal_id="owner", principal_kind="owner")
OWNER = PrincipalInfo(id="owner", kind="owner", label="owner")
CHAT = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-2222-3333-4444-555555555555"
CAM = CameraConfig(id="a1b2c3d4e5f6", name="Porch", host="192.168.1.40", user="r", password="p")
YARD = "0000000000aa"


def _store() -> FakeSettingsStore:
    store = FakeSettingsStore()
    store.values[CAMERAS_KEY] = [
        {"id": CAM.id, "name": "Porch", "host": "192.168.1.40", "user": "r", "password": "p"},
        {"id": YARD, "name": "Yard", "host": "192.168.1.41", "user": "r", "password": "p"},
    ]
    return store


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_a_switch_stays_on_until_off_and_a_window_ends_by_itself() -> None:
    store, clock = _store(), Clock()
    sw = ChatCameras(clock=clock)
    await sw.switch(store, CTX, CHAT, [CAM.id], on=True)
    await sw.switch(store, CTX, CHAT, [YARD], on=True, seconds=60)
    assert await sw.windows(store, CTX, CHAT) == {CAM.id: None, YARD: 1060.0}
    assert await sw.is_on(store, CTX, CHAT, CAM.id)
    assert not await sw.is_on(store, CTX, OTHER, CAM.id)
    assert not await sw.is_on(store, CTX, None, CAM.id)
    clock.now = 2000.0
    assert await sw.on_in(store, CTX, CHAT) == {CAM.id}
    # A task's window never shortens a switch the owner turned on.
    await sw.switch(store, CTX, CHAT, [CAM.id], on=True, seconds=60)
    assert await sw.windows(store, CTX, CHAT) == {CAM.id: None}
    await sw.switch(store, CTX, CHAT, [CAM.id], on=False)
    assert store.values[CAMERA_CHAT_KEY] == {}


async def test_junk_in_the_row_reads_as_off() -> None:
    store = _store()
    store.values[CAMERA_CHAT_KEY] = {CHAT: {CAM.id: "soon", YARD: True}, OTHER: "x"}
    assert await ChatCameras().on_in(store, CTX, CHAT) == set()


class FakeProposals:
    def __init__(self, fail: bool = False) -> None:
        self.staged: list[Any] = []
        self.fail = fail

    async def stage(self, ctx: SessionContext, *, principal_id: str, spec: Any) -> str:
        if self.fail:
            raise RuntimeError("db down")
        self.staged.append(spec)
        return "p-1"


def _ctx(chat: str | None = CHAT) -> ToolContext:
    return ToolContext(session=CTX, scopes=(), agent_session_id=chat)


async def test_the_gate_asks_with_a_card_for_a_camera_switched_off() -> None:
    store, props = _store(), FakeProposals()
    sw = ChatCameras()
    gate = ChatCameraGate(lambda: store, sw, props)  # type: ignore[arg-type]
    out = await gate.check(CAM, _ctx())
    assert isinstance(out, ToolOutput) and "switched off in this chat" in out
    assert out.proposal is not None and out.proposal.kind == CAMERA_TALK_PROPOSAL_KIND
    (spec,) = props.staged
    assert spec.kind == "camera-talk" and spec.session_id == CHAT
    assert spec.nodes[0].op == CAMERA_SEE_OP
    assert spec.nodes[0].preview == {"camera_id": CAM.id, "camera": "Porch", "access": "see"}
    await sw.switch(store, CTX, CHAT, [CAM.id], on=True)
    assert await gate.check(CAM, _ctx()) is None
    # A background loop has no chat and no switch.
    assert await gate.check(CAM, _ctx(None)) is None


async def test_the_gate_says_so_when_it_cannot_ask() -> None:
    store = _store()
    no_cards = ChatCameraGate(lambda: store, ChatCameras(), None)
    assert "can't be asked here" in str(await no_cards.check(CAM, _ctx()))
    broken = ChatCameraGate(lambda: store, ChatCameras(), FakeProposals(fail=True))  # type: ignore[arg-type]
    assert "couldn't be made" in str(await broken.check(CAM, _ctx()))


async def test_a_look_on_a_switched_off_camera_never_reaches_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.agent.cameratools import build_camera_handlers

    store = _store()
    opened: list[CameraConfig] = []

    def factory(camera: CameraConfig) -> Any:
        opened.append(camera)
        raise AssertionError("the camera must not be opened")

    origins = {CHAT: "chat", OTHER: "camera_alert"}

    async def origin(_ctx: SessionContext, chat: str) -> str | None:
        return origins.get(chat)

    gate = ChatCameraGate(lambda: store, ChatCameras(), FakeProposals())  # type: ignore[arg-type]
    handlers = build_camera_handlers(
        lambda: store,
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        camera_factory=factory,
        chat_origin=origin,
        gate=gate,
    )
    look = await handlers["camera_look"]({"camera": "Porch"}, _ctx())
    move = await handlers["camera_move"]({"camera": "Porch", "action": "home"}, _ctx())
    assert isinstance(look, ToolOutput) and look.proposal is not None
    assert isinstance(move, ToolOutput) and move.proposal is not None
    assert opened == []
    # The Camera alerts chat runs unattended on the owner's motion rules: it looks at once.
    with pytest.raises(AssertionError, match="must not be opened"):
        await handlers["camera_look"]({"camera": "Porch"}, _ctx(OTHER))
    assert opened == [CAM]
    assert "no camera called" in str(await handlers["camera_look"]({"camera": "Gate"}, _ctx()))


def _card(chat: str | None = CHAT) -> ProposalRow:
    return ProposalRow("p1", CAMERA_TALK_PROPOSAL_KIND, "staged", "general", "x", None, chat)


def _node(op: str) -> NodeRow:
    return NodeRow("n1", None, "leaf", op, "x", {"camera_id": CAM.id}, (), "approved")


async def test_either_card_switches_the_camera_on_and_only_the_talk_card_lends_audio() -> None:
    store, sw, grants = _store(), ChatCameras(), TalkGrants()
    run = camera_talk_executor(lambda: store, grants, sw)
    await run(CTX, _card(), _node(CAMERA_SEE_OP))
    assert await sw.is_on(store, CTX, CHAT, CAM.id)
    assert await grants.holder(store, CTX, CAM.id) is None
    await sw.switch(store, CTX, CHAT, [CAM.id], on=False)
    await run(CTX, _card(), _node(CAMERA_TALK_OP))
    assert await sw.is_on(store, CTX, CHAT, CAM.id)
    assert await grants.held_by(store, CTX, CAM.id, CHAT)


def _request(store: FakeSettingsStore, audio: object = None) -> Any:
    state = SimpleNamespace(
        settings_store=store,
        camera_chat_switches=ChatCameras(),
        camera_talk_grants=TalkGrants(),
        camera_audio=audio,
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


async def test_the_settings_tab_lists_each_camera_in_the_chat() -> None:
    store = _store()
    req = _request(store, audio=object())
    state = req.app.state
    await state.camera_chat_switches.switch(store, CTX, CHAT, [CAM.id], on=True)
    await state.camera_talk_grants.grant(store, CTX, YARD, OTHER, 15)
    out = await api.chat_cameras(CHAT, req, OWNER)
    assert out.audio is True
    porch, yard = out.cameras
    assert (porch.name, porch.on, porch.until, porch.talk_until) == ("Porch", True, None, None)
    assert (yard.on, yard.talk_elsewhere) == (False, True)
    with pytest.raises(HTTPException) as err:
        await api.chat_cameras("not-a-chat", req, OWNER)
    assert err.value.status_code == 404


async def test_switching_off_also_takes_back_the_microphone() -> None:
    store = _store()
    req = _request(store)
    state = req.app.state
    await state.camera_talk_grants.grant(store, CTX, CAM.id, CHAT, 15)
    await api.switch_chat_camera(CHAT, CAM.id, api.SwitchIn(on=True), req, OWNER)
    assert await state.camera_chat_switches.is_on(store, CTX, CHAT, CAM.id)
    await api.switch_chat_camera(CHAT, CAM.id, api.SwitchIn(on=False), req, OWNER)
    assert not await state.camera_chat_switches.is_on(store, CTX, CHAT, CAM.id)
    assert await state.camera_talk_grants.holder(store, CTX, CAM.id) is None
    # Another chat's hold is not this chat's to give back.
    await state.camera_talk_grants.grant(store, CTX, CAM.id, OTHER, 15)
    await api.switch_chat_camera(CHAT, CAM.id, api.SwitchIn(on=False), req, OWNER)
    assert await state.camera_talk_grants.held_by(store, CTX, CAM.id, OTHER)
    with pytest.raises(HTTPException) as err:
        await api.switch_chat_camera(CHAT, "nope", api.SwitchIn(on=True), req, OWNER)
    assert err.value.status_code == 404


async def test_a_task_run_gets_every_camera_for_its_window_only() -> None:
    store, clock = _store(), Clock()
    sw = ChatCameras(clock=clock)
    await RunCameraOpener(lambda: store, sw).open_for_run(CTX, CHAT, 600)
    assert await sw.windows(store, CTX, CHAT) == {CAM.id: 1600.0, YARD: 1600.0}
    await sw.switch(store, CTX, CHAT, [CAM.id], on=True)
    await RunCameraOpener(lambda: store, sw).close_for_run(CTX, CHAT)
    # The run's windows end; the switch the owner turned on mid-run stays.
    assert await sw.windows(store, CTX, CHAT) == {CAM.id: None}
    empty = FakeSettingsStore()
    await RunCameraOpener(lambda: empty, sw).open_for_run(CTX, CHAT, 600)
    assert CAMERA_CHAT_KEY not in empty.values
