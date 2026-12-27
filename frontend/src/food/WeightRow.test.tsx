import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { WeightRow } from "./WeightRow";

const at = new Date(new Date().setHours(11, 13, 0, 0)).toISOString();

describe("WeightRow", () => {
  it("shows the weigh-in, its time and how it sits against the week", () => {
    const open = vi.fn();
    const { rerender } = render(
      <WeightRow
        weight={{ id: "w", note_id: "n", measured_at: at, value: 255.8, unit: "lb" }}
        avg7={255.8}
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
        onOpen={open}
      />,
    );
    expect(screen.getByRole("button")).toHaveTextContent("7-day avg 256.1 · +0.3");
  });

  it("says not weighed yet", () => {
    render(<WeightRow weight={null} avg7={null} onOpen={() => {}} />);
    expect(screen.getByRole("button", { name: "Weight: not weighed yet" })).toBeInTheDocument();
  });
});
