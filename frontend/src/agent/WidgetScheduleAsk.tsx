// jerv's `widget_schedule_ask` card: a schedule jerv set after reading outside text, which takes
// only once the owner taps Allow. The tap sends the card's own stored schedule through the
// owner's schedule route, so what runs is exactly the words the card shows.

import { type ReactNode, useState } from "react";
import { api } from "../api/client";
import { useLive } from "./WidgetCard";
import { changeLiveWidget } from "./views/liveWidget";
import "./widgetScheduleAsk.css";
import type { ViewProps } from "./views/registry";

interface Asked {
  id: string;
  title: string;
  words: string;
  outside: string;
  researches: boolean;
  schedule: { freq: string; times: string[]; days: number[]; every?: number; until?: string };
}

function seed(data: Record<string, unknown>): Asked | null {
  const s = data.schedule as Asked["schedule"] | undefined;
  const id = typeof data.widget_id === "string" ? data.widget_id : "";
  if (!id || !s || typeof s.freq !== "string" || !Array.isArray(s.times)) return null;
  return {
    id,
    title: String(data.title || data.name || "the widget"),
    words: String(data.words || ""),
    outside: typeof data.outside === "string" ? data.outside : "",
    researches: data.researches === true,
    schedule: s,
  };
}

export function WidgetScheduleAskCard({ data }: ViewProps): ReactNode {
  const asked = seed(data);
  const [state, setState] = useState<"ask" | "busy" | "done" | "no">("ask");
  const [failed, setFailed] = useState(false);
  // The box's own words when the tap was refused (a passed day, a deleted widget).
  const error = useLive(asked?.id ?? null)?.error;
  if (!asked) return null;
  const allow = async () => {
    setState("busy");
    const { freq, times, days, every, until } = asked.schedule;
    const body = {
      freq,
      times,
      days: days ?? [],
      until: until ?? null,
      ...(every ? { every } : {}),
    };
    const done = await changeLiveWidget(asked.id, () => api.setWidgetSchedule(asked.id, body));
    setFailed(!done);
    setState(done ? "done" : "ask");
  };
  if (state === "done" || state === "no")
    return (
      <div className="pc-receipt ft-receipt wsa-done">
        <span className="pc-receipt-txt">
          {state === "done" ? (
            <>
              <b>{asked.title}</b> runs {asked.words}.
            </>
          ) : (
            <>
              <b>{asked.title}</b> stays off a schedule.
            </>
          )}
        </span>
      </div>
    );
  return (
    <div className="pc-receipt ft-receipt wsa-ask">
      <span className="pc-receipt-txt">
        Run <b>{asked.title}</b> {asked.words}
        {asked.schedule.until ? "" : ", with no end day"}?
        <small className="wsa-why">
          {asked.researches
            ? "Each run researches the web with its helper, then fetches its allowed sources and redraws it."
            : "Each run fetches its allowed sources and redraws it, with no Jerv turn."}{" "}
          Jerv asked after reading outside text
          {asked.outside ? ` (${asked.outside})` : ""}, so it waits for you.
        </small>
      </span>
      {failed && (
        <span className="wg-err" role="alert">
          {error || "Couldn’t set it. Try again."}
        </span>
      )}
      <div className="wg-btns">
        <button
          type="button"
          className="wg-btn go"
          disabled={state === "busy"}
          onClick={() => void allow()}
        >
          Allow
        </button>
        <button type="button" className="wg-btn" onClick={() => setState("no")}>
          Don’t
        </button>
      </div>
    </div>
  );
}
