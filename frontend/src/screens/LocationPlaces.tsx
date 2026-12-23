// Saved places for the location screen: the list, and the editor that files a place note.
// The owner edits geofences by writing a note, never the mirror table — the analysis
// pipeline extracts the `geofence` predicate and the projector mirrors it.

import { useState } from "react";
import { type PlaceGeofence, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { PlusIcon } from "../components/icons";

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

export function PlaceEditor({
  place,
  onClose,
  onFile,
}: {
  place: PlaceGeofence | null;
  onClose: () => void;
  onFile: (p: PlaceNoteInput) => Promise<void>;
}) {
  const [name, setName] = useState(place?.name ?? "");
  const [lat, setLat] = useState(place?.center ? String(place.center.lat) : "");
  const [lon, setLon] = useState(place?.center ? String(place.center.lon) : "");
  const [radius, setRadius] = useState(place?.radius_m != null ? String(place.radius_m) : "150");
  const [busy, setBusy] = useState(false);
  const [filed, setFiled] = useState(false);
  const [failed, setFailed] = useState(false);

  const valid =
    name.trim() !== "" &&
    lat.trim() !== "" &&
    lon.trim() !== "" &&
    Number.isFinite(Number(lat)) &&
    Number.isFinite(Number(lon)) &&
    Number(radius) > 0;

  async function submit(): Promise<void> {
    if (!valid || busy) return;
    setBusy(true);
    setFailed(false);
    try {
      await onFile({
        name: name.trim(),
        lat: Number(lat),
        lon: Number(lon),
        radiusM: Number(radius),
      });
      setFiled(true);
    } catch {
      setFailed(true);
      setBusy(false);
    }
  }

  if (filed) {
    return (
      <Sheet title="Place filed" onClose={onClose}>
        <p className="loc-sheet-note">
          Filed as a place note. JBrain reads your notes, so {name.trim()} appears on the map once
          it's processed — usually within a minute.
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
        Geofences are kept as notes (your sources of truth) — saving files a place note; the map
        updates from it. Never edits the map directly.
      </p>
      <input
        // biome-ignore lint/a11y/noAutofocus: a deliberately-summoned sheet form
        autoFocus
        aria-label="Place name"
        placeholder="place name (e.g. Home)…"
        value={name}
        onChange={(e) => setName(e.target.value)}
      />
      <div className="loc-editor-row">
        <input
          aria-label="Latitude"
          placeholder="latitude"
          inputMode="decimal"
          value={lat}
          onChange={(e) => setLat(e.target.value)}
        />
        <input
          aria-label="Longitude"
          placeholder="longitude"
          inputMode="decimal"
          value={lon}
          onChange={(e) => setLon(e.target.value)}
        />
      </div>
      <input
        aria-label="Radius (meters)"
        placeholder="radius (meters)"
        inputMode="numeric"
        value={radius}
        onChange={(e) => setRadius(e.target.value)}
      />
      {failed && <p className="loc-sheet-error">couldn't file the note — try again.</p>}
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
          {busy ? "Filing…" : "File place note"}
        </button>
      </div>
    </Sheet>
  );
}
