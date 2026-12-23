"""The chat gate in front of jerv's camera tools (DOOR_TALK_PLAN.md A1b).

A look or a move runs at once on a camera switched on in this chat (`cameras.chat_switches`);
on one switched off, it puts a card in the chat that switches it on. Both cards are the
`camera-talk` proposal kind, told apart by their op, so no new kind (and no migration) is
needed for the second: `camera_chat_on` turns the switch on, `camera_talk_grant` lends the
microphone and speaker for a set time and turns the switch on with it.

A turn with no chat (a background loop) has no switch to read and passes: only the owner's
own loops run there.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

import structlog

from jbrain.agent.contracts import ProposalRef
from jbrain.agent.jcontroltools import card_scope
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.proposals import NodeSpec, ProposalRepo, ProposalSpec
from jbrain.cameras.chat_switches import ChatCameras
from jbrain.cameras.config import CameraConfig, CameraStore

log = structlog.get_logger()

CAMERA_TALK_PROPOSAL_KIND = "camera-talk"
CAMERA_TALK_OP = "camera_talk_grant"
CAMERA_SEE_OP = "camera_chat_on"


class ChatCameraGate:
    def __init__(
        self,
        store: Callable[[], CameraStore],
        switches: ChatCameras,
        proposals: ProposalRepo | None,
    ) -> None:
        self._store = store
        self._switches = switches
        self._proposals = proposals

    async def on_in(self, ctx: ToolContext) -> set[str] | None:
        """The cameras this chat may use now, without a card; None for a turn with no chat,
        which every camera passes (see `check`)."""
        chat = ctx.agent_session_id
        if not chat:
            return None
        return await self._switches.on_in(self._store(), ctx.session, chat)

    async def check(self, camera: CameraConfig, ctx: ToolContext) -> ToolOutput | str | None:
        """None when this chat may use the camera now; otherwise the card asking for it."""
        chat = ctx.agent_session_id
        if not chat or await self._switches.is_on(self._store(), ctx.session, chat, camera.id):
            return None
        pid = ctx.session.principal_id
        if self._proposals is None or not pid:
            return (
                f"Camera {camera.name} is switched off in this chat, and the owner can't be"
                " asked here. They can switch it on in this chat's Settings."
            )
        label = f"Let this chat use camera {camera.name}"
        node = NodeSpec(
            id=str(uuid.uuid4()),
            type="leaf",
            op=CAMERA_SEE_OP,
            label=label,
            preview={"camera_id": camera.id, "camera": camera.name, "access": "see"},
        )
        domain, stager = card_scope(ctx)
        spec = ProposalSpec(
            kind="camera-talk",  # = CAMERA_TALK_PROPOSAL_KIND; a literal so the CHECK test sees it
            domain=domain,
            title=label,
            nodes=[node],
            provenance={"source": "chat"},
            session_id=chat,
        )
        try:
            prop_id = await self._proposals.stage(stager, principal_id=pid, spec=spec)
        except Exception as exc:  # noqa: BLE001 - "internal error" tells the model nothing
            log.warning("camera_chat.stage_failed", camera_id=camera.id, error=repr(exc))
            return (
                f"Camera {camera.name} is switched off in this chat and the card couldn't be"
                " made. Don't retry; tell the owner they can switch it on in this chat's Settings."
            )
        return ToolOutput(
            f"Not done yet: camera {camera.name} is switched off in this chat. A card in the"
            " chat asks the owner to switch it on; once they do, you hear back and can call this"
            " again. Don't stage it again; stop here and tell the owner it is waiting on them.",
            proposal=ProposalRef(proposal_id=prop_id, kind=CAMERA_TALK_PROPOSAL_KIND),
            result_brief="waiting on approval",
        )
