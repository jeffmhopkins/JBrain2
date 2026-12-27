"""Jerv's location reads behind the chat's Location switch (agent/location_pass.py).

Handler-level, reusing the location tools' fakes: a persona that names a location tool on its
closed list is held to its turn's pass whatever its scopes. Off on a screen, the card and the
turn ends; off with nobody to tap it, the line saying so; a task never reads. Allowed, the read
runs as the full owner with place names held to general + location, and only for the owner's
own device: a named subject is refused before any read.
"""

from datetime import timedelta

import pytest

from jbrain.agent.health_pass import HELPERS_FIRST
from jbrain.agent.location_pass import (
    ASK_VIEW,
    ASKED,
    LOCATION_TOOLS,
    NAME_SCOPES,
    OFF,
    OFF_TASK,
    OWNER_ONLY,
    LocationPass,
)
from jbrain.agent.locationtools import build_location_handlers
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.db.session import SessionContext
from jbrain.locations import LatestPlace, require_full_owner
from jbrain.models.note_conversation import AWAITING_OWNER
from tests.unit.test_locationtools import (
    _NOW,
    FakeDevices,
    FakeEntities,
    FakeLocations,
    _near,
    _RecordingLocations,
)

JERV_SESSION = SessionContext(principal_kind="owner", principal_id="p1", owner_scoped=True)


def _jerv(
    granted: LocationPass | None,
    *,
    session: SessionContext = JERV_SESSION,
    sid: str | None = "8b0f0d5e-4a8e-4b4f-9f6e-1b1d6b1c2a3f",
    crew: object | None = None,
) -> ToolContext:
    return ToolContext(
        session=session,
        scopes=(),
        agent_session_id=sid,
        persona_tools=frozenset(LOCATION_TOOLS | {"web_search"}),
        location_access=granted,
        crew=crew,  # type: ignore[arg-type]
    )


def _handlers(locations: FakeLocations, switch_on: bool | None = None):  # noqa: ANN202
    asked: list[ToolContext] = []

    async def switch(ctx: ToolContext) -> bool:
        asked.append(ctx)
        return bool(switch_on)

    handlers = build_location_handlers(
        locations,  # type: ignore[arg-type]
        FakeDevices(owner_subjects=["s-me"]),  # type: ignore[arg-type]
        FakeEntities(),  # type: ignore[arg-type]
        None,
        None,
        None,
        None,
        switch if switch_on is not None else None,
    )
    return handlers, asked


def _home() -> _RecordingLocations:
    return _RecordingLocations(
        latest=LatestPlace("p1", "Home", _NOW - timedelta(minutes=1)),
        near=_near(_NOW - timedelta(seconds=30), 30.0),
    )


@pytest.mark.parametrize("tool", sorted(LOCATION_TOOLS))
async def test_off_on_a_screen_raises_the_card_and_ends_the_turn(tool: str) -> None:
    loc = FakeLocations()
    handlers, _ = _handlers(loc)
    out = await handlers[tool]({"place": "Home"}, _jerv(LocationPass(allowed=False, can_ask=True)))
    assert isinstance(out, ToolOutput) and str(out) == ASKED
    assert out.halt == AWAITING_OWNER and out.hold_round
    assert out.view is not None and out.view.view == ASK_VIEW
    assert out.view.data["session_id"] == "8b0f0d5e-4a8e-4b4f-9f6e-1b1d6b1c2a3f"
    assert loc.within_calls == [] and loc.dwell_calls == [] and loc.nearby_calls == []


async def test_each_card_carries_its_own_ask_id() -> None:
    handlers, _ = _handlers(FakeLocations())
    ctx = _jerv(LocationPass(allowed=False, can_ask=True))
    first = await handlers["where_was_i"]({}, ctx)
    second = await handlers["where_was_i"]({}, ctx)
    assert isinstance(first, ToolOutput) and isinstance(second, ToolOutput)
    assert first.view and second.view
    assert first.view.data["ask_id"] != second.view.data["ask_id"]


@pytest.mark.parametrize(
    ("granted", "said"),
    [
        (LocationPass(allowed=False), OFF),
        (LocationPass(allowed=False, task=True), OFF_TASK),
    ],
)
async def test_off_with_nobody_to_ask_says_why(granted: LocationPass, said: str) -> None:
    loc = FakeLocations()
    handlers, _ = _handlers(loc)
    out = await handlers["location_history"]({}, _jerv(granted))
    assert isinstance(out, ToolOutput) and out.failed and str(out) == said
    assert out.view is None and loc.within_calls == []


async def test_a_card_needs_a_chat_to_answer_in() -> None:
    handlers, _ = _handlers(FakeLocations())
    out = await handlers["where_was_i"](
        {}, _jerv(LocationPass(allowed=False, can_ask=True), sid=None)
    )
    assert isinstance(out, ToolOutput) and str(out) == OFF


async def test_helpers_are_collected_before_asking() -> None:
    class Crew:
        def uncollected(self) -> bool:
            return True

    handlers, _ = _handlers(FakeLocations())
    ctx = _jerv(LocationPass(allowed=False, can_ask=True), crew=Crew())
    out = await handlers["where_was_i"]({}, ctx)
    assert isinstance(out, ToolOutput) and out.failed and str(out) == HELPERS_FIRST


async def test_allowed_reads_as_the_full_owner_with_names_held_to_general_and_location() -> None:
    loc = _home()
    handlers, _ = _handlers(loc)
    out = await handlers["where_was_i"]({}, _jerv(LocationPass(allowed=True)))
    assert "You is at Home" in out
    (seen,) = loc.ctxs
    assert not seen.owner_scoped and tuple(seen.domain_scopes) == NAME_SCOPES
    assert seen.principal_id == "p1"
    require_full_owner(seen)


@pytest.mark.parametrize("subject", ["Quorra", "Tamsin's phone", "Jeff's iPad"])
async def test_jerv_never_reads_another_persons_location(subject: str) -> None:
    loc = _home()
    handlers, _ = _handlers(loc)
    for tool in ("location_history", "time_at_place", "find_when_at"):
        out = await handlers[tool]({"subject": subject, "place": "Home"}, _jerv(LocationPass(True)))
        assert isinstance(out, ToolOutput) and out.failed and str(out) == OWNER_ONLY
    assert loc.ctxs == [] and loc.within_calls == [] and loc.dwell_calls == []


@pytest.mark.parametrize("subject", ["", "me", "Me", "you", " I "])
async def test_the_owner_may_name_himself(subject: str) -> None:
    loc = _home()
    handlers, _ = _handlers(loc)
    out = await handlers["location_history"]({"subject": subject}, _jerv(LocationPass(True)))
    assert str(out) != OWNER_ONLY


async def test_a_background_turn_reads_its_chats_own_switch() -> None:
    loc = _home()
    handlers, asked = _handlers(loc, switch_on=True)
    out = await handlers["where_was_i"]({}, _jerv(None))
    assert "You is at Home" in out and len(asked) == 1
    off, _ = _handlers(FakeLocations(), switch_on=False)
    refused = await off["where_was_i"]({}, _jerv(None))
    assert isinstance(refused, ToolOutput) and str(refused) == OFF


async def test_no_switch_reader_reads_nothing() -> None:
    loc = FakeLocations()
    handlers, _ = _handlers(loc)
    out = await handlers["where_was_i"]({}, _jerv(None))
    assert isinstance(out, ToolOutput) and str(out) == OFF


async def test_a_non_owner_holding_the_grant_is_refused() -> None:
    loc = FakeLocations()
    handlers, _ = _handlers(loc)
    token = SessionContext(principal_kind="capability_token")
    out = await handlers["where_was_i"]({}, _jerv(LocationPass(True), session=token))
    assert isinstance(out, ToolOutput) and out.failed and "isn't available" in out
    assert loc.latest_subjects == []


@pytest.mark.parametrize("tool", ["where_is", "device_status", "home_status", "save_place"])
async def test_the_household_tools_stay_shut_to_jerv(tool: str) -> None:
    # Not on Jerv's list, and even named there they fall to the scope rule, which an
    # empty-scope chat fails.
    loc = FakeLocations()
    handlers, _ = _handlers(loc)
    ctx = _jerv(LocationPass(True))
    wider = ToolContext(
        session=ctx.session,
        scopes=(),
        agent_session_id=ctx.agent_session_id,
        persona_tools=frozenset({tool}),
        location_access=LocationPass(True),
    )
    out = await handlers[tool]({"subject": "me", "name": "Home"}, wider)
    assert isinstance(out, ToolOutput) and out.failed and "isn't available" in out


async def test_a_brain_chat_is_untouched_by_the_switch() -> None:
    # Curator is a wildcard (no persona list): its location scope decides, never a pass.
    loc = _home()
    handlers, _ = _handlers(loc)
    brain = ToolContext(
        session=SessionContext(
            principal_kind="owner", owner_scoped=True, domain_scopes=("general", "location")
        ),
        scopes=("general", "location"),
        location_access=LocationPass(allowed=False, can_ask=True),
    )
    out = await handlers["where_was_i"]({}, brain)
    assert "You is at Home" in out
