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
