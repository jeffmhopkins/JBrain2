// The name, note and Keep controls of one artifact, shown where it is looked at (owner
// 2026-12-16, mock C "label where you look"): at the foot of the full-screen viewer and
// under a track's, report's or document's card in the Artifacts panel. Keep is one tap;
// Name / Edit opens the two fields in place, so the viewer never stacks a sheet over itself.

import { type ReactNode, useEffect, useRef, useState } from "react";
import type { ArtifactLabel } from "../api/client";

export type LabelChange = { name?: string; note?: string; keeper?: boolean };

const MAX_NAME = 120;
const MAX_NOTE = 1000;

interface Props {
  /** What the artifact is called when it has no name (a render's prompt, a file name). */
  title: string;
  label: ArtifactLabel | undefined;
  /** Why the box refused the last change, shown until the next one. */
  error?: string | undefined;
  onChange: (change: LabelChange) => void;
  /** `viewer` sits on the black full-screen viewer; `panel` on the panel's own surface. */
  tone: "viewer" | "panel";
  /** Leave out the name line: a sheet already titled with it. */
  bare?: boolean;
}

export function ArtifactLabelBar({
  title,
  label,
  error,
  onChange,
  tone,
  bare = false,
}: Props): ReactNode {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(label?.name ?? "");
  const [note, setNote] = useState(label?.note ?? "");
  const keeper = label?.keeper ?? false;
  const named = Boolean(label?.name);
  // Leaving the form unmounts what held focus: hand it back to Name / Edit, not the page.
  const editBtn = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (wasEditing.current && !editing) editBtn.current?.focus();
    wasEditing.current = editing;
  }, [editing]);

  // Paging the viewer to another still (or jerv relabelling it) starts the fields over.
  useEffect(() => {
    setEditing(false);
    setName(label?.name ?? "");
    setNote(label?.note ?? "");
  }, [label?.name, label?.note]);

  const save = () => {
    onChange({ name: name.trim(), note: note.trim() });
    setEditing(false);
  };

  return (
    <div className={`art-label art-label-${tone}`}>
      {editing ? (
        <form
          className="art-label-form"
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <input
            className="art-label-in"
            value={name}
            maxLength={MAX_NAME}
            placeholder="Name"
            aria-label="Name"
            // biome-ignore lint/a11y/noAutofocus: the owner tapped Name to type one.
            autoFocus
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Escape") return;
              // Cancels the edit only, not a sheet the bar sits in.
              e.stopPropagation();
              setEditing(false);
            }}
          />
          <textarea
            className="art-label-in art-label-note"
            value={note}
            maxLength={MAX_NOTE}
            rows={2}
            placeholder="Note: why it matters, what it's for"
            aria-label="Note"
            onChange={(e) => setNote(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Escape") return;
              // Cancels the edit only, not a sheet the bar sits in.
              e.stopPropagation();
              setEditing(false);
            }}
          />
          <div className="art-label-pills">
            <button type="button" className="art-label-pill" onClick={() => setEditing(false)}>
              Cancel
            </button>
            <button type="submit" className="art-label-pill art-label-save">
              Save
            </button>
          </div>
        </form>
      ) : (
        <>
          {!bare && (
            <div className="art-label-head">
              <span className={`art-label-name${named ? "" : " art-label-unnamed"}`}>
                {label?.name || title}
              </span>
            </div>
          )}
          {label?.note && <p className="art-label-text">{label.note}</p>}
          <div className="art-label-pills">
            <button
              type="button"
              className={`art-label-pill${keeper ? " art-label-keep" : ""}`}
              aria-pressed={keeper}
              onClick={() => onChange({ keeper: !keeper })}
            >
              {keeper ? "★ Keeper" : "☆ Keep"}
            </button>
            <button
              ref={editBtn}
              type="button"
              className="art-label-pill"
              onClick={() => setEditing(true)}
            >
              {named || label?.note ? "✎ Edit" : "✎ Name"}
            </button>
          </div>
        </>
      )}
      {error && (
        <p className="art-label-err" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
