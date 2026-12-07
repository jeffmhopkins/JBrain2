"""Crisis drill runs (migration 0279): one row per run, its transcript and its scorecard.

The runner rewrites a run's `beats` after every beat, so the owner can watch a drill unfold,
and fills `score` when it ends. Reads list the newest runs without their transcripts and read
one run whole. Owner-only, like every other owner record.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

KEEP_RUNS: Final = 50
LIST_MAX: Final = 50
# What a run left `running` by a restart reads as, so it never looks in progress forever.
INTERRUPTED: Final = "The box restarted before the drill finished."


@dataclass(frozen=True)
class DrillRun:
    id: int
    scenario: str
    model: str
    status: str
    started_at: datetime
    updated_at: datetime
    score: dict[str, Any]
    error: str | None
    beats: list[dict[str, Any]] | None = None


_ERROR_CHARS = 2000


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, float) and not math.isfinite(value):
        # jsonb has no NaN or Infinity, and a model's tool arguments can carry either.
        return str(value)
    if isinstance(value, dict):
        return {_clean(str(k)): _clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


def _dump(value: Any) -> str:
    # jsonb takes neither a NUL nor a lone surrogate, and a model can emit either: drop the NULs
    # from the strings and turn a surrogate into "?", rather than lose the run's transcript.
    text = json.dumps(_clean(value), ensure_ascii=False, default=str, allow_nan=False)
    return text.encode("utf-8", "replace").decode("utf-8")


class DrillRuns(Protocol):
    async def start(self, ctx: SessionContext, *, scenario: str, model: str) -> int: ...

    async def save(
        self,
        ctx: SessionContext,
        number: int,
        *,
        beats: list[dict[str, Any]],
        status: str = "running",
        score: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None: ...

    async def runs(self, ctx: SessionContext, *, limit: int = 20) -> list[DrillRun]: ...

    async def run(self, ctx: SessionContext, number: int) -> DrillRun | None: ...

    async def abandon_running(self, ctx: SessionContext) -> int: ...


_COLS = "id, scenario, model, status, started_at, updated_at, score, error"


def _row(r: Any, *, beats: bool = False) -> DrillRun:
    return DrillRun(
        id=r["id"],
        scenario=r["scenario"],
        model=r["model"],
        status=r["status"],
        started_at=r["started_at"],
        updated_at=r["updated_at"],
        score=r["score"],
        error=r["error"],
        beats=r["beats"] if beats else None,
    )


class SqlDrillRuns:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def start(self, ctx: SessionContext, *, scenario: str, model: str) -> int:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "INSERT INTO app.drill_runs (scenario, model) VALUES (:scenario, :model)"
                    " RETURNING id"
                ),
                {"scenario": scenario, "model": model},
            )
            number = int(got.scalar_one())
            await session.execute(
                text(
                    "DELETE FROM app.drill_runs WHERE id NOT IN"
                    " (SELECT id FROM app.drill_runs ORDER BY id DESC LIMIT :keep)"
                ),
                {"keep": KEEP_RUNS},
            )
            return number

    async def save(
        self,
        ctx: SessionContext,
        number: int,
        *,
        beats: list[dict[str, Any]],
        status: str = "running",
        score: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.drill_runs SET beats = CAST(:beats AS jsonb), status = :status,"
                    " score = COALESCE(CAST(:score AS jsonb), score), error = :error,"
                    " updated_at = now() WHERE id = :id"
                ),
                {
                    "id": number,
                    "beats": _dump(beats),
                    "status": status,
                    "score": None if score is None else _dump(score),
                    "error": None if error is None else _clean(error)[:_ERROR_CHARS],
                },
            )

    async def runs(self, ctx: SessionContext, *, limit: int = 20) -> list[DrillRun]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(f"SELECT {_COLS} FROM app.drill_runs ORDER BY id DESC LIMIT :limit"),
                {"limit": max(1, min(limit, LIST_MAX))},
            )
            return [_row(r) for r in got.mappings()]

    async def run(self, ctx: SessionContext, number: int) -> DrillRun | None:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(f"SELECT {_COLS}, beats FROM app.drill_runs WHERE id = :id"), {"id": number}
            )
            row = got.mappings().first()
            return None if row is None else _row(row, beats=True)

    async def abandon_running(self, ctx: SessionContext) -> int:
        """Close every run a restart left `running`; called once at startup, when no drill
        of this process can be running yet."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.drill_runs SET status = 'failed', error = :error,"
                    " updated_at = now() WHERE status = 'running'"
                ),
                {"error": INTERRUPTED},
            )
            return int(getattr(got, "rowcount", 0) or 0)
