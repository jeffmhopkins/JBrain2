import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { WeightRow } from "./WeightRow";
import { localDate, shiftDate, weighInAge } from "./format";
import type { WeightEntry } from "./types";

const TODAY = localDate();

/** A weigh-in at 7:05 on a local day. */
function weighIn(day: string, value: number): WeightEntry {
  const [y, m, d] = day.split("-").map(Number);
  const at = new Date(y ?? 1970, (m ?? 1) - 1, d ?? 1, 7, 5).toISOString();
  return { id: `w-${day}`, note_id: "n", measured_at: at, value, unit: "lb" };
}

const at = new Date(new Date().setHours(11, 13, 0, 0)).toISOString();

describe("WeightRow", () => {
  it("shows the weigh-in, its time and how it sits against the week", () => {
    const open = vi.fn();
    const { rerender } = render(
      <WeightRow
        weight={{ id: "w", note_id: "n", measured_at: at, value: 255.8, unit: "lb" }}
        avg7={255.8}
        day={TODAY}
        today={TODAY}
        onOpen={open}
      />,
    );
    const row = screen.getByRole("button");
    expect(row).toHaveTextContent("Weight · 11:13a");
    expect(row).toHaveTextContent("255.8lb");
    expect(row).toHaveTextContent("7-day avg 255.8 · level");
    fireEvent.click(row);
    expect(open).toHaveBeenCalled();
    rerender(
      <WeightRow
        weight={{ id: "w", note_id: "n", measured_at: at, value: 256.4, unit: "lb" }}
        avg7={256.1}
        day={TODAY}
        today={TODAY}
        onOpen={open}
      />,
    );
    expect(screen.getByRole("button")).toHaveTextContent("7-day avg 256.1 · +0.3");
  });

  it("says not weighed yet only when there's no weigh-in at all", () => {
    render(
      <WeightRow
        weight={null}
        latest={null}
        day={TODAY}
        today={TODAY}
        avg7={null}
        onOpen={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: "Weight: not weighed yet" })).toBeInTheDocument();
  });

  it("shows the last weigh-in and its age on a day without one", () => {
    const latest = weighIn(shiftDate(TODAY, -3), 254.2);
    const { rerender } = render(
      <WeightRow
        weight={null}
        latest={latest}
        day={TODAY}
        today={TODAY}
        avg7={null}
        onOpen={() => {}}
      />,
    );
    const row = screen.getByRole("button");
    expect(row).toHaveTextContent("Weight · 3 days ago");
    expect(row).toHaveTextContent("254.2lb");
    expect(row).not.toHaveTextContent("not weighed yet");
    expect(row).toHaveClass("fw-old");
    // On a past day, its age is against that day, not today.
    const past = shiftDate(TODAY, -2);
    rerender(
      <WeightRow
        weight={null}
        latest={latest}
        day={past}
        today={TODAY}
        avg7={254.6}
        onOpen={() => {}}
      />,
    );
    expect(screen.getByRole("button")).toHaveTextContent("Weight · the day before");
    expect(screen.getByRole("button")).toHaveTextContent("7-day avg 254.6");
  });

  it("shows the day's own weigh-in as of its time, never as old", () => {
    render(
      <WeightRow
        weight={weighIn(TODAY, 253.9)}
        latest={weighIn(TODAY, 253.9)}
        day={TODAY}
        today={TODAY}
        avg7={null}
        onOpen={() => {}}
      />,
    );
    expect(screen.getByRole("button")).toHaveTextContent("Weight · 7:05a");
    expect(screen.getByRole("button")).not.toHaveClass("fw-old");
  });
});

describe("weighInAge", () => {
  const ago = (days: number, day = TODAY) =>
    weighInAge(weighIn(shiftDate(day, -days), 1).measured_at, day, TODAY);

  it("counts days, then weeks, months and years, on today", () => {
    expect(ago(0)).toBe("today");
    expect(ago(1)).toBe("yesterday");
    expect(ago(2)).toBe("2 days ago");
    expect(ago(13)).toBe("13 days ago");
    expect(ago(14)).toBe("2 weeks ago");
    expect(ago(55)).toBe("7 weeks ago");
    expect(ago(56)).toBe("2 months ago");
    expect(ago(60)).toBe("2 months ago");
    expect(ago(364)).toBe("12 months ago");
    expect(ago(365)).toBe("1 year ago");
    expect(ago(730)).toBe("2 years ago");
  });

  it("never reads less as a weigh-in grows older", () => {
    const amount = (t: string) => {
      const [k, unit] = t.split(" ");
      const days = { day: 1, week: 7, month: 30.44, year: 365.25 }[
        (unit ?? "").replace(/s$/, "") as "day"
      ];
      return Number(k) * (days ?? 0);
    };
    let last = 0;
    for (let n = 2; n <= 800; n++) {
      const got = amount(ago(n));
      // 12 months and a year are the same span, a few hours apart in average days.
      expect(got).toBeGreaterThanOrEqual(last * 0.99);
      last = got;
    }
  });

  it("says before, against the day shown, on a past day", () => {
    const past = shiftDate(TODAY, -10);
    expect(ago(1, past)).toBe("the day before");
    expect(ago(3, past)).toBe("3 days before");
    expect(ago(7, past)).toBe("7 days before");
  });
});
