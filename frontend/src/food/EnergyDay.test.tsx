import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { EnergyDay, eatenSteps, usualDayEnd } from "./EnergyDay";
import type { Typical } from "./types";

const burnedWeek: Typical = { avg: 1760, lo: 1640, hi: 1900, days: 7, scaled: true };
const meals = [
  { id: "a", minute: 439, kcal: 80 },
  { id: "b", minute: 612, kcal: 190 },
  { id: "c", minute: 760, kcal: 1420 },
  { id: "d", minute: 958, kcal: 240 },
];

function sheet(over: Partial<Parameters<typeof EnergyDay>[0]> = {}) {
  render(
    <EnergyDay
      title="Energy today"
      meals={meals}
      burned={1931}
      protein={55}
      typicalEaten={null}
      typicalBurned={burnedWeek}
      typicalAt="16:17"
      nowMinute={977}
      onClose={vi.fn()}
      {...over}
    />,
  );
  return screen.getByRole("dialog");
}

describe("usualDayEnd", () => {
  it("unscales a live day's usual back to whole days", () => {
    // 6:00 PM is three quarters of the day.
    const end = usualDayEnd({ ...burnedWeek, avg: 1500, lo: 1200, hi: 1800 }, "18:00");
    expect(end).toMatchObject({ avg: 2000, lo: 1600, hi: 2400 });
  });

  it("leaves whole days and eaten (never scaled) alone", () => {
    expect(usualDayEnd({ ...burnedWeek, scaled: false }, "18:00")?.avg).toBe(1760);
    expect(usualDayEnd(burnedWeek, null)?.avg).toBe(1760);
    expect(usualDayEnd(null, "18:00")).toBeNull();
  });
});

describe("eatenSteps", () => {
  it("steps up at each meal in time order and runs flat to the end", () => {
    const d = eatenSteps(
      [
        { id: "x", minute: 600, kcal: 300 },
        { id: "y", minute: 300, kcal: 100 },
      ],
      720,
      (m) => m,
      (v) => -v,
    );
    expect(d).toBe("M0,0.0 H300.0 V-100.0 H600.0 V-400.0 H720.0");
  });

  it("leaves out a meal after the end", () => {
    expect(
      eatenSteps(
        [{ id: "z", minute: 900, kcal: 300 }],
        720,
        (m) => m,
        (v) => -v,
      ),
    ).toBe("M0,0.0 H720.0");
  });
});

describe("EnergyDay", () => {
  it("draws a live day since midnight with where the day usually ends", () => {
    const s = sheet();
    expect(within(s).getByText("Even")).toBeInTheDocument();
    expect(
      within(s).getByRole("img", { name: "Since midnight: eaten 1,930 kcal, burned 1,931 kcal" }),
    ).toBeInTheDocument();
    expect(s.querySelectorAll(".ed-meal")).toHaveLength(4);
    expect(s.querySelector(".ed-ahead")).not.toBeNull();
    expect(s.querySelector(".ed-now")).not.toBeNull();
    expect(within(s).getByText("now 4:17p")).toBeInTheDocument();
    expect(s).toHaveTextContent("Right edge: where your 7-day usual ends");
    expect(s).toHaveTextContent("55 g protein");
    expect(s).toHaveTextContent("scaled to the hour");
  });

  it("draws a finished day whole, with no now and nothing dashed ahead", () => {
    const s = sheet({
      title: "Energy · Thu, Dec 24",
      nowMinute: null,
      typicalAt: null,
      burned: 2850,
      typicalBurned: { avg: 2790, lo: 2610, hi: 2950, days: 7, scaled: false },
    });
    expect(within(s).getByText("Energy · Thu, Dec 24")).toBeInTheDocument();
    expect(s.querySelector(".ed-now")).toBeNull();
    expect(s.querySelector(".ed-ahead")).toBeNull();
    expect(within(s).getByText("more burned than eaten that day")).toBeInTheDocument();
  });

  it("ends a live day at the read, not the device clock, and counts only meals up to it", () => {
    const s = sheet({
      nowMinute: 1300,
      typicalAt: "12:00",
      meals: [...meals, { id: "late", minute: 1290, kcal: 500 }],
      burned: 1000,
    });
    expect(within(s).getByText("now 12p")).toBeInTheDocument();
    // 80 + 190 by noon; lunch at 12:40 and later aren't on the line or in the headline.
    expect(
      within(s).getByRole("img", { name: "Since midnight: eaten 270 kcal, burned 1,000 kcal" }),
    ).toBeInTheDocument();
    expect(s.querySelectorAll(".ed-meal")).toHaveLength(2);
  });

  it("draws eaten alone when Health Connect sent no burn", () => {
    const s = sheet({ burned: null });
    expect(
      within(s).getByRole("img", { name: "Since midnight: eaten 1,930 kcal" }),
    ).toBeInTheDocument();
    expect(s.querySelector(".ed-burned")).toBeNull();
    expect(s.querySelector(".ed-dayend")).toBeNull();
  });
});
