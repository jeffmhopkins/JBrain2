import { afterEach, describe, expect, it, vi } from "vitest";

const dictateStream =
  vi.fn<
    (
      listen: string,
      n: number,
      body: ReadableStream<Uint8Array>,
      signal: AbortSignal,
    ) => Promise<string>
  >();
vi.mock("./api/client", () => ({
  api: {
    dictateStream: (l: string, n: number, b: ReadableStream<Uint8Array>, s: AbortSignal) =>
      dictateStream(l, n, b, s),
  },
}));

const { LiveListening, canStreamUploads } = await import("./liveDictation");

class FakeSource {
  onmessage: ((ev: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  constructor(readonly url: string) {}
  close() {
    this.closed = true;
  }
}

function listening() {
  const shown: string[] = [];
  let source: FakeSource | null = null;
  const live = new LiveListening(
    (t) => shown.push(t),
    (url) => {
      source = new FakeSource(url);
      return source as unknown as EventSource;
    },
  );
  return { live, shown, source: () => source as unknown as FakeSource };
}

async function readAll(body: ReadableStream<Uint8Array>): Promise<number> {
  const reader = body.getReader();
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return total;
    total += value.length;
  }
}

afterEach(() => dictateStream.mockReset());

describe("LiveListening", () => {
  it("opens the listening's stream by its id", () => {
    const { live, source } = listening();
    expect(live.id).toMatch(/^[0-9a-f]{32}$/);
    expect(source().url).toBe(`/api/dictate/live?listen=${live.id}`);
  });

  it("shows a phrase's words as they change and takes them away when it lands", () => {
    const { live, shown } = listening();
    live.heard('{"live": true}');
    live.heard('{"n": 1, "text": "Hel"}');
    live.heard('{"n": 1, "text": "Hello there"}');
    live.heard('{"n": 1, "done": true}');
    live.heard('{"n": 1, "text": "late"}');
    expect(shown).toEqual(["Hel", "Hello there", ""]);
  });

  it("closes the stream on a box that hears after each pause, or one that fails", () => {
    const a = listening();
    a.live.heard('{"live": false}');
    expect(a.source().closed).toBe(true);
    const b = listening();
    b.source().onerror?.();
    expect(b.source().closed).toBe(true);
  });

  it("ignores what isn't an event for a phrase", () => {
    const { live, shown } = listening();
    live.heard("not json");
    live.heard('{"text": "no number"}');
    live.heard('{"n": 2, "text": ""}');
    expect(shown).toEqual([]);
  });

  it("streams a phrase's audio and answers its words", async () => {
    let sent: Promise<number> = Promise.resolve(0);
    dictateStream.mockImplementation((_l, n, body) => {
      sent = readAll(body);
      return sent.then((bytes) => `phrase ${n}: ${bytes}`);
    });
    const { live } = listening();
    const stream = live.open(3);
    stream.push(new Int16Array(100));
    stream.push(new Int16Array(60));
    expect(dictateStream.mock.calls[0]?.[0]).toBe(live.id);
    await expect(stream.end()).resolves.toBe("phrase 3: 320");
  });

  it("answers null when the stream fails, so the phrase goes whole", async () => {
    dictateStream.mockRejectedValue(new TypeError("no streaming over HTTP/1.1"));
    const { live } = listening();
    const stream = live.open(1);
    stream.push(new Int16Array(10));
    await expect(stream.end()).resolves.toBeNull();
  });

  it("lets a dropped phrase go and never shows it again", async () => {
    let signal: AbortSignal | null = null;
    dictateStream.mockImplementation((_l, _n, _b, s) => {
      signal = s;
      return new Promise(() => {});
    });
    const { live, shown } = listening();
    live.heard('{"n": 1, "text": "um"}');
    live.open(1).cancel();
    live.heard('{"n": 1, "text": "um uh"}');
    expect((signal as AbortSignal | null)?.aborted).toBe(true);
    expect(shown).toEqual(["um", ""]);
  });

  it("keeps a phrase's words up until its own words land, whatever the box says first", () => {
    dictateStream.mockImplementation(() => new Promise(() => {}));
    const { live, shown } = listening();
    live.open(1);
    live.heard('{"n": 1, "text": "Hello"}');
    live.heard('{"n": 1, "done": true}');
    expect(shown).toEqual(["Hello"]);
    live.landed(1);
    expect(shown).toEqual(["Hello", ""]);
  });

  it("takes its words away when the listening ends", () => {
    const { live, shown, source } = listening();
    live.heard('{"n": 1, "text": "half"}');
    live.close();
    live.heard('{"n": 2, "text": "after"}');
    expect(source().closed).toBe(true);
    expect(shown).toEqual(["half", ""]);
  });

  it("keeps the last phrase's words up through the mic's stop until its own words land", () => {
    dictateStream.mockImplementation(() => new Promise(() => {}));
    const { live, shown } = listening();
    live.open(1);
    live.heard('{"n": 1, "text": "Is this working"}');
    live.close();
    expect(shown).toEqual(["Is this working"]);
    live.landed(1);
    expect(shown).toEqual(["Is this working", ""]);
  });
});

describe("canStreamUploads", () => {
  it("is a yes or no, never a throw", () => {
    expect(typeof canStreamUploads()).toBe("boolean");
  });
});
