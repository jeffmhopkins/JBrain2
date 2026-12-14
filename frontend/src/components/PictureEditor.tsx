// The one sheet for changing a picture the box can paint: an RPG character's portrait and a
// music track's cover art (owner, 2026-12-14: the cover should work "like the profile pictures
// and RPG"). Painting, editing and choosing a file all make a preview first; only Keep stores
// it, so backing out never loses the old picture.
//
// The state lives in `usePictureEditor`, held by the screen, not in the sheet: a render can run
// minutes cold and outlive a closed sheet, and a reopened sheet must show it still painting
// rather than offer a second render to queue behind it.

import { type ReactNode, useEffect, useRef, useState } from "react";
import { Sheet } from "./Sheet";

const EDIT_MAX = 600;

type Busy = "" | "paint" | "edit" | "save";

export interface PictureOps {
  /** A fresh picture, as a preview. */
  paint: () => Promise<Blob>;
  /** `change` applied to `source` (an unkept preview), or to the stored picture without one. */
  edit: (change: string, source?: Blob) => Promise<Blob>;
  /** Store the preview as the picture. */
  keep: (blob: Blob) => Promise<void>;
}

export interface PictureEditor {
  open: boolean;
  show: () => void;
  close: () => void;
  preview: { blob: Blob; url: string } | null;
  busy: Busy;
  error: string;
  change: string;
  setChange: (v: string) => void;
  armed: boolean;
  paint: () => void;
  edit: () => void;
  keep: () => void;
  discard: () => void;
  choose: (file: File) => void;
}

function errorText(e: unknown): string {
  return e instanceof Error && e.message ? e.message : String(e);
}

/** A preview blob with its object URL, revoked when it is replaced or the owner goes. */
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

/** The editor's state. `ops` may be a new object each render; the latest one is used. */
export function usePictureEditor(ops: PictureOps): PictureEditor {
  const latest = useRef(ops);
  latest.current = ops;
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = usePreview();
  const [busy, setBusy] = useState<Busy>("");
  const [error, setError] = useState("");
  const [change, setChange] = useState("");
  const [armed, setArmed] = useState(false);
  // A result only lands while the sheet is open: one finished after the owner backed out is
  // dropped (closing keeps the old picture), and one that ends after a reopen shows as the
  // preview the reopened sheet was waiting on. Set by the handlers, not an effect, so
  // StrictMode's rehearsal unmount cannot flip it.
  const showing = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const live = () => showing.current && mounted.current;
  const run = async (kind: Busy, work: () => Promise<void>) => {
    setBusy(kind);
    setError("");
    setArmed(false);
    try {
      await work();
    } catch (e) {
      if (live()) setError(errorText(e));
    } finally {
      if (mounted.current) setBusy("");
    }
  };
  return {
    open,
    preview,
    busy,
    error,
    change,
    setChange,
    armed,
    show: () => {
      showing.current = true;
      setOpen(true);
    },
    close: () => {
      // A keep under way is the owner's own choice; closing mid-save would hide its outcome.
      if (busy === "save") return;
      showing.current = false;
      setOpen(false);
      setPreview(null);
      setError("");
      setArmed(false);
    },
    paint: () =>
      void run("paint", async () => {
        const blob = await latest.current.paint();
        if (live()) setPreview(blob);
      }),
    edit: () =>
      void run("edit", async () => {
        const blob = await latest.current.edit(change.trim(), preview?.blob);
        if (!live()) return;
        setPreview(blob);
        setChange("");
      }),
    keep: () =>
      void run("save", async () => {
        if (!preview) return;
        await latest.current.keep(preview.blob);
        showing.current = false;
        setOpen(false);
        setPreview(null);
      }),
    // An unkept render is a random draw that cannot be made again, so Discard confirms inline
    // (DESIGN.md: destructive actions confirm). Closing the sheet discards without asking: the
    // owner asked for backing out to be the way to keep the old picture.
    discard: () => {
      if (!armed) {
        setArmed(true);
        return;
      }
      setArmed(false);
      setPreview(null);
    },
    choose: (file) => {
      setError("");
      setArmed(false);
      setPreview(file);
    },
  };
}

export interface PictureWords {
  /** The sheet's title. */
  title: string;
  /** The kept picture's alt text. */
  alt: string;
  /** e.g. "Keep this portrait". */
  keep: string;
  /** e.g. "Paint a new one". */
  paint: string;
  /** The change box's placeholder once there is a picture. */
  changeHint: string;
  /** The line under the buttons. */
  footnote: string;
  /** The hidden file input's label, e.g. "Portrait file". */
  fileLabel: string;
}

/** The sheet itself: the picture large, then Keep and Discard for a preview, the change box,
 * and Paint and Choose. `current` is the stored picture's URL, null when there is none yet. */
export function PictureSheet({
  editor,
  current,
  words,
  empty,
  canRender = true,
}: {
  editor: PictureEditor;
  current: string | null;
  words: PictureWords;
  /** What stands in for the picture before there is one. */
  empty: ReactNode;
  /** False on a box with no image model: only Choose a picture is offered. */
  canRender?: boolean;
}) {
  const file = useRef<HTMLInputElement>(null);
  const { preview, busy } = editor;
  const shown = preview?.url ?? current;
  const canEdit = shown !== null && editor.change.trim() !== "" && busy === "";
  const rendering = busy === "paint" || busy === "edit";
  return (
    <Sheet title={words.title} onClose={editor.close}>
      <div className="pic">
        {shown ? (
          <img
            className={`pic-img${rendering ? " busy" : ""}`}
            src={shown}
            alt={preview ? "The new picture, not kept yet" : words.alt}
          />
        ) : (
          empty
        )}
        {preview && <p className="pic-note">Not kept yet. Close this to keep the old one.</p>}
        {editor.error && (
          <p className="pic-error" role="alert">
            {editor.error}
          </p>
        )}
        {preview && (
          <div className="pic-row">
            <button
              type="button"
              className="pic-btn pri"
              disabled={busy !== ""}
              onClick={editor.keep}
            >
              {busy === "save" ? "Keeping…" : words.keep}
            </button>
            <button
              type="button"
              className="pic-btn"
              disabled={busy !== ""}
              onClick={editor.discard}
            >
              {editor.armed ? "Tap again to discard" : "Discard"}
            </button>
          </div>
        )}
        {canRender && (
          <>
            <label className="pic-field">
              <span>Change something</span>
              <textarea
                rows={2}
                maxLength={EDIT_MAX}
                value={editor.change}
                disabled={busy !== "" || shown === null}
                placeholder={shown === null ? "Paint or choose a picture first." : words.changeHint}
                onChange={(e) => editor.setChange(e.target.value)}
              />
            </label>
            <button type="button" className="pic-btn" disabled={!canEdit} onClick={editor.edit}>
              {busy === "edit" ? "Editing…" : "Edit the picture"}
            </button>
          </>
        )}
        <div className="pic-row">
          {canRender && (
            <button type="button" className="pic-btn" disabled={busy !== ""} onClick={editor.paint}>
              {busy === "paint" ? "Painting…" : words.paint}
            </button>
          )}
          <button
            type="button"
            className="pic-btn"
            disabled={busy !== ""}
            onClick={() => file.current?.click()}
          >
            Choose a picture
          </button>
        </div>
        <span className="pic-note">{words.footnote}</span>
        <input
          ref={file}
          type="file"
          accept="image/png,image/jpeg,image/gif,image/webp"
          hidden
          aria-label={words.fileLabel}
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) editor.choose(f);
            e.target.value = "";
          }}
        />
      </div>
    </Sheet>
  );
}
