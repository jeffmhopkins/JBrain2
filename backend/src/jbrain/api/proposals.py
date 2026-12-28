"""The Proposals API — the unified review-inbox surface for agent-staged work
(docs/reference/ASSISTANT.md "Staging & approval"). Owner-only.

List the open proposals, open a tree, approve/reject a node (cascading by
containment), and enact — which runs every approved leaf whose prerequisites are
satisfied through the agent-note executor, holding the rest. The agent's authority
never changes: each approval authorizes one bounded operation, run by the trusted
executor under the owner's hand.
"""

from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.cameraaudiotools import camera_talk_executor
from jbrain.agent.casttools import cast_artifacts, cast_executor
from jbrain.agent.connectortools import build_leaf_executor
from jbrain.agent.jcontroltools import jcontrol_executor
from jbrain.agent.proposals import ProposalRepo, enact_outcome_summary
from jbrain.analysis.entities import MergeScopeError
from jbrain.analysis.repo import SqlAnalysisRepo
from jbrain.api.deps import owner_only
from jbrain.api.notes import ctx_for
from jbrain.auth.service import PrincipalInfo
from jbrain.cameras.config import load_cameras
from jbrain.connectors.service import ConnectorService
from jbrain.jcontrol.sidecar import JControlSidecar
from jbrain.notes.repo import SqlNotesRepo
from jbrain.queue import JobEnqueuer

router = APIRouter(prefix="/proposals", dependencies=[Depends(owner_only)])

OwnerDep = Annotated[PrincipalInfo, Depends(owner_only)]


def get_proposals(request: Request) -> ProposalRepo:
    return cast(ProposalRepo, request.app.state.agent_proposals)


def get_notes_repo(request: Request) -> SqlNotesRepo:
    return cast(SqlNotesRepo, request.app.state.notes_repo)


def get_connector_service(request: Request) -> ConnectorService:
    return cast(ConnectorService, request.app.state.connector_service)


def get_job_queue(request: Request) -> JobEnqueuer:
    return cast(JobEnqueuer, request.app.state.job_queue)


def get_analysis_repo(request: Request) -> SqlAnalysisRepo:
    return cast(SqlAnalysisRepo, request.app.state.analysis_repo)


class ProposalSummaryOut(BaseModel):
    id: str
    kind: str
    status: str
    domain: str
    title: str
    node_count: int


class NodeOut(BaseModel):
    id: str
    parent_id: str | None
    type: str
    op: str
    label: str
    preview: dict[str, Any]
    deps: list[str]
    status: str


class ProposalOut(BaseModel):
    id: str
    kind: str
    status: str
    domain: str
    title: str
    nodes: list[NodeOut]


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    # Owner-eyes reason for a decline (ignored on approve) — folded into the enact
    # outcome the assistant sees, so it learns *why*, not just that you said no.
    reason: str | None = None


class EditIn(BaseModel):
    # The owner's corrected text for a staged note/appointment leaf (correct-in-place).
    body: str


class FailedLeafOut(BaseModel):
    id: str
    label: str
    reason: str


class EnactOut(BaseModel):
    enacted: list[str]
    held: list[str]
    # Approved leaves the executor refused at enact, with why (a TV that turned the cast
    # away), so the card can say it was tried and failed rather than "held".
    failed: list[FailedLeafOut] = []
    # A server-authored summary of what this enact did (INLINE_APPROVALS_PLAN §3.1) —
    # the honest, DB-derived artifact the PWA sends back to the assistant so it follows
    # up. "" when nothing ran.
    outcome: str = ""


@router.get("")
async def list_proposals(
    request: Request, principal: OwnerDep, session_id: str | None = None
) -> list[ProposalSummaryOut]:
    # `session_id` scopes the list to a chat: its own staged proposals plus the
    # session-less ones. Omit it for the unscoped list. The PWA's Proposals panel that
    # read this was retired (2026-12-14); proposals are acted on inline in their chat.
    repo = get_proposals(request)
    summaries = await repo.list_open(ctx_for(principal), session_id)
    return [ProposalSummaryOut(**vars(s)) for s in summaries]


@router.get("/{proposal_id}")
async def get_proposal(request: Request, principal: OwnerDep, proposal_id: str) -> ProposalOut:
    repo = get_proposals(request)
    try:
        proposal, nodes = await repo.load(ctx_for(principal), proposal_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ProposalOut(
        id=proposal.id,
        kind=proposal.kind,
        status=proposal.status,
        domain=proposal.domain,
        title=proposal.title,
        nodes=[
            NodeOut(
                id=n.id,
                parent_id=n.parent_id,
                type=n.type,
                op=n.op,
                label=n.label,
                preview=n.preview,
                deps=list(n.deps),
                status=n.status,
            )
            for n in nodes
        ],
    )


@router.post("/{proposal_id}/nodes/{node_id}/decision", status_code=204)
async def decide_node(
    request: Request, principal: OwnerDep, proposal_id: str, node_id: str, body: DecisionIn
) -> None:
    repo = get_proposals(request)
    try:
        await repo.decide(
            ctx_for(principal), node_id, approve=body.decision == "approve", reason=body.reason
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{proposal_id}/nodes/{node_id}/edit", status_code=204)
async def edit_node(
    request: Request, principal: OwnerDep, proposal_id: str, node_id: str, body: EditIn
) -> None:
    """Correct-in-place: replace a staged note/appointment leaf's proposed text before
    approval. The edit files as the owner's correction at enact (provenance='human');
    firewall fields are untouched. 404 if the node isn't an editable, still-staged leaf."""
    repo = get_proposals(request)
    if not await repo.patch_node_body(ctx_for(principal), node_id, body.body):
        raise HTTPException(status_code=404, detail="no editable staged node with that id in scope")


def _jcontrol_executor(request: Request) -> Any:
    """Types an approved JControl card's text, when this box has a jcontrol sidecar."""
    state = request.app.state
    secrets = getattr(state, "jcontrol_secrets", None)
    url = getattr(getattr(state, "settings", None), "jcontrol_url", "")
    if secrets is None or not url:
        return None
    sidecar = JControlSidecar(secrets, url)
    store = state.settings_store
    return jcontrol_executor(sidecar, store.jcontrol_enabled, store.jcontrol_write)


def _cast_executor(request: Request) -> Any:
    """Casts an approved cast card's frame, when the box has the cast service."""
    state = request.app.state
    casts = getattr(state, "cast_notices", None)
    if casts is None:
        return None
    notices = getattr(state, "panel_notices", None)
    return cast_executor(
        casts,
        maker=state.session_maker,
        blobs=state.blob_store,
        images=state.agent_image_repo,
        fetch=cast_artifacts(state),
        speak=notices.voice_wav if notices is not None else None,
        cameras=lambda ctx: load_cameras(state.settings_store, ctx),
        briefings=getattr(state, "briefing_casts", None),
    )


def _camera_talk_executor(request: Request) -> Any:
    """Lends a camera to the chat an approved camera card came from."""
    grants = getattr(request.app.state, "camera_talk_grants", None)
    if grants is None:
        return None
    switches = getattr(request.app.state, "camera_chat_switches", None)
    return camera_talk_executor(lambda: request.app.state.settings_store, grants, switches)


@router.post("/{proposal_id}/enact")
async def enact_proposal(request: Request, principal: OwnerDep, proposal_id: str) -> EnactOut:
    repo = get_proposals(request)
    # One executor dispatching by leaf op: agent-note kinds re-enter the pipeline;
    # an egress leaf fires its connector (the call the owner just approved).
    executor = build_leaf_executor(
        get_notes_repo(request),
        get_connector_service(request),
        get_job_queue(request),
        get_analysis_repo(request),
        cast("async_sessionmaker[AsyncSession]", request.app.state.session_maker),
        request.app.state.settings,
        _jcontrol_executor(request),
        _cast_executor(request),
        _camera_talk_executor(request),
    )
    ctx = ctx_for(principal)
    try:
        plan = await repo.enact(ctx, proposal_id, executor)
        # Re-load the settled tree (fresh statuses + decision notes + edited flags) to
        # author the outcome the PWA sends back to the assistant — DB truth, not model
        # text. The load is RLS-scoped exactly like the enact, so an out-of-scope id is
        # already a 404 above.
        proposal, nodes = await repo.load(ctx, proposal_id)
    except MergeScopeError as exc:
        # A merge leaf refused because the enacting session is domain-narrowed. Not a
        # 404 (the proposal is real) and not a 500 (nothing failed) — a refusal.
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    labels = {n.id: (n.label or n.op or "").strip() for n in nodes}
    return EnactOut(
        enacted=list(plan.enactable),
        held=list(plan.held),
        failed=[
            FailedLeafOut(id=i, label=labels.get(i, ""), reason=why) for i, why in plan.refused
        ],
        outcome=enact_outcome_summary(proposal, nodes, plan),
    )
