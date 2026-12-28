// The maps' basemap: OpenFreeMap vector tiles, served through the box and drawn by
// MapLibre inside Leaflet's tile pane, so the trail, pins and controls stay Leaflet's
// and the map stays sharp at any zoom. MapLibre is loaded on first use so it stays out
// of the main bundle. Without WebGL, or when the box has no map, the map shows
// no basemap and everything drawn over it still works.

import type L from "leaflet";
import { type TileScheme, styleUrl } from "./tileScheme";

export interface Basemap {
  /** Swap the style in place (the light/dark toggle), keeping the overlays. */
  setScheme: (scheme: TileScheme) => void;
}

// biome-ignore lint/suspicious/noExplicitAny: a style document is free-form JSON
type Json = any;

/** MapLibre needs absolute URLs; the box writes origin-relative ones because behind the
 * tunnel it cannot tell the visitor's scheme. */
export function absolutize(style: Json, origin: string): Json {
  if (typeof style === "string") return style.startsWith("/api/") ? origin + style : style;
  if (Array.isArray(style)) return style.map((v) => absolutize(v, origin));
  if (style && typeof style === "object") {
    return Object.fromEntries(Object.entries(style).map(([k, v]) => [k, absolutize(v, origin)]));
  }
  return style;
}

async function loadStyle(scheme: TileScheme): Promise<Json> {
  const resp = await fetch(styleUrl(scheme), { credentials: "same-origin" });
  if (!resp.ok) throw new Error(`map style ${resp.status}`);
  return absolutize(await resp.json(), window.location.origin);
}

function hasWebGL(): boolean {
  return (
    typeof WebGL2RenderingContext !== "undefined" || typeof WebGLRenderingContext !== "undefined"
  );
}

export interface BasemapOptions {
  /** Hold the map's WebGL context only while the map is on screen. Browsers keep about
   * sixteen contexts and silently kill the oldest past that, so a chat with many map
   * cards would blank its earlier ones; each card instead draws as it scrolls in and
   * frees its context as it scrolls out. */
  whileVisible?: boolean;
}

interface GlLayer {
  remove: () => void;
  getMaplibreMap: () => {
    setStyle: (style: Json) => void;
    on: (event: string, fn: () => void) => void;
  };
}

export function addBasemap(
  map: L.Map,
  scheme: TileScheme,
  { whileVisible = false }: BasemapOptions = {},
): Basemap {
  let current = scheme;
  let gone = false;
  let wanted = !whileVisible;
  let layer: GlLayer | null = null;
  let loading = false;
  let observer: IntersectionObserver | null = null;
  map.on("unload", () => {
    gone = true;
    observer?.disconnect();
  });

  const restyle = (target: GlLayer, next: TileScheme) => {
    loadStyle(next)
      .then((style) => {
        if (!gone && current === next && layer === target) {
          target.getMaplibreMap().setStyle(style);
        }
      })
      .catch((err) => console.warn("basemap style unavailable", err));
  };

  const hide = () => {
    layer?.remove(); // MapLibre's remove() gives its WebGL context back
    layer = null;
  };

  const show = async () => {
    if (layer || loading || !hasWebGL()) return;
    loading = true;
    try {
      const first = current;
      const [{ maplibreGL }, style, maplibre, worker] = await Promise.all([
        import("@maplibre/maplibre-gl-leaflet"),
        loadStyle(first),
        import("maplibre-gl"),
        import("maplibre-gl/dist/maplibre-gl-worker.mjs?url"),
        import("maplibre-gl/dist/maplibre-gl.css"),
      ]);
      // MapLibre finds its worker beside its own file, which bundling moves; the build
      // ships the worker as its own asset and this names it.
      maplibre.setWorkerUrl(worker.default);
      // The layer needs a view to place itself; a map with no data yet gets one later.
      map.whenReady(() => {
        // `unload` fires only for a map that had a view; a removed map has no panes.
        if (gone || !wanted || layer || !map.getPane("tilePane")) return;
        const added = maplibreGL({ style, attributionControl: false }).addTo(map) as GlLayer;
        layer = added;
        // A context the browser took back stays blank: drop it and build a fresh one,
        // after a pause so a crowded page can't trade contexts back and forth quickly.
        added.getMaplibreMap().on("webglcontextlost", () => {
          if (layer !== added) return;
          hide();
          setTimeout(() => {
            if (!gone && wanted) void showSafely();
          }, 1000);
        });
        if (current !== first) restyle(added, current); // toggled while loading
      });
    } finally {
      loading = false;
    }
  };
  const showSafely = () => show().catch((err) => console.warn("basemap unavailable", err));

  if (whileVisible && typeof IntersectionObserver !== "undefined") {
    observer = new IntersectionObserver((entries) => {
      wanted = entries.some((e) => e.isIntersecting);
      if (wanted) void showSafely();
      else hide();
    });
    observer.observe(map.getContainer());
  } else {
    wanted = true;
    void showSafely();
  }

  return {
    setScheme: (next) => {
      if (next === current) return;
      current = next;
      if (layer) restyle(layer, next);
    },
  };
}
