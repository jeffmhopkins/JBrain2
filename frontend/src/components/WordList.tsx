// How to say a word: the owner's respellings, each with a Test that plays it. One list for every
// voice, shown on the Voice screen and in Server settings → Voice.

import { type ReactNode, useState } from "react";
import { AddForm, AddRow, ItemList, ItemRow } from "./SettingsControls";

export function WordList({
  lexicon,
  onSave,
  playingKey,
  onPlay,
  onStop,
}: {
  lexicon: Record<string, string> | null;
  /** The whole map: the box replaces it on each save. */
  onSave: (next: Record<string, string>) => void;
  /** Which row is playing: a word, or "" for the add form. */
  playingKey: string | null;
  onPlay: (text: string, key: string) => void;
  onStop: () => void;
}): ReactNode {
  const [adding, setAdding] = useState(false);
  const [word, setWord] = useState("");
  const [say, setSay] = useState("");

  function close() {
    setAdding(false);
    setWord("");
    setSay("");
  }

  function add() {
    const w = word.trim();
    const s = say.trim();
    if (!w || !s) return;
    onSave({ ...(lexicon ?? {}), [w]: s });
    close();
  }

  function remove(w: string) {
    const next = { ...(lexicon ?? {}) };
    delete next[w];
    onSave(next);
  }

  return (
    <ItemList label="Pronunciations">
      {Object.entries(lexicon ?? {}).map(([w, s]) => (
        <ItemRow
          key={w}
          name={w}
          sub={<em>{s}</em>}
          action={
            playingKey === w
              ? { icon: "stop", on: true, label: `Stop ${w}`, onClick: onStop }
              : { icon: "play", label: `Test ${w}`, onClick: () => onPlay(s, w) }
          }
          remove={{ onRemove: () => remove(w) }}
        />
      ))}
      {adding ? (
        <AddForm>
          <label className="settings-field">
            Word
            <input
              value={word}
              placeholder="Titusville"
              aria-label="Word"
              onChange={(e) => setWord(e.target.value)}
            />
          </label>
          <label className="settings-field">
            Say it like
            <input
              value={say}
              placeholder="Tight us ville"
              aria-label="Say it like"
              onChange={(e) => setSay(e.target.value)}
            />
          </label>
          <div className="sl-btns">
            <button
              type="button"
              className={`sl-icon-btn play${playingKey === "" ? " on" : ""}`}
              aria-label={playingKey === "" ? "Stop" : "Test it"}
              disabled={!say.trim()}
              onClick={() => (playingKey === "" ? onStop() : onPlay(say, ""))}
            >
              <span>
                <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
                  {playingKey === "" ? (
                    <rect x="3.5" y="3.5" width="9" height="9" rx="1.5" />
                  ) : (
                    <path d="M5 3.2v9.6a.6.6 0 0 0 .9.5l7.6-4.8a.6.6 0 0 0 0-1L5.9 2.7a.6.6 0 0 0-.9.5z" />
                  )}
                </svg>
              </span>
            </button>
            <span className="sl-btns-gap" />
            <button type="button" className="sl-btn-sm ghost" onClick={close}>
              Cancel
            </button>
            <button
              type="button"
              className="sl-btn-sm"
              disabled={!word.trim() || !say.trim()}
              onClick={add}
            >
              Save
            </button>
          </div>
        </AddForm>
      ) : (
        <AddRow label="Add a pronunciation" onClick={() => setAdding(true)} />
      )}
    </ItemList>
  );
}
