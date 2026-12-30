"""Host-metrics time-series: sampling, hourly rollup, retention, and reads.

The worker (the singleton background loop) samples the supervisor's `/metrics`
every 5 s into `app.host_metrics`, rolls it up into one row a minute
(`app.host_metrics_minute`) and one an hour (`app.host_metrics_hourly`), and prunes each
tier on its own retention window: log fast, then bucket it out (owner, 2026-12-16). The Ops
history endpoint and the agent's `query_server_metrics` tool read through
`history()`. Every write runs under the owner `SYSTEM_CTX`; the tables are
owner-only (migration 0082), so the RLS policy is the real gate.

Retention and rollup are app-side (plain SQL on the worker tick) rather than
Timescale background policies: the codebase schedules app-side throughout, and
the test harness disables Timescale's background workers — so a policy would be
both out of step and untestable. The cost is trivial at personal scale: two days of 5 s
samples and thirty of minutes are each under 10^5 rows.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import CursorResult, text

from jbrain.db.session import scoped_session

if TYPE_CHECKING:
    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.db.session import SessionContext

# Retention per tier: fine samples for the last two days, minutes for a month, hours for a
# year. Each read range lands on the finest tier that still covers it.
RAW_RETENTION = timedelta(days=2)
MINUTE_RETENTION = timedelta(days=30)
HOURLY_RETENTION = timedelta(days=365)

# A history query at/under this span reads raw 5 s rows (downsampled to fit), up to
# MINUTE_QUERY_MAX the minute rollup, and wider the hourly one, so no chart scans 10^6 rows.
RAW_QUERY_MAX = RAW_RETENTION
MINUTE_QUERY_MAX = MINUTE_RETENTION

# Target point count for a history series — enough to read a trend, small enough
# to keep the payload light and the SVG path cheap.
MAX_POINTS = 300

# The sampler walks back this far each tick when refreshing the rollup, so the
# current partial hour and the one before it stay fresh between restarts; a boot
# pass covers the full window in case the worker was down longer.
ROLLUP_WINDOW = timedelta(hours=3)
# The boot pass's reach: an hour short of raw retention, so the oldest bucket it rebuilds
# still has every one of its raw rows. Rebuilt from a pruned edge, the upsert would replace
# a whole hour with its last few minutes.
BOOT_ROLLUP_WINDOW = RAW_RETENTION - timedelta(hours=1)
# A caller computes `since` a moment before history() reads the clock, so "30d" arrives a
# few milliseconds past thirty days; this lets it still read the tier built for it.
_TIER_SLACK = timedelta(minutes=1)

_SAMPLE_INTERVAL_SECONDS = 5


def _utcnow() -> datetime:
    return datetime.now(tz=UTC)


def fan_rpm_max_of(fan_rpm: dict[str, int] | None) -> int | None:
    """The hottest fan's RPM, or None when the host reports no fans — lifted to a
    scalar at write time so it graphs and rolls up without unpacking the jsonb."""
    if not fan_rpm:
        return None
    return max(fan_rpm.values())


# Each throughput series: the stored rate column -> (metrics section, counter field
# within it). The supervisor reports monotonic byte counters; the tracker below
# diffs them into bytes/sec so history graphs a rate, not an ever-climbing total.
_RATE_SOURCES: dict[str, tuple[str, str]] = {
    "net_rx_bps": ("net", "rx_bytes"),
    "net_tx_bps": ("net", "tx_bytes"),
    "disk_read_bps": ("disk_io", "read_bytes"),
    "disk_write_bps": ("disk_io", "write_bytes"),
}


def _breakdown(metrics: dict[str, Any]) -> dict[str, Any]:
    """The supervisor's /proc/meminfo passthrough, or empty when it does not send one."""
    value = metrics.get("mem_breakdown")
    return value if isinstance(value, dict) else {}


def _gpu_mem(metrics: dict[str, Any]) -> dict[str, Any]:
    """The supervisor's amdgpu `mem_info_*` counters, or empty on a box without them."""
    value = metrics.get("gpu_mem")
    return value if isinstance(value, dict) else {}


def _counters(metrics: dict[str, Any]) -> dict[str, int | None]:
    """Pull the cumulative byte counters out of a `/metrics` payload, one per rate
    series — None for a series the supervisor didn't report (an older build, or a
    read that failed), which the tracker turns into a null rate."""
    out: dict[str, int | None] = {}
    for col, (section, field) in _RATE_SOURCES.items():
        block = metrics.get(section)
        value = block.get(field) if isinstance(block, dict) else None
        out[col] = value if isinstance(value, int) else None
    return out


class RateTracker:
    """Turns the supervisor's monotonic byte counters into per-second throughput.

    The worker holds ONE instance across sampling ticks; each `rates(now_s,
    metrics)` diffs the current counters against the previous successful sample.
    The first call (no prior), a non-positive time delta, and any counter that went
    backwards (a reboot reset, or the field dropping out) yield None for that series
    — never a bogus negative or divide-by-zero spike. Only successful samples
    advance the baseline, so a missed tick just widens the next real interval."""

    def __init__(self) -> None:
        self._prev_s: float | None = None
        self._prev: dict[str, int] = {}

    def rates(self, now_s: float, metrics: dict[str, Any]) -> dict[str, float | None]:
        current = _counters(metrics)
        out: dict[str, float | None] = dict.fromkeys(_RATE_SOURCES)
        dt = None if self._prev_s is None else now_s - self._prev_s
        if dt is not None and dt > 0:
            for col in _RATE_SOURCES:
                cur, old = current[col], self._prev.get(col)
                if cur is not None and old is not None and cur >= old:
                    out[col] = (cur - old) / dt
        self._prev_s = now_s
        self._prev = {k: v for k, v in current.items() if v is not None}
        return out


async def fetch_supervisor_metrics(
    client: httpx.AsyncClient, token: str, *, containers: bool = True
) -> dict[str, Any] | None:
    """GET the supervisor's host metrics, or None on any failure — the sampler
    skips a tick rather than letting a supervisor blip kill the worker loop.
    `containers=False` skips the per-container memory, the one part that asks Docker
    for each container's stats, so the 5 s sample stays cheap."""
    try:
        resp = await client.get(
            "/metrics",
            headers={"Authorization": f"Bearer {token}"},
            params=None if containers else {"containers": "false"},
        )
        resp.raise_for_status()
        return cast("dict[str, Any]", resp.json())
    except Exception:  # noqa: BLE001 - a missed sample is never worth a crash
        return None


async def sample_once(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    client: httpx.AsyncClient,
    token: str,
    *,
    tracker: RateTracker | None = None,
    now_s: float | None = None,
    containers: bool = True,
) -> bool:
    """Fetch the supervisor's host metrics and store one raw sample. Returns
    False (storing nothing) when the supervisor is unreachable — a missed tick.

    A `tracker` (the worker's long-lived one) derives network/disk throughput from
    the delta since the last successful sample; without it the rate columns store
    NULL. Only a successful fetch advances the tracker, so a missed tick doesn't
    corrupt the next interval's rate."""
    metrics = await fetch_supervisor_metrics(client, token, containers=containers)
    if metrics is None:
        return False
    rates = None
    if tracker is not None:
        rates = tracker.rates(time.monotonic() if now_s is None else now_s, metrics)
    await store_sample(maker, ctx, metrics, rates=rates)
    return True


async def store_sample(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    metrics: dict[str, Any],
    *,
    captured_at: datetime | None = None,
    rates: Mapping[str, float | None] | None = None,
) -> None:
    """Insert one raw sample from a supervisor `/metrics` payload. `rates` carries
    the derived network/disk throughput (bytes/sec); absent → the rate columns
    store NULL."""
    fan_rpm = metrics.get("fan_rpm")
    rates = rates or {}
    temps = metrics.get("temps_c") or {}
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text(
                """
                INSERT INTO app.host_metrics (
                    captured_at, mem_total_bytes, mem_available_bytes,
                    mem_free_bytes, mem_cached_bytes, mem_sreclaimable_bytes,
                    gtt_used_bytes, gtt_total_bytes, vram_used_bytes,
                    swap_total_bytes, swap_free_bytes, disk_total_bytes, disk_free_bytes,
                    load_1m, load_5m, load_15m, uptime_seconds, gpu_busy_percent,
                    power_w, fan_rpm_max, fan_rpm, containers,
                    net_rx_bps, net_tx_bps, disk_read_bps, disk_write_bps,
                    gpu_temp_c, cpu_temp_c, cpu_tctl_c
                ) VALUES (
                    coalesce(:captured_at, now()), :mem_total, :mem_avail,
                    :mem_free, :mem_cached, :mem_sreclaimable,
                    :gtt_used, :gtt_total, :vram_used,
                    :swap_total, :swap_free, :disk_total, :disk_free,
                    :load_1m, :load_5m, :load_15m, :uptime, :gpu,
                    :power, :fan_max, cast(:fan_rpm AS jsonb), cast(:containers AS jsonb),
                    :net_rx_bps, :net_tx_bps, :disk_read_bps, :disk_write_bps,
                    :gpu_temp, :cpu_temp, :cpu_tctl
                )
                """
            ),
            {
                "captured_at": captured_at,
                "mem_total": metrics["mem_total_bytes"],
                "mem_avail": metrics["mem_available_bytes"],
                # The supervisor already measures all of this each tick and ships it on
                # /metrics; it was simply dropped at the point of storage, which is why the
                # 2026-08-19 livelock left no readable trace. `.get` throughout: an older
                # supervisor, a non-AMD box or a kernel without a field stores NULL.
                "mem_free": _breakdown(metrics).get("MemFree"),
                "mem_cached": _breakdown(metrics).get("Cached"),
                "mem_sreclaimable": _breakdown(metrics).get("SReclaimable"),
                "gtt_used": _gpu_mem(metrics).get("gtt_used_bytes"),
                "gtt_total": _gpu_mem(metrics).get("gtt_total_bytes"),
                "vram_used": _gpu_mem(metrics).get("vram_used_bytes"),
                "swap_total": metrics["swap_total_bytes"],
                "swap_free": metrics["swap_free_bytes"],
                "disk_total": metrics["disk_total_bytes"],
                "disk_free": metrics["disk_free_bytes"],
                "load_1m": metrics["load_1m"],
                "load_5m": metrics["load_5m"],
                "load_15m": metrics["load_15m"],
                "uptime": metrics["uptime_seconds"],
                "gpu": metrics.get("gpu_busy_percent"),
                "power": metrics.get("apu_power_w"),
                "fan_max": fan_rpm_max_of(fan_rpm),
                "fan_rpm": json.dumps(fan_rpm) if fan_rpm is not None else None,
                "containers": json.dumps(metrics.get("containers"))
                if metrics.get("containers") is not None
                else None,
                "net_rx_bps": rates.get("net_rx_bps"),
                "net_tx_bps": rates.get("net_tx_bps"),
                "disk_read_bps": rates.get("disk_read_bps"),
                "disk_write_bps": rates.get("disk_write_bps"),
                "gpu_temp": temps.get("GPU"),
                "cpu_temp": temps.get("CPU"),
                "cpu_tctl": temps.get("CPU Tctl"),
            },
        )


# Used memory as the residency floor counts it (`host_metrics.read_memory_gb`): page cache is
# USED, only free pages and reclaimable slab are not. Every memory number the owner sees uses this
# one definition; the history once used `MemAvailable`, which reads ~the page cache lower than the
# LLM settings meter and the live tile, so the same instant showed two different "used" figures.
# Samples from before the breakdown columns existed fall back to `MemAvailable`.
_MEM_USED = (
    "mem_total_bytes - coalesce(mem_free_bytes + coalesce(mem_sreclaimable_bytes, 0), "
    "mem_available_bytes)"
)

# The rollup aggregates raw samples into one row per bucket of its tier. mem/swap/disk are
# stored as *used* (total - free) so the history reader is uniform across tables. The
# minute and hourly tiers share it, so they always carry the same columns.
_ROLLUP_SQL = """
INSERT INTO app.{table} AS h (
    bucket, sample_count, load_1m_avg, load_1m_max, load_5m_avg, load_15m_avg,
    mem_total_bytes, mem_used_avg, mem_used_max, swap_used_avg, swap_used_max,
    disk_total_bytes, disk_used_avg, disk_used_max,
    gpu_busy_avg, gpu_busy_max, fan_rpm_avg, fan_rpm_max, power_w_avg, power_w_max,
    net_rx_bps_avg, net_rx_bps_max, net_tx_bps_avg, net_tx_bps_max,
    disk_read_bps_avg, disk_read_bps_max, disk_write_bps_avg, disk_write_bps_max,
    mem_free_min, gtt_used_max, mem_cached_avg, mem_in_use_max,
    gpu_temp_avg, gpu_temp_max, cpu_temp_avg, cpu_temp_max
)
SELECT
    time_bucket(INTERVAL '{width}', captured_at),
    count(*),
    avg(load_1m), max(load_1m), avg(load_5m), avg(load_15m),
    max(mem_total_bytes),
    avg({mem_used})::bigint,
    max({mem_used}),
    avg(swap_total_bytes - swap_free_bytes)::bigint,
    max(swap_total_bytes - swap_free_bytes),
    max(disk_total_bytes),
    avg(disk_total_bytes - disk_free_bytes)::bigint,
    max(disk_total_bytes - disk_free_bytes),
    avg(gpu_busy_percent), max(gpu_busy_percent),
    avg(fan_rpm_max), max(fan_rpm_max),
    avg(power_w), max(power_w),
    avg(net_rx_bps), max(net_rx_bps), avg(net_tx_bps), max(net_tx_bps),
    avg(disk_read_bps), max(disk_read_bps), avg(disk_write_bps), max(disk_write_bps),
    min(mem_free_bytes), max(gtt_used_bytes),
    avg(mem_cached_bytes)::bigint, max({mem_used} - mem_cached_bytes),
    avg(gpu_temp_c), max(gpu_temp_c), avg(cpu_temp_c), max(cpu_temp_c)
FROM app.host_metrics
WHERE captured_at >= time_bucket(INTERVAL '{width}', CAST(:since AS timestamptz))
GROUP BY 1
ON CONFLICT (bucket) DO UPDATE SET
    sample_count = EXCLUDED.sample_count,
    load_1m_avg = EXCLUDED.load_1m_avg, load_1m_max = EXCLUDED.load_1m_max,
    load_5m_avg = EXCLUDED.load_5m_avg, load_15m_avg = EXCLUDED.load_15m_avg,
    mem_total_bytes = EXCLUDED.mem_total_bytes,
    mem_used_avg = EXCLUDED.mem_used_avg, mem_used_max = EXCLUDED.mem_used_max,
    swap_used_avg = EXCLUDED.swap_used_avg, swap_used_max = EXCLUDED.swap_used_max,
    disk_total_bytes = EXCLUDED.disk_total_bytes,
    disk_used_avg = EXCLUDED.disk_used_avg, disk_used_max = EXCLUDED.disk_used_max,
    gpu_busy_avg = EXCLUDED.gpu_busy_avg, gpu_busy_max = EXCLUDED.gpu_busy_max,
    fan_rpm_avg = EXCLUDED.fan_rpm_avg, fan_rpm_max = EXCLUDED.fan_rpm_max,
    power_w_avg = EXCLUDED.power_w_avg, power_w_max = EXCLUDED.power_w_max,
    net_rx_bps_avg = EXCLUDED.net_rx_bps_avg, net_rx_bps_max = EXCLUDED.net_rx_bps_max,
    net_tx_bps_avg = EXCLUDED.net_tx_bps_avg, net_tx_bps_max = EXCLUDED.net_tx_bps_max,
    disk_read_bps_avg = EXCLUDED.disk_read_bps_avg,
    disk_read_bps_max = EXCLUDED.disk_read_bps_max,
    disk_write_bps_avg = EXCLUDED.disk_write_bps_avg,
    disk_write_bps_max = EXCLUDED.disk_write_bps_max,
    mem_free_min = EXCLUDED.mem_free_min,
    gtt_used_max = EXCLUDED.gtt_used_max,
    mem_cached_avg = EXCLUDED.mem_cached_avg,
    mem_in_use_max = EXCLUDED.mem_in_use_max,
    gpu_temp_avg = EXCLUDED.gpu_temp_avg, gpu_temp_max = EXCLUDED.gpu_temp_max,
    cpu_temp_avg = EXCLUDED.cpu_temp_avg, cpu_temp_max = EXCLUDED.cpu_temp_max
"""


async def rollup(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    window: timedelta = ROLLUP_WINDOW,
    now: datetime | None = None,
) -> int:
    """Upsert minute and hourly rollups for raw samples captured within `window`.
    Idempotent (ON CONFLICT refresh), so re-running keeps the current partial bucket
    current. Each tier's window starts on a whole bucket of its own: the upsert REPLACES a
    row, so one rebuilt from a window starting mid-hour kept only that hour's tail.
    Returns the number of bucket rows written across both tiers."""
    since = (now or _utcnow()) - window
    written = 0
    async with scoped_session(maker, ctx) as session:
        for table, width in _ROLLUPS:
            sql = _ROLLUP_SQL.format(table=table, width=width, mem_used=_MEM_USED)
            result = await session.execute(text(sql), {"since": since})
            written += cast("CursorResult[Any]", result).rowcount or 0
    return written


_ROLLUPS = (("host_metrics_minute", "1 minute"), ("host_metrics_hourly", "1 hour"))


async def prune(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    now: datetime | None = None,
) -> tuple[int, int, int]:
    """Delete each tier past its retention. Returns `(raw_deleted, minute_deleted,
    hourly_deleted)`. A time-ranged DELETE on the partition column lets Timescale exclude
    whole chunks, so this stays cheap."""
    moment = now or _utcnow()
    async with scoped_session(maker, ctx) as session:
        raw = await session.execute(
            text("DELETE FROM app.host_metrics WHERE captured_at < :cut"),
            {"cut": moment - RAW_RETENTION},
        )
        minute = await session.execute(
            text("DELETE FROM app.host_metrics_minute WHERE bucket < :cut"),
            {"cut": moment - MINUTE_RETENTION},
        )
        hourly = await session.execute(
            text("DELETE FROM app.host_metrics_hourly WHERE bucket < :cut"),
            {"cut": moment - HOURLY_RETENTION},
        )
    return (
        cast("CursorResult[Any]", raw).rowcount or 0,
        cast("CursorResult[Any]", minute).rowcount or 0,
        cast("CursorResult[Any]", hourly).rowcount or 0,
    )


# Raw and the rollups share these output aliases so a point is built the same way from
# any source. Raw derives *used* on the fly; the minute and hourly tiers read the stored
# *_avg (`_ROLLUP_SELECT`, one column set for both).
# Each downsample bucket carries BOTH the average (the chart's line) and the peak
# (`*_max`, the chart's band) so a spike shorter than a bucket isn't averaged out
# of view. Network/disk throughput report the bucket MAX only — a peak-throughput
# history is what "did it saturate?" wants, so there is no separate average line.
_RAW_SELECT = f"""
    avg(load_1m) AS load_1m, max(load_1m) AS load_1m_max,
    avg(load_5m) AS load_5m, avg(load_15m) AS load_15m,
    avg({_MEM_USED})::bigint AS mem_used,
    max({_MEM_USED})::bigint AS mem_used_max,
    max(mem_total_bytes) AS mem_total,
    avg(mem_cached_bytes)::bigint AS mem_cached,
    max({_MEM_USED} - mem_cached_bytes)::bigint AS mem_in_use_max,
    avg(swap_total_bytes - swap_free_bytes)::bigint AS swap_used,
    avg(disk_total_bytes - disk_free_bytes)::bigint AS disk_used,
    max(disk_total_bytes - disk_free_bytes)::bigint AS disk_used_max,
    max(disk_total_bytes) AS disk_total,
    avg(gpu_busy_percent) AS gpu, max(gpu_busy_percent) AS gpu_max,
    max(fan_rpm_max) AS fan, avg(power_w) AS power, max(power_w) AS power_max,
    max(net_rx_bps) AS net_rx, max(net_tx_bps) AS net_tx,
    max(disk_read_bps) AS disk_read, max(disk_write_bps) AS disk_write,
    avg(gpu_temp_c) AS gpu_temp, max(gpu_temp_c) AS gpu_temp_max,
    avg(cpu_temp_c) AS cpu_temp, max(cpu_temp_c) AS cpu_temp_max
"""

_ROLLUP_SELECT = """
    avg(load_1m_avg) AS load_1m, max(load_1m_max) AS load_1m_max,
    avg(load_5m_avg) AS load_5m, avg(load_15m_avg) AS load_15m,
    avg(mem_used_avg)::bigint AS mem_used, max(mem_used_max)::bigint AS mem_used_max,
    max(mem_total_bytes) AS mem_total,
    avg(mem_cached_avg)::bigint AS mem_cached, max(mem_in_use_max)::bigint AS mem_in_use_max,
    avg(swap_used_avg)::bigint AS swap_used,
    avg(disk_used_avg)::bigint AS disk_used, max(disk_used_max)::bigint AS disk_used_max,
    max(disk_total_bytes) AS disk_total,
    avg(gpu_busy_avg) AS gpu, max(gpu_busy_max) AS gpu_max,
    max(fan_rpm_max) AS fan, avg(power_w_avg) AS power, max(power_w_max) AS power_max,
    max(net_rx_bps_max) AS net_rx, max(net_tx_bps_max) AS net_tx,
    max(disk_read_bps_max) AS disk_read, max(disk_write_bps_max) AS disk_write,
    avg(gpu_temp_avg) AS gpu_temp, max(gpu_temp_max) AS gpu_temp_max,
    avg(cpu_temp_avg) AS cpu_temp, max(cpu_temp_max) AS cpu_temp_max
"""


def _round(value: Any) -> float | None:
    return round(float(value), 3) if value is not None else None


async def history(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    since: datetime,
    until: datetime | None = None,
    max_points: int = MAX_POINTS,
) -> dict[str, Any]:
    """Downsampled host-metrics series for `[since, until)`.

    Reads raw 5 s rows for spans up to RAW_QUERY_MAX, the minute rollup up to
    MINUTE_QUERY_MAX, the hourly one beyond (or a coarser tier when the finer one no longer
    reaches back to `since`), and `time_bucket`s any of them to
    ~`max_points` so the chart payload stays small regardless of span. Every point carries
    the same keys (mem/swap/disk as *used* bytes plus their totals), so the frontend renders
    one shape."""
    now = _utcnow()
    until = until or now
    span = max(until - since, timedelta(seconds=_SAMPLE_INTERVAL_SECONDS))
    # A window's tier is the finest that still holds its start: an hour from five days ago
    # is a short span, but its raw rows were pruned at two days.
    age = now - since
    if span <= RAW_QUERY_MAX + _TIER_SLACK and age <= RAW_RETENTION + _TIER_SLACK:
        resolution, table, time_col = "raw", "app.host_metrics", "captured_at"
        select_body, floor = _RAW_SELECT, _SAMPLE_INTERVAL_SECONDS
    elif span <= MINUTE_QUERY_MAX + _TIER_SLACK and age <= MINUTE_RETENTION + _TIER_SLACK:
        resolution, table, time_col = "minute", "app.host_metrics_minute", "bucket"
        select_body, floor = _ROLLUP_SELECT, 60
    else:
        resolution, table, time_col = "hourly", "app.host_metrics_hourly", "bucket"
        select_body, floor = _ROLLUP_SELECT, 3600
    step = max(floor, int(span.total_seconds() // max(max_points, 1)))

    sql = f"""
        SELECT time_bucket(make_interval(secs => :step), {time_col}) AS t, {select_body}
        FROM {table}
        WHERE {time_col} >= :since AND {time_col} < :until
        GROUP BY t ORDER BY t
    """  # noqa: S608 - table/column names are module constants, only values bind
    async with scoped_session(maker, ctx) as session:
        rows = (
            (await session.execute(text(sql), {"step": step, "since": since, "until": until}))
            .mappings()
            .all()
        )

    def _int(value: Any) -> int | None:
        return int(value) if value is not None else None

    points = [
        {
            "t": r["t"].isoformat(),
            "load_1m": _round(r["load_1m"]),
            "load_1m_max": _round(r["load_1m_max"]),
            "load_5m": _round(r["load_5m"]),
            "load_15m": _round(r["load_15m"]),
            "mem_used_bytes": _int(r["mem_used"]),
            "mem_used_max_bytes": _int(r["mem_used_max"]),
            "mem_total_bytes": _int(r["mem_total"]),
            # Page cache, inside `mem_used_bytes` (it counts as used here) but drawn apart so a
            # refilling cache doesn't read as a leak. Null where the bucket predates it.
            "mem_cached_bytes": _int(r["mem_cached"]),
            "mem_in_use_max_bytes": _int(r["mem_in_use_max"]),
            "swap_used_bytes": _int(r["swap_used"]),
            "disk_used_bytes": _int(r["disk_used"]),
            "disk_used_max_bytes": _int(r["disk_used_max"]),
            "disk_total_bytes": _int(r["disk_total"]),
            "gpu_busy_percent": _round(r["gpu"]),
            "gpu_busy_max": _round(r["gpu_max"]),
            "fan_rpm_max": _int(r["fan"]),
            "power_w": _round(r["power"]),
            "power_w_max": _round(r["power_max"]),
            "net_rx_bps": _round(r["net_rx"]),
            "net_tx_bps": _round(r["net_tx"]),
            "disk_read_bps": _round(r["disk_read"]),
            "disk_write_bps": _round(r["disk_write"]),
            # °C; null where the bucket predates migration 0425 or the box has no sensor.
            "gpu_temp_c": _round(r["gpu_temp"]),
            "gpu_temp_max_c": _round(r["gpu_temp_max"]),
            "cpu_temp_c": _round(r["cpu_temp"]),
            "cpu_temp_max_c": _round(r["cpu_temp_max"]),
        }
        for r in rows
    ]
    return {
        "resolution": resolution,
        "step_seconds": step,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "points": points,
    }
