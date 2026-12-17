"""How often each persona actually calls each tool, read from the run log.

Two catalog decisions need this and nothing else gives it: which tools stay fully loaded on
every turn (the hot core, `docs/plans/TOOL_CATALOG_PLAN.md`) and which tools nobody reaches
for (candidates to merge or cut). A tool call is a `run_steps` row of kind `tool`; the
persona is its session's `agent`. What a turn LISTED comes from the run's `call_stamp`, which
records the persona's allowlist, so a tool that is allowlisted but never called shows up as such
rather than as a missing row. The allowlist is wider than what the model was sent: a turn hides
tools behind runtime gates (on-request tools, the vision and video swaps) and a box without the
radio, music or video service never registers theirs. So zero calls against many listed turns is
a lead to check, not proof that a tool was offered and passed over.

Counts and names only: no arguments or results are read, so a firewalled conversation
contributes the same thing as any other, a number.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

MAX_DAYS = 365

_CALLS = text(
    "SELECT s.agent AS persona, st.name AS tool, count(*) AS calls,"
    " count(*) FILTER (WHERE NOT st.ok) AS failed,"
    " count(DISTINCT r.session_id) AS sessions, max(st.at) AS last_at"
    " FROM app.run_steps st"
    " JOIN app.runs r ON r.id = st.run_id"
    " JOIN app.agent_sessions s ON s.id = r.session_id"
    " WHERE st.kind = 'tool'"
    "   AND r.started_at >= now() - make_interval(days => :days)"
    "   AND (cast(:persona AS text) IS NULL OR s.agent = :persona)"
    " GROUP BY s.agent, st.name"
)

# Turns per persona, and how many of them listed each tool. A stamp whose `tools` is null is
# the knowledge-agent wildcard (no fixed list), so it counts as a turn but offers nothing here.
_TURNS = text(
    "SELECT s.agent AS persona, count(*) AS turns"
    " FROM app.runs r JOIN app.agent_sessions s ON s.id = r.session_id"
    " WHERE r.call_stamp IS NOT NULL"
    "   AND r.started_at >= now() - make_interval(days => :days)"
    "   AND (cast(:persona AS text) IS NULL OR s.agent = :persona)"
    " GROUP BY s.agent"
)
_OFFERED = text(
    "SELECT s.agent AS persona, t.name AS tool, count(*) AS offered"
    " FROM app.runs r JOIN app.agent_sessions s ON s.id = r.session_id"
    " CROSS JOIN LATERAL jsonb_array_elements_text(r.call_stamp -> 'tools') AS t(name)"
    " WHERE jsonb_typeof(r.call_stamp -> 'tools') = 'array'"
    "   AND r.started_at >= now() - make_interval(days => :days)"
    "   AND (cast(:persona AS text) IS NULL OR s.agent = :persona)"
    " GROUP BY s.agent, t.name"
)


@dataclass(frozen=True)
class ToolUsage:
    persona: str
    tool: str
    calls: int
    failed: int
    sessions: int
    last_at: datetime | None
    # Turns whose stamped allowlist named this tool; None when the persona has no fixed list.
    listed_turns: int | None


@dataclass(frozen=True)
class PersonaTurns:
    persona: str
    turns: int


async def tool_usage(
    session: AsyncSession, *, days: int, persona: str | None = None
) -> tuple[list[PersonaTurns], list[ToolUsage]]:
    """Every (persona, tool) called or offered in the last `days`, most-called first. A tool
    that was offered but never called is listed with zero calls."""
    params = {"days": days, "persona": persona}
    calls = {
        (r["persona"], r["tool"]): r
        for r in (await session.execute(_CALLS, params)).mappings().all()
    }
    offered = {
        (r["persona"], r["tool"]): int(r["offered"])
        for r in (await session.execute(_OFFERED, params)).mappings().all()
    }
    turns = [
        PersonaTurns(persona=r["persona"], turns=int(r["turns"]))
        for r in (await session.execute(_TURNS, params)).mappings().all()
    ]
    listed_personas = {p for p, _ in offered}
    rows: list[ToolUsage] = []
    for key in calls.keys() | offered.keys():
        persona_name, tool = key
        hit = calls.get(key)
        rows.append(
            ToolUsage(
                persona=persona_name,
                tool=tool,
                calls=int(hit["calls"]) if hit else 0,
                failed=int(hit["failed"]) if hit else 0,
                sessions=int(hit["sessions"]) if hit else 0,
                last_at=hit["last_at"] if hit else None,
                listed_turns=offered.get(key, 0 if persona_name in listed_personas else None),
            )
        )
    rows.sort(key=lambda r: (r.persona, -r.calls, r.tool))
    turns.sort(key=lambda t: -t.turns)
    return turns, rows
