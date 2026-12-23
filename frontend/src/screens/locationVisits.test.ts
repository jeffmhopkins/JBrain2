import { describe, expect, it } from "vitest";
import type { LocationFix, PlaceGeofence } from "../api/client";
import {
  colorSlots,
  computeVisits,
  dayWindow,
  distanceM,
  fromApi,
  isDrive,
  placeAt,
  positionAt,
  summarize,
  visitAt,
} from "./locationVisits";

const T0 = new Date(2026, 11, 22, 0, 0).getTime();
const MIN = 60_000;

function fix(min: number, lat: number, lon: number, over: Partial<LocationFix> = {}): LocationFix {
  return {
    captured_at: new Date(T0 + min * MIN).toISOString(),
    latitude: lat,
    longitude: lon,
    accuracy_m: 10,
    battery_pct: 80,
    velocity_mps: null,
    course_deg: null,
    acceleration_mps2: null,
    altitude_m: null,
    ...over,
  };
}

const HOME = { lat: 40.0, lon: -74.0 };
const OFFICE = { lat: 40.02, lon: -74.0 };

const places: PlaceGeofence[] = [
  { place_entity_id: "h", name: "Home", enabled: true, center: HOME, radius_m: 100, polygon: null },
  {
    place_entity_id: "o",
    name: "Office",
    enabled: true,
    center: null,
    radius_m: null,
    polygon: [
      { lat: 40.019, lon: -74.001 },
      { lat: 40.021, lon: -74.001 },
      { lat: 40.021, lon: -73.999 },
      { lat: 40.019, lon: -73.999 },
    ],
  },
];

/** Home until 7:50, a drive north, the office until noon. */
function day(): LocationFix[] {
  const out: LocationFix[] = [];
  for (let m = 0; m <= 470; m += 10) out.push(fix(m, HOME.lat + (m % 20 ? 0.0001 : 0), HOME.lon));
  for (let k = 1; k <= 4; k++)
    out.push(fix(470 + k * 4, HOME.lat + 0.004 * k, HOME.lon, { velocity_mps: 15 }));
  for (let m = 490; m <= 720; m += 10) out.push(fix(m, OFFICE.lat, OFFICE.lon));
  return out;
}

describe("computeVisits", () => {
  it("splits a day into stays named by saved place and the trip between them", () => {
    const v = computeVisits(day(), places);
    expect(v.map((x) => x.kind)).toEqual(["stay", "trip", "stay"]);
    const [home, trip, office] = v;
    expect(home?.kind === "stay" && home.name).toBe("Home");
    expect(office?.kind === "stay" && office.name).toBe("Office");
    if (trip?.kind !== "trip") throw new Error("no trip");
    expect(trip.distanceM).toBeGreaterThan(2000);
    expect(trip.maxSpeedMps).toBe(15);
    expect(isDrive(trip)).toBe(true);
  });

  it("leaves a stop outside every saved place unnamed", () => {
    const v = computeVisits([fix(0, 41, -75), fix(10, 41, -75)], places);
    expect(v).toHaveLength(1);
    expect(v[0]?.kind === "stay" && v[0].name).toBeNull();
  });

  it("does not call a few minutes in one spot a stay", () => {
    const v = computeVisits([fix(0, 41, -75), fix(3, 41, -75), fix(6, 41.01, -75)], places);
    expect(v.every((x) => x.kind === "trip")).toBe(true);
  });

  it("drops fixes past the accuracy gate", () => {
    const v = computeVisits(
      [fix(0, 41, -75), fix(5, 42, -75, { accuracy_m: 900 }), fix(10, 41, -75)],
      places,
    );
    expect(v).toHaveLength(1);
    expect(v[0]?.kind).toBe("stay");
  });

  it("folds two stays that jitter split back into one", () => {
    const fixes = [
      fix(0, 41, -75),
      fix(10, 41, -75),
      fix(11, 41.0008, -75),
      fix(20, 41.0002, -75),
      fix(30, 41.0002, -75),
    ];
    const v = computeVisits(fixes, places);
    expect(v.filter((x) => x.kind === "stay")).toHaveLength(1);
  });

  it("keeps an out-and-back trip with no stop of its own", () => {
    const fixes = [fix(0, 41, -75), fix(30, 41, -75), fix(60, 41, -75)];
    // A steady drive out and straight back, never parked.
    for (let m = 62; m < 180; m += 2) {
      const out = 1 - Math.abs(m - 120) / 60;
      fixes.push(fix(m, 41 + 0.1 * out, -75, { velocity_mps: 20 }));
    }
    fixes.push(fix(180, 41, -75), fix(240, 41, -75));
    const v = computeVisits(fixes, places);
    expect(v.map((x) => x.kind)).toEqual(["stay", "trip", "stay"]);
  });

  it("returns nothing for no fixes", () => {
    expect(computeVisits([], places)).toEqual([]);
  });
});

describe("placeAt", () => {
  it("ignores a disabled place", () => {
    const off = places.map((p) => ({ ...p, enabled: false }));
    expect(placeAt(HOME.lat, HOME.lon, off)).toBeNull();
  });
});

describe("positionAt", () => {
  it("interpolates between the fixes around a time and clamps at the ends", () => {
    const f = [fix(0, 40, -74), fix(10, 40.01, -74)];
    expect(positionAt(f, T0 + 5 * MIN)?.lat).toBeCloseTo(40.005, 6);
    expect(positionAt(f, T0 - MIN)?.lat).toBe(40);
    expect(positionAt(f, T0 + 60 * MIN)?.lat).toBe(40.01);
    expect(positionAt([], T0)).toBeNull();
  });
});

describe("summarize", () => {
  it("counts nights home, time per place and miles driven", () => {
    const v = computeVisits(day(), places);
    const s = summarize(v, T0, T0 + 12 * 60 * MIN);
    expect(s.nights).toBe(1);
    expect(s.nightsHome).toBe(1);
    expect(s.places.map((p) => p.name)).toEqual(["Home", "Office"]);
    expect(s.places[0]?.hours).toBeCloseTo(470 / 60, 1);
    expect(s.drivenM).toBeGreaterThan(2000);
    expect(s.trips).toBe(1);
  });

  it("clips a stay to the window", () => {
    const v = computeVisits(day(), places);
    const s = summarize(v, T0 + 60 * MIN, T0 + 120 * MIN);
    expect(s.places[0]?.hours).toBeCloseTo(1, 5);
  });
});

describe("fromApi", () => {
  it("names a stay by its saved place, else the town near it", () => {
    const v = fromApi([
      {
        kind: "stay",
        started_at: "2026-12-22T10:00:00Z",
        ended_at: "2026-12-22T11:00:00Z",
        place_name: null,
        near: "W Pine St",
        lat: 1,
        lon: 2,
        radius_m: 75,
      },
      {
        kind: "trip",
        started_at: "2026-12-22T11:00:00Z",
        ended_at: "2026-12-22T11:20:00Z",
        distance_m: 4000,
        max_speed_mps: 20,
      },
    ]);
    expect(v[0]?.kind === "stay" && v[0].name).toBe("W Pine St");
    expect(v[1]?.kind === "trip" && v[1].distanceM).toBe(4000);
    expect(visitAt(v, new Date("2026-12-22T11:10:00Z").getTime())?.kind).toBe("trip");
    expect(colorSlots(v).get("W Pine St")).toBe(0);
  });
});

describe("a gap trip", () => {
  it("counts as a trip but never as miles driven", () => {
    const v = fromApi([
      {
        kind: "trip",
        started_at: "2026-12-22T11:00:00Z",
        ended_at: "2026-12-22T12:00:00Z",
        distance_m: 40_000,
        max_speed_mps: null,
        gap: true,
      },
    ]);
    const t = v[0];
    expect(t?.kind === "trip" && t.gap).toBe(true);
    expect(t?.kind === "trip" && isDrive(t)).toBe(false);
    const s = summarize(v, Date.parse("2026-12-22T00:00:00Z"), Date.parse("2026-12-23T00:00:00Z"));
    expect(s.trips).toBe(1);
    expect(s.drivenM).toBe(0);
  });
});

describe("dayWindow and distanceM", () => {
  it("runs a day from local midnight, clipped at now", () => {
    const now = T0 + 5 * 60 * MIN;
    expect(dayWindow(new Date(T0 + 3 * 60 * MIN), now)).toEqual({ since: T0, until: now });
    expect(dayWindow(new Date(T0 - 60 * MIN), now).until).toBe(T0);
  });

  it("measures about 111 m per thousandth of a degree of latitude", () => {
    expect(distanceM(40, -74, 40.001, -74)).toBeCloseTo(111.2, 0);
  });
});
