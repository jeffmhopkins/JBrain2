// The owner's location screen: replay a day (docs/mocks/location-redesign/c-day-replay.html,
// the owner's pick of 2026-12-22). Day / Week / Month across the top with the sharing chip;
// the map under it with nothing laid over it but one solid button; then, for a day, a
// slider across the day's place band that moves a dot along the trail, and the day's stops
// and trips. Week and Month swap the trail for the heat map and where the time went.
//
// The phone is the JBrain Android app. It pairs in Device settings -> Phones & watch, so this screen no
// longer mints pairing codes; older trackers fold into one row of the sharing sheet, to replay
// one. Renaming, revoking and deleting a tracker, and the map style, are in Device settings
// (owner 2026-12-24: settings there, using a thing here).
// Owner-eyes only, and the location domain stays on --steel.

import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import {
  type AddressGuess,
  type DeviceAppReport,
  type DeviceSummary,
  type LocationFix,
  type LocationSharing,
  type LocationVisit,
  type PlaceGeofence,
  type SharingState,
  type TileTracker,
  api,
} from "../api/client";
import { PickOne } from "../components/PickOne";
import { SettingSlider } from "../components/SettingsControls";
import { Sheet } from "../components/Sheet";
import {
  AlertTriangleIcon,
  CalendarIcon,
  CheckIcon,
  ChevronRightIcon,
  ChevronUpIcon,
  LayersIcon,
  PinIcon,
  SmartphoneIcon,
} from "../components/icons";
import {
  PlaceEditor,
  type PlaceNoteInput,
  PlacesSheet,
  defaultFilePlaceNote,
} from "./LocationPlaces";
import { ShowFilters, TileCard, TileList, toMapTiles } from "./LocationTiles";
import { type Band, TimeBar, dayLabel } from "./LocationTimeBar";
import { DEFAULT_HOT_MINUTES } from "./heatTrail";
import {
  type LatLon,
  type LocationMapHandle,
  type MapTile,
  type TileScheme,
  createLocationMap,
  readTileScheme,
} from "./leafletMap";
import {
  type Stay,
  type Visit,
  colorSlots,
  computeVisits,
  dayWindow,
  fromApi,
  isDrive,
  placeContaining,
  positionAt,
  stayName,
  summarize,
  visitAt,
} from "./locationVisits";
import { MAP_CREDIT } from "./tileScheme";

export interface LocationDeps {
  listDevices: () => Promise<DeviceSummary[]>;
  listPlaces: () => Promise<PlaceGeofence[]>;
  listFixes: (subjectId: string, since: string, until: string) => Promise<LocationFix[]>;
  listVisits: (since: string, until: string) => Promise<LocationVisit[] | null>;
  getSharing: () => Promise<LocationSharing | null>;
  /** The owner's linked Tiles; empty hides the Tiles filter. */
  listTiles: () => Promise<TileTracker[]>;
  setSharing: (state: SharingState, until: string | null) => Promise<LocationSharing>;
  filePlaceNote: (place: PlaceNoteInput) => Promise<void>;
  reverseGeocode: (lat: number, lon: number) => Promise<string | null>;
  /** The street address nearest the place editor's pin, as a guess. */
  addressGuess: (lat: number, lon: number) => Promise<AddressGuess | null>;
  /** This device's own location (the browser's), or null when it won't say. */
  deviceLocation: () => Promise<LatLon | null>;
  /** The Android app's "start tracking" hook, or null outside the app (or in one too old). */
  appTracker: () => (() => void) | null;
  now: () => number;
}

declare global {
  interface Window {
    /** Set by the Android app (android PageBridge.kt): asks for location leave, then "all
     *  the time", starts the tracker, and has it re-read the sharing switch. */
    __jbrainTrackLocation?: (() => void) | undefined;
  }
}

/** The browser's own timeout doesn't count a permission prompt left open, so this one
 * does: past it, the phone's fix answers instead. */
const LOCATE_MS = 12_000;

function browserLocation(): Promise<LatLon | null> {
  const giveUp = new Promise<null>((resolve) => setTimeout(() => resolve(null), LOCATE_MS));
  return Promise.race([giveUp, askBrowser()]);
}

function askBrowser(): Promise<LatLon | null> {
  return new Promise((resolve) => {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      resolve(null);
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lon: p.coords.longitude }),
      () => resolve(null),
      { enableHighAccuracy: true, timeout: 10_000, maximumAge: 60_000 },
    );
  });
}

/** Read live, not once: the app can add the hook after this module loads. */
function liveAppTracker(): (() => void) | null {
  const f = typeof window === "undefined" ? undefined : window.__jbrainTrackLocation;
  return typeof f === "function" ? () => f() : null;
}

/** Ask the app to (re)start its tracker, best-effort: a throw inside the app's hook must
 * not undo the switch the owner just flipped. */
function nudgeTracker(d: LocationDeps): void {
  try {
    d.appTracker()?.();
  } catch {
    // The phone picks the switch up again on its next answer from the box or on reopen.
  }
}

const LIVE: LocationDeps = {
  listDevices: api.listLocationDevices,
  listPlaces: api.listLocationPlaces,
  listFixes: api.listLocationFixes,
  listVisits: api.listLocationVisits,
  getSharing: api.getLocationSharing,
  listTiles: api.listTiles,
  setSharing: api.setLocationSharing,
  filePlaceNote: defaultFilePlaceNote,
  reverseGeocode: api.reverseGeocode,
  addressGuess: api.addressGuess,
  appTracker: liveAppTracker,
  deviceLocation: browserLocation,
  now: () => Date.now(),
};

// Tiles are re-read this often while shown, so "Right here" doesn't outlive the signal.
export const TILE_POLL_MS = 60_000;
const SHOW_KEY = "jbrain.location.show";

interface Show {
  you: boolean;
  tiles: boolean;
}

export function readShow(): Show {
  try {
    const v = JSON.parse(localStorage.getItem(SHOW_KEY) ?? "null") as Partial<Show> | null;
    const you = v?.you !== false;
    const tiles = v?.tiles !== false;
    return you || tiles ? { you, tiles } : { you: true, tiles: true };
  } catch {
    return { you: true, tiles: true };
  }
}

type Span = "day" | "week" | "month";
const SPAN_LABEL: Record<Span, string> = { day: "Day", week: "Week", month: "Month" };
const SPAN_DAYS: Record<Exclude<Span, "day">, number> = { week: 7, month: 30 };

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const MI = 1609.344;
// Past this, a gap between fixes is "no signal" on the slider rather than a guess.
const NO_SIGNAL_MS = 20 * MINUTE;
/** How long after asking the app to track before re-reading its report: long enough for
 * the permission prompts and the phone's next report to the box. */
export const TRACK_RECHECK_MS = 15_000;
// Unnamed stops are looked up on the box's own geocoder, a few per view.
const GEOCODE_MAX = 8;

type Load<T> = { phase: "loading" } | { phase: "error" } | { phase: "done"; value: T };

interface Range {
  since: number;
  until: number;
}

// The fixes endpoint's page size. It returns oldest first, so a window that fills it is
// cut short at its newest end.
const FIX_PAGE = 20_000;
const NONE: never[] = [];

const heardLast = (a: DeviceSummary, b: DeviceSummary) =>
  new Date(b.last_seen ?? 0).getTime() - new Date(a.last_seen ?? 0).getTime();

/** The phone this screen follows: the app phone heard from last (one that has reported
 * before one that hasn't), else the tracker heard from last. */
export function pickDevice(devices: DeviceSummary[]): DeviceSummary | null {
  const live = devices.filter((d) => !d.revoked).sort(heardLast);
  const apps = live.filter((d) => d.source === "app");
  return (
    apps.find((d) => d.last_seen !== null) ??
    live.find((d) => d.last_seen !== null) ??
    apps[0] ??
    live[0] ??
    null
  );
}

export function LocationScreen({ deps }: { deps?: Partial<LocationDeps> }) {
  const d = useMemo(() => ({ ...LIVE, ...deps }), [deps]);

  const [span, setSpan] = useState<Span>("day");
  const [day, setDay] = useState<Date>(() => new Date(d.now()));
  const [meta, setMeta] = useState<Load<{ devices: DeviceSummary[]; places: PlaceGeofence[] }>>({
    phase: "loading",
  });
  const [data, setData] = useState<Load<{ fixes: LocationFix[]; visits: Visit[]; range: Range }>>({
    phase: "loading",
  });
  const [sharing, setSharing] = useState<LocationSharing | null>(null);
  const [scrub, setScrub] = useState<number | null>(null);
  const [sel, setSel] = useState<number | null>(null);
  const [names, setNames] = useState<Map<string, string>>(() => new Map());
  const [sheet, setSheet] = useState<"share" | "layers" | "places" | "trackers" | null>(null);
  const [editing, setEditing] = useState<PlaceGeofence | "new" | { stop: LatLon } | null>(null);
  // Picked in Device settings → This phone → Map style; read as the screen opens.
  const [tileScheme] = useState<TileScheme>(() => readTileScheme());
  const [showPlaces, setShowPlaces] = useState(true);
  // Trail or heat, picked in the Map sheet (owner 2026-12-24). Each span opens on its own
  // default (a day's trail, a week's heat) and keeps the owner's pick while it's shown.
  const [layer, setLayer] = useState<"trail" | "heat">("trail");
  const [heat, setHeat] = useState<HeatTuning>(readHeatTuning);
  // The dials move the heat live as they're dragged (owner 2026-12-25); they're saved
  // on release.
  // Saves the box hasn't shown yet (it reads the note first): without these a new place
  // only appeared after leaving and reopening the screen.
  const [waiting, setWaiting] = useState<Waiting[]>([]);
  // Bumped when a wait runs out, so an open list turns "Reading it…" into its late line.
  const [, setLateTick] = useState(0);
  // An older tracker picked from its sheet, to replay its history instead.
  const [followId, setFollowId] = useState<string | null>(null);
  // A tapped stop or trip stays framed while the slider moves through it.
  const [frame, setFrame] = useState<{ lat: number; lon: number }[] | null>(null);
  // Folding the stops down lets the map take the whole screen below the span bar.
  const [folded, setFolded] = useState(false);
  const foldFrom = useRef<number | null>(null);
  // Set when pointer-up already acted, so the click that may follow doesn't act twice.
  const foldDone = useRef(false);
  const geocoded = useRef(new Set<string>());
  const [tiles, setTiles] = useState<TileTracker[]>([]);
  const [show, setShowState] = useState<Show>(readShow);
  const [tileSel, setTileSel] = useState<string | null>(null);
  function setShow(next: Show): void {
    setShowState(next);
    localStorage.setItem(SHOW_KEY, JSON.stringify(next));
    if (!next.tiles) setTileSel(null);
    // A stop framed on a map that no longer shows the day would hide the Tiles.
    if (!next.you) {
      setSel(null);
      setFrame(null);
      setScrub(null);
    }
  }
  // With no Tile linked there is no filter, so You is always shown.
  const hasTiles = tiles.length > 0;
  const showYou = show.you || !hasTiles;
  const showTiles = show.tiles && hasTiles;

  useEffect(() => {
    let stale = false;
    Promise.all([d.listDevices(), d.listPlaces()])
      .then(([devices, places]) => {
        if (!stale) setMeta({ phase: "done", value: { devices, places } });
      })
      .catch(() => {
        if (!stale) setMeta({ phase: "error" });
      });
    // Tiles are optional too: none linked, an older box, or a failed read hides the filter.
    d.listTiles()
      .then((t) => {
        if (!stale) setTiles(t);
      })
      .catch(() => undefined);
    // The switch is optional: a box without it (or a failed read) just shows no chip.
    d.getSharing()
      .then((s) => {
        if (!stale) setSharing(s);
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
  }, [d]);

  useEffect(() => {
    if (!showTiles) return;
    let stale = false;
    const t = setInterval(() => {
      d.listTiles()
        .then((next) => {
          if (stale) return;
          setTiles(next);
          // A Tile gone from the list takes its card with it, so it can't reopen by itself.
          setTileSel((id) => (id && next.some((x) => x.id === id) ? id : null));
        })
        .catch(() => undefined);
    }, TILE_POLL_MS);
    return () => {
      stale = true;
      clearInterval(t);
    };
  }, [showTiles, d]);

  // Re-read only the places while a save is pending: a full reload would also re-fetch
  // the day and wipe the tapped stop and the scrubbed time every tick.
  const pending = waiting.some((w) => d.now() - w.filedAt < READ_WAIT_MS);
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(() => {
      d.listPlaces()
        .then((next) => {
          setMeta((m) =>
            m.phase === "done" && !samePlaces(m.value.places, next)
              ? { phase: "done", value: { ...m.value, places: next } }
              : m,
          );
          setWaiting((ws) => {
            const left = ws.filter((w) => !arrived(w, next));
            return left.length === ws.length ? ws : left;
          });
        })
        .catch(() => undefined);
      setLateTick((n) => n + 1);
    }, READ_POLL_MS);
    return () => clearInterval(t);
  }, [pending, d]);

  // After asking the app to track, the row steps aside until the phone's next report
  // is read back, so a stale "Stopped" doesn't sit beside "Your phone is recording".
  const [starting, setStarting] = useState(false);
  const recheck = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (recheck.current) clearTimeout(recheck.current);
    },
    [],
  );
  function startTracker(): void {
    nudgeTracker(d);
    if (d.appTracker() === null) return;
    setStarting(true);
    if (recheck.current) clearTimeout(recheck.current);
    recheck.current = setTimeout(() => {
      d.listDevices()
        .then((fresh) =>
          setMeta((m) =>
            m.phase === "done" ? { phase: "done", value: { ...m.value, devices: fresh } } : m,
          ),
        )
        .catch(() => undefined)
        .finally(() => setStarting(false));
    }, TRACK_RECHECK_MS);
  }

  const devices = meta.phase === "done" ? meta.value.devices : [];
  const places = meta.phase === "done" ? meta.value.places : [];
  // A held stop (Day) or place row (Week, Month) inside a saved place opens that place; any
  // other starts a new one with the pin on the stop.
  const saveStay = (stay: Stay) =>
    setEditing(
      placeContaining(stay.lat, stay.lon, places) ?? { stop: { lat: stay.lat, lon: stay.lon } },
    );
  const phone = pickDevice(devices);
  const followed = devices.find((x) => x.id === followId) ?? phone;
  const phoneId = followed?.id ?? null;
  // The box's visits are the owner's, not one tracker's: an older tracker's replay works
  // its stops out from its own fixes.
  const useBoxVisits = followed?.id === phone?.id;

  // A pause that runs out turns the chip back to Sharing without waiting for a render.
  const [tick, setTick] = useState(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: `tick` re-arms a pause longer than one timer can wait
  useEffect(() => {
    if (sharing?.state !== "paused" || !sharing.until) return;
    const wait = new Date(sharing.until).getTime() - d.now();
    if (wait <= 0) return;
    const timer = setTimeout(() => setTick((n) => n + 1), Math.min(wait + 500, 2 ** 31 - 1));
    return () => clearTimeout(timer);
  }, [sharing, d, tick]);

  const range: Range = useMemo(() => {
    const now = d.now();
    if (span === "day") return dayWindow(day, now);
    return { since: now - SPAN_DAYS[span] * DAY, until: now };
  }, [span, day, d]);

  const placesLoaded = meta.phase === "done" ? meta.value.places : null;
  useEffect(() => {
    if (!phoneId || !placesLoaded) return;
    let stale = false;
    setData({ phase: "loading" });
    setSel(null);
    setFrame(null);
    setScrub(null);
    const since = new Date(range.since).toISOString();
    const until = new Date(range.until).toISOString();
    const boxVisits = useBoxVisits ? d.listVisits(since, until).catch(() => null) : null;
    Promise.all([d.listFixes(phoneId, since, until), boxVisits])
      .then(([fixes, rows]) => {
        if (stale) return;
        const visits = rows ? fromApi(rows) : computeVisits(fixes, placesLoaded);
        setData({ phase: "done", value: { fixes, visits, range } });
      })
      .catch(() => {
        if (!stale) setData({ phase: "error" });
      });
    return () => {
      stale = true;
    };
  }, [phoneId, useBoxVisits, range, d, placesLoaded]);

  const visits: Visit[] = data.phase === "done" ? data.value.visits : NONE;
  const fixes: LocationFix[] = data.phase === "done" ? data.value.fixes : NONE;

  // Name a day's unnamed stops from the box's geocoder, best-effort and a few per load:
  // each stop is asked once, so a week of new street corners can't fan out into calls.
  useEffect(() => {
    if (span !== "day") return;
    const unnamed = visits
      .filter((v): v is Stay => v.kind === "stay" && v.name === null)
      .filter((s) => !geocoded.current.has(nameKey(s)))
      .slice(0, GEOCODE_MAX);
    if (unnamed.length === 0) return;
    for (const s of unnamed) geocoded.current.add(nameKey(s));
    // No stale guard: answers are keyed by stop, so one landing after the view moved on
    // still names that stop, and a stop asked once is never left unnamed.
    Promise.all(
      unnamed.map((s) =>
        d
          .reverseGeocode(s.lat, s.lon)
          .then((a) => [nameKey(s), a] as const)
          .catch(() => [nameKey(s), null] as const),
      ),
    ).then((found) => {
      setNames((prev) => {
        const next = new Map(prev);
        for (const [k, a] of found) next.set(k, a ?? "");
        return next;
      });
    });
  }, [visits, span, d]);

  const named = useMemo(
    () =>
      visits.map((v) =>
        v.kind === "stay" && v.name === null ? { ...v, name: names.get(nameKey(v)) || null } : v,
      ),
    [visits, names],
  );

  const scrubAt = scrub ?? range.until;
  const dot = useMemo(() => {
    // Week and Month show the heat map alone until the owner picks a time on the bar.
    const at = span === "day" || scrub !== null ? positionAt(fixes, scrubAt) : null;
    return at ? { ...at, label: clock(scrubAt), color: steel() } : null;
  }, [span, fixes, scrub, scrubAt]);
  const shownPlaces = showPlaces && showYou ? places : NONE;
  const pickedTile = showTiles ? (tiles.find((t) => t.id === tileSel) ?? null) : null;
  const mapTiles: MapTile[] = useMemo(
    () => (showTiles ? toMapTiles(tiles, places, tileSel, d.now()) : NONE),
    [showTiles, tiles, places, tileSel, d],
  );
  // Keyed on the spot to about 10 m, not the object: each minute's re-read is a new object,
  // and a new frame would undo the owner's pan and zoom.
  const pickedSpot = mapTiles.find((t) => t.id === pickedTile?.id) ?? null;
  const tileAt = pickedSpot ? `${pickedSpot.lat.toFixed(4)},${pickedSpot.lon.toFixed(4)}` : null;
  const tileFrame = useMemo(() => {
    if (!tileAt) return null;
    const [lat, lon] = tileAt.split(",").map(Number);
    return [{ lat: lat ?? 0, lon: lon ?? 0 }];
  }, [tileAt]);

  // The card sits under the day, often below the fold of a long one; bring it up on a pick.
  const tilesAt = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // "start", not "nearest": the sticky map covers the page's top, so a card under it reads
    // as in view to "nearest". A scroll margin the map's height keeps it clear of the map.
    const el = tilesAt.current;
    if (!tileSel || !el) return;
    const map = el.closest(".screen-body")?.querySelector<HTMLElement>(".lr-stick");
    el.style.scrollMarginTop = `${(map?.offsetHeight ?? 0) + 12}px`;
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    el.scrollIntoView?.({ block: "start", behavior: still ? "auto" : "smooth" });
  }, [tileSel]);

  function pickTile(id: string): void {
    if (tileSel === id) {
      setTileSel(null);
      return;
    }
    setTileSel(id);
    setSel(null);
    setFrame(null);
    if (folded) setFolded(false);
  }

  function pickVisit(i: number): void {
    if (sel === i) {
      setSel(null);
      setFrame(null);
      return;
    }
    const v = named[i];
    if (!v) return;
    setSel(i);
    setTileSel(null);
    setFrame(framePoints(v, fixes));
    setScrub(
      v.kind === "stay" ? Math.min(v.end, v.start + (v.end - v.start) / 2) : (v.start + v.end) / 2,
    );
  }

  if (meta.phase === "loading")
    return (
      <main className="screen-body lr">
        <p className="analysis-quiet">loading…</p>
      </main>
    );
  if (meta.phase === "error") {
    return (
      <main className="screen-body lr">
        <p className="analysis-quiet">couldn't load your location. Check the connection.</p>
      </main>
    );
  }

  function fold(next: boolean, el: HTMLElement) {
    if (next === folded) return;
    setFolded(next);
    // A folded page has nothing to scroll, so a page left scrolled down would hide the map.
    const page = el.closest(".screen-body");
    if (next && page) page.scrollTop = 0;
  }

  return (
    <main className={`screen-body lr${folded ? " lr-folded" : ""}`}>
      <div className="lr-top" hidden={!showYou}>
        <PickOne
          label="Span"
          className="lr-span"
          repick
          options={(Object.keys(SPAN_LABEL) as Span[]).map((s) => ({
            key: s,
            label: SPAN_LABEL[s],
          }))}
          value={span}
          onPick={(s) => {
            if (s !== span) setLayer(s === "day" ? "trail" : "heat");
            setSpan(s);
            if (s === "day") setDay(new Date(d.now()));
          }}
        />
        {sharing && (
          <SharingChip
            state={effectiveState(sharing, d.now())}
            trouble={phoneTrouble(phone)}
            onOpen={() => setSheet("share")}
          />
        )}
      </div>

      <div className="lr-stick">
        <div className="lr-map">
          <LeafletMap
            mode={layer}
            fixes={showYou ? fixes : NONE}
            places={shownPlaces}
            tileScheme={tileScheme}
            selected={showYou ? dot : null}
            fitTo={tileFrame ?? frame}
            heat={heat}
            tiles={mapTiles}
            onTile={pickTile}
          />
          <button
            type="button"
            className="lr-mbtn"
            aria-label="Map options"
            onClick={() => setSheet("layers")}
          >
            <LayersIcon size={20} />
          </button>
        </div>

        <button
          type="button"
          className="lr-fold"
          aria-label="Stops"
          aria-expanded={!folded}
          aria-controls="lr-below"
          // A tap toggles; a swipe goes the way the finger went, like a sheet's grabber. A
          // moved touch may never become a click, so a pointer is read on pointer-up and the
          // click is left to the keyboard and screen readers.
          onPointerDown={(e) => {
            // A right-click opens the context menu; only the main button folds.
            if (e.button !== 0) return;
            foldFrom.current = e.clientY;
            foldDone.current = false;
            e.currentTarget.setPointerCapture?.(e.pointerId);
          }}
          onPointerUp={(e) => {
            const from = foldFrom.current;
            foldFrom.current = null;
            if (from === null) return;
            const dy = e.clientY - from;
            foldDone.current = true;
            fold(Math.abs(dy) < 24 ? !folded : dy > 0, e.currentTarget);
          }}
          onPointerCancel={() => {
            foldFrom.current = null;
            foldDone.current = false;
          }}
          onClick={(e) => {
            const done = foldDone.current;
            foldDone.current = false;
            if (!done || e.detail === 0) fold(!folded, e.currentTarget);
          }}
        >
          <span className="sheet-handle" aria-hidden="true" />
          {folded && <ChevronUpIcon size={16} />}
        </button>
      </div>

      <div className="lr-below" id="lr-below" hidden={folded}>
        {showYou && (
          <>
            {followed && phone && followed.id !== phone.id && (
              <div className="lr-row lr-follow">
                <span className="lr-grow">Replaying {followed.label}</span>
                <button type="button" className="lr-btn" onClick={() => setFollowId(null)}>
                  Back to {phone.label}
                </button>
              </div>
            )}
            {fixes.length >= FIX_PAGE && (
              <p className="loc-sheet-note">
                Too many fixes for one view, so this stops at{" "}
                {new Date(fixes[fixes.length - 1]?.captured_at ?? range.until).toLocaleDateString()}
                .
              </p>
            )}
            {!followed ? (
              <p className="analysis-quiet">
                No phone is sending your location yet. Pair the JBrain app in Settings, Devices.
              </p>
            ) : data.phase === "loading" ? (
              <p className="analysis-quiet">loading…</p>
            ) : data.phase === "error" ? (
              <p className="analysis-quiet">couldn't load this range. Check the connection.</p>
            ) : span === "day" ? (
              <DayView
                day={day}
                now={d.now()}
                range={range}
                fixes={fixes}
                visits={named}
                scrub={scrubAt}
                sel={sel}
                onDay={(next) => setDay(next)}
                onScrub={(t) => {
                  setScrub(t);
                  setSel(null);
                }}
                onPick={pickVisit}
                onSaveStay={saveStay}
              />
            ) : (
              <SpanView
                span={span}
                visits={named}
                fixes={fixes}
                range={range}
                scrub={scrub}
                onScrub={(t) => {
                  setScrub(t);
                  setSel(null);
                }}
                onSaveStay={saveStay}
              />
            )}
          </>
        )}
        {/* Under the day (owner 2026-12-27): the timeline stays where it was, Tiles after it. */}
        <div ref={tilesAt} className="lt-at">
          {pickedTile ? (
            <TileCard
              tile={pickedTile}
              places={places}
              now={d.now()}
              onBack={() => setTileSel(null)}
            />
          ) : (
            showTiles && (
              <TileList
                tiles={tiles}
                places={places}
                now={d.now()}
                heading={showYou}
                onPick={pickTile}
              />
            )
          )}
        </div>
      </div>

      {sheet === "share" && sharing && (
        <SharingSheet
          sharing={sharing}
          now={d.now()}
          phone={phone}
          others={devices.filter((x) => x.id !== phone?.id).length}
          canTrack={d.appTracker() !== null}
          starting={starting}
          appPhones={devices.filter((x) => x.source === "app" && !x.revoked).length}
          onTrack={startTracker}
          onSet={async (state, until) => {
            setSharing(await d.setSharing(state, until));
            // A phone whose switch was off has stopped listening and waits to be told.
            if (state === "on") startTracker();
          }}
          onTrackers={() => setSheet("trackers")}
          onClose={() => setSheet(null)}
        />
      )}
      {sheet === "trackers" && (
        <TrackersSheet
          devices={devices.filter((x) => x.id !== phone?.id)}
          now={d.now()}
          onReplay={(id) => {
            setFollowId(id);
            setSheet(null);
          }}
          onClose={() => setSheet(null)}
        />
      )}
      {sheet === "layers" && (
        <Sheet title="Map" onClose={() => setSheet(null)}>
          {/* You and Tiles live here, not over the map (owner 2026-12-27). */}
          {hasTiles && (
            <ShowFilters
              you={showYou}
              tiles={showTiles}
              onYou={(on) => setShow({ you: on, tiles: showTiles })}
              onTiles={(on) => setShow({ you: showYou, tiles: on })}
            />
          )}
          {showYou && (
            <>
              <span className="lr-lab">Show</span>
              <PickOne
                label="Show"
                options={[
                  { key: "trail" as const, label: "Trail" },
                  { key: "heat" as const, label: "Heat map" },
                ]}
                value={layer}
                onPick={setLayer}
              />
              {layer === "heat" && (
                <HeatSliders heat={heat} onInput={setHeat} onCommit={writeHeatTuning} />
              )}
              <div className="lr-row lr-switch-row">
                <span className="lr-grow">Show saved places</span>
                <button
                  type="button"
                  role="switch"
                  aria-label="Show saved places"
                  aria-checked={showPlaces}
                  className={`settings-switch${showPlaces ? " on" : ""}`}
                  onClick={() => setShowPlaces(!showPlaces)}
                >
                  <span className="knob" />
                </button>
              </div>
            </>
          )}
          <button type="button" className="lr-btn lr-btn-row" onClick={() => setSheet("places")}>
            <PinIcon size={18} />
            <span className="lr-grow">Saved places</span>
            <span className="lr-dim">
              {places.length + waiting.filter((w) => w.editId === null).length}
            </span>
            <ChevronRightIcon size={18} />
          </button>
          <p className="lr-credit-line">Map data {MAP_CREDIT}</p>
        </Sheet>
      )}
      {sheet === "places" && (
        <PlacesSheet
          places={places}
          waiting={waiting
            .filter((w) => w.editId === null)
            .map((w) => ({ name: w.name, late: d.now() - w.filedAt >= READ_WAIT_MS }))}
          onClose={() => setSheet(null)}
          onEdit={(p) => {
            setSheet(null);
            setEditing(p);
          }}
        />
      )}
      {editing && (
        <PlaceEditor
          place={editing === "new" || "stop" in editing ? null : editing}
          start={editing !== "new" && "stop" in editing ? editing.stop : lastFixAt(fixes)}
          locate={() => locateMe(d, phoneId)}
          guessAddress={d.addressGuess}
          onClose={() => setEditing(null)}
          onFile={async (p) => {
            await d.filePlaceNote(p);
            const edited = editing !== "new" && !("stop" in editing) ? editing : null;
            const w: Waiting = {
              name: p.name,
              filedAt: d.now(),
              known: places.map((x) => x.place_entity_id),
              editId: edited?.place_entity_id ?? null,
              was: edited ? placeSig(edited) : "",
            };
            setWaiting((ws) => [...ws.filter((x) => !sameName(x.name, p.name)), w]);
          }}
        />
      )}
    </main>
  );
}

/** The newest fix on screen, where a new place's pin starts. */
function lastFixAt(fixes: LocationFix[]): LatLon | null {
  const f = fixes[fixes.length - 1];
  return f ? { lat: f.latitude, lon: f.longitude } : null;
}

/** Where the owner is now: this device's own location when it will say, else the phone's
 * newest fix from the last two hours. */
async function locateMe(d: LocationDeps, phoneId: string | null): Promise<LatLon | null> {
  const here = await d.deviceLocation().catch(() => null);
  if (here) return here;
  if (!phoneId) return null;
  const now = d.now();
  const recent = await d
    .listFixes(phoneId, new Date(now - 2 * 60 * MINUTE).toISOString(), new Date(now).toISOString())
    .catch(() => []);
  return lastFixAt(recent);
}

// --- Day ------------------------------------------------------------------

/** The place band under the time bar: each stop in its place's color, trips in gray. */
function bandsOf(visits: Visit[], slots: Map<string, number>): Band[] {
  return visits.map((v) => ({
    key: `${v.kind}-${v.start}`,
    start: v.start,
    end: v.end,
    className: v.kind === "stay" ? `lr-c${slots.get(stayName(v)) ?? 0}` : "lr-trip",
  }));
}

function DayView({
  day,
  now,
  range,
  fixes,
  visits,
  scrub,
  sel,
  onDay,
  onScrub,
  onPick,
  onSaveStay,
}: {
  day: Date;
  now: number;
  range: Range;
  fixes: LocationFix[];
  visits: Visit[];
  scrub: number;
  sel: number | null;
  onDay: (d: Date) => void;
  onScrub: (t: number) => void;
  onPick: (i: number) => void;
  onSaveStay: (stay: Stay) => void;
}) {
  const today = new Date(now);
  const strip = Array.from({ length: 7 }, (_, i) => {
    const x = new Date(today);
    x.setDate(today.getDate() - 6 + i);
    return x;
  });
  const isToday = sameDay(day, today);
  const dayStart = dayWindow(day, now).since;
  // The next local midnight, so a 23- or 25-hour day keeps its real length.
  const dayEnd = nextMidnight(dayStart);
  const slots = colorSlots(visits);
  const where = whereAt(visits, fixes, scrub);

  return (
    <>
      <fieldset className="lr-days" aria-label="Day">
        {strip.map((x) => {
          const on = sameDay(x, day);
          return (
            <button
              key={x.toDateString()}
              type="button"
              className={`lr-day${on ? " on" : ""}`}
              aria-pressed={on}
              onClick={() => onDay(x)}
            >
              <span>
                {sameDay(x, today) ? "Today" : x.toLocaleDateString([], { weekday: "short" })}
              </span>
              <b>{x.getDate()}</b>
            </button>
          );
        })}
        <label className="lr-day lr-day-pick" aria-label="Pick a date">
          <CalendarIcon size={18} />
          <input
            type="date"
            max={isoDate(today)}
            value={isoDate(day)}
            onChange={(e) => {
              const [y, m, dd] = e.target.value.split("-").map(Number);
              // A typed date can pass the picker's max; a day to come has nothing to show.
              if (y && m && dd) onDay(new Date(Math.min(new Date(y, m - 1, dd).getTime(), now)));
            }}
          />
        </label>
      </fieldset>

      {fixes.length === 0 ? (
        <p className="analysis-quiet">No fixes on this day.</p>
      ) : (
        <>
          <div className="lr-when" aria-live="polite">
            {clock(scrub)} · {where}
          </div>
          <TimeBar
            start={dayStart}
            end={dayEnd}
            limit={range.until}
            value={scrub}
            bands={bandsOf(visits, slots)}
            label="Time of day"
            valueText={`${clock(scrub)}, ${where}`}
            step={MINUTE}
            onChange={onScrub}
          />
          <div className="lr-visits">
            {visits.map((v, i) => (
              <VisitRow
                key={`${v.kind}-${v.start}`}
                v={v}
                first={i === 0}
                last={i === visits.length - 1}
                ongoing={isToday && i === visits.length - 1 && now - v.end < NO_SIGNAL_MS}
                dayStart={dayStart}
                on={sel === i}
                onPick={() => onPick(i)}
                onSave={onSaveStay}
              />
            ))}
          </div>
        </>
      )}
    </>
  );
}

function VisitRow({
  v,
  first,
  last,
  ongoing,
  dayStart,
  on,
  onPick,
  onSave,
}: {
  v: Visit;
  first: boolean;
  last: boolean;
  ongoing: boolean;
  dayStart: number;
  on: boolean;
  onPick: () => void;
  /** A long press on a stop: save it as a place. */
  onSave: (stay: Stay) => void;
}) {
  const press = useLongPress(() => {
    if (v.kind === "stay") onSave(v);
  });
  if (v.kind === "trip") {
    return (
      <button
        type="button"
        className={`lr-visit lr-visit-trip${on ? " on" : ""}`}
        aria-pressed={on}
        onClick={onPick}
      >
        <span className="lr-rail" aria-hidden="true">
          <i />
          <b />
          <i />
        </span>
        <span className="lr-vtext">
          {v.gap
            ? `No signal · ${duration(v.end - v.start)}`
            : `${isDrive(v) ? "Drive" : "Walk"} · ${miles(v.distanceM)} · ${duration(v.end - v.start)}`}
        </span>
      </button>
    );
  }
  const from = v.start <= dayStart ? "Since midnight" : clock(v.start);
  return (
    <button
      type="button"
      className={`lr-visit${on ? " on" : ""}${ongoing ? " now" : ""}`}
      aria-pressed={on}
      title="Press and hold to save it as a place"
      {...press.handlers}
      onClick={(e) => {
        // A keyboard press (detail 0) always picks; a click right after a hold doesn't.
        if (e.detail === 0 || !press.consumed()) onPick();
      }}
    >
      <span className="lr-rail" aria-hidden="true">
        <i style={first ? { visibility: "hidden" } : undefined} />
        <b />
        <i style={last ? { visibility: "hidden" } : undefined} />
      </span>
      <span className="lr-vtext">
        <span className="lr-vname">{stayName(v)}</span>
        <span className="lr-vtime">
          {from} – {ongoing ? "now" : clock(v.end)}
        </span>
      </span>
      <span className="lr-vdur">{duration(v.end - v.start)}</span>
    </button>
  );
}

/** The finger is still down while a held stop's sheet opens; the click its lift makes would
 * land on the sheet's backdrop (iOS hit-tests at the lift) and close it again. So the one
 * click after a hold is dropped, and a stray listener can't outlive a moment. */
function swallowNextClick(): void {
  const swallow = (e: MouseEvent) => {
    e.stopPropagation();
    e.preventDefault();
    document.removeEventListener("click", swallow, true);
  };
  document.addEventListener("click", swallow, true);
  setTimeout(() => document.removeEventListener("click", swallow, true), 600);
}

/** A place save the box hasn't shown yet. */
interface Waiting {
  name: string;
  filedAt: number;
  /** The places listed when it was saved, so a new one shows up under any name. */
  known: string[];
  /** For an edit: which place, and its shape before the save. */
  editId: string | null;
  was: string;
}

function placeSig(p: PlaceGeofence): string {
  return JSON.stringify([p.name, p.enabled, p.center, p.radius_m, p.polygon]);
}

function samePlaces(a: PlaceGeofence[], b: PlaceGeofence[]): boolean {
  return a.length === b.length && a.every((p, i) => b[i] && placeSig(p) === placeSig(b[i]));
}

function normName(n: string): string {
  return n
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}

function sameName(a: string, b: string): boolean {
  return normName(a) === normName(b);
}

/** Whether the box now shows this save. An edit lands when that place's shape changes; a
 * new place when any place appears that wasn't there before (the box may trim the typed
 * name, "Hangar. X" to "Hangar") or one under the same name does. */
function arrived(w: Waiting, places: PlaceGeofence[]): boolean {
  if (w.editId !== null) {
    const p = places.find((x) => x.place_entity_id === w.editId);
    return !p || placeSig(p) !== w.was;
  }
  return places.some((p) => !w.known.includes(p.place_entity_id) || sameName(p.name, w.name));
}

/** How often, and for how long, the places list is re-read after a save. */
const READ_POLL_MS = 15_000;
const READ_WAIT_MS = 5 * 60_000;

/** How long a press is held before it counts as a long press. */
const LONG_PRESS_MS = 500;

/** A press held still for LONG_PRESS_MS (or a right-click / the system's long-press menu)
 * runs `onLong`, and the click that follows it is swallowed. */
function useLongPress(onLong: () => void) {
  const cb = useRef(onLong);
  cb.current = onLong;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const start = useRef<{ x: number; y: number } | null>(null);
  const fired = useRef(false);
  const cancel = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    start.current = null;
  };
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  const fire = (fromHold: boolean) => {
    cancel();
    fired.current = true;
    if (fromHold) swallowNextClick();
    cb.current();
  };
  return {
    consumed: () => {
      const was = fired.current;
      fired.current = false;
      return was;
    },
    handlers: {
      onPointerDown: (e: React.PointerEvent) => {
        if (e.pointerType === "mouse" && e.button !== 0) return;
        fired.current = false;
        start.current = { x: e.clientX, y: e.clientY };
        timer.current = setTimeout(() => fire(true), LONG_PRESS_MS);
      },
      onPointerMove: (e: React.PointerEvent) => {
        const s = start.current;
        // A finger that moves is scrolling the list, not holding a stop.
        if (s && Math.hypot(e.clientX - s.x, e.clientY - s.y) > 10) cancel();
      },
      onPointerUp: cancel,
      onPointerCancel: cancel,
      onPointerLeave: cancel,
      onContextMenu: (e: React.MouseEvent) => {
        e.preventDefault();
        if (!fired.current) fire(false);
      },
    },
  };
}

// --- Week / Month ---------------------------------------------------------

function SpanView({
  span,
  visits,
  fixes,
  range,
  scrub,
  onScrub,
  onSaveStay,
}: {
  span: Span;
  visits: Visit[];
  fixes: LocationFix[];
  range: Range;
  /** The picked time, or null before the owner touches the bar (no dot on the heat map). */
  scrub: number | null;
  onScrub: (t: number) => void;
  /** A long press on a place's row: save or edit it, as a held stop does in Day. */
  onSaveStay: (stay: Stay) => void;
}) {
  const s = summarize(visits, range.since, range.until);
  const longest = longestStays(visits, range.since, range.until);
  const top = s.places.slice(0, 8);
  const max = top[0]?.hours ?? 1;
  const slots = colorSlots(visits);
  if (visits.length === 0) {
    return (
      <p className="analysis-quiet">No stops in the last {span === "week" ? "7" : "30"} days.</p>
    );
  }
  const at = scrub ?? range.until;
  const where = whereAt(visits, fixes, at);
  const when = `${dayLabel(new Date(at))} ${clock(at)}`;
  return (
    <>
      <div className="lr-when" aria-live="polite">
        {scrub === null ? "Drag through the range to see where you were" : `${when} · ${where}`}
      </div>
      <TimeBar
        start={range.since}
        end={range.until}
        limit={range.until}
        value={at}
        bands={bandsOf(visits, slots)}
        label="Time in range"
        valueText={`${when}, ${where}`}
        step={15 * MINUTE}
        onChange={onScrub}
      />
      <div className="lr-stats">
        <div>
          <span>Nights home</span>
          <b>
            {s.nightsHome} of {s.nights}
          </b>
        </div>
        <div>
          <span>Places</span>
          <b>{s.places.length}</b>
        </div>
        <div>
          <span>Driven</span>
          <b>{miles(s.drivenM)}</b>
        </div>
      </div>
      <span className="lr-lab">Where the time went</span>
      <div className="lr-bars">
        {top.map((p) => (
          <BarRow
            key={p.name}
            name={p.name}
            hours={p.hours}
            share={p.hours / max}
            slot={slots.get(p.name) ?? 0}
            stay={longest.get(p.name) ?? null}
            onSave={onSaveStay}
          />
        ))}
      </div>
      <div className="lr-legend" aria-hidden="true">
        Map: less
        <span className="lr-ramp" />
        more time
      </div>
    </>
  );
}

/** Per place name, its longest stop in the range: a row stands for every stop under that
 * name, and the longest one is where the place most likely is (an unnamed town can cover
 * several spots). */
function longestStays(visits: Visit[], since: number, until: number): Map<string, Stay> {
  const best = new Map<string, { stay: Stay; ms: number }>();
  for (const v of visits) {
    if (v.kind !== "stay") continue;
    const ms = Math.min(v.end, until) - Math.max(v.start, since);
    const name = stayName(v);
    const had = best.get(name);
    if (ms > 0 && (!had || ms > had.ms)) best.set(name, { stay: v, ms });
  }
  return new Map([...best].map(([n, b]) => [n, b.stay]));
}

function BarRow({
  name,
  hours: h,
  share,
  slot,
  stay,
  onSave,
}: {
  name: string;
  hours: number;
  share: number;
  slot: number;
  stay: Stay | null;
  onSave: (stay: Stay) => void;
}) {
  const press = useLongPress(() => {
    if (stay) onSave(stay);
  });
  return (
    <button
      type="button"
      className="lr-bar"
      title="Press and hold to save or edit this place"
      {...press.handlers}
      onClick={(e) => {
        // Nothing to pick in a range, so a keyboard press (detail 0) stands in for the hold.
        if (e.detail === 0 && stay) onSave(stay);
        press.consumed();
      }}
    >
      <span className="lr-bar-name">{name}</span>
      <span className="lr-bar-track">
        <i className={`lr-c${slot}`} style={{ width: `${share * 100}%` }} />
      </span>
      <span className="lr-bar-h">{hours(h)}</span>
    </button>
  );
}

// --- Sharing --------------------------------------------------------------

const CHIP_LABEL: Record<SharingState, string> = { on: "Sharing", paused: "Paused", off: "Off" };

/** Why a phone set to share isn't really reaching the box, or null. The owner, 2026-12-23: the
 * chip read a green "Sharing" for an hour while the phone, without leave to use location in the
 * background, recorded nothing once the app closed. */
export type Trouble = "no_permission" | "foreground_only" | "silent";

export function phoneTrouble(phone: DeviceSummary | null): Trouble | null {
  if (!phone || phone.revoked) return null;
  if (phone.app?.tracking === "no_permission") return "no_permission";
  if (phone.app?.background_ok === false) return "foreground_only";
  if (phone.silent) return "silent";
  return null;
}

const TROUBLE_CHIP: Record<Trouble, string> = {
  no_permission: "No location leave",
  foreground_only: "Only while open",
  silent: "No positions",
};

const TROUBLE_LINE: Record<Trouble, string> = {
  no_permission:
    "Sharing is on, but the phone isn't allowed to use location, so it records nothing.",
  foreground_only:
    "Sharing is on, but the phone records only while the app is open. Allow location all the time so jerv can see where you are.",
  silent:
    "Sharing is on, but no positions have arrived lately. Open the app on the phone to wake it.",
};

function SharingChip({
  state,
  trouble,
  onOpen,
}: {
  state: SharingState;
  trouble: Trouble | null;
  onOpen: () => void;
}) {
  // Only "on" can be let down by the phone; paused and off record nothing by choice.
  const warn = state === "on" ? trouble : null;
  const label = warn ? `Sharing, but ${TROUBLE_CHIP[warn].toLowerCase()}` : CHIP_LABEL[state];
  return (
    <button
      type="button"
      className={`lr-chip${warn ? " lr-chip-warn" : ""}`}
      aria-label={`Location sharing: ${label}`}
      onClick={onOpen}
    >
      {warn ? <AlertTriangleIcon size={16} /> : <span className={`lr-dot lr-dot-${state}`} />}
      {warn ? TROUBLE_CHIP[warn] : CHIP_LABEL[state]}
    </button>
  );
}

/** A pause that has run out reads as on, as the box does on read. */
export function effectiveState(s: LocationSharing, now: number): SharingState {
  if (s.state === "paused" && s.until && new Date(s.until).getTime() <= now) return "on";
  return s.state;
}

type PauseFor = "1h" | "3h" | "morning";

export function pauseUntil(choice: PauseFor, now: number): string {
  if (choice === "1h") return new Date(now + HOUR).toISOString();
  if (choice === "3h") return new Date(now + 3 * HOUR).toISOString();
  const m = new Date(now);
  m.setHours(7, 0, 0, 0);
  if (m.getTime() <= now) m.setDate(m.getDate() + 1);
  return m.toISOString();
}

function SharingSheet({
  sharing,
  now,
  phone,
  others,
  canTrack,
  starting,
  appPhones,
  onTrack,
  onSet,
  onTrackers,
  onClose,
}: {
  sharing: LocationSharing;
  now: number;
  phone: DeviceSummary | null;
  others: number;
  canTrack: boolean;
  starting: boolean;
  /** With more than one app phone the report may be another phone's, so the row can't
   * trust it: it shows plainly and lets the app decide. */
  appPhones: number;
  onTrack: () => void;
  onSet: (state: SharingState, until: string | null) => Promise<void>;
  onTrackers: () => void;
  onClose: () => void;
}) {
  const state = effectiveState(sharing, now);
  const [pauseFor, setPauseFor] = useState<PauseFor>("1h");
  const [failed, setFailed] = useState(false);

  async function set(next: SharingState, until: string | null): Promise<void> {
    setFailed(false);
    try {
      await onSet(next, until);
    } catch {
      setFailed(true);
    }
  }

  const trouble = state === "on" ? phoneTrouble(phone) : null;
  const line =
    state === "on"
      ? trouble
        ? TROUBLE_LINE[trouble]
        : "Your phone is recording. jerv can see where you are."
      : state === "paused"
        ? `Your phone stops recording until ${clock(new Date(sharing.until ?? now).getTime())}, then turns back on by itself. jerv says your location is paused.`
        : "Your phone records nothing until you turn this back on. Your past history stays.";

  return (
    <Sheet title="Location sharing" onClose={onClose}>
      <PickOne
        label="Location sharing"
        options={(["on", "paused", "off"] as SharingState[]).map((s) => ({
          key: s,
          label: CHIP_LABEL[s],
        }))}
        value={state}
        onPick={(s) => void set(s, s === "paused" ? pauseUntil(pauseFor, now) : null)}
      />
      {state === "paused" && (
        <PickOne
          label="Pause for"
          className="lr-seg-sm"
          repick
          options={[
            { key: "1h" as PauseFor, label: "For 1 hour" },
            { key: "3h" as PauseFor, label: "For 3 hours" },
            { key: "morning" as PauseFor, label: "Until morning" },
          ]}
          value={pauseFor}
          onPick={(k) => {
            setPauseFor(k);
            void set("paused", pauseUntil(k, now));
          }}
        />
      )}
      <p className="loc-sheet-note">{line}</p>
      {failed && <p className="loc-sheet-error">couldn't change it. Try again.</p>}
      {canTrack && state === "on" && starting && (
        <p className="loc-sheet-note">Starting this phone's tracker…</p>
      )}
      {canTrack &&
        state === "on" &&
        !starting &&
        (appPhones > 1 || phone?.app?.tracking !== "on") && (
          <button type="button" className="lr-btn lr-btn-row" onClick={onTrack}>
            <SmartphoneIcon size={18} />
            <span className="lr-grow">Track this phone</span>
            {appPhones <= 1 && (
              <span className="lr-dim">{trackingNote(phone?.app?.tracking ?? null)}</span>
            )}
          </button>
        )}
      {trouble === "foreground_only" &&
        phone?.app?.tracking === "on" &&
        (canTrack && !starting ? (
          <button type="button" className="lr-btn lr-btn-row lr-warn" onClick={onTrack}>
            <AlertTriangleIcon size={18} />
            <span className="lr-grow">Allow location all the time</span>
            <ChevronRightIcon size={18} />
          </button>
        ) : (
          !canTrack && (
            <p className="loc-sheet-note">
              On the phone, open the JBrain app and allow location all the time.
            </p>
          )
        ))}
      {phone && <PhoneCard phone={phone} now={now} />}
      {others > 0 && (
        <button type="button" className="lr-btn lr-btn-row" onClick={onTrackers}>
          <span className="lr-grow">Older trackers</span>
          <span className="lr-dim">{others}</span>
          <ChevronRightIcon size={18} />
        </button>
      )}
    </Sheet>
  );
}

function trackingNote(tracking: DeviceAppReport["tracking"]): string {
  if (tracking === "no_permission") return "Needs location leave";
  if (tracking === "paused") return "Paused on the phone";
  if (tracking === "off") return "Stopped";
  return "Not started";
}

function PhoneCard({ phone, now }: { phone: DeviceSummary; now: number }) {
  const app = phone.app ?? null;
  return (
    <div className="lr-card">
      <div className="lr-row">
        <SmartphoneIcon size={20} />
        <span className="lr-grow">
          <span className="lr-vname">{phone.label}</span>
          <span className="lr-vtime">
            {phone.source === "app" ? "JBrain app" : "Tracker"}
            {phone.last_seen
              ? ` · last fix ${relativeTime(phone.last_seen, now)}`
              : " · no fixes yet"}
          </span>
        </span>
        {phone.battery_pct !== null && <span className="lr-dim">{phone.battery_pct}%</span>}
      </div>
      {phone.silent && (
        <div className="lr-row lr-warn">
          <AlertTriangleIcon size={18} />
          <span>Not heard from lately. Open the app on the phone to wake it.</span>
        </div>
      )}
      {app && (
        <>
          {app.background_ok !== null && (
            <Check
              label="Location in the background"
              ok={app.background_ok}
              yes="Allowed"
              no="Not allowed"
            />
          )}
          {app.precise_ok !== null && (
            <Check label="Precise location" ok={app.precise_ok} yes="On" no="Off" />
          )}
          {app.battery_saver !== null && (
            <div className="lr-row lr-line">
              <span className="lr-grow">Battery saver</span>
              <span className={app.battery_saver ? "lr-warn" : "lr-dim"}>
                {app.battery_saver ? "On" : "Off"}
              </span>
            </div>
          )}
          {app.queued !== null && (
            <div className="lr-row lr-line">
              <span className="lr-grow">Waiting to send</span>
              <span className="lr-dim">
                {app.queued} {app.queued === 1 ? "fix" : "fixes"}
              </span>
            </div>
          )}
        </>
      )}
    </div>
  );
}

function Check({ label, ok, yes, no }: { label: string; ok: boolean; yes: string; no: string }) {
  return (
    <div className="lr-row lr-line">
      <span className="lr-grow">{label}</span>
      <span className={`lr-row ${ok ? "lr-ok" : "lr-warn"}`}>
        {ok ? <CheckIcon size={16} /> : <AlertTriangleIcon size={16} />}
        {ok ? yes : no}
      </span>
    </div>
  );
}

// --- Older trackers -------------------------------------------------------

function TrackersSheet({
  devices,
  now,
  onReplay,
  onClose,
}: {
  devices: DeviceSummary[];
  now: number;
  onReplay: (id: string) => void;
  onClose: () => void;
}) {
  return (
    <Sheet title="Older trackers" onClose={onClose}>
      <p className="loc-sheet-note">
        Trackers from before the JBrain app. Replay one to see its own history on the map. Renaming
        and removing one is in Device settings → Location trackers.
      </p>
      {devices.map((x) => (
        <div key={x.id} className="lr-card">
          <span className="lr-vname">
            {x.label}
            {x.revoked && <span className="loc-badge">revoked</span>}
          </span>
          <span className="lr-vtime">{deviceStatus(x, now)}</span>
          {x.fix_count > 0 && (
            <div className="lr-actions">
              <button type="button" className="lr-btn" onClick={() => onReplay(x.id)}>
                Replay
              </button>
            </div>
          )}
        </div>
      ))}
    </Sheet>
  );
}

// --- heat tuning ----------------------------------------------------------

// Two dials for the heat map, kept on this device (owner, 2026-12-25: "make it more
// narrow", and tell a long stay from a drive past). Mock A, docs/mocks/heat-map/.
export type HeatTuning = { radius: number; hotMinutes: number };
const HEAT_KEY = "jbrain.location.heat";
export const HEAT_HOT_STEPS = [15, 30, 60, 120, 240] as const;
const HEAT_DEFAULT: HeatTuning = { radius: 25, hotMinutes: DEFAULT_HOT_MINUTES };

export function readHeatTuning(): HeatTuning {
  try {
    const raw = JSON.parse(localStorage.getItem(HEAT_KEY) ?? "null") as Partial<HeatTuning>;
    const radius = Number(raw?.radius);
    const hot = Number(raw?.hotMinutes);
    return {
      radius: radius >= 8 && radius <= 60 ? radius : HEAT_DEFAULT.radius,
      hotMinutes: (HEAT_HOT_STEPS as readonly number[]).includes(hot)
        ? hot
        : HEAT_DEFAULT.hotMinutes,
    };
  } catch {
    return HEAT_DEFAULT;
  }
}

function writeHeatTuning(t: HeatTuning): void {
  try {
    localStorage.setItem(HEAT_KEY, JSON.stringify(t));
  } catch {
    // A full or blocked store only costs remembering the dials.
  }
}

function spotWord(radius: number): string {
  return radius < 18 ? "Tight" : radius < 36 ? "Medium" : "Wide";
}

function hotWord(minutes: number): string {
  return `${minutes < 60 ? `${minutes} min` : `${minutes / 60} h`} in one spot`;
}

export function HeatSliders({
  heat,
  onInput,
  onCommit,
}: {
  heat: HeatTuning;
  onInput: (next: HeatTuning) => void;
  onCommit: (next: HeatTuning) => void;
}): ReactNode {
  const step = Math.max(
    0,
    HEAT_HOT_STEPS.indexOf(heat.hotMinutes as (typeof HEAT_HOT_STEPS)[number]),
  );
  const hotAt = (i: number) => HEAT_HOT_STEPS[i] ?? DEFAULT_HOT_MINUTES;
  return (
    <div className="lr-heat">
      <SettingSlider
        label="Spot size"
        display={spotWord(heat.radius)}
        value={heat.radius}
        min={8}
        max={60}
        onInput={(radius) => onInput({ ...heat, radius })}
        onCommit={(radius) => onCommit({ ...heat, radius })}
      />
      <SettingSlider
        label="Red after"
        display={hotWord(heat.hotMinutes)}
        value={step}
        min={0}
        max={HEAT_HOT_STEPS.length - 1}
        onInput={(i) => onInput({ ...heat, hotMinutes: hotAt(i) })}
        onCommit={(i) => onCommit({ ...heat, hotMinutes: hotAt(i) })}
      />
      <p className="lr-heat-note">
        Each spot counts the time you spent there, so a drive past stays cool.
      </p>
    </div>
  );
}

// --- the map --------------------------------------------------------------

function LeafletMap({
  mode,
  fixes,
  places,
  tileScheme,
  selected,
  fitTo,
  heat,
  tiles,
  onTile,
}: {
  mode: "trail" | "heat";
  fixes: LocationFix[];
  places: PlaceGeofence[];
  tileScheme: TileScheme;
  selected: { lat: number; lon: number; label: string; color: string } | null;
  fitTo: { lat: number; lon: number }[] | null;
  heat: HeatTuning;
  tiles: MapTile[];
  onTile: (id: string) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  // The map is built once; a ref keeps its tap handler on the latest pick.
  const tapTile = useRef(onTile);
  tapTile.current = onTile;
  const handle = useRef<LocationMapHandle | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    handle.current = createLocationMap(ref.current, undefined, undefined, readTileScheme(), (id) =>
      tapTile.current(id),
    );
    return () => {
      handle.current?.destroy();
      handle.current = null;
    };
  }, []);

  // The slider's dot moves on its own layer; the trail redraws only when its data does.
  // The heat dials too: a drag redraws the heat alone (tuneHeat), not the whole map.
  const latest = useRef(selected);
  latest.current = selected;
  const dials = useRef(heat);
  dials.current = heat;
  useEffect(() => {
    handle.current?.update({
      mode,
      fixes,
      places,
      heatRadius: dials.current.radius,
      heatHotMinutes: dials.current.hotMinutes,
      selected: latest.current,
      fitTo,
      tiles,
    });
  }, [mode, fixes, places, fitTo, tiles]);

  useEffect(() => {
    handle.current?.tuneHeat(heat.radius, heat.hotMinutes);
  }, [heat]);

  useEffect(() => {
    handle.current?.select(selected);
  }, [selected]);

  useEffect(() => {
    handle.current?.setScheme(tileScheme);
  }, [tileScheme]);

  return <div ref={ref} className="lr-canvas" aria-label="Location map" />;
}

// --- helpers --------------------------------------------------------------

// Leaflet writes the color into an SVG attribute, where a CSS variable doesn't resolve.
function steel(): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue("--steel").trim();
  return v || "#7fa7c9";
}

function nameKey(s: Stay): string {
  return `${s.lat.toFixed(4)},${s.lon.toFixed(4)}`;
}

/** What the slider reads out: the stop, the kind of trip, or a gap with no fixes. */
function whereAt(visits: Visit[], fixes: LocationFix[], t: number): string {
  // Past the last fix of a stop that is still going (the phone rests between fixes), the
  // stop still holds.
  const v =
    visitAt(visits, t) ??
    [...visits].reverse().find((x) => x.end <= t && t - x.end < NO_SIGNAL_MS) ??
    null;
  if (v?.kind === "stay") return stayName(v);
  if (v?.kind === "trip") return v.gap ? "No signal" : isDrive(v) ? "Driving" : "Walking";
  const near = fixes.some((f) => Math.abs(new Date(f.captured_at).getTime() - t) < NO_SIGNAL_MS);
  return near ? "Moving" : "No signal";
}

/** The points to frame for a tapped stop or trip. */
function framePoints(v: Visit, fixes: LocationFix[]): { lat: number; lon: number }[] {
  if (v.kind === "stay") return [{ lat: v.lat, lon: v.lon }];
  return fixes
    .filter((f) => {
      const t = new Date(f.captured_at).getTime();
      return t >= v.start && t <= v.end;
    })
    .map((f) => ({ lat: f.latitude, lon: f.longitude }));
}

function nextMidnight(t: number): number {
  const x = new Date(t);
  x.setHours(0, 0, 0, 0);
  x.setDate(x.getDate() + 1);
  return x.getTime();
}

function sameDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function isoDate(x: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${x.getFullYear()}-${pad(x.getMonth() + 1)}-${pad(x.getDate())}`;
}

export function clock(t: number): string {
  return new Date(t).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

export function duration(ms: number): string {
  const min = Math.max(1, Math.round(ms / MINUTE));
  const h = Math.floor(min / 60);
  const m = min % 60;
  if (h === 0) return `${m} min`;
  return m === 0 ? `${h} h` : `${h} h ${m} min`;
}

export function miles(m: number): string {
  const mi = m / MI;
  if (mi < 0.1) return "under 0.1 mi";
  return `${mi < 10 ? mi.toFixed(1) : Math.round(mi)} mi`;
}

function hours(h: number): string {
  return h < 1
    ? `${Math.max(1, Math.round(h * 60))} min`
    : `${h < 10 ? h.toFixed(1) : Math.round(h)} h`;
}

function deviceStatus(x: DeviceSummary, now: number): string {
  if (x.last_seen === null) return x.revoked ? "revoked, never reported" : "no fixes yet";
  const parts = [`last seen ${relativeTime(x.last_seen, now)}`];
  if (x.battery_pct !== null) parts.push(`${x.battery_pct}% battery`);
  parts.push(`${x.fix_count.toLocaleString()} ${x.fix_count === 1 ? "fix" : "fixes"}`);
  return parts.join(" · ");
}

export function relativeTime(iso: string, now: number = Date.now()): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "unknown";
  const delta = now - then;
  if (delta < MINUTE) return "just now";
  if (delta < HOUR) return `${Math.floor(delta / MINUTE)} min ago`;
  if (delta < DAY) return `${Math.floor(delta / HOUR)} h ago`;
  if (delta < 7 * DAY) return `${Math.floor(delta / DAY)} d ago`;
  return new Date(iso).toLocaleDateString();
}
