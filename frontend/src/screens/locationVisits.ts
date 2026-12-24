// Stops and trips for the location replay screen, side-effect free so tests drive it
// directly. The box works these out itself (GET /api/locations/visits); until a box has
// that endpoint the screen works them out here from the same fixes, with the same rule:
// a stay is 5+ minutes within ~75 m, named by saved place first.

import type { LocationFix, LocationVisit, PlaceGeofence } from "../api/client";
import { withinAccuracy } from "./locationFilter";

export interface Stay {
  kind: "stay";
  start: number;
  end: number;
  /** The saved place, else the nearby town (or street, from the geocoder), else null until one is known. */
  name: string | null;
  lat: number;
  lon: number;
  radiusM: number;
}

export interface Trip {
  kind: "trip";
  start: number;
  end: number;
  distanceM: number;
  maxSpeedMps: number | null;
  /** The box had no fixes between the two stops: the route and its mode are unknown. */
  gap?: boolean;
}

export type Visit = Stay | Trip;

export const STAY_RADIUS_M = 75;
export const MIN_STAY_MS = 5 * 60_000;
// Two stays this close with only a short hop between them are one stay that GPS
// jitter split, not a trip.
const MERGE_M = 100;

const EARTH_M = 6_371_000;

export function distanceM(aLat: number, aLon: number, bLat: number, bLon: number): number {
  const r = Math.PI / 180;
  const dLat = (bLat - aLat) * r;
  const dLon = (bLon - aLon) * r;
  const h =
    Math.sin(dLat / 2) ** 2 + Math.cos(aLat * r) * Math.cos(bLat * r) * Math.sin(dLon / 2) ** 2;
  return 2 * EARTH_M * Math.asin(Math.min(1, Math.sqrt(h)));
}

function insidePolygon(lat: number, lon: number, ring: { lat: number; lon: number }[]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const a = ring[i];
    const b = ring[j];
    if (!a || !b) continue;
    if (
      a.lat > lat !== b.lat > lat &&
      lon < ((b.lon - a.lon) * (lat - a.lat)) / (b.lat - a.lat) + a.lon
    ) {
      inside = !inside;
    }
  }
  return inside;
}

/** The enabled saved place a point falls inside, if any. */
export function placeAt(lat: number, lon: number, places: PlaceGeofence[]): string | null {
  return placeContaining(lat, lon, places)?.name ?? null;
}

/** The first enabled saved place a point falls inside. */
export function placeContaining(
  lat: number,
  lon: number,
  places: PlaceGeofence[],
): PlaceGeofence | null {
  for (const p of places) {
    if (!p.enabled) continue;
    if (p.center && p.radius_m !== null) {
      if (distanceM(lat, lon, p.center.lat, p.center.lon) <= p.radius_m) return p;
    } else if (p.polygon && p.polygon.length > 2 && insidePolygon(lat, lon, p.polygon)) {
      return p;
    }
  }
  return null;
}

const ms = (iso: string) => new Date(iso).getTime();

/** The box's visits, in the screen's shape. */
export function fromApi(rows: LocationVisit[]): Visit[] {
  return rows.map((v) =>
    v.kind === "stay"
      ? {
          kind: "stay",
          start: ms(v.started_at),
          end: ms(v.ended_at),
          name: v.place_name ?? v.near,
          lat: v.lat,
          lon: v.lon,
          radiusM: v.radius_m,
        }
      : {
          kind: "trip",
          start: ms(v.started_at),
          end: ms(v.ended_at),
          distanceM: v.distance_m,
          maxSpeedMps: v.max_speed_mps,
          ...(v.gap ? { gap: true } : {}),
        },
  );
}

/** Stops and trips worked out from fixes (oldest first or not; they are sorted here). */
export function computeVisits(fixes: LocationFix[], places: PlaceGeofence[]): Visit[] {
  const pts = withinAccuracy(fixes)
    .map((f) => ({ t: ms(f.captured_at), lat: f.latitude, lon: f.longitude, v: f.velocity_mps }))
    .filter((p) => Number.isFinite(p.t))
    .sort((a, b) => a.t - b.t);

  // Mark each run of fixes that stays inside the radius long enough as a stay.
  const stays: { i: number; j: number; lat: number; lon: number }[] = [];
  let i = 0;
  while (i < pts.length) {
    const first = pts[i];
    if (!first) break;
    let lat = first.lat;
    let lon = first.lon;
    let j = i;
    while (j + 1 < pts.length) {
      const next = pts[j + 1];
      if (!next || distanceM(lat, lon, next.lat, next.lon) > STAY_RADIUS_M) break;
      j += 1;
      const n = j - i + 1;
      lat += (next.lat - lat) / n;
      lon += (next.lon - lon) / n;
    }
    const last = pts[j];
    if (last && last.t - first.t >= MIN_STAY_MS) {
      stays.push({ i, j, lat, lon });
      i = j + 1;
    } else {
      i += 1;
    }
  }

  // Fold stays that jitter split back together.
  const merged: typeof stays = [];
  for (const s of stays) {
    const prev = merged[merged.length - 1];
    // Only when every fix between them stayed close too: an out-and-back trip with no
    // stop of its own lands two stays at the same spot, and is still a trip.
    const between = prev ? pts.slice(prev.j + 1, s.i) : [];
    const stayedNear =
      prev !== undefined &&
      distanceM(prev.lat, prev.lon, s.lat, s.lon) <= MERGE_M &&
      between.every((p) => distanceM(prev.lat, prev.lon, p.lat, p.lon) <= MERGE_M);
    if (prev && stayedNear) {
      const a = prev.j - prev.i + 1;
      const b = s.j - s.i + 1;
      prev.lat = (prev.lat * a + s.lat * b) / (a + b);
      prev.lon = (prev.lon * a + s.lon * b) / (a + b);
      prev.j = s.j;
    } else {
      merged.push({ ...s });
    }
  }

  const out: Visit[] = [];
  const trip = (from: number, to: number) => {
    // A trip runs from the last fix of one stay to the first fix of the next.
    if (to <= from) return;
    let dist = 0;
    let top: number | null = null;
    for (let k = from; k <= to; k++) {
      const p = pts[k];
      const q = pts[k - 1];
      if (p && q && k > from) dist += distanceM(q.lat, q.lon, p.lat, p.lon);
      if (p && p.v !== null && k > from && k < to) top = Math.max(top ?? 0, p.v);
    }
    const a = pts[from];
    const b = pts[to];
    if (a && b && b.t > a.t)
      out.push({ kind: "trip", start: a.t, end: b.t, distanceM: dist, maxSpeedMps: top });
  };

  let cursor = 0;
  for (const s of merged) {
    if (s.i > cursor) trip(cursor, s.i);
    const a = pts[s.i];
    const b = pts[s.j];
    if (!a || !b) continue;
    out.push({
      kind: "stay",
      start: a.t,
      end: b.t,
      name: placeAt(s.lat, s.lon, places),
      lat: s.lat,
      lon: s.lon,
      radiusM: STAY_RADIUS_M,
    });
    cursor = s.j;
  }
  if (pts.length > 0 && cursor < pts.length - 1) trip(cursor, pts.length - 1);
  return out;
}

// Faster than a brisk walk on average, or a top speed no one walks at: a drive.
export function isDrive(t: Trip): boolean {
  if (t.gap) return false;
  const avg = t.end > t.start ? t.distanceM / ((t.end - t.start) / 1000) : 0;
  return avg > 3 || (t.maxSpeedMps ?? 0) > 7;
}

/** Where the phone was at time t, interpolated between the two fixes around it. */
export function positionAt(fixes: LocationFix[], t: number): { lat: number; lon: number } | null {
  const pts = withinAccuracy(fixes);
  if (pts.length === 0) return null;
  let lo = 0;
  let hi = pts.length - 1;
  const first = pts[0];
  const last = pts[hi];
  if (!first || !last) return null;
  if (t <= ms(first.captured_at)) return { lat: first.latitude, lon: first.longitude };
  if (t >= ms(last.captured_at)) return { lat: last.latitude, lon: last.longitude };
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    const m = pts[mid];
    if (m && ms(m.captured_at) <= t) lo = mid;
    else hi = mid;
  }
  const a = pts[lo];
  const b = pts[hi];
  if (!a || !b) return null;
  const ta = ms(a.captured_at);
  const tb = ms(b.captured_at);
  const k = tb > ta ? (t - ta) / (tb - ta) : 0;
  return {
    lat: a.latitude + (b.latitude - a.latitude) * k,
    lon: a.longitude + (b.longitude - a.longitude) * k,
  };
}

/** The visit covering time t, if any (a gap with no fixes has none). */
export function visitAt(visits: Visit[], t: number): Visit | null {
  return visits.find((v) => t >= v.start && t <= v.end) ?? null;
}

export function stayName(s: Stay): string {
  return s.name ?? "Unnamed stop";
}

export interface PlaceTotal {
  name: string;
  hours: number;
  visits: number;
}

export interface SpanSummary {
  nightsHome: number;
  nights: number;
  places: PlaceTotal[];
  drivenM: number;
  trips: number;
}

const HOUR = 3_600_000;

/** A week or a month at a glance: nights home (a night counts where the 3 AM hour has a
 * stay), time per place, and miles driven. */
export function summarize(visits: Visit[], since: number, until: number): SpanSummary {
  const totals = new Map<string, PlaceTotal>();
  let drivenM = 0;
  let trips = 0;
  for (const v of visits) {
    if (v.kind === "trip") {
      trips += 1;
      if (isDrive(v)) drivenM += v.distanceM;
      continue;
    }
    const span = Math.min(v.end, until) - Math.max(v.start, since);
    if (span <= 0) continue;
    const name = stayName(v);
    const t = totals.get(name) ?? { name, hours: 0, visits: 0 };
    t.hours += span / HOUR;
    t.visits += 1;
    totals.set(name, t);
  }

  let nights = 0;
  let nightsHome = 0;
  const night = new Date(since);
  night.setHours(3, 0, 0, 0);
  if (night.getTime() < since) night.setDate(night.getDate() + 1);
  for (; night.getTime() <= until; night.setDate(night.getDate() + 1)) {
    const at = visitAt(visits, night.getTime());
    if (!at || at.kind !== "stay") continue;
    nights += 1;
    if (at.name?.trim().toLowerCase() === "home") nightsHome += 1;
  }

  const places = [...totals.values()].sort((a, b) => b.hours - a.hours);
  return { nightsHome, nights, places, drivenM, trips };
}

/** A stable color slot per place name, in order of first appearance. */
export function colorSlots(visits: Visit[]): Map<string, number> {
  const slots = new Map<string, number>();
  for (const v of visits) {
    if (v.kind !== "stay") continue;
    const n = stayName(v);
    if (!slots.has(n)) slots.set(n, slots.size % 5);
  }
  return slots;
}

/** The [start, end) of a local calendar day, clipped at now. */
export function dayWindow(day: Date, now: number): { since: number; until: number } {
  const start = new Date(day);
  start.setHours(0, 0, 0, 0);
  const end = new Date(start);
  end.setDate(end.getDate() + 1);
  return { since: start.getTime(), until: Math.min(end.getTime(), now) };
}
