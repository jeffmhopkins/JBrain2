// A chat's cameras, a row of its Settings tab whose sheet holds the switches
// (docs/plans/DOOR_TALK_PLAN.md A1b, mock 8 in docs/mocks/door-talk/mock.html). A camera
// switched on here gets stills and moves without asking in this chat; hearing and speaking
// always go through the timed card, and the chat holding a camera's microphone and speaker
// says so on the row, its sheet holding the Stop.
import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, type ChatCameras, api } from "../api/client";
import { SettingRow, SettingSheet } from "./SettingRow";

function minutesLeft(until: number, now: number): string {
  const mins = Math.max(1, Math.round((until - now) / 60));
  if (mins < 60) return `${mins} min left`;
  const hours = Math.round(mins / 60);
  return hours < 48 ? `${hours} h left` : `${Math.round(hours / 24)} days left`;
}

export function ChatCamerasSection({
  chatId,
  load = api.chatCameras,
  switchCamera = api.switchChatCamera,
  release = api.releaseCameraTalk,
  now = () => Date.now() / 1000,
}: {
  chatId: string;
  load?: (chatId: string) => Promise<ChatCameras>;
  switchCamera?: (chatId: string, cameraId: string, on: boolean) => Promise<void>;
  release?: (cameraId: string) => Promise<void>;
  now?: () => number;
}): ReactNode {
  const [state, setState] = useState<ChatCameras | null>(null);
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

  if (!state || state.cameras.length === 0) return null;
  const at = now();
  const on = state.cameras.filter((c) => c.on).length;
  const held = state.cameras.find((c) => c.talk_until !== null);
  const value = held?.talk_until
    ? `Mic on · ${minutesLeft(held.talk_until, at)}`
    : on
      ? `${on} of ${state.cameras.length} on`
      : "Ask first";
  return (
    <>
      <SettingRow
        title="Cameras"
        value={value}
        changed={on > 0 || held !== undefined}
        onOpen={() => setOpen(true)}
      />
      {open && (
        <SettingSheet title="Cameras in this chat" onClose={() => setOpen(false)}>
          <div className="cp-group">
            {state.cameras.map((c) => (
              <div key={c.id} className="settings-switch-row pc-row cp-switch">
                <span className="settings-meta">
                  <b>{c.name}</b>
                  <br />
                  {c.on
                    ? c.until !== null
                      ? `stills and moves without asking · this run, ${minutesLeft(c.until, at)}`
                      : "stills and moves without asking"
                    : "asks you first"}
                </span>
                <button
                  type="button"
                  role="switch"
                  aria-label={`Camera ${c.name} in this chat`}
                  aria-checked={c.on}
                  disabled={busy}
                  className={`settings-switch${c.on ? " on" : ""}`}
                  onClick={() => void act(() => switchCamera(chatId, c.id, !c.on))}
                >
                  <span className="knob" />
                </button>
              </div>
            ))}
          </div>
          {state.audio && (
            <>
              <p className="cp-sheet-label">Mic and speaker</p>
              <div className="cp-group">
                {state.cameras.map((c) => (
                  <div key={c.id} className="cp-row">
                    <span className="cp-meta">
                      <b>{c.name}</b>
                      <small>
                        {c.talk_until !== null
                          ? `this chat holds it · ${minutesLeft(c.talk_until, at)}`
                          : c.talk_elsewhere
                            ? "another chat holds it"
                            : "asks you each time"}
                      </small>
                    </span>
                    {c.talk_until !== null && (
                      <button
                        type="button"
                        className="plan-mini"
                        disabled={busy}
                        aria-label={`Stop this chat using camera ${c.name}'s mic and speaker`}
                        onClick={() => void act(() => release(c.id))}
                      >
                        Stop
                      </button>
                    )}
                  </div>
                ))}
              </div>
              <p className="cp-sheet-hint">
                Hearing and talking always need your OK on a card, for a set time or this chat.
              </p>
            </>
          )}
          {error && <p className="pc-error">{error}</p>}
        </SettingSheet>
      )}
    </>
  );
}
