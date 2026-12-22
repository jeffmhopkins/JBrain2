"""`camera_look` and `camera_move` against a fake Thingino camera: the camera picked by
name, a still kept as a chat image and handed to a seeing model, percent mapped to motor
steps and clamped at the ends, and every failure a clean observation. The stored-image
write is faked here (the real one is covered with grab_frame's against Postgres)."""

import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from jbrain.agent import cameratools
from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.cameratools import NO_CAMERAS, build_camera_handlers
from jbrain.agent.chat_images import UndecodableImage
from jbrain.agent.crewroles import NEVER_CREW_TOOLS
from jbrain.agent.loop import ToolContext
from jbrain.agent.readtools import OPTIONAL_CAMERA_TOOLS, TOOLS_DIR
from jbrain.agent.toolfile import load_tool
from jbrain.agent.toolregistry import RegisteredTool, ToolRegistry, load_registry
from jbrain.cameras.config import CameraConfig
from jbrain.cameras.thingino import ThinginoCamera
from jbrain.db.session import SessionContext
from jbrain.settings_store import CAMERAS_KEY
from tests.unit.fake_thingino import HOME, STEPS_PAN, STEPS_TILT, FakeThingino
from tests.unit.fakes import FakeSettingsStore

CTX = SessionContext(principal_id="owner", principal_kind="owner")


@dataclass
class Row:
    id: uuid.UUID
    width: int = 64
    height: int = 36
    kind: str = "generate"
    prompt: str = ""
    model: str = "thingino"
    seed: int = 0
    provenance: str = "camera"


def _ctx(*, can_see: bool = False) -> ToolContext:
    return ToolContext(session=CTX, scopes=(), agent_session_id="chat-1", can_see_images=can_see)


def _entry(name: str, host: str = "192.168.1.40") -> dict[str, str]:
    return {"id": name.lower(), "name": name, "host": host, "user": "root", "password": "hunter2"}


async def _no_sleep(_s: float) -> None:
    return None


class Rig:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, names: tuple[str, ...] = ("Porch",)):
        self.store = FakeSettingsStore()
        self.store.values[CAMERAS_KEY] = [_entry(n) for n in names]
        self.fake = FakeThingino()
        self.kept: list[dict[str, Any]] = []
        self.opened: list[CameraConfig] = []

        async def persist(*_a: Any, data: bytes, **kw: Any) -> Row:
            self.kept.append({"data": data, **kw})
            return Row(uuid.uuid4(), provenance=kw["provenance"])

        monkeypatch.setattr(cameratools, "persist_chat_image", persist)

        def factory(camera: CameraConfig) -> ThinginoCamera:
            self.opened.append(camera)
            return ThinginoCamera(
                camera.host,
                camera.user,
                camera.password,
                transport=self.fake.transport(),
                sleep=_no_sleep,
            )

        handlers = build_camera_handlers(
            lambda: self.store,
            object(),  # type: ignore[arg-type]
            object(),  # type: ignore[arg-type]
            object(),  # type: ignore[arg-type]
            camera_factory=factory,
        )
        self._look = handlers["camera_look"]
        self._move = handlers["camera_move"]

    # Typed loosely: a result is a ToolOutput or a plain error string, and the tests read both.
    async def look(self, arguments: dict, ctx: ToolContext) -> Any:
        return await self._look(arguments, ctx)

    async def move(self, arguments: dict, ctx: ToolContext) -> Any:
        return await self._move(arguments, ctx)


# --- the sidecars ---------------------------------------------------------------------


async def _noop(_arguments: dict, _ctx: Any) -> str:
    return ""


def test_the_sidecars_are_web_class_and_the_move_is_side_effecting() -> None:
    look = load_tool(TOOLS_DIR / "camera_look.tool").spec
    move = load_tool(TOOLS_DIR / "camera_move.tool").spec
    assert look.permission == move.permission == "web"
    assert look.side_effecting is False and move.side_effecting is True
    assert move.params["required"] == ["action"]
    # No enums: gpt-oss's grammar path crashes on an enum among many optional fields.
    assert not any("enum" in p for p in move.params["properties"].values())


def test_jerv_holds_them_and_no_helper_does(tmp_path: Path) -> None:
    assert {"camera_look", "camera_move"} <= JERV_TOOLS
    assert {"camera_look", "camera_move"} <= NEVER_CREW_TOOLS
    registry = ToolRegistry(
        [
            RegisteredTool(toolfile=load_tool(TOOLS_DIR / f"{n}.tool"), handler=_noop)
            for n in ("camera_look", "camera_move")
        ]
    )
    assert not registry.allowed_names(scopes=("general", "health", "finance", "location")) & {
        "camera_look",
        "camera_move",
    }
    (tmp_path / "camera_look.tool").write_text(
        (TOOLS_DIR / "camera_look.tool").read_text(encoding="utf-8"), encoding="utf-8"
    )
    assert "camera_look" not in load_registry(tmp_path, {}, optional=OPTIONAL_CAMERA_TOOLS)


# --- choosing a camera ----------------------------------------------------------------


async def test_with_no_cameras_both_tools_say_where_to_add_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch, names=())
    assert await rig.look({}, _ctx()) == NO_CAMERAS
    assert await rig.move({"action": "where"}, _ctx()) == NO_CAMERAS
    assert "Settings" in NO_CAMERAS


async def test_one_camera_is_used_unnamed_and_several_are_listed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch, names=("Porch",))
    assert "Porch" in await rig.move({"action": "where"}, _ctx())
    rig = Rig(monkeypatch, names=("Porch", "Garage"))
    assert await rig.look({}, _ctx()) == "Which camera? Set up: Porch, Garage."
    unknown = await rig.look({"camera": "attic"}, _ctx())
    assert unknown == "There is no camera called 'attic'. Set up: Porch, Garage."
    await rig.move({"camera": "  garage ", "action": "where"}, _ctx())
    assert rig.opened[-1].name == "Garage"


# --- camera_look ----------------------------------------------------------------------


async def test_a_seeing_model_gets_the_still_attached_and_a_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    out = await rig.look({"camera": "porch"}, _ctx(can_see=True))
    assert rig.kept[0]["provenance"] == "camera"
    assert rig.kept[0]["data"].startswith(b"\xff\xd8")
    assert "It is attached" in out and "Porch" in out
    assert out.images and out.images[0].media_type == "image/jpeg"
    assert out.view is not None and out.view.view == "generated_image"
    assert out.result_brief.startswith("image_id ")


async def test_a_blind_model_is_pointed_at_analyze_image(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    out = await rig.look({}, _ctx(can_see=False))
    assert not out.images
    assert "analyze_image with source_image_id" in out
    assert out.view is not None


async def test_an_unreachable_camera_is_a_clean_observation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    rig.fake.password = "changed"
    out = await rig.look({}, _ctx())
    assert out.startswith("Couldn't get a still from camera Porch:")
    assert "password" in out and not rig.kept


async def test_an_undecodable_still_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)

    async def refuse(*_a: Any, **_k: Any) -> Row:
        raise UndecodableImage("That isn't a picture.")

    monkeypatch.setattr(cameratools, "persist_chat_image", refuse)
    assert await rig.look({}, _ctx()) == "That isn't a picture."


# --- camera_move ----------------------------------------------------------------------


async def test_where_reads_the_position_as_percent(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    out = await rig.move({"action": "where", "look_after": True}, _ctx())
    assert str(out) == "Camera Porch is at pan 50%, tilt 50%."
    assert out.result_brief == "pan 50%, tilt 50%"
    # `where` never moves, and never takes a still even when asked.
    assert rig.fake.motor_calls() == [] and not rig.kept


@pytest.mark.parametrize(
    ("direction", "dx", "dy"),
    [("right", 400, 0), ("left", -400, 0), ("up", 0, 100), ("down", 0, -100)],
)
async def test_a_nudge_is_ten_percent_of_travel_by_default(
    monkeypatch: pytest.MonkeyPatch, direction: str, dx: int, dy: int
) -> None:
    rig = Rig(monkeypatch)
    out = await rig.move({"action": "nudge", "direction": direction}, _ctx())
    assert rig.fake.motor_calls() == [{"d": "g", "x": str(dx), "y": str(dy)}]
    assert out.startswith("Moved camera Porch; it is now at")


async def test_a_nudge_is_clamped_at_the_end_of_travel(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    rig.fake.x = STEPS_PAN - 100
    out = await rig.move({"action": "nudge", "direction": "right", "amount_pct": 50}, _ctx())
    assert rig.fake.motor_calls() == [{"d": "g", "x": "100", "y": "0"}]
    assert "pan 100%" in out
    again = await rig.move({"action": "nudge", "direction": "right"}, _ctx())
    assert again == "Already as far right as it goes (pan 100%, tilt 50%)."
    assert len(rig.fake.motor_calls()) == 1


async def test_a_nudge_amount_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    await rig.move({"action": "nudge", "direction": "up", "amount_pct": 0.01}, _ctx())
    assert rig.fake.motor_calls() == [{"d": "g", "x": "0", "y": "10"}]


async def test_a_nudge_needs_a_direction(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    out = await rig.move({"action": "nudge", "direction": "sideways"}, _ctx())
    assert out == "nudge needs a direction: left, right, up or down."


async def test_goto_maps_percent_to_steps_and_clamps(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    out = await rig.move({"action": "goto", "pan_pct": 25, "tilt_pct": 150}, _ctx())
    assert rig.fake.motor_calls() == [{"d": "x", "x": str(STEPS_PAN // 4), "y": str(STEPS_TILT)}]
    assert "pan 25%, tilt 100%" in out


async def test_goto_keeps_the_axis_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    await rig.move({"action": "goto", "tilt_pct": 0}, _ctx())
    assert rig.fake.motor_calls() == [{"d": "x", "x": str(HOME[0]), "y": "0"}]


async def test_goto_needs_a_position(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    out = await rig.move({"action": "goto", "pan_pct": "left", "tilt_pct": True}, _ctx())
    assert out == "goto needs pan_pct, tilt_pct or both (0-100)."


async def test_home_recalibrates_and_returns_home(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    rig.fake.x, rig.fake.y = 0, 0
    out = await rig.move({"action": "home"}, _ctx())
    assert [c["d"] for c in rig.fake.motor_calls()] == ["r", "x"]
    assert "pan 50%, tilt 50%" in out


async def test_look_after_takes_a_still_in_the_same_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = Rig(monkeypatch)
    out = await rig.move(
        {"action": "nudge", "direction": "left", "look_after": True}, _ctx(can_see=True)
    )
    assert out.startswith("Moved camera Porch; it is now at pan 40%, tilt 50%. Took a still")
    assert out.images and rig.kept and rig.fake.logins == 1


async def test_an_unknown_action_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    assert await rig.move({"action": "spin"}, _ctx()) == (
        "action must be one of: nudge, goto, home, where."
    )
    assert rig.opened == []


@pytest.mark.parametrize(("action", "verb"), [("where", "read"), ("home", "move")])
async def test_a_motor_error_is_a_clean_observation(
    monkeypatch: pytest.MonkeyPatch, action: str, verb: str
) -> None:
    rig = Rig(monkeypatch)
    rig.fake.motor_error = "motor busy"
    out = await rig.move({"action": action}, _ctx())
    assert out == f"Couldn't {verb} camera Porch: the camera said: motor busy."


async def test_cameras_are_read_at_call_time(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch, names=())
    assert await rig.look({}, _ctx()) == NO_CAMERAS
    rig.store.values[CAMERAS_KEY] = [_entry("Porch")]
    out = await rig.look({}, replace(_ctx(), can_see_images=False))
    assert "Porch" in out


async def test_the_default_factory_dials_the_saved_camera() -> None:
    camera = CameraConfig("a", "Porch", "192.168.1.40", "root", "pw")
    async with cameratools._default_factory(camera) as cam:  # noqa: SLF001
        assert isinstance(cam, ThinginoCamera)
