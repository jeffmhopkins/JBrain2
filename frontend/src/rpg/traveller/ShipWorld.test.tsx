import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { TravellerShip, TravellerTerm } from "../../api/client";
import {
  ShipSheet,
  WorldCard,
  WorldsSheet,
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

describe("a world", () => {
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
