import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { PickOne } from "./PickOne";

const LEVELS = [
  { key: "low", label: "Low" },
  { key: "high", label: "High", sub: "(default)" },
];

describe("PickOne", () => {
  it("is a named group with the picked option pressed", () => {
    render(<PickOne label="Reasoning level" options={LEVELS} value="high" onPick={() => {}} />);
    const group = screen.getByRole("group", { name: "Reasoning level" });
    expect(within(group).getByRole("button", { name: "High (default)" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(within(group).getByRole("button", { name: "Low" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });

  it("picks another option and ignores a tap on the picked one", () => {
    const onPick = vi.fn();
    render(<PickOne label="Reasoning level" options={LEVELS} value="high" onPick={onPick} />);
    fireEvent.click(screen.getByRole("button", { name: "High (default)" }));
    expect(onPick).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Low" }));
    expect(onPick).toHaveBeenCalledWith("low");
  });

  it("passes a tap on the picked option through when asked to", () => {
    const onPick = vi.fn();
    render(<PickOne label="Pool" options={LEVELS} value="high" onPick={onPick} repick />);
    fireEvent.click(screen.getByRole("button", { name: "High (default)" }));
    expect(onPick).toHaveBeenCalledWith("high");
  });

  it("stays one bar up to five options and folds into rows past that", () => {
    const opts = (n: number) =>
      Array.from({ length: n }, (_, i) => ({ key: String(i), label: `Option ${i}` }));
    const { rerender } = render(
      <PickOne label="Keep for" options={opts(5)} value="0" onPick={() => {}} />,
    );
    expect(screen.getByRole("group", { name: "Keep for" })).not.toHaveClass("pick-one-grid");
    rerender(<PickOne label="Keep for" options={opts(6)} value="0" onPick={() => {}} />);
    expect(screen.getByRole("group", { name: "Keep for" })).toHaveClass("pick-one-grid");
  });

  it("marks a danger option and keeps a disabled one untappable", () => {
    const onPick = vi.fn();
    render(
      <PickOne
        label="When it runs out"
        options={[
          { key: "archive", label: "Archive it" },
          { key: "delete", label: "Delete it", warn: true },
          { key: "never", label: "Never", disabled: true },
        ]}
        value="delete"
        onPick={onPick}
      />,
    );
    expect(screen.getByRole("button", { name: "Delete it" })).toHaveClass("pick-one-warn");
    fireEvent.click(screen.getByRole("button", { name: "Never" }));
    expect(onPick).not.toHaveBeenCalled();
  });
});
