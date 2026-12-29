// The standard host-metrics series (load, memory, disk, GPU, power, temperature, fan,
// network, disk I/O) mapped from
// raw MetricPoints into TimeSeriesPlot's PlotSeries. Shared by the Ops history
// card and the agent's `server_metrics` tool view so both render identically; the
// palette lives here (the component, not model data, owns colors — DESIGN.md).

import type { MetricPoint } from "../api/client";
import type { PlotSeries } from "./TimeSeriesPlot";

const pct = (v: number) => `${Math.round(v)}%`;

// Throughput bytes/sec -> human, 1024-base to match the memory/disk readouts.
function rate(v: number): string {
  const units = ["B", "KB", "MB", "GB"];
  let n = v;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i += 1;
  }
  return `${i > 0 && n < 10 ? n.toFixed(1) : Math.round(n)} ${units[i]}/s`;
}

const ratio = (used: number | null, total: number | null): number | null =>
  used != null && total ? (used / total) * 100 : null;

export function serverMetricSeries(points: MetricPoint[]): PlotSeries[] {
  return [
    {
      // The load average: threads running or waiting, not a percentage (owner,
      // 2026-11-15, read ~10 on a 32-thread box as "10%").
      label: "CPU load (threads running or waiting)",
      lines: [
        {
          color: "var(--steel)",
          values: points.map((p) => p.load_1m),
          band: points.map((p) => p.load_1m_max),
        },
      ],
      fmt: (v) => v.toFixed(2),
    },
    {
      // Page cache counts as used here (the model loader can't lean on reclaiming it on
      // this box), but one line through both read as a leak while the cache refilled after
      // an update (owner, 2026-12-25). So the line is the rest of used memory and the cache
      // is a band on top; the band's top edge is the same total the single line showed.
      // A bucket from before the cache was kept has no band and draws the total as before.
      label: "Memory",
      lines: [
        {
          label: "in use",
          color: "var(--violet)",
          values: points.map((p) =>
            ratio(
              p.mem_used_bytes != null && p.mem_cached_bytes != null
                ? p.mem_used_bytes - p.mem_cached_bytes
                : p.mem_used_bytes,
              p.mem_total_bytes,
            ),
          ),
          band: points.map((p) =>
            ratio(p.mem_in_use_max_bytes ?? p.mem_used_max_bytes, p.mem_total_bytes),
          ),
        },
        {
          label: "cache",
          color: "var(--violet)",
          stacked: true,
          values: points.map((p) => ratio(p.mem_cached_bytes, p.mem_total_bytes)),
        },
      ],
      fmt: pct,
    },
    {
      label: "Disk",
      lines: [
        {
          color: "var(--amber)",
          values: points.map((p) => ratio(p.disk_used_bytes, p.disk_total_bytes)),
          band: points.map((p) => ratio(p.disk_used_max_bytes, p.disk_total_bytes)),
        },
      ],
      fmt: pct,
    },
    {
      label: "GPU",
      lines: [
        {
          color: "var(--location)",
          values: points.map((p) => p.gpu_busy_percent),
          band: points.map((p) => p.gpu_busy_max),
        },
      ],
      fmt: pct,
    },
    {
      // APU/SoC package power (not wall power).
      label: "APU power",
      lines: [
        {
          color: "var(--green)",
          values: points.map((p) => p.power_w),
          band: points.map((p) => p.power_w_max),
        },
      ],
      fmt: (v) => `${v.toFixed(1)} W`,
    },
    {
      // CPU and GPU in one panel: on one package they should move together, so a line
      // that sits flat while the other climbs is a sensor to doubt (2026-12-29).
      label: "Temperature",
      lines: [
        {
          label: "CPU",
          color: "var(--terracotta)",
          values: points.map((p) => p.cpu_temp_c ?? null),
          band: points.map((p) => p.cpu_temp_max_c ?? null),
        },
        {
          label: "GPU",
          color: "var(--location)",
          values: points.map((p) => p.gpu_temp_c ?? null),
          band: points.map((p) => p.gpu_temp_max_c ?? null),
        },
      ],
      fmt: (v) => `${Math.round(v)} °C`,
    },
    {
      label: "Fan",
      lines: [{ color: "var(--rose)", values: points.map((p) => p.fan_rpm_max) }],
      fmt: (v) => `${Math.round(v)} rpm`,
    },
    {
      // Down + up share one panel so the two directions are read together.
      label: "Network",
      lines: [
        { label: "down", color: "var(--periwinkle)", values: points.map((p) => p.net_rx_bps) },
        { label: "up", color: "var(--orchid)", values: points.map((p) => p.net_tx_bps) },
      ],
      fmt: rate,
    },
    {
      label: "Disk I/O",
      lines: [
        { label: "read", color: "var(--sage)", values: points.map((p) => p.disk_read_bps) },
        { label: "write", color: "var(--terracotta)", values: points.map((p) => p.disk_write_bps) },
      ],
      fmt: rate,
    },
  ];
}

/** A history bucket's width in the words the chart note uses: "15 s", "4 min", "2 h". */
export function bucketWidth(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds / 3600)} h`;
}
