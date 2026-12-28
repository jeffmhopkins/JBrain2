import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type CardMatch, type CardStack, type StackCard } from "../api/client";
import { type CardsDeps, CardsScreen, money, stackSummary } from "./CardsScreen";

function match(id: string, number: string, market: number, set = "Base Set"): CardMatch {
  return {
    catalog_id: id,
    name: "Mewtwo ex",
    number,
    set_name: set,
    set_total: 128,
    rarity: null,
    types: ["Psychic"],
    price: {
      source: "tcgplayer",
      variant: "holofoil",
      currency: "USD",
      market,
      low: null,
      updated: null,
    },
  };
}

function card(over: Partial<StackCard> = {}): StackCard {
  return {
    id: "c1",
    kind: "pokemon",
    name: "Gyarados",
    number: "6/102",
    set_name: "Base Set",
    illustrator: "Mitsuhiro Arita",
    hp: 100,
    attacks: [],
    rarity: null,
    first_edition: false,
    condition: "HP",
    condition_notes: "",
    confidence: 0.9,
    timestamp_ms: null,
    seen: 1,
    has_crop: true,
    crop_sha256: "a".repeat(64),
    match: { ...match("base1-6", "6", 53.03), name: "Gyarados", set_total: 102 },
    candidates: [],
    question: "",
    rejected: false,
    removed: false,
    value: 21.21,
    currency: "USD",
    ...over,
  };
}

const ASKED = card({
  id: "c2",
  name: "Mewtwo ex",
  number: "054/128",
  match: null,
  value: null,
  currency: null,
  condition: "NM",
  candidates: [
    match("30th-064", "064", 3.1, "30th Celebration"),
    match("pr-054", "054", 2.4, "Prismatic"),
  ],
  question: "no printing of that name has the number that was read",
});

function stack(over: Partial<CardStack> = {}): CardStack {
  return {
    id: "s1",
    title: "Holiday stack",
    source_kind: "video",
    status: "ready",
    error: null,
    frames: 600,
    stills: 4,
    created_at: "2026-12-27T20:00:00Z",
    scanned_at: "2026-12-27T20:02:00Z",
    card_count: 2,
    open_questions: 1,
    total_value: 21.21,
    share_url: null,
    cards: [card(), ASKED],
    ...over,
  };
}

function deps(over: Partial<CardsDeps> = {}): CardsDeps {
  return {
    list: vi.fn(async () => [stack()]),
    get: vi.fn(async () => stack()),
    upload: vi.fn(async (file: File) => ({
      sha256: "f".repeat(64),
      media_type: file.type,
      size_bytes: file.size,
    })),
    create: vi.fn(async () => stack({ id: "new", status: "scanning", cards: [], card_count: 0 })),
    rename: vi.fn(async (_id: string, title: string) => stack({ title })),
    rescan: vi.fn(async () => stack({ status: "scanning" })),
    answer: vi.fn(async () => card()),
    share: vi.fn(async () => stack({ share_url: "/s/abc/" })),
    unshare: vi.fn(async () => stack()),
    remove: vi.fn(async () => {}),
    ...over,
  };
}

async function openStack(d: CardsDeps) {
  render(<CardsScreen deps={d} />);
  fireEvent.click(await screen.findByRole("button", { name: /Holiday stack/ }));
  await screen.findByText("Most valuable first");
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("money and summary", () => {
  it("says dollars and euros, and an unpriced card plainly", () => {
    expect(money(21.2, "USD")).toBe("$21.20");
    expect(money(4, "EUR")).toBe("€4.00");
    expect(money(null, null)).toBe("no price");
  });

  it("counts the cards and what is still to check", () => {
    expect(stackSummary(stack())).toBe("2 cards from a video · 1 to check");
    expect(stackSummary(stack({ open_questions: 0, card_count: 1 }))).toBe("1 card from a video");
    expect(stackSummary(stack({ status: "scanning" }))).toBe("Reading the cards…");
  });
});

describe("CardsScreen", () => {
  it("lists stacks with their totals, and says when there are none", async () => {
    const d = deps({
      list: vi.fn(async () => [stack({ share_url: "https://box.example/s/abc/" })]),
    });
    const { unmount } = render(<CardsScreen deps={d} />);
    const row = await screen.findByRole("button", { name: /Holiday stack/ });
    expect(row).toHaveTextContent("$21.21");
    expect(row).toHaveTextContent("1 to check");
    expect(row).toHaveTextContent("Shared");
    unmount();
    render(<CardsScreen deps={deps({ list: vi.fn(async () => []) })} />);
    expect(await screen.findByText(/No stacks yet/)).toBeInTheDocument();
  });

  it("sends a recorded clip, makes a stack of it and opens it while it scans", async () => {
    const d = deps({ get: vi.fn(async () => stack({ id: "new", status: "scanning", cards: [] })) });
    render(<CardsScreen deps={d} />);
    await screen.findByRole("button", { name: /Holiday stack/ });
    const clip = new File(["x".repeat(10)], "cards.mp4", { type: "video/mp4" });
    fireEvent.change(screen.getByLabelText("Record a video"), { target: { files: [clip] } });
    await waitFor(() =>
      expect(d.create).toHaveBeenCalledWith([{ sha256: "f".repeat(64), media_type: "video/mp4" }]),
    );
    expect(d.upload).toHaveBeenCalledWith(clip, expect.any(Function), expect.any(AbortSignal));
    expect(await screen.findByText(/Reading the cards\. A short clip/)).toBeInTheDocument();
  });

  it("refuses a video mixed with photos before sending anything", async () => {
    const d = deps();
    render(<CardsScreen deps={d} />);
    await screen.findByRole("button", { name: /Holiday stack/ });
    const files = [
      new File(["a"], "a.mp4", { type: "video/mp4" }),
      new File(["b"], "b.jpg", { type: "image/jpeg" }),
    ];
    fireEvent.change(screen.getByLabelText("Pick a video or photos"), { target: { files } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Scan one video on its own");
    expect(d.upload).not.toHaveBeenCalled();
  });

  it("says the box's refusal of an upload in its own words", async () => {
    const d = deps({
      upload: vi.fn(async () => {
        throw new ApiError(413, "That photo is larger than 50 MB.");
      }),
    });
    render(<CardsScreen deps={d} />);
    await screen.findByRole("button", { name: /Holiday stack/ });
    fireEvent.change(screen.getByLabelText("Take a photo"), {
      target: { files: [new File(["a"], "a.jpg", { type: "image/jpeg" })] },
    });
    expect(await screen.findByRole("alert")).toHaveTextContent("larger than 50 MB");
    expect(d.create).not.toHaveBeenCalled();
  });

  it("asks about an unsure card and sends the printing the owner picks", async () => {
    const d = deps();
    await openStack(d);
    expect(screen.getByText("$21.21", { selector: ".cv-total-n" })).toBeInTheDocument();
    expect(screen.getByText(/Which Mewtwo ex is this\?/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "064/128 · 30th Celebration · $3.10" }));
    await waitFor(() =>
      expect(d.answer).toHaveBeenCalledWith("s1", "c2", { catalog_id: "30th-064" }),
    );
    await waitFor(() => expect(d.get).toHaveBeenCalledTimes(2));
  });

  it("takes none of these from the question card, and asks no more about a rejected card", async () => {
    const d = deps();
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: "None of these" }));
    await waitFor(() => expect(d.answer).toHaveBeenCalledWith("s1", "c2", { none_of_these: true }));
    cleanup();
    const rejected = { ...ASKED, rejected: true, question: "you said it is none of these" };
    const quiet = stack({ open_questions: 0, cards: [card(), rejected] });
    await openStack(deps({ list: vi.fn(async () => [quiet]), get: vi.fn(async () => quiet) }));
    expect(screen.queryByText(/Which Mewtwo ex is this\?/)).not.toBeInTheDocument();
  });

  it("says so when the clipboard can't be reached", async () => {
    vi.stubGlobal("navigator", {
      ...navigator,
      clipboard: { writeText: vi.fn(async () => Promise.reject(new Error("denied"))) },
    });
    const shared = stack({ share_url: "https://box.example/s/abc/" });
    await openStack(deps({ list: vi.fn(async () => [shared]), get: vi.fn(async () => shared) }));
    fireEvent.click(screen.getByRole("button", { name: /Copy link/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't reach the clipboard");
  });

  it("offers to start a stuck scan again", async () => {
    const scanning = stack({ status: "scanning", cards: [] });
    const d = deps({ list: vi.fn(async () => [scanning]), get: vi.fn(async () => scanning) });
    render(<CardsScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: /Holiday stack/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Start it again" }));
    await waitFor(() => expect(d.rescan).toHaveBeenCalledWith("s1"));
  });

  it("fixes a card's condition or sets it aside from its sheet", async () => {
    const d = deps();
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: "LP" }));
    await waitFor(() => expect(d.answer).toHaveBeenCalledWith("s1", "c1", { condition: "LP" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Not a card" }));
    await waitFor(() => expect(d.answer).toHaveBeenCalledWith("s1", "c1", { removed: true }));
  });

  it("makes the share page, shows its link on this origin, and turns it off on confirm", async () => {
    const d = deps();
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Make share page/ }));
    expect(await screen.findByText(`${window.location.origin}/s/abc/`)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open/ })).toHaveAttribute(
      "rel",
      "noreferrer noopener",
    );
    fireEvent.click(screen.getByRole("button", { name: "Turn off link" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Turn off" }));
    await waitFor(() => expect(d.unshare).toHaveBeenCalledWith("s1"));
    expect(await screen.findByRole("button", { name: /Make share page/ })).toBeInTheDocument();
  });

  it("says why a scan stopped and scans again", async () => {
    const failed = stack({ status: "failed", error: "ffmpeg could not read the clip", cards: [] });
    const d = deps({ list: vi.fn(async () => [failed]), get: vi.fn(async () => failed) });
    render(<CardsScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: /Holiday stack/ }));
    expect(await screen.findByText(/ffmpeg could not read the clip/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Scan again" }));
    await waitFor(() => expect(d.rescan).toHaveBeenCalledWith("s1"));
  });

  it("polls a scanning stack until its cards land", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const get = vi
      .fn<CardsDeps["get"]>()
      .mockResolvedValueOnce(stack({ status: "scanning", cards: [] }))
      .mockResolvedValue(stack());
    const d = deps({ get });
    render(<CardsScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: /Holiday stack/ }));
    await screen.findByText(/Reading the cards\. A short clip/);
    await act(async () => {
      vi.advanceTimersByTime(3100);
    });
    expect(await screen.findByText("Most valuable first")).toBeInTheDocument();
  });

  it("deletes a stack on confirm and goes back to the list", async () => {
    const d = deps();
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Delete stack/ }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(d.remove).toHaveBeenCalledWith("s1"));
    expect(await screen.findByText("Stacks", { selector: "h2" })).toBeInTheDocument();
  });
});
