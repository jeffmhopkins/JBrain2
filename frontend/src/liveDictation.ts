/* Live words for the composer's dictation, as JBrain Keyboard shows them (docs/plans/
 * LIVE_DICTATION_PLAN.md): each phrase is streamed to the box while it is said, tagged with
 * this listening's id and its own number, and the box's words so far come back on one event
 * stream beside them (`GET /api/dictate/live`) whenever its live engine is the one chosen in
 * Models → Speech. The phrase's own words still come back on its upload, as they always did.
 *
 * Only where the browser can stream a request body (Chromium over HTTP/2, which the box's
 * Android app and its PWA are). Anywhere else, or when a stream fails, the phrase is sent whole
 * after it ends, exactly as before live words: they are a nicety, never the words themselves.
 */

import { api } from "./api/client";

/** Whether `fetch` can send a ReadableStream body here: the `duplex` option is read, and a
 *  stream isn't turned into a string with a text content type. */
export function canStreamUploads(): boolean {
  if (typeof ReadableStream === "undefined" || typeof Request === "undefined") return false;
  try {
    let asked = false;
    const typed = new Request("http://x/", {
      body: new ReadableStream(),
      method: "POST",
      get duplex() {
        asked = true;
        return "half";
      },
    } as RequestInit).headers.has("Content-Type");
    return asked && !typed;
  } catch {
    return false;
  }
}

// The words for a phrase wait at most this long after it ends, as `api.dictate` does.
const ANSWER_MS = 25_000;
// The longest phrase (dictation's MAX_PHRASE_MS) and then the answer's own wait.
const PHRASE_LIMIT_MS = 30_000 + ANSWER_MS;

export interface LiveStream {
  push: (pcm: Int16Array) => void;
  /** The phrase is over: its words, or null when the stream failed and it must go whole. */
  end: () => Promise<string | null>;
  /** Dropped (a click, not speech): the box hears nothing of it. */
  cancel: () => void;
}

/** One listening's live words: phrase streams out, the words so far back through [show]
 *  ("" to show none). */
export class LiveListening {
  readonly id: string;
  private source: EventSource | null = null;
  private readonly done = new Set<number>();
  // Phrases whose words are still on their way here: the box says a phrase is done as its live
  // engine finishes, before its answer (or the whole phrase's, after a failure) arrives, and
  // taking its words away then would leave a gap until they land.
  private readonly waiting = new Set<number>();
  private showing: number | null = null;
  private closed = false;

  constructor(
    private readonly show: (text: string) => void,
    makeSource: (url: string) => EventSource = (url) => new EventSource(url),
  ) {
    this.id = randomId();
    try {
      const source = makeSource(`/api/dictate/live?listen=${this.id}`);
      source.onmessage = (ev) => this.heard(String(ev.data));
      // A stream that fails costs the live words and nothing else; EventSource would retry
      // forever against a box that answered once already.
      source.onerror = () => source.close();
      this.source = source;
    } catch {
      this.source = null;
    }
  }

  /** Phrase [n]'s stream, opened as it begins. */
  open(n: number): LiveStream {
    this.waiting.add(n);
    let pipe: ReadableStreamDefaultController<Uint8Array> | null = null;
    let over = false;
    const body = new ReadableStream<Uint8Array>({
      start: (c) => {
        pipe = c;
      },
    });
    const abort = new AbortController();
    const limit = setTimeout(() => abort.abort(), PHRASE_LIMIT_MS);
    const words: Promise<string | null> = api
      .dictateStream(this.id, n, body, abort.signal)
      .then((t) => t)
      .catch(() => null)
      .finally(() => clearTimeout(limit));
    return {
      push: (pcm) => {
        if (over || !pipe) return;
        try {
          pipe.enqueue(new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength).slice());
        } catch {
          over = true;
        }
      },
      end: () => {
        if (!over) {
          over = true;
          try {
            pipe?.close();
          } catch {
            // Already errored: the answer below says so.
          }
        }
        const answer = setTimeout(() => abort.abort(), ANSWER_MS);
        return words.finally(() => clearTimeout(answer));
      },
      cancel: () => {
        over = true;
        this.landed(n);
        abort.abort();
      },
    };
  }

  /** The phrase whose live words show now, if any. */
  get shownPhrase(): number | null {
    return this.showing;
  }

  /** Phrase [n]'s words have landed (or it was dropped): its live words go, and a late update
   *  for it never shows again. */
  landed(n: number): void {
    this.waiting.delete(n);
    this.done.add(n);
    if (this.showing === n) {
      this.showing = null;
      this.show("");
    }
  }

  /** No more phrases. The words of one whose own words are still coming stay up until they land
   *  ([landed]): taken away at the mic's stop, the box blinked back to before the phrase and then
   *  filled in again (owner, 2026-12-27). */
  close(): void {
    this.closed = true;
    this.source?.close();
    this.source = null;
    if (this.showing !== null && !this.waiting.has(this.showing)) {
      this.showing = null;
      this.show("");
    }
  }

  /** One event from the box. */
  heard(data: string): void {
    let event: { live?: boolean; n?: number; text?: string; done?: boolean };
    try {
      event = JSON.parse(data) as typeof event;
    } catch {
      return;
    }
    if (typeof event.live === "boolean") {
      // A box that hears after each pause says so first; nothing more will come.
      if (!event.live) this.source?.close();
      return;
    }
    const n = event.n;
    if (typeof n !== "number" || n < 0) return;
    if (event.done) {
      if (!this.waiting.has(n)) this.landed(n);
      return;
    }
    if (this.closed || this.done.has(n) || !event.text) return;
    this.showing = n;
    this.show(event.text);
  }
}

function randomId(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}
