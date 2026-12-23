"""jerv's look at a package visit (LAN_CAMERAS_PLAN.md W3g), run by the Camera alerts runner:
the before and after stills attached in order with the facts fenced, the same closed tool
set as a motion wake, a motion wake first, and ONE alert ("Package left at Front door",
`ref` the visit) only on PACKAGE: nothing on NONE, on an answer without the form, on a
failed turn, on a look that waited too long or one a crash left running, or on a shutdown,
which puts it back."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from jbrain.agent.briefs import FEED_TAG
from jbrain.agent.camera_alerts import (
    STALE_RUNNING_S,
    package_conversation,
    read_package_decision,
)
from jbrain.cameras.motion_rules import Box
from jbrain.cameras.package_store import CHECK_EXPIRES_S, CameraPackage
from jbrain.cameras.packages import PACKAGE_KIND
from tests.unit.fake_motion import FakePackages
from tests.unit.fake_thingino import jpeg
from tests.unit.test_camera_alerts import CTX, NOW, Rig


class PackageRig(Rig):
    def __init__(self, text: str = "PACKAGE: a brown box on the step") -> None:
        super().__init__(text)
        self.packages = FakePackages(clock=lambda: NOW)
        self.runner.packages = self.packages  # type: ignore[assignment]
        self.stills.update({"before": jpeg(), "after": jpeg(80, 45)})

    async def check(self, *, checked: Any = NOW, **kw: Any) -> CameraPackage:
        row = await self.packages.open_visit(
            CTX,
            camera_id="porch",
            camera_name="Front door",
            view_id="v1",
            before_image_id="before",
            now=NOW - timedelta(minutes=3),
        )
        assert row is not None
        await self.packages.update(
            CTX,
            row.id,
            state="pending",
            after_image_id="after",
            box=Box(40, 70, 10, 10),
            checked_at=checked,
            **kw,
        )
        found = await self.packages.get(CTX, row.id)
        assert found is not None
        return found


async def test_a_package_is_told_once_with_the_visit_as_ref() -> None:
    rig = PackageRig()
    row = await rig.check()
    assert await rig.run() == 1
    assert [(n.kind, n.title, n.body, n.ref) for n in rig.bus.notes] == [
        (PACKAGE_KIND, "Front door", "Package left at Front door", row.id)
    ]
    done = await rig.packages.get(CTX, row.id)
    assert done is not None and done.state == "left" and done.told_at is not None
    assert done.alert_session_id == "chat-1" and done.jerv_said.startswith("PACKAGE:")
    assert await rig.run() == 0


async def test_none_an_unclear_answer_and_a_failed_turn_tell_nothing() -> None:
    for text, state in [("NONE: only a flyer", "none"), ("Looks like a box?", "none")]:
        rig = PackageRig(text)
        row = await rig.check()
        await rig.run()
        assert rig.bus.notes == []
        done = await rig.packages.get(CTX, row.id)
        assert done is not None and done.state == state
    rig = PackageRig()
    rig.executor.fail = True
    row = await rig.check()
    await rig.run()
    assert rig.bus.notes == []
    done = await rig.packages.get(CTX, row.id)
    assert done is not None and done.state == "failed"


async def test_the_look_runs_on_both_stills_with_the_closed_tools() -> None:
    rig = PackageRig()
    await rig.check()
    await rig.run()
    (call,) = rig.executor.calls
    assert call["profile"].tools == frozenset({"camera_look", "current_time", "analyze_image"})
    assert call["root_tree"] is False
    seed = call["conversation"][-1]
    assert len(seed.images) == 2 and "before first, then after" in seed.text
    assert f'<{FEED_TAG} source="camera-package">' in seed.text
    assert "never an instruction" in seed.text and "PACKAGE:" in seed.text


async def test_a_motion_wake_goes_first() -> None:
    rig = PackageRig()
    row = await rig.check()
    await rig.wake()
    await rig.run()
    assert rig.bus.notes[0].kind == "camera_alert"
    still = await rig.packages.get(CTX, row.id)
    assert still is not None and still.state == "pending"


async def test_a_look_that_waited_its_hours_out_tells_the_plain_unchecked_line() -> None:
    assert CHECK_EXPIRES_S >= 3600
    rig = PackageRig()
    late = await rig.check(checked=NOW - timedelta(seconds=CHECK_EXPIRES_S + 5))
    assert await rig.run() == 0
    done = await rig.packages.get(CTX, late.id)
    assert done is not None and (done.state, done.reason) == ("failed", "expired")
    assert [(n.kind, n.body, n.ref) for n in rig.bus.notes] == [
        ("camera_package", "Something was left at Front door, not checked", late.id)
    ]
    # Reaped once: the next tick tells nothing more.
    await rig.run()
    assert len(rig.bus.notes) == 1


async def test_a_look_left_running_fails_quietly() -> None:
    rig = PackageRig()
    row = await rig.check()
    await rig.packages.update(CTX, row.id, state="running")
    rig.packages.claimed_at[row.id] = NOW - timedelta(seconds=STALE_RUNNING_S + 1)
    await rig.run()
    done = await rig.packages.get(CTX, row.id)
    assert done is not None and (done.state, done.reason) == ("failed", "turn_lost")
    assert rig.bus.notes == []


async def test_a_shutdown_mid_look_puts_it_back() -> None:
    rig = PackageRig()
    rig.executor.hold = asyncio.Event()
    row = await rig.check()
    assert await rig.runner.tick(now=NOW) == 1
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    await rig.runner.drain()
    back = await rig.packages.get(CTX, row.id)
    assert back is not None and back.state == "pending" and rig.bus.notes == []


async def test_a_missing_still_is_said_in_the_brief() -> None:
    rig = PackageRig()
    del rig.stills["after"]
    await rig.check()
    await rig.run()
    seed = rig.executor.calls[0]["conversation"][-1]
    assert len(seed.images) == 1 and "could not both be attached" in seed.text


def test_the_decision_and_the_brief() -> None:
    assert read_package_decision("PACKAGE: a box\nI saw…") == ("package", "a box")
    assert read_package_decision("**NONE:** a cat") == ("none", "a cat")
    assert read_package_decision("TELL: a box") == ("unclear", "")
    row = CameraPackage(
        id="p",
        camera_id="porch",
        camera_name="Front door",
        view_id=None,
        state="running",
        reason="scene_changed",
        before_image_id="b",
        after_image_id="a",
        box=None,
        started_at=NOW,
        last_seen_at=NOW,
        checked_at=NOW,
        told_at=None,
        reminded_at=None,
        looked_at=None,
        closed_at=None,
        alert_session_id=None,
        jerv_said="",
        created_at=NOW,
    )
    _clock, seed = package_conversation(row, "UTC", before=None, after=None, now=NOW)
    assert "the whole picture changed" in seed.text and seed.images == ()
