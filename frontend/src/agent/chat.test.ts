import { describe, expect, it } from "vitest";
import { StreamStalledError, parseChatStream } from "./chat";
import type { ChatEvent } from "./types";

/** A ReadableStream that emits the given byte chunks — lets a test split SSE
 * frames across reads, the way the network does. */
function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

async function collect(stream: ReadableStream<Uint8Array>): Promise<ChatEvent[]> {
  const out: ChatEvent[] = [];
  for await (const event of parseChatStream(stream)) out.push(event);
  return out;
}

describe("parseChatStream", () => {
  it("parses text deltas, a tool round-trip, and done in order", async () => {
    const events = await collect(
      streamOf([
        'data: {"type": "text_delta", "text": "let me "}\n\n',
        'data: {"type": "text_delta", "text": "check"}\n\n',
        'data: {"type": "tool_call", "id": "c1", "name": "search", "arguments": {"q": "x"}}\n\n',
        'data: {"type": "tool_result", "tool_call_id": "c1", "ok": true, "summary": "found"}\n\n',
        'data: {"type": "done", "stop_reason": "end_turn"}\n\n',
      ]),
    );
    expect(events).toEqual([
      { type: "text_delta", text: "let me " },
      { type: "text_delta", text: "check" },
      { type: "tool_call", id: "c1", name: "search", arguments: { q: "x" } },
      { type: "tool_result", tool_call_id: "c1", ok: true, summary: "found" },
      { type: "done", stop_reason: "end_turn" },
    ]);
  });

  it("parses a reflexion verdict frame after done", async () => {
    const events = await collect(
      streamOf([
        'data: {"type": "done", "stop_reason": "end_turn"}\n\n',
        'data: {"type": "verdict", "passed": false, "score": 0.5, "issues": ["claim not grounded in retrieved sources: the roof needs replacing"], "ungrounded_claims": ["the roof needs replacing"]}\n\n',
      ]),
    );
    expect(events).toEqual([
      { type: "done", stop_reason: "end_turn" },
      {
        type: "verdict",
        passed: false,
        score: 0.5,
        issues: ["claim not grounded in retrieved sources: the roof needs replacing"],
        ungrounded_claims: ["the roof needs replacing"],
      },
    ]);
  });

  it("reassembles an event split across two reads", async () => {
    const events = await collect(streamOf(['data: {"type": "text_', 'delta", "text": "hi"}\n\n']));
    expect(events).toEqual([{ type: "text_delta", text: "hi" }]);
  });

  it("skips a malformed frame without dropping the events after it", async () => {
    const events = await collect(
      streamOf(["data: {not json}\n\n", 'data: {"type": "done", "stop_reason": "end_turn"}\n\n']),
    );
    expect(events).toEqual([{ type: "done", stop_reason: "end_turn" }]);
  });

  it("ignores non-data lines and blank frames", async () => {
    const events = await collect(
      streamOf([": keep-alive\n\n", 'data: {"type": "text_delta", "text": "ok"}\n\n']),
    );
    expect(events).toEqual([{ type: "text_delta", text: "ok" }]);
  });
});

describe("parseChatStream teardown", () => {
  function trackedStream(): { stream: ReadableStream<Uint8Array>; cancelled: () => boolean } {
    let cancelled = false;
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode('data: {"type":"text","text":"hi"}\n\n'));
        // Deliberately never closed: this models a turn still streaming when the
        // consumer walks away.
      },
      cancel() {
        cancelled = true;
      },
    });
    return { stream, cancelled: () => cancelled };
  }

  it("cancels the body when the consumer stops early", async () => {
    // releaseLock() alone detaches the reader but leaves the connection open. A turn that
    // is Stopped or whose consumer unmounts would leak a socket per turn, and browsers cap
    // them per origin — starving the least important stream on the page, the vitals meter.
    const { stream, cancelled } = trackedStream();

    for await (const _event of parseChatStream(stream)) break;

    expect(cancelled()).toBe(true);
  });

  it("still yields events before the teardown", async () => {
    const { stream } = trackedStream();
    const seen: string[] = [];

    for await (const event of parseChatStream(stream)) {
      seen.push(event.type);
      break;
    }

    expect(seen).toEqual(["text"]);
  });
});

describe("parseChatStream idle watchdog", () => {
  // A socket that died without closing: bytes stop and the read never settles. Without the
  // watchdog the turn froze on screen until a reload reattached it (owner, 2026-12-19).
  function silentAfter(chunks: string[], keepaliveEveryMs?: number) {
    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | undefined;
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        if (keepaliveEveryMs !== undefined) {
          let n = 0;
          timer = setInterval(() => {
            n += 1;
            controller.enqueue(encoder.encode(": keepalive\n\n"));
            if (n === 6) {
              clearInterval(timer);
              controller.enqueue(encoder.encode('data: {"type":"done"}\n\n'));
              controller.close();
            }
          }, keepaliveEveryMs);
        }
      },
      cancel() {
        cancelled = true;
        clearInterval(timer);
      },
    });
    return { stream, cancelled: () => cancelled };
  }

  it("gives a silent stream up as stalled and closes it, after the events it had", async () => {
    const { stream, cancelled } = silentAfter(['data: {"type":"text_delta","text":"hi"}\n\n']);
    const seen: string[] = [];
    await expect(
      (async () => {
        for await (const event of parseChatStream(stream, { idleMs: 40 })) seen.push(event.type);
      })(),
    ).rejects.toBeInstanceOf(StreamStalledError);
    expect(seen).toEqual(["text_delta"]);
    expect(cancelled()).toBe(true);
  });

  it("counts a keepalive as life, so a quiet but healthy turn runs on", async () => {
    const { stream } = silentAfter([], 15);
    const seen: string[] = [];
    for await (const event of parseChatStream(stream, { idleMs: 60 })) seen.push(event.type);
    expect(seen).toEqual(["done"]);
  });

  it("waits as long as it takes without an idle limit", async () => {
    const { stream } = silentAfter([], 30);
    const seen: string[] = [];
    for await (const event of parseChatStream(stream)) seen.push(event.type);
    expect(seen).toEqual(["done"]);
  });
});
