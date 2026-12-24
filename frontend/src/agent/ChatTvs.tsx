// A chat's TVs, a row of its Settings tab whose sheet holds the switches (owner 2026-12-24:
// "an option to allow it to cast to a given TV always or all TVs always without a card
// notification"). A TV switched on here takes Jerv's pictures, words and videos without a
// card in this chat; All TVs reaches sets added later too. A camera's live picture still asks
// each time, and a TV a card or a task run allowed for a while shows here, to be taken back.
import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, type ChatTvs, api } from "../api/client";
import { SettingRow, SettingSheet } from "./SettingRow";

function daysLeft(until: number, now: number): string {
  const hours = Math.max(1, Math.round((until - now) / 3600));
  return hours < 48 ? `${hours} h left` : `${Math.round(hours / 24)} days left`;
}

export function ChatTvsSection({
  chatId,
  load = api.chatTvs,
  switchAll = api.switchChatAllTvs,
  switchTv = api.switchChatTv,
  now = () => Date.now() / 1000,
}: {
  chatId: string;
  load?: (chatId: string) => Promise<ChatTvs>;
  switchAll?: (chatId: string, on: boolean) => Promise<void>;
  switchTv?: (chatId: string, tvId: string, on: boolean) => Promise<void>;
  now?: () => number;
}): ReactNode {
  const [state, setState] = useState<ChatTvs | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);

  const reload = useCallback(async () => {
    try {
      setState(await load(chatId));
    } catch {
      setState(null);
    }
  }, [chatId, load]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function act(step: () => Promise<void>): Promise<void> {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await step();
      await reload();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.");
    } finally {
      setBusy(false);
    }
  }

  // No TVs and nothing switched on: there is nothing to allow here.
  if (!state || (state.tvs.length === 0 && !state.all)) return null;
  const at = now();
  const on = state.tvs.filter((t) => t.on);
  const value = state.all
    ? "All TVs"
    : on.length === 0
      ? "Asks first"
      : on.length === 1
        ? (on[0]?.name ?? "1 TV")
        : `${on.length} TVs`;
  return (
    <>
      <SettingRow
        title="Cast to TVs"
        value={value}
        changed={state.all || on.length > 0}
        onOpen={() => setOpen(true)}
      />
      {open && (
        <SettingSheet title="Casting to TVs in this chat" onClose={() => setOpen(false)}>
          <div className="cp-group">
            <div className="settings-switch-row pc-row cp-switch">
              <span className="settings-meta">
                <b>All TVs</b>
                <br />
                {state.all ? "casts without asking, new TVs too" : "each TV as set below"}
              </span>
              <button
                type="button"
                role="switch"
                aria-label="Cast to all TVs in this chat without asking"
                aria-checked={state.all}
                disabled={busy}
                className={`settings-switch${state.all ? " on" : ""}`}
                onClick={() => void act(() => switchAll(chatId, !state.all))}
              >
                <span className="knob" />
              </button>
            </div>
          </div>
          {state.tvs.length > 0 && (
            <>
              <p className="cp-sheet-label">One TV at a time</p>
              <div className="cp-group">
                {state.tvs.map((t) => (
                  <div key={t.id} className="settings-switch-row pc-row cp-switch">
                    <span className="settings-meta">
                      <b>{t.name}</b>
                      <br />
                      {state.all
                        ? "on with All TVs"
                        : t.always
                          ? "casts without asking"
                          : t.until !== null
                            ? `allowed for now · ${daysLeft(t.until, at)}`
                            : "asks you first"}
                    </span>
                    <button
                      type="button"
                      role="switch"
                      aria-label={`Cast to ${t.name} in this chat without asking`}
                      aria-checked={t.on}
                      disabled={busy || state.all}
                      className={`settings-switch${t.on ? " on" : ""}`}
                      onClick={() => void act(() => switchTv(chatId, t.id, !t.on))}
                    >
                      <span className="knob" />
                    </button>
                  </div>
                ))}
              </div>
            </>
          )}
          <p className="cp-sheet-hint">
            {state.reachable
              ? "A camera’s live picture still asks you each time."
              : "The box can’t see its TVs right now, so only those already on show here."}
          </p>
          {error && <p className="pc-error">{error}</p>}
        </SettingSheet>
      )}
    </>
  );
}
