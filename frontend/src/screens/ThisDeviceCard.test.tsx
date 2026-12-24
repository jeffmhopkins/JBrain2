import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ThisDeviceCard, type ThisDeviceDeps, bytesText } from "./ThisDeviceCard";

const GB = 1e9;

function deps(over: Partial<ThisDeviceDeps> = {}): ThisDeviceDeps {
  let state = { used: 1.2 * GB, chosen: 2 * GB, limit: 2 * GB };
  return {
    read: vi.fn(async () => state),
    setLimit: vi.fn(async (b: number) => {
      state = { ...state, chosen: b, limit: b, used: Math.min(state.used, b * 0.9) };
    }),
    clear: vi.fn(async () => {
      state = { ...state, used: 0 };
    }),
    ...over,
  };
}

describe("ThisDeviceCard", () => {
  it("shows what this device keeps against its limit", async () => {
    render(<ThisDeviceCard deps={deps()} />);
    expect(await screen.findByText("1.2 GB")).toBeTruthy();
    expect(screen.getByText("of 2 GB")).toBeTruthy();
    expect(screen.getByRole("meter").getAttribute("aria-valuetext")).toBe("1.2 GB of 2 GB");
    expect(screen.getByRole("button", { name: "2 GB", pressed: true })).toBeTruthy();
  });

  it("the limit is the app's pick-one bar, not a bare fieldset", async () => {
    render(<ThisDeviceCard deps={deps()} />);
    const group = await screen.findByRole("group", { name: "Keep up to" });
    expect(group.classList.contains("pick-one")).toBe(true);
  });

  it("a new limit is kept and the card re-reads what is left", async () => {
    const d = deps();
    render(<ThisDeviceCard deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "500 MB" }));
    await waitFor(() => expect(d.setLimit).toHaveBeenCalledWith(5e8));
    expect(await screen.findByText("450 MB")).toBeTruthy();
    expect(screen.getByText("Made room: kept the newest within 500 MB.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "500 MB", pressed: true })).toBeTruthy();
  });

  it("clears only after the owner confirms", async () => {
    const d = deps();
    render(<ThisDeviceCard deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "Clear this device" }));
    expect(d.clear).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(d.clear).toHaveBeenCalled());
    expect(await screen.findByText("0 MB")).toBeTruthy();
    expect(screen.getByText(/^Cleared\./)).toBeTruthy();
  });

  it("says so when the browser allows less than the pick", async () => {
    render(
      <ThisDeviceCard
        deps={deps({ read: vi.fn(async () => ({ used: 0, chosen: 10 * GB, limit: 3 * GB })) })}
      />,
    );
    expect(await screen.findByText(/allows less than you picked/)).toBeTruthy();
  });

  it("says so when a new limit can't be kept", async () => {
    const d = deps({ setLimit: vi.fn(async () => Promise.reject(new Error("blocked"))) });
    render(<ThisDeviceCard deps={d} />);
    fireEvent.click(await screen.findByRole("button", { name: "1 GB" }));
    expect(await screen.findByText("Couldn't change it on this device.")).toBeTruthy();
  });

  it("shows nothing where this browser keeps no cache", async () => {
    const { container } = render(<ThisDeviceCard deps={deps({ read: vi.fn(async () => null) })} />);
    await waitFor(() => expect(container.innerHTML).toBe(""));
  });

  it("formats sizes", () => {
    expect(bytesText(5e8)).toBe("500 MB");
    expect(bytesText(2 * GB)).toBe("2 GB");
    expect(bytesText(1.25 * GB)).toBe("1.3 GB");
    expect(bytesText(12.4 * GB)).toBe("12 GB");
  });
});
