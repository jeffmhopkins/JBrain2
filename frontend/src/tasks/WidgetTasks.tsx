// The Tasks page's *Widgets* view (docs/plans/WIDGET_HELPERS_PLAN.md §6, W3c): every widget on
// the box with a schedule or a research helper, under its chat, with the box's helper count
// (N of 8) and Pause all helpers. The box holds the cap and the pause; this shows them and sends
// the owner's taps. A tap on a row opens the widget's chat.

import { type ReactNode, useState } from "react";
import { helperChip, helperFailed, when } from "../agent/WidgetHelperTab";
import {
  ApiError,
  type StandingWidget,
  type WidgetTasks,
  api,
  generatedImageSmallUrl,
} from "../api/client";

/** The rows grouped under their chat, in the order the box listed them. */
export function byChat(
  rows: StandingWidget[],
): { id: string; title: string; rows: StandingWidget[] }[] {
  const out: { id: string; title: string; rows: StandingWidget[] }[] = [];
  for (const w of rows) {
    const last = out[out.length - 1];
    if (last && last.id === w.session_id) last.rows.push(w);
    else out.push({ id: w.session_id, title: w.chat_title || "Untitled chat", rows: [w] });
  }
  return out;
}

/** The row's small print: when it runs, and when next. */
export function runsWords(w: StandingWidget): string {
  if (!w.schedule) return "No schedule: it researches only on Update now";
  const next = w.schedule.next_run_at ? `, next ${when(w.schedule.next_run_at)}` : "";
  return `Runs ${w.schedule.words}${next}`;
}

export function WidgetTasksSection({
  data,
  onOpenChat,
  onChanged,
}: {
  data: WidgetTasks;
  onOpenChat: (sessionId: string, agent: string) => void;
  /** The list after Pause all or Resume, as the box answered it. */
  onChanged: (next: WidgetTasks) => void;
}): ReactNode {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const scheduled = data.widgets.filter((w) => w.schedule).length;

  async function toggle() {
    setBusy(true);
    setError(null);
    try {
      onChanged(await api.pauseWidgetHelpers(data.paused ? "resume" : "pause"));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "That didn’t go through. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="tw ct-tab" aria-label="Widgets">
      <div className="wt-head">
        <p className="tw-lead">
          {data.helpers} of {data.max_helpers} helpers on the box · {scheduled} scheduled{" "}
          {scheduled === 1 ? "widget" : "widgets"}
        </p>
        {(data.helpers > 0 || data.paused) && (
          <button type="button" className="wt-pause" disabled={busy} onClick={() => void toggle()}>
            {data.paused ? "Resume helpers" : "Pause all helpers"}
          </button>
        )}
      </div>
      {data.paused && (
        <p className="wt-paused">
          Helpers are paused. Widgets still run on schedule, on their last result.
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {byChat(data.widgets).map((chat) => (
        <div key={chat.id} className="wt-chat">
          <h3 className="wt-chat-title">{chat.title}</h3>
          <div className="tw-list">
            {chat.rows.map((w) => (
              <button
                type="button"
                key={w.id}
                className="tw-row wt-row"
                onClick={() => onOpenChat(w.session_id, w.agent)}
              >
                {w.image_id ? (
                  <img className="wt-pic" src={generatedImageSmallUrl(w.image_id, 640)} alt="" />
                ) : (
                  <span className="wt-pic" />
                )}
                <span className="tw-meta">
                  <b>{w.title}</b>
                  <small>{runsWords(w)}</small>
                  {w.helper?.error && <small className="wt-failed">{helperFailed(w.helper)}</small>}
                  {!w.approved && <small>Waits for your OK in its chat</small>}
                </span>
                {w.helper && (
                  <span className={`wt-hchip${w.helper.stale ? " stale" : ""}`}>
                    {data.paused && !w.helper.running ? "paused" : helperChip(w.helper)}
                  </span>
                )}
              </button>
            ))}
          </div>
        </div>
      ))}
    </section>
  );
}
