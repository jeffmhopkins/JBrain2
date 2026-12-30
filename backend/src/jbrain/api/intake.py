"""Guided-intake share links: owner management + public redeem (W1).

Owner routes (mint / list / get / revoke links, list sessions + submissions, read a
transcript) are owner-gated and run under the owner's full-owner RLS context. Redeem
is intentionally unauthenticated — the link secret IS the credential — and binds a
NON-owner `intake_link` principal scoped to one session (the chat turn + capture land
in W3). The show-once secret is returned only at mint (#14); to re-send, re-mint.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import UTC, datetime  # noqa: TC003 - Pydantic needs the runtime symbol
from typing import Annotated, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from jbrain import model_calls
from jbrain.agent.agents import agent_for_intake
from jbrain.agent.contracts import ReasoningReclassify, TextDelta, UsageEvent
from jbrain.agent.loop import AgentLoop, guardrails_for_effort
from jbrain.agent.proposals import ProposalRepo
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.api.client_ip import device_key, from_internet
from jbrain.api.deps import AuthRepoDep, OwnerDep, PrincipalDep, SettingsDep
from jbrain.api.session_cookie import session_token, set_session_cookie
from jbrain.auth import service as auth_service
from jbrain.db.session import SessionContext, intake_context
from jbrain.intake import service, turn
from jbrain.intake.materialize import materialize_submission
from jbrain.intake.persona import brief_from_snapshot, build_intake_system_prompt
from jbrain.intake.service import IntakeLinkConfig, IntakeRepo, IntakeSessionState
from jbrain.llm import LlmRouter
from jbrain.llm.slot_roles import SlotRole

log = structlog.get_logger()


router = APIRouter()


def get_intake_repo(request: Request) -> IntakeRepo:
    return cast(IntakeRepo, request.app.state.intake_repo)


IntakeRepoDep = Annotated[IntakeRepo, Depends(get_intake_repo)]


async def _intake_session(principal: PrincipalDep, repo: IntakeRepoDep) -> IntakeSessionState:
    """Resolve the calling intake cookie to its own session, or 403. The principal is
    per-session, so the principal IS the session identity — no path param to match."""
    if principal.kind != "intake_link":
        raise HTTPException(status_code=403, detail="not an intake session")
    state = await repo.session_state(principal.id)
    if state is None:
        raise HTTPException(status_code=403, detail="no intake session")
    return state


async def _intake_kind(principal: PrincipalDep) -> None:
    """The kind check alone, as a route dependency: it runs before the body is validated,
    so any other cookie is a 403 rather than a 422 that tells it the route's schema."""
    if principal.kind != "intake_link":
        raise HTTPException(status_code=403, detail="not an intake session")


def _owner_ctx(principal_id: str) -> SessionContext:
    # Full owner (owner_scoped=False): is_full_owner() is true, so the management
    # routes see every link/session/submission.
    return SessionContext(principal_id=principal_id, principal_kind="owner")


class MintLinkRequest(BaseModel):
    # Optional (general intake): omit for a collection not about a specific person.
    subject_id: str | None = Field(default=None)
    domain_code: str = Field(min_length=1, max_length=64)
    fields_brief: str = Field(min_length=1, max_length=8000)
    persona_brief: str = Field(default="", max_length=8000)
    opening_blurb: str = Field(default="", max_length=8000)
    label: str = Field(default="", max_length=128)
    max_runs: int = Field(ge=1, le=1000)
    # Defaults to 4x max_runs when omitted (§4): the opens ceiling is higher than the
    # submission ceiling so abandoned opens don't starve real submissions.
    max_opens: int | None = Field(default=None, ge=1, le=10000)
    bind_on_first: bool
    capture_enterer_name: bool = True
    disclose_owner_identity: bool = False
    # 15 minutes to 30 days; a link must be time-boxed (no never-expiring grant).
    ttl_hours: float = Field(default=24.0, ge=0.25, le=24 * 30)


class MintLinkOut(BaseModel):
    id: str
    label: str
    expires_at: datetime
    # The bearer secret — shown EXACTLY once, never recoverable from the list.
    secret: str


class LinkOut(BaseModel):
    id: str
    subject_id: str | None
    domain_code: str
    label: str
    fields_brief: str
    persona_brief: str
    opening_blurb: str
    max_runs: int
    runs_used: int
    max_opens: int
    opens_used: int
    bind_on_first: bool
    capture_enterer_name: bool
    disclose_owner_identity: bool
    status: str
    created_at: datetime
    expires_at: datetime


class SessionOut(BaseModel):
    id: str
    link_id: str
    opened_at: datetime
    status: str


class SubmissionOut(BaseModel):
    id: str
    link_id: str
    session_id: str
    enterer_name: str
    draft: dict
    status: str
    proposal_id: str | None
    note_ids: list[str]
    created_at: datetime
    updated_at: datetime


class SubmissionDetailOut(SubmissionOut):
    transcript: list


class RedeemRequest(BaseModel):
    secret: str = Field(min_length=1, max_length=1024)  # unauthenticated, so bounded


class RedeemOut(BaseModel):
    session_id: str
    link_id: str
    opening_blurb: str
    capture_enterer_name: bool
    disclose_owner_identity: bool


def _link_out(r: service.IntakeLinkRecord) -> LinkOut:
    return LinkOut(
        id=r.id,
        subject_id=r.subject_id,
        domain_code=r.domain_code,
        label=r.label,
        fields_brief=r.fields_brief,
        persona_brief=r.persona_brief,
        opening_blurb=r.opening_blurb,
        max_runs=r.max_runs,
        runs_used=r.runs_used,
        max_opens=r.max_opens,
        opens_used=r.opens_used,
        bind_on_first=r.bind_on_first,
        capture_enterer_name=r.capture_enterer_name,
        disclose_owner_identity=r.disclose_owner_identity,
        status=r.status,
        created_at=r.created_at,
        expires_at=r.expires_at,
    )


def _submission_out(r: service.IntakeSubmissionRecord) -> SubmissionOut:
    return SubmissionOut(
        id=r.id,
        link_id=r.link_id,
        session_id=r.session_id,
        enterer_name=r.enterer_name,
        draft=r.draft,
        status=r.status,
        proposal_id=r.proposal_id,
        note_ids=r.note_ids,
        created_at=r.created_at,
        updated_at=r.updated_at,
    )


@router.post("/intake/links", status_code=201)
async def mint_link(body: MintLinkRequest, owner: OwnerDep, repo: IntakeRepoDep) -> MintLinkOut:
    """Mint a guided-intake link (owner only). Returns the secret exactly once.

    The user-facing path mints via an agent-staged, owner-approved Proposal (W4); this
    direct route is the owner-only primitive that path calls on approval."""
    config = IntakeLinkConfig(
        subject_id=body.subject_id or None,
        domain_code=body.domain_code,
        label=body.label,
        persona_brief=body.persona_brief,
        fields_brief=body.fields_brief,
        opening_blurb=body.opening_blurb,
        max_runs=body.max_runs,
        max_opens=body.max_opens if body.max_opens is not None else body.max_runs * 4,
        bind_on_first=body.bind_on_first,
        ttl_hours=body.ttl_hours,
        capture_enterer_name=body.capture_enterer_name,
        disclose_owner_identity=body.disclose_owner_identity,
    )
    try:
        secret, record = await service.mint_intake_link(repo, _owner_ctx(owner.id), config)
    except (IntegrityError, ValueError) as exc:
        # An unknown/malformed subject_id or unknown domain_code — the owner can't mint a
        # link attributed to a subject/domain that doesn't exist (firewall integrity, §7).
        raise HTTPException(status_code=400, detail="unknown or invalid subject or domain") from exc
    return MintLinkOut(
        id=record.id, label=record.label, expires_at=record.expires_at, secret=secret
    )


@router.get("/intake/links")
async def list_links(owner: OwnerDep, repo: IntakeRepoDep) -> list[LinkOut]:
    """Every link, newest first — metadata only, never a secret."""
    return [_link_out(r) for r in await repo.list_links(_owner_ctx(owner.id))]


@router.get("/intake/links/{link_id}")
async def get_link(link_id: str, owner: OwnerDep, repo: IntakeRepoDep) -> LinkOut:
    record = await repo.get_link(_owner_ctx(owner.id), link_id)
    if record is None:
        raise HTTPException(status_code=404, detail="unknown link")
    return _link_out(record)


@router.delete("/intake/links/{link_id}", status_code=204)
async def revoke_link(link_id: str, owner: OwnerDep, repo: IntakeRepoDep) -> None:
    """Revoke a link (owner only). 404 on an unknown / already-revoked id."""
    if not await service.revoke_intake_link(repo, _owner_ctx(owner.id), link_id):
        raise HTTPException(status_code=404, detail="unknown link")


@router.get("/intake/links/{link_id}/sessions")
async def list_sessions(link_id: str, owner: OwnerDep, repo: IntakeRepoDep) -> list[SessionOut]:
    """The link's opened sessions (the owner's conversation browse, #15)."""
    rows = await repo.list_sessions(_owner_ctx(owner.id), link_id)
    return [
        SessionOut(id=r.id, link_id=r.link_id, opened_at=r.opened_at, status=r.status) for r in rows
    ]


@router.get("/intake/links/{link_id}/submissions")
async def list_submissions(
    link_id: str, owner: OwnerDep, repo: IntakeRepoDep
) -> list[SubmissionOut]:
    """The link's captured submissions, newest first (transcripts read separately)."""
    return [_submission_out(r) for r in await repo.list_submissions(_owner_ctx(owner.id), link_id)]


@router.get("/intake/submissions/{submission_id}")
async def get_submission(
    submission_id: str, owner: OwnerDep, repo: IntakeRepoDep
) -> SubmissionDetailOut:
    """One submission with its full transcript (the per-submission deep view, #15)."""
    record = await repo.get_submission(_owner_ctx(owner.id), submission_id)
    if record is None:
        raise HTTPException(status_code=404, detail="unknown submission")
    base = _submission_out(record)
    return SubmissionDetailOut(**base.model_dump(), transcript=record.transcript or [])


class MaterializeOut(BaseModel):
    proposal_id: str


@router.post("/intake/submissions/{submission_id}/materialize", status_code=201)
async def materialize(
    submission_id: str, owner: OwnerDep, request: Request, repo: IntakeRepoDep
) -> MaterializeOut:
    """Materialize a captured submission into an owner Proposal (#4/#10 — the OWNER step,
    separate from the stranger's capture). The transcript is read behind the materializer's
    data/instruction boundary; attribution is set from the link, not the transcript. 404 on
    an unknown / already-materialized submission."""
    proposal_id = await materialize_submission(
        intake=repo,
        proposals=cast(ProposalRepo, request.app.state.agent_proposals),
        router=cast(LlmRouter, request.app.state.llm_router),
        ctx=_owner_ctx(owner.id),
        submission_id=submission_id,
    )
    if proposal_id is None:
        raise HTTPException(status_code=404, detail="unknown or already-materialized submission")
    return MaterializeOut(proposal_id=proposal_id)


class PatchIntakeConfigRequest(BaseModel):
    """The constrained, owner-editable fields of a staged intake-link Proposal (§7).
    subject/domain are NOT here — they are fixed at staging and re-validated at mint."""

    opening_blurb: str | None = Field(default=None, max_length=8000)
    label: str | None = Field(default=None, max_length=128)
    persona_brief: str | None = Field(default=None, max_length=8000)
    fields_brief: str | None = Field(default=None, min_length=1, max_length=8000)
    max_runs: int | None = Field(default=None, ge=1, le=1000)
    max_opens: int | None = Field(default=None, ge=1, le=10000)
    bind_on_first: bool | None = None
    ttl_hours: float | None = Field(default=None, ge=0.25, le=24 * 30)
    capture_enterer_name: bool | None = None
    disclose_owner_identity: bool | None = None


@router.patch("/intake/proposals/nodes/{node_id}/config", status_code=204)
async def patch_intake_config(
    node_id: str, body: PatchIntakeConfigRequest, owner: OwnerDep, request: Request
) -> None:
    """Edit a staged intake-link Proposal's config before approval (the editable-Proposal
    surface, §7). Owner-only; 404 on an unknown/non-intake/already-decided node."""
    proposals = cast(ProposalRepo, request.app.state.agent_proposals)
    fields = body.model_dump(exclude_none=True)
    if not await proposals.patch_intake_config(_owner_ctx(owner.id), node_id, fields):
        raise HTTPException(status_code=404, detail="no editable intake-link config with that id")


@router.post("/intake/links/from-proposal/{proposal_id}", status_code=201)
async def mint_from_proposal(
    proposal_id: str, owner: OwnerDep, request: Request, repo: IntakeRepoDep
) -> MintLinkOut:
    """Mint the link from an approved intake-link Proposal (the §3 "secret minted" step):
    reads the owner's edited config, RE-VALIDATES subject/domain at mint (the FK), mints
    show-once, and marks the Proposal enacted. Returns the secret exactly once."""
    proposals = cast(ProposalRepo, request.app.state.agent_proposals)
    ctx = _owner_ctx(owner.id)
    try:
        proposal, nodes = await proposals.load(ctx, proposal_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="unknown proposal") from exc
    if proposal.kind != "intake-link":
        raise HTTPException(status_code=400, detail="not an intake-link proposal")
    if proposal.status not in ("staged", "approved"):
        raise HTTPException(status_code=409, detail="this proposal is no longer mintable")
    leaf = next((n for n in nodes if n.op == "mint_intake_link"), None)
    if leaf is None:
        raise HTTPException(status_code=400, detail="proposal has no intake-link config")
    cfg = leaf.preview
    runs = int(cfg.get("max_runs", 1))
    config = IntakeLinkConfig(
        # Empty → a general collection about no one (subject stays null at the FK).
        subject_id=str(cfg.get("subject_id") or "") or None,
        domain_code=str(cfg.get("domain", "")),
        label=str(cfg.get("label", "")),
        persona_brief=str(cfg.get("persona_brief", "")),
        fields_brief=str(cfg.get("fields_brief", "")),
        opening_blurb=str(cfg.get("opening_blurb", "")),
        max_runs=runs,
        max_opens=int(cfg.get("max_opens", runs * 4)),
        bind_on_first=bool(cfg.get("bind_on_first", False)),
        ttl_hours=float(cfg.get("ttl_hours", 24.0)),
        capture_enterer_name=bool(cfg.get("capture_enterer_name", True)),
        disclose_owner_identity=bool(cfg.get("disclose_owner_identity", False)),
    )
    try:
        secret, record = await service.mint_intake_link(repo, ctx, config)
    except (IntegrityError, ValueError) as exc:
        # Unknown/malformed subject (or unknown domain): surface it plainly so the owner
        # knows to re-stage rather than seeing a generic failure or a 500.
        raise HTTPException(
            status_code=400,
            detail="the proposal's subject or domain is no longer valid — ask the assistant"
            " to redraft this link (omit the subject for a general collection).",
        ) from exc
    await proposals.mark_enacted(ctx, proposal_id)
    return MintLinkOut(
        id=record.id, label=record.label, expires_at=record.expires_at, secret=secret
    )


@router.post("/intake/redeem")
async def redeem(
    body: RedeemRequest,
    request: Request,
    response: Response,
    repo: IntakeRepoDep,
    auth_repo: AuthRepoDep,
    settings: SettingsDep,
) -> RedeemOut:
    """Exchange a link secret for a session cookie scoped to a fresh non-owner principal.

    401 on an invalid / revoked / lapsed / capped secret, writing no cookie.
    Unauthenticated by design — the secret is the credential. The cookie max-age is
    capped at the link TTL (never the jcode 30-day default), so it cannot outlive the
    link's box even in the browser; the principal carries the same expiry server-side.

    409 for a browser signed in as the owner, checked before the redeem so no open is
    spent: the intake cookie would replace the owner's session (the page redeems on load,
    so merely opening a link would sign the owner out), and the intake routes need that
    cookie, so a no-cookie success would leave a page that can't talk."""
    existing = await auth_service.authenticate(
        auth_repo,
        session_token(request, settings),
        device=device_key(request),
        internet=from_internet(request),
    )
    if existing is not None and existing.kind == "owner":
        raise HTTPException(
            status_code=409,
            detail="signed in as the owner — open the link in a private window to try it",
        )
    result = await service.redeem_intake_link(repo, auth_repo, body.secret)
    if result is None:
        raise HTTPException(status_code=401, detail="invalid, expired, or exhausted link")
    remaining = int((result.expires_at - datetime.now(UTC)).total_seconds())
    # samesite=lax (reviewed per §5): the recipient reaches the link via a top-level
    # navigation to the PWA's own origin from an out-of-band channel, so the cookie is
    # first-party to that origin and `lax` both permits that navigation and the subsequent
    # same-origin XHR while still refusing cross-site POSTs (CSRF). `strict` would drop the
    # cookie on the very top-level navigation that opens the link. httponly keeps it off JS.
    set_session_cookie(
        response, settings, result.cookie_token, samesite="lax", max_age=max(remaining, 0)
    )
    snap = result.config_snapshot
    return RedeemOut(
        session_id=result.session_id,
        link_id=result.link_id,
        opening_blurb=str(snap.get("opening_blurb", "")),
        capture_enterer_name=bool(snap.get("capture_enterer_name", True)),
        disclose_owner_identity=bool(snap.get("disclose_owner_identity", False)),
    )


class ChatTurnRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)


class ConfirmRequest(BaseModel):
    enterer_name: str = Field(default="", max_length=200)


class ConfirmOut(BaseModel):
    submission_id: str


def _draft_from_transcript(transcript: list) -> dict:
    """The draft the recipient confirms is the interviewer's latest summary turn."""
    for entry in reversed(transcript):
        if isinstance(entry, dict) and entry.get("role") != "recipient" and entry.get("text"):
            return {"summary": str(entry["text"])}
    return {"summary": ""}


@router.post("/intake/chat", dependencies=[Depends(_intake_kind)])
async def intake_chat(
    body: ChatTurnRequest,
    request: Request,
    principal: PrincipalDep,
    repo: IntakeRepoDep,
) -> StreamingResponse:
    """One interview turn for a redeemed link, streamed as SSE. Runs the agent loop under
    the EMPTY-scope intake principal (reads nothing of the owner's brain) with the closed
    intake persona (no tools), the recipient's message fenced as untrusted DATA. Refuses
    when the session is closed (409), the per-session caps are hit (429), or a turn is
    already in flight (409, the concurrency cap)."""
    state = await _intake_session(principal, repo)
    # Atomically claim the session's single turn slot: this one check is the concurrency
    # cap AND the cumulative turn/cost caps (§5), DB-enforced so it holds across workers.
    claim = await repo.claim_turn(principal.id, state.id)
    if claim == "closed":
        raise HTTPException(status_code=409, detail="this intake session is closed")
    if claim == "busy":
        raise HTTPException(status_code=409, detail="a turn is already in progress")
    if claim == "capped":
        raise HTTPException(status_code=429, detail="this interview has reached its limit")

    router_llm = cast(LlmRouter, request.app.state.llm_router)
    registry = cast(ToolRegistry, request.app.state.agent_registry)
    profile = agent_for_intake("intake")  # fail-closed: only ever the intake persona
    system = build_intake_system_prompt(brief_from_snapshot(state.config_snapshot))
    effort = await router_llm.effective_reasoning_effort("agent.turn")
    context_window = await router_llm.context_window("agent.turn", slot_role=SlotRole.WORKSHOP)
    guardrails = guardrails_for_effort(effort, scale=profile.budget_multiplier)
    loop = AgentLoop(router_llm, registry, guardrails=guardrails, slot_role=SlotRole.WORKSHOP)
    conversation = turn.conversation_from_transcript(state.transcript, body.message)

    async def gen() -> AsyncIterator[bytes]:
        answer: list[str] = []
        cost = 0
        try:
            with model_calls.about(
                activity=model_calls.CHAT,
                kind="Intake interview",
                ref=f"intake:{state.id}",
                purpose="Interviewing someone through your intake link",
                # Someone else's words about anything, a health history included.
                walled=True,
            ):
                async for ev in loop.run_stream(
                    session=intake_context(principal.id),  # empty read scope (#8)
                    scopes=(),
                    conversation=conversation,
                    system=system,
                    tools_allow=profile.tools,  # frozenset() — dispatch refuses every tool
                    general_knowledge_label=False,
                    context_window=context_window,
                ):
                    if isinstance(ev, TextDelta):
                        answer.append(ev.text)
                    elif isinstance(ev, ReasoningReclassify):
                        # A looped round's text is withdrawn before the retry; keep it out of
                        # the stored transcript too (the page drops it from the screen).
                        said = "".join(answer)
                        if ev.text and said.endswith(ev.text):
                            answer[:] = [said[: -len(ev.text)]]
                    elif isinstance(ev, UsageEvent):
                        cost += ev.input_tokens + ev.output_tokens
                    yield f"data: {ev.model_dump_json()}\n\n".encode()
        except Exception as exc:  # noqa: BLE001 — a third party is watching this stream
            # The turn was already COUNTED at claim, so an exception escaping this generator
            # would burn it AND abort the SSE mid-flight with no terminal event — the
            # recipient's browser just sees the connection die. Settle it as a terminal
            # `done` instead, the way /chat does. (Reachable since the adapter began raising
            # on a truncated stream rather than yielding a silently-empty turn.)
            log.warning("intake.stream_failed", error=repr(exc))
            yield b'data: {"type": "done", "stop_reason": "error"}\n\n'
        finally:
            # Always release the turn lock and record the result — even on a mid-stream
            # disconnect. The turn was already COUNTED at claim, so a dropped turn can't
            # bypass the per-session ceiling; this just records its cost + frees the lock.
            with suppress(Exception):
                await repo.release_turn(
                    principal.id,
                    state.id,
                    recipient=body.message,
                    assistant="".join(answer),
                    cost_tokens=cost,
                )

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/intake/confirm", status_code=201, dependencies=[Depends(_intake_kind)])
async def intake_confirm(
    body: ConfirmRequest, principal: PrincipalDep, repo: IntakeRepoDep
) -> ConfirmOut:
    """The recipient confirms the draft → the capture-only write. Burns one run on the
    link and materializes the submission (#4/#10: stages no Proposal, triggers no job —
    the owner materializes it later). 409 if the session is closed or the link's runs are
    exhausted."""
    state = await _intake_session(principal, repo)
    if state.status != "drafting":
        raise HTTPException(status_code=409, detail="this intake session is closed")
    capture_name = bool(state.config_snapshot.get("capture_enterer_name", True))
    enterer = body.enterer_name.strip() if capture_name else ""
    submission_id = await repo.capture(
        principal.id,
        state.id,
        state.link_id,
        enterer_name=enterer,
        draft=_draft_from_transcript(state.transcript),
        transcript=state.transcript,
    )
    if submission_id is None:
        raise HTTPException(status_code=409, detail="this link can accept no more submissions")
    return ConfirmOut(submission_id=submission_id)
