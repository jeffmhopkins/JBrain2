// The writing help under a launcher's text field: the agent's model drafts the field. Random
// starts fresh, Expand builds on what's typed, and Change rewrites it by the owner's own
// direction, as the RPG portrait's Change something (owner, 2026-12-14). A draft replaces the
// field and Undo puts back what was there. Music's style and lyrics (ACE-Step's guide) and
// Image's prompt and edit instruction (FLUX.2 klein's guide) share it; each screen's `ask`
// carries the field's own context to its route.

import { type ReactNode, useRef, useState } from "react";
import { ApiError } from "../api/client";
import { DiceIcon, ExpandIcon, PencilIcon, UndoIcon } from "./icons";

export type WriteHelpMode = "random" | "expand" | "edit";

const CHANGE_MAX = 600;

export function WriteHelp({
  label,
  changeHint,
  value,
  onSet,
  ask,
}: {
  /** The field as the owner reads it ("style", "prompt"): it names every button. */
  label: string;
  /** The Change box's placeholder, with examples that fit the field. */
  changeHint: string;
  value: string;
  onSet: (text: string) => void;
  ask: (mode: WriteHelpMode, change: string) => Promise<string>;
}): ReactNode {
  const [busy, setBusy] = useState<WriteHelpMode | null>(null);
  const [changing, setChanging] = useState(false);
  const [change, setChange] = useState("");
  const [error, setError] = useState<string | null>(null);
  // What the last draft replaced, and the draft itself: Undo is offered only while the field
  // still holds that draft, so it never wipes the owner's later hand edits.
  const [undo, setUndo] = useState<{ before: string; draft: string } | null>(null);
  const latest = useRef(value);
  latest.current = value;
  const has = value.trim() !== "";

  async function run(mode: WriteHelpMode): Promise<void> {
    setBusy(mode);
    setError(null);
    const start = value;
    try {
      const text = await ask(mode, mode === "edit" ? change.trim() : "");
      // Typing goes on while the model writes; a draft never overwrites what was typed since.
      if (latest.current !== start) {
        setError("You edited this while the draft was being written, so it was left out.");
        return;
      }
      setUndo({ before: start, draft: text });
      onSet(text);
      if (mode === "edit") {
        setChange("");
        setChanging(false);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "The model didn't answer; try again.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="writehelp">
      <div className="writehelp-row">
        <button
          type="button"
          className="writehelp-act"
          disabled={busy !== null}
          onClick={() => void run("random")}
          aria-label={`Random ${label}`}
        >
          <DiceIcon size={15} /> {busy === "random" ? "Writing…" : "Random"}
        </button>
        <button
          type="button"
          className="writehelp-act"
          disabled={busy !== null || !has}
          onClick={() => void run("expand")}
          aria-label={`Expand my ${label}`}
        >
          <ExpandIcon size={15} /> {busy === "expand" ? "Writing…" : "Expand"}
        </button>
        <button
          type="button"
          className={`writehelp-act${changing ? " on" : ""}`}
          disabled={busy !== null || !has}
          aria-expanded={changing}
          onClick={() => setChanging((c) => !c)}
          aria-label={`Change my ${label}`}
        >
          <PencilIcon size={15} /> Change
        </button>
        {undo !== null && undo.draft === value && (
          <button
            type="button"
            className="writehelp-act"
            disabled={busy !== null}
            onClick={() => {
              onSet(undo.before);
              setUndo(null);
            }}
            aria-label={`Undo the ${label} draft`}
          >
            <UndoIcon size={15} /> Undo
          </button>
        )}
      </div>
      {changing && (
        <div className="writehelp-change">
          <textarea
            rows={2}
            maxLength={CHANGE_MAX}
            value={change}
            aria-label={`What to change in the ${label}`}
            placeholder={changeHint}
            onChange={(e) => setChange(e.target.value)}
          />
          <button
            type="button"
            className="writehelp-act"
            disabled={busy !== null || !change.trim()}
            onClick={() => void run("edit")}
          >
            {busy === "edit" ? "Changing…" : `Change the ${label}`}
          </button>
        </div>
      )}
      {error && (
        <p className="writehelp-err" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
