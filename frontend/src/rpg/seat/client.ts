// The guest seat page's own client (SCIFI_RPG_PLAN.md §3b). It knows only the /api/rpg-seat
// routes and never the owner client's: a guest has no session, so nothing here may reach an
// owner route or carry the owner's cookies if the owner opens a link in his own browser. The
// token rides the X-Seat-Token header on every call and is never put in a path or a query,
// where it would land in access logs.

import type {
  RpgChoice,
  RpgClock,
  RpgEntry,
  RpgGameState,
  RpgGameStatus,
  RpgPending,
  RpgPickResult,
  RpgSeat,
  RpgSeatKind,
  RpgShip,
} from "../../api/client";

/** A seat at the table as the guest sees it. The GM comes first, by its table name, with no
 *  playbook or portrait; every filled crew seat follows, this one included. */
export interface SeatTableEntry {
  seat: string;
  kind: RpgSeatKind;
  name: string;
  playbook: string | null;
  portrait_url: string | null;
}

/** `GET /api/rpg-seat`: the game as this one seat sees it. Other seats come as names and
 *  portraits only; `pending` is set only when it waits on this seat. */
export interface SeatView {
  game: { id: number; title: string; status: RpgGameStatus; kind: string };
  seat: string;
  you: RpgSeat & { portrait_url: string | null };
  table: SeatTableEntry[];
  scene: RpgGameState["scene"];
  spotlight: RpgGameState["spotlight"];
  clocks: RpgClock[];
  ship: RpgShip;
  queued: boolean;
  pending: RpgPending | null;
  /** From `offset` on: the whole transcript, or only what follows the `after` asked for. */
  transcript: RpgEntry[];
  offset?: number;
  turns_left: number;
  /** Set on a Traveller game, with its fight as the table sees it. */
  ruleset?: "traveller";
  combat?: RpgGameState["combat"];
}

/** The view a stream's state event carries: the read's, without its transcript. */
export type SeatState = Omit<SeatView, "transcript" | "offset">;

export class SeatError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "SeatError";
    this.status = status;
  }
}

const liveFetch: typeof fetch = (input, init) => fetch(input, init);

let transport: Promise<typeof fetch> | null = null;
function getTransport(): Promise<typeof fetch> {
  transport ??=
    import.meta.env.VITE_MOCK === "1"
      ? import("../../api/mock").then((m) => m.mockFetch)
      : Promise.resolve(liveFetch);
  return transport;
}

async function detail(response: Response): Promise<string> {
  try {
    const body = (await response.clone().json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail.trim()) return body.detail;
  } catch {
    // not a JSON body
  }
  return `Request failed: ${response.status}`;
}

export interface SeatClient {
  /** The view; with `after`, only the transcript entries past that index. */
  view(after?: number): Promise<SeatView>;
  move(pendingId: string, text: string): Promise<void>;
  choose(pendingId: string, choice: RpgChoice): Promise<void>;
  pick(pendingId: string, section: number): Promise<RpgPickResult>;
  help(pendingId: string, help: boolean): Promise<void>;
  /** A portrait the view named, as a blob: an <img> cannot send the header. */
  portrait(url: string): Promise<Blob>;
  /** Reads the stream until it ends, handing each event over; rejects with a SeatError when
   *  the box refuses it. With `after`, the entries up to that index are not sent again. */
  stream(
    onEvent: (event: Record<string, unknown>) => void,
    signal: AbortSignal,
    after?: number,
  ): Promise<void>;
}

/** Only these paths may be fetched with the token. */
export function isSeatPath(path: string): boolean {
  const bare = path.split("?")[0] ?? "";
  return bare === "/api/rpg-seat" || bare.startsWith("/api/rpg-seat/");
}

export function seatClient(token: string): SeatClient {
  async function call(path: string, init: RequestInit = {}): Promise<Response> {
    if (!isSeatPath(path)) throw new SeatError(400, "Not a seat route.");
    const send = await getTransport();
    const headers = new Headers(init.headers);
    headers.set("X-Seat-Token", token);
    const response = await send(path, {
      ...init,
      headers,
      credentials: "omit",
      referrerPolicy: "no-referrer",
      cache: "no-store",
    });
    if (!response.ok) throw new SeatError(response.status, await detail(response));
    return response;
  }

  function post(path: string, body: unknown): Promise<Response> {
    return call(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  return {
    async view(after) {
      const path = after === undefined ? "/api/rpg-seat" : `/api/rpg-seat?after=${after}`;
      return (await (await call(path)).json()) as SeatView;
    },
    async move(pendingId, text) {
      await post("/api/rpg-seat/move", { pending_id: pendingId, text });
    },
    async choose(pendingId, choice) {
      await post("/api/rpg-seat/choose", { pending_id: pendingId, ...choice });
    },
    async pick(pendingId, section) {
      const response = await post("/api/rpg-seat/pick", { pending_id: pendingId, section });
      return (await response.json()) as RpgPickResult;
    },
    async help(pendingId, help) {
      await post("/api/rpg-seat/help", { pending_id: pendingId, help });
    },
    async portrait(url) {
      return (await call(url)).blob();
    },
    async stream(onEvent, signal, after) {
      // Not EventSource: it cannot send a header, and the token must not go in the URL.
      const path =
        after === undefined ? "/api/rpg-seat/stream" : `/api/rpg-seat/stream?after=${after}`;
      const response = await call(path, {
        headers: { Accept: "text/event-stream" },
        signal,
      });
      const reader = response.body?.getReader();
      if (!reader) return;
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) return;
        buffer += decoder.decode(value, { stream: true });
        const { events, rest } = splitSse(buffer);
        buffer = rest;
        for (const e of events) onEvent(e);
      }
    },
  };
}

/** The complete events in `buffer` and what is left of an event still arriving. Comments
 *  (the keepalives) and lines that are not JSON are dropped. */
export function splitSse(buffer: string): { events: Record<string, unknown>[]; rest: string } {
  const blocks = buffer.replace(/\r\n/g, "\n").split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: Record<string, unknown>[] = [];
  for (const block of blocks) {
    const data = block
      .split("\n")
      .filter((l) => l.startsWith("data:"))
      .map((l) => l.slice(5).trimStart())
      .join("\n");
    if (!data) continue;
    try {
      const parsed = JSON.parse(data) as unknown;
      if (parsed && typeof parsed === "object") events.push(parsed as Record<string, unknown>);
    } catch {
      // a malformed event is skipped; the next read brings the state anyway
    }
  }
  return { events, rest };
}
