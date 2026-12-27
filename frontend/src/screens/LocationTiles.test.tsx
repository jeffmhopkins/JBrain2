import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { PlaceGeofence, TileSighting, TileTracker } from "../api/client";
import {
  LEFT_AFTER_MS,
  SIGNAL_FRESH_MS,
  ShowFilters,
  TileCard,
  ago,
  signalWord,
  tileStatus,
  toMapTiles,
} from "./LocationTiles";

const NOW = Date.UTC(2026, 11, 22, 19, 46);
const MIN = 60_000;
const iso = (minsAgo: number) => new Date(NOW - minsAgo * MIN).toISOString();

const places: PlaceGeofence[] = [
  {
    place_entity_id: "o",
    name: "Office",
    enabled: true,
    center: { lat: 40.02, lon: -74 },
    radius_m: 100,
    polygon: null,
  },
];

function seen(minsAgo: number, by: TileSighting["by"], over: Partial<TileSighting> = {}) {
  return { at: iso(minsAgo), lat: 40, lon: -74, accuracy_m: 15, by, place_name: "Home", ...over };
}

function tile(over: Partial<TileTracker> = {}): TileTracker {
  return { id: "t", name: "Keys", last_heard: seen(1, "box"), signal: null, recent: [], ...over };
}

describe("tileStatus", () => {
  it("is near, with a word for the signal, while the box or phone hears it now", () => {
    const s = tileStatus(tile({ signal: { rssi: -55, at: iso(1), by: "box" } }), places, NOW);
    expect(s).toEqual({ state: "near", where: "Home", near: "Right here", bars: 4 });
    const p = tileStatus(tile({ signal: { rssi: -80, at: iso(1), by: "phone" } }), places, NOW);
    expect(p).toMatchObject({ state: "near", where: "With you", near: "In range" });
  });

  it("forgets a stale signal", () => {
    const stale = {
      rssi: -55,
      at: new Date(NOW - SIGNAL_FRESH_MS).toISOString(),
      by: "box" as const,
    };
    expect(tileStatus(tile({ signal: stale }), places, NOW).state).toBe("heard");
  });

  it("calls a Tile the phone stopped hearing left behind, named by the saved place", () => {
    const last = seen(LEFT_AFTER_MS / MIN, "phone", { place_name: null, lat: 40.02 });
    expect(tileStatus(tile({ last_heard: last }), places, NOW)).toMatchObject({
      state: "left",
      where: "Left at Office",
    });
    const nowhere = seen(30, "phone", { place_name: null, lat: 45 });
    expect(tileStatus(tile({ last_heard: nowhere }), places, NOW).where).toBe(
      "Left at an unnamed spot",
    );
  });

  it("is old when only Tile's network heard it, or a day has passed, or nothing has", () => {
    expect(tileStatus(tile({ last_heard: seen(5, "network") }), places, NOW).state).toBe("old");
    expect(tileStatus(tile({ last_heard: seen(24 * 60, "box") }), places, NOW).state).toBe("old");
    expect(tileStatus(tile({ last_heard: null }), places, NOW)).toMatchObject({
      state: "old",
      where: "Not heard yet",
    });
  });
});

describe("the Tile helpers", () => {
  it("grades the signal", () => {
    expect(signalWord(-70)).toEqual({ word: "Nearby", bars: 3 });
    expect(signalWord(-95)).toEqual({ word: "Faint", bars: 1 });
  });

  it("puts only heard Tiles on the map", () => {
    const m = toMapTiles([tile(), tile({ id: "n", last_heard: null })], places, "t", NOW);
    expect(m).toEqual([
      { id: "t", name: "Keys", lat: 40, lon: -74, accuracyM: 15, state: "heard", selected: true },
    ]);
  });

  it("keeps a Tile heard with no position off the map, or at its last spot that had one", () => {
    // The box's real sightings before it knows its own place: "Near the box", no lat/lon.
    const near = seen(1, "box", {
      lat: null,
      lon: null,
      accuracy_m: null,
      place_name: "Near the box",
    });
    expect(toMapTiles([tile({ last_heard: near, recent: [near] })], places, null, NOW)).toEqual([]);
    const earlier = seen(90, "phone", { lat: 40.02, accuracy_m: 30 });
    expect(
      toMapTiles([tile({ last_heard: near, recent: [near, earlier] })], places, null, NOW),
    ).toMatchObject([{ lat: 40.02, lon: -74, accuracyM: 30 }]);
    expect(tileStatus(tile({ last_heard: near }), places, NOW).where).toBe("Near the box");
    const bare = seen(1, "box", { lat: null, lon: null, place_name: null });
    expect(tileStatus(tile({ last_heard: bare }), places, NOW).where).toBe("an unnamed spot");
  });

  it("says how long ago in words", () => {
    expect(ago(iso(0), NOW)).toBe("just now");
    expect(ago(iso(5), NOW)).toBe("5 min ago");
    expect(ago(iso(30 * 60), NOW)).toBe("yesterday");
    expect(ago(iso(3 * 24 * 60), NOW)).toBe("3 days ago");
    expect(ago("nope", NOW)).toBe("at an unknown time");
  });
});

describe("ShowFilters", () => {
  it("marks each filter on or off and keeps the last one on", () => {
    const onYou = vi.fn();
    const onTiles = vi.fn();
    const { rerender } = render(<ShowFilters you tiles onYou={onYou} onTiles={onTiles} />);
    const you = screen.getByRole("button", { name: "You" });
    expect(you).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(you);
    expect(onYou).toHaveBeenCalledWith(false);
    rerender(<ShowFilters you={false} tiles onYou={onYou} onTiles={onTiles} />);
    expect(screen.getByRole("button", { name: "You" })).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(screen.getByRole("button", { name: "Tiles" }));
    expect(onTiles).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Tiles" })).toHaveAttribute("aria-disabled", "true");
  });
});

describe("TileCard", () => {
  it("lists where it was heard and by what, with Ring waiting", () => {
    const onBack = vi.fn();
    render(
      <TileCard
        tile={tile({ recent: [seen(1, "box"), seen(90, "network", { place_name: "Gym" })] })}
        places={places}
        now={NOW}
        onBack={onBack}
      />,
    );
    expect(screen.getByText("Heard by the box")).toBeInTheDocument();
    expect(screen.getByText("Heard by Tile's network")).toBeInTheDocument();
    expect(screen.getByText("Gym")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Ring/ })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /All Tiles/ }));
    expect(onBack).toHaveBeenCalled();
  });

  it("warns about a Tile left behind and explains one never heard", () => {
    const { unmount } = render(
      <TileCard
        tile={tile({ last_heard: seen(40, "phone") })}
        places={places}
        now={NOW}
        onBack={() => {}}
      />,
    );
    expect(screen.getByText(/hasn't heard it since/)).toBeInTheDocument();
    unmount();
    render(
      <TileCard tile={tile({ last_heard: null })} places={places} now={NOW} onBack={() => {}} />,
    );
    expect(screen.getByText(/Nothing has heard this Tile yet/)).toBeInTheDocument();
  });
});
