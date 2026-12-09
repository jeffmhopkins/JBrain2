import { describe, expect, it, vi } from "vitest";
import { SeatError, isSeatPath, seatClient, splitSse } from "./client";
import { guardSeatPage, parseSeatPath, seatUrl, tokenFromHash } from "./link";

describe("seat links", () => {
  it("puts the token in the fragment", () => {
    expect(seatUrl("a b")).toBe(`${window.location.origin}/rpg/seat#t=a%20b`);
  });

  it("mounts on the path alone", () => {
    expect(parseSeatPath("/rpg/seat")).toBe(true);
    expect(parseSeatPath("/rpg/seat/")).toBe(true);
    expect(parseSeatPath("/rpg/seats")).toBe(false);
    expect(parseSeatPath("/rpg")).toBe(false);
  });

  it("reads the token from the fragment", () => {
    expect(tokenFromHash("#t=abc")).toBe("abc");
    expect(tokenFromHash("#x=1")).toBeNull();
    expect(tokenFromHash("")).toBeNull();
  });

  it("marks the page no-referrer and noindex once", () => {
    guardSeatPage();
    guardSeatPage();
    expect(document.head.querySelectorAll('meta[name="referrer"]')).toHaveLength(1);
    expect(document.head.querySelector('meta[name="robots"]')?.getAttribute("content")).toBe(
      "noindex, nofollow",
    );
  });
});

describe("the seat client", () => {
  it("fetches only seat routes", async () => {
    const spy = vi.fn();
    vi.stubGlobal("fetch", spy);
    expect(isSeatPath("/api/rpg-seat/portrait/3")).toBe(true);
    expect(isSeatPath("/api/rpg/games")).toBe(false);
    expect(isSeatPath("https://elsewhere/api/rpg-seat")).toBe(false);
    await expect(seatClient("t").portrait("/api/rpg/characters/3/portrait")).rejects.toBeInstanceOf(
      SeatError,
    );
    expect(spy).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("reads a streamed body with the header, event by event", async () => {
    const enc = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(enc.encode(': keepalive\n\ndata: {"index": 0, "en'));
        c.enqueue(enc.encode('try": {}}\n\ndata: {"state": {}}\n\n'));
        c.close();
      },
    });
    let sent: RequestInit | undefined;
    vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
      sent = init;
      return new Response(body, { status: 200 });
    });
    const events: Record<string, unknown>[] = [];
    await seatClient("tok").stream((e) => events.push(e), new AbortController().signal);
    expect(events).toEqual([{ index: 0, entry: {} }, { state: {} }]);
    expect(new Headers(sent?.headers).get("X-Seat-Token")).toBe("tok");
    vi.unstubAllGlobals();
  });

  it("splits server-sent events, keeping a partial one", () => {
    const { events, rest } = splitSse('data: {"a":1}\r\n\r\ndata: nope\n\ndata: {"b"');
    expect(events).toEqual([{ a: 1 }]);
    expect(rest).toBe('data: {"b"');
  });
});
