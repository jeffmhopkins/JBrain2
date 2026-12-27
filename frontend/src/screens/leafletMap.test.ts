import { afterEach, describe, expect, it, vi } from "vitest";
import { CREDIT_SHOW_MS, createLocationMap } from "./leafletMap";
import { MAP_CREDIT } from "./tileScheme";

describe("the location map's credit", () => {
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  it("shows on load, folds to an i, and opens again on a tap", () => {
    vi.useFakeTimers();
    if (!("ResizeObserver" in globalThis)) {
      vi.stubGlobal(
        "ResizeObserver",
        class {
          observe() {}
          disconnect() {}
        },
      );
    }
    const el = document.createElement("div");
    document.body.append(el);
    const map = createLocationMap(el);
    const credit = el.querySelector<HTMLElement>(".lr-credit");
    expect(credit?.textContent).toBe(MAP_CREDIT);
    // Leaflet's own "Leaflet" prefix and white bar are gone.
    expect(el.querySelectorAll(".leaflet-control-attribution")).toHaveLength(1);
    expect(credit?.classList.contains("lr-credit-folded")).toBe(false);
    vi.advanceTimersByTime(CREDIT_SHOW_MS);
    expect(credit?.classList.contains("lr-credit-folded")).toBe(true);
    expect(credit?.getAttribute("aria-expanded")).toBe("false");
    credit?.click();
    expect(credit?.classList.contains("lr-credit-folded")).toBe(false);
    map.destroy();
  });
});

describe("the location heat map", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = "";
  });

  it("weighs by time, floors faint, and is rebuilt for the zoom it is seen at", async () => {
    const L = (await import("leaflet")).default;
    const built: { pts: [number, number, number][]; opts: Record<string, number> }[] = [];
    const fake = { addTo: () => fake, remove: () => fake } as unknown as L.Layer;
    // biome-ignore lint/suspicious/noExplicitAny: leaflet.heat augments L at runtime
    vi.spyOn(L as any, "heatLayer").mockImplementation((pts: unknown, opts: unknown) => {
      built.push({ pts: pts as [number, number, number][], opts: opts as Record<string, number> });
      return fake;
    });
    let map: L.Map | undefined;
    const realMap = L.map;
    vi.spyOn(L, "map").mockImplementation((...args: Parameters<typeof L.map>) => {
      map = realMap(...args);
      return map;
    });
    if (!("ResizeObserver" in globalThis)) {
      vi.stubGlobal(
        "ResizeObserver",
        class {
          observe() {}
          disconnect() {}
        },
      );
    }
    const el = document.createElement("div");
    document.body.append(el);
    const handle = createLocationMap(el);
    const at = (min: number, lat: number) => ({
      latitude: lat,
      longitude: -74,
      accuracy_m: 10,
      captured_at: new Date(Date.UTC(2026, 11, 24, 15, min)).toISOString(),
    });
    handle.update({
      mode: "heat",
      // biome-ignore lint/suspicious/noExplicitAny: only the fields the heat reads
      fixes: [at(0, 40), at(15, 40.00001), at(30, 40.00002)] as any,
      places: [],
      heatRadius: 20,
      heatHotMinutes: 30,
    });
    const last = built[built.length - 1];
    expect(last?.opts.max).toBe(30);
    expect(last?.opts.minOpacity).toBe(0.05);
    expect(last?.pts.map((p) => p[2])).toEqual([15, 15, 1]);
    // Built once, then rebuilt when fitting the fixes zoomed the map: each build is for
    // the zoom it is seen at, so nothing fades with the zoom.
    expect(built).toHaveLength(2);
    expect(built[1]?.opts.maxZoom).not.toBe(built[0]?.opts.maxZoom);
    // A zoom by hand rebuilds it for the new zoom.
    if (!map) throw new Error("map not created");
    map.setZoom(map.getZoom() - 2, { animate: false });
    expect(built).toHaveLength(3);
    expect(built[2]?.opts.maxZoom).toBe(map.getZoom());
    // The dials redraw the heat alone, once per frame, and skip an unchanged pair.
    const beforeTune = built.length;
    handle.tuneHeat(40, 120);
    handle.tuneHeat(44, 120);
    await vi.waitFor(() => expect(built).toHaveLength(beforeTune + 1));
    expect(built[beforeTune]?.opts).toMatchObject({ radius: 44, max: 120 });
    handle.tuneHeat(44, 120);
    await new Promise((r) => requestAnimationFrame(r));
    expect(built).toHaveLength(beforeTune + 1);
    // A tune still waiting for its frame is dropped when the map is rebuilt.
    handle.tuneHeat(30, 60);
    // Back on the trail, a zoom builds no heat.
    // jsdom can't draw the trail's vectors, so an empty day stands in for it.
    handle.update({ mode: "trail", fixes: [], places: [], heatRadius: 20 });
    const afterTrail = built.length;
    map.setZoom(3, { animate: false });
    await new Promise((r) => requestAnimationFrame(r));
    expect(built).toHaveLength(afterTrail);
    handle.destroy();
  });
});

describe("the owner's Tiles on the map", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("draws a named square per Tile, rings the picked one, and reports a tap", async () => {
    // jsdom has no SVG renderer for Leaflet's vector layers, so the ring is counted instead.
    const L = (await import("leaflet")).default;
    const ring = { addTo: () => ring } as unknown as L.Circle;
    const circle = vi.spyOn(L, "circle").mockImplementation(() => ring);
    if (!("ResizeObserver" in globalThis)) {
      vi.stubGlobal(
        "ResizeObserver",
        class {
          observe() {}
          disconnect() {}
        },
      );
    }
    const el = document.createElement("div");
    document.body.append(el);
    const tapped: string[] = [];
    const handle = createLocationMap(el, undefined, undefined, "dark", (id) => tapped.push(id));
    handle.update({
      mode: "trail",
      fixes: [],
      places: [],
      heatRadius: 20,
      tiles: [
        { id: "k", name: "Keys", lat: 40, lon: -74, accuracyM: 20, state: "near", selected: true },
        {
          id: "n",
          name: "None",
          // biome-ignore lint/suspicious/noExplicitAny: what a sighting with no position sends
          lat: null as any,
          // biome-ignore lint/suspicious/noExplicitAny: as above
          lon: null as any,
          accuracyM: null,
          state: "near",
          selected: false,
        },
        {
          id: "b",
          name: "<Bag>",
          lat: 40.01,
          lon: -74,
          accuracyM: null,
          state: "left",
          selected: false,
        },
      ],
    });
    const marks = el.querySelectorAll(".loc-tile");
    expect(marks).toHaveLength(2);
    expect(marks[0]?.className).toContain("is-near");
    expect(marks[0]?.className).toContain("is-sel");
    expect(marks[1]?.className).toContain("is-left");
    // A name is text, never markup.
    expect(el.querySelectorAll(".loc-tile-name")[1]?.textContent).toBe("<Bag>");
    expect(circle).toHaveBeenCalledTimes(1);
    expect(circle.mock.calls[0]?.[1]).toMatchObject({ radius: 20 });
    (marks[1]?.parentElement as HTMLElement).dispatchEvent(
      new MouseEvent("click", { bubbles: true }),
    );
    expect(tapped).toEqual(["b"]);
    handle.destroy();
    circle.mockRestore();
  });
});
