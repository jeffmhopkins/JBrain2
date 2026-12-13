import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  type RpgGame,
  type TravellerGearEntry,
  type TravellerShopGear,
  type TravellerView,
  api,
} from "../../api/client";
import { GameShopSheet, GearEditor, GearLog, TravellerShop, gearLine, gearStats } from "./Gear";
import { travellerChangeText } from "./TravellerPlay";

// Invented data only: the rules pack's real gear list never enters the repo.
const SHELF: TravellerShopGear[] = [
  {
    id: "weapons:dart_pistol",
    name: "Dart Pistol",
    section: "weapons",
    category: "slug",
    cost: 300,
    tl: 7,
    summary: "A quiet sidearm.",
    stats: { damage: "2D", range: 8, kg: 1 },
    pages: "40",
  },
  {
    id: "equipment:vacc_suit",
    name: "Vacc Suit",
    section: "equipment",
    category: "survival",
    cost: 1000,
    tl: 8,
    summary: "",
    stats: { kg: 8, traits: ["sealed"] },
    pages: "",
  },
];

function view(over: Partial<TravellerView> = {}, credits = 1000): TravellerView {
  return {
    id: 7,
    name: "Ash",
    pack: "invented_rules",
    step: "done",
    lifepath: {
      name: "Ash",
      step: "done",
      upp: "777777",
      rolled: null,
      chars: { full: {} },
      skills: { base: {}, specialities: {} },
      age: 30,
      terms: 3,
      careers: [],
      current: null,
      education: {},
      associates: [],
      items: ["Dart Pistol"],
      credits,
      debt: 0,
      pension: 0,
      ship_shares: 0,
      cash_rolls: 0,
      dms: {},
      injuries: [],
      forced_next: null,
      term: {},
      muster: {},
      log: [],
    },
    options: {},
    pending: [],
    check: null,
    help: [],
    glossary: [],
    characteristics: {},
    skills: {},
    roll: null,
    held: null,
    rolls: [],
    inventory: {
      held: [{ name: "Dart Pistol", qty: 1, gear: null, note: "From their career" }],
      log: [
        {
          change: "start",
          item: "Dart Pistol",
          qty: 1,
          where: "creation",
          why: "From their career",
          at: null,
        },
      ],
    },
    ...over,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("the gear log", () => {
  it("words each change, newest first, with when, where and why", () => {
    const bought: TravellerGearEntry = {
      change: "buy",
      item: "Dart Pistol",
      qty: 2,
      where: "shop",
      why: "Bought for Cr600",
      at: "2026-12-12T09:00:00+00:00",
      cost: 600,
      credits: 400,
    };
    expect(gearLine(bought)).toBe("Bought 2 × Dart Pistol for Cr600");
    const { cost: _c, credits: _r, ...plain } = bought;
    expect(gearLine({ ...plain, change: "note", qty: 1 })).toBe("Note on Dart Pistol");
    render(
      <GearLog
        log={[
          { change: "start", item: "Rope", qty: 1, where: "creation", why: "", at: null },
          bought,
          { ...plain, change: "gain", place: "Highport" },
        ]}
      />,
    );
    const rows = screen.getAllByText(/Rope|Dart Pistol/);
    expect(rows[0]?.textContent).toContain("Gained 2 × Dart Pistol");
    expect(rows[2]?.textContent).toContain("Started with Rope");
    expect(screen.getByText(/Highport · Bought for Cr600/)).toBeInTheDocument();
    expect(screen.getByText(/Before play · creation/)).toBeInTheDocument();
    expect(screen.getByText("Cr400")).toBeInTheDocument();
  });

  it("is empty until something happens", () => {
    render(<GearLog log={[]} />);
    expect(screen.getByText("Nothing recorded yet.")).toBeInTheDocument();
  });
});

describe("GearEditor", () => {
  it("adds an item with where it came from, comments on one and removes one", async () => {
    const saved = vi.fn();
    const gear = vi.spyOn(api, "travellerGear").mockResolvedValue(view());
    const shop = vi.fn();
    render(<GearEditor view={view()} onSaved={saved} onShop={shop} />);
    expect(screen.getByText("From their career")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add an item" }));
    const add = screen.getByRole("button", { name: "Add" });
    expect(add).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Item"), { target: { value: "Gold Ring" } });
    fireEvent.change(screen.getByLabelText("Where it came from"), {
      target: { value: "A gift from the captain" },
    });
    fireEvent.click(add);
    await waitFor(() => expect(saved).toHaveBeenCalled());
    expect(gear).toHaveBeenLastCalledWith(7, {
      change: "gain",
      item: "Gold Ring",
      qty: 1,
      why: "A gift from the captain",
    });

    fireEvent.click(screen.getByRole("button", { name: "Comment" }));
    fireEvent.change(screen.getByLabelText("Comment"), { target: { value: "Engraved" } });
    fireEvent.click(screen.getByRole("button", { name: "Save comment" }));
    await waitFor(() =>
      expect(gear).toHaveBeenLastCalledWith(7, {
        change: "note",
        item: "Dart Pistol",
        why: "Engraved",
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    fireEvent.change(screen.getByLabelText("Why it's gone"), { target: { value: "Pawned" } });
    const removes = screen.getAllByRole("button", { name: "Remove" });
    fireEvent.click(removes[removes.length - 1] as HTMLElement);
    await waitFor(() =>
      expect(gear).toHaveBeenLastCalledWith(7, {
        change: "lose",
        item: "Dart Pistol",
        qty: 1,
        why: "Pawned",
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Outfitting shop" }));
    expect(shop).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Gear log (1)" }));
    expect(screen.getByText("Started with Dart Pistol")).toBeInTheDocument();
  });

  it("shows a refusal and keeps the form", async () => {
    vi.spyOn(api, "travellerGear").mockRejectedValue(new Error("Ash carries no Rope."));
    render(<GearEditor view={view()} onSaved={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Comment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save comment" }));
    expect(await screen.findByText(/carries no Rope/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Comment")).toBeNull();
  });
});

describe("TravellerShop", () => {
  it("lists the shelves by section and category, filters, buys at a tech level and sells", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(view({}, 900));
    const shelf = vi.spyOn(api, "travellerShelf").mockResolvedValue(SHELF);
    const gear = vi.spyOn(api, "travellerGear").mockResolvedValue(view({}, 700));
    render(<TravellerShop id={7} onClose={() => {}} />);
    expect(await screen.findByText("Weapons · Slug")).toBeInTheDocument();
    expect(screen.getByText("Equipment · Survival")).toBeInTheDocument();
    expect(
      screen.getByText(/dmg 2D · range 8 · 1 kg · A quiet sidearm. · p40/),
    ).toBeInTheDocument();
    // Too dear: the vacc suit costs more than Ash has.
    expect(screen.getByRole("button", { name: "Buy Vacc Suit" })).toBeDisabled();
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "8" } });
    await waitFor(() => expect(shelf).toHaveBeenLastCalledWith("invented_rules", 8));
    fireEvent.click(screen.getByRole("button", { name: "Buy Dart Pistol" }));
    await waitFor(() =>
      expect(gear).toHaveBeenLastCalledWith(7, {
        change: "buy",
        item: "weapons:dart_pistol",
        tl: 8,
      }),
    );
    expect(await screen.findByText("Bought Dart Pistol.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sell one" }));
    await waitFor(() =>
      expect(gear).toHaveBeenLastCalledWith(7, { change: "sell", item: "Dart Pistol" }),
    );
    fireEvent.click(screen.getByRole("tab", { name: "Armor" }));
    expect(screen.getByText("Nothing matches.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "All" }));
    fireEvent.change(screen.getByLabelText("Search the shop"), { target: { value: "vacc" } });
    expect(screen.queryByText("Weapons · Slug")).toBeNull();
  });

  it("refuses an unfinished Traveller and says why a load failed", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(view({ step: "term" }));
    vi.spyOn(api, "travellerShelf").mockResolvedValue([]);
    render(<TravellerShop id={7} onClose={() => {}} />);
    expect(await screen.findByText(/Finish making this Traveller/)).toBeInTheDocument();
  });

  it("shows a load error", async () => {
    vi.spyOn(api, "traveller").mockRejectedValue(new Error("no such character"));
    render(<TravellerShop id={7} onClose={() => {}} />);
    expect(await screen.findByText("no such character")).toBeInTheDocument();
  });
});

function game(shop: RpgGame["state"]["shop"]): RpgGame {
  const seat = (s: string, name: string, credits: number) => ({
    seat: s,
    kind: "owner",
    sheet: {
      name,
      pack: "invented_rules",
      lifepath: { step: "done", credits, items: ["Dart Pistol", "Dart Pistol"] },
    },
  });
  return {
    id: 3,
    campaign_id: 1,
    kind: "starter",
    title: "Open",
    status: "waiting",
    sessions: 1,
    updated_at: "",
    ruleset: "traveller",
    transcript: [],
    state: {
      seats: [
        { seat: "gm", kind: "persona" },
        seat("s1", "Ines", 500),
        seat("s2", "Tolle", 50),
        { ...seat("s3", "Gone", 9000), sheet: { ...seat("s3", "Gone", 9000).sheet, dead: true } },
      ],
      shop,
    },
  } as unknown as RpgGame;
}

describe("GameShopSheet", () => {
  it("buys for the chosen crew member on the referee's trip", async () => {
    vi.spyOn(api, "travellerShelf").mockResolvedValue(SHELF);
    const buy = vi.spyOn(api, "rpgShop").mockResolvedValue({} as TravellerGearEntry);
    const bought = vi.fn();
    render(
      <GameShopSheet
        game={game({ tl: 8, place: "Highport", opened: "" })}
        personas={[]}
        onClose={() => {}}
        onBought={bought}
      />,
    );
    expect(screen.getByText(/Up to TL8/)).toBeInTheDocument();
    expect(await screen.findByText("Cr500 to spend")).toBeInTheDocument();
    expect(screen.getByText("Dart Pistol × 2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Buy Dart Pistol" }));
    await waitFor(() => expect(bought).toHaveBeenCalled());
    expect(buy).toHaveBeenCalledWith(3, "s1", "buy", "weapons:dart_pistol");
    expect(screen.queryByRole("option", { name: "Gone" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Shopping for"), { target: { value: "s2" } });
    expect(screen.getByText("Cr50 to spend")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Buy Dart Pistol" })).toBeDisabled();
    const sells = within(screen.getByRole("dialog")).getByRole("button", { name: "Sell one" });
    fireEvent.click(sells);
    await waitFor(() => expect(buy).toHaveBeenLastCalledWith(3, "s2", "sell", "Dart Pistol"));
  });

  it("says when the shop has closed and shows a refusal", async () => {
    render(
      <GameShopSheet game={game(null)} personas={[]} onClose={() => {}} onBought={() => {}} />,
    );
    expect(screen.getByText("The shop has closed.")).toBeInTheDocument();
  });

  it("shows a refused buy", async () => {
    vi.spyOn(api, "travellerShelf").mockResolvedValue(SHELF);
    vi.spyOn(api, "rpgShop").mockRejectedValue(new Error("No shop is open in this game."));
    render(
      <GameShopSheet
        game={game({ tl: 8, place: "Highport", opened: "" })}
        personas={[]}
        onClose={() => {}}
        onBought={() => {}}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Buy Dart Pistol" }));
    expect(await screen.findByText(/No shop is open/)).toBeInTheDocument();
  });
});

describe("gear in the story", () => {
  it("puts a purchase, a find, a note and a trip in words", () => {
    const g = (kind: string, detail: Record<string, unknown>) =>
      travellerChangeText({ t: "change", kind, detail, at: "" } as never, "Quorra");
    expect(g("gear", { change: "buy", item: "Dart Pistol", qty: 1, cost: 300, credits: 700 })).toBe(
      "Quorra buys Dart Pistol for Cr300; now Cr700",
    );
    expect(g("gear", { change: "gain", item: "Rope", qty: 2, why: "found" })).toBe(
      "Quorra gains 2 × Rope (found)",
    );
    expect(g("gear", { change: "note", item: "Rope", why: "frayed" })).toBe(
      "Quorra's Rope: frayed",
    );
    expect(g("shop", { open: true, tl: 8, place: "Highport" })).toBe(
      "A shop opens at Highport, up to TL8",
    );
    expect(g("shop", { open: false })).toBe("The shop closes");
  });

  it("words a shelf's numbers", () => {
    expect(gearStats(SHELF[1] as TravellerShopGear)).toBe("8 kg · sealed");
    expect(
      gearStats({ ...(SHELF[0] as TravellerShopGear), stats: { protection: 5, traits: "x" } }),
    ).toBe("prot 5 · x");
    const coat = {
      protection: 0,
      protection_vs_lasers: 9,
      stacks_with_other_armour: true,
      skill_required: "Vacc Suit 1",
    };
    expect(gearStats({ ...(SHELF[0] as TravellerShopGear), stats: coat })).toBe(
      "prot 0 · 9 vs lasers · worn over other armor · needs Vacc Suit 1",
    );
  });
});
