import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  DeviceAppReport,
  DeviceSummary,
  LocationFix,
  LocationSharing,
  PlaceGeofence,
  TileTracker,
} from "../api/client";
import { placeNoteBody } from "./LocationPlaces";
import {
  type LocationDeps,
  LocationScreen,
  TILE_POLL_MS,
  TRACK_RECHECK_MS,
  duration,
  effectiveState,
  miles,
  pauseUntil,
  pickDevice,
  readHeatTuning,
  readShow,
  relativeTime,
} from "./LocationScreen";
import { MAP_CREDIT } from "./tileScheme";

// Leaflet needs a real layout engine; stub the map glue so the screen's behavior is what's
// under test. The `update` spy shows the state handed to the map.
const { mapUpdate, mapSelect, mapTune, pinMap, tileTap } = vi.hoisted(() => ({
  mapUpdate: vi.fn(),
  // The map's Tile tap handler, as the screen handed it over.
  tileTap: { current: (_: string) => {} },
  mapSelect: vi.fn(),
  mapTune: vi.fn(),
  // The place editor's pin map: the test drags the pin by calling its onMove.
  pinMap: {
    start: null as { lat: number; lon: number } | null,
    onMove: (_: { lat: number; lon: number }) => {},
    moveTo: vi.fn(),
  },
}));
vi.mock("./leafletMap", () => ({
  createPinMap: (
    _el: HTMLElement,
    start: { lat: number; lon: number } | null,
    _r: number,
    onMove: (at: { lat: number; lon: number }) => void,
  ) => {
    pinMap.start = start;
    pinMap.onMove = onMove;
    return { moveTo: pinMap.moveTo, setRadius: vi.fn(), destroy: vi.fn() };
  },
  createLocationMap: (
    _el: HTMLElement,
    _onSelect: unknown,
    _onPoint: unknown,
    _scheme: unknown,
    onTile?: (id: string) => void,
  ) => {
    if (onTile) tileTap.current = onTile;
    return {
      update: mapUpdate,
      select: mapSelect,
      tuneHeat: mapTune,
      centerOn: vi.fn(),
      setScheme: vi.fn(),
      destroy: vi.fn(),
    };
  },
  readTileScheme: () => "dark",
  writeTileScheme: vi.fn(),
}));

beforeEach(() => {
  mapUpdate.mockClear();
  mapSelect.mockClear();
  mapTune.mockClear();
  pinMap.moveTo.mockClear();
});

const DAY_MS = 24 * 60 * 60_000;

/** Tap the time bar at time t, with the bar laid out 1000px wide over [from, to]. */
function tapBar(t: number, from: number, to: number): void {
  const bar = screen.getByTestId("time-bar");
  bar.getBoundingClientRect = () => ({ left: 0, width: 1000 }) as DOMRect;
  const x = ((t - from) / (to - from)) * 1000;
  fireEvent.pointerDown(bar, { pointerId: 1, clientX: x });
  fireEvent.pointerUp(bar, { pointerId: 1, clientX: x });
}

const T0 = new Date(2026, 11, 22, 0, 0).getTime();
const NOW = new Date(2026, 11, 22, 13, 0).getTime();
const MIN = 60_000;

function device(over: Partial<DeviceSummary> = {}): DeviceSummary {
  return {
    id: "d1",
    label: "Pixel 10 Pro",
    created_at: "2026-06-01T00:00:00+00:00",
    revoked: false,
    last_seen: new Date(NOW - 2 * MIN).toISOString(),
    age_seconds: 120,
    silent: false,
    battery_pct: 81,
    connection: "wifi",
    velocity_mps: null,
    fix_count: 8386,
    source: "app",
    app: {
      background_ok: true,
      precise_ok: true,
      battery_saver: false,
      tracking: "on",
      queued: 0,
      app_version: 12,
      reported_at: "",
    },
    ...over,
  };
}

function fix(min: number, lat: number, lon: number, v: number | null = null): LocationFix {
  return {
    captured_at: new Date(T0 + min * MIN).toISOString(),
    latitude: lat,
    longitude: lon,
    accuracy_m: 10,
    battery_pct: 80,
    velocity_mps: v,
    course_deg: null,
    acceleration_mps2: null,
    altitude_m: null,
  };
}

const places: PlaceGeofence[] = [
  {
    place_entity_id: "h",
    name: "Home",
    enabled: true,
    center: { lat: 40, lon: -74 },
    radius_m: 100,
    polygon: null,
  },
  {
    place_entity_id: "o",
    name: "Office",
    enabled: true,
    center: { lat: 40.02, lon: -74 },
    radius_m: 100,
    polygon: null,
  },
];

/** Home until 7:50, a drive, the office until 12:40. */
function dayFixes(): LocationFix[] {
  const out: LocationFix[] = [];
  for (let m = 0; m <= 470; m += 10) out.push(fix(m, 40, -74));
  for (let k = 1; k <= 4; k++) out.push(fix(470 + k * 4, 40 + 0.004 * k, -74, 15));
  for (let m = 490; m <= 760; m += 10) out.push(fix(m, 40.02, -74));
  return out;
}

const sharingOn: LocationSharing = { state: "on", until: null, changed_at: "2026-12-22T00:00:00Z" };

function deps(over: Partial<LocationDeps> = {}): LocationDeps {
  return {
    listDevices: vi.fn(async () => [device()]),
    listPlaces: vi.fn(async () => places),
    listFixes: vi.fn(async () => dayFixes()),
    listVisits: vi.fn(async () => null),
    getSharing: vi.fn(async () => sharingOn),
    listTiles: vi.fn(async () => []),
    setSharing: vi.fn(async (state, until) => ({ state, until, changed_at: "" })),
    filePlaceNote: vi.fn(async () => {}),
    reverseGeocode: vi.fn(async () => "12 Market St"),
    addressGuess: vi.fn(async () => null),
    appTracker: () => null,
    deviceLocation: vi.fn(async () => null),
    now: () => NOW,
    ...over,
  };
}

function lastDot() {
  return mapSelect.mock.calls[mapSelect.mock.calls.length - 1]?.[0];
}

function lastMap() {
  return mapUpdate.mock.calls[mapUpdate.mock.calls.length - 1]?.[0];
}

describe("LocationScreen, day", () => {
  it("works out today's stops and trips from the fixes when the box has no visits", async () => {
    const d = deps();
    render(<LocationScreen deps={d} />);
    expect(await screen.findByText("Home")).toBeInTheDocument();
    expect(screen.getByText("Office")).toBeInTheDocument();
    expect(screen.getByText(/^Drive · /)).toBeInTheDocument();
    expect(screen.getByText(/Since midnight/)).toBeInTheDocument();
    // The day's fixes for this phone, from local midnight to now.
    expect(d.listFixes).toHaveBeenCalledWith(
      "d1",
      new Date(T0).toISOString(),
      new Date(NOW).toISOString(),
    );
    expect(lastMap()).toMatchObject({ mode: "trail" });
  });

  it("uses the box's visits when it has them, naming an unplaced stop by the town near it", async () => {
    const d = deps({
      listVisits: vi.fn(async () => [
        {
          kind: "stay" as const,
          started_at: new Date(T0 + 600 * MIN).toISOString(),
          ended_at: new Date(T0 + 640 * MIN).toISOString(),
          place_name: null,
          near: "W Pine St",
          lat: 40.01,
          lon: -74,
          radius_m: 75,
        },
      ]),
    });
    render(<LocationScreen deps={d} />);
    expect(await screen.findByText("W Pine St")).toBeInTheDocument();
    expect(screen.queryByText("Home")).toBeNull();
  });

  it("shows a trip with no fixes as no signal, not a drive", async () => {
    const d = deps({
      listVisits: vi.fn(async () => [
        {
          kind: "trip" as const,
          started_at: new Date(T0 + 600 * MIN).toISOString(),
          ended_at: new Date(T0 + 660 * MIN).toISOString(),
          distance_m: 40_000,
          max_speed_mps: null,
          gap: true,
        },
      ]),
    });
    render(<LocationScreen deps={d} />);
    expect(await screen.findByText("No signal · 1 h")).toBeInTheDocument();
    expect(screen.queryByText(/^Drive/)).toBeNull();
    const slider = screen.getByRole("slider", { name: "Time of day" });
    tapBar(T0 + 630 * MIN, T0, T0 + DAY_MS);
    expect(slider).toHaveAttribute("aria-valuetext", expect.stringMatching(/No signal$/));
  });

  it("names an unnamed stop from the box's geocoder", async () => {
    const d = deps({ listFixes: vi.fn(async () => [fix(600, 41, -75), fix(640, 41, -75)]) });
    render(<LocationScreen deps={d} />);
    expect(await screen.findByText("12 Market St")).toBeInTheDocument();
    expect(d.reverseGeocode).toHaveBeenCalledWith(41, -75);
  });

  it("reads out the time and place as the slider moves, and drops the dot there", async () => {
    render(<LocationScreen deps={deps()} />);
    const slider = await screen.findByRole("slider", { name: "Time of day" });
    tapBar(T0 + 480 * MIN, T0, T0 + DAY_MS);
    expect(screen.getByText(/· Driving$/)).toBeInTheDocument();
    expect(lastDot()).toMatchObject({ lat: expect.closeTo(40.01, 2) });
    expect(slider).toHaveAttribute("aria-valuetext", expect.stringMatching(/Driving$/));
    // The dot moves on its own layer; the trail is not redrawn per step.
    const redraws = mapUpdate.mock.calls.length;
    tapBar(T0 + 482 * MIN, T0, T0 + DAY_MS);
    expect(mapUpdate.mock.calls.length).toBe(redraws);
    tapBar(T0 + 120 * MIN, T0, T0 + DAY_MS);
    expect(screen.getByText(/· Home$/)).toBeInTheDocument();
  });

  it("frames a tapped stop on the map, and the whole day again on a second tap", async () => {
    render(<LocationScreen deps={deps()} />);
    const office = await screen.findByRole("button", { name: /Office/ });
    fireEvent.click(office);
    expect(lastMap().fitTo).toEqual([{ lat: expect.closeTo(40.02, 4), lon: -74 }]);
    expect(office).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(office);
    expect(lastMap().fitTo).toBeNull();
  });

  it("keeps a tapped stop framed while the slider moves through it", async () => {
    render(<LocationScreen deps={deps()} />);
    fireEvent.click(await screen.findByRole("button", { name: /Office/ }));
    const framed = lastMap().fitTo;
    tapBar(T0 + 600 * MIN, T0, T0 + DAY_MS);
    expect(lastMap().fitTo).toBe(framed);
  });

  it("names a stop even when the first lookup is cut off (StrictMode runs effects twice)", async () => {
    const d = deps({ listFixes: vi.fn(async () => [fix(600, 41, -75), fix(640, 41, -75)]) });
    render(
      <StrictMode>
        <LocationScreen deps={d} />
      </StrictMode>,
    );
    expect(await screen.findByText("12 Market St")).toBeInTheDocument();
    expect(d.reverseGeocode).toHaveBeenCalledTimes(1);
  });

  it("asks the geocoder once per stop, a few per day, and never for Week", async () => {
    // Ten unnamed stops, each 20 minutes long and 2 km apart.
    const many: LocationFix[] = [];
    for (let k = 0; k < 10; k++) {
      many.push(fix(60 + k * 60, 41 + k * 0.02, -75), fix(80 + k * 60, 41 + k * 0.02, -75));
    }
    const d = deps({ listFixes: vi.fn(async () => many) });
    render(<LocationScreen deps={d} />);
    await waitFor(() => expect(d.reverseGeocode).toHaveBeenCalledTimes(8));
    fireEvent.click(screen.getByRole("button", { name: "Week" }));
    await screen.findByText("Where the time went");
    fireEvent.click(screen.getByRole("button", { name: "Day" }));
    await screen.findByRole("slider", { name: "Time of day" });
    // Back on the day the last two are asked; the first eight are not asked again.
    await waitFor(() => expect(d.reverseGeocode).toHaveBeenCalledTimes(10));
  });

  it("does not geocode in Week", async () => {
    const d = deps({ listFixes: vi.fn(async () => [fix(600, 41, -75), fix(640, 41, -75)]) });
    render(<LocationScreen deps={d} />);
    await screen.findByRole("slider", { name: "Time of day" });
    (d.reverseGeocode as ReturnType<typeof vi.fn>).mockClear();
    fireEvent.click(screen.getByRole("button", { name: "Week" }));
    await screen.findByText("Where the time went");
    expect(d.reverseGeocode).not.toHaveBeenCalled();
  });

  it("never loads a day still to come from a typed date", async () => {
    const d = deps();
    render(<LocationScreen deps={d} />);
    const picker = await screen.findByLabelText("Pick a date");
    const input = picker.querySelector("input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "2027-01-05" } });
    await waitFor(() =>
      expect(d.listFixes).toHaveBeenLastCalledWith(
        "d1",
        new Date(T0).toISOString(),
        new Date(NOW).toISOString(),
      ),
    );
  });

  it("says when a window has more fixes than one view holds", async () => {
    const many = Array.from({ length: 20_000 }, (_, i) => fix(i / 100, 40, -74));
    render(<LocationScreen deps={deps({ listFixes: vi.fn(async () => many) })} />);
    expect(await screen.findByText(/Too many fixes for one view/)).toBeInTheDocument();
  });

  it("frames a tapped trip by its own fixes", async () => {
    render(<LocationScreen deps={deps()} />);
    fireEvent.click(await screen.findByRole("button", { name: /^Drive/ }));
    expect(lastMap().fitTo.length).toBeGreaterThan(2);
  });

  it("loads another day from the strip", async () => {
    const d = deps();
    render(<LocationScreen deps={d} />);
    await screen.findByText("Office");
    const days = screen.getByRole("group", { name: "Day" });
    const buttons = within(days).getAllByRole("button");
    fireEvent.click(buttons[5] as HTMLElement); // yesterday
    await waitFor(() =>
      expect(d.listFixes).toHaveBeenLastCalledWith(
        "d1",
        new Date(T0 - 1440 * MIN).toISOString(),
        new Date(T0).toISOString(),
      ),
    );
  });

  it("folds the stops away for a full map, and back, by tap, swipe or keyboard", async () => {
    const { container } = render(<LocationScreen deps={deps()} />);
    await screen.findByRole("button", { name: /Office/ });
    const below = container.querySelector(".lr-below") as HTMLElement;
    const grab = screen.getByRole("button", { name: "Stops" });
    const tap = (y0: number, y1: number, click = true) => {
      fireEvent.pointerDown(grab, { pointerId: 1, clientY: y0 });
      fireEvent.pointerUp(grab, { pointerId: 1, clientY: y1 });
      if (click) fireEvent.click(grab, { detail: 1 });
    };

    // A tap acts on pointer-up, and its click doesn't toggle it back.
    tap(100, 100);
    expect(container.querySelector(".lr")).toHaveClass("lr-folded");
    expect(below).not.toBeVisible();
    expect(grab).toHaveAttribute("aria-expanded", "false");
    // A drift short of a swipe, with no click after it, is still a tap.
    tap(100, 115, false);
    expect(below).toBeVisible();

    // A swipe goes the way the finger went, whatever the state.
    tap(100, 160);
    expect(below).not.toBeVisible();
    tap(100, 160, false);
    expect(below).not.toBeVisible();
    // The keyboard (or a screen reader) clicks with no pointer, even right after a swipe.
    fireEvent.click(grab, { detail: 0 });
    expect(below).toBeVisible();
    tap(160, 100);
    expect(below).toBeVisible();
    expect(grab).toHaveAttribute("aria-controls", "lr-below");
  });

  it("says so when the day has no fixes", async () => {
    render(<LocationScreen deps={deps({ listFixes: vi.fn(async () => []) })} />);
    expect(await screen.findByText("No fixes on this day.")).toBeInTheDocument();
  });

  it("points to Settings when no phone sends location", async () => {
    render(<LocationScreen deps={deps({ listDevices: vi.fn(async () => []) })} />);
    expect(await screen.findByText(/Pair the JBrain app in Settings/)).toBeInTheDocument();
  });

  it("says so when the range can't load", async () => {
    render(
      <LocationScreen
        deps={deps({ listFixes: vi.fn(async () => Promise.reject(new Error("x"))) })}
      />,
    );
    expect(await screen.findByText(/couldn't load this range/)).toBeInTheDocument();
  });

  it("says so when the screen can't load", async () => {
    render(
      <LocationScreen
        deps={deps({ listDevices: vi.fn(async () => Promise.reject(new Error("x"))) })}
      />,
    );
    expect(await screen.findByText(/couldn't load your location/)).toBeInTheDocument();
  });
});

describe("LocationScreen, week and month", () => {
  it("swaps to the heat map and where the time went", async () => {
    const d = deps();
    render(<LocationScreen deps={d} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Week" }));
    expect(await screen.findByText("Where the time went")).toBeInTheDocument();
    expect(screen.getByText("Nights home")).toBeInTheDocument();
    expect(lastMap()).toMatchObject({ mode: "heat" });
    expect(d.listFixes).toHaveBeenLastCalledWith(
      "d1",
      new Date(NOW - 7 * 1440 * MIN).toISOString(),
      new Date(NOW).toISOString(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Month" }));
    await waitFor(() =>
      expect(d.listFixes).toHaveBeenLastCalledWith(
        "d1",
        new Date(NOW - 30 * 1440 * MIN).toISOString(),
        new Date(NOW).toISOString(),
      ),
    );
  });

  it("says so when the span has no stops", async () => {
    render(<LocationScreen deps={deps({ listFixes: vi.fn(async () => []) })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Week" }));
    expect(await screen.findByText(/No stops in the last 7 days/)).toBeInTheDocument();
  });
});

describe("LocationScreen, sharing", () => {
  it("hides the chip on a box without the switch", async () => {
    render(<LocationScreen deps={deps({ getSharing: vi.fn(async () => null) })} />);
    await screen.findByText("Office");
    expect(screen.queryByRole("button", { name: /Location sharing/ })).toBeNull();
  });

  it("pauses for an hour, then for longer, from the chip", async () => {
    const d = deps();
    render(<LocationScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    const group = screen.getByRole("group", { name: "Location sharing" });
    fireEvent.click(within(group).getByRole("button", { name: "Paused" }));
    await waitFor(() =>
      expect(d.setSharing).toHaveBeenCalledWith("paused", new Date(NOW + 60 * MIN).toISOString()),
    );
    fireEvent.click(await screen.findByRole("button", { name: "For 3 hours" }));
    await waitFor(() =>
      expect(d.setSharing).toHaveBeenLastCalledWith(
        "paused",
        new Date(NOW + 180 * MIN).toISOString(),
      ),
    );
    expect(screen.getByText(/stops recording until/)).toBeInTheDocument();
  });

  it("turns sharing off and shows what the phone reports", async () => {
    const d = deps();
    render(<LocationScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    expect(screen.getByText("Location in the background")).toBeInTheDocument();
    expect(screen.getByText("JBrain app · last fix 2 min ago")).toBeInTheDocument();
    fireEvent.click(
      within(screen.getByRole("group", { name: "Location sharing" })).getByRole("button", {
        name: "Off",
      }),
    );
    await waitFor(() => expect(d.setSharing).toHaveBeenCalledWith("off", null));
    expect(await screen.findByText(/records nothing/)).toBeInTheDocument();
  });

  it("turns the chip back to Sharing when a pause runs out", async () => {
    let now = NOW;
    const paused: LocationSharing = {
      state: "paused",
      until: new Date(NOW + 20).toISOString(),
      changed_at: "",
    };
    render(
      <LocationScreen deps={deps({ getSharing: vi.fn(async () => paused), now: () => now })} />,
    );
    await screen.findByRole("button", { name: "Location sharing: Paused" });
    now = NOW + 1000;
    expect(
      await screen.findByRole("button", { name: "Location sharing: Sharing" }, { timeout: 3000 }),
    ).toBeInTheDocument();
  });

  it("says so when the switch can't change", async () => {
    const d = deps({ setSharing: vi.fn(async () => Promise.reject(new Error("x"))) });
    render(<LocationScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    fireEvent.click(
      within(screen.getByRole("group", { name: "Location sharing" })).getByRole("button", {
        name: "Off",
      }),
    );
    expect(await screen.findByText(/couldn't change it/)).toBeInTheDocument();
  });

  it("warns when the phone can't track in the background", async () => {
    const weak = device({
      silent: true,
      app: {
        background_ok: false,
        precise_ok: true,
        battery_saver: true,
        tracking: "on",
        queued: 3,
        app_version: 12,
        reported_at: "",
      },
    });
    render(<LocationScreen deps={deps({ listDevices: vi.fn(async () => [weak]) })} />);
    // The chip itself says so, not only the sheet: a green "Sharing" hid this for an hour.
    fireEvent.click(
      await screen.findByRole("button", { name: "Location sharing: Sharing, but only while open" }),
    );
    expect(screen.getByText("Not allowed")).toBeInTheDocument();
    expect(screen.getByText(/records only while the app is open/)).toBeInTheDocument();
    expect(screen.queryByText(/Your phone is recording/)).toBeNull();
    expect(screen.getByText(/Not heard from lately/)).toBeInTheDocument();
    expect(screen.getByText("3 fixes")).toBeInTheDocument();
    // Away from the phone there is nothing to tap, so it says where to go.
    expect(
      screen.getByText(/open the JBrain app and allow location all the time/),
    ).toBeInTheDocument();
  });

  it("in the app, the warning leads to the phone's location leave", async () => {
    const track = vi.fn();
    const weak = device({
      app: {
        background_ok: false,
        precise_ok: true,
        battery_saver: false,
        tracking: "on",
        queued: 0,
        app_version: 89,
        reported_at: "",
      },
    });
    render(
      <LocationScreen
        deps={deps({ listDevices: vi.fn(async () => [weak]), appTracker: () => track })}
      />,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Location sharing: Sharing, but only while open" }),
    );
    fireEvent.click(screen.getByRole("button", { name: /Allow location all the time/ }));
    expect(track).toHaveBeenCalledTimes(1);
  });

  it("says no positions are arriving from a phone gone quiet", async () => {
    render(
      <LocationScreen
        deps={deps({ listDevices: vi.fn(async () => [device({ silent: true })]) })}
      />,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Location sharing: Sharing, but no positions" }),
    );
    expect(screen.getByText(/no positions have arrived lately/)).toBeInTheDocument();
  });

  it("a paused switch shows no phone warning", async () => {
    const paused: LocationSharing = {
      state: "paused",
      until: new Date(NOW + 60 * MIN).toISOString(),
      changed_at: "",
    };
    render(
      <LocationScreen
        deps={deps({
          getSharing: vi.fn(async () => paused),
          listDevices: vi.fn(async () => [device({ silent: true })]),
        })}
      />,
    );
    expect(
      await screen.findByRole("button", { name: "Location sharing: Paused" }),
    ).toBeInTheDocument();
  });
});

describe("LocationScreen, the app's tracker", () => {
  const stopped = (tracking: DeviceAppReport["tracking"]) =>
    device({
      app: {
        background_ok: null,
        precise_ok: null,
        battery_saver: null,
        tracking,
        queued: null,
        app_version: null,
        reported_at: null,
      },
    });

  it("offers Track this phone inside the app when the phone isn't tracking", async () => {
    const track = vi.fn();
    const d = deps({
      // The first read says it needs leave; the re-read after the tap says it tracks.
      listDevices: vi
        .fn<() => Promise<DeviceSummary[]>>()
        .mockResolvedValueOnce([stopped("no_permission")])
        .mockResolvedValue([device()]),
      appTracker: () => track,
    });
    render(<LocationScreen deps={d} />);
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Location sharing: Sharing, but no location leave",
      }),
    );
    // An older app's report leaves its rows out rather than guessing.
    expect(screen.queryByText("Location in the background")).toBeNull();
    expect(screen.getByText("Needs location leave")).toBeInTheDocument();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.click(screen.getByRole("button", { name: /Track this phone/ }));
      expect(track).toHaveBeenCalledTimes(1);
      // The row steps aside until the phone's next report is read back.
      expect(screen.getByText(/Starting this phone's tracker/)).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /Track this phone/ })).toBeNull();
      await act(async () => {
        vi.advanceTimersByTime(TRACK_RECHECK_MS);
      });
      await waitFor(() => expect(screen.queryByText(/Starting this phone's tracker/)).toBeNull());
      expect(d.listDevices).toHaveBeenCalledTimes(2);
      expect(screen.queryByRole("button", { name: /Track this phone/ })).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("says Not started for a phone with no report yet", async () => {
    const d = deps({
      listDevices: vi.fn(async () => [device({ app: null })]),
      appTracker: () => vi.fn(),
    });
    render(<LocationScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    expect(screen.getByText("Not started")).toBeInTheDocument();
  });

  it("with two app phones, offers a plain Track this phone without either one's note", async () => {
    const d = deps({
      listDevices: vi.fn(async () => [device(), stopped("off")]),
      appTracker: () => vi.fn(),
    });
    render(<LocationScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    expect(screen.getByRole("button", { name: "Track this phone" })).toBeInTheDocument();
    expect(screen.queryByText("Stopped")).toBeNull();
  });

  it("hides it while paused, and pausing doesn't wake the tracker", async () => {
    const track = vi.fn();
    const d = deps({ listDevices: vi.fn(async () => [stopped("off")]), appTracker: () => track });
    render(<LocationScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    expect(screen.getByRole("button", { name: /Track this phone/ })).toBeInTheDocument();
    fireEvent.click(
      within(screen.getByRole("group", { name: "Location sharing" })).getByRole("button", {
        name: "Paused",
      }),
    );
    await waitFor(() => expect(d.setSharing).toHaveBeenCalledWith("paused", expect.any(String)));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /Track this phone/ })).toBeNull(),
    );
    expect(track).not.toHaveBeenCalled();
  });

  it("hides it outside the app, and when the phone already tracks", async () => {
    const outside = deps({ listDevices: vi.fn(async () => [stopped("off")]) });
    const { unmount } = render(<LocationScreen deps={outside} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    expect(screen.queryByRole("button", { name: /Track this phone/ })).toBeNull();
    unmount();
    render(<LocationScreen deps={deps({ appTracker: () => vi.fn() })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    expect(screen.queryByRole("button", { name: /Track this phone/ })).toBeNull();
  });

  it("wakes the app's tracker when sharing turns back on, and a throw there is harmless", async () => {
    const track = vi.fn(() => {
      throw new Error("bridge gone");
    });
    const off: LocationSharing = { state: "off", until: null, changed_at: "" };
    const d = deps({ getSharing: vi.fn(async () => off), appTracker: () => track });
    render(<LocationScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Off" }));
    fireEvent.click(
      within(screen.getByRole("group", { name: "Location sharing" })).getByRole("button", {
        name: "Sharing",
      }),
    );
    await waitFor(() => expect(d.setSharing).toHaveBeenCalledWith("on", null));
    await waitFor(() => expect(track).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/couldn't change it/)).toBeNull();
    expect(await screen.findByText(/Your phone is recording/)).toBeInTheDocument();
  });
});

describe("LocationScreen, older trackers", () => {
  it("lists them to replay, and leaves renaming and removing to Device settings", async () => {
    // Moved to Device settings → Location trackers (owner 2026-12-24); DeviceTrackers.test.tsx.
    const d = deps({
      listDevices: vi.fn(async () => [
        device(),
        device({ id: "old", label: "Old tracker", source: "owntracks", app: null }),
      ]),
    });
    render(<LocationScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    fireEvent.click(screen.getByRole("button", { name: /Older trackers/ }));
    expect(screen.getByText("Old tracker")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Replay" })).toBeInTheDocument();
    for (const name of ["Rename", "Revoke", "Delete"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(screen.getByText(/Device settings → Location trackers/)).toBeInTheDocument();
  });
});

describe("LocationScreen, replaying an older tracker", () => {
  it("loads that tracker's fixes, works its stops out itself, and goes back", async () => {
    const d = deps({
      listDevices: vi.fn(async () => [
        device(),
        device({ id: "old", label: "Old tracker", source: "owntracks", app: null }),
      ]),
    });
    render(<LocationScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Location sharing: Sharing" }));
    fireEvent.click(screen.getByRole("button", { name: /Older trackers/ }));
    const visitsBefore = (d.listVisits as ReturnType<typeof vi.fn>).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Replay" }));
    expect(await screen.findByText("Replaying Old tracker")).toBeInTheDocument();
    await waitFor(() =>
      expect(d.listFixes).toHaveBeenLastCalledWith("old", expect.any(String), expect.any(String)),
    );
    expect((d.listVisits as ReturnType<typeof vi.fn>).mock.calls.length).toBe(visitsBefore);
    fireEvent.click(screen.getByRole("button", { name: "Back to Pixel 10 Pro" }));
    await waitFor(() =>
      expect(d.listFixes).toHaveBeenLastCalledWith("d1", expect.any(String), expect.any(String)),
    );
  });
});

describe("LocationScreen, map options and places", () => {
  it("hides saved places, and files a new place as a note", async () => {
    const d = deps();
    render(<LocationScreen deps={d} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    // The tiles' credit lives here as well as folded on the map.
    expect(screen.getByText(`Map data ${MAP_CREDIT}`)).toBeInTheDocument();
    // The map style moved to Device settings → This phone (DeviceSettingsScreen.test.tsx).
    expect(screen.queryByRole("group", { name: "Map style" })).toBeNull();
    fireEvent.click(screen.getByRole("switch", { name: "Show saved places" }));
    expect(lastMap().places).toEqual([]);

    fireEvent.click(screen.getByRole("button", { name: /Saved places/ }));
    fireEvent.click(screen.getByRole("button", { name: /Add a place/ }));
    fireEvent.change(screen.getByLabelText("Place name"), { target: { value: "Gym" } });
    // The pin starts at the day's newest fix; drag it to the gym.
    expect(pinMap.start).not.toBeNull();
    act(() => pinMap.onMove({ lat: 40.1000004, lon: -74.1 }));
    fireEvent.click(screen.getByRole("button", { name: /Large/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save place" }));
    await waitFor(() =>
      expect(d.filePlaceNote).toHaveBeenCalledWith({
        name: "Gym",
        lat: 40.1,
        lon: -74.1,
        radiusM: 300,
      }),
    );
  });

  it("guesses the address under the pin and links it to Google Maps, following the pin", async () => {
    const addressGuess = vi.fn(async (lat: number) =>
      lat > 40.05
        ? { address: "9 Gym Rd, Townsville", near: "Iron Gym" }
        : { address: "1 Elm St, Townsville", near: null },
    );
    const d = deps({ addressGuess });
    render(<LocationScreen deps={d} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    fireEvent.click(screen.getByRole("button", { name: /Saved places/ }));
    fireEvent.click(screen.getByRole("button", { name: /Add a place/ }));
    const guess = await screen.findByTestId("address-guess");
    expect(guess).toHaveTextContent("Address guess");
    expect(guess).toHaveTextContent("Near 1 Elm St, Townsville");
    const start = pinMap.start as { lat: number; lon: number };
    const link = screen.getByRole("link", { name: /Open in Google Maps/ });
    expect(link).toHaveAttribute(
      "href",
      `https://www.google.com/maps/search/?api=1&query=${start.lat},${start.lon}`,
    );
    expect(link).toHaveAttribute("target", "_blank");

    act(() => pinMap.onMove({ lat: 40.1, lon: -74.1 }));
    // The old guess goes at once, so it never sits under a pin that moved.
    expect(screen.queryByTestId("address-guess")).toBeNull();
    expect(link).toHaveAttribute(
      "href",
      "https://www.google.com/maps/search/?api=1&query=40.1,-74.1",
    );
    expect(await screen.findByTestId("address-guess")).toHaveTextContent(
      "Near 9 Gym Rd, Townsville by Iron Gym",
    );
    expect(addressGuess).toHaveBeenLastCalledWith(40.1, -74.1);
  });

  it("drops a slow guess for a spot the pin has left, and rounds the map link", async () => {
    let answerFirst: (g: { address: string; near: null }) => void = () => {};
    const addressGuess = vi.fn((lat: number) =>
      lat > 40.05
        ? Promise.resolve({ address: "9 Gym Rd, Townsville", near: null })
        : new Promise<{ address: string; near: null }>((r) => {
            answerFirst = r;
          }),
    );
    render(<LocationScreen deps={deps({ addressGuess })} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    fireEvent.click(screen.getByRole("button", { name: /Saved places/ }));
    fireEvent.click(screen.getByRole("button", { name: /Add a place/ }));
    await waitFor(() => expect(addressGuess).toHaveBeenCalledTimes(1));
    act(() => pinMap.onMove({ lat: 40.12345678, lon: -74.98765432 }));
    expect(screen.getByRole("link", { name: /Open in Google Maps/ })).toHaveAttribute(
      "href",
      "https://www.google.com/maps/search/?api=1&query=40.123457,-74.987654",
    );
    const guess = await screen.findByTestId("address-guess");
    expect(guess).toHaveTextContent("Near 9 Gym Rd, Townsville");
    await act(async () => answerFirst({ address: "1 Elm St, Townsville", near: null }));
    expect(screen.getByTestId("address-guess")).toHaveTextContent("Near 9 Gym Rd, Townsville");
  });

  it("shows no address guess when the box has none, but still links to Google Maps", async () => {
    const d = deps();
    render(<LocationScreen deps={d} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    fireEvent.click(screen.getByRole("button", { name: /Saved places/ }));
    fireEvent.click(screen.getByRole("button", { name: /Add a place/ }));
    await waitFor(() => expect(d.addressGuess).toHaveBeenCalled());
    expect(screen.queryByTestId("address-guess")).toBeNull();
    expect(screen.getByRole("link", { name: /Open in Google Maps/ })).toBeInTheDocument();
  });

  it("keeps a just-saved place in the list as being read, and re-reads until the box lists it", async () => {
    const listPlaces = vi.fn(async () => places);
    const d = deps({ listPlaces });
    render(<LocationScreen deps={d} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    // The switch row gets its own spacing class (it sat flush against the rows around it).
    expect(screen.getByRole("switch", { name: "Show saved places" }).parentElement).toHaveClass(
      "lr-switch-row",
    );
    fireEvent.click(screen.getByRole("button", { name: /Saved places/ }));
    fireEvent.click(screen.getByRole("button", { name: /Add a place/ }));
    // The box trims what was typed, so the place comes back as plain "Gym".
    fireEvent.change(screen.getByLabelText("Place name"), { target: { value: "Gym. X" } });
    // The re-read runs on an interval set up by the save, so the clock is faked first.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.click(screen.getByRole("button", { name: "Save place" }));
      fireEvent.click(await screen.findByRole("button", { name: "Done" }));

      fireEvent.click(screen.getByRole("button", { name: "Map options" }));
      expect(screen.getByRole("button", { name: /Saved places/ })).toHaveTextContent("3");
      fireEvent.click(screen.getByRole("button", { name: /Saved places/ }));
      expect(screen.getByText("Reading it…")).toBeInTheDocument();

      const reads = listPlaces.mock.calls.length;
      const dayReads = (d.listFixes as ReturnType<typeof vi.fn>).mock.calls.length;
      const deviceReads = (d.listDevices as ReturnType<typeof vi.fn>).mock.calls.length;
      // A tick where nothing changed re-reads the places only: the day, and a tapped stop
      // on it, are left alone.
      await act(async () => {
        vi.advanceTimersByTime(15_000);
      });
      await waitFor(() => expect(listPlaces.mock.calls.length).toBeGreaterThan(reads));
      expect((d.listFixes as ReturnType<typeof vi.fn>).mock.calls.length).toBe(dayReads);
      expect((d.listDevices as ReturnType<typeof vi.fn>).mock.calls.length).toBe(deviceReads);
      expect(screen.getByText("Reading it…")).toBeInTheDocument();

      const gym: PlaceGeofence = {
        place_entity_id: "g",
        name: "Gym",
        enabled: true,
        center: { lat: 40.1, lon: -74.1 },
        radius_m: 75,
        polygon: null,
      };
      listPlaces.mockImplementation(async () => [...places, gym]);
      await act(async () => {
        vi.advanceTimersByTime(15_000);
      });
      await waitFor(() => expect(screen.queryByText("Reading it…")).toBeNull());
      expect(screen.getByRole("button", { name: /Gym/ })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("puts the pin where the owner is, from this device or else the phone's newest fix", async () => {
    const d = deps({ deviceLocation: vi.fn(async () => ({ lat: 41, lon: -75 })) });
    render(<LocationScreen deps={d} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    fireEvent.click(screen.getByRole("button", { name: /Saved places/ }));
    fireEvent.click(screen.getByRole("button", { name: /Add a place/ }));
    fireEvent.click(screen.getByRole("button", { name: "Use where I am" }));
    await waitFor(() => expect(pinMap.moveTo).toHaveBeenCalledWith({ lat: 41, lon: -75 }));
  });

  it("falls back to the phone's newest fix when this device won't say", async () => {
    const d = deps({ deviceLocation: vi.fn(async () => null) });
    render(<LocationScreen deps={d} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    fireEvent.click(screen.getByRole("button", { name: /Saved places/ }));
    fireEvent.click(screen.getByRole("button", { name: /Add a place/ }));
    (d.listFixes as ReturnType<typeof vi.fn>).mockResolvedValueOnce([fix(770, 40.5, -74.5)]);
    fireEvent.click(screen.getByRole("button", { name: "Use where I am" }));
    await waitFor(() => expect(pinMap.moveTo).toHaveBeenCalledWith({ lat: 40.5, lon: -74.5 }));
  });

  it("scrubs a week on its own time bar, dropping the dot on the heat map", async () => {
    render(<LocationScreen deps={deps()} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Week" }));
    await screen.findByText("Where the time went");
    expect(lastMap().mode).toBe("heat");
    expect(screen.getByText(/Drag through the range/)).toBeInTheDocument();
    expect(lastDot()).toBeNull();
    const bar = screen.getByRole("slider", { name: "Time in range" });
    const from = Number(bar.getAttribute("aria-valuemin"));
    tapBar(T0 + 480 * MIN, from, NOW);
    expect(lastDot()).toMatchObject({ lat: expect.closeTo(40.01, 2) });
    expect(screen.getByText(/· Driving$/)).toBeInTheDocument();
  });

  it("saves a held stop as a new place, with the pin on the stop", async () => {
    const d = deps({ listFixes: vi.fn(async () => [fix(600, 41, -75), fix(640, 41, -75)]) });
    render(<LocationScreen deps={d} />);
    const stop = await screen.findByRole("button", { name: /12 Market St/ });
    vi.useFakeTimers();
    try {
      fireEvent.pointerDown(stop, { pointerId: 1, clientX: 10, clientY: 10 });
      act(() => {
        vi.advanceTimersByTime(500);
      });
      fireEvent.pointerUp(stop, { pointerId: 1, clientX: 10, clientY: 10 });
      // The click after a long press doesn't also pick the stop.
      fireEvent.click(stop);
    } finally {
      vi.useRealTimers();
    }
    expect(screen.getByText("Add place")).toBeInTheDocument();
    expect(pinMap.start).toEqual({ lat: expect.closeTo(41, 4), lon: expect.closeTo(-75, 4) });
    expect(stop).toHaveAttribute("aria-pressed", "false");
  });

  it("a held stop at a saved place opens that place, keeping its own size", async () => {
    const d = deps();
    render(<LocationScreen deps={d} />);
    fireEvent.contextMenu(await screen.findByRole("button", { name: /Office/ }));
    expect(screen.getByText("Edit Office")).toBeInTheDocument();
    // Office is 100 m, none of the four sizes: it shows as is, so a rename can't resize it.
    expect(screen.getByRole("button", { name: /As is/ })).toHaveAttribute("aria-pressed", "true");
    fireEvent.change(screen.getByLabelText("Place name"), { target: { value: "Work" } });
    fireEvent.click(screen.getByRole("button", { name: "Save place" }));
    await waitFor(() =>
      expect(d.filePlaceNote).toHaveBeenCalledWith({
        name: "Work",
        lat: 40.02,
        lon: -74,
        radiusM: 100,
      }),
    );
  });

  it("a held place row in Week opens that saved place, as a held stop does in Day", async () => {
    render(<LocationScreen deps={deps()} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Week" }));
    await screen.findByText("Where the time went");
    const row = screen.getByRole("button", { name: /^Office/ });
    // A plain tap does nothing; there's no stop to pick in a range.
    fireEvent.click(row, { detail: 1 });
    expect(screen.queryByText("Edit Office")).toBeNull();
    vi.useFakeTimers();
    try {
      fireEvent.pointerDown(row, { pointerId: 1, clientX: 10, clientY: 10 });
      act(() => {
        vi.advanceTimersByTime(500);
      });
      fireEvent.pointerUp(row, { pointerId: 1, clientX: 10, clientY: 10 });
      // The lift's click, which the hold swallows.
      fireEvent.click(row);
    } finally {
      vi.useRealTimers();
    }
    expect(screen.getByText("Edit Office")).toBeInTheDocument();
  });

  it("a held unsaved place row in Month starts a new place at its longest stop", async () => {
    // After the office, a short drive to an hour somewhere unsaved.
    const more = [fix(764, 40.6, -74.6, 15)];
    for (let m = 770; m <= 830; m += 10) more.push(fix(m, 41, -75));
    const d = deps({ listFixes: vi.fn(async () => [...dayFixes(), ...more]) });
    render(<LocationScreen deps={d} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Month" }));
    await screen.findByText("Where the time went");
    const rows = screen.getAllByTitle(/save or edit this place/);
    const unsaved = rows.find((r) => !/^(Home|Office)/.test(r.textContent ?? ""));
    if (!unsaved) throw new Error("no unsaved row");
    fireEvent.contextMenu(unsaved);
    expect(screen.getByText("Add place")).toBeInTheDocument();
    expect(pinMap.start).toEqual({ lat: expect.closeTo(41, 4), lon: expect.closeTo(-75, 4) });
  });

  it("an area place keeps its spot and says saving makes it a circle", async () => {
    const area: PlaceGeofence = {
      place_entity_id: "p",
      name: "Park",
      enabled: true,
      center: null,
      radius_m: null,
      // As the box sends it: a closed ring, its first corner repeated at the end.
      polygon: [
        { lat: 40.1, lon: -74.1 },
        { lat: 40.1, lon: -74.2 },
        { lat: 40.2, lon: -74.2 },
        { lat: 40.2, lon: -74.1 },
        { lat: 40.1, lon: -74.1 },
      ],
    };
    render(<LocationScreen deps={deps({ listPlaces: vi.fn(async () => [area]) })} />);
    await screen.findByRole("slider", { name: "Time of day" });
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    fireEvent.click(screen.getByRole("button", { name: /Saved places/ }));
    fireEvent.click(screen.getByRole("button", { name: /Park/ }));
    expect(pinMap.start).toEqual({ lat: expect.closeTo(40.15, 6), lon: expect.closeTo(-74.15, 6) });
    expect(screen.getByText(/turns it into a circle/)).toBeInTheDocument();
  });

  it("switches the map between the trail and the heat map", async () => {
    render(<LocationScreen deps={deps()} />);
    await screen.findByText("Office");
    expect(lastMap().mode).toBe("trail");
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    fireEvent.click(screen.getByRole("button", { name: "Heat map" }));
    expect(lastMap().mode).toBe("heat");
    fireEvent.click(screen.getByRole("button", { name: "Trail" }));
    expect(lastMap().mode).toBe("trail");
  });

  it("tunes the heat map's spot size and red-after, and keeps them on this device", async () => {
    localStorage.removeItem("jbrain.location.heat");
    render(<LocationScreen deps={deps()} />);
    await screen.findByText("Office");
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    expect(screen.queryByRole("slider", { name: /Spot size/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Heat map" }));
    const spot = screen.getByRole("slider", { name: /Spot size/ });
    const updates = mapUpdate.mock.calls.length;
    fireEvent.change(spot, { target: { value: "12" } });
    // The heat follows the drag, alone: the rest of the map isn't rebuilt, and nothing
    // is saved until the release.
    expect(screen.getByText("Tight")).toBeInTheDocument();
    expect(mapTune).toHaveBeenLastCalledWith(12, 60);
    expect(mapUpdate.mock.calls.length).toBe(updates);
    expect(readHeatTuning()).toEqual({ radius: 25, hotMinutes: 60 });
    fireEvent.pointerUp(spot);
    const red = screen.getByRole("slider", { name: /Red after/ });
    fireEvent.change(red, { target: { value: "4" } });
    expect(mapTune).toHaveBeenLastCalledWith(12, 240);
    fireEvent.pointerUp(red);
    expect(screen.getByText("4 h in one spot")).toBeInTheDocument();
    expect(readHeatTuning()).toEqual({ radius: 12, hotMinutes: 240 });
    localStorage.setItem("jbrain.location.heat", '{"radius": 999, "hotMinutes": 7}');
    expect(readHeatTuning()).toEqual({ radius: 25, hotMinutes: 60 });
  });
});

describe("helpers", () => {
  it("follows the app phone, else the tracker heard from last", () => {
    const app = device({ id: "a" });
    const old = device({ id: "o", source: "owntracks", last_seen: new Date(NOW).toISOString() });
    expect(pickDevice([old, app])?.id).toBe("a");
    const older = device({
      id: "x",
      source: "owntracks",
      last_seen: new Date(NOW - 1e7).toISOString(),
    });
    expect(pickDevice([older, old])?.id).toBe("o");
    expect(pickDevice([device({ revoked: true })])).toBeNull();
    // A paired app phone that never reported loses to one that has.
    const quiet = device({ id: "q", last_seen: null });
    expect(pickDevice([quiet, old])?.id).toBe("o");
    const newer = device({ id: "n", last_seen: new Date(NOW).toISOString() });
    expect(pickDevice([app, newer])?.id).toBe("n");
  });

  it("reads a pause that ran out as on", () => {
    const p: LocationSharing = {
      state: "paused",
      until: new Date(NOW - MIN).toISOString(),
      changed_at: "",
    };
    expect(effectiveState(p, NOW)).toBe("on");
    expect(effectiveState({ ...p, until: new Date(NOW + MIN).toISOString() }, NOW)).toBe("paused");
  });

  it("pauses until the next 7 AM", () => {
    expect(new Date(pauseUntil("morning", NOW)).getHours()).toBe(7);
    expect(new Date(pauseUntil("morning", NOW)).getDate()).toBe(23);
  });

  it("formats durations, miles and relative times", () => {
    expect(duration(45 * MIN)).toBe("45 min");
    expect(duration(120 * MIN)).toBe("2 h");
    expect(duration(150 * MIN)).toBe("2 h 30 min");
    expect(miles(1609.344 * 3.14)).toBe("3.1 mi");
    expect(miles(1609.344 * 42)).toBe("42 mi");
    expect(miles(50)).toBe("under 0.1 mi");
    expect(relativeTime(new Date(NOW - 30_000).toISOString(), NOW)).toBe("just now");
    expect(relativeTime(new Date(NOW - 5 * MIN).toISOString(), NOW)).toBe("5 min ago");
    expect(relativeTime(new Date(NOW - 3 * 60 * MIN).toISOString(), NOW)).toBe("3 h ago");
    expect(relativeTime(new Date(NOW - 2 * 1440 * MIN).toISOString(), NOW)).toBe("2 d ago");
    expect(relativeTime("not-a-date", NOW)).toBe("unknown");
  });
});

describe("placeNoteBody", () => {
  it("states the circle geometry so the geofence predicate extracts cleanly", () => {
    const body = placeNoteBody({ name: "Home", lat: 40, lon: -74, radiusM: 150 });
    expect(body).toContain("150 meters");
    expect(body).toContain("latitude 40");
    expect(body).toContain("longitude -74");
    // Worded like jerv's save_place, which the box also reads the fence straight off.
    expect(body).toContain('Record it as a Place named "Home"');
  });
});

const keys: TileTracker = {
  id: "k",
  name: "Keys",
  last_heard: {
    at: new Date(NOW - MIN).toISOString(),
    lat: 40,
    lon: -74,
    accuracy_m: 20,
    by: "box",
    place_name: null,
  },
  signal: { rssi: -55, at: new Date(NOW - MIN).toISOString(), by: "box" },
  recent: [],
};
const bag: TileTracker = {
  id: "b",
  name: "Backpack",
  last_heard: {
    at: new Date(NOW - 90 * MIN).toISOString(),
    lat: 40.02,
    lon: -74,
    accuracy_m: null,
    by: "phone",
    place_name: null,
  },
  signal: null,
  recent: [],
};

describe("LocationScreen, Tiles", () => {
  beforeEach(() => localStorage.removeItem("jbrain.location.show"));

  /** You and Tiles live in the Map options sheet. */
  async function openMapSheet() {
    await screen.findByRole("region", { name: "Tiles" });
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
  }

  it("shows no filter until a Tile is linked", async () => {
    render(<LocationScreen deps={deps()} />);
    expect(await screen.findByText("Office")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    expect(screen.queryByRole("button", { name: "Tiles" })).toBeNull();
    expect(lastMap().tiles).toEqual([]);
  });

  it("lists the Tiles under the day, draws them on the map, and filters in the Map sheet", async () => {
    render(<LocationScreen deps={deps({ listTiles: vi.fn(async () => [keys, bag]) })} />);
    const list = await screen.findByRole("region", { name: "Tiles" });
    // Nothing sits over the map: the filters wait in the sheet.
    expect(screen.queryByRole("button", { name: "Tiles" })).toBeNull();
    // Under the day's stops, not above them.
    const stop = screen.getByText(/Since midnight/);
    expect(stop.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    expect(screen.getByRole("button", { name: "Tiles" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "You" })).toHaveAttribute("aria-pressed", "true");
    expect(within(list).getByText("Right here")).toBeInTheDocument();
    expect(within(list).getByText("Left at Office")).toBeInTheDocument();
    await waitFor(() =>
      expect(lastMap().tiles.map((t: { id: string; state: string }) => [t.id, t.state])).toEqual([
        ["k", "near"],
        ["b", "left"],
      ]),
    );
  });

  it("shows only the Tiles with You off, and keeps the pick for next time", async () => {
    render(<LocationScreen deps={deps({ listTiles: vi.fn(async () => [keys]) })} />);
    await openMapSheet();
    fireEvent.click(screen.getByRole("button", { name: "You" }));
    expect(screen.getByRole("button", { name: "You" })).toHaveAttribute("aria-pressed", "false");
    // Trail and heat are about You, so they step aside too.
    expect(screen.queryByRole("group", { name: "Show" })).toBeNull();
    await waitFor(() => expect(lastMap().fixes).toEqual([]));
    expect(lastMap().places).toEqual([]);
    expect(screen.queryByText(/Since midnight/)).toBeNull();
    expect(screen.queryByRole("group", { name: "Span" })).toBeNull();
    expect(readShow()).toEqual({ you: false, tiles: true });
    // Tiles is the only one on, so it stays on.
    fireEvent.click(screen.getByRole("button", { name: "Tiles" }));
    expect(screen.getByRole("button", { name: "Tiles" })).toHaveAttribute("aria-pressed", "true");
  });

  it("hides the Tiles with Tiles off", async () => {
    render(<LocationScreen deps={deps({ listTiles: vi.fn(async () => [keys]) })} />);
    await openMapSheet();
    fireEvent.click(screen.getByRole("button", { name: "Tiles" }));
    expect(screen.queryByRole("region", { name: "Tiles" })).toBeNull();
    await waitFor(() => expect(lastMap().tiles).toEqual([]));
  });

  it("frames a tapped Tile and shows its card, from the list or the map", async () => {
    render(<LocationScreen deps={deps({ listTiles: vi.fn(async () => [keys, bag]) })} />);
    const list = await screen.findByRole("region", { name: "Tiles" });
    fireEvent.click(within(list).getByText("Keys"));
    const card = screen.getByRole("region", { name: "Keys" });
    expect(within(card).getByText("Heard by the box")).toBeInTheDocument();
    await waitFor(() => expect(lastMap().fitTo).toEqual([{ lat: 40, lon: -74 }]));
    fireEvent.click(within(card).getByRole("button", { name: /All Tiles/ }));
    expect(screen.getByRole("region", { name: "Tiles" })).toBeInTheDocument();
    act(() => tileTap.current("b"));
    expect(screen.getByRole("region", { name: "Backpack" })).toBeInTheDocument();
    // Tapping the same marker again closes its card.
    act(() => tileTap.current("b"));
    expect(screen.queryByRole("region", { name: "Backpack" })).toBeNull();
  });

  it("scrolls a picked Tile's card into view, from the list or a marker", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    try {
      render(<LocationScreen deps={deps({ listTiles: vi.fn(async () => [keys, bag]) })} />);
      const list = await screen.findByRole("region", { name: "Tiles" });
      fireEvent.click(within(list).getByText("Keys"));
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(1));
      expect(scroll.mock.calls[0]?.[0]).toMatchObject({ block: "start" });
      act(() => tileTap.current("b"));
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(2));
    } finally {
      // biome-ignore lint/performance/noDelete: jsdom has none; leave it as found
      delete (Element.prototype as Partial<Element>).scrollIntoView;
    }
  });

  it("hides the sheet's You-only rows with You off and brings them back", async () => {
    render(<LocationScreen deps={deps({ listTiles: vi.fn(async () => [keys]) })} />);
    await openMapSheet();
    expect(screen.getByRole("switch", { name: "Show saved places" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "You" }));
    expect(screen.queryByRole("switch", { name: "Show saved places" })).toBeNull();
    expect(screen.queryByRole("group", { name: "Show" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "You" }));
    expect(screen.getByRole("switch", { name: "Show saved places" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Show" })).toBeInTheDocument();
  });

  it("opens with real box sightings that carry no position", async () => {
    const near = {
      ...keys,
      last_heard: {
        ...(keys.last_heard as NonNullable<TileTracker["last_heard"]>),
        lat: null,
        lon: null,
        place_name: "Near the box",
      },
    };
    near.recent = [near.last_heard];
    render(<LocationScreen deps={deps({ listTiles: vi.fn(async () => [near]) })} />);
    const list = await screen.findByRole("region", { name: "Tiles" });
    expect(within(list).getByText("Near the box")).toBeInTheDocument();
    await waitFor(() => expect(lastMap().tiles).toEqual([]));
    fireEvent.click(within(list).getByText("Keys"));
    expect(screen.getByRole("region", { name: "Keys" })).toBeInTheDocument();
    // Nothing to frame, so the map keeps its view.
    expect(lastMap().fitTo).toBeNull();
  });

  it("reads the Tiles again while they're shown", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const listTiles = vi.fn(async () => [keys]);
      render(<LocationScreen deps={deps({ listTiles })} />);
      await screen.findByRole("region", { name: "Tiles" });
      await act(async () => {
        vi.advanceTimersByTime(TILE_POLL_MS);
      });
      expect(listTiles).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("lets go of a framed stop when You is switched off", async () => {
    render(<LocationScreen deps={deps({ listTiles: vi.fn(async () => [keys]) })} />);
    fireEvent.click(await screen.findByText("Office"));
    await waitFor(() => expect(lastMap().fitTo).not.toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Map options" }));
    fireEvent.click(screen.getByRole("button", { name: "You" }));
    await waitFor(() => expect(lastMap().fitTo).toBeNull());
  });

  it("closes a Tile's card when a re-read no longer lists it, and keeps the frame steady", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const listTiles = vi.fn(async () => [keys, bag]);
      render(<LocationScreen deps={deps({ listTiles })} />);
      const list = await screen.findByRole("region", { name: "Tiles" });
      fireEvent.click(within(list).getByText("Keys"));
      await waitFor(() => expect(lastMap().fitTo).toEqual([{ lat: 40, lon: -74 }]));
      const framed = lastMap().fitTo;
      // The same spot read again is the same frame, so the map keeps the owner's view.
      listTiles.mockResolvedValueOnce([{ ...keys }, bag]);
      await act(async () => {
        vi.advanceTimersByTime(TILE_POLL_MS);
      });
      expect(lastMap().fitTo).toBe(framed);
      listTiles.mockResolvedValueOnce([bag]);
      await act(async () => {
        vi.advanceTimersByTime(TILE_POLL_MS);
      });
      expect(screen.queryByRole("region", { name: "Keys" })).toBeNull();
      listTiles.mockResolvedValueOnce([keys, bag]);
      await act(async () => {
        vi.advanceTimersByTime(TILE_POLL_MS);
      });
      expect(screen.queryByRole("region", { name: "Keys" })).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("falls back to both shown when the saved pick is unreadable or empty", () => {
    localStorage.setItem("jbrain.location.show", "{");
    expect(readShow()).toEqual({ you: true, tiles: true });
    localStorage.setItem("jbrain.location.show", JSON.stringify({ you: false, tiles: false }));
    expect(readShow()).toEqual({ you: true, tiles: true });
  });
});
