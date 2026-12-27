import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { EnergyCard } from "./EnergyCard";
import type { Typical } from "./types";

const eatenWeek: Typical = { avg: 274, lo: 40, hi: 520, days: 7, scaled: false };
const burnedWeek: Typical = { avg: 1558, lo: 1420, hi: 1690, days: 7, scaled: true };

function card(over: Partial<Parameters<typeof EnergyCard>[0]> = {}) {
  render(
    <EnergyCard
      eaten={80}
      burned={2001}
      protein={2}
      typicalEaten={eatenWeek}
      typicalBurned={burnedWeek}
      typicalAt="11:17"
      isToday
      {...over}
    />,
  );
  return screen.getByRole("region");
}

describe("EnergyCard", () => {
  it("sets eaten and burned against the owner's own week at this hour", () => {
    const c = card();
    expect(within(c).getByText("Energy today")).toBeInTheDocument();
    expect(within(c).getByText("Health Connect · live")).toBeInTheDocument();
    expect(within(c).getByText("1,921")).toBeInTheDocument();
    expect(within(c).getByText("more burned than eaten")).toBeInTheDocument();
    expect(c).toHaveTextContent("usual by 11:17a 274");
    expect(c).toHaveTextContent("usual by 11:17a 1,558");
    // Burned per hour doesn't exist: the page says the burn's usual is scaled.
    expect(c).toHaveTextContent(
      "tick = your 7-day avg · shade = its range · burned scaled to the hour",
    );
    expect(c).toHaveTextContent("2 g protein");
    // Two lanes, each with its range and its average's tick.
    expect(c.querySelectorAll(".fe-range")).toHaveLength(2);
    expect(c.querySelectorAll(".fe-tick")).toHaveLength(2);
    expect(within(c).getByRole("img", { name: "Eaten 80 kcal, burned 2,001 kcal" })).toBeTruthy();
  });

  it("says nothing eaten yet on an empty morning, and when the week usually hadn't either", () => {
    const c = card({
      eaten: 0,
      burned: 612,
      protein: 0,
      typicalEaten: { avg: 6, lo: 0, hi: 40, days: 7, scaled: false },
      typicalAt: "06:40",
    });
    expect(within(c).getByText("612", { selector: "b" })).toBeInTheDocument();
    expect(within(c).getByText("burned, nothing eaten yet")).toBeInTheDocument();
    expect(c).toHaveTextContent("usually nothing yet");
    expect(c.querySelectorAll(".fe-eaten .fe-dot")).toHaveLength(1);
    expect(c).not.toHaveTextContent("g protein");
  });

  it("compares a past day with whole days, and a surplus the other way", () => {
    const c = card({
      eaten: 2610,
      burned: 2400,
      typicalEaten: { avg: 2279, lo: 1940, hi: 2620, days: 5, scaled: false },
      typicalBurned: { avg: 3050, lo: 2890, hi: 3240, days: 5, scaled: false },
      typicalAt: null,
      isToday: false,
    });
    expect(within(c).getByText("Energy that day")).toBeInTheDocument();
    expect(within(c).getByText("complete")).toBeInTheDocument();
    expect(within(c).getByText("the day")).toBeInTheDocument();
    expect(within(c).getByText("more eaten than burned")).toBeInTheDocument();
    expect(c).toHaveTextContent("5-day avg 2,279");
    expect(c).toHaveTextContent("tick = your 5-day avg · shade = its range");
    expect(c).not.toHaveTextContent("scaled");
  });

  it("draws no usual it doesn't have, and no burn Health Connect didn't send", () => {
    const c = card({ burned: null, typicalEaten: null, typicalBurned: null });
    expect(within(c).getByText("not sent from Health Connect")).toBeInTheDocument();
    expect(c).toHaveTextContent("no week to compare yet");
    expect(c).toHaveTextContent("Your own week shows here once there is one");
    expect(c.querySelectorAll(".fe-range, .fe-tick")).toHaveLength(0);
    expect(within(c).getByText("kcal eaten")).toBeInTheDocument();
    expect(within(c).queryByText("Health Connect · live")).toBeNull();
  });
});
