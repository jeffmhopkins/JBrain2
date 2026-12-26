// Heat-trail geometry, kept free of Leaflet so it unit-tests as plain math.
//
// Leaflet.heat only draws circular blobs, so a moving drive would otherwise read as a
// string of disconnected dots. To let movement shape the heat we fill the gap BETWEEN
// consecutive fixes — when they're far enough apart to be travel (not parked jitter) and
// close enough to be one continuous leg (not an offline gap) — with interpolated points
// along the real path. The elongation falls out of the route itself: a fast leg is a long
// ribbon, a stop (clustered fixes) stays a round dwell blob. No headings, so there are no
// satellite "spokes" fanning out of a parked cluster.

export interface LatLon {
  lat: number;
  lon: number;
}

const EARTH_M_PER_DEG = 111_320;
// Shorter than this between fixes is parked GPS jitter — leave it as a dwell blob.
const MIN_TRAVEL_M = 10;
// Longer than this is a gap (parked/offline between samples) — don't bridge it with a line.
const MAX_TRAVEL_M = 400;
// Slower than this between two fixes is the phone sitting still while GPS wanders.
const MIN_TRAVEL_MPS = 0.5;

function metersBetween(a: LatLon, b: LatLon): number {
  const north = (b.lat - a.lat) * EARTH_M_PER_DEG;
  const east =
    (b.lon - a.lon) * EARTH_M_PER_DEG * Math.cos((((a.lat + b.lat) / 2) * Math.PI) / 180);
  return Math.hypot(north, east);
}

/** The heat layer's `[lat, lon, weight]` points: every fix, plus points interpolated along
 * each traveled segment so the path reads as a continuous ribbon. `spacingM` is how far
 * apart to drop the in-between points (≈ a fraction of the spot radius at the current zoom)
 * so the ribbon stays smooth without exploding the point count. */
export function heatTrailPoints(
  pts: LatLon[],
  weight: number | readonly number[],
  spacingM: number,
): [number, number, number][] {
  const out: [number, number, number][] = [];
  const step = Math.max(spacingM, 6);
  for (let i = 0; i < pts.length; i++) {
    const here = pts[i];
    if (!here) continue;
    const w = typeof weight === "number" ? weight : (weight[i] ?? 0);
    const next = pts[i + 1];
    const d = next ? metersBetween(here, next) : 0;
    // Parked jitter, or a gap to skip: the fix stays one blob.
    // With per-fix minutes, a hop slower than a walk is parked jitter, not travel: a parked
    // fix keeps all its minutes on its own spot instead of smearing them along a fake leg.
    const moving = typeof weight === "number" || d / Math.max(w * 60, 1) >= MIN_TRAVEL_MPS;
    const segments =
      next && moving && d >= MIN_TRAVEL_M && d <= MAX_TRAVEL_M ? Math.floor(d / step) : 0;
    // A per-fix weight is the time the fix stands for, so a ribbon shares it out rather than
    // multiplying it: a drive stays as faint as the seconds it took.
    const share = typeof weight === "number" || segments < 2 ? w : w / segments;
    out.push([here.lat, here.lon, share]);
    if (!next) continue;
    for (let k = 1; k < segments; k++) {
      const t = k / segments;
      out.push([here.lat + (next.lat - here.lat) * t, here.lon + (next.lon - here.lon) * t, share]);
    }
  }
  return out;
}

// Minutes in one spot that read as full red when the owner hasn't tuned it.
export const DEFAULT_HOT_MINUTES = 60;

// The longest a fix speaks for: the phone reports about every 15 minutes while it sits
// still (a provider can run late), so a longer silence is the phone off or offline, not
// more time in one place. Matches the screen's no-signal line.
const HEARTBEAT_MS = 20 * 60_000;

/** The minutes each fix stands for: the time until the next one, capped at a heartbeat
 *  (owner, 2026-12-25: an hour at home must outweigh a drive past, not lose to the drive's
 *  many quick fixes). The last fix counts one minute. */
export function minutesHeld(times: readonly number[]): number[] {
  return times.map((t, i) => {
    const next = times[i + 1];
    const held = next === undefined ? 60_000 : Math.min(Math.max(next - t, 0), HEARTBEAT_MS);
    return held / 60_000;
  });
}
