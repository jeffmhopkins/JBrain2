// A character's save points (owner, 2026-12-12): their whole state at a moment, taken by the
// game before and after each game, after training, healing and shopping, or by the owner here.
// Opening one says what going back would change; going back saves the state it replaces
// first, so a revert is itself undone from the same list.

import { useCallback, useEffect, useState } from "react";
import { type RpgSnapshot, type RpgSnapshotDetail, api } from "../api/client";
import { errorText } from "./bits";

/** The server's cap on a label (`SNAPSHOT_LABEL_MAX`). */
const LABEL_MAX = 200;

function when(at: string): string {
  const d = new Date(at);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleString(undefined, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
      });
}

function meta(s: RpgSnapshot): string {
  const bits = [s.kind_words, when(s.created_at)];
  if (s.summary.credits !== undefined) bits.push(`Cr${s.summary.credits.toLocaleString("en-GB")}`);
  if (s.summary.upp) bits.push(s.summary.upp);
  if (s.summary.condition && s.summary.condition !== "fit") bits.push(s.summary.condition);
  return bits.filter(Boolean).join(" · ");
}

export function SavePoints({
  characterId,
  name,
  onReverted,
}: {
  characterId: number;
  name: string;
  onReverted: () => void;
}) {
  const [list, setList] = useState<RpgSnapshot[] | null>(null);
  const [label, setLabel] = useState("");
  const [open, setOpen] = useState<RpgSnapshotDetail | null>(null);
  // The one action waiting on its second tap: going back to, or deleting, the open save point.
  const [armed, setArmed] = useState<"revert" | "delete" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  const reload = useCallback(
    () =>
      api
        .rpgSnapshots(characterId)
        .then(setList)
        .catch((e: unknown) => setError(errorText(e))),
    [characterId],
  );
  useEffect(() => {
    void reload();
  }, [reload]);

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setError("");
    setDone("");
    try {
      await work();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
      setArmed(null);
    }
  };

  const take = () =>
    run(async () => {
      const made = await api.rpgTakeSnapshot(characterId, label.trim());
      setLabel("");
      setDone(`Saved “${made.label}”.`);
      await reload();
    });

  const toggle = (s: RpgSnapshot) => {
    setArmed(null);
    setDone("");
    if (open?.id === s.id) {
      setOpen(null);
      return;
    }
    void run(async () => setOpen(await api.rpgSnapshot(characterId, s.id)));
  };

  const revert = (s: RpgSnapshotDetail) =>
    run(async () => {
      await api.rpgRevertSnapshot(characterId, s.id);
      setOpen(null);
      setDone(`${name} is back as “${s.label}” left them. What it replaced is saved at the top.`);
      await reload();
      onReverted();
    });

  const remove = (s: RpgSnapshotDetail) =>
    run(async () => {
      await api.rpgDeleteSnapshot(characterId, s.id);
      setOpen(null);
      await reload();
    });

  return (
    <section className="rpg-card rpg-pad tv-col" aria-label="Save points">
      <span className="rpg-t">Save points</span>
      <span className="rpg-f">
        {name} as they were at a moment: saved before and after each game, after training, healing
        and shopping, or by you. Going back to one saves where they are now first.
      </span>
      <label className="tv-field">
        <input
          aria-label="Name this save point"
          placeholder="Name this save point"
          maxLength={LABEL_MAX}
          value={label}
          disabled={busy}
          onChange={(e) => setLabel(e.target.value)}
        />
      </label>
      <button type="button" className="rpg-btn" disabled={busy} onClick={() => void take()}>
        Save now
      </button>
      {list === null && !error && <span className="rpg-f">Loading…</span>}
      {list?.length === 0 && <span className="rpg-f">No save points yet.</span>}
      {list && list.length > 0 && (
        <ul className="rpg-log-list">
          {list.map((s) => (
            <li key={s.id} className="rpg-log-entry">
              <button
                type="button"
                className="rpg-snap-row"
                aria-expanded={open?.id === s.id}
                disabled={busy}
                onClick={() => toggle(s)}
              >
                <b>{s.label}</b>
                <span className="rpg-f">{meta(s)}</span>
              </button>
              {open?.id === s.id && (
                <div className="tv-col" aria-label={`Save point ${s.label}`}>
                  {open.changes.length === 0 ? (
                    <span className="rpg-f">Nothing differs from {name} now.</span>
                  ) : (
                    <>
                      <span className="rpg-f">Going back would change:</span>
                      <ul className="rpg-snap-changes">
                        {open.changes.map((c) => (
                          <li key={c}>{c}</li>
                        ))}
                      </ul>
                    </>
                  )}
                  <details>
                    <summary className="rpg-f">The whole sheet then</summary>
                    <pre className="rpg-snap-sheet">{open.sheet_md}</pre>
                  </details>
                  {armed === null ? (
                    <span className="rpg-btns">
                      <button
                        type="button"
                        className="rpg-btn pri"
                        disabled={busy}
                        onClick={() => setArmed("revert")}
                      >
                        Go back to this
                      </button>
                      <button
                        type="button"
                        className="rpg-btn"
                        disabled={busy}
                        onClick={() => setArmed("delete")}
                      >
                        Delete
                      </button>
                    </span>
                  ) : (
                    <span className="rpg-btns">
                      <button
                        type="button"
                        className={armed === "revert" ? "rpg-btn pri" : "rpg-btn danger"}
                        disabled={busy}
                        onClick={() => void (armed === "revert" ? revert(open) : remove(open))}
                      >
                        {armed === "revert" ? `Yes, put ${name} back` : "Yes, delete it"}
                      </button>
                      <button
                        type="button"
                        className="rpg-btn"
                        disabled={busy}
                        onClick={() => setArmed(null)}
                      >
                        Cancel
                      </button>
                    </span>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {done && <p className="rpg-msg ok">{done}</p>}
      {error && <p className="rpg-msg bad">{error}</p>}
    </section>
  );
}
