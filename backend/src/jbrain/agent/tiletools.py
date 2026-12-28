"""`ring_tile`: ring one of the owner's Tile trackers from the box (TILE_TRACKERS_PLAN.md T4).

The owner asked Jerv "Can you ring my keys?" (2026-12-28). Ringing shows nothing in the chat
and runs uncarded for the owner, and for nobody else. But whether it rang tells whether the
Tile is near the box, at home, so Jerv (and a task) rings only where location is allowed: the
same Location pass as `where_are_my_tiles` (`locationtools.location_refused`). A Tile's name
comes from the Tile app, so it is told the way that tool tells it (`locationtools.tile_name`).
"""

from __future__ import annotations

from typing import Any, Protocol

from jbrain.agent.locationtools import ChatSwitch, location_refused, tile_name
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.db.session import SessionContext
from jbrain.tile_trackers.ring import RingOutcome, outcome_text

#: Dropped from the registry when no ringer is wired (a test registry, a worker).
OPTIONAL_TILE_RING_TOOL = frozenset({"ring_tile"})


class Ringer(Protocol):
    async def linked(self, ctx: SessionContext) -> list[dict[str, str]]: ...

    async def ring(
        self, ctx: SessionContext, tile_uuid: str, *, volume: str = "high"
    ) -> RingOutcome: ...


def build_tile_ring_handlers(
    ringer: Ringer | None, chat_switch: ChatSwitch | None = None
) -> dict[str, ToolHandler]:
    if ringer is None:
        return {}

    async def ring_tile(arguments: dict[str, Any], ctx: ToolContext) -> ToolOutput:
        if ctx.session.principal_kind != "owner":
            return ToolOutput("Only the owner can ring a Tile.", failed=True)
        if ctx.persona_tools is not None:
            refused = await location_refused(ctx, chat_switch)
            if refused is not None:
                return refused
        owner = ctx.chat_session or ctx.session
        linked = await ringer.linked(owner)
        if not linked:
            return ToolOutput(
                "No Tile trackers are linked yet. The owner links them on the box in Settings,"
                " Tile trackers; never ask for the Tile password in chat.",
                result_brief="none linked",
                failed=True,
            )
        raw = arguments.get("tile")
        want = raw.strip().casefold() if isinstance(raw, str) else ""
        names = ", ".join(tile_name(r["name"]) for r in linked)
        exact = [r for r in linked if r["name"].casefold() == want]
        picked = exact or [r for r in linked if want and want in r["name"].casefold()]
        if len(picked) != 1:
            said = "Which Tile?" if picked or not want else "No linked Tile is named like that."
            return ToolOutput(
                f"{said} The linked ones: {names}. Ask the owner which, or call again with one.",
                result_brief="which Tile?",
                failed=True,
            )
        volume = arguments.get("volume")
        volume = volume if volume in ("low", "medium", "high") else "high"
        out = await ringer.ring(owner, picked[0]["tile_uuid"], volume=volume)
        text = outcome_text(RingOutcome(out.status, tile_name(out.name), out.detail))
        return ToolOutput(
            text, result_brief=out.status.replace("_", " "), failed=out.status != "rang"
        )

    return {"ring_tile": ring_tile}
