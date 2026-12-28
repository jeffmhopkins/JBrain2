// Saved places for the location screen: the list, and the editor that files a place note.
// The owner edits geofences by writing a note, never the mirror table — the analysis
// pipeline extracts the `geofence` predicate and the projector mirrors it.

import { useEffect, useRef, useState } from "react";
import { type AddressGuess, type PlaceGeofence, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { Sheet } from "../components/Sheet";
import { ExternalLinkIcon, PlaceIcon, PlusIcon } from "../components/icons";
import { type LatLon, type PinMapHandle, createPinMap } from "./leafletMap";

export interface PlaceNoteInput {
  name: string;
  lat: number;
  lon: number;
  radiusM: number;
}

/** The place/correction note the geofence editor files (#7, L10): the owner edits
 * geofences by writing a note, never the mirror table — the analysis pipeline
 * extracts the `geofence` predicate and the projector mirrors it. Worded so the
 * coordinates + radius extract cleanly into the geofence schema. */
/** The same wording jerv's save_place stages (backend `_place_note_body`): it names the
 * Place and the `geofence` shape outright, so the extractor has nothing to guess. */
export function placeNoteBody(p: PlaceNoteInput): string {
  const r = Math.round(p.radiusM);
  return (
    `${p.name} is a saved place, a circular geofence centered at latitude ` +
    `${p.lat.toFixed(6)}, longitude ${p.lon.toFixed(6)}, with a radius of ${r} meters. ` +
    `Record it as a Place named "${p.name}" with a geofence whose center is that ` +
    `latitude/longitude and whose radiusMeters is ${r}.`
  );
}

export async function defaultFilePlaceNote(p: PlaceNoteInput): Promise<void> {
  await api.createNote({
    client_id: `place-${Date.now()}-${Math.random().toString(36).slice(2)}`,
    domain: "location",
    body: placeNoteBody(p),
  });
}

/** A place just saved whose note the box hasn't turned into a place yet. */
export interface WaitingPlace {
  name: string;
  /** Long enough that "in a minute" has clearly not happened. */
  late: boolean;
}

export function PlacesSheet({
  places,
  waiting = [],
  onClose,
  onEdit,
}: {
  places: PlaceGeofence[];
  waiting?: WaitingPlace[];
  onClose: () => void;
  onEdit: (place: PlaceGeofence | "new") => void;
}) {
  return (
    <Sheet title="Saved places" onClose={onClose}>
      <p className="loc-sheet-note">
        A saved place names your stops and drives arrival reminders. Each one is kept as a note.
      </p>
      {places.length === 0 && waiting.length === 0 ? (
        <p className="analysis-quiet">no places yet. Add one to name a stop.</p>
      ) : (
        <div className="loc-places-list">
          {places.map((p) => (
            <button
              key={p.place_entity_id}
              type="button"
              className="loc-place-row"
              onClick={() => onEdit(p)}
              // A place with no geometry at all is malformed: nothing to edit.
              disabled={!p.center && !p.polygon}
            >
              <span className="loc-place-name">{p.name}</span>
              <span className="loc-place-meta">
                {p.center && p.radius_m !== null ? `${Math.round(p.radius_m)} m radius` : "area"}
              </span>
            </button>
          ))}
          {waiting.map((w) => (
            <div key={`waiting-${w.name}`} className="loc-place-row loc-place-waiting">
              <span className="loc-place-name">{w.name}</span>
              <span className="loc-place-meta">
                {w.late ? "Not read yet. Its note is in Notes." : "Reading it…"}
              </span>
            </div>
          ))}
        </div>
      )}
      <button type="button" className="lr-btn" onClick={() => onEdit("new")}>
        <PlusIcon size={18} />
        Add a place
      </button>
    </Sheet>
  );
}

/** How big a place is, in words (owner 2026-12-24: no bare "150"). */
const SIZES: { key: string; label: string; m: number }[] = [
  { key: "s", label: "Small", m: 75 },
  { key: "m", label: "Medium", m: 150 },
  { key: "l", label: "Large", m: 300 },
  { key: "xl", label: "Huge", m: 800 },
];

/** The sizes to offer: the four, plus the place's own radius when it is none of them, so
 * renaming a place never quietly resizes it. */
function sizesFor(radiusM: number | null): { key: string; label: string; m: number }[] {
  if (radiusM === null || SIZES.some((s) => s.m === Math.round(radiusM))) return SIZES;
  return [...SIZES, { key: "now", label: "As is", m: Math.round(radiusM) }];
}

function sizeKey(radiusM: number | null): string {
  if (radiusM === null) return "m";
  return SIZES.find((s) => s.m === Math.round(radiusM))?.key ?? "now";
}

/** Where to put the pin for a place drawn as an area: the middle of its corners. */
function middleOf(ring: LatLon[]): LatLon | null {
  // A GeoJSON ring repeats its first corner at the end; counted twice it would pull the pin.
  const first = ring[0];
  const last = ring[ring.length - 1];
  const points =
    ring.length > 1 && first && last && first.lat === last.lat && first.lon === last.lon
      ? ring.slice(0, -1)
      : ring;
  if (points.length === 0) return null;
  const lat = points.reduce((a, p) => a + p.lat, 0) / points.length;
  const lon = points.reduce((a, p) => a + p.lon, 0) / points.length;
  return { lat, lon };
}

/** Six decimals is about 10 cm: plenty, and the note stays readable. */
const round6 = (x: number) => Math.round(x * 1e6) / 1e6;

/** Opens the Google Maps app on a phone, the web map elsewhere. Only a tap sends the point to
 * Google; the sheet itself never does. */
export function googleMapsUrl(at: LatLon): string {
  return `https://www.google.com/maps/search/?api=1&query=${round6(at.lat)},${round6(at.lon)}`;
}

/** Wait for the pin to settle before asking, so a drag isn't a lookup per frame. */
const GUESS_WAIT_MS = 400;

export function PlaceEditor({
  place,
  start,
  locate,
  onClose,
  onFile,
  guessAddress = api.addressGuess,
}: {
  place: PlaceGeofence | null;
  /** Where a new place's pin starts: a long-pressed stop, else the newest fix on screen. */
  start: LatLon | null;
  /** Where the owner is right now, or null when it can't be told. */
  locate: () => Promise<LatLon | null>;
  onClose: () => void;
  onFile: (p: PlaceNoteInput) => Promise<void>;
  /** The street address nearest the pin, or null when the box knows none close by. */
  guessAddress?: (lat: number, lon: number) => Promise<AddressGuess | null>;
}) {
  const [name, setName] = useState(place?.name ?? "");
  // An existing place keeps its own spot; only a new one starts at `start`.
  const area = place !== null && !place.center && (place.polygon?.length ?? 0) > 0;
  const [at, setAt] = useState<LatLon | null>(
    place ? (place.center ?? middleOf(place.polygon ?? [])) : start,
  );
  const sizes = sizesFor(place?.radius_m ?? null);
  const [size, setSize] = useState(sizeKey(place?.radius_m ?? null));
  const [locating, setLocating] = useState(false);
  const [lost, setLost] = useState(false);
  const [busy, setBusy] = useState(false);
  const [filed, setFiled] = useState(false);
  const [failed, setFailed] = useState(false);
  const radiusM = sizes.find((s) => s.key === size)?.m ?? 150;

  const box = useRef<HTMLDivElement>(null);
  const pinMap = useRef<PinMapHandle | null>(null);
  const firstAt = useRef(at);
  const firstRadius = useRef(radiusM);
  useEffect(() => {
    if (!box.current) return;
    const m = createPinMap(box.current, firstAt.current, firstRadius.current, setAt);
    pinMap.current = m;
    return () => {
      m.destroy();
      pinMap.current = null;
    };
  }, []);
  useEffect(() => {
    pinMap.current?.setRadius(radiusM);
  }, [radiusM]);

  // The guess follows the pin. A stale answer for a spot the pin has left is dropped, and the
  // old guess is cleared at once so it never sits under a pin that moved.
  const [guess, setGuess] = useState<AddressGuess | null>(null);
  useEffect(() => {
    setGuess(null);
    if (!at) return;
    let live = true;
    const t = setTimeout(() => {
      guessAddress(at.lat, at.lon)
        .then((g) => {
          if (live) setGuess(g);
        })
        .catch(() => {});
    }, GUESS_WAIT_MS);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [at, guessAddress]);

  async function useHere(): Promise<void> {
    setLocating(true);
    setLost(false);
    const here = await locate().catch(() => null);
    setLocating(false);
    if (!here) {
      setLost(true);
      return;
    }
    setAt(here);
    pinMap.current?.moveTo(here);
  }

  const valid = name.trim() !== "" && at !== null;

  async function submit(): Promise<void> {
    if (!valid || busy || !at) return;
    setBusy(true);
    setFailed(false);
    try {
      await onFile({ name: name.trim(), lat: round6(at.lat), lon: round6(at.lon), radiusM });
      setFiled(true);
    } catch {
      setFailed(true);
      setBusy(false);
    }
  }

  if (filed) {
    return (
      <Sheet title="Place saved" onClose={onClose}>
        <p className="loc-sheet-note">
          {name.trim()} shows in Saved places and on the map once JBrain has read its note, usually
          within a minute or two.
        </p>
        <div className="loc-sheet-actions">
          <button type="button" className="primary" onClick={onClose}>
            Done
          </button>
        </div>
      </Sheet>
    );
  }

  return (
    <Sheet title={place ? `Edit ${place.name}` : "Add place"} onClose={onClose}>
      <p className="loc-sheet-note">
        Name it, then drag the pin onto it or tap the map. JBrain keeps it as a note, so you can
        always change it later.
      </p>
      <input
        aria-label="Place name"
        placeholder="Name, like Home or Gym"
        value={name}
        onChange={(e) => setName(e.target.value)}
      />
      <div className="loc-pinmap" ref={box} data-testid="pin-map" />
      {at && (
        <div className="loc-pin-where">
          {guess && (
            <p className="loc-pin-guess" data-testid="address-guess">
              <span className="lr-lab loc-pin-guess-lab">Address guess</span>
              Near {guess.address}
              {guess.near && <span className="loc-pin-guess-near"> by {guess.near}</span>}
            </p>
          )}
          <a
            className="loc-pin-gmaps"
            href={googleMapsUrl(at)}
            target="_blank"
            rel="noreferrer noopener"
          >
            Open in Google Maps
            <ExternalLinkIcon size={14} />
          </a>
        </div>
      )}
      <button
        type="button"
        className="lr-btn lr-btn-row"
        disabled={locating}
        onClick={() => void useHere()}
      >
        <PlaceIcon size={18} />
        {locating ? "Finding you…" : "Use where I am"}
      </button>
      {lost && (
        <p className="loc-sheet-error">couldn't tell where you are. Drag the pin instead.</p>
      )}
      {!at && <p className="loc-sheet-note">Tap the map to drop the pin.</p>}
      {area && (
        <p className="loc-sheet-note">
          This place is drawn as an area. Saving it here turns it into a circle around the pin.
        </p>
      )}
      <span className="lr-lab">Size</span>
      <PickOne
        label="Size"
        options={sizes.map((s) => ({ key: s.key, label: s.label, sub: `${s.m} m` }))}
        value={size}
        onPick={setSize}
      />
      {failed && <p className="loc-sheet-error">couldn't save it. Try again.</p>}
      <div className="loc-sheet-actions">
        <button type="button" className="ghost" onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="primary"
          disabled={!valid || busy}
          onClick={() => void submit()}
        >
          {busy ? "Saving…" : "Save place"}
        </button>
      </div>
    </Sheet>
  );
}
