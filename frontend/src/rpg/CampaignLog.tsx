// A character's campaign log: short notes it keeps across the games of one campaign. Its AI
// seat reads the newest lines on each move and adds its own; the owner reads, adds, rewrites
// and deletes them here.

import { useEffect, useState } from "react";
import { ApiError, type RpgLogEntry, api } from "../api/client";
import { errorText } from "./bits";

/** The server's cap on one entry (`CHAR_LOG_ENTRY_MAX`). */
const ENTRY_MAX = 500;

function when(at: string): string {
  const d = new Date(at);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function CampaignLog({
  campaignId,
  characterId,
  name,
}: {
  campaignId: number;
  characterId: number;
  name: string;
}) {
  const [log, setLog] = useState<RpgLogEntry[] | null>(null);
  const [draft, setDraft] = useState("");
  // The entry being rewritten, by its index in the log as loaded, and its new text.
  const [editing, setEditing] = useState<{ index: number; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    api
      .rpgCampaignLog(campaignId, characterId)
      .then((got) => live && setLog(got))
      .catch((e: unknown) => live && setError(errorText(e)));
    return () => {
      live = false;
    };
  }, [campaignId, characterId]);

  const run = async (work: () => Promise<RpgLogEntry[]>): Promise<boolean> => {
    setBusy(true);
    setError("");
    try {
      setLog(await work());
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        // The log was changed elsewhere, or its oldest line was dropped at the cap, since this
        // was loaded: show it as it is now, so the next edit lands on the right entry.
        setLog(await api.rpgCampaignLog(campaignId, characterId).catch(() => log));
        setEditing(null);
        setError("The log changed while you had it open. Here it is again.");
      } else {
        setError(errorText(e));
      }
      return false;
    } finally {
      setBusy(false);
    }
  };

  const add = async () => {
    if (await run(() => api.rpgAddCampaignLog(campaignId, characterId, draft.trim()))) {
      setDraft("");
    }
  };
  const save = async (index: number, was: string, text: string | null) => {
    if (await run(() => api.rpgEditCampaignLog(campaignId, characterId, index, was, text))) {
      setEditing(null);
    }
  };

  // Newest first, each keeping its index in the stored log for an edit.
  const shown = (log ?? []).map((e, index) => ({ e, index })).reverse();
  return (
    <section className="rpg-card rpg-pad tv-col" aria-label="Campaign log">
      <span className="rpg-t">Campaign log</span>
      <span className="rpg-f">
        {name}'s own notes for this campaign. Their AI player reads the newest each turn and adds to
        them.
      </span>
      {log === null && !error && <span className="rpg-f">Loading…</span>}
      {log?.length === 0 && <span className="rpg-f">Nothing noted yet.</span>}
      {shown.length > 0 && (
        <ul className="rpg-log-list">
          {shown.map(({ e, index }) => (
            <li key={`${index}-${e.at}`} className="rpg-log-entry">
              {editing?.index === index ? (
                <>
                  <label className="tv-field">
                    <textarea
                      aria-label="Rewrite this entry"
                      rows={3}
                      maxLength={ENTRY_MAX}
                      value={editing.text}
                      disabled={busy}
                      onChange={(ev) => setEditing({ index, text: ev.target.value })}
                    />
                  </label>
                  <span className="rpg-btns">
                    <button
                      type="button"
                      className="rpg-btn pri"
                      disabled={busy || !editing.text.trim()}
                      onClick={() => void save(index, e.text, editing.text.trim())}
                    >
                      Save
                    </button>
                    <button
                      type="button"
                      className="rpg-btn"
                      disabled={busy}
                      onClick={() => setEditing(null)}
                    >
                      Cancel
                    </button>
                  </span>
                </>
              ) : (
                <>
                  <span>{e.text}</span>
                  <span className="rpg-f">
                    {e.by === "seat" ? "Their AI player" : "You"}
                    {when(e.at) ? ` · ${when(e.at)}` : ""}
                  </span>
                  <span className="rpg-btns">
                    <button
                      type="button"
                      className="rpg-btn"
                      disabled={busy}
                      onClick={() => setEditing({ index, text: e.text })}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      className="rpg-btn"
                      disabled={busy}
                      onClick={() => void save(index, e.text, null)}
                    >
                      Delete
                    </button>
                  </span>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {error && <p className="rpg-msg bad">{error}</p>}
      {log !== null && (
        <>
          <label className="tv-field">
            <textarea
              aria-label="New log entry"
              rows={2}
              maxLength={ENTRY_MAX}
              placeholder="A name, a debt, a promise, a lead…"
              value={draft}
              disabled={busy}
              onChange={(ev) => setDraft(ev.target.value)}
            />
          </label>
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy || !draft.trim()}
            onClick={() => void add()}
          >
            Add to log
          </button>
        </>
      )}
    </section>
  );
}
