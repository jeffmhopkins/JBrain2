// The owner's Tiles on the Location screen (docs/mocks/location-tiles/, the owner's pick of
// 2026-12-27: layout A, with You and Tiles as filters that switch on and off on their own
// rather than a pick-one). Only the owner's own Tiles ever reach the box.

import type { PlaceGeofence, TileSighting, TileTracker } from "../api/client";
import {
  AlertTriangleIcon,
  BellIcon,
  CheckIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  GlobeIcon,
  ServerIcon,
  SmartphoneIcon,
  TagIcon,
} from "../components/icons";
import type { MapTile } from "./leafletMap";
import { placeContaining } from "./locationVisits";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
// A signal older than this is a memory, not "it's here".
export const SIGNAL_FRESH_MS = 5 * MINUTE;
// The phone scans all the time, so a Tile it last heard this long ago is one it walked
// away from.
export const LEFT_AFTER_MS = 10 * MINUTE;

export type TileState = MapTile["state"];

export interface TileStatus {
  state: TileState;
  /** Where it is, in words: "Home", "Left at Office", "Not heard yet". */
  where: string;
  /** How close, while the box or phone hears it now ("Right here"); else null. */
  near: string | null;
  bars: number;
}

export const BY: Record<TileSighting["by"], string> = {
  box: "the box",
  phone: "your phone",
  network: "Tile's network",
};

export function signalWord(rssi: number): { word: string; bars: number } {
  if (rssi >= -60) return { word: "Right here", bars: 4 };
  if (rssi >= -72) return { word: "Nearby", bars: 3 };
  if (rssi >= -84) return { word: "In range", bars: 2 };
  return { word: "Faint", bars: 1 };
}

export function placeOf(s: TileSighting, places: PlaceGeofence[]): string | null {
  if (s.place_name) return s.place_name;
  if (s.lat === null || s.lon === null) return null;
  return placeContaining(s.lat, s.lon, places)?.name ?? null;
}

/** Where a sighting can be drawn, or null for one heard with no position. */
export function spotOf(s: TileSighting | null): { lat: number; lon: number } | null {
  if (!s || s.lat === null || s.lon === null) return null;
  if (!Number.isFinite(s.lat) || !Number.isFinite(s.lon)) return null;
  return { lat: s.lat, lon: s.lon };
}

export function tileStatus(t: TileTracker, places: PlaceGeofence[], now: number): TileStatus {
  const heard = t.last_heard;
  if (!heard) return { state: "old", where: "Not heard yet", near: null, bars: 0 };
  const place = placeOf(heard, places) ?? "an unnamed spot";
  const age = now - Date.parse(heard.at);
  if (t.signal && now - Date.parse(t.signal.at) < SIGNAL_FRESH_MS) {
    const { word, bars } = signalWord(t.signal.rssi);
    return { state: "near", where: t.signal.by === "phone" ? "With you" : place, near: word, bars };
  }
  if (heard.by === "network" || age >= DAY)
    return { state: "old", where: place, near: null, bars: 0 };
  if (heard.by === "phone" && age >= LEFT_AFTER_MS)
    return { state: "left", where: `Left at ${place}`, near: null, bars: 0 };
  return { state: "heard", where: place, near: null, bars: 0 };
}

export function toMapTiles(
  tiles: TileTracker[],
  places: PlaceGeofence[],
  selected: string | null,
  now: number,
): MapTile[] {
  return tiles.flatMap((t) => {
    // The newest sighting with a position: one heard "near the box" with none still says
    // where the Tile was last put on the map.
    const seen = [t.last_heard, ...t.recent].find((x) => spotOf(x) !== null) ?? null;
    const at = spotOf(seen);
    if (!seen || !at) return [];
    return [
      {
        id: t.id,
        name: t.name,
        lat: at.lat,
        lon: at.lon,
        accuracyM: seen.accuracy_m,
        state: tileStatus(t, places, now).state,
        selected: t.id === selected,
      },
    ];
  });
}

export function ago(iso: string, now: number): string {
  const delta = now - Date.parse(iso);
  if (Number.isNaN(delta)) return "at an unknown time";
  if (delta < MINUTE) return "just now";
  if (delta < HOUR) return `${Math.floor(delta / MINUTE)} min ago`;
  if (delta < DAY) return `${Math.floor(delta / HOUR)} h ago`;
  if (delta < 2 * DAY) return "yesterday";
  return `${Math.floor(delta / DAY)} days ago`;
}

function whenAt(iso: string, now: number): string {
  const t = new Date(iso);
  const time = t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (now - t.getTime() < DAY && new Date(now).getDate() === t.getDate()) return time;
  return `${t.toLocaleDateString([], { weekday: "short" })} ${time}`;
}

function ByIcon({ by }: { by: TileSighting["by"] }) {
  if (by === "box") return <ServerIcon size={16} />;
  if (by === "phone") return <SmartphoneIcon size={16} />;
  return <GlobeIcon size={16} />;
}

export function Bars({ n, word }: { n: number; word: string }) {
  return (
    <span className="lt-bars">
      <svg viewBox="0 0 22 22" aria-hidden="true">
        {[0, 1, 2, 3].map((i) => (
          <rect
            key={i}
            x={2 + i * 5}
            y={16 - i * 4}
            width="3"
            height={4 + i * 4}
            rx="1"
            className={i < n ? "on" : ""}
          />
        ))}
      </svg>
      {word}
    </span>
  );
}

export function TileBadge({ state }: { state: TileState }) {
  return (
    <span className={`lt-badge is-${state}`} aria-hidden="true">
      <TagIcon size={20} />
    </span>
  );
}

/** The two show filters. Each switches on its own; the last one on stays on, since a
 * screen showing nothing has nothing to say. */
export function ShowFilters({
  you,
  tiles,
  onYou,
  onTiles,
}: {
  you: boolean;
  tiles: boolean;
  onYou: (on: boolean) => void;
  onTiles: (on: boolean) => void;
}) {
  const chip = (label: string, on: boolean, other: boolean, set: (on: boolean) => void) => (
    <button
      type="button"
      className={`lt-filter${on ? " on" : ""}`}
      aria-pressed={on}
      aria-disabled={on && !other}
      title={on && !other ? "Turn the other one on first" : undefined}
      onClick={() => {
        if (on && !other) return;
        set(!on);
      }}
    >
      <span className="lt-check" aria-hidden="true">
        {on && <CheckIcon size={14} />}
      </span>
      {label}
    </button>
  );
  return (
    <fieldset className="lt-filters">
      <legend className="lr-lab lt-legend">On the map</legend>
      {chip("You", you, tiles, onYou)}
      {chip("Tiles", tiles, you, onTiles)}
    </fieldset>
  );
}

export function TileList({
  tiles,
  places,
  now,
  heading,
  onPick,
}: {
  tiles: TileTracker[];
  places: PlaceGeofence[];
  now: number;
  heading: boolean;
  onPick: (id: string) => void;
}) {
  return (
    <section className="lt-list" aria-label="Tiles">
      {heading && <span className="lr-lab">Tiles</span>}
      {tiles.map((t) => {
        const s = tileStatus(t, places, now);
        return (
          <button key={t.id} type="button" className="lt-row" onClick={() => onPick(t.id)}>
            <TileBadge state={s.state} />
            <span className="lt-text">
              <span className="lt-name">{t.name}</span>
              <span className={`lt-where${s.state === "left" ? " warn" : ""}`}>{s.where}</span>
              {t.last_heard && (
                <span className="lt-heard">
                  Heard by {BY[t.last_heard.by]} · {ago(t.last_heard.at, now)}
                </span>
              )}
            </span>
            {s.near && <Bars n={s.bars} word={s.near} />}
            <ChevronRightIcon size={18} />
          </button>
        );
      })}
    </section>
  );
}

export function TileCard({
  tile,
  places,
  now,
  onBack,
}: {
  tile: TileTracker;
  places: PlaceGeofence[];
  now: number;
  onBack: () => void;
}) {
  const s = tileStatus(tile, places, now);
  const recent = tile.recent.length > 0 ? tile.recent : tile.last_heard ? [tile.last_heard] : [];
  return (
    <section className="lt-card" aria-label={tile.name}>
      <button type="button" className="lr-btn lt-back" onClick={onBack}>
        <ChevronLeftIcon size={18} />
        All Tiles
      </button>
      <div className="lr-row">
        <TileBadge state={s.state} />
        <div className="lr-grow">
          <div className="lt-title">{tile.name}</div>
          <div className={`lt-where${s.state === "left" ? " warn" : ""}`}>{s.where}</div>
        </div>
        {s.near && <Bars n={s.bars} word={s.near} />}
      </div>
      {recent.length > 0 ? (
        <ul className="lt-recent">
          {recent.map((r, i) => (
            // Two sightings can share a second and a source; the order is the API's.
            <li key={`${r.at}-${r.by}-${i}`}>
              <ByIcon by={r.by} />
              <span className="lr-grow">
                <span className="lt-rplace">{placeOf(r, places) ?? "An unnamed spot"}</span>
                <span className="lt-heard">Heard by {BY[r.by]}</span>
              </span>
              <span className="lt-rtime">{whenAt(r.at, now)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="analysis-quiet">
          Nothing has heard this Tile yet. The box and your phone listen for it all the time.
        </p>
      )}
      {s.state === "left" && tile.last_heard && (
        <p className="lt-note">
          <AlertTriangleIcon size={16} />
          Your phone last heard it {ago(tile.last_heard.at, now)} and hasn't heard it since.
        </p>
      )}
      <button type="button" className="lr-btn" disabled>
        <BellIcon size={18} />
        Ring · coming later
      </button>
    </section>
  );
}
