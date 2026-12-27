import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { EnergyCard, energyHeadline } from "./EnergyCard";
import type { Typical } from "./types";

const eatenWeek: Typical = { avg: 274, lo: 40, hi: 520, days: 7, scaled: false };
const burnedWeek: Typical = { avg: 1558, lo: 1420, hi: 1690, days: 7, scaled: true };

function card(over: Partial<Parameters<typeof EnergyCard>[0]> = {}) {
  render(
    <EnergyCard
      eaten={80}
      burned={2001}
      protein={2}
      meals={[80]}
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
  it("sets eaten and burned as two bars against the owner's own week at this hour", () => {
    const c = card();
    expect(within(c).getByText("Energy today")).toBeInTheDocument();
    expect(within(c).getByText("Health Connect · live")).toBeInTheDocument();
    expect(within(c).getByText("1,921")).toBeInTheDocument();
    expect(within(c).getByText("more burned than eaten so far")).toBeInTheDocument();
    expect(c).toHaveTextContent("usual by 11:17a 274");
    expect(c).toHaveTextContent("usual by 11:17a 1,558");
    // Burned per hour doesn't exist: the card says the burn's usual is scaled.
    expect(c).toHaveTextContent(
      "tick = your 7-day usual · shade = its range · burned scaled to the hour",
    );
    expect(c).toHaveTextContent("2 g protein");
    expect(c.querySelectorAll(".fe-range")).toHaveLength(2);
    expect(c.querySelectorAll(".fe-tick")).toHaveLength(2);
    // The gap between the bars, said in words.
    expect(within(c).getByText("burned 1,921 more")).toBeInTheDocument();
  });

  it("puts both bars on one scale, and splits eaten by meal", () => {
    const c = card({
      eaten: 1000,
      burned: 2000,
      meals: [200, 700, 100],
      typicalEaten: null,
      typicalBurned: null,
    });
    const fill = (tone: string) => c.querySelector<HTMLElement>(`.fe-bar.fe-${tone} .fe-fill`);
    // max = 2000 × 1.04: burned fills 96.15%, eaten half that.
    expect(fill("burned")?.style.width).toBe("96.15%");
    expect(fill("eaten")?.style.width).toBe("48.08%");
    const parts = [...c.querySelectorAll<HTMLElement>(".fe-eaten .fe-part")];
    expect(parts.map((p) => p.style.flexGrow)).toEqual(["200", "700", "100"]);
  });

  it("says Even when the two land within a watch's error of each other", () => {
    const c = card({ eaten: 1930, burned: 1931, meals: [80, 190, 1420, 240] });
    expect(within(c).getByText("Even")).toBeInTheDocument();
    expect(within(c).getByText("so far, within 1 kcal")).toBeInTheDocument();
    expect(c.querySelector(".fe-gap")).toBeNull();
  });

  it("rounds the Even margin, since the figures arrive as decimals", () => {
    expect(energyHeadline(1930, 1953.7, true).rest).toBe("so far, within 24 kcal");
  });

  it("says nothing eaten yet on an empty morning, and when the week usually hadn't either", () => {
    const c = card({
      eaten: 0,
      burned: 612,
      protein: 0,
      meals: [],
      typicalEaten: { avg: 6, lo: 0, hi: 40, days: 7, scaled: false },
      typicalAt: "06:40",
    });
    expect(within(c).getByText("612", { selector: "b.fe-net" })).toBeInTheDocument();
    expect(within(c).getByText("burned, nothing eaten yet")).toBeInTheDocument();
    expect(c).toHaveTextContent("usually nothing yet");
    expect(c.querySelector(".fe-eaten .fe-fill")).toBeNull();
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
    expect(within(c).getByText("more eaten than burned that day")).toBeInTheDocument();
    expect(within(c).getByText("ate 210 more")).toBeInTheDocument();
    expect(c).toHaveTextContent("5-day avg 2,279");
    expect(c).toHaveTextContent("tick = your 5-day usual · shade = its range");
    expect(c).not.toHaveTextContent("scaled");
  });

  it("draws no usual it doesn't have, and no burn Health Connect didn't send", () => {
    const c = card({ burned: null, typicalEaten: null, typicalBurned: null });
    expect(within(c).getByText("not sent from Health Connect")).toBeInTheDocument();
    expect(c).toHaveTextContent("no week to compare yet");
    expect(c).toHaveTextContent("Your own week shows here once there is one");
    expect(c.querySelectorAll(".fe-range, .fe-tick")).toHaveLength(0);
    expect(within(c).getByText("kcal eaten so far")).toBeInTheDocument();
    expect(within(c).queryByText("Health Connect · live")).toBeNull();
    expect(c.querySelector(".fe-gap")).toBeNull();
  });

  it("opens the day when tapped, and offers no tap without a handler", () => {
    const onOpen = vi.fn();
    const c = card({ onOpen });
    fireEvent.click(within(c).getByRole("button", { name: "See the day" }));
    expect(onOpen).toHaveBeenCalledOnce();
  });

  it("has no button when nothing opens", () => {
    const c = card();
    expect(within(c).queryByRole("button")).toBeNull();
  });
});

describe("energyHeadline", () => {
  it("leads with whichever side is ahead", () => {
    expect(energyHeadline(2310, 2640, true)).toEqual({
      big: "330",
      tone: "burned",
      rest: "more burned than eaten so far",
    });
    expect(energyHeadline(2900, 2400, false).tone).toBe("eaten");
  });
});
