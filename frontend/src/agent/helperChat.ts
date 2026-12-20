// A helper's own chat, opened from its lane in the parent's turn (owner 2026-12-19: "the
// clicking of them brings to that entire chat view"). A helper that is still working has
// nothing stored yet (its turn is persisted when it settles, backend agent/spawn.py
// `_persist_child`), and it is not a live run the chat can reattach to: its work streams
// only through the parent's `subagent_*` events. So while it works, its chat is drawn from
// that fan child, live, in the same bubble a jerv turn uses; once it settles, its stored
// transcript is read in (useFullBrain).

import type { SubagentChild, ToolActivity, TranscriptMessage } from "./transcript";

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
  message_helper: "text",
};

/** The helper's turn as one assistant message: its thinking with each search or fetch
 * placed where it ran, then its answer (streaming while it works, the summary once done). */
export function helperTranscript(c: SubagentChild): TranscriptMessage[] {
  let reasoning = "";
  const tools: ToolActivity[] = [];
  for (const [i, it] of (c.liveTrace ?? []).entries()) {
    if (it.kind === "reasoning") {
      reasoning += it.text;
      continue;
    }
    tools.push({
      id: `${c.childId}-${i}`,
      name: it.name,
      ok: it.ok,
      args: it.arg ? { [ARG_KEY[it.name] ?? "arg"]: it.arg } : {},
      reasoningOffset: reasoning.length,
    });
  }
  const running = c.status === "running";
  const text = running ? (c.liveText ?? "") : (c.summary ?? c.liveText ?? "");
  return [
    {
      role: "assistant",
      text,
      tools,
      views: [],
      streaming: running,
      reasoning,
      thinking: running && !c.liveText,
      ...(running ? {} : { stopReason: c.stopReason ?? c.status }),
    },
  ];
}
