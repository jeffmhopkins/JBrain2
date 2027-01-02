// A widget's research helper in its sheet (docs/mocks/widget-helpers/sheet-a-tabs.png, the
// owner's pick A): what it looks for, when it runs, its last and next run, Update now, Watch it
// work, its past runs and Remove helper. The schedule editor beside it sets when the widget runs,
// with or without a helper. Watch it work opens the helper's own chat, where a running run's
// steps and thinking stream as deltas and every kept run can be read after it ended.

import { type ReactNode, useContext, useEffect, useState } from "react";
import {
  type WidgetCardState,
  type WidgetHelperLine,
  type WidgetHelperRun,
  type WidgetScheduleLine,
  api,
} from "../api/client";
import { OpenChatContext } from "./openChat";
import { changeLiveWidget } from "./views/liveWidget";

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
// The box's spacings for an every-few-hours schedule (widgetschedule.EVERY_HOURS): each divides
// the day, so the runs fall at the same local times every day.
const EVERY_HOURS = [1, 2, 3, 4, 6, 8, 12];
const FREQ_WORDS = {
  daily: "Every day",
  weekdays: "Weekdays",
  weekly: "Weekly",
  hours: "Every few hours",
} as const;

/** "Today 7:02 AM", "Yesterday 7:02 AM", or "Dec 28, 7:02 AM", in the device's zone. */
export function when(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "";
  const at = new Date(iso);
  const time = at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const diff = Math.round((day(at) - day(now)) / 86_400_000);
  if (diff === 0) return `Today ${time}`;
  if (diff === -1) return `Yesterday ${time}`;
  if (diff === 1) return `Tomorrow ${time}`;
  return `${at.toLocaleDateString([], { month: "short", day: "numeric" })}, ${time}`;
}

/** The chip's words: what the card's bottom row says about its helper. */
export function helperChip(helper: WidgetHelperLine): string {
  if (helper.running) return "Researching…";
  if (helper.stale) return "research · stale";
  if (!helper.produced_at) return "research · none yet";
  return `research ${new Date(helper.produced_at).toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  })}`;
}

/** A failed run in box words, with what the card shows instead. */
export function helperFailed(helper: WidgetHelperLine): string {
  const shown = helper.produced_at
    ? `Showing the last result, ${when(helper.produced_at)}.`
    : "Nothing to show yet.";
  return `Research didn’t finish (${helper.error}). ${shown}`;
}

function runLine(run: WidgetHelperRun): string {
  const how =
    run.status === "running"
      ? "running"
      : run.stop_reason === "cancelled"
        ? "stopped"
        : run.status === "done"
          ? "done"
          : "didn’t finish";
  return [when(run.started_at), how, `${run.steps} step${run.steps === 1 ? "" : "s"}`].join(" · ");
}

/** The device's local date this many days on, as a date input's YYYY-MM-DD. */
function dayAhead(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function ScheduleEditor({
  state,
  onDone,
}: { state: WidgetCardState; onDone: () => void }): ReactNode {
  const now = state.schedule;
  const [freq, setFreq] = useState<WidgetScheduleLine["freq"]>(now?.freq ?? "weekdays");
  const [times, setTimes] = useState<string[]>(now?.times.length ? now.times : ["07:00"]);
  const [days, setDays] = useState<number[]>(now?.days.length ? now.days : [1]);
  const [every, setEvery] = useState<number>(now?.every || 6);
  const [until, setUntil] = useState<string>(now?.until ?? "");
  const hours = freq === "hours";
  // Every few hours keeps one time, the first run's; the others are a day's worth of times.
  const shown = hours ? times.slice(0, 1) : times;
  const save = async () => {
    const body = {
      freq,
      times: shown.filter(Boolean),
      days: freq === "weekly" ? days : [],
      until: until || null,
      ...(hours ? { every } : {}),
    };
    if (await changeLiveWidget(state.id, () => api.setWidgetSchedule(state.id, body))) onDone();
  };
  const off = async () => {
    if (await changeLiveWidget(state.id, () => api.setWidgetSchedule(state.id, null))) onDone();
  };
  return (
    <fieldset className="wg-sched">
      <legend className="wg-lab">When it runs</legend>
      <div className="seg-row wg-sched-freq" aria-label="How often">
        {(["daily", "weekdays", "weekly", "hours"] as const).map((f) => (
          <button
            key={f}
            type="button"
            aria-pressed={freq === f}
            className={`seg${freq === f ? " seg-on" : ""}`}
            onClick={() => setFreq(f)}
          >
            {FREQ_WORDS[f]}
          </button>
        ))}
      </div>
      {freq === "weekly" && (
        <div className="wg-sched-days" aria-label="Days">
          {DAYS.map((d, i) => (
            <label key={d} className="wg-sched-day">
              <input
                type="checkbox"
                checked={days.includes(i)}
                onChange={(e) =>
                  setDays((cur) =>
                    e.target.checked ? [...cur, i].sort() : cur.filter((x) => x !== i),
                  )
                }
              />
              {d}
            </label>
          ))}
        </div>
      )}
      {hours && (
        <div className="wg-row">
          <label className="wg-lab" htmlFor={`wg-every-${state.id}`}>
            Every
          </label>
          <select
            id={`wg-every-${state.id}`}
            value={every}
            onChange={(e) => setEvery(Number(e.target.value))}
          >
            {EVERY_HOURS.map((h) => (
              <option key={h} value={h}>
                {h === 1 ? "hour" : `${h} hours`}
              </option>
            ))}
          </select>
        </div>
      )}
      {shown.map((t, i) => (
        <div className="wg-row" key={`${i}-${times.length}`}>
          <label className="wg-lab" htmlFor={`wg-time-${state.id}-${i}`}>
            {hours ? "Starting" : i === 0 ? "At" : "And at"}
          </label>
          <input
            id={`wg-time-${state.id}-${i}`}
            type="time"
            value={t}
            onChange={(e) => setTimes((cur) => cur.map((x, j) => (j === i ? e.target.value : x)))}
          />
          {shown.length > 1 && (
            <button
              type="button"
              className="wg-btn wg-mini"
              aria-label={`Remove ${t}`}
              onClick={() => setTimes((cur) => cur.filter((_, j) => j !== i))}
            >
              ✕
            </button>
          )}
        </div>
      ))}
      <div className="wg-row">
        <label className="wg-lab" htmlFor={`wg-until-${state.id}`}>
          Until
        </label>
        <input
          id={`wg-until-${state.id}`}
          type="date"
          min={dayAhead(0)}
          max={dayAhead(366)}
          value={until}
          onChange={(e) => setUntil(e.target.value)}
        />
        {until && (
          <button
            type="button"
            className="wg-btn wg-mini"
            aria-label="Run with no end"
            onClick={() => setUntil("")}
          >
            ✕
          </button>
        )}
      </div>
      <div className="wg-btns">
        {!hours && times.length < 4 && (
          <button
            type="button"
            className="wg-btn"
            onClick={() => setTimes((cur) => [...cur, "12:00"])}
          >
            Add a time
          </button>
        )}
        {now && (
          <button type="button" className="wg-btn" onClick={() => void off()}>
            Turn off
          </button>
        )}
        <button type="button" className="wg-btn go" onClick={() => void save()}>
          Save
        </button>
      </div>
    </fieldset>
  );
}

/** The schedule's line: its words with an Edit that opens the editor in place. */
export function ScheduleRow({ state }: { state: WidgetCardState }): ReactNode {
  const [editing, setEditing] = useState(false);
  if (editing) return <ScheduleEditor state={state} onDone={() => setEditing(false)} />;
  return (
    <div className="wg-hrow">
      <span className="wg-lab">Runs</span>
      <span className="wg-hval">
        {state.schedule ? state.schedule.words : "Not on a schedule"}
        {state.schedule?.ended && <small className="wg-hsub">Its last day has passed.</small>}
        {state.schedule && state.schedule.failures >= 3 && (
          <small className="wg-hsub warn">The last {state.schedule.failures} runs failed.</small>
        )}
      </span>
      <button type="button" className="wg-btn wg-mini" onClick={() => setEditing(true)}>
        {state.schedule ? "Edit" : "Set"}
      </button>
    </div>
  );
}

export function HelperTab({ state }: { state: WidgetCardState }): ReactNode {
  const helper = state.helper;
  const chat = useContext(OpenChatContext);
  const [runs, setRuns] = useState<WidgetHelperRun[] | null>(null);
  const [removing, setRemoving] = useState(false);
  const running = helper?.running === true;
  useEffect(() => {
    // Read again when a run starts or ends, so the list shows it.
    void running;
    let live = true;
    api.widgetResearchRuns(state.id).then(
      (got) => live && setRuns(got),
      () => live && setRuns([]),
    );
    return () => {
      live = false;
    };
  }, [state.id, running]);
  if (!helper) return null;
  const helperChat = helper.session_id;
  const open = helperChat && chat ? () => chat.open(helperChat) : null;
  return (
    <div className="wg-helper">
      <p className="wg-hbrief">
        {helper.brief}
        <small className="wg-hsub">
          Each of up to {helper.rows} row{helper.rows === 1 ? "" : "s"}: {helper.shape}.
          {helper.queries.length > 0 &&
            (helper.mode === "fixed" ? (
              <> Searches only {helper.queries.map((q) => `“${q}”`).join(", ")}, word for word.</>
            ) : (
              <> Starts from {helper.queries.map((q) => `“${q}”`).join(", ")}.</>
            ))}
        </small>
      </p>
      <ScheduleRow state={state} />
      <div className="wg-hrow">
        <span className="wg-lab">Last</span>
        <span className="wg-hval">
          {running ? "Researching now" : helper.produced_at ? when(helper.produced_at) : "Not yet"}
          {helper.produced_at && (
            <small className="wg-hsub">
              {[`${helper.items} row${helper.items === 1 ? "" : "s"}`, helper.hosts.join(", ")]
                .filter(Boolean)
                .join(" · ")}
            </small>
          )}
          {helper.error && !running && <small className="wg-hsub warn">{helper.error}</small>}
        </span>
      </div>
      {state.schedule?.next_run_at && (
        <div className="wg-hrow">
          <span className="wg-lab">Next</span>
          <span className="wg-hval">{when(state.schedule.next_run_at)}</span>
        </div>
      )}
      <div className="wg-btns">
        <button
          type="button"
          className="wg-btn go"
          disabled={running}
          onClick={() => void changeLiveWidget(state.id, () => api.updateWidgetResearch(state.id))}
        >
          Update now
        </button>
        <button type="button" className="wg-btn ask" disabled={!open} onClick={() => open?.()}>
          {running && helper.mode === "agent" ? "Watch it live" : "Watch it work"}
        </button>
      </div>
      {runs && runs.length > 0 && (
        <>
          <p className="wg-fine wg-hpast">Past runs, each kept with its steps and thinking:</p>
          <ul className="wg-hruns" aria-label="Past runs">
            {runs.map((r) => (
              <li key={r.run_id}>
                <button type="button" disabled={!open} onClick={() => open?.()}>
                  {runLine(r)}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      {removing ? (
        <div className="wg-btns">
          <button type="button" className="wg-btn" onClick={() => setRemoving(false)}>
            Keep it
          </button>
          <button
            type="button"
            className="wg-btn wg-danger"
            onClick={() =>
              void changeLiveWidget(state.id, () => api.removeWidgetResearch(state.id))
            }
          >
            Remove it and its runs
          </button>
        </div>
      ) : (
        <button type="button" className="wg-btn wg-danger" onClick={() => setRemoving(true)}>
          Remove helper
        </button>
      )}
    </div>
  );
}
