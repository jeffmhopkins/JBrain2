"""Each panel's battery level over time (`app.panel_battery`, migration 0387).

Written by the telemetry route under the panel's own context, read by the owner as fixed-width
buckets for the plot in Device settings. A bucket with no report in it is a gap, never an
interpolation: a panel that stopped reporting has no level for that stretch, and a line drawn
across it would claim one.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Long enough for the widest range the plot offers (30 days) with room to spare; trimmed by the
# panel's own write, so the table never needs a sweeper.
RETENTION_DAYS = 90

# At most one row per panel this often. Reports come every fifteen minutes, but a report-now
# or a reboot loop can send many more, and a key in the wrong hands could post in a loop; the
# plot's finest bucket is half an hour, so nothing it draws needs more.
MIN_GAP_SECONDS = 120

# The plot's widest range and its finest grid. Telemetry arrives every fifteen minutes, so a
# bucket much narrower than that is mostly gaps.
MAX_SECONDS = 31 * 86_400
MAX_BUCKETS = 400
MIN_STEP_SECONDS = 60


async def record_battery(
    session: AsyncSession, principal_id: str, pct: int, charging: bool
) -> None:
    """One reading for this panel unless it has one from the last `MIN_GAP_SECONDS`, and its
    own rows past retention dropped in the same go."""
    await session.execute(
        text(
            """
            INSERT INTO app.panel_battery (principal_id, at, pct, charging)
            SELECT CAST(:me AS uuid), now(), :pct, :chg
            WHERE NOT EXISTS (
                SELECT 1 FROM app.panel_battery
                WHERE principal_id = CAST(:me AS uuid)
                  AND at > now() - make_interval(secs => :gap)
            )
            ON CONFLICT (principal_id, at) DO NOTHING
            """
        ),
        {"me": principal_id, "pct": pct, "chg": charging, "gap": MIN_GAP_SECONDS},
    )
    await session.execute(
        text(
            """
            DELETE FROM app.panel_battery
            WHERE principal_id = CAST(:me AS uuid)
              AND at < now() - make_interval(days => :days)
            """
        ),
        {"me": principal_id, "days": RETENTION_DAYS},
    )


@dataclass(frozen=True)
class BatteryHistory:
    start_ms: int
    step_ms: int
    # Mean level per bucket, oldest first; None where the panel sent nothing.
    pct: list[float | None]
    # Whether any reading in the bucket was charging; None where there was no reading.
    charging: list[bool | None]


def plan_grid(now_s: float, seconds: int, buckets: int) -> tuple[int, int, int]:
    """(start_s, step_s, n): whole steps anchored on the epoch, the last one holding now, so a
    reading keeps its bucket from one poll to the next."""
    seconds = max(MIN_STEP_SECONDS, min(seconds, MAX_SECONDS))
    buckets = max(1, min(buckets, MAX_BUCKETS))
    step = max(MIN_STEP_SECONDS, -(-seconds // buckets))
    end = (int(now_s) // step + 1) * step
    n = -(-seconds // step)
    return end - n * step, step, n


async def battery_history(
    session: AsyncSession, device_id: str, seconds: int, buckets: int, now_s: float
) -> BatteryHistory:
    """The panel's level in `buckets` columns over the last `seconds`.

    By the panel's NAME rather than its one key: every flash mints a fresh device key under
    the same name, and the history should run across a re-flash the way the fleet view's single
    row does (`panel_status`'s `DISTINCT ON (label)`)."""
    start_s, step_s, n = plan_grid(now_s, seconds, buckets)
    rows = (
        await session.execute(
            text(
                """
                SELECT floor((EXTRACT(EPOCH FROM b.at) - :start) / :step)::int AS i,
                       avg(b.pct)::float8, bool_or(b.charging)
                FROM app.panel_battery b
                JOIN app.principals p ON p.id = b.principal_id
                WHERE p.kind = 'device_key'
                  AND p.label = (
                      SELECT label FROM app.principals
                      WHERE id = CAST(:dev AS uuid) AND kind = 'device_key'
                  )
                  AND b.at >= to_timestamp(:start)
                GROUP BY i
                """
            ),
            {"dev": device_id, "start": start_s, "step": step_s},
        )
    ).all()
    pct: list[float | None] = [None] * n
    charging: list[bool | None] = [None] * n
    for i, avg, chg in rows:
        if 0 <= int(i) < n:
            pct[int(i)] = round(float(avg), 1)
            charging[int(i)] = bool(chg)
    return BatteryHistory(
        start_ms=start_s * 1000, step_ms=step_s * 1000, pct=pct, charging=charging
    )
