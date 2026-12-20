"""Jerv's `cast_to_tv`: a picture (or a few words) on one of the house's TVs, once the owner says
so (JPANEL_CAST_PLAN.md "Jerv's tool"; owner, 2026-12-20: "cast this image to my parents TV
should be all I have to say, and the approval … one-time or for the length of the conversation
… for that specific television").

A thin handler over `cast.service.CastService`, the same send the owner's Cast screen and the
debug console use, so the TV gate (idle or off, never over a show), the record and the week's
keep are one implementation. The frame is drawn when the tool is called and kept as a chat
image, so the card shows the owner exactly what the TV will get.

Each cast waits on an approval card in the chat unless the owner already answered one for that
TV with "This chat" (`SqlSettingsStore.cast_granted`, per chat AND per TV, so a grant for one
set never reaches another). `web`-classed like `panel_notify`: opt-in and jerv-only; the card is
the gate, not the policy, because what it guards is a screen in a room others share.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.chat_images import (
    ImageTooLarge,
    UndecodableImage,
    chat_image_view,
    persist_chat_image,
    resolve_source,
)
from jbrain.agent.contracts import ProposalRef
from jbrain.agent.jcontroltools import card_scope
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.proposals import (
    LeafExecutor,
    LeafRefused,
    NodeRow,
    NodeSpec,
    ProposalRepo,
    ProposalRow,
    ProposalSpec,
)
from jbrain.cast import frame as F
from jbrain.cast.service import (
    BODY_MAX,
    SECONDS_MAX,
    SECONDS_MIN,
    TITLE_MAX,
    CastRefused,
    CastService,
    CastView,
)
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from jbrain.storage import BlobStore

log = structlog.get_logger()

#: Dropped from the registry when the service is not wired (a test registry, a worker).
OPTIONAL_CAST_TOOL = frozenset({"cast_to_tv"})
CAST_PROPOSAL_KIND = "cast"
CAST_OP = "cast_frame"
#: The chat image the frame is kept as, so the card and the chat can show it.
PROVENANCE_CAST = "cast"
SECONDS_DEFAULT = 60
#: Said by the owner, never part of a TV's name: "my parents' TV" names the set "Parents".
_FILLER = frozenset({"the", "my", "our", "tv", "television", "screen", "s"})

Granted = Callable[[SessionContext, str | None, str], Awaitable[bool]]
Meta = Callable[[], Awaitable[str]]


def _words(name: str) -> tuple[str, ...]:
    """A TV name as the words that tell it apart, each without a plural or possessive s."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    return tuple(w.removesuffix("s") or w for w in words if w not in _FILLER)


def match_tv(tvs: list[dict[str, Any]], wanted: str) -> dict[str, Any] | str:
    """The one TV `wanted` names (its id, its name, or the owner's words for it), or why not."""
    by_id = [t for t in tvs if str(t.get("id")) == wanted]
    if by_id:
        return by_id[0]
    exact = [t for t in tvs if str(t.get("name") or "").casefold() == wanted.casefold()]
    if len(exact) == 1:
        return exact[0]
    want = set(_words(wanted))
    if want:
        same = [t for t in tvs if set(_words(str(t.get("name") or ""))) == want]
        if len(same) == 1:
            return same[0]
        near = [t for t in tvs if want <= set(_words(str(t.get("name") or "")))]
        if len(near) == 1:
            return near[0]
    names = ", ".join(repr(str(t.get("name") or t.get("id"))) for t in tvs) or "none"
    return f"No one TV is called {wanted!r}. The TVs the box can see: {names}."


def listing(tvs: list[dict[str, Any]]) -> str:
    if not tvs:
        return "The box can't see any TVs right now."
    lines = [f"- {t.get('name') or t.get('id')}: {_state_words(t)}" for t in tvs]
    return "The house's TVs, and whether each would take a cast now:\n" + "\n".join(lines)


def _state_words(tv: dict[str, Any]) -> str:
    state, why = str(tv.get("state") or "unknown"), str(tv.get("why") or "")
    if state == "idle":
        return "on and idle (would take it)"
    if state == "standby":
        return "off (a cast would wake it, and it stays on afterwards)"
    if state == "busy":
        return f"in use ({why}), won't take it"
    return f"not reachable ({why or 'unknown'})"


def outcome_words(view: CastView) -> tuple[str, bool]:
    """How the one TV took it, as the model should relay it, and whether it showed."""
    if not view.tvs:
        return "Nothing was cast.", False
    tv = view.tvs[0]
    if tv.outcome == "shown":
        return f"It's showing on {tv.name} for {view.seconds} s.", True
    if tv.outcome == "woke":
        return (
            f"{tv.name} was off; the cast woke it and it's showing for {view.seconds} s. The TV"
            " stays on afterwards until its remote or its sleep timer turns it off.",
            True,
        )
    if tv.outcome == "skipped":
        return f"{tv.name} didn't take it: {tv.why}. Nothing was cast.", False
    return f"Casting to {tv.name} failed: {tv.why}.", False


def refusal_words(exc: CastRefused) -> str:
    x = exc.extra
    if exc.reason == "too_long":
        return f"Not cast: `{x.get('field')}` is over {x.get('max_bytes')} bytes. Shorten it."
    if exc.reason == "bad_picture":
        return "Not cast: that picture can't be read."
    detail = ", ".join(f"{k}={v}" for k, v in x.items())
    return f"Not cast: {exc.reason}" + (f" ({detail})" if detail else "") + "."


def _seconds(raw: Any) -> int | str:
    if raw is None:
        return SECONDS_DEFAULT
    try:
        return max(SECONDS_MIN, min(SECONDS_MAX, int(raw)))
    except (TypeError, ValueError):
        return f"`seconds` must be a whole number ({SECONDS_MIN}-{SECONDS_MAX})."


async def _send(
    casts: CastService, tv_id: str, title: str, body: str, frame: bytes, seconds: int, meta: str
) -> CastView:
    # The frame was drawn whole when the tool ran, so the send only holds it to the screen.
    return await casts.send(
        sender="jerv",
        title=title or "A picture from Jerv",
        body=body,
        picture=None,
        tv_ids=[tv_id],
        seconds=seconds,
        meta=meta,
        frame=frame,
    )


def build_cast_handlers(
    casts: CastService,
    *,
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    images: GeneratedImageRepo,
    attachments: TurnAttachmentRepo,
    granted: Granted,
    meta: Meta,
    proposals: ProposalRepo | None,
) -> dict[str, ToolHandler]:
    """`granted` is the owner's "This chat" on an earlier card for that TV, read per call;
    `meta` is the frame's top line ("Jerv · via jbrain · 13:05"); `proposals` stages the card."""

    async def cast_to_tv(arguments: dict[str, Any], ctx: ToolContext) -> str | ToolOutput:
        try:
            tvs = list((await casts.tvs()).get("tvs") or [])
        except HTTPException as exc:
            return f"The TVs can't be reached right now ({exc.detail}). Tell the owner."
        wanted = str(arguments.get("tv") or "").strip()
        if not wanted:
            return ToolOutput(listing(tvs), result_brief=f"{len(tvs)} TVs")
        tv = match_tv(tvs, wanted)
        if isinstance(tv, str):
            return tv
        tv_id, tv_name = str(tv["id"]), str(tv.get("name") or "TV")
        state = str(tv.get("state") or "unknown")
        if state not in ("idle", "standby"):
            # The sidecar's gate would skip it anyway; saying so now spares the owner a card.
            return (
                f"Not cast: {tv_name} is {_state_words(tv)}. A cast never goes over something"
                " on screen. Tell the owner rather than retrying."
            )
        title = str(arguments.get("title") or "").strip()
        body = str(arguments.get("body") or "").strip()
        if len(title.encode()) > TITLE_MAX or len(body.encode()) > BODY_MAX:
            return f"`title` is at most {TITLE_MAX} bytes and `body` {BODY_MAX}."
        if body and not title:
            return "`body` goes under a `title`: give one."
        image_id = str(arguments.get("image_id") or "")
        attachment_id = str(arguments.get("attachment_id") or "")
        picture: bytes | None = None
        if image_id and attachment_id:
            return "Give image_id or attachment_id, not both."
        if image_id or attachment_id:
            found = await resolve_source(
                image_id,
                attachment_id,
                session_ctx=ctx.session,
                agent_session_id=ctx.agent_session_id,
                blobs=blobs,
                repo=images,
                attachments=attachments,
                maker=maker,
            )
            if isinstance(found, str):
                return found
            picture = found[0]
        if picture is None and not title:
            return "Give a picture to cast (image_id or attachment_id), or a title."
        seconds = _seconds(arguments.get("seconds"))
        if isinstance(seconds, str):
            return seconds
        top = await meta()
        try:
            # A picture alone fills the screen whole; with words, the box's notice layouts.
            if title:
                frame = await asyncio.to_thread(F.render, title, body, picture, meta=top)
            else:
                frame = await asyncio.to_thread(F.take, picture or b"")
        except F.FrameError:
            return "Not cast: that picture can't be read."
        try:
            row = await persist_chat_image(
                maker,
                ctx.session,
                blobs,
                images,
                data=frame,
                provenance=PROVENANCE_CAST,
                model="cast",
                prompt=title or f"Cast to {tv_name}",
            )
        except (UndecodableImage, ImageTooLarge):
            return "Not cast: the frame couldn't be kept."

        if await granted(ctx.session, ctx.agent_session_id, tv_id):
            try:
                view = await _send(casts, tv_id, title, body, frame, seconds, top)
            except CastRefused as exc:
                return ToolOutput(refusal_words(exc), result_brief=f"refused: {exc.reason}")
            except HTTPException as exc:
                return f"The TVs can't be reached right now ({exc.detail}). Nothing was cast."
            said, shown = outcome_words(view)
            return ToolOutput(
                said, view=chat_image_view(row), result_brief="shown" if shown else "not shown"
            )

        pid = ctx.session.principal_id
        if proposals is None or not pid:
            return (
                f"Not cast: casting to {tv_name} needs the owner's approval, and it can't be put"
                " to them here."
            )
        label = f"Cast to {tv_name}"
        node = NodeSpec(
            id=str(uuid.uuid4()),
            type="leaf",
            op=CAST_OP,
            label=label,
            preview={
                "tv_id": tv_id,
                "tv_name": tv_name,
                "woke": state == "standby",
                "image": str(row.id),
                "title": title,
                "body": title if not body else f"{title} · {body}",
                "text": body,
                "seconds": seconds,
                "meta": top,
            },
        )
        domain, stager = card_scope(ctx)
        spec = ProposalSpec(
            kind="cast",  # = CAST_PROPOSAL_KIND; a literal so the CHECK test sees it
            domain=domain,
            title=label,
            nodes=[node],
            provenance={"source": "chat"},
            session_id=ctx.agent_session_id,
        )
        try:
            prop_id = await proposals.stage(stager, principal_id=pid, spec=spec)
        except Exception as exc:  # noqa: BLE001 - "internal error" tells the model nothing
            log.warning("cast.stage_failed", tv=tv_id, error=repr(exc))
            return (
                f"Not cast: casting to {tv_name} needs the owner's approval and the card couldn't"
                " be made. Don't retry; tell the owner."
            )
        return ToolOutput(
            f"Not cast yet: it is on an approval card in the chat ({label}). It goes to"
            f" {tv_name} when the owner approves, and you hear the outcome then. Don't stage it"
            " again; stop here and tell the owner it is waiting on their approval.",
            proposal=ProposalRef(proposal_id=prop_id, kind=CAST_PROPOSAL_KIND),
            result_brief="waiting on approval",
        )

    return {"cast_to_tv": cast_to_tv}


def cast_executor(
    casts: CastService,
    *,
    maker: async_sessionmaker[AsyncSession],
    blobs: BlobStore,
    images: GeneratedImageRepo,
) -> LeafExecutor:
    """Cast an approved card's frame. The card is stored data, so its frame is read back from
    the chat image it names (owner-only, under the enacting owner's session) and drawn through
    `frame.take` again on the way out. A TV that has since become busy is skipped by the
    sidecar's own gate, and the leaf is held with its words rather than reported cast."""

    async def execute(ctx: SessionContext, proposal: ProposalRow, node: NodeRow) -> None:
        if node.op != CAST_OP:
            return
        if proposal.kind != CAST_PROPOSAL_KIND:
            raise LeafRefused("not a cast card")
        p = node.preview
        tv_id, image_id = str(p.get("tv_id") or ""), str(p.get("image") or "")
        if not tv_id or not image_id:
            raise LeafRefused("no TV or no picture on the card")
        async with scoped_session(maker, ctx) as s:
            row = await images.get(s, image_id)
        if row is None:
            raise LeafRefused("the picture on the card is gone")
        frame = await blobs.get(row.blob_sha256)
        seconds = _seconds(p.get("seconds"))
        try:
            view = await _send(
                casts,
                tv_id,
                str(p.get("title") or ""),
                str(p.get("text") or ""),
                frame,
                seconds if isinstance(seconds, int) else SECONDS_DEFAULT,
                str(p.get("meta") or ""),
            )
        except CastRefused as exc:
            raise LeafRefused(refusal_words(exc)) from None
        except HTTPException as exc:
            raise LeafRefused(f"the TVs can't be reached ({exc.detail})") from None
        said, shown = outcome_words(view)
        if not shown:
            raise LeafRefused(said)

    return execute
