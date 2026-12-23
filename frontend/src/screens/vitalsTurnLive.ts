// Box vitals' turn peek, kept live from the turn's own event stream (owner 2026-12-23: the
// opened card "is kind of blocky and kind of stepping on itself" while it was re-read every
// two seconds). The sheet reads the turn once, then folds the events that follow that read
// into it, so thinking and words arrive as the chat shows them.

import type { ChatEvent } from "../agent/types";
import type { TurnPeek, TurnTool } from "../api/client";

/** As the server cuts them (vitals_turns: _ARG_MAX, _RESULT_MAX). */
const ARG_MAX = 120;
const RESULT_MAX = 300;

type Round = TurnPeek["rounds"][number];

function clip(value: string, limit: number): string {
  const v = value.trim();
  return v.length <= limit ? v : `${v.slice(0, limit - 1).trimEnd()}…`;
}

/** The one argument that says what a call was about: its first short string. */
function argOf(args: Record<string, unknown>): string {
  for (const value of Object.values(args)) {
    if (typeof value === "string" && value.trim() !== "") return clip(value, ARG_MAX);
  }
  return "";
}

/** The round being written. A round ends with its tool calls, so words after them open the
 *  next one. */
function open(rounds: Round[]): [Round[], Round] {
  const last = rounds.at(-1);
  if (last !== undefined && last.tools.length === 0) return [rounds.slice(0, -1), last];
  return [rounds, { reasoning: "", text: "", tools: [] }];
}

function withOpen(peek: TurnPeek, change: (round: Round) => Round): TurnPeek {
  const [before, round] = open(peek.rounds);
  return { ...peek, rounds: [...before, change(round)] };
}

function mapTools(peek: TurnPeek, id: string, change: (tool: TurnTool) => TurnTool): TurnPeek {
  return {
    ...peek,
    rounds: peek.rounds.map((r) =>
      r.tools.some((t) => t.id === id)
        ? { ...r, tools: r.tools.map((t) => (t.id === id ? change(t) : t)) }
        : r,
    ),
  };
}

/** `peek` with one more of its turn's events in it. `started` holds when each tool call was
 *  seen, so its row can say how long it took; `now` is this event's arrival. */
export function foldPeek(
  peek: TurnPeek,
  event: ChatEvent,
  started: Map<string, number>,
  now: number,
): TurnPeek {
  switch (event.type) {
    case "text_delta":
      return withOpen(peek, (r) => ({ ...r, text: r.text + event.text }));
    case "reasoning_delta":
      return withOpen(peek, (r) => ({ ...r, reasoning: r.reasoning + event.text }));
    case "reasoning_reclassify":
      // The answer's newest run was thinking after all (the local harmony route).
      return withOpen(peek, (r) =>
        r.text.endsWith(event.text)
          ? {
              ...r,
              text: r.text.slice(0, r.text.length - event.text.length),
              reasoning: r.reasoning + event.text,
            }
          : r,
      );
    case "tool_call": {
      started.set(event.id, now);
      // A round's calls are all on record once they are known, before they run one by one, so
      // a read between them already lists the ones whose events are still to come.
      if (peek.rounds.some((r) => r.tools.some((t) => t.id === event.id))) return peek;
      const tool: TurnTool = {
        id: event.id,
        name: event.name,
        arg: argOf(event.arguments),
        result: "",
        ok: null,
        ms: null,
      };
      return withOpen(peek, (r) => ({ ...r, tools: [...r.tools, tool] }));
    }
    case "tool_result": {
      const at = started.get(event.tool_call_id);
      return mapTools(peek, event.tool_call_id, (t) => ({
        ...t,
        ok: event.ok,
        // As the server picks it: an empty brief falls back on the summary.
        result: clip(event.result_brief || event.summary, RESULT_MAX),
        ms: at === undefined ? null : Math.max(0, now - at),
      }));
    }
    case "done":
      return { ...peek, running: false };
    default:
      return peek;
  }
}
