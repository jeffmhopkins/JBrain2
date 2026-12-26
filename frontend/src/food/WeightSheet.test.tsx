import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { WeightSheet } from "./WeightSheet";
import type { WeightEntry } from "./types";

const LAST: WeightEntry = {
  id: "w1",
  note_id: "n1",
  measured_at: new Date().toISOString(),
  value: 183.8,
  unit: "lb",
};

function num() {
  return screen.getByRole("button", { name: /tap to type/ });
}

describe("WeightSheet", () => {
  it("starts at the last weigh-in and steps by 0.2 lb", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<WeightSheet last={LAST} when="now" onClose={() => {}} onSave={onSave} />);
    expect(num()).toHaveTextContent("183.8");
    fireEvent.click(screen.getByRole("button", { name: "Less" }));
    fireEvent.click(screen.getByRole("button", { name: "Less" }));
    expect(num()).toHaveTextContent("183.4");
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(num()).toHaveTextContent("183.6");
    expect(screen.getByText(/Last weighed .* · each tap is 0.2 lb/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save weight" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(183.6, "lb", expect.any(String)));
  });

  it("starts at 180 lb with no weigh-in, and steps 0.1 kg after a unit switch", () => {
    render(<WeightSheet last={null} when="now" onClose={() => {}} onSave={vi.fn()} />);
    expect(num()).toHaveTextContent("180.0");
    fireEvent.click(screen.getByRole("button", { name: "kg" }));
    expect(num()).toHaveTextContent("81.6");
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(num()).toHaveTextContent("81.7");
  });

  it("takes a typed number", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<WeightSheet last={LAST} when="now" onClose={() => {}} onSave={onSave} />);
    fireEvent.click(num());
    const input = screen.getByRole("textbox", { name: "Weight in lb" });
    fireEvent.change(input, { target: { value: "182.36" } });
    fireEvent.click(screen.getByRole("button", { name: "Save weight" }));
    await waitFor(() => expect(onSave).toHaveBeenCalledWith(182.4, "lb", expect.any(String)));
  });

  it("keeps the client_id for a same-number retry and makes a new one for an edited one", async () => {
    const onSave = vi.fn().mockRejectedValue(new Error("offline"));
    render(<WeightSheet last={LAST} when="now" onClose={() => {}} onSave={onSave} />);
    const save = () => fireEvent.click(screen.getByRole("button", { name: "Save weight" }));
    save();
    await screen.findByText("offline");
    save();
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    save();
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(3));
    const ids = onSave.mock.calls.map((c) => c[2]);
    expect(ids[1]).toBe(ids[0]);
    expect(ids[2]).not.toBe(ids[1]);
  });
});
