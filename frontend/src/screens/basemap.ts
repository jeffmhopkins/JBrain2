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

export function addBasemap(map: L.Map, scheme: TileScheme): Basemap {
  let current = scheme;
  let gone = false;
  let glMap: { setStyle: (style: Json) => void } | null = null;
  map.on("unload", () => {
    gone = true;
  });

  const restyle = (target: { setStyle: (style: Json) => void }, next: TileScheme) => {
    loadStyle(next)
      .then((style) => {
        if (!gone && current === next) target.setStyle(style);
      })
      .catch((err) => console.warn("basemap style unavailable", err));
  };

  const start = async () => {
    if (!hasWebGL()) return;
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
      if (gone || !map.getPane("tilePane")) return;
      const gl = maplibreGL({ style, attributionControl: false }).addTo(map).getMaplibreMap();
      glMap = gl;
      if (current !== first) restyle(gl, current); // toggled while loading
    });
  };
  start().catch((err) => console.warn("basemap unavailable", err));

  return {
    setScheme: (next) => {
      if (next === current) return;
      current = next;
      if (glMap) restyle(glMap, next);
    },
  };
}
