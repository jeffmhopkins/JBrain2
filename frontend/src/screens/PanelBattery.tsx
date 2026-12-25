// A panel's battery in Device settings → Desk panels (owner, 2026-12-25: *"when a panel checks
// in, can we have it report its battery life now"*, and *"plot that over time, kind of like our
// box vitals"*). The level as of the last report, and its history in Ops' own sparkline and
// range picker, so it reads like the box's history card. A stretch the panel was not reporting
// is a gap in the line, never a line drawn across it.

import { type ReactNode, useEffect, useState } from "react";
import { type PanelBatteryHistory, type PanelStatusOut, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { TimeSeriesPlot } from "../components/TimeSeriesPlot";
import { agoLabel, panelHealth } from "../panelStatus";

/** Each range's bucket count. A panel reports every fifteen minutes, so the finest bucket is
 *  half an hour: a narrower one would show a gap whenever a report drifted a little late. */
export const BATTERY_RANGES = [
  { key: "24h", seconds: 86_400, buckets: 48 },
  { key: "7d", seconds: 7 * 86_400, buckets: 84 },
  { key: "30d", seconds: 30 * 86_400, buckets: 120 },
] as const;

type RangeKey = (typeof BATTERY_RANGES)[number]["key"];

/** The level in words, or null when the panel has never sent one. A quiet panel's level is the
 *  last it sent, and says so, so an old number never reads as now. */
export function batteryLabel(panel: PanelStatusOut): string | null {
  const pct = panel.battery_pct;
  if (pct == null) return null;
  if (panelHealth(panel.age_s) === "silent") {
    return `Battery ${pct}% when last heard, ${agoLabel(panel.age_s)}`;
  }
  return panel.battery_charging ? `Battery ${pct}%, charging` : `Battery ${pct}%`;
}

export function PanelBattery({ panel }: { panel: PanelStatusOut }): ReactNode {
  const [range, setRange] = useState<RangeKey>("24h");
  const [history, setHistory] = useState<PanelBatteryHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Once any range has shown a level the block stays, so a range with none (or a level the
  // panel stopped sending) never takes the range picker away with it.
  const [seen, setSeen] = useState(false);
  const label = batteryLabel(panel);

  useEffect(() => {
    let cancelled = false;
    const r = BATTERY_RANGES.find((x) => x.key === range) ?? BATTERY_RANGES[0];
    api
      .panelBattery(panel.device_id, r.seconds, r.buckets)
      .then((h) => {
        if (!cancelled) {
          setHistory(h);
          setError(null);
          if (h.pct.some((v) => v != null)) setSeen(true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setHistory(null);
          setError("Could not read the battery history.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [panel.device_id, range]);

  const any = history?.pct.some((v) => v != null) ?? false;
  // A panel that has never sent a level and has none on record has nothing to show: a panel
  // on a charger with no cell, or firmware that predates the reading.
  if (label === null && !any && !seen) return null;
  return (
    <div className="panel-battery">
      <p className="settings-meta">{label ?? "Battery not reported lately"}</p>
      <PickOne
        label="Battery range"
        className="ops-range"
        options={BATTERY_RANGES.map((r) => ({ key: r.key, label: r.key }))}
        value={range}
        onPick={setRange}
      />
      {error && <p className="settings-meta settings-error">{error}</p>}
      {history &&
        (any ? (
          <TimeSeriesPlot
            series={[
              {
                label: "Battery",
                lines: [{ color: "var(--ok)", values: history.pct, fill: true }],
                fmt: (v) => `${Math.round(v)}%`,
                scale: { min: 0, max: 100 },
              },
            ]}
          />
        ) : (
          <p className="settings-meta">No levels in this range.</p>
        ))}
    </div>
  );
}
