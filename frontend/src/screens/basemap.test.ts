import L from "leaflet";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const setStyle = vi.fn();
const added: unknown[] = [];
const removed: unknown[] = [];
const glHandlers: Record<string, () => void> = {};
vi.mock("@maplibre/maplibre-gl-leaflet", () => ({
  maplibreGL: (options: unknown) => ({
    addTo: () => {
      added.push(options);
      return {
        remove: () => removed.push(options),
        getMaplibreMap: () => ({
          setStyle,
          on: (event: string, fn: () => void) => {
            glHandlers[event] = fn;
          },
        }),
      };
    },
  }),
}));
const setWorkerUrl = vi.fn();
vi.mock("maplibre-gl", () => ({ setWorkerUrl }));
vi.mock("maplibre-gl/dist/maplibre-gl-worker.mjs?url", () => ({ default: "/assets/worker.mjs" }));
vi.mock("maplibre-gl/dist/maplibre-gl.css", () => ({}));

import { absolutize, addBasemap } from "./basemap";

function style(scheme: string) {
  return {
    version: 8,
    name: scheme,
    sources: { v: { type: "vector", tiles: ["/api/tiles/v/{z}/{x}/{y}.pbf"] } },
    glyphs: "/api/tiles/fonts/{fontstack}/{range}.pbf",
    layers: [{ id: "bg", type: "background", paint: { "background-color": "#000" } }],
  };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

describe("absolutize", () => {
  it("prefixes the box's own paths and leaves everything else", () => {
    expect(absolutize(style("dark"), "https://box.example")).toEqual({
      ...style("dark"),
      sources: {
        v: { type: "vector", tiles: ["https://box.example/api/tiles/v/{z}/{x}/{y}.pbf"] },
      },
      glyphs: "https://box.example/api/tiles/fonts/{fontstack}/{range}.pbf",
    });
  });
});

describe("addBasemap", () => {
  let map: L.Map;
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    added.length = 0;
    removed.length = 0;
    setStyle.mockClear();
    fetchMock = vi.fn(async (url: string) => {
      const scheme = /style\/(\w+)\.json/.exec(url)?.[1] ?? "";
      return new Response(JSON.stringify(style(scheme)), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    map = L.map(document.createElement("div")).setView([28.6, -80.8], 12);
  });

  afterEach(() => {
    map.remove();
    vi.unstubAllGlobals();
  });

  it("draws nothing without WebGL, and never asks for the style", async () => {
    const base = addBasemap(map, "dark");
    await flush();
    base.setScheme("light");
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(added).toEqual([]);
  });

  describe("with WebGL", () => {
    beforeEach(() => vi.stubGlobal("WebGLRenderingContext", class {}));

    it("loads the scheme's style from the box with absolute URLs", async () => {
      addBasemap(map, "dark");
      await vi.waitFor(() => expect(added).toHaveLength(1));
      expect(fetchMock.mock.calls[0]?.[0]).toMatch(/^\/api\/tiles\/style\/dark\.json\?v=/);
      const opts = added[0] as { style: { glyphs: string }; attributionControl: boolean };
      expect(opts.attributionControl).toBe(false);
      expect(setWorkerUrl).toHaveBeenCalledWith("/assets/worker.mjs");
      expect(opts.style.glyphs).toBe(
        `${window.location.origin}/api/tiles/fonts/{fontstack}/{range}.pbf`,
      );
    });

    it("swaps the style in place on a scheme change", async () => {
      const base = addBasemap(map, "dark");
      await vi.waitFor(() => expect(added).toHaveLength(1));
      base.setScheme("light");
      await vi.waitFor(() => expect(setStyle).toHaveBeenCalledTimes(1));
      expect(setStyle.mock.calls[0]?.[0].name).toBe("light");
      base.setScheme("light"); // no change, no reload
      await flush();
      expect(setStyle).toHaveBeenCalledTimes(1);
    });

    it("catches up a toggle made while the map was loading", async () => {
      const base = addBasemap(map, "dark");
      base.setScheme("light");
      await vi.waitFor(() => expect(setStyle).toHaveBeenCalledTimes(1));
      expect(setStyle.mock.calls[0]?.[0].name).toBe("light");
    });

    it("waits for a view before placing itself", async () => {
      const bare = L.map(document.createElement("div"));
      addBasemap(bare, "dark");
      await flush();
      await flush();
      expect(added).toEqual([]);
      bare.setView([28.6, -80.8], 12);
      expect(added).toHaveLength(1);
      bare.remove();
    });

    it.each([true, false])("adds nothing to a removed map (had a view: %s)", async (viewed) => {
      const doomed = L.map(document.createElement("div"));
      if (viewed) doomed.setView([28.6, -80.8], 12);
      addBasemap(doomed, "dark");
      doomed.remove();
      await flush();
      await flush();
      expect(added).toEqual([]);
    });

    it("leaves the map bare when the box has no style", async () => {
      const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
      fetchMock.mockResolvedValue(new Response("", { status: 404 }));
      addBasemap(map, "dark");
      await vi.waitFor(() => expect(warn).toHaveBeenCalled());
      expect(added).toEqual([]);
      warn.mockRestore();
    });

    it("rebuilds after the browser takes its context back", async () => {
      addBasemap(map, "dark");
      await vi.waitFor(() => expect(added).toHaveLength(1));
      glHandlers.webglcontextlost?.();
      expect(removed).toHaveLength(1);
      await vi.waitFor(() => expect(added).toHaveLength(2), { timeout: 3000 });
    });

    describe("while visible", () => {
      let fire: (visible: boolean) => void = () => {};
      let disconnected = false;
      beforeEach(() => {
        disconnected = false;
        vi.stubGlobal(
          "IntersectionObserver",
          class {
            constructor(cb: (entries: { isIntersecting: boolean }[]) => void) {
              fire = (visible) => cb([{ isIntersecting: visible }]);
            }
            observe() {}
            disconnect() {
              disconnected = true;
            }
          },
        );
      });

      it("draws only on screen and gives the context back off screen", async () => {
        addBasemap(map, "dark", { whileVisible: true });
        await flush();
        expect(fetchMock).not.toHaveBeenCalled();
        fire(true);
        await vi.waitFor(() => expect(added).toHaveLength(1));
        fire(false);
        expect(removed).toHaveLength(1);
        fire(true);
        await vi.waitFor(() => expect(added).toHaveLength(2));
        map.remove();
        expect(disconnected).toBe(true);
        map = L.map(document.createElement("div")); // for afterEach
      });

      it("skips a card that scrolled away before its map loaded", async () => {
        addBasemap(map, "dark", { whileVisible: true });
        fire(true);
        fire(false);
        await flush();
        await flush();
        expect(added).toEqual([]);
      });
    });
  });
});
