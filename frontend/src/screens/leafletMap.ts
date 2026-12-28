// Leaflet glue for the location Map, isolated from React so the screen stays
// testable (tests mock this module). The basemap comes only from the server-side proxy
// (/api/tiles, drawn by basemap.ts), so the phone never talks to a map host. Markers are
// circle/polyline/circleMarker — no default icon images to 404 — and their colors
// live in CSS (the `loc-lf-*` classes) to keep tokens-only styling.

import L from "leaflet";
import "leaflet/dist/leaflet.css";
// Side-effect import: augments L with `heatLayer` (the gradient Heat view).
import "leaflet.heat";
import type { LocationFix, PlaceGeofence } from "../api/client";
import { DEFAULT_HOT_MINUTES, heatTrailPoints, minutesHeld } from "./heatTrail";
import { withinAccuracy } from "./locationFilter";
import { type TrailMetric, bucketColor, computeDwell, metricBucket } from "./trailMetric";

// Quantizing the color metric into a handful of buckets lets contiguous same-color
// stretches draw as ONE polyline, so a long window stays a few runs instead of one
// segment per fix — which keeps the redraws the slider triggers cheap.
const TRAIL_BUCKETS = 12;

export type MapMode = "live" | "trail" | "heat";

// The basemap scheme + URL helpers live in a side-effect-free module so the inline
// tool-views can share them (including the cache-bust token); re-exported here so
// existing `./leafletMap` importers keep working.
export { type TileScheme, readTileScheme, writeTileScheme } from "./tileScheme";
import { addBasemap } from "./basemap";
import { MAP_CREDIT, MAP_MAX_ZOOM, type TileScheme, readTileScheme } from "./tileScheme";

/** A person's current-location pin (the member map's switcher targets). Color is a
 * palette class (`loc-pin-c*`) so it stays tokens-only; the initial is drawn in the
 * teardrop. */
export interface MapPin {
  subjectId: string;
  lat: number;
  lon: number;
  label: string;
  colorClass: string;
  live: boolean;
  selected: boolean;
}

/** One of the owner's Tiles on the owner map: a square marker, its edge by state (heard
 * now, left behind, or old), and a dashed ring for how far off the sighting may be. */
export interface MapTile {
  id: string;
  name: string;
  lat: number;
  lon: number;
  accuracyM: number | null;
  state: "near" | "heard" | "left" | "old";
  selected: boolean;
}

// Close enough to be one spot on the map at any zoom the Location screen uses: the box's
// hearings share Home's center exactly, and two Tiles in one bag read a few meters apart.
export const TILE_STACK_M = 15;

/** The Tiles that can be drawn, grouped by spot, each group ordered by name. A Tile with
 * no position is left out: L.latLng(null) would throw deep in Leaflet and take the whole
 * screen down with it. */
export function groupTiles(tiles: MapTile[]): MapTile[][] {
  const groups: MapTile[][] = [];
  for (const t of tiles) {
    if (!Number.isFinite(t.lat) || !Number.isFinite(t.lon)) continue;
    const home = groups.find((g) => g[0] && metersApart(g[0], t) <= TILE_STACK_M);
    if (home) home.push(t);
    else groups.push([t]);
  }
  return groups.map((g) => [...g].sort((a, b) => a.name.localeCompare(b.name)));
}

const LIVELY: MapTile["state"][] = ["near", "heard", "left", "old"];

/** A shared square's edge: the most current state among its Tiles. */
export function liveliest(group: MapTile[]): MapTile["state"] {
  return LIVELY.find((s) => group.some((t) => t.state === s)) ?? "old";
}

function metersApart(a: { lat: number; lon: number }, b: { lat: number; lon: number }): number {
  const r = 6_371_000;
  const p1 = (a.lat * Math.PI) / 180;
  const p2 = (b.lat * Math.PI) / 180;
  const dp = p2 - p1;
  const dl = ((b.lon - a.lon) * Math.PI) / 180;
  const h = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
  return 2 * r * Math.asin(Math.sqrt(h));
}

export interface MapState {
  mode: MapMode;
  fixes: LocationFix[];
  places: PlaceGeofence[];
  // Per-point heat radius in px (the "spot size" the Heat control tunes).
  heatRadius: number;
  // Minutes in one spot that read as full red on the heat ramp (default 60).
  heatHotMinutes?: number;
  // Current-location pins (member map). Absent on the owner map — additive.
  pins?: MapPin[];
  // Which metric tints the trail (speed default).
  metric?: TrailMetric;
  // A tapped trail point to highlight + label (null = none).
  selected?: { lat: number; lon: number; label: string; color: string } | null;
  // Auto-fit the view to the data. Default true (the owner map). The member map
  // sets it false when focused on one person, so a redraw (live fix, mode/window
  // change) doesn't fight the centerOn / the user's pan.
  autoFit?: boolean;
  // Frame these points instead of all the data (a tapped stop or trip on the replay
  // screen). Absent or empty frames everything.
  fitTo?: { lat: number; lon: number }[] | null;
  // The owner's Tiles (the Location screen's Tiles filter). Absent draws none.
  tiles?: MapTile[];
}

export interface LocationMapHandle {
  update: (state: MapState) => void;
  // Recenter on a point (the member map's tap-a-person-to-center), keeping at least
  // a street-level zoom.
  centerOn: (lat: number, lon: number) => void;
  // Smoothly pan to a point at the CURRENT zoom — the focused person's map "follows"
  // them as live fixes move them, without the zoom jump of a recenter.
  follow: (lat: number, lon: number) => void;
  // Move only the selected point (the replay slider's dot), on its own layer, so a
  // drag does not rebuild the trail at every step.
  select: (sel: MapState["selected"]) => void;
  // Swap the basemap style in place (the light/dark tile toggle). Re-points the
  // existing tile layer, so overlays/markers stay put.
  setScheme: (scheme: TileScheme) => void;
  // Redraw only the heat with new dials (the Map sheet's sliders, live while dragged),
  // leaving the trail, places and view alone. Coalesced to one draw per frame.
  tuneHeat: (radius: number, hotMinutes: number) => void;
  destroy: () => void;
}

// The Tile tag (icons.tsx TagIcon's square cousin), inline because a divIcon is HTML.
const TILE_GLYPH =
  '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4.5" y="4.5" width="15" height="15" rx="3.8"/><circle cx="15.3" cy="8.7" r="1.3"/></svg>';

function escapeHtml(s: string): string {
  return s.replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] ?? c,
  );
}

/** Draw the trail as metric-tinted polylines: each segment's bucket is the average of
 * its endpoints' metric buckets, and contiguous same-bucket segments merge into one
 * polyline so a long window stays a few colored runs. The color is set inline
 * (per-segment data, not a static token) over the `loc-lf-trail-seg` class, which
 * carries only the width/caps. `dwell` (per-fix minutes) is used only by "timeplace". */
function drawMetricTrail(
  overlay: L.LayerGroup,
  kept: LocationFix[],
  track: L.LatLng[],
  metric: TrailMetric,
  dwell: number[],
  dwellMax: number,
): void {
  let run: L.LatLng[] = [];
  let runBucket = -1;
  const flush = () => {
    if (run.length > 1 && runBucket >= 0) {
      L.polyline(run, {
        className: "loc-lf-trail-seg",
        color: bucketColor(metric, runBucket, TRAIL_BUCKETS),
      }).addTo(overlay);
    }
  };
  for (let i = 0; i < track.length - 1; i++) {
    const a = track[i];
    const b = track[i + 1];
    const fa = kept[i];
    const fb = kept[i + 1];
    if (!a || !b || !fa || !fb) continue;
    const ba = metricBucket(metric, fa, dwell[i] ?? 0, dwellMax, TRAIL_BUCKETS);
    const bb = metricBucket(metric, fb, dwell[i + 1] ?? 0, dwellMax, TRAIL_BUCKETS);
    const bucket = Math.round((ba + bb) / 2);
    if (bucket === runBucket) {
      run.push(b);
    } else {
      flush();
      run = [a, b]; // start the new run at the shared vertex so there is no gap
      runBucket = bucket;
    }
  }
  flush();
}

/** How long the map's credit shows before it folds into its "i". */
export const CREDIT_SHOW_MS = 5000;

// OpenStreetMap's guideline wants the credit seen on load without a tap, and OpenFreeMap
// asks for it on the map; the owner wanted Leaflet's white bar gone (2026-12-23). So the
// credit shows as quiet text on load, folds to a small "i" a few seconds later, and a tap
// on the "i" opens it again.
function addQuietCredit(map: L.Map): void {
  const credit = L.control.attribution({ prefix: false, position: "bottomleft" });
  credit.addTo(map);
  credit.addAttribution(MAP_CREDIT);
  const box = credit.getContainer();
  if (!box) return;
  box.classList.add("lr-credit");
  box.setAttribute("role", "button");
  box.setAttribute("tabindex", "0");
  box.setAttribute("aria-label", `Map credit: ${MAP_CREDIT}`);
  box.setAttribute("aria-expanded", "true");
  const setFolded = (folded: boolean) => {
    box.classList.toggle("lr-credit-folded", folded);
    box.setAttribute("aria-expanded", String(!folded));
  };
  L.DomEvent.disableClickPropagation(box);
  const toggle = () => setFolded(!box.classList.contains("lr-credit-folded"));
  box.addEventListener("click", toggle);
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      toggle();
    }
  });
  const fold = setTimeout(() => setFolded(true), CREDIT_SHOW_MS);
  map.on("unload", () => clearTimeout(fold));
}

/** `onSelect` fires when a person pin is tapped (the switcher follows a map tap);
 * `onPointSelect` fires with the nearest fix when the trail is tapped, or with null
 * when empty map is tapped (so a tap off the trail deselects the inspected point). */
export function createLocationMap(
  container: HTMLElement,
  onSelect?: (subjectId: string) => void,
  onPointSelect?: (fix: LocationFix | null) => void,
  scheme: TileScheme = readTileScheme(),
  onTileSelect?: (tileId: string) => void,
): LocationMapHandle {
  // Zoom moves to the bottom-right so the floating control bar owns the top edge.
  const map = L.map(container, {
    attributionControl: false,
    zoomControl: false,
    maxZoom: MAP_MAX_ZOOM,
  }).setView([20, 0], 2);
  L.control.zoom({ position: "bottomright" }).addTo(map);
  addQuietCredit(map);
  // A tap on the basemap (not on the trail/pins — Leaflet doesn't bubble those to the
  // map) clears the inspected point.
  if (onPointSelect) map.on("click", () => onPointSelect(null));
  const basemap = addBasemap(map, scheme);
  let overlay = L.layerGroup().addTo(map);
  let pick = L.layerGroup().addTo(map);
  let lastPins: MapPin[] = [];
  // The data bounds last auto-fitted, so a redraw that doesn't change them leaves
  // the owner's manual zoom/pan untouched.
  let lastFit: L.LatLngBounds | null = null;

  // The map fills a flex container; Leaflet only re-measures on window resize, so
  // a tab switch or rotation that resizes the container would otherwise leave it
  // mis-sized (gray gutters). Re-measure whenever the container's box changes.
  const resize = new ResizeObserver(() => map.invalidateSize());
  resize.observe(container);

  function drawPick(sel: MapState["selected"], pins: MapPin[]): void {
    pick.remove();
    pick = L.layerGroup().addTo(map);
    if (!sel) return;
    // When the selected point IS the person's current position, its teardrop pin
    // already marks the spot — so skip the redundant ringed dot and lift the callout
    // clear of the pin head (38px tall) instead of sitting on top of its label.
    const onPin = pins.some(
      (p) => Math.abs(p.lat - sel.lat) < 1e-6 && Math.abs(p.lon - sel.lon) < 1e-6,
    );
    L.circleMarker(L.latLng(sel.lat, sel.lon), {
      radius: onPin ? 0 : 7,
      color: sel.color,
      weight: onPin ? 0 : 3,
      fillColor: "#0e0f11",
      fillOpacity: onPin ? 0 : 1,
      opacity: onPin ? 0 : 1,
      className: "loc-lf-pick",
    })
      .bindTooltip(sel.label, {
        permanent: true,
        direction: "top",
        offset: onPin ? [0, -42] : [0, -8],
        className: "loc-lf-pick-tip",
      })
      .addTo(pick);
  }

  // The heat layer's inputs, kept so a zoom can rebuild it; null when heat is off.
  let heatSource: {
    track: { lat: number; lon: number }[];
    held: number[];
    radius: number;
    hotMinutes: number;
  } | null = null;
  let heat: L.Layer | null = null;

  // A gradient heat layer. Movement shapes it: traveled segments are filled
  // point-to-point into a ribbon, while parked spots stay round (see heatTrailPoints).
  // Each fix weighs the minutes it stands for (heatTrail.minutesHeld), so the ramp is
  // time spent: a parked hour runs hot and a drive past stays cool however many quick
  // fixes it sent. `hotMinutes` is how much time in one spot reads as full red.
  function drawHeat(): void {
    heat?.remove();
    heat = null;
    const src = heatSource;
    const first = src?.track[0];
    if (!src || !first) return;
    const zoom = map.getZoom();
    const metersPerPixel =
      (40_075_016.686 * Math.cos((first.lat * Math.PI) / 180)) / 2 ** (zoom + 8);
    const pts = heatTrailPoints(src.track, src.held, src.radius * metersPerPixel * 0.5);
    heat = L.heatLayer(pts, {
      radius: src.radius,
      blur: Math.round(src.radius * 0.6),
      max: src.hotMinutes,
      maxZoom: zoom,
      // Leaflet.heat floors every point at this alpha, and a drive's ribbon overlaps
      // dozens of them: a high floor stacked them into red no matter the minutes.
      minOpacity: 0.05,
    }).addTo(overlay);
    pinHeat(heat);
  }
  map.on("zoomend", drawHeat);

  // Leaflet.heat redraws only when a move ends, and scales itself only for an animated
  // zoom, so under a pinch the basemap (which redraws every frame) slid out from under
  // the heat. Pin the heat's canvas to the spot and zoom it was drawn at, and move and
  // scale it on every zoom frame like Leaflet's own overlays; the rebuild on zoomend
  // then redraws it sharp.
  function pinHeat(layer: L.Layer): void {
    const canvas = (layer as unknown as { _canvas?: HTMLCanvasElement })._canvas;
    if (!canvas) return;
    canvas.style.transformOrigin = "0 0";
    const anchor = { at: map.containerPointToLatLng([0, 0]), zoom: map.getZoom() };
    // A finished pan redraws the heat for the new view (Leaflet.heat's own `moveend`,
    // which runs first), so the pin moves with it.
    const onMoveEnd = () => {
      anchor.at = map.containerPointToLatLng([0, 0]);
      anchor.zoom = map.getZoom();
    };
    const place = (zoom: number, at: L.Point) => {
      L.DomUtil.setTransform(canvas, at, map.getZoomScale(zoom, anchor.zoom));
    };
    const onZoom = () => {
      // An animated zoom is placed by `zoomanim` below, at its target.
      if ((map as unknown as { _animatingZoom?: boolean })._animatingZoom) return;
      place(map.getZoom(), map.latLngToLayerPoint(anchor.at));
    };
    const onZoomAnim = (e: L.ZoomAnimEvent) => {
      const next = (
        map as unknown as {
          _latLngToNewLayerPoint: (ll: L.LatLng, zoom: number, center: L.LatLng) => L.Point;
        }
      )._latLngToNewLayerPoint(anchor.at, e.zoom, e.center);
      place(e.zoom, next);
    };
    // Its own zoom animation scales about the canvas middle, which this replaces.
    const own = layer as unknown as { _animateZoom?: (e: L.ZoomAnimEvent) => void };
    if (own._animateZoom) map.off("zoomanim", own._animateZoom, layer);
    map.on("zoom", onZoom);
    map.on("zoomanim", onZoomAnim);
    map.on("moveend", onMoveEnd);
    layer.on("remove", () => {
      map.off("zoom", onZoom);
      map.off("zoomanim", onZoomAnim);
      map.off("moveend", onMoveEnd);
    });
  }
  let heatFrame = 0;

  function update(state: MapState): void {
    // Whatever a dial left waiting is drawn by this rebuild, or is moot.
    cancelAnimationFrame(heatFrame);
    heatFrame = 0;
    overlay.remove();
    overlay = L.layerGroup().addTo(map);
    heatSource = null;
    heat = null;
    // Drop low-accuracy fixes so jittery indoor GPS doesn't smear the trail into a
    // star-burst (matches the backend geofence accuracy gate). Keep the fixes (not just
    // the coordinates) so the trail can tint each segment by its speed.
    const kept = withinAccuracy(state.fixes);
    const track = kept.map((f) => L.latLng(f.latitude, f.longitude));
    const bounds: L.LatLng[] = [...track];

    for (const place of state.places) {
      if (place.center && place.radius_m !== null) {
        const c = L.latLng(place.center.lat, place.center.lon);
        L.circle(c, { radius: place.radius_m, className: "loc-lf-fence" })
          .bindTooltip(place.name)
          .addTo(overlay);
        bounds.push(c);
      } else if (place.polygon && place.polygon.length > 0) {
        const ring = place.polygon.map((p) => L.latLng(p.lat, p.lon));
        L.polygon(ring, { className: "loc-lf-fence" }).bindTooltip(place.name).addTo(overlay);
        bounds.push(...ring);
      }
    }

    // Current-location pins (member map): a colored teardrop per visible person.
    for (const pin of state.pins ?? []) {
      const c = L.latLng(pin.lat, pin.lon);
      const cls = [
        "loc-pin",
        pin.colorClass,
        pin.live ? "is-live" : "is-stale",
        pin.selected ? "is-sel" : "",
      ].join(" ");
      const icon = L.divIcon({
        className: "loc-pin-wrap",
        html: `<div class="${cls}"><span class="loc-pin-head"><b>${escapeHtml(
          (pin.label[0] ?? "?").toUpperCase(),
        )}</b></span></div>`,
        iconSize: [30, 38],
        iconAnchor: [15, 38],
      });
      const marker = L.marker(c, { icon, title: pin.label }).addTo(overlay);
      if (onSelect) marker.on("click", () => onSelect(pin.subjectId));
      bounds.push(c);
    }

    // Tiles frame the map only when nothing else is shown: beside a day, a Tile's
    // minute-by-minute re-read would otherwise re-fit away the owner's pan and zoom.
    const tileSpots: L.LatLng[] = [];
    // Tiles heard at one spot (every box hearing lands on Home's center) share one square
    // with every name listed beside it, so none hides under another (owner, 2026-12-28).
    for (const group of groupTiles(state.tiles ?? [])) {
      const lead = group[0];
      if (!lead) continue;
      const c = L.latLng(lead.lat, lead.lon);
      const chosen = group.find((t) => t.selected);
      if (chosen?.accuracyM) {
        L.circle(L.latLng(chosen.lat, chosen.lon), {
          radius: chosen.accuracyM,
          className: `loc-lf-tile-ring is-${chosen.state}`,
        }).addTo(overlay);
      }
      const names = group
        .map(
          (t) =>
            `<span class="loc-tile-name${t.selected ? " is-sel" : ""}" data-tile="${escapeHtml(t.id)}">${escapeHtml(t.name)}</span>`,
        )
        .join("");
      const count = group.length > 1 ? `<b class="loc-tile-count">${group.length}</b>` : "";
      const icon = L.divIcon({
        className: "loc-tile-wrap",
        html: `<div class="loc-tile is-${liveliest(group)}${chosen ? " is-sel" : ""}">${TILE_GLYPH}${count}</div><span class="loc-tile-names">${names}</span>`,
        iconSize: [28, 28],
        iconAnchor: [14, 14],
      });
      const marker = L.marker(c, {
        icon,
        title: group.map((t) => t.name).join(", "),
        zIndexOffset: chosen ? 1000 : 500,
        bubblingMouseEvents: false,
      }).addTo(overlay);
      if (onTileSelect) {
        marker.on("click", (e) => {
          // A tapped name picks that Tile; the square toggles the picked one, else picks
          // the first of the group.
          const target = (e as L.LeafletMouseEvent).originalEvent?.target;
          const named =
            target instanceof Element
              ? target.closest<HTMLElement>("[data-tile]")?.dataset.tile
              : undefined;
          onTileSelect(named ?? chosen?.id ?? lead.id);
        });
      }
      tileSpots.push(c);
    }

    if (bounds.length === 0) bounds.push(...tileSpots);

    const first = track[0];
    const last = track[track.length - 1];
    if (state.mode === "trail" && first && last) {
      const metric = state.metric ?? "speed";
      // "Time at place" needs each fix's dwell minutes; the other metrics ignore it.
      const { dwell, max } = metric === "timeplace" ? computeDwell(kept) : { dwell: [], max: 0 };
      if (track.length > 1) drawMetricTrail(overlay, kept, track, metric, dwell, max);
      L.circleMarker(first, { radius: 5, className: "loc-lf-start" }).addTo(overlay);
      L.circleMarker(last, { radius: 5, className: "loc-lf-end" }).addTo(overlay);
      // An invisible fat hit-line so a tap anywhere on the path selects the nearest
      // fix (the color ramp's narrow segments are hard to hit directly).
      if (onPointSelect && track.length > 1) {
        const hit = L.polyline(track, {
          className: "loc-lf-hit",
          color: "#000",
          opacity: 0,
          weight: 22,
          // A path bubbles its click to the map by default; that would also fire the
          // basemap's "deselect" handler and cancel the pick. Keep it on the line.
          bubblingMouseEvents: false,
        });
        hit.on("click", (e) => {
          const ll = (e as L.LeafletMouseEvent).latlng;
          let best: LocationFix | undefined;
          let bd = Number.POSITIVE_INFINITY;
          for (let i = 0; i < kept.length; i++) {
            const t = track[i];
            const f = kept[i];
            if (!t || !f) continue;
            const d = map.distance(ll, t);
            if (d < bd) {
              bd = d;
              best = f;
            }
          }
          if (best) onPointSelect(best);
        });
        hit.addTo(overlay);
      }
    } else if (state.mode === "heat" && track.length > 0) {
      // Built for the zoom it is seen at, and rebuilt on every zoom (below): the
      // ribbon spacing is in meters per screen pixel, and Leaflet.heat fades points by
      // how far the map sits below `maxZoom`.
      heatSource = {
        track: track.map((ll) => ({ lat: ll.lat, lon: ll.lng })),
        held: minutesHeld(kept.map((f) => Date.parse(f.captured_at))),
        radius: state.heatRadius,
        hotMinutes: state.heatHotMinutes ?? DEFAULT_HOT_MINUTES,
      };
      drawHeat();
    } else if (state.mode === "live" && last) {
      // `last` is the newest fix that passed the accuracy gate — a wide-radius
      // latest fix is intentionally not shown as "latest" (trustworthy fixes only).
      L.circleMarker(last, { radius: 7, className: "loc-lf-live" })
        .bindTooltip("latest")
        .addTo(overlay);
    }

    // The tapped/scrubbed trail point: a permanent callout ("J: 35 mph"), tinted by
    // the active metric. Not added to `bounds` — selecting must not re-frame.
    lastPins = state.pins ?? [];
    drawPick(state.selected ?? null, lastPins);

    if (bounds.length > 0 && (state.autoFit ?? true)) {
      // Auto-fit only when the framed area actually changes (new device, range,
      // or fixes). A redraw from a control tweak — the heat spot-size slider, a
      // mode switch — must keep the owner's current zoom/pan.
      const focus = state.fitTo?.map((p) => L.latLng(p.lat, p.lon)) ?? [];
      const next = L.latLngBounds(focus.length > 0 ? focus : bounds).pad(0.2);
      if (!lastFit || !lastFit.equals(next)) {
        // The map's height follows the content under it, which this same update may have
        // just changed; measure now so the frame isn't fitted to the old height.
        map.invalidateSize();
        map.fitBounds(next, { maxZoom: 16 });
        lastFit = next;
      }
    }
  }

  return {
    update,
    centerOn: (lat, lon) => {
      map.setView([lat, lon], Math.max(map.getZoom(), 15), { animate: true });
      lastFit = null; // a manual recenter; a later autoFit (Everyone) should re-fit
    },
    follow: (lat, lon) => {
      // Pan at the current zoom; skip the work when they're already ~centered so GPS
      // jitter doesn't nudge the view every fix.
      const c = map.getCenter();
      if (Math.abs(c.lat - lat) < 1e-5 && Math.abs(c.lng - lon) < 1e-5) return;
      map.panTo([lat, lon], { animate: true, duration: 0.6 });
      lastFit = null;
    },
    select: (sel) => drawPick(sel, lastPins),
    tuneHeat: (radius, hotMinutes) => {
      const src = heatSource;
      if (!src || (src.radius === radius && src.hotMinutes === hotMinutes)) return;
      heatSource = { ...src, radius, hotMinutes };
      if (heatFrame) return;
      heatFrame = requestAnimationFrame(() => {
        heatFrame = 0;
        drawHeat();
      });
    },
    setScheme: (next) => basemap.setScheme(next),
    destroy: () => {
      cancelAnimationFrame(heatFrame);
      resize.disconnect();
      map.remove();
    },
  };
}

export interface LatLon {
  lat: number;
  lon: number;
}

export interface PinMapHandle {
  /** Move the pin (and the view) to a spot picked outside the map, such as "where I am". */
  moveTo: (at: LatLon) => void;
  setRadius: (m: number) => void;
  destroy: () => void;
}

/** The place editor's map (owner 2026-12-24: "drag a pin, I'm not supposed to be putting in
 * GPS coordinates"): a pin to drag, or a tap to drop it, with the place's circle around it. */
export function createPinMap(
  container: HTMLElement,
  start: LatLon | null,
  radiusM: number,
  onMove: (at: LatLon) => void,
  scheme: TileScheme = readTileScheme(),
): PinMapHandle {
  const map = L.map(container, {
    attributionControl: false,
    zoomControl: false,
    maxZoom: MAP_MAX_ZOOM,
  });
  addBasemap(map, scheme);
  addQuietCredit(map);
  const icon = L.divIcon({ className: "loc-lf-dragpin", iconSize: [28, 28], iconAnchor: [14, 14] });
  let pin: L.Marker | null = null;
  let circle: L.Circle | null = null;
  let radius = radiusM;

  const place = (at: LatLon, pan: boolean) => {
    const c = L.latLng(at.lat, at.lon);
    if (!pin) {
      pin = L.marker(c, { icon, draggable: true, keyboard: false }).addTo(map);
      circle = L.circle(c, { radius, className: "loc-lf-fence", interactive: false }).addTo(map);
      pin.on("drag", () => {
        const p = pin?.getLatLng();
        if (p) circle?.setLatLng(p);
      });
      pin.on("dragend", () => {
        const p = pin?.getLatLng();
        if (p) onMove({ lat: p.lat, lon: p.lng });
      });
    } else {
      pin.setLatLng(c);
      circle?.setLatLng(c);
    }
    if (pan) map.setView(c, Math.max(map.getZoom() || 0, 16));
  };

  if (start) place(start, true);
  else map.setView([20, 0], 2);
  // A tap drops the pin there: the quick way on a phone, where a small drag is fiddly.
  map.on("click", (e: L.LeafletMouseEvent) => {
    place({ lat: e.latlng.lat, lon: e.latlng.lng }, false);
    onMove({ lat: e.latlng.lat, lon: e.latlng.lng });
  });
  const resize = new ResizeObserver(() => map.invalidateSize());
  resize.observe(container);

  return {
    moveTo: (at) => place(at, true),
    setRadius: (m) => {
      radius = m;
      circle?.setRadius(m);
    },
    destroy: () => {
      resize.disconnect();
      map.remove();
    },
  };
}
