// Box vitals: a turn read like the conversation it was (owner's pick A of
// docs/mocks/vitals-turns/, 2026-12-22: "as if I'm peering into that conversation session").
// What was asked, then each model call's thinking and the tools it called, then the answer;
// a running turn re-reads every two seconds and shows the words being written now.

import { useEffect, useState } from "react";

import { type ModelCall, type TurnPeek as Peek, type TurnTool, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { CallRow, LiveLine, callTitle, formatCount, formatDuration } from "./vitalsCalls";

/** The server narrates a running call every two seconds; reading faster shows nothing new. */
const RUNNING_POLL_MS = 2000;

function usePeek(turn: string): Peek | null | "gone" {
  const [peek, setPeek] = useState<Peek | null | "gone">(null);
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let running = false;
    const read = async (): Promise<void> => {
      try {
        const found = await api.opsVitalsTurn(turn);
        if (!live) return;
        setPeek(found);
        running = found.running;
        if (running) timer = setTimeout(() => void read(), RUNNING_POLL_MS);
      } catch {
        if (!live) return;
        setPeek((prev) => (prev === null ? "gone" : prev));
        // One dropped read must not freeze a running turn's sheet.
        if (running) timer = setTimeout(() => void read(), RUNNING_POLL_MS);
      }
    };
    void read();
    return () => {
      live = false;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [turn]);
  return peek;
}

/** A call's numbers on the hairline that opens its round. */
function callMark(call: ModelCall | undefined, index: number): string {
  if (call === undefined) return `call ${index + 1}`;
  const parts = [`call ${index + 1}`];
  if (call.input_tokens !== null) parts.push(`${formatCount(call.input_tokens)} in`);
  const out = call.output_tokens ?? call.live_tokens;
  if (out !== null) parts.push(`${formatCount(out)} out`);
  parts.push(formatDuration((call.ended_ms ?? Date.now()) - call.started_ms));
  return parts.join(" · ");
}

/** Thinking, clamped to a few lines until tapped: the sheet is for the shape of the turn. */
function Thought({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  if (text === "") return null;
  return (
    <button
      type="button"
      className={`vtp-think${open ? " open" : ""}`}
      aria-expanded={open}
      onClick={() => setOpen((v) => !v)}
    >
      {text}
    </button>
  );
}

function Tool({ tool }: { tool: TurnTool }) {
  const state = tool.ok === null ? "running" : tool.ok ? "" : "failed";
  return (
    <div className={`vtp-tool${state === "failed" ? " bad" : ""}`}>
      <span className="vtp-tool-head">
        <b>{tool.name}</b>
        {tool.arg !== "" && <span className="vtp-arg"> · {tool.arg}</span>}
        <span className="vtp-ms">
          {state === "running" ? "running…" : tool.ms !== null ? formatDuration(tool.ms) : ""}
        </span>
      </span>
      {tool.result !== "" && <span className="vtp-result">{tool.result}</span>}
    </div>
  );
}

export function TurnPeek({
  turn,
  onClose,
  onOpenCall,
}: {
  turn: string;
  onClose: () => void;
  onOpenCall: (call: ModelCall) => void;
}) {
  const peek = usePeek(turn);
  const title =
    peek === null || peek === "gone"
      ? "Turn"
      : [callTitle({ ...peek, caller: "assistant", who: "" }), peek.subject]
          .filter((part) => part !== "")
          .join(" · ");
  return (
    <Sheet title={title} onClose={onClose}>
      {peek === null && <p className="vitals-quiet">reading the turn…</p>}
      {peek === "gone" && <p className="vitals-quiet">This turn is no longer on record.</p>}
      {peek !== null && peek !== "gone" && <PeekBody peek={peek} onOpenCall={onOpenCall} />}
    </Sheet>
  );
}

function PeekBody({ peek, onOpenCall }: { peek: Peek; onOpenCall: (call: ModelCall) => void }) {
  // A round is one call of the turn's own loop; its other calls (an image looked at, the
  // chat named) are listed below, not paired with a round.
  const rounds = peek.calls.filter((c) => c.task === "agent.turn");
  const tools = peek.rounds.reduce((n, r) => n + r.tools.length, 0);
  const input = peek.calls.reduce((n, c) => n + (c.input_tokens ?? 0), 0);
  const output = peek.calls.reduce((n, c) => n + (c.output_tokens ?? c.live_tokens ?? 0), 0);
  const summary = [
    `${peek.calls.length} model ${peek.calls.length === 1 ? "call" : "calls"}`,
    tools > 0 ? `${tools} ${tools === 1 ? "tool" : "tools"}` : "",
    `${formatCount(input)} in`,
    `${formatCount(output)} out`,
    peek.running ? "running" : "",
  ].filter((part) => part !== "");
  return (
    <div className="vtp">
      <p className="vtp-sub">
        {summary.join(" · ")}
        {peek.via !== "" && <span className="kind via">{peek.via}</span>}
      </p>
      {peek.asked !== "" && <p className="vtp-ask">{peek.asked}</p>}
      {peek.source === "calls" && (
        <p className="vitals-quiet">
          No conversation holds this turn's words, so only its calls are shown.
        </p>
      )}
      {peek.rounds.map((round, i) => (
        // Rounds never reorder within a turn, so the index is the round's identity.
        // biome-ignore lint/suspicious/noArrayIndexKey: see above
        <section key={i} className="vtp-round">
          <div className="vtp-mark">{callMark(rounds[i], i)}</div>
          <Thought text={round.reasoning} />
          {round.text !== "" && <p className="vtp-said">{round.text}</p>}
          {round.tools.map((tool, j) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: a round's calls keep their order
            <Tool key={j} tool={tool} />
          ))}
        </section>
      ))}
      {peek.answer !== null && (
        <section className="vtp-round">
          <div className="vtp-mark">{callMark(rounds[peek.rounds.length], peek.rounds.length)}</div>
          <Thought text={peek.answer.reasoning} />
          <p className="vtp-said">{peek.answer.text}</p>
        </section>
      )}
      {peek.running && peek.writing && (
        <section className="vtp-round">
          <div className="vtp-mark">writing now</div>
          <LiveLine text={peek.writing} lines={4} />
        </section>
      )}
      <div className="vitals-sec-head">Calls in this turn</div>
      <section className="vc-list">
        {peek.calls.map((c) => (
          <CallRow key={c.id} call={c} now={Date.now()} onOpen={onOpenCall} />
        ))}
      </section>
    </div>
  );
}
