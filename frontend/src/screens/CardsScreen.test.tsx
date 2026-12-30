import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  type CardMatch,
  type CardStack,
  type GeneratedVideoStatus,
  type StackCard,
  type TraceStep,
  api,
} from "../api/client";
import { fmtMs, nowLine } from "./CardScanSteps";
import {
  type CardsDeps,
  CardsScreen,
  combineWords,
  money,
  readingNow,
  stackSummary,
} from "./CardsScreen";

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
    source_sha256: "b".repeat(64),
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

function video(over: Partial<GeneratedVideoStatus> = {}): GeneratedVideoStatus {
  return {
    video_id: "v1",
    title: "Card reel",
    status: "ready",
    progress: 1,
    frames_done: 0,
    frames_total: 0,
    duration_s: 20,
    width: 1080,
    height: 1920,
    fps: 30,
    size_bytes: 1,
    source_size_bytes: null,
    quality: "standard",
    recipe: "slideshow",
    error: null,
    audio: null,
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
    add: vi.fn(async () => stack({ status: "scanning" })),
    combine: vi.fn(async () => stack({ title: "Combined" })),
    deleteCard: vi.fn(async () => stack({ cards: [ASKED] })),
    reread: vi.fn(async () => card({ rereading: true })),
    reel: vi.fn(async () => stack({ reel_video_id: "v1" })),
    reelStatus: vi.fn(async () => video()),
    pricesKey: {
      get: vi.fn(async () => ({ key_present: false })),
      set: vi.fn(async (k: string) => ({ key_present: k !== "" })),
      test: vi.fn(async () => ({ ok: true, detail: "The key works." })),
    },
    ...over,
  };
}

async function openStack(d: CardsDeps) {
  render(<CardsScreen deps={d} />);
  fireEvent.click(await screen.findByRole("button", { name: /Holiday stack/ }));
  await screen.findByText("Most valuable first");
}

beforeEach(() => {
  // A scanning stack opens its live stream; a test that wants frames sets its own.
  vi.spyOn(api, "cardStackLive").mockImplementation(async function* () {});
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function step(over: Partial<TraceStep> = {}): TraceStep {
  return {
    kind: "read",
    title: "Reading still 1 of 1",
    cards: [],
    detail: null,
    reasoning: "a Gyarados, heavily played",
    state: "done",
    started_at: "2026-12-28T04:21:23Z",
    ms: 2300,
    ...over,
  };
}

describe("scan steps", () => {
  it("says the step it is on, or how it ended", () => {
    expect(nowLine([])).toBe("Starting the scan…");
    expect(nowLine([step(), step({ title: "Reading still 2 of 2", state: "active" })])).toBe(
      "Reading still 2 of 2…",
    );
    expect(nowLine([step({ title: "Done: 1 card" })])).toBe("Done: 1 card");
    expect([fmtMs(450), fmtMs(2300), fmtMs(70_000)]).toEqual(["450 ms", "2s", "1m 10s"]);
  });
});

describe("a card being read again", () => {
  it("counts as reading for two minutes, then as cut short", () => {
    const at = Date.parse("2026-12-28T05:00:00Z");
    const c = card({ rereading: true, reread_at: "2026-12-28T05:00:00Z" });
    expect(readingNow(c, at + 60_000)).toBe(true);
    expect(readingNow(c, at + 3 * 60_000)).toBe(false);
    expect(readingNow(card({ rereading: false }), at)).toBe(false);
    expect(readingNow(card({ rereading: true, reread_at: null }), at)).toBe(true);
  });
});

describe("combining words", () => {
  it("says what moves, what goes and which page is behind", () => {
    const from = stack({ title: "Binder", card_count: 1 });
    expect(combineWords(from, stack())).toBe(
      "Its 1 card moves here with your answers on them, and “Binder” is deleted.",
    );
    expect(combineWords({ ...from, card_count: 0 }, stack())).toBe(
      "It has no cards, so “Binder” is just deleted.",
    );
    expect(combineWords({ ...from, card_count: 4 }, stack({ share_url: "/s/a/" }))).toBe(
      "Its 4 cards move here with your answers on them, and “Binder” is deleted. This stack's page shows the old cards until you update it.",
    );
  });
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
    expect(await screen.findByText(/A short clip takes a minute/)).toBeInTheDocument();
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

  it("marks a card graded: company, then the grade on its label, or back to raw", async () => {
    const graded = [
      { company: "PSA" as const, grade: "10", price: 300, sales: 9, confidence: "high" },
      { company: "PSA" as const, grade: "9", price: 70, sales: 4, confidence: null },
    ];
    const raw = card({
      match: {
        ...match("base1-6", "6", 53.03),
        name: "Gyarados",
        graded,
        graded_at: "2026-12-28T00:00:00Z",
      },
    });
    const d = deps({ get: vi.fn(async () => stack({ cards: [raw, ASKED] })) });
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    const sheet = await screen.findByRole("dialog");
    // A raw card shows what it would sell for slabbed.
    expect(
      within(sheet).getByText(/Graded copies sell for PSA 9 \$70.00 · PSA 10 \$300.00/),
    ).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: "PSA" }));
    expect(d.answer).not.toHaveBeenCalled();
    fireEvent.change(within(sheet).getByRole("combobox", { name: "Grade" }), {
      target: { value: "10" },
    });
    await waitFor(() =>
      expect(d.answer).toHaveBeenCalledWith("s1", "c1", { grade_company: "PSA", grade: "10" }),
    );
  });

  it("prices a slab at its grade and says so when no such slab has sold", async () => {
    const slab = card({
      grade_company: "PSA",
      grade: "9",
      value: null,
      match: {
        ...match("base1-6", "6", 53.03),
        name: "Gyarados",
        graded: [{ company: "PSA", grade: "10", price: 300, sales: 9, confidence: null }],
        graded_at: "2026-12-28T00:00:00Z",
      },
    });
    const d = deps({ get: vi.fn(async () => stack({ cards: [slab, ASKED] })) });
    await openStack(d);
    expect(screen.getByText("PSA 9")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText(/No PSA 9 sales on record/)).toBeInTheDocument();
    // The condition buttons step aside for a slab.
    expect(within(sheet).queryByRole("group", { name: "Condition" })).toBeNull();
    fireEvent.click(within(sheet).getByRole("button", { name: "CGC" }));
    await waitFor(() =>
      expect(d.answer).toHaveBeenCalledWith("s1", "c1", { grade_company: "CGC", grade: "9" }),
    );
    fireEvent.click(within(sheet).getByRole("button", { name: "Raw" }));
    await waitFor(() => expect(d.answer).toHaveBeenCalledWith("s1", "c1", { raw: true }));
  });

  it("says which finish a copy is when the printing comes in more than one", async () => {
    const shiny = card({
      finish: "unknown",
      match: {
        ...match("base1-6", "6", 53.03),
        name: "Gyarados",
        price: {
          source: "tcgplayer",
          variant: "holofoil",
          currency: "USD",
          market: 53.03,
          low: null,
          updated: null,
          finishes: ["holo", "reverse_holo"],
        },
      },
    });
    const d = deps({ get: vi.fn(async () => stack({ cards: [shiny, ASKED] })) });
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText(/Priced as the holo until you say/)).toBeInTheDocument();
    expect(within(sheet).queryByRole("button", { name: "Plain" })).toBeNull();
    fireEvent.click(within(sheet).getByRole("button", { name: "Reverse holo" }));
    await waitFor(() =>
      expect(d.answer).toHaveBeenCalledWith("s1", "c1", { finish: "reverse_holo" }),
    );
  });

  it("asks for the price key when a slab has never been priced", async () => {
    const slab = card({ grade_company: "PSA", grade: "10", value: null });
    const d = deps({ get: vi.fn(async () => stack({ cards: [slab, ASKED] })) });
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText(/need your PokemonPriceTracker key/)).toBeInTheDocument();
  });

  it("saves and tests the graded price key without ever showing it", async () => {
    const d = deps();
    render(<CardsScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Graded prices" }));
    const sheet = await screen.findByRole("dialog");
    expect(await within(sheet).findByText("No key yet.")).toBeInTheDocument();
    fireEvent.change(within(sheet).getByLabelText("API key"), { target: { value: " k1 " } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save & test" }));
    expect(await within(sheet).findByText("The key works.")).toBeInTheDocument();
    expect(d.pricesKey.set).toHaveBeenCalledWith("k1");
    expect(within(sheet).getByText("A key is saved.")).toBeInTheDocument();
    expect(within(sheet).getByLabelText("API key")).toHaveValue("");
    fireEvent.click(within(sheet).getByRole("button", { name: "Clear" }));
    expect(await within(sheet).findByText("No key yet.")).toBeInTheDocument();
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

  it("swipes between cards and zooms into the picture", async () => {
    const third = card({
      id: "c3",
      name: "Pikachu",
      value: 1,
      match: { ...match("base1-58", "58", 1), name: "Pikachu", set_total: 102 },
    });
    const d = deps({ get: vi.fn(async () => stack({ cards: [card(), ASKED, third] })) });
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    let sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText("1 of 3")).toBeInTheDocument();
    expect(within(sheet).getByRole("button", { name: "Previous card" })).toBeDisabled();

    // A swipe left is the next card; a mostly-downward drag is the sheet's scroll.
    const body = sheet.querySelector(".cv-sheet") as HTMLElement;
    const swipe = (x0: number, x1: number, dy = 0) => {
      fireEvent.touchStart(body, { touches: [{ clientX: x0, clientY: 100 }] });
      fireEvent.touchEnd(body, { changedTouches: [{ clientX: x1, clientY: 100 + dy }] });
    };
    swipe(300, 280, 0);
    swipe(300, 200, 200);
    expect(within(sheet).getByText("1 of 3")).toBeInTheDocument();
    swipe(300, 100);
    sheet = await screen.findByRole("dialog", { name: /Mewtwo ex/ });
    expect(within(sheet).getByText("2 of 3")).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: "Next card" }));
    sheet = await screen.findByRole("dialog", { name: /Pikachu/ });
    swipe(100, 300);
    sheet = await screen.findByRole("dialog", { name: /Mewtwo ex/ });

    fireEvent.click(within(sheet).getByRole("button", { name: /Zoom in on Mewtwo ex/ }));
    const close = await screen.findByRole("button", { name: "Close image" });
    // Swiping the full-screen picture pans it; it does not page the sheet beneath.
    swipe(300, 100);
    expect(within(sheet).getByText("2 of 3")).toBeInTheDocument();
    fireEvent.click(close);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Close image" })).toBeNull());

    // Escape closes the picture alone, not the card's sheet beneath it.
    fireEvent.click(within(sheet).getByRole("button", { name: /Zoom in on Mewtwo ex/ }));
    await screen.findByRole("button", { name: "Close image" });
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Close image" })).toBeNull());
    expect(screen.getByRole("dialog", { name: /Mewtwo ex/ })).toBeInTheDocument();
  });

  it("makes a reel, follows its render, then plays it", async () => {
    let polls = 0;
    const d = deps({
      reelStatus: vi.fn(async () =>
        ++polls < 2 ? video({ status: "rendering", progress: 0.4 }) : video(),
      ),
    });
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Make reel/ }));
    await waitFor(() => expect(d.reel).toHaveBeenCalledWith("s1"));
    expect(await screen.findByText("Rendering the reel… 40%")).toBeInTheDocument();
    const player = await screen.findByLabelText("The stack's reel", {}, { timeout: 5000 });
    expect(player).toHaveAttribute("src", "/api/videos/v1/video");
    expect(screen.getByRole("button", { name: /Make it again/ })).toBeInTheDocument();
  });

  it("says when the share page lacks the finished reel", async () => {
    const shared = stack({ reel_video_id: "v1", share_url: "/s/abc/", shared_reel_video_id: null });
    const d = deps({ get: vi.fn(async () => shared) });
    await openStack(d);
    expect(
      await screen.findByText(
        "The share page doesn't have this reel yet. Update page below adds it.",
      ),
    ).toBeInTheDocument();
  });

  it("offers a new reel when the old one was deleted", async () => {
    const d = deps({
      get: vi.fn(async () => stack({ reel_video_id: "v1" })),
      reelStatus: vi.fn(async () => {
        throw new ApiError(404, "no such video");
      }),
    });
    await openStack(d);
    expect(await screen.findByRole("button", { name: /Make reel/ })).toBeInTheDocument();
  });

  it("says a reel that failed and offers it again", async () => {
    const d = deps({
      get: vi.fn(async () => stack({ reel_video_id: "v1" })),
      reelStatus: vi.fn(async () => video({ status: "failed", error: "the renderer is down" })),
    });
    await openStack(d);
    expect(
      await screen.findByText("The reel didn't finish: the renderer is down"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await waitFor(() => expect(d.reel).toHaveBeenCalledWith("s1"));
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
    await screen.findByText(/A short clip takes a minute/);
    await act(async () => {
      vi.advanceTimersByTime(3100);
    });
    expect(await screen.findByText("Most valuable first")).toBeInTheDocument();
  });

  it("shows the step a scan is on, the cards found so far and the model's thinking", async () => {
    const live = stack({
      status: "scanning",
      cards: [],
      trace: [
        step({ title: "Reading still 1 of 3", cards: ["Gyarados 6/102"], detail: "Found 1 card" }),
        step({
          kind: "read",
          title: "Reading still 2 of 3",
          cards: [],
          state: "active",
          ms: null,
          // What the poll stored lags the stream, and is never the running step's live view.
          reasoning: "A full art",
        }),
      ],
    });
    vi.spyOn(api, "cardStackLive").mockImplementation(async function* () {
      yield { type: "delta", step: 1, run: 1, offset: 0, text: "A full art Mewtwo ex, " };
      yield { type: "delta", step: 1, run: 1, offset: 22, text: "the number catches the light" };
    });
    const d = deps({ list: vi.fn(async () => [live]), get: vi.fn(async () => live) });
    render(<CardsScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: /Holiday stack/ }));
    expect(await screen.findByText("Reading still 2 of 3…")).toBeInTheDocument();
    expect(screen.getByText("Gyarados 6/102")).toBeInTheDocument();
    // The step being thought about is open; the thinking reads as it is written.
    const thinking = screen.getByText(/the number catches the light/);
    expect(thinking.closest("details")).toHaveAttribute("open");
    expect(screen.getByText("Thinking…")).toBeInTheDocument();
  });

  it("keeps the working after the scan, and each card's own steps in its sheet", async () => {
    const trace = [
      step({ title: "Reading still 1 of 1", cards: ["Gyarados 6/102", "Mewtwo ex 054/128"] }),
      step({
        kind: "match",
        title: "Looking up Gyarados 6/102",
        cards: ["Gyarados 6/102"],
        detail: "It's Gyarados, Base Set 6.",
        reasoning: "",
      }),
      step({
        kind: "zoom",
        title: "Zooming in on Mewtwo ex's number",
        cards: ["Mewtwo ex 054/128"],
        state: "failed",
        detail: "The model didn't answer: gone",
      }),
    ];
    const d = deps({ get: vi.fn(async () => stack({ trace })) });
    await openStack(d);
    const wrap = screen.getByText("How the box read them · 3 steps").closest("details");
    expect(wrap).not.toHaveAttribute("open");
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText("How it read this card")).toBeInTheDocument();
    expect(within(sheet).getByText("Looking up Gyarados 6/102")).toBeInTheDocument();
    expect(within(sheet).queryByText(/Zooming in on Mewtwo/)).toBeNull();
    // Finished thinking stays, shut until asked for.
    const think = within(sheet).getByText(/a Gyarados/);
    expect(think.closest("details")).not.toHaveAttribute("open");
  });

  it("opens the working of a scan that stopped", async () => {
    const failed = stack({
      status: "failed",
      error: "no model",
      cards: [],
      trace: [step({ kind: "stopped", title: "The scan stopped", state: "failed", ms: 0 })],
    });
    const d = deps({ list: vi.fn(async () => [failed]), get: vi.fn(async () => failed) });
    render(<CardsScreen deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: /Holiday stack/ }));
    const wrap = (await screen.findByText(/How the box read them/)).closest("details");
    expect(wrap).toHaveAttribute("open");
  });

  it("deletes a card you no longer have, behind a confirm", async () => {
    const d = deps();
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: /Delete card/ }));
    const confirm = await screen.findByRole("dialog", { name: /Delete Gyarados/ });
    expect(confirm).toHaveTextContent(/won't come back if you scan the stack again/);
    fireEvent.click(within(confirm).getByRole("button", { name: "Delete card" }));
    await waitFor(() => expect(d.deleteCard).toHaveBeenCalledWith("s1", "c1"));
  });

  it("reads one card again, from its own picture or a new one", async () => {
    const d = deps();
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText("The picture it was read from")).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: /Read it again/ }));
    await waitFor(() => expect(d.reread).toHaveBeenCalledWith("s1", "c1", undefined));
    expect(await within(sheet).findByText(/Reading this card again/)).toBeInTheDocument();
  });

  it("sends a new picture of a card before reading it again", async () => {
    const d = deps({ reread: vi.fn(async () => card()) });
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    const sheet = await screen.findByRole("dialog");
    const photo = new File(["p"], "card.jpg", { type: "image/jpeg" });
    fireEvent.change(within(sheet).getByLabelText("A new picture of this card"), {
      target: { files: [photo] },
    });
    await waitFor(() =>
      expect(d.reread).toHaveBeenCalledWith("s1", "c1", {
        sha256: "f".repeat(64),
        media_type: "image/jpeg",
      }),
    );
  });

  it("says why a card couldn't be read again", async () => {
    const d = deps({
      get: vi.fn(async () => stack({ cards: [card({ reread_error: "no card was found" })] })),
    });
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Gyarados/ }));
    expect(await screen.findByText("Couldn't read it again: no card was found.")).toBeVisible();
  });

  it("adds cards to a stack from new photos", async () => {
    const d = deps();
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Add cards/ }));
    const sheet = await screen.findByRole("dialog", { name: "Add cards" });
    const files = [new File(["a"], "a.jpg", { type: "image/jpeg" })];
    fireEvent.change(within(sheet).getByLabelText("Pick a video or photos"), {
      target: { files },
    });
    await waitFor(() =>
      expect(d.add).toHaveBeenCalledWith("s1", [
        { sha256: "f".repeat(64), media_type: "image/jpeg" },
      ]),
    );
  });

  it("combines another stack into this one after saying what happens", async () => {
    const other = stack({ id: "s2", title: "Binder", share_url: "/s/x/", card_count: 3 });
    const d = deps({ list: vi.fn(async () => [stack(), other]) });
    await openStack(d);
    fireEvent.click(screen.getByRole("button", { name: /Combine with another stack/ }));
    const sheet = await screen.findByRole("dialog", { name: "Combine with another stack" });
    fireEvent.click(await within(sheet).findByRole("button", { name: /Binder/ }));
    const confirm = await screen.findByRole("dialog", { name: /Combine “Binder”/ });
    expect(confirm).toHaveTextContent("Its share page is turned off.");
    fireEvent.click(within(confirm).getByRole("button", { name: "Combine" }));
    await waitFor(() => expect(d.combine).toHaveBeenCalledWith("s1", "s2"));
    expect(await screen.findByText("Combined")).toBeInTheDocument();
  });

  it("says when the share page is behind the stack", async () => {
    const d = deps({ get: vi.fn(async () => stack({ share_url: "/s/abc/", share_stale: true })) });
    await openStack(d);
    expect(screen.getByText(/changed this stack since the page was made/)).toBeInTheDocument();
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
