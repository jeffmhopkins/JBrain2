// Saved places for the location screen: the list, and the editor that files a place note.
// The owner edits geofences by writing a note, never the mirror table — the analysis
// pipeline extracts the `geofence` predicate and the projector mirrors it.

import { useEffect, useRef, useState } from "react";
import { type PlaceGeofence, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { Sheet } from "../components/Sheet";
import { PlaceIcon, PlusIcon } from "../components/icons";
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
export function placeNoteBody(p: PlaceNoteInput): string {
  return (
    `Place geofence: ${p.name} is a circular geofence with a radius of ` +
    `${p.radiusM} meters centered at latitude ${p.lat}, longitude ${p.lon}.`
  );
}

export async function defaultFilePlaceNote(p: PlaceNoteInput): Promise<void> {
  await api.createNote({
    client_id: `place-${Date.now()}-${Math.random().toString(36).slice(2)}`,
    domain: "location",
    body: placeNoteBody(p),
  });
}

export function PlacesSheet({
  places,
  onClose,
  onEdit,
}: {
  places: PlaceGeofence[];
  onClose: () => void;
  onEdit: (place: PlaceGeofence | "new") => void;
}) {
  return (
    <Sheet title="Saved places" onClose={onClose}>
      <p className="loc-sheet-note">
        A saved place names your stops and drives arrival reminders. Each one is kept as a note.
      </p>
      {places.length === 0 ? (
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

function nearestSize(m: number): string {
  let best = SIZES[1] ?? { key: "m", m: 150 };
  for (const s of SIZES) if (Math.abs(s.m - m) < Math.abs(best.m - m)) best = s;
  return best.key;
}

/** Six decimals is about 10 cm: plenty, and the note stays readable. */
const round6 = (x: number) => Math.round(x * 1e6) / 1e6;

export function PlaceEditor({
  place,
  start,
  locate,
  onClose,
  onFile,
}: {
  place: PlaceGeofence | null;
  /** Where a new place's pin starts: the phone's latest fix on screen. */
  start: LatLon | null;
  /** Where the owner is right now, or null when it can't be told. */
  locate: () => Promise<LatLon | null>;
  onClose: () => void;
  onFile: (p: PlaceNoteInput) => Promise<void>;
}) {
  const [name, setName] = useState(place?.name ?? "");
  const [at, setAt] = useState<LatLon | null>(place?.center ?? start);
  const [size, setSize] = useState(nearestSize(place?.radius_m ?? 150));
  const [locating, setLocating] = useState(false);
  const [lost, setLost] = useState(false);
  const [busy, setBusy] = useState(false);
  const [filed, setFiled] = useState(false);
  const [failed, setFailed] = useState(false);
  const radiusM = SIZES.find((s) => s.key === size)?.m ?? 150;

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
          {name.trim()} shows on the map in about a minute, once JBrain has read it.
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
      <span className="lr-lab">Size</span>
      <PickOne
        label="Size"
        options={SIZES.map((s) => ({ key: s.key, label: s.label, sub: `${s.m} m` }))}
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
