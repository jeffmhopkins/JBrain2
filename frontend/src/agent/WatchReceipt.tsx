// The watch receipt (docs/plans/WIDGETS_PLAN.md §6, §7; mock docs/mocks/widgets/watch-receipt.png):
// the card a `widget watch` leaves in the chat. It reads the watch's newest state on mount, so an
// old turn's receipt says paused or ended rather than what it said when drawn. A running watch has
// Pause (or Resume) and Stop; one Dave asked for has Allow and Don't, bound to the cadence, end and
// rules the card showed (`digest`). The server holds every rule. It names its watch
// (`data-watch`), so a tap on the watch elsewhere opens the chat here (`watchJump.ts`).

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, type WatchStanding, type WatchState, api } from "../api/client";
import type { ViewProps } from "./views/registry";
import { watchTitle } from "./watchWords";

function str(v: unknown): string {
  return typeof v === "string" ? v : "";
}

function seed(data: Record<string, unknown>): WatchState | null {
  const id = str(data.watch_id);
  if (!id || !str(data.expires_at)) return null;
  const state = str(data.state);
  return {
    id,
    session_id: str(data.session_id),
    widget_id: str(data.widget_id),
    name: str(data.name) || "widget",
    title: str(data.title),
    state: (["asking", "watching", "paused", "ended"].includes(state)
      ? state
      : "watching") as WatchStanding,
    every_seconds: Number(data.every_seconds) || 60,
    expires_at: str(data.expires_at),
    push_when: str(data.push_when),
    wake_when: str(data.wake_when),
    hold: Number(data.hold) || 1,
    digest: str(data.digest),
    code_changed: data.code_changed === true,
    pushes_today: 0,
    wakes_today: 0,
    failing: false,
    last_error: null,
    last_run_at: null,
  };
}

function cadence(seconds: number): string {
  if (seconds % 60 !== 0) return `Every ${seconds} s`;
  const min = seconds / 60;
  return min === 1 ? "Every minute" : `Every ${min} min`;
}

function until(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return iso;
  const sameDay = at.toDateString() === new Date().toDateString();
  const time = at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return sameDay ? time : `${at.toLocaleDateString([], { weekday: "short" })} ${time}`;
}

/** How often it fires, from the box's own rules: once per thing, again after it clears. */
function fires(hold: number): string {
  const held = hold > 1 ? `after ${hold} runs in a row, ` : "";
  return `${held}once per alert, again only after it clears`;
}

function why(reason: string): string {
  if (reason === "outside")
    return "Asked after Dave read outside text (a page, mail or file), so it waits for you.";
  return "Asked from a run you didn’t start, so it waits for you.";
}

/** jerv's `watch_receipt` card. */
export function WatchReceiptCard({ data }: ViewProps): ReactNode {
  const first = seed(data);
  const [watch, setWatch] = useState<WatchState | null>(first);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // The newest state couldn't be read (offline, the box restarting): say so, not "Not watching".
  const [unread, setUnread] = useState(false);
  const id = first?.id;
  const reason = str(data.reason);

  const read = useCallback(async (watchId: string, live: () => boolean = () => true) => {
    try {
      const w = await api.watch(watchId);
      if (!live()) return;
      setWatch(w);
      setUnread(false);
    } catch (err) {
      if (!live()) return;
      if (err instanceof ApiError && err.status === 404) {
        // A watch whose widget was deleted is gone with it: the receipt reads as ended.
        setWatch((w) => (w ? { ...w, state: "ended" } : w));
        setUnread(false);
      } else setUnread(true);
    }
  }, []);

  useEffect(() => {
    if (!id) return;
    let live = true;
    void read(id, () => live);
    return () => {
      live = false;
    };
  }, [id, read]);

  const act = useCallback(
    async (go: () => Promise<WatchState>) => {
      if (busy || !id) return;
      setBusy(true);
      setError("");
      try {
        setWatch(await go());
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.");
        const fresh = await api.watch(id).catch(() => null);
        if (fresh) setWatch(fresh);
      } finally {
        setBusy(false);
      }
    },
    [busy, id],
  );

  if (!first || !watch) return null;
  if (unread)
    return (
      <div className="pc-receipt ft-receipt wr-unread" data-watch={watch.id}>
        <span className="pc-receipt-txt" role="alert">
          Couldn’t read where the <b>{watchTitle(watch)}</b> watch stands.
        </span>
        <button type="button" className="wr-retry" onClick={() => id && void read(id)}>
          Try again
        </button>
      </div>
    );
  const digest = first.digest;
  if (watch.state === "ended")
    return (
      <div className="pc-receipt ft-receipt wr-ended" data-watch={watch.id}>
        <span className="pc-receipt-txt">
          <b>Not watching</b> · {watchTitle(watch)}
        </span>
      </div>
    );
  const asking = watch.state === "asking";
  const stale = asking && watch.digest !== digest;
  return (
    <div className={`wr-card ${watch.state}`} data-watch={watch.id}>
      <div className="wr-head">
        <span className={`wg-dot ${watch.state}`} aria-hidden="true" />
        <span className="wr-title">
          {asking ? "Watch " : watch.state === "paused" ? "Paused " : "Watching "}
          <span className="wg-name">{watchTitle(watch)}</span>
          {asking ? "?" : ""}
        </span>
        <output className="wr-chip">{cadence(watch.every_seconds)}</output>
      </div>
      <dl className="wr-rows">
        <dt>Until</dt>
        <dd>{until(watch.expires_at)}</dd>
        {watch.push_when && (
          <>
            <dt>Push</dt>
            <dd>{watch.push_when}</dd>
          </>
        )}
        {watch.wake_when && (
          <>
            <dt>Wake Dave</dt>
            <dd>{watch.wake_when}</dd>
          </>
        )}
        <dt>Fires</dt>
        <dd>{fires(watch.hold)}</dd>
      </dl>
      {watch.failing && (
        <p className="wg-err" role="alert">
          Its last runs failed; it keeps trying every 5 min.
          {watch.last_error ? ` ${watch.last_error}` : ""}
        </p>
      )}
      {asking && watch.code_changed && !stale && (
        <p className="wg-err" role="note">
          Its code changed since you last approved it: a run you didn’t start saved it.
        </p>
      )}
      {asking && (
        <p className="ft-fine">{stale ? "A newer card asks about this watch." : why(reason)}</p>
      )}
      <div className="wr-acts">
        {asking ? (
          <>
            <button
              type="button"
              className="wr-btn go"
              disabled={busy || stale}
              onClick={() => void act(() => api.answerWatch(watch.id, "approve", digest))}
            >
              Allow
            </button>
            <button
              type="button"
              className="wr-btn stop"
              disabled={busy || stale}
              onClick={() => void act(() => api.answerWatch(watch.id, "decline", digest))}
            >
              Don’t
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              className="wr-btn"
              disabled={busy}
              onClick={() =>
                void act(() =>
                  api.changeWatch(watch.id, watch.state === "paused" ? "resume" : "pause"),
                )
              }
            >
              {watch.state === "paused" ? "Resume" : "Pause"}
            </button>
            <button
              type="button"
              className="wr-btn stop"
              disabled={busy}
              onClick={() => void act(() => api.changeWatch(watch.id, "stop"))}
            >
              Stop
            </button>
          </>
        )}
      </div>
      {error && (
        <p className="pc-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
