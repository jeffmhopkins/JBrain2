// The name, note, Final / Source and Keep controls of one artifact, shown where it is looked at
// (owner 2026-12-16, mock C "label where you look"): at the foot of the full-screen viewer
// and under a track's, report's or document's card in the Artifacts panel. Final and Source
// are one tap each (owner 2026-12-17: the finished piece, and the approved parts it was built
// from; unmarked is a draft); Name / Edit opens the two fields in place, so the viewer never
// stacks a sheet over itself.

import { type ReactNode, useEffect, useRef, useState } from "react";
import type { ArtifactLabel, ArtifactLabelChange } from "../api/client";
import { DiamondIcon, PencilIcon, PinIcon, StarIcon } from "../components/icons";

export type LabelChange = ArtifactLabelChange;

/** A final a source can be linked to: its key, and what the shelf calls it. */
export interface FinalRef {
  key: string;
  title: string;
}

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
  /** The chat's other finals, which a source names the one it fed from. */
  finals?: readonly FinalRef[];
  /** A final's source count, and where its Built from pill opens them (left out where the
   * sources already show below the bar). */
  sources?: number;
  onSources?: (() => void) | undefined;
  /** Offer Keep: saved to the Kept shelf when the chat is deleted. Off where the box can't
   * keep the thing past its chat yet (a narration). */
  keepable?: boolean;
}

export function ArtifactLabelBar({
  title,
  label,
  error,
  onChange,
  tone,
  bare = false,
  finals = [],
  sources = 0,
  onSources,
  keepable = true,
}: Props): ReactNode {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(label?.name ?? "");
  const [note, setNote] = useState(label?.note ?? "");
  const role = label?.role ?? "";
  const linked = label?.source_for ?? "";
  // A link to a final no longer marked still shows, so it can be seen and changed.
  const options =
    linked && !finals.some((f) => f.key === linked)
      ? [...finals, { key: linked, title: "a final no longer marked" }]
      : finals;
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
              className={`art-label-pill${role === "final" ? " art-label-keep" : ""}`}
              aria-pressed={role === "final"}
              onClick={() => onChange({ role: role === "final" ? "" : "final" })}
            >
              <span className="ico-inline">
                <StarIcon filled={role === "final"} />
              </span>
              Final
            </button>
            <button
              type="button"
              className={`art-label-pill${role === "source" ? " art-label-source" : ""}`}
              aria-pressed={role === "source"}
              onClick={() => {
                // With one final in the chat, that is the one it fed.
                const only = finals.length === 1 ? finals[0]?.key : undefined;
                onChange(
                  role === "source"
                    ? { role: "" }
                    : only
                      ? { role: "source", source_for: only }
                      : { role: "source" },
                );
              }}
            >
              <span className="ico-inline">
                <DiamondIcon filled={role === "source"} />
              </span>
              Source
            </button>
            {keepable && (
              <button
                type="button"
                className={`art-label-pill${label?.kept ? " art-label-kept" : ""}`}
                aria-pressed={label?.kept === true}
                onClick={() => onChange({ kept: !label?.kept })}
              >
                <span className="ico-inline">
                  <PinIcon />
                </span>
                {label?.kept ? "Kept" : "Keep"}
              </button>
            )}
            <button
              ref={editBtn}
              type="button"
              className="art-label-pill"
              onClick={() => setEditing(true)}
            >
              <span className="ico-inline">
                <PencilIcon />
              </span>
              {named || label?.note ? "Edit" : "Name"}
            </button>
            {role === "final" && sources > 0 && onSources && (
              <button type="button" className="art-label-pill" onClick={onSources}>
                Built from · {sources}
              </button>
            )}
          </div>
          {role === "source" &&
            (options.length > 0 ? (
              <label className="art-label-for">
                <span>Source for</span>
                <select
                  className="art-label-in art-label-select"
                  value={linked}
                  onChange={(e) => onChange({ source_for: e.target.value })}
                >
                  <option value="">No final yet</option>
                  {options.map((f) => (
                    <option key={f.key} value={f.key}>
                      {f.title}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <p className="art-label-text">
                Mark the finished piece Final to link this source to it.
              </p>
            ))}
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
