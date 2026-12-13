// The Traveller's face on the sheet: a profile-picture avatar beside the name, and, on a tap,
// the portrait sheet that holds every way to change it. Painting, editing and choosing a file
// all make a preview first; only "Keep" stores it, so backing out never loses the old face.

import { useEffect, useRef, useState } from "react";
import { type TravellerView, api } from "../../api/client";
import { Sheet } from "../../components/Sheet";
import { Portrait } from "../CharacterView";
import { errorText } from "../bits";

const EDIT_MAX = 600;

type Busy = "" | "paint" | "edit" | "save";

/** A preview blob with its object URL, revoked when it is replaced or the sheet goes. */
function usePreview(): [{ blob: Blob; url: string } | null, (blob: Blob | null) => void] {
  const [preview, setPreview] = useState<{ blob: Blob; url: string } | null>(null);
  const url = preview?.url;
  useEffect(
    () => () => {
      if (url) URL.revokeObjectURL(url);
    },
    [url],
  );
  return [preview, (blob) => setPreview(blob ? { blob, url: URL.createObjectURL(blob) } : null)];
}

function PortraitSheet({
  view,
  onSaved,
  onClose,
}: {
  view: TravellerView;
  onSaved: (url: string) => void;
  onClose: () => void;
}) {
  const file = useRef<HTMLInputElement>(null);
  const [preview, setPreview] = usePreview();
  const [busy, setBusy] = useState<Busy>("");
  const [error, setError] = useState("");
  const [change, setChange] = useState("");
  // A render can take minutes cold; one that lands after the sheet closed must not resurface.
  const open = useRef(true);
  useEffect(
    () => () => {
      open.current = false;
    },
    [],
  );
  const run = async (kind: Busy, work: () => Promise<void>) => {
    setBusy(kind);
    setError("");
    try {
      await work();
    } catch (e) {
      if (open.current) setError(errorText(e));
    } finally {
      if (open.current) setBusy("");
    }
  };
  const paint = () =>
    run("paint", async () => {
      const blob = await api.rpgPaintPortrait(view.id);
      if (open.current) setPreview(blob);
    });
  const edit = () =>
    run("edit", async () => {
      const blob = await api.rpgEditPortrait(view.id, change.trim(), preview?.blob);
      if (!open.current) return;
      setPreview(blob);
      setChange("");
    });
  const keep = () =>
    run("save", async () => {
      if (!preview) return;
      const url = await api.rpgUploadPortrait(view.id, preview.blob);
      onSaved(url);
      if (open.current) onClose();
    });
  const shown = preview?.url ?? view.portrait_url ?? null;
  const canEdit = shown !== null && change.trim() !== "" && busy === "";
  return (
    <Sheet title={`${view.name}'s portrait`} onClose={onClose}>
      <div className="tv-pic">
        {shown ? (
          <img
            className={`tv-pic-img${busy === "paint" || busy === "edit" ? " busy" : ""}`}
            src={shown}
            alt={preview ? "The new portrait, not kept yet" : `${view.name}'s portrait`}
          />
        ) : (
          <span className="tv-pic-img rpg-av" aria-hidden="true">
            {view.name.charAt(0).toUpperCase()}
          </span>
        )}
        {preview && <p className="rpg-f">Not kept yet. Close this to keep the old one.</p>}
        {error && <p className="rpg-msg bad">{error}</p>}
        {preview && (
          <div className="tv-pic-row">
            <button
              type="button"
              className="rpg-btn pri"
              disabled={busy !== ""}
              onClick={() => void keep()}
            >
              {busy === "save" ? "Keeping…" : "Keep this portrait"}
            </button>
            <button
              type="button"
              className="rpg-btn"
              disabled={busy !== ""}
              onClick={() => setPreview(null)}
            >
              Discard
            </button>
          </div>
        )}
        <label className="tv-field">
          <span className="rpg-t">Change something</span>
          <textarea
            rows={2}
            maxLength={EDIT_MAX}
            value={change}
            disabled={busy !== "" || shown === null}
            placeholder={
              shown === null
                ? "Paint or choose a picture first."
                : "What to change: a scar over one eye, a green parrot, a flight jacket."
            }
            onChange={(e) => setChange(e.target.value)}
          />
        </label>
        <button type="button" className="rpg-btn" disabled={!canEdit} onClick={() => void edit()}>
          {busy === "edit" ? "Editing…" : "Edit the picture"}
        </button>
        <div className="tv-pic-row">
          <button
            type="button"
            className="rpg-btn"
            disabled={busy !== ""}
            onClick={() => void paint()}
          >
            {busy === "paint" ? "Painting…" : "Paint a new one"}
          </button>
          <button
            type="button"
            className="rpg-btn"
            disabled={busy !== ""}
            onClick={() => file.current?.click()}
          >
            Choose a picture
          </button>
        </div>
        <span className="rpg-f">
          Painted from their appearance on the box. Edits change the picture shown above.
        </span>
        <input
          ref={file}
          type="file"
          accept="image/png,image/jpeg,image/gif,image/webp"
          hidden
          aria-label="Portrait file"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) {
              setError("");
              setPreview(f);
            }
            e.target.value = "";
          }}
        />
      </div>
    </Sheet>
  );
}

/** The sheet's header: the face as a round avatar beside the name. Tapping it opens the
 * portrait sheet, so the header itself carries no buttons. */
export function TravellerPortrait({
  view,
  onSaved,
}: {
  view: TravellerView;
  onSaved: (url: string) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <section className="tv-head-row">
      <button
        type="button"
        className="tv-avatar"
        aria-label={view.portrait_url ? `Open ${view.name}'s portrait` : "Add a portrait"}
        onClick={() => setOpen(true)}
      >
        <Portrait c={{ name: view.name, portrait_url: view.portrait_url ?? null }} size="lg" />
      </button>
      <span className="rpg-hero-name">{view.name}</span>
      {open && <PortraitSheet view={view} onSaved={onSaved} onClose={() => setOpen(false)} />}
    </section>
  );
}
