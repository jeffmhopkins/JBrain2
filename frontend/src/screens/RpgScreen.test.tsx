import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { asTravellerLists, mockSeatLinks, resetMockRpg, rpgRoute } from "../api/mockRpg";
import { clearLastValues, setLastValueOwner } from "../lastValue";
import { RpgScreen } from "./RpgScreen";

// The screen runs against the dev:mock RPG routes, which fake the §11 contract's shapes, so
// these tests drive the client methods, the mock and the screen together. The home lists only
// Traveller's rows, so its lists are tagged Traveller; each game still plays as the mock has it.
const calls: { path: string; method: string; body: unknown }[] = [];

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  resetMockRpg();
  calls.length = 0;
  vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://box");
    const method = init?.method ?? "GET";
    calls.push({
      path: url.pathname,
      method,
      body: init?.body ? JSON.parse(String(init.body)) : null,
    });
    return asTravellerLists(url.pathname, method, rpgRoute(url.pathname, method, url, init, json));
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function openGame(title: string) {
  render(<RpgScreen />);
  const games = await screen.findByLabelText("Games");
  fireEvent.click(await within(games).findByText(title, { selector: ".rpg-t" }));
  await screen.findByText(title, { selector: ".rpg-head-t" });
}

describe("RpgScreen", () => {
  it("paints the scene on ask and switches the game's pictures off", async () => {
    await openGame("The Lantern job");
    fireEvent.click(await screen.findByRole("button", { name: /Picture this/ }));
    const img = await screen.findByAltText("The picture you asked for");
    expect(img.getAttribute("src")).toContain("data:image/svg+xml");
    expect(calls.some((c) => c.path.endsWith("/pictures") && c.method === "POST")).toBe(true);
    // One picture under the newest words: the ask goes away once it is there.
    expect(screen.queryByRole("button", { name: /Picture this/ })).toBeNull();
    const toggle = screen.getByRole("button", { name: "Scene pictures" });
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle.getAttribute("aria-pressed")).toBe("false"));
    expect(calls.find((c) => c.path.endsWith("/pictures/on"))?.body).toEqual({ on: false });
  });

  it("lists the games, marking the one with the owner's seat", async () => {
    render(<RpgScreen />);
    const games = await screen.findByLabelText("Games");
    expect(await within(games).findByText("The Lantern job")).toBeTruthy();
    expect(within(games).getByText("Dust and debts")).toBeTruthy();
    expect(within(games).getByText("Your seat")).toBeTruthy();
    expect(within(games).getByText("AI only")).toBeTruthy();
  });

  it("opens on the last visit's games while the box is slow to answer", async () => {
    setLastValueOwner("owner-1");
    try {
      const first = render(<RpgScreen />);
      await within(await screen.findByLabelText("Games")).findByText("The Lantern job");
      first.unmount();

      vi.stubGlobal("fetch", () => new Promise(() => {}));
      render(<RpgScreen />);

      // On the first paint, with nothing back from the box.
      expect(within(screen.getByLabelText("Games")).getByText("The Lantern job")).toBeTruthy();
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });

  it("keeps the last games shown when a read fails", async () => {
    setLastValueOwner("owner-1");
    try {
      const first = render(<RpgScreen />);
      await within(await screen.findByLabelText("Games")).findByText("The Lantern job");
      first.unmount();

      vi.stubGlobal("fetch", async () => json({ detail: "The RPG is not on this box." }, 503));
      render(<RpgScreen />);

      expect(await screen.findByText("The RPG is not on this box.")).toBeTruthy();
      expect(within(screen.getByLabelText("Games")).getByText("The Lantern job")).toBeTruthy();
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });

  it("shows an error when the games cannot be read", async () => {
    vi.stubGlobal("fetch", async () => json({ detail: "The RPG is not on this box." }, 503));
    render(<RpgScreen />);
    expect(await screen.findByText("The RPG is not on this box.")).toBeTruthy();
  });

  it("draws the director's view: seats with stress, the spotlight, clocks and the table", async () => {
    await openGame("The Lantern job");
    const seats = screen.getByLabelText("Seats");
    expect(within(seats).getByText("stress 5/9")).toBeTruthy();
    expect(seats.querySelector(".rpg-seat.spot")?.textContent).toContain("Rook");
    expect(screen.getByText("Corvex patrol arrives")).toBeTruthy();
    expect(screen.getAllByText("Vesper · GM").length).toBeGreaterThan(0);
    expect(screen.getByText("Dave · Minecraft_Dave")).toBeTruthy();
    expect(screen.getByText("Crack the vault +2")).toBeTruthy();
    expect(screen.getByText("Your move, Rook · Pilot")).toBeTruthy();
    expect(screen.getByText("You: Rook")).toBeTruthy();
  });

  it("plays a whole roll: move, choose, pick every die, and the roll lands in the game", async () => {
    await openGame("The Lantern job");
    // Table talk never ends the turn and names who answers; Turn is the move.
    fireEvent.click(screen.getByRole("tab", { name: "Table" }));
    fireEvent.click(screen.getByRole("button", { name: "AI players" }));
    fireEvent.change(screen.getByLabelText("Your move"), { target: { value: "Take it?" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    const talked = calls.find((c) => c.path.endsWith("/talk"));
    expect(talked?.body).toMatchObject({ text: "Take it?", to: "ai" });
    expect(calls.some((c) => c.path.endsWith("/move"))).toBe(false);
    expect(await screen.findByText("Take it?")).toBeTruthy();
    expect(screen.getByText(/→ the AI players · table talk/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Turn" }));
    fireEvent.change(screen.getByLabelText("Your move"), { target: { value: "I grab the case" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    const move = calls.find((c) => c.path.endsWith("/move"));
    expect(move?.body).toMatchObject({ text: "I grab the case" });

    // The roll card: a push and a bargain are one or the other, never both.
    await screen.findByText("Push: +1d, 2 stress");
    expect(screen.getByRole("button", { name: "Roll 2d" })).toBeTruthy();
    fireEvent.click(screen.getByText("Push: +1d, 2 stress"));
    fireEvent.click(screen.getByText("Bargain: +1d"));
    expect(screen.getByText(/The cost: Corvex/)).toBeTruthy();
    expect(screen.getByText("Push: +1d, 2 stress").getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(screen.getByText("Help from Dave: +1d"));
    fireEvent.click(screen.getByText("Less risk, less effect"));
    expect(screen.getByText("Controlled")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Roll 4d" }));
    });
    const chose = calls.find((c) => c.path.endsWith("/roll/choose"));
    expect(chose?.body).toMatchObject({
      push: false,
      bargain: true,
      help: "s2",
      trade: "position",
    });

    // The dice sheet comes up by itself, one board per die.
    const dialog = await screen.findByRole("dialog", { name: /Roll for Rook · Fly/ });
    for (let die = 0; die < 4; die++) {
      await waitFor(() => expect(within(dialog).getByText(/tap any section/)).toBeTruthy());
      await act(async () => {
        fireEvent.click(within(dialog).getByLabelText("Section 1"));
      });
    }
    // A read landing in the outcome's hold (here, Pause's) must not cut the outcome short.
    await waitFor(() =>
      expect(within(dialog).getByText(/^(Critical|Success|Bad outcome)/)).toBeTruthy(),
    );
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    });
    expect(screen.getByRole("dialog", { name: /Roll for Rook/ })).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), { timeout: 3000 });
    expect(screen.getByText("picked by you")).toBeTruthy();
    // No board reached the client but the four just tapped, each in its own pick response.
    expect(calls.filter((c) => c.path.endsWith("/roll/pick"))).toHaveLength(4);
  });

  it("brings the dice back after the sheet is swiped away", async () => {
    await openGame("The Lantern job");
    fireEvent.change(screen.getByLabelText("Your move"), { target: { value: "Go" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Roll 2d" }));
    });
    await screen.findByRole("dialog");
    fireEvent.click(screen.getByLabelText("Close"));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByText("Pick your dice"));
    expect(await screen.findByRole("dialog")).toBeTruthy();
  });

  it("takes the dice down when the roll goes away without them", async () => {
    await openGame("The Lantern job");
    fireEvent.change(screen.getByLabelText("Your move"), { target: { value: "Go" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Roll 2d" }));
    });
    await screen.findByRole("dialog");
    // Handed back from another device: the seat's pending is gone.
    await act(async () => {
      await fetch("/api/rpg/games/1/seats/s1/hand", {
        method: "POST",
        body: JSON.stringify({ persona: "crew" }),
      });
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("asks before a consequence and lets the owner take it", async () => {
    await openGame("The Lantern job");
    fireEvent.change(screen.getByLabelText("Your move"), { target: { value: "Go" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    vi.spyOn(Math, "random").mockReturnValue(0.99);
    fireEvent.click(await screen.findByText("More risk, more effect"));
    expect(screen.getByText("Desperate")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Roll 2d" }));
    });
    const dialog = await screen.findByRole("dialog");
    for (let die = 0; die < 2; die++) {
      await waitFor(() => expect(within(dialog).getByText(/tap any section/)).toBeTruthy());
      await act(async () => {
        fireEvent.click(within(dialog).getByLabelText("Section 1"));
      });
    }
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), { timeout: 3000 });
    expect(screen.getByText("Level 2 harm: Burned hands")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByText("Take it"));
    });
    expect(await screen.findByText("Rook: moderate harm, Burned hands")).toBeTruthy();
    vi.restoreAllMocks();
  });

  it("resists a consequence on the owner's own dice", async () => {
    await openGame("The Lantern job");
    // Hold the shuffle still, so every board reads 1 to 6 and section 1 is always a 1.
    vi.spyOn(Math, "random").mockReturnValue(0.99);
    fireEvent.change(screen.getByLabelText("Your move"), { target: { value: "Go" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Roll 2d" }));
    });
    let dialog = await screen.findByRole("dialog");
    for (let die = 0; die < 2; die++) {
      await waitFor(() => expect(within(dialog).getByText(/tap any section/)).toBeTruthy());
      await act(async () => {
        fireEvent.click(within(dialog).getByLabelText("Section 1"));
      });
    }
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), { timeout: 3000 });
    expect(screen.getByText("Bad outcome")).toBeTruthy();
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Resist" }));
    });
    dialog = await screen.findByRole("dialog", { name: /Resist/ });
    expect(within(dialog).getByText(/resist with Prowess/)).toBeTruthy();
    for (let die = 0; die < 3; die++) {
      await waitFor(() => expect(within(dialog).getByText(/tap any section/)).toBeTruthy());
      await act(async () => {
        fireEvent.click(within(dialog).getByLabelText("Section 1"));
      });
    }
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), { timeout: 3000 });
    // Resisting costs 6 minus the best die.
    expect(screen.getByText("Rook takes 5 stress")).toBeTruthy();
    vi.restoreAllMocks();
  });

  it("watches an AI-only table, pauses it and takes a seat", async () => {
    await openGame("Dust and debts");
    expect(screen.getByText("AI only")).toBeTruthy();
    // Nothing is pending on Sable, so the turn is the GM's.
    expect(screen.getByText("Vesper · thinking")).toBeTruthy();
    expect(screen.queryByLabelText("Your move")).toBeNull();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    });
    expect(await screen.findByText("Paused")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Resume" }));
    });
    fireEvent.click(screen.getByRole("button", { name: "Take a seat" }));
    const sheet = await screen.findByRole("dialog", { name: "Take a seat" });
    const takes = within(sheet).getAllByRole("button", { name: "Take" });
    await act(async () => {
      fireEvent.click(takes[2] as HTMLElement);
    });
    expect(await screen.findByText("You: Sable")).toBeTruthy();
    expect(screen.getByText("Your move, Sable · Face")).toBeTruthy();
    expect(screen.getByLabelText("Your move")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Seats" }));
    const again = await screen.findByRole("dialog", { name: "Take a seat" });
    await act(async () => {
      fireEvent.click(within(again).getByRole("button", { name: "Give back" }));
    });
    const hand = calls.find((c) => c.path.endsWith("/hand"));
    expect(hand?.body).toEqual({ persona: "crew" });
    expect(await screen.findByText("AI only")).toBeTruthy();
  });

  it("asks the DM out of character and shows the answer only here", async () => {
    await openGame("The Lantern job");
    fireEvent.click(screen.getByRole("tab", { name: "Ask" }));
    fireEvent.change(screen.getByLabelText("Your move"), {
      target: { value: "How does pushing work?" },
    });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    expect(await screen.findByText(/Pushing costs 2 stress/)).toBeTruthy();
    expect(screen.getByText("How does pushing work?")).toBeTruthy();
    expect(screen.getByText("Only you see this")).toBeTruthy();
    expect(calls.find((c) => c.path.endsWith("/ask"))?.body).toEqual({
      text: "How does pushing work?",
    });
    expect(calls.some((c) => c.path.endsWith("/move"))).toBe(false);
  });

  it("strikes the DM's words it took back when a question shows they were wrong", async () => {
    await openGame("The Lantern job");
    fireEvent.click(screen.getByRole("tab", { name: "Ask" }));
    fireEvent.change(screen.getByLabelText("Your move"), {
      target: { value: "Didn't you skip my roll? That seems wrong." },
    });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    expect(await screen.findByText("Roll for it first: Rook, sneak.")).toBeTruthy();
    expect(screen.getByText(/took that back: I skipped your roll\./)).toBeTruthy();
    const struck = document.querySelectorAll(".rpg-taken");
    expect(struck.length).toBe(1);
    expect(struck[0]?.textContent).toContain("taken back");
  });

  it("clears the box as a question goes, so a slow answer never wipes a move typed since", async () => {
    await openGame("The Lantern job");
    let answer: (r: Response) => void = () => {};
    vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
      const url = new URL(input, "http://box");
      if (url.pathname.endsWith("/ask")) {
        return new Promise<Response>((r) => {
          answer = r;
        });
      }
      return rpgRoute(url.pathname, init?.method ?? "GET", url, init, json);
    });
    fireEvent.click(screen.getByRole("tab", { name: "Ask" }));
    const box = screen.getByLabelText("Your move") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "Can I push twice?" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    expect(box.value).toBe("");
    fireEvent.click(screen.getByRole("tab", { name: "Turn" }));
    fireEvent.change(box, { target: { value: "I dive for the console" } });
    await act(async () => {
      answer(json({ answer: "Once per roll." }));
    });
    expect(await screen.findByText("Once per roll.")).toBeTruthy();
    expect(box.value).toBe("I dive for the console");
  });

  it("can ask while a card waits on the owner, and names the question a refusal lost", async () => {
    await openGame("The Lantern job");
    fireEvent.change(screen.getByLabelText("Your move"), { target: { value: "Punch it" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    const box = screen.getByLabelText("Your move") as HTMLTextAreaElement;
    expect(box.disabled).toBe(true);
    fireEvent.click(screen.getByRole("tab", { name: "Ask" }));
    expect(box.disabled).toBe(false);
    vi.stubGlobal("fetch", async () =>
      json({ detail: "Still answering your last question." }, 409),
    );
    fireEvent.change(box, { target: { value: "Who runs the dock?" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    expect(
      await screen.findByText(
        "“Who runs the dock?” wasn't answered: Still answering your last question.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("Only you see this")).toBeNull();
  });

  it("says when a decision has already passed", async () => {
    await openGame("The Lantern job");
    // Another device answered first: the pending id this screen holds is stale.
    await act(async () => {
      await fetch("/api/rpg/games/1/move", {
        method: "POST",
        body: JSON.stringify({ pending_id: "p1", text: "elsewhere" }),
      });
    });
    fireEvent.change(screen.getByLabelText("Your move"), { target: { value: "Go" } });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Send"));
    });
    expect(await screen.findByText("That decision has passed.")).toBeTruthy();
  });
});

describe("Sharing a seat", () => {
  it("mints a link once, copies it, lists it with its turns, and revokes it", async () => {
    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await openGame("The Lantern job");
    fireEvent.click(screen.getByRole("button", { name: "Seats" }));
    const seats = await screen.findByRole("dialog", { name: "Take a seat" });
    fireEvent.click(within(seats).getByRole("button", { name: "Share Sable's seat" }));
    const sheet = await screen.findByRole("dialog", { name: "Share Sable's seat" });
    fireEvent.change(within(sheet).getByLabelText("Works for (hours)"), {
      target: { value: "6" },
    });
    await act(async () => {
      fireEvent.click(within(sheet).getByRole("button", { name: /Create link/ }));
    });
    expect(calls.find((c) => c.path.endsWith("/seats/s3/link"))?.body).toEqual({
      hours: 6,
      turn_budget: 40,
    });
    const link = (await within(sheet).findByDisplayValue(/\/rpg\/seat#t=/)) as HTMLInputElement;
    expect(link.value).toBe(`${window.location.origin}/rpg/seat#t=mock-seat-1`);
    await act(async () => {
      fireEvent.click(within(sheet).getByRole("button", { name: /Copy link/ }));
    });
    expect(writeText).toHaveBeenCalledWith(link.value);
    expect(await within(sheet).findByText("live")).toBeTruthy();
    expect(within(sheet).getByText(/0\/40 turns · expires/)).toBeTruthy();
    // The listing never carries a token.
    expect(JSON.stringify(calls.filter((c) => c.path.endsWith("/links")))).not.toContain(
      "mock-seat",
    );
    await waitFor(() =>
      expect(within(screen.getByLabelText("Seats")).getByText("Guest")).toBeTruthy(),
    );

    await act(async () => {
      fireEvent.click(within(sheet).getByRole("button", { name: "Revoke the link for Sable" }));
    });
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/api/rpg/links/l1")).toBe(true);
    expect(await within(sheet).findByText("revoked")).toBeTruthy();
  });

  it("says that taking the seat back ends the link", async () => {
    await openGame("The Lantern job");
    fireEvent.click(screen.getByRole("button", { name: "Seats" }));
    const seats = await screen.findByRole("dialog", { name: "Take a seat" });
    fireEvent.click(within(seats).getByRole("button", { name: "Share Sable's seat" }));
    const sheet = await screen.findByRole("dialog", { name: "Share Sable's seat" });
    expect(within(sheet).getByText(/Taking the seat back ends that link/)).toBeTruthy();
    expect(within(sheet).queryByText(/pauses/)).toBeNull();
  });

  it("revokes an expired link, and takes a stranded guest seat back from the table", async () => {
    await openGame("The Lantern job");
    fireEvent.click(screen.getByRole("button", { name: "Seats" }));
    const seats = await screen.findByRole("dialog", { name: "Take a seat" });
    fireEvent.click(within(seats).getByRole("button", { name: "Share Sable's seat" }));
    const sheet = await screen.findByRole("dialog", { name: "Share Sable's seat" });
    await act(async () => {
      fireEvent.click(within(sheet).getByRole("button", { name: /Create link/ }));
    });
    await within(sheet).findByText("live");
    // A day passes with the game waiting on the seat: the link runs past its time.
    const made = mockSeatLinks().at(-1);
    if (!made) throw new Error("no link");
    const later = Date.now() + 25 * 3_600_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(later);
    fireEvent.click(within(sheet).getByRole("button", { name: "Close" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Seats" }));
    });
    const again = await screen.findByRole("dialog", { name: "Take a seat" });
    fireEvent.click(within(again).getByRole("button", { name: "Share Sable's seat" }));
    const listed = await screen.findByRole("dialog", { name: "Share Sable's seat" });
    expect(await within(listed).findByText("expired")).toBeTruthy();
    expect(within(listed).getByRole("button", { name: "Revoke the link for Sable" })).toBeTruthy();
    fireEvent.click(within(listed).getByRole("button", { name: "Close" }));

    // The table itself offers the seat back, with no trip through the share sheet.
    const back = await screen.findByRole("button", { name: "Take back" }, { timeout: 5000 });
    expect(screen.getByText(/the guest's link has expired/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(back);
    });
    expect(
      calls.some((c) => c.method === "DELETE" && c.path === `/api/rpg/links/${made.link_id}`),
    ).toBe(true);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Take back" })).toBeNull());
    expect(within(screen.getByLabelText("Seats")).queryByText("Guest")).toBeNull();
    clock.mockRestore();
  });

  it("offers the seat back when a guest's link has spent its turns", async () => {
    await openGame("The Lantern job");
    fireEvent.click(screen.getByRole("button", { name: "Seats" }));
    const seats = await screen.findByRole("dialog", { name: "Take a seat" });
    fireEvent.click(within(seats).getByRole("button", { name: "Share Sable's seat" }));
    const sheet = await screen.findByRole("dialog", { name: "Share Sable's seat" });
    fireEvent.change(within(sheet).getByLabelText("Turns it may take"), {
      target: { value: "1" },
    });
    await act(async () => {
      fireEvent.click(within(sheet).getByRole("button", { name: /Create link/ }));
    });
    await within(sheet).findByText("live");
    fireEvent.click(within(sheet).getByRole("button", { name: "Close" }));
    const link = mockSeatLinks().at(-1);
    if (!link) throw new Error("no link");
    expect(screen.queryByRole("button", { name: "Take back" })).toBeNull();
    // The guest plays its one turn from its own page.
    await act(async () => {
      const view = (await (
        await fetch("/api/rpg-seat", { headers: { "X-Seat-Token": link.token } })
      ).json()) as { pending: { id: string } };
      await fetch("/api/rpg-seat/move", {
        method: "POST",
        headers: { "X-Seat-Token": link.token },
        body: JSON.stringify({ pending_id: view.pending.id, text: "I go" }),
      });
    });
    expect(
      await screen.findByText(/the guest's link has used all its turns/, {}, { timeout: 5000 }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Take back" })).toBeTruthy();
  });

  it("offers Share only on a crew seat with a character", async () => {
    await openGame("The Lantern job");
    fireEvent.click(screen.getByRole("button", { name: "Seats" }));
    const seats = await screen.findByRole("dialog", { name: "Take a seat" });
    expect(within(seats).getAllByRole("button", { name: /^Share / })).toHaveLength(3);
  });
});
