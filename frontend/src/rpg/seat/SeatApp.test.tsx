import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetMockRpg, rpgRoute } from "../../api/mockRpg";
import { SeatApp } from "./SeatApp";

// The guest page against the dev:mock seat routes. `demo` is the mock's ready-made link for
// The Lantern job's Rook, whose move is pending when the game opens.
interface Call {
  url: string;
  path: string;
  method: string;
  token: string | null;
  credentials: RequestCredentials | undefined;
  body: Record<string, unknown> | null;
}
const calls: Call[] = [];
let refuse: ((path: string, method: string) => Response | null) | null = null;
let rewrite: ((path: string, body: Record<string, unknown>) => void) | null = null;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  resetMockRpg();
  calls.length = 0;
  refuse = null;
  rewrite = null;
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/rpg/seat#t=demo");
  vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://box");
    const method = init?.method ?? "GET";
    calls.push({
      url: String(input),
      path: url.pathname,
      method,
      token: new Headers(init?.headers).get("X-Seat-Token"),
      credentials: init?.credentials,
      body: init?.body ? JSON.parse(String(init.body)) : null,
    });
    const refused = refuse?.(url.pathname, method);
    if (refused) return refused;
    const response = rpgRoute(url.pathname, method, url, init, json);
    if (!rewrite || url.pathname !== "/api/rpg-seat" || !response.ok) return response;
    const body = (await response.json()) as Record<string, unknown>;
    rewrite(url.pathname, body);
    return json(body);
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function open() {
  render(<SeatApp />);
  await screen.findByText("The Lantern job", { selector: ".rpg-head-t" });
}

async function send(text: string) {
  fireEvent.change(screen.getByLabelText("Your move"), { target: { value: text } });
  await act(async () => {
    fireEvent.click(screen.getByLabelText("Send"));
  });
}

describe("the token", () => {
  it("leaves the address bar, rides only the header, and never reaches a URL", async () => {
    await open();
    expect(window.location.hash).toBe("");
    expect(window.location.pathname).toBe("/rpg/seat");
    expect(calls.length).toBeGreaterThan(0);
    for (const c of calls) {
      expect(c.url).not.toContain("demo");
      expect(c.path.startsWith("/api/rpg-seat")).toBe(true);
      expect(c.token).toBe("demo");
      expect(c.credentials).toBe("omit");
    }
    expect(document.head.querySelector('meta[name="referrer"]')?.getAttribute("content")).toBe(
      "no-referrer",
    );
    expect(document.head.querySelector('meta[name="robots"]')?.getAttribute("content")).toContain(
      "noindex",
    );
  });

  it("survives a reload after the fragment is gone", async () => {
    render(<SeatApp />).unmount();
    calls.length = 0;
    expect(window.location.hash).toBe("");
    await open();
    expect(calls[0]?.token).toBe("demo");
  });

  it("says the link is off when there is no token at all", () => {
    window.history.replaceState(null, "", "/rpg/seat");
    render(<SeatApp />);
    expect(screen.getByText("This seat link is no longer active")).toBeTruthy();
    expect(calls).toHaveLength(0);
  });
});

describe("the guest seat", () => {
  it("shows the scene, this seat's sheet and the others by name only", async () => {
    await open();
    expect(screen.getByText("Your move, Rook · Pilot")).toBeTruthy();
    expect(screen.getByText("40 turns left")).toBeTruthy();
    const seats = screen.getByLabelText("Seats");
    expect(within(seats).getByText("Dave")).toBeTruthy();
    expect(within(seats).getByText("you · stress 2/9")).toBeTruthy();
    // Another seat's stress is not part of the guest's view.
    expect(within(seats).queryByText("stress 5/9")).toBeNull();
    expect(screen.getAllByText("Vesper · GM").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Rook" }));
    const sheet = await screen.findByRole("dialog", { name: "Rook · Pilot" });
    expect(within(sheet).getByText("2/9")).toBeTruthy();
  });

  it("plays a move, chooses the roll and picks its own dice", async () => {
    await open();
    await send("I take the helm");
    const move = calls.find((c) => c.path === "/api/rpg-seat/move");
    expect(move?.body).toMatchObject({ text: "I take the helm" });
    expect(typeof move?.body?.pending_id).toBe("string");
    expect(await screen.findByText("39 turns left")).toBeTruthy();

    fireEvent.click(await screen.findByText("Push: +1d, 2 stress"));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Roll 3d" }));
    });
    expect(calls.find((c) => c.path === "/api/rpg-seat/choose")?.body).toMatchObject({
      push: true,
      bargain: false,
    });
    const dialog = await screen.findByRole("dialog", { name: /Roll for Rook · Fly/ });
    for (let die = 0; die < 3; die++) {
      await waitFor(() => expect(within(dialog).getByText(/tap any section/)).toBeTruthy());
      await act(async () => {
        fireEvent.click(within(dialog).getByLabelText("Section 1"));
      });
      if (die === 0) {
        // The tapped die shows every face it hid, as the owner's does.
        expect(within(dialog).getAllByLabelText(/^Face \d+$/).length).toBeGreaterThan(1);
      }
    }
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), { timeout: 3000 });
    expect(calls.filter((c) => c.path === "/api/rpg-seat/pick")).toHaveLength(3);
    expect(screen.getByText("picked by you")).toBeTruthy();
  });

  it("says a line in character as its move, quoted", async () => {
    await open();
    fireEvent.click(screen.getByRole("tab", { name: "Say" }));
    await send("Hold on");
    expect(calls.find((c) => c.path === "/api/rpg-seat/move")?.body).toMatchObject({
      text: "“Hold on”",
    });
  });

  it("waits, with the box off, while the spotlight is on someone else", async () => {
    rewrite = (_p, body) => {
      body.pending = null;
      body.spotlight = { seat: "s2", since: "" };
    };
    await open();
    expect(screen.getByText("Waiting on Dave")).toBeTruthy();
    const box = screen.getByLabelText("Your move") as HTMLTextAreaElement;
    expect(box.disabled).toBe(true);
    expect(box.placeholder).toBe("Waiting on Dave…");
  });

  it("offers help when another seat's roll asks for it", async () => {
    rewrite = (_p, body) => {
      body.pending = { id: "h1", seat: "s1", type: "help", for_seat: "s2", action: "fix" };
    };
    refuse = (path) => (path === "/api/rpg-seat/help" ? json({ ok: true }) : null);
    await open();
    expect(screen.getByText(/Help Dave fix\?/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Help" }));
    });
    expect(calls.find((c) => c.path === "/api/rpg-seat/help")?.body).toEqual({
      pending_id: "h1",
      help: true,
    });
  });
});

describe("a Traveller game", () => {
  it("shows the guest's check, the fight and its own Traveller sheet", async () => {
    rewrite = (_p, body) => {
      const you = body.you as Record<string, unknown>;
      you.sheet = {
        name: "Quorra",
        pack: "starwright_rules",
        lifepath: {
          name: "Quorra",
          step: "done",
          upp: "797875",
          chars: { full: { STR: 7, DEX: 9, END: 7, INT: 8, EDU: 7, SOC: 5 }, lost: {} },
          skills: { base: { "hull welding": 1 }, specialities: {} },
          careers: [],
          items: [],
          associates: [],
          credits: 100,
        },
      };
      body.ruleset = "traveller";
      body.combat = {
        round: 1,
        order: [{ id: "guard", name: "Dock guard", initiative: 2, dex: 7 }],
        npcs: [{ id: "guard", name: "Dock guard", chars: { full: { STR: 7, DEX: 7, END: 7 } } }],
      };
      body.pending = {
        id: "c1",
        seat: body.seat,
        type: "roll",
        roll: "check",
        skill: "Hull Welding",
        characteristic: "DEX",
        difficulty: "Average",
        target: 8,
        dms: [{ source: "DEX 9", value: 1 }],
        boon: false,
        bane: false,
        why: "Seal the hatch.",
        stage: "pick",
        pool: 2,
        sides: 6,
        picks: 2,
        picked: 0,
      };
    };
    render(<SeatApp />);
    await screen.findByText("The Lantern job", { selector: ".rpg-head-t" });
    // The dice wait for the guest to ask: the check card is read first.
    const pick = await screen.findByRole("button", { name: "Pick your dice (2)" });
    expect(screen.queryByText("Roll for Quorra · Hull Welding")).toBeNull();
    expect(screen.getByText("Your roll, before you make it")).toBeTruthy();
    expect(screen.getByText("Dock guard")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Quorra" }));
    expect(await screen.findByText("Quorra · Traveller")).toBeTruthy();
    fireEvent.click(pick);
    expect(await screen.findByText("Roll for Quorra · Hull Welding")).toBeTruthy();
  });
});

describe("refusals", () => {
  it("shows one friendly page for a dead link and forgets the token", async () => {
    await open();
    refuse = () => json({ detail: "This seat link is not active." }, 401);
    await send("Go");
    expect(await screen.findByText("This seat link is no longer active")).toBeTruthy();
    expect(window.sessionStorage.length).toBe(0);
  });

  it("re-reads the table when a move arrives too late", async () => {
    await open();
    refuse = (path) =>
      path === "/api/rpg-seat/move" ? json({ detail: "That decision has passed." }, 409) : null;
    const before = calls.filter((c) => c.path === "/api/rpg-seat").length;
    await send("Go");
    expect(await screen.findByText(/The table moved on/)).toBeTruthy();
    expect(calls.filter((c) => c.path === "/api/rpg-seat").length).toBeGreaterThan(before);
  });

  it("says when the seat is out of turns", async () => {
    await open();
    refuse = (path) =>
      path === "/api/rpg-seat/move" ? json({ detail: "This seat has no turns left." }, 429) : null;
    await send("Go");
    expect(await screen.findByText(/used all its turns/)).toBeTruthy();
  });

  it("asks a guest going too fast to slow down", async () => {
    await open();
    refuse = (path) =>
      path === "/api/rpg-seat/move" ? json({ detail: "Too many requests." }, 429) : null;
    await send("Go");
    expect(await screen.findByText("Slow down a moment, then try again.")).toBeTruthy();
  });

  it("turns the box off once the budget is spent", async () => {
    rewrite = (_p, body) => {
      body.turns_left = 0;
    };
    await open();
    expect(screen.getByText("0 turns left")).toBeTruthy();
    expect((screen.getByLabelText("Your move") as HTMLTextAreaElement).placeholder).toBe(
      "This seat has used all its turns.",
    );
  });
});

function sse(events: unknown[]): Response {
  const text = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join("");
  return new Response(
    new ReadableStream({
      start(c) {
        c.enqueue(new TextEncoder().encode(text));
        c.close();
      },
    }),
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  );
}

describe("keeping up with the table", () => {
  it("asks only for what follows on each re-read, and appends it", async () => {
    await open();
    const lines = screen.getByRole("log").children.length;
    await send("I take the helm");
    await screen.findByText("39 turns left");
    const reads = calls.filter((c) => c.path === "/api/rpg-seat");
    // The first read is the whole game; every one after it asks from the last line held.
    expect(reads[0]?.url).toBe("/api/rpg-seat");
    expect(reads.slice(1).every((c) => /\?after=\d+$/.test(c.url))).toBe(true);
    // The move's lines are appended once each, never the whole transcript again.
    await waitFor(() => expect(screen.getByRole("log").children.length).toBeGreaterThan(lines));
    expect(screen.getAllByText("I take the helm")).toHaveLength(1);
  });

  it("appends the stream's lines and states as they come, with no read per event", async () => {
    let streamed = false;
    refuse = (path) => {
      if (path !== "/api/rpg-seat/stream" || streamed) return null;
      streamed = true;
      return sse([
        { index: 0, entry: { t: "speech", seat: "s1", text: "Already here", at: "" } },
        { index: 99, entry: { t: "speech", seat: "s2", text: "From the stream", at: "" } },
        { state: { spotlight: { seat: "s2", since: "" }, pending: null }, status: "waiting" },
      ]);
    };
    await open();
    await waitFor(() => expect(streamed).toBe(true));
    await new Promise((r) => setTimeout(r, 50));
    // The first read; one for the gap at index 99; one as the stream closed. Never one per
    // event, and the line already held is not appended twice.
    expect(calls.filter((c) => c.path === "/api/rpg-seat").length).toBeLessThanOrEqual(3);
    expect(screen.queryByText("Already here")).toBeNull();
    const stream = calls.find((c) => c.path === "/api/rpg-seat/stream");
    expect(stream?.url).toMatch(/^\/api\/rpg-seat\/stream\?after=\d+$/);
  });

  it("applies a streamed line at the end of the transcript without reading the game", async () => {
    let streamed = false;
    let held = 0;
    refuse = (path) => {
      if (path !== "/api/rpg-seat/stream" || streamed) return null;
      streamed = true;
      return sse([
        { index: held, entry: { t: "speech", seat: "s2", text: "Right behind you", at: "" } },
        { state: { spotlight: { seat: "s2", since: "" }, pending: null }, status: "waiting" },
      ]);
    };
    rewrite = (_p, body) => {
      held = (body.offset as number) + (body.transcript as unknown[]).length;
    };
    await open();
    expect(await screen.findByText("Right behind you")).toBeTruthy();
    expect(screen.getAllByText("Right behind you")).toHaveLength(1);
  });

  it("keeps a state the stream sent over a read that went out before it", async () => {
    // A gap sends a read out; while it is out the stream says the move was answered. The
    // read comes back with the old pending move: only its transcript may land.
    let first: Record<string, unknown> | null = null;
    rewrite = (_p, body) => {
      first ??= structuredClone(body);
    };
    const base = globalThis.fetch;
    let reads = 0;
    let streamed = false;
    let release = () => {};
    const held = new Promise<void>((r) => {
      release = r;
    });
    vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
      const path = new URL(input, "http://box").pathname;
      if (path === "/api/rpg-seat") {
        reads += 1;
        if (reads === 2) {
          const response = await base(input, init);
          await held;
          return response;
        }
        // Later reads never answer, so nothing after the stale one can paper over it.
        if (reads > 2) return new Promise<Response>(() => {});
      }
      if (path === "/api/rpg-seat/stream" && !streamed) {
        streamed = true;
        const { transcript: _t, offset: _o, ...state } = first ?? {};
        return sse([
          { index: 99, entry: { t: "speech", seat: "s2", text: "Far ahead", at: "" } },
          { state: { ...state, pending: null, spotlight: { seat: "s2", since: "" } } },
        ]);
      }
      return base(input, init);
    });
    await open();
    expect(await screen.findByText("Waiting on Dave")).toBeTruthy();
    await waitFor(() => expect(reads).toBeGreaterThanOrEqual(2));
    await act(async () => {
      release();
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(screen.getByText("Waiting on Dave")).toBeTruthy();
    expect((screen.getByLabelText("Your move") as HTMLTextAreaElement).disabled).toBe(true);
  });

  it("keeps trying when the table cannot be reached at first", async () => {
    let fails = 1;
    refuse = (path) => {
      if (path !== "/api/rpg-seat" || fails <= 0) return null;
      fails -= 1;
      return json({ detail: "The box is restarting." }, 503);
    };
    render(<SeatApp />);
    expect(await screen.findByText(/The box is restarting\. Trying again/)).toBeTruthy();
    expect(
      await screen.findByText("The Lantern job", { selector: ".rpg-head-t" }, { timeout: 4000 }),
    ).toBeTruthy();
    // The token was kept: only a dead link forgets it.
    expect(window.sessionStorage.length).toBeGreaterThan(0);
  });

  it("shows how the game ended, and stops asking for news", async () => {
    rewrite = (_p, body) => {
      (body.game as { status: string }).status = "done";
      body.pending = null;
      (body.transcript as unknown[]).push({ t: "end", summary: "The Magpie got away.", at: "" });
    };
    await open();
    expect(screen.getByText("Ended")).toBeTruthy();
    expect(screen.getByText("The Magpie got away.")).toBeTruthy();
    expect((screen.getByLabelText("Your move") as HTMLTextAreaElement).placeholder).toBe(
      "The game has ended.",
    );
    await new Promise((r) => setTimeout(r, 50));
    expect(calls.some((c) => c.path === "/api/rpg-seat/stream")).toBe(false);
  });
});
