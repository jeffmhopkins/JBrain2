// A helper's own chat, opened from its lane in the parent's turn (owner 2026-12-19: "the
// clicking of them brings to that entire chat view"). A helper that is still working has
// nothing stored yet (its turn is persisted when it settles, backend agent/spawn.py
// `_persist_child`), and it is not a live run the chat can reattach to: its work streams
// only through the parent's `subagent_*` events. So while it works, its chat is drawn from
// that fan child, live, in the same bubble a jerv turn uses; once it settles, its stored
// transcript is read in (useFullBrain).

import type { SubagentChild, ToolActivity, TranscriptMessage } from "./transcript";
import type { ViewPayload } from "./types";
import { STEP_VIEWS } from "./views/registry";

/** The fan child with this session id in a chat's buffer, if any turn there spawned it. */
export function findHelper(
  messages: readonly TranscriptMessage[] | undefined,
  childId: string,
): SubagentChild | null {
  for (const m of messages ?? []) {
    for (const t of m.tools) {
      const c = t.fan?.children.find((k) => k.childId === childId);
      if (c) return c;
    }
  }
  return null;
}

const ARG_KEY: Record<string, string> = {
  web_search: "query",
  web_fetch: "url",
  ask_jerv: "question",
  report_progress: "note",
  tell_helper: "text",
  work_step: "step",
  message_helper: "text",
};

/** The brief jerv gave this helper, off the call that started it: each task there carries its
 * label and brief. Labels are not checked unique, so a label two tasks share names no brief
 * rather than maybe the wrong one. */
export function helperBrief(
  messages: readonly TranscriptMessage[] | undefined,
  childId: string,
): string | null {
  for (const m of messages ?? []) {
    for (const t of m.tools) {
      const c = t.fan?.children.find((k) => k.childId === childId);
      if (!c) continue;
      const tasks = t.args?.tasks;
      if (!Array.isArray(tasks)) return null;
      const same = tasks.filter(
        (task) =>
          task && typeof task === "object" && (task as { label?: unknown }).label === c.label,
      );
      // A reopened child's task often names no label (the backend makes up "X recheck 1"):
      // a fan starts its children in task order, so the child's place picks its task.
      const at = t.fan?.children.indexOf(c) ?? -1;
      const byPlace =
        same.length === 0 && tasks.length === t.fan?.children.length ? [tasks[at]] : [];
      const one = same.length === 1 ? same : byPlace;
      const brief =
        one.length === 1 ? (one[0] as { brief?: unknown } | undefined)?.brief : undefined;
      return typeof brief === "string" && brief.trim() ? brief : null;
    }
  }
  return null;
}

/** The helper's turn as one assistant message: its thinking with each search or fetch
 * placed where it ran, then its answer (streaming while it works, the summary once done),
 * after jerv's brief when it is known. */
export function helperTranscript(c: SubagentChild, brief?: string | null): TranscriptMessage[] {
  let reasoning = "";
  const tools: ToolActivity[] = [];
  const views: ViewPayload[] = [];
  for (const [i, it] of (c.liveTrace ?? []).entries()) {
    if (it.kind === "reasoning") {
      reasoning += it.text;
      continue;
    }
    // A card the step made follows the child's cards in step order, after its words (a
    // child's steps carry no answer offset); a step's own view (a code run) stays on its row.
    const stepView = it.view && STEP_VIEWS.has(it.view.view) ? it.view : undefined;
    if (it.view && !stepView) views.push({ ...it.view, tool_call_id: `${c.childId}-${i}` });
    tools.push({
      ...(stepView ? { view: stepView } : {}),
      id: `${c.childId}-${i}`,
      name: it.name,
      ok: it.ok,
      args: it.arg ? { [ARG_KEY[it.name] ?? "arg"]: it.arg } : {},
      reasoningOffset: reasoning.length,
    });
  }
  const running = c.status === "running";
  const text = running ? (c.liveText ?? "") : (c.summary ?? c.liveText ?? "");
  const lead: TranscriptMessage[] = brief
    ? [
        {
          role: "user",
          text: brief,
          tools: [],
          views: [],
          streaming: false,
          reasoning: "",
          thinking: false,
        },
      ]
    : [];
  return [
    ...lead,
    {
      role: "assistant",
      text,
      tools,
      views,
      streaming: running,
      reasoning,
      thinking: running && !c.liveText,
      ...(running ? {} : { stopReason: c.stopReason ?? c.status }),
    },
  ];
}

// The crew's talk, which a helper's own chat shows as messages between it and jerv (owner's
// pick A of `docs/mocks/helper-chat/`): who said it, and the words it carries.
const CREW_SAID: Record<string, { from: "helper" | "jerv"; verb: string; arg: string }> = {
  ask_jerv: { from: "helper", verb: "asked jerv", arg: "question" },
  report_progress: { from: "helper", verb: "shared with jerv", arg: "note" },
  tell_helper: { from: "helper", verb: "told another helper", arg: "text" },
  message_helper: { from: "jerv", verb: "jerv says", arg: "text" },
};

/** One stretch of a helper's work in its own chat: a run of its thinking, a tool step, or a
 * message to or from jerv. */
export type HelperItem =
  | { kind: "think"; key: string; text: string; live: boolean }
  | { kind: "step"; key: string; tool: ToolActivity }
  | { kind: "said"; key: string; from: "helper" | "jerv"; verb: string; text: string };

/** A helper turn's work in the order it happened: its reasoning cut at each tool call (by the
 * call's reasoning offset), the crew's talk pulled out as messages and every other call as a
 * step. Offsets only grow, so call order is trace order; a call with no offset (an older
 * stored turn) lands at the end. The answer is not here: it is the turn's own bubble. */
export function helperTimeline(m: TranscriptMessage): HelperItem[] {
  const reasoning = m.reasoning;
  const placed = m.tools
    .map((t, i) => ({
      t,
      i,
      off: Math.min(t.reasoningOffset ?? reasoning.length, reasoning.length),
    }))
    .sort((a, b) => a.off - b.off || a.i - b.i);
  const items: HelperItem[] = [];
  let cursor = 0;
  const think = (to: number) => {
    const text = reasoning.slice(cursor, to);
    if (text.trim()) items.push({ kind: "think", key: `r${cursor}`, text, live: false });
    cursor = to;
  };
  for (const { t, off } of placed) {
    think(Math.max(cursor, off));
    const said = CREW_SAID[t.name];
    const words = said ? t.args?.[said.arg] : undefined;
    if (said && typeof words === "string" && words.trim()) {
      items.push({ kind: "said", key: t.id, from: said.from, verb: said.verb, text: words });
    } else {
      items.push({ kind: "step", key: t.id, tool: t });
    }
  }
  think(reasoning.length);
  const last = items.at(-1);
  if (m.thinking && last?.kind === "think") last.live = true;
  return items;
}

/** The helper turn's answer bubble: its words and the steps it took, the thinking already
 * shown above it as the timeline. */
export function helperAnswer(m: TranscriptMessage): TranscriptMessage {
  return {
    ...m,
    reasoning: "",
    thinking: false,
    draftCall: undefined,
    tools: m.tools.filter((t) => !(t.name in CREW_SAID)),
  };
}
