"""Host metrics: keep the chip temperatures, so the Ops history can chart them.

The supervisor has shipped `temps_c` on every `/metrics` sample since #3114, and the sampler
dropped it at the point of storage, as it once did the meminfo breakdown. The owner asked for
temperature in the history charts on 2026-12-29, the morning the CPU tile read 98 °C at idle,
and a history is what tells a sensor pinned at one value from a chip that heats with load.

- Raw tier: `gpu_temp_c` (amdgpu edge), `cpu_temp_c` (the hottest core die, else Tdie) and
  `cpu_tctl_c` (k10temp Tctl, kept apart because on this chip it read its 98 °C limit at
  idle; two days of it settle whether it ever moves).
- Both rollup tiers: avg and max of the GPU and CPU figures. Tctl stays raw-only.

Nullable throughout: older samples and boxes without a sensor store NULL.

Revision ID: 0425
Revises: 0424
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0425"
down_revision = "0424"
branch_labels = None
depends_on = None

_RAW = ("gpu_temp_c", "cpu_temp_c", "cpu_tctl_c")
_ROLLUPS = ("host_metrics_minute", "host_metrics_hourly")
_ROLLUP_COLUMNS = ("gpu_temp_avg", "gpu_temp_max", "cpu_temp_avg", "cpu_temp_max")


def upgrade() -> None:
    for column in _RAW:
        op.add_column("host_metrics", sa.Column(column, sa.Float(), nullable=True), schema="app")
    for table in _ROLLUPS:
        for column in _ROLLUP_COLUMNS:
            op.add_column(table, sa.Column(column, sa.Float(), nullable=True), schema="app")


def downgrade() -> None:
    for table in reversed(_ROLLUPS):
        for column in reversed(_ROLLUP_COLUMNS):
            op.drop_column(table, column, schema="app")
    for column in reversed(_RAW):
        op.drop_column("host_metrics", column, schema="app")
