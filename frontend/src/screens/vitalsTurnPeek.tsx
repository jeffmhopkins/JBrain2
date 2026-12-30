// Box vitals: a turn read like the conversation it was (owner's pick A of
// docs/mocks/vitals-turns/, 2026-12-22: "as if I'm peering into that conversation session").
// What was asked, then each model call's thinking and the tools it called, then the answer;
// a running turn follows its own stream, or its calls' live stream, and shows the words being
// written now.

import { useEffect, useRef, useState } from "react";

import { Markdown } from "../agent/markdown";

import { type ModelCall, type TurnPeek as Peek, type TurnTool, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { useStreamFade } from "../streamFade";
import { CallRow, LiveLine, callTitle, formatCount, formatDuration } from "./vitalsCalls";
import { type LiveCall, type LiveCalls, useLiveCalls } from "./vitalsCallsLive";
import { foldPeek } from "./vitalsTurnLive";

/** How often a running turn whose read carries no words (source "calls": a firewalled chat
 *  shows only its calls' numbers) is read again, so its numbers move. Its words, when it has
 *  any to show, come over the calls' live stream, never this read. */
const NUMBERS_POLL_MS = 2000;

/** This turn's calls the live stream has heard, oldest first, and the newest one's words. */
function turnCalls(calls: LiveCalls, turn: string): { marks: string; writing: LiveCall | null } {
  const marks: string[] = [];
  let writing: LiveCall | null = null;
  for (const [id, call] of calls) {
    if (call.turn !== turn) continue;
    marks.push(`${id}:${call.done ? 1 : 0}`);
    if (!call.done && call.text !== "") writing = call;
  }
  return { marks: marks.join(","), writing };
}

function usePeek(turn: string, marks: string): Peek | null | "gone" {
  const [peek, setPeek] = useState<Peek | null | "gone">(null);
  // The read the calls' stream asks for when one of this turn's calls starts or ends, set
  // once the sheet knows whether it follows the turn's own stream.
  const reread = useRef<(() => void) | null>(null);
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let running = false;
    const abort = new AbortController();
    // A turn with a stream of its own (a chat turn, or a note's pass, a task or a helper the
    // api mirrors) is followed on it from where the read left it. Any other running turn is
    // read again when one of its calls starts or ends, and its newest words come over the
    // calls' live stream.
    const follow = async (from: Peek, frames: number): Promise<void> => {
      reread.current = null;
      let state = from;
      let seen = 0;
      const started = new Map<string, number>();
      try {
        for await (const event of api.chatResume(turn, frames, abort.signal)) {
          if (!live) return;
          seen += 1;
          state = foldPeek(state, event, started, Date.now());
          setPeek(state);
          if (event.type === "done") break;
        }
      } catch {
        // The stream ended under us or was refused; the read below catches the sheet up.
      }
      // A stream refused at once means the turn ended between the read and the follow.
      if (live) void read(seen > 0);
    };
    const read = async (stream = true): Promise<void> => {
      if (timer !== undefined) clearTimeout(timer);
      timer = undefined;
      try {
        const found = await api.opsVitalsTurn(turn);
        if (!live) return;
        setPeek(found);
        running = found.running;
        if (stream && running && found.source === "live" && found.frames !== null) {
          void follow(found, found.frames);
          return;
        }
        reread.current = running ? () => void read() : null;
        if (running && found.source === "calls") {
          timer = setTimeout(() => void read(), NUMBERS_POLL_MS);
        }
      } catch {
        if (!live) return;
        setPeek((prev) => (prev === null ? "gone" : prev));
        reread.current = running ? () => void read() : null;
      }
    };
    void read();
    return () => {
      live = false;
      reread.current = null;
      abort.abort();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [turn]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: the marks are the trigger
  useEffect(() => {
    reread.current?.();
  }, [marks]);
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

/** Thinking still being written: its newest lines, as the call page shows a reply. A tap
 *  stops following and opens it whole. */
function LiveThought({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  if (text === "") return null;
  if (open) return <Thought text={text} />;
  return (
    <button
      type="button"
      className="vtp-think vtp-think-live"
      aria-expanded={false}
      onClick={() => setOpen(true)}
    >
      <LiveLine text={text} lines={4} />
    </button>
  );
}

/** What a round said, formatted as the chat formats it; words still arriving fade in as
 *  they do there. */
function Said({ text, streaming }: { text: string; streaming: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  useStreamFade(box, streaming, text);
  return (
    <div ref={box} className="vtp-said">
      <Markdown text={text} streaming={streaming} />
    </div>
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
  const { marks, writing } = turnCalls(useLiveCalls(), turn);
  const peek = usePeek(turn, marks);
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
      {peek !== null && peek !== "gone" && (
        <PeekBody peek={peek} writing={writing} onOpenCall={onOpenCall} />
      )}
    </Sheet>
  );
}

function PeekBody({
  peek,
  writing,
  onOpenCall,
}: {
  peek: Peek;
  writing: LiveCall | null;
  onOpenCall: (call: ModelCall) => void;
}) {
  // A round is one call of the turn's own loop; its other calls (an image looked at, the
  // chat named) are listed below, not paired with a round.
  const rounds = peek.calls.filter((c) => c.task === "agent.turn");
  const tools = peek.rounds.reduce((n, r) => n + r.tools.length, 0);
  const live = peek.running && peek.source === "live";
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
      {peek.rounds.map((round, i) => {
        // The round the model is writing: the last, before it has called anything.
        const writing = live && i === peek.rounds.length - 1 && round.tools.length === 0;
        return (
          // Rounds never reorder within a turn, so the index is the round's identity.
          // biome-ignore lint/suspicious/noArrayIndexKey: see above
          <section key={i} className="vtp-round">
            <div className="vtp-mark">{callMark(rounds[i], i)}</div>
            {writing && round.text === "" ? (
              <LiveThought text={round.reasoning} />
            ) : (
              <Thought text={round.reasoning} />
            )}
            {round.text !== "" && <Said text={round.text} streaming={writing} />}
            {round.tools.map((tool, j) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: a round's calls keep their order
              <Tool key={j} tool={tool} />
            ))}
          </section>
        );
      })}
      {peek.answer !== null && (
        <section className="vtp-round">
          <div className="vtp-mark">{callMark(rounds[peek.rounds.length], peek.rounds.length)}</div>
          <Thought text={peek.answer.reasoning} />
          <Said text={peek.answer.text} streaming={false} />
        </section>
      )}
      {/* A turn followed on its own stream shows its words in its round; only a turn read
          from its calls alone needs the call's newest words here, off the calls' stream. */}
      {peek.running && !live && writing !== null && (
        <section className="vtp-round">
          <div className="vtp-mark">writing now</div>
          <LiveLine text={writing.text} written={writing.written} lines={4} />
        </section>
      )}
      <div className="vtp-head">Calls in this turn</div>
      <section className="vc-list">
        {peek.calls.map((c) => (
          <CallRow key={c.id} call={c} now={Date.now()} onOpen={onOpenCall} />
        ))}
      </section>
    </div>
  );
}
