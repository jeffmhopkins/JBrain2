"""Host metrics rollups: keep the page cache apart from the rest of used memory.

The Ops Memory graph counts page cache as used, deliberately (`host_metrics.read_memory_gb`:
reclaim under GTT pressure is what livelocked this box). But drawn as one line, a cache
refilling after an update reads as a leak: on 2026-12-25 the owner saw 69% climb to 75% over
a morning and asked whether memory was leaking, when GTT and program memory were flat and the
climb was mostly the cache coming back. The graph now draws in-use memory as its line and the
cache as a band on top, so the total it always showed is still the band's top edge.

The raw tier already stores `mem_cached_bytes` (0168); the rollups never kept it. Two
columns, on both rollup tiers:
- `mem_cached_avg`: the bucket's mean page cache, for the band.
- `mem_in_use_max`: the bucket's peak of used-minus-cache. Not `mem_used_max - cache`: the
  cache peak and the used peak need not land on the same sample.

Nullable: buckets older than the raw tier have no cache figure and the graph falls back to
its single line there. The upgrade refills both from the raw rows still kept (two days), so
the shorter ranges show the split at once. The SQL is a frozen copy of the app's rollup
expression, as a migration must not import app code.

Revision ID: 0386
Revises: 0385
Create Date: 2026-12-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0386"
down_revision = "0385"
branch_labels = None
depends_on = None

_TABLES = (("host_metrics_minute", "1 minute"), ("host_metrics_hourly", "1 hour"))
_COLUMNS = ("mem_cached_avg", "mem_in_use_max")

_USED = (
    "mem_total_bytes - coalesce(mem_free_bytes + coalesce(mem_sreclaimable_bytes, 0), "
    "mem_available_bytes)"
)

_REFILL = """
UPDATE app.{table} AS h
SET mem_cached_avg = s.cached, mem_in_use_max = s.in_use_max
FROM (
    SELECT
        time_bucket(INTERVAL '{width}', captured_at) AS bucket,
        avg(mem_cached_bytes)::bigint AS cached,
        max({used} - mem_cached_bytes) AS in_use_max
    FROM app.host_metrics
    WHERE mem_cached_bytes IS NOT NULL
    GROUP BY 1
) AS s
WHERE h.bucket = s.bucket
"""


def upgrade() -> None:
    for table, width in _TABLES:
        for column in _COLUMNS:
            op.add_column(table, sa.Column(column, sa.BigInteger(), nullable=True), schema="app")
        op.execute(_REFILL.format(table=table, width=width, used=_USED))


def downgrade() -> None:
    for table, _width in reversed(_TABLES):
        for column in reversed(_COLUMNS):
            op.drop_column(table, column, schema="app")
