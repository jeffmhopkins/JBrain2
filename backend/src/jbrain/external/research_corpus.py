"""Persist a completed research report into the report library, and search/read it back.

The single writer + reader for `app.research_reports` (0140), mirroring the external-video
corpus (`external.corpus`): `save_report` and `news_briefing` call `persist_report` when a run
finishes, and jerv's report tools (list / search / read / show / remove_research_report) read it
back under the corpus `external` scope (migration 0136), so a persona whose own session is
empty-scoped (jerv) reaches the report library and NOTHING owner-authored. A report has no
timeline, so — unlike the video corpus — there are no passage chunks: search is a single
report-level hybrid (FTS over the generated `tsv` + a `summary_embedding` dense leg, fused RRF).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.embed import EmbedClient, vector_literal
from jbrain.queue import SYSTEM_CTX, enqueue
from jbrain.search.service import rrf_scores
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger()

KIND_EMBED_RESEARCH_REPORT = "embed_research_report"
KIND_TITLE_RESEARCH_REPORT = "title_research_report"

# In-code only (dispatch-only, no Ops trigger, like embed_external_source): the report sibling of
# embed_note, kicked as a follow-up by persist_report. The worker adds it to its build_registry
# tuple; the boot-time registry bijection requires a spec per handler.
EMBED_RESEARCH_REPORT_SPEC = ActionSpec(
    name=KIND_EMBED_RESEARCH_REPORT,
    version=1,
    handler=KIND_EMBED_RESEARCH_REPORT,
    domain_optional=True,
    mutating=True,  # writes the summary embedding
    cost_class="standard",  # local embed container, no LLM router
    description="Fill the NULL summary embedding for one research report.",
    category="maintenance",
)

# The report-title sibling: an LLM one-shot (external.report_titler) that distills the
# raw question into a short display title, also kicked as a persist_report follow-up.
# An LLM call (cost_class "expensive"), unlike the local-container embed job.
TITLE_RESEARCH_REPORT_SPEC = ActionSpec(
    name=KIND_TITLE_RESEARCH_REPORT,
    version=1,
    handler=KIND_TITLE_RESEARCH_REPORT,
    domain_optional=True,
    mutating=True,  # writes the display title
    cost_class="expensive",  # a small LLM completion via the router
    description="Generate the short display title for one research report.",
    category="maintenance",
)

_SUMMARY_LEN = 600  # a report's opening, for the listing display + the summary embedding
_LEG_LIMIT = 40  # per-leg candidate cap before RRF fusion (~ SearchService)


def _question_hash(question: str) -> str:
    """A stable dedup key: sha256 of the whitespace-collapsed, lowercased question, so a re-run
    of the same question upserts in place (the newest report wins)."""
    normalized = " ".join(question.split()).lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _summary_excerpt(report_md: str) -> str:
    """A short plain-text opening of the report for the listing + the summary vector — the body
    with Markdown scaffolding (heading #'s, bold/italic/code marks, quote >) stripped so it never
    pollutes FTS or the embedding, whitespace-collapsed, capped."""
    plain = re.sub(r"[#*`>]", "", report_md).strip()
    return " ".join(plain.split())[:_SUMMARY_LEN]


def _report_read_context(principal_id: str) -> SessionContext:
    """The corpus `external` scope (migration 0136), identical to the video-corpus tools: an owner
    session restricted to the corpus's own `external` domain ONLY, so jerv reaches the report
    library and nothing owner-authored, and the same context serves the removal-proposal staging."""
    return SessionContext(
        principal_id=principal_id,
        principal_kind="owner",
        domain_scopes=("external",),
        owner_scoped=True,
    )


async def persist_report(
    maker: async_sessionmaker[AsyncSession],
    *,
    session_id: str | None,
    question: str,
    report_md: str,
    complexity: str,
    rounds: int,
    sub_agents: int,
    analyzed: bool,
    revised: bool,
    coverage_limited: bool,
    truncated: bool,
    sources: list[dict[str, Any]],
    source_mode: str | None = None,
    tool: str | None = None,
    retention_days: int | None = None,
    model_spec: str | None = None,
) -> str:
    """Upsert the library row for one completed report and enqueue its summary embedding. Keyed on
    `(question_hash, tool)` (migration 0148): a re-run of the same question BY THE SAME TOOL
    replaces the older report (newest wins) and NULLs the embedding so `embed_research_report`
    re-fills it, while a plan report and a briefing on one question coexist as distinct rows.
    Runs under `SYSTEM_CTX`.

    `retention_days` (REPORT_EXPIRY_PLAN.md): when set, stamp `expires_at = now() + N days` so the
    nightly `expire_research_reports` sweep reaps the row; None leaves `expires_at` NULL (keep
    forever — the default). A re-run REFRESHES `expires_at` off the new `now()`, so the clock
    restarts each time the same question is re-persisted (or clears it if retention is dropped)."""
    params = {
        "session_id": session_id or None,
        "question": question,
        "question_hash": _question_hash(question),
        "report_md": report_md,
        "summary": _summary_excerpt(report_md) or None,
        "complexity": complexity or None,
        "rounds": rounds,
        "sub_agents": sub_agents,
        "analyzed": analyzed,
        "revised": revised,
        "coverage_limited": coverage_limited,
        "truncated": truncated,
        "sources": json.dumps(sources or []),
        "source_mode": source_mode,
        # The library column is NOT NULL DEFAULT 'deep_research' (0148), the tool that wrote
        # every untagged row.
        "tool": tool or "deep_research",
        # NULL = keep forever; an int stamps expires_at = now() + N days (below).
        "retention_days": retention_days,
    }
    async with scoped_session(maker, SYSTEM_CTX) as session:
        report_id = (
            await session.execute(
                text(
                    "INSERT INTO app.research_reports"
                    " (session_id, question, question_hash, report_md, summary, complexity,"
                    "  rounds, sub_agents, analyzed, revised, coverage_limited, truncated,"
                    "  sources, source_mode, tool, status, expires_at)"
                    " VALUES (cast(:session_id AS uuid), :question, :question_hash, :report_md,"
                    "  :summary, :complexity, :rounds, :sub_agents, :analyzed, :revised,"
                    "  :coverage_limited, :truncated, cast(:sources AS jsonb), :source_mode,"
                    "  :tool, 'done',"
                    # NULL retention → NULL expires_at (keep forever); an int → now() + N days.
                    # Cast the bind explicitly: both uses of the param are otherwise untyped, so
                    # asyncpg can't infer $n's type (AmbiguousParameterError) — the cast pins it.
                    "  CASE WHEN cast(:retention_days AS integer) IS NOT NULL"
                    "   THEN now() + make_interval(days => cast(:retention_days AS integer)) END)"
                    " ON CONFLICT (question_hash, tool) DO UPDATE SET"
                    "  session_id = EXCLUDED.session_id, question = EXCLUDED.question,"
                    "  report_md = EXCLUDED.report_md, summary = EXCLUDED.summary,"
                    "  complexity = EXCLUDED.complexity, rounds = EXCLUDED.rounds,"
                    "  sub_agents = EXCLUDED.sub_agents, analyzed = EXCLUDED.analyzed,"
                    "  revised = EXCLUDED.revised, coverage_limited = EXCLUDED.coverage_limited,"
                    "  truncated = EXCLUDED.truncated, sources = EXCLUDED.sources,"
                    "  source_mode = EXCLUDED.source_mode,"
                    # Refresh the TTL off the new now() on every re-run (or clear it if the
                    # re-run carries no retention), so the newest write owns the clock.
                    "  expires_at = EXCLUDED.expires_at,"
                    "  tool = EXCLUDED.tool, status = 'done', created_at = now(),"
                    # NULL the derived slots on a re-run so the follow-up jobs re-fill
                    # them against the newest report (title tracks the question, which
                    # is stable, but the report body changed).
                    "  summary_embedding = NULL, embedding_model = NULL, title = NULL"
                    " RETURNING id"
                ),
                params,
            )
        ).scalar_one()
    report_id = str(report_id)
    await enqueue(maker, SYSTEM_CTX, KIND_EMBED_RESEARCH_REPORT, {"report_id": report_id})
    # Carry the per-conversation model pick onto the title job so the report is titled on the
    # SAME model the research ran on (the omnibox override), not the persistent agent.turn.
    # Omitted from the payload when no model was pinned, so the titler falls back to its default.
    title_payload: dict[str, str] = {"report_id": report_id}
    if model_spec is not None:
        title_payload["model_spec"] = model_spec
    await enqueue(maker, SYSTEM_CTX, KIND_TITLE_RESEARCH_REPORT, title_payload)
    log.info("research_report.persisted", report_id=report_id, question=question[:80])
    return report_id


@dataclass(frozen=True)
class LibraryReport:
    """One report in a library listing — the metadata a browse/count needs, no body."""

    id: str
    question: str
    # The short display heading (title_research_report job); None until it lands, so the
    # client falls back to the question.
    title: str | None
    complexity: str
    created_at: datetime | None
    sub_agents: int
    rounds: int
    # The owner's folder this report is filed under (NULL = the trailing "Ungrouped"
    # section); owner-only browse metadata (migration 0149), opaque to jerv.
    group_id: str | None = None
    # The source mode (`web`|`library`|`library_first`); lets the owner UI flag a report
    # drawn from private notes before it's shared. NULL for a pre-0142 legacy row → `web`.
    source_mode: str = "web"
    # When this report auto-expires (REPORT_EXPIRY_PLAN.md); None = keep forever. Surfaced so
    # the library can show "expires in N days" and offer Keep.
    expires_at: datetime | None = None


def _row_to_library_report(row: Any) -> LibraryReport:
    return LibraryReport(
        id=str(row.id),
        question=row.question or "",
        title=(row.title or None),
        complexity=row.complexity or "",
        created_at=row.created_at,
        sub_agents=int(row.sub_agents or 0),
        rounds=int(row.rounds or 1),
        group_id=(str(row.group_id) if row.group_id is not None else None),
        source_mode=row.source_mode or "web",
        expires_at=row.expires_at,
    )


_SELECT_LIBRARY = (
    "SELECT id, question, title, complexity, created_at, sub_agents, rounds, group_id,"
    " source_mode, expires_at FROM app.research_reports WHERE status = 'done'"
)

# The (generous) ceiling on an RLS-scoped, unpaged report listing — a research-share folder
# index. A folder is browse-sized; the share reader logs if a folder ever reaches this cap.
SCOPED_LIST_LIMIT = 200


async def list_reports_scoped(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    limit: int = SCOPED_LIST_LIMIT,
) -> list[LibraryReport]:
    """The reports visible under an arbitrary `ctx`, newest first — for a caller that has
    already narrowed the scope in RLS (the research-share group index, whose pinned context
    admits exactly the shared folder's members). No paging: a folder is browse-sized."""
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(f"{_SELECT_LIBRARY} ORDER BY created_at DESC, id LIMIT :limit"),
                {"limit": limit},
            )
        ).all()
    return [_row_to_library_report(r) for r in rows]


@dataclass(frozen=True)
class SessionReportRef:
    """A pointer to a report PRODUCED in one agent session — the material for jerv's cross-turn
    reference line (api.agent._research_report_blocks). A save_report call's return value is
    intra-turn (ChatMessageIn carries only role+content), so after the turn that produced it jerv
    can no longer see the report and has mistaken a finished run for 'only the JSON prompt / not
    run yet' (CROSS_TURN_TOOL_RESULTS_PLAN.md). The report itself stays durable in the library;
    this compact pointer is re-surfaced each turn so jerv reads it back instead of denying it."""

    id: str
    question: str
    title: str | None
    tool: str
    n_sources: int
    created_at: datetime | None


async def list_reports_for_session(
    maker: async_sessionmaker[AsyncSession],
    *,
    session_id: str,
    limit: int,
    principal_id: str = "",
) -> list[SessionReportRef]:
    """The reports produced in ONE agent session, newest first — the source for jerv's cross-turn
    'reports you produced this chat' reference line. Reads under the corpus `external` scope (the
    same context every other report read uses, so jerv reaches the library and nothing
    owner-authored), narrowed to this `session_id`. A non-uuid id is a clean empty list."""
    session_id = (session_id or "").strip()
    try:
        uuid.UUID(session_id)
    except ValueError:
        return []
    async with scoped_session(maker, _report_read_context(principal_id)) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT id, question, title, tool,"
                    " coalesce(jsonb_array_length(sources), 0) AS n_sources, created_at"
                    " FROM app.research_reports"
                    " WHERE status = 'done' AND session_id = cast(:sid AS uuid)"
                    " ORDER BY created_at DESC, id LIMIT :limit"
                ),
                {"sid": session_id, "limit": limit},
            )
        ).all()
    return [
        SessionReportRef(
            id=str(r.id),
            question=r.question or "",
            title=(r.title or None),
            tool=r.tool or "deep_research",
            n_sources=int(r.n_sources or 0),
            created_at=r.created_at,
        )
        for r in rows
    ]


async def latest_report_id(
    maker: async_sessionmaker[AsyncSession], *, tool: str, principal_id: str = ""
) -> str | None:
    """The newest finished report one tool wrote, from any session: how "cast today's
    briefing" finds a briefing the daily task ran in its own session. Reads under the corpus
    `external` scope."""
    async with scoped_session(maker, _report_read_context(principal_id)) as session:
        got = (
            await session.execute(
                text(
                    "SELECT id FROM app.research_reports WHERE status = 'done' AND tool = :tool"
                    " ORDER BY created_at DESC, id LIMIT 1"
                ),
                {"tool": tool},
            )
        ).scalar_one_or_none()
    return str(got) if got is not None else None


async def list_reports(
    maker: async_sessionmaker[AsyncSession],
    *,
    limit: int,
    offset: int = 0,
    principal_id: str = "",
) -> tuple[list[LibraryReport], int]:
    """A page of the report library (newest first) plus the library's TOTAL size — the engine
    behind `list_research_reports`, so the owner can enumerate or count what's been researched
    without a fuzzy search. Reads under the corpus `external` scope."""
    async with scoped_session(maker, _report_read_context(principal_id)) as session:
        total = (
            await session.execute(
                text("SELECT count(*) FROM app.research_reports WHERE status = 'done'")
            )
        ).scalar_one()
        if total == 0 or offset >= total:
            return [], int(total)
        rows = (
            await session.execute(
                text(f"{_SELECT_LIBRARY} ORDER BY created_at DESC, id LIMIT :limit OFFSET :offset"),
                {"limit": limit, "offset": offset},
            )
        ).all()
    return [_row_to_library_report(r) for r in rows], int(total)


_FTS_SQL = (
    "SELECT id, question, summary FROM app.research_reports"
    " WHERE status = 'done' AND tsv @@ websearch_to_tsquery('english', :q)"
    " ORDER BY ts_rank(tsv, websearch_to_tsquery('english', :q)) DESC, id LIMIT :limit"
)
_DENSE_SQL = (
    "SELECT id, question, summary FROM app.research_reports"
    " WHERE status = 'done' AND summary_embedding IS NOT NULL"
    " ORDER BY summary_embedding <=> cast(:qvec AS vector), id LIMIT :limit"
)


@dataclass(frozen=True)
class ReportHit:
    """One report in a search result: its question + a short excerpt for the citation line."""

    id: str
    question: str
    excerpt: str


async def search_reports(
    maker: async_sessionmaker[AsyncSession],
    embedder: EmbedClient,
    query: str,
    limit: int,
    *,
    principal_id: str = "",
) -> tuple[list[ReportHit], bool]:
    """Hybrid RRF search over the report library (FTS + summary-embedding legs, fused). Returns
    (hits, degraded); `degraded` is True when the embed container was unreachable and only the
    keyword leg ran (mirrors SearchService / the video corpus)."""
    try:
        qvec: list[float] | None = (await embedder.embed([query]))[0]
    except Exception:  # noqa: BLE001 - embed container down → keyword-only, like SearchService
        qvec, degraded = None, True
    else:
        degraded = False

    display: dict[str, ReportHit] = {}
    rankings: list[list[str]] = []

    def ingest_rows(rows: Sequence[Any]) -> list[str]:
        ranking: list[str] = []
        for r in rows:
            rid = str(r.id)
            if rid not in display:
                display[rid] = ReportHit(
                    id=rid, question=r.question or "", excerpt=(r.summary or "").strip()
                )
            if rid not in ranking:
                ranking.append(rid)
        return ranking

    async with scoped_session(maker, _report_read_context(principal_id)) as session:
        fts = (await session.execute(text(_FTS_SQL), {"q": query, "limit": _LEG_LIMIT})).all()
        rankings.append(ingest_rows(fts))
        if qvec is not None:
            dense = (
                await session.execute(
                    text(_DENSE_SQL), {"qvec": vector_literal(qvec), "limit": _LEG_LIMIT}
                )
            ).all()
            rankings.append(ingest_rows(dense))

    scores = rrf_scores(*rankings)
    ranked = sorted(scores, key=lambda s: (scores[s], s), reverse=True)[:limit]
    return [display[rid] for rid in ranked], degraded


@dataclass(frozen=True)
class ReportRecord:
    """One report read in full: the report Markdown plus every slot the `deep_research_report`
    view rebuild (show_research_report) needs, so a stored report re-renders exactly as it did
    when first produced."""

    id: str
    question: str
    report_md: str
    complexity: str
    rounds: int
    sub_agents: int
    analyzed: bool
    revised: bool
    coverage_limited: bool
    truncated: bool
    sources: list[dict[str, Any]]
    created_at: datetime | None
    # The source mode the run used (`web` | `library` | `library_first`). NULL for a row
    # written before 0142 → the legacy `web` default, so `show_` badges it correctly.
    source_mode: str = "web"


_SELECT_RECORD = (
    "SELECT id, question, report_md, complexity, rounds, sub_agents, analyzed, revised,"
    " coverage_limited, truncated, sources, source_mode, created_at FROM app.research_reports"
)


def _row_to_record(row: Any) -> ReportRecord:
    return ReportRecord(
        id=str(row.id),
        question=row.question or "",
        report_md=row.report_md or "",
        complexity=row.complexity or "",
        rounds=int(row.rounds or 1),
        sub_agents=int(row.sub_agents or 0),
        analyzed=bool(row.analyzed),
        revised=bool(row.revised),
        coverage_limited=bool(row.coverage_limited),
        truncated=bool(row.truncated),
        sources=list(row.sources or []),
        created_at=row.created_at,
        source_mode=row.source_mode or "web",
    )


async def fetch_report(
    maker: async_sessionmaker[AsyncSession],
    ref: str,
    *,
    principal_id: str = "",
) -> ReportRecord | None:
    """One stored report in full, by its library id (a uuid) OR by an exact question (hashed) —
    so a follow-up turn can say `read_research_report(id=…)` from a listing, or pass the question
    text directly. None when nothing matches. Reads under the corpus `external` scope."""
    ref = (ref or "").strip()
    if not ref:
        return None
    try:
        uuid.UUID(ref)
        by_id = True
    except ValueError:
        by_id = False
    async with scoped_session(maker, _report_read_context(principal_id)) as session:
        if by_id:
            row = (
                await session.execute(
                    text(f"{_SELECT_RECORD} WHERE id = cast(:r AS uuid) AND status = 'done'"),
                    {"r": ref},
                )
            ).first()
        else:
            row = (
                await session.execute(
                    text(f"{_SELECT_RECORD} WHERE question_hash = :h AND status = 'done'"),
                    {"h": _question_hash(ref)},
                )
            ).first()
    return _row_to_record(row) if row is not None else None


async def fetch_report_scoped(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, report_id: str
) -> ReportRecord | None:
    """One report in full under an arbitrary `ctx` — for a caller whose RLS scope already
    decides visibility (the research-share read, whose pinned context admits only the link's
    target report or its folder members). A non-uuid id is a clean None (no cast error), and a
    row RLS hides is None, so an out-of-scope id from a URL 404s naturally."""
    report_id = (report_id or "").strip()
    try:
        uuid.UUID(report_id)
    except ValueError:
        return None
    async with scoped_session(maker, ctx) as session:
        row = (
            await session.execute(
                text(f"{_SELECT_RECORD} WHERE id = cast(:r AS uuid) AND status = 'done'"),
                {"r": report_id},
            )
        ).first()
    return _row_to_record(row) if row is not None else None


async def delete_report(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, report_id: str
) -> bool:
    """Hard-delete one library report. Runs at proposal enact under the OWNER's context — the
    trusted executor, never jerv — after the owner approved the removal. Returns True when a row
    was actually removed (idempotent: a re-enact or an already-gone report is a no-op)."""
    async with scoped_session(maker, ctx) as session:
        deleted = (
            await session.execute(
                text("DELETE FROM app.research_reports WHERE id = cast(:id AS uuid) RETURNING id"),
                {"id": report_id},
            )
        ).first()
    return deleted is not None


async def expire_reports(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext | None = None,
    *,
    now: datetime | None = None,
) -> int:
    """Hard-delete every report whose TTL has passed (`expires_at < now`), leaving NULL
    (keep-forever) rows and not-yet-due ones untouched. Returns the number deleted, so the
    nightly sweep's run is reaped on an idle (0-work) night (REPORT_EXPIRY_PLAN.md, W2).

    `now` is injectable so a frozen test clock drives the cutoff (the scheduler's N3 app-side
    clock discipline); omitted → SQL `now()`. Runs under `SYSTEM_CTX` by default — a system
    maintenance sweep legitimately reaches the corpus `external` scope, exactly like
    `persist_report`'s write does — mirroring the other nightly sweeps."""
    async with scoped_session(maker, ctx or SYSTEM_CTX) as session:
        deleted = (
            await session.execute(
                text(
                    "DELETE FROM app.research_reports"
                    " WHERE expires_at IS NOT NULL AND expires_at < coalesce(:now, now())"
                    " RETURNING id"
                ),
                {"now": now},
            )
        ).all()
    return len(deleted)


async def rename_report(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, report_id: str, title: str
) -> bool:
    """Set the owner-chosen display `title` for one report. Runs under the OWNER's context —
    the trusted executor, never jerv — writing owner-only browse metadata. Unlike the titler
    job (`title_research_report`), there is NO `title IS NULL` guard: the owner overrides the
    LLM-generated heading, or an earlier manual one. Returns True when a row was updated
    (idempotent: an already-gone report is a harmless no-op). The caller validates the report
    is in the owner's scope before calling."""
    async with scoped_session(maker, ctx) as session:
        updated = (
            await session.execute(
                text(
                    "UPDATE app.research_reports SET title = :title"
                    " WHERE id = cast(:rid AS uuid) RETURNING id"
                ),
                {"title": title, "rid": report_id},
            )
        ).first()
    return updated is not None


async def keep_report(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, report_id: str
) -> bool:
    """Clear one report's expiry (`expires_at = NULL`), so a report that would auto-expire is
    kept forever (REPORT_EXPIRY_PLAN.md, W4). Runs under the OWNER's context — the trusted
    executor, never jerv. Idempotent: a report already kept (or already gone) is a harmless
    no-op. Returns True when a row was updated. The caller validates the report is in the
    owner's scope before calling."""
    async with scoped_session(maker, ctx) as session:
        updated = (
            await session.execute(
                text(
                    "UPDATE app.research_reports SET expires_at = NULL"
                    " WHERE id = cast(:rid AS uuid) RETURNING id"
                ),
                {"rid": report_id},
            )
        ).first()
    return updated is not None
