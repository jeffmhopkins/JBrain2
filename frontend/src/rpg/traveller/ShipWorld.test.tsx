import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { TravellerShip, TravellerTerm } from "../../api/client";
import {
  ShipSheet,
  WorldCard,
  WorldsSheet,
  holdLines,
  offerLine,
  shipTiles,
  travellerShip,
  uwpDigits,
} from "./ShipWorld";
import { termsOf, travellerChangeText } from "./TravellerPlay";

// Invented: no ship class, world or rulebook words from any book.
const SHIP: TravellerShip = {
  name: "The Kettle",
  class_name: "Kettle-class hauler",
  tons: 200,
  jump: 1,
  thrust: 1,
  hull: 80,
  hull_now: 75,
  fuel: 41,
  fuel_now: 21,
  cargo: 64,
  payment: 48000,
  account: -500,
  where: "Docked at Orlan",
};

const TERMS: TravellerTerm[] = [
  {
    id: "dton",
    term: "Displacement ton",
    aka: ["dTon"],
    kind: "ship",
    summary: "Volume.",
    pages: "1",
  },
  { id: "starport", term: "Starport", kind: "world", summary: "Where ships dock.", pages: "2" },
];

describe("the ship", () => {
  it("reads a Traveller ship from state, not a dice-pool one", () => {
    expect(travellerShip(SHIP)?.name).toBe("The Kettle");
    expect(travellerShip({ name: "X", systems: {} })).toBeNull();
    expect(travellerShip(null)).toBeNull();
  });

  it("shows a tile only for what the ship has", () => {
    expect(shipTiles(SHIP).map((t) => `${t.label} ${t.value}`)).toEqual([
      "dTons 200",
      "Jump J-1",
      "Thrust 1G",
      "Hull 75/80",
      "Fuel t 21/41",
      "Cargo t 64",
    ]);
    expect(shipTiles({ name: "Bare" })).toEqual([]);
  });

  it("marks unrefined fuel and skipped maintenance", () => {
    const behind = { ...SHIP, fuel_unrefined: 12, maintenance_skipped: 2 };
    expect(shipTiles(behind).find((t) => t.key === "fuel")?.label).toBe("Fuel t (12 unrefined)");
    render(<ShipSheet ship={behind} crew={[]} terms={termsOf([])} onClose={vi.fn()} />);
    expect(screen.getByText("2 mo behind")).toBeInTheDocument();
  });

  it("shows its tiles, crew and money, each term with its ⓘ", () => {
    render(
      <ShipSheet
        ship={SHIP}
        crew={[{ key: "s1", name: "Quorra", line: "You" }]}
        terms={termsOf(TERMS)}
        onClose={vi.fn()}
      />,
    );
    expect(screen.getByText("Kettle-class hauler")).toBeInTheDocument();
    expect(screen.getByText("Docked at Orlan")).toBeInTheDocument();
    expect(screen.getByText("21/41")).toBeInTheDocument();
    expect(screen.getByText("Quorra")).toBeInTheDocument();
    expect(screen.getByText("Cr48,000")).toBeInTheDocument();
    expect(screen.getByText("−Cr500")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "About Displacement ton" })).toBeInTheDocument();
  });

  it("says plainly when the setting gives the ship no numbers", () => {
    render(<ShipSheet ship={{ name: "Bare" }} crew={[]} terms={termsOf([])} onClose={vi.fn()} />);
    expect(screen.getByText(/no numbers yet/)).toBeInTheDocument();
    expect(screen.getByText("Cr0")).toBeInTheDocument();
  });
});

describe("the ship's business", () => {
  const BUSY: TravellerShip = {
    ...SHIP,
    hold: [
      { id: "c1", kind: "goods", name: "Grain", tons: 10, cost: 5000, from: "Orlan" },
      { id: "c2", kind: "major", name: "Major freight lot", tons: 30, to: "Vey", pay: 24000 },
    ],
    passengers: [{ id: "c3", kind: "high", count: 2, to: "Vey", fare: 7300 }],
    crew_hired: [{ name: "Ola", role: "Steward", salary: 1800 }],
    last_month: { payment: 48000, "life support": 3000, total: 51000 },
  };

  it("lists the hold, the passengers, the hired crew, the bill and what is on offer", () => {
    render(
      <ShipSheet
        ship={BUSY}
        crew={[{ key: "s1", name: "Quorra", line: "You" }]}
        terms={termsOf([])}
        market={{
          world: "Orlan",
          offers: [
            { id: "o1", kind: "low", count: 3, to: "Vey", fare: 450, at: "Orlan" },
            { id: "o2", kind: "low", count: 9, to: "Orlan", fare: 450, at: "Vey" },
            { id: "o3", kind: "low", count: 7, to: "Vey", fare: 450, at: "Orlan", found: 0 },
          ],
        }}
        now={8 * 86_400}
        onClose={vi.fn()}
      />,
    );
    expect(screen.getByText("Hold · 40 of 64 t")).toBeInTheDocument();
    expect(screen.getByText("Grain · 10 t")).toBeInTheDocument();
    expect(screen.getByText("To Vey, pays Cr24,000 on delivery")).toBeInTheDocument();
    expect(screen.getByText("2 high")).toBeInTheDocument();
    expect(screen.getByText("Steward, hired at Cr1,800 / mo")).toBeInTheDocument();
    expect(
      screen.getByText("Last month: Payment Cr48,000, Life support Cr3,000"),
    ).toBeInTheDocument();
    expect(screen.getByText("Cr51,000")).toBeInTheDocument();
    expect(screen.getByText("On offer at Orlan")).toBeInTheDocument();
    expect(screen.getByText("3 low passengers to Vey, Cr450 each")).toBeInTheDocument();
    expect(screen.queryByText(/9 low passengers/)).toBeNull();
    expect(screen.queryByText(/7 low passengers/)).toBeNull();
  });

  it("puts each lot and offer in a line", () => {
    expect(holdLines(BUSY)[0]?.line).toBe("Bought at Orlan for Cr5,000");
    expect(
      offerLine({ id: "o2", kind: "goods", name: "Ore", tons: 20, price: 900, illegal: true }),
    ).toBe("Ore: 20 t at Cr900/t (illegal)");
    expect(offerLine({ id: "o3", kind: "minor", tons: 10, to: "Vey", pay: 8000 })).toBe(
      "Minor freight 10 t to Vey, pays Cr8,000",
    );
    expect(offerLine({ id: "o4", kind: "mail", tons: 4, to: "Vey", pay: 17000 })).toBe(
      "Mail 4 t to Vey, pays Cr17,000",
    );
    expect(offerLine({ id: "o5", kind: "high", count: 1, to: "Vey", fare: 7300 })).toBe(
      "1 high passenger to Vey, Cr7,300 each",
    );
  });

  it("puts cargo, trade and upkeep in words", () => {
    const g = (kind: string, detail: Record<string, unknown>) =>
      travellerChangeText({ t: "change", kind, detail, at: "" } as never, "Ines");
    expect(g("cargo", { found: 3, to: "Vey", why: "work" })).toBe(
      "Ines looks for passengers and freight to Vey: 3 offer(s) (work)",
    );
    expect(g("cargo", { took: ["a", "b"] })).toBe("Taken aboard: 2 offer(s)");
    expect(g("cargo", { delivered: ["2 high"], paid: 18000 })).toBe(
      "Delivered: 2 high; Cr18,000 to the ship",
    );
    expect(g("trade", { found: 2, at: "Orlan" })).toBe("Ines finds a supplier at Orlan: 2 good(s)");
    expect(g("trade", { bought: "Grain", tons: 5, account: -2500 })).toBe(
      "The ship buys 5 t of Grain for Cr2,500",
    );
    expect(g("trade", { sold: "Grain", tons: 5, account: 4000 })).toBe(
      "The ship sells 5 t of Grain for Cr4,000",
    );
    expect(g("trade", { quoted: "Grain", price: 800 })).toBe("A buyer offers Cr800/t for Grain");
    expect(g("upkeep", { hired: "Ola", role: "Steward" })).toBe("Ola joins the crew as Steward");
    expect(g("upkeep", { dismissed: "Ola" })).toBe("Ola leaves the crew");
    expect(g("upkeep", { account: -51000, why: "month" })).toBe(
      "The ship pays its month: Cr51,000 (month)",
    );
  });
});

describe("a world", () => {
  it("shows its trade codes and a zone other than green", () => {
    render(
      <WorldCard
        world={{
          name: "Vey",
          uwp: "X000000-0",
          note: "",
          at: "",
          codes: ["As", "Va"],
          zone: "amber",
        }}
        codes={{}}
        terms={termsOf([])}
      />,
    );
    expect(screen.getByText("As")).toBeInTheDocument();
    expect(screen.getByText("Amber zone")).toBeInTheDocument();
  });

  it("splits a UWP into its eight fields", () => {
    expect(
      uwpDigits("B564745-8")
        .map((d) => d.code)
        .join(""),
    ).toBe("B5647458");
    expect(uwpDigits("A000000-12")[7]).toEqual({ id: "tech", code: "12" });
  });

  it("decodes each digit in the pack's words, and still names the field without them", () => {
    render(
      <WorldCard
        world={{ name: "Orlan", uwp: "B564745-8", note: "Highport", at: "" }}
        codes={{ starport: { B: "Good: fuel and repairs" } }}
        terms={termsOf(TERMS)}
      />,
    );
    expect(screen.getByText("B564745-8")).toBeInTheDocument();
    expect(screen.getByText("Good: fuel and repairs")).toBeInTheDocument();
    expect(screen.getByText("Law level")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "About Starport" }));
    expect(screen.getByRole("dialog", { name: "Starport" })).toHaveTextContent("Where ships dock.");
  });

  it("lists nothing until the crew has seen a world", () => {
    render(<WorldsSheet worlds={[]} pack={undefined} terms={termsOf([])} onClose={vi.fn()} />);
    expect(screen.getByText(/once the crew has seen it/)).toBeInTheDocument();
  });

  it("puts the ship's changes and a new world in words", () => {
    const g = (kind: string, detail: Record<string, unknown>) =>
      travellerChangeText({ t: "change", kind, detail, at: "" } as never, "");
    expect(g("ship", { fuel: -20, account: 1000, where: "In jump", why: "the jump" })).toBe(
      "The ship burns 20 t of fuel, banks Cr1,000, now In jump (the jump)",
    );
    expect(g("ship", { hull: -3, fuel: null, where: null })).toBe("The ship takes 3 hull damage");
    expect(g("look", { marks: "left sleeve torn off" })).toMatch(/now: left sleeve torn off$/);
    expect(g("look", { marks: "" })).toMatch(/looks themselves again$/);
    expect(g("world", { name: "Vey", uwp: "X000000-0" })).toBe(
      "New world on the card: Vey X000000-0",
    );
    expect(g("world", { name: "Vey", uwp: "X000000-1", new: false })).toBe(
      "World card updated: Vey X000000-1",
    );
  });
});
