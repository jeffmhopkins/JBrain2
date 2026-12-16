"""Host metrics: a one-minute rollup between the raw samples and the hourly one.

The worker now samples the host every 5 s instead of 30, so a 6h graph has thirty readings
a column instead of five, and a job that holds the GPU for minutes reads as one solid run
(owner, 2026-12-16: "log faster, and then slowly bucket that out"). At that rate raw rows
are kept two days, not thirty; this table carries the middle tier, one row per minute for
thirty days, with the same columns as the hourly rollup so one reader serves both.

`LIKE … INCLUDING ALL` copies the hourly table's columns, defaults and primary key
(`bucket`), so a column added to the rollup later is added to both. Owner-only like its
siblings (migration 0082). The upgrade backfills it from the raw rows already kept, so the
30-day view does not go blank when the raw tier is pruned to two days; the rollup below is a
frozen copy of the app's, as a migration must not import app code that keeps changing.

Revision ID: 0319
Revises: 0318
Create Date: 2026-12-16
"""

from alembic import op

_BACKFILL = """
INSERT INTO app.host_metrics_minute (
    bucket, sample_count, load_1m_avg, load_1m_max, load_5m_avg, load_15m_avg,
    mem_total_bytes, mem_used_avg, mem_used_max, swap_used_avg, swap_used_max,
    disk_total_bytes, disk_used_avg, disk_used_max,
    gpu_busy_avg, gpu_busy_max, fan_rpm_avg, fan_rpm_max, power_w_avg, power_w_max,
    net_rx_bps_avg, net_rx_bps_max, net_tx_bps_avg, net_tx_bps_max,
    disk_read_bps_avg, disk_read_bps_max, disk_write_bps_avg, disk_write_bps_max,
    mem_free_min, gtt_used_max
)
SELECT
    time_bucket(INTERVAL '1 minute', captured_at),
    count(*),
    avg(load_1m), max(load_1m), avg(load_5m), avg(load_15m),
    max(mem_total_bytes),
    avg(mem_total_bytes - mem_available_bytes)::bigint,
    max(mem_total_bytes - mem_available_bytes),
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
    min(mem_free_bytes), max(gtt_used_bytes)
FROM app.host_metrics
GROUP BY 1
"""

revision = "0319"
down_revision = "0318"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE app.host_metrics_minute (LIKE app.host_metrics_hourly INCLUDING ALL)")
    op.execute(
        """
        SELECT create_hypertable(
            'app.host_metrics_minute',
            by_range('bucket', INTERVAL '7 days'),
            if_not_exists => TRUE
        )
        """
    )
    op.execute("ALTER TABLE app.host_metrics_minute ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.host_metrics_minute FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY host_metrics_minute_owner ON app.host_metrics_minute
        USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.host_metrics_minute TO jbrain_app")
    op.execute(_BACKFILL)


def downgrade() -> None:
    op.execute("DROP TABLE app.host_metrics_minute")
