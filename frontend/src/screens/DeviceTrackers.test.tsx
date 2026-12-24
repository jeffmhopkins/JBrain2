import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type DeviceSummary, api } from "../api/client";
import { DeviceSettingsScreen } from "./DeviceSettingsScreen";
import { trackersSummary } from "./DeviceTrackers";

// Device settings → Location trackers: renaming, revoking and deleting a tracker, moved from the
// Location screen's Older trackers sheet (LocationScreen.test.tsx asserts they are gone there).

const NOW = Date.now();

function device(over: Partial<DeviceSummary> = {}): DeviceSummary {
  return {
    id: "d1",
    label: "Pixel 10 Pro",
    created_at: "2026-06-01T00:00:00+00:00",
    revoked: false,
    last_seen: new Date(NOW - 2 * 60_000).toISOString(),
    age_seconds: 120,
    silent: false,
    battery_pct: 81,
    connection: "wifi",
    velocity_mps: null,
    fix_count: 8386,
    source: "app",
    app: null,
    ...over,
  };
}

const OLD = device({ id: "old", label: "Old tracker", source: "owntracks" });

function open(list: DeviceSummary[]) {
  vi.spyOn(api, "listLocationDevices").mockResolvedValue(list);
  render(
    <DeviceSettingsScreen deviceLabel="Test" onLogout={() => {}} initialCategory="trackers" />,
  );
}

async function openLine(title: string) {
  const name = await screen.findByText(title, { selector: ".sl-name" });
  fireEvent.click(name.closest("button") as HTMLElement);
}

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ detail: "unexpected" }), { status: 500 })),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Device settings → Location trackers", () => {
  it("counts the live trackers on the closed row", () => {
    expect(trackersSummary(null)).toBe("");
    expect(trackersSummary([])).toBe("None");
    expect(trackersSummary([device(), { ...OLD, revoked: true }])).toBe("1 tracker");
  });

  it("renames, and revokes and deletes on a second tap", async () => {
    const rename = vi.spyOn(api, "renameDevice").mockResolvedValue();
    const revoke = vi.spyOn(api, "revokeDevice").mockResolvedValue();
    const del = vi.spyOn(api, "deleteDevice").mockResolvedValue();
    open([device(), OLD]);
    await openLine("Old tracker");

    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    expect(revoke).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again" }));
    await waitFor(() => expect(revoke).toHaveBeenCalledWith("old"));

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    // The confirm says what goes with it.
    expect(screen.getByText(/also deletes its 8,386 fixes, for good/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("old"));

    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    const input = screen.getByRole("textbox", { name: "Tracker name" });
    fireEvent.change(input, { target: { value: "Spare phone" } });
    fireEvent.blur(input);
    await waitFor(() => expect(rename).toHaveBeenCalledWith("old", "Spare phone"));
  });

  it("says so when a delete fails, instead of doing nothing", async () => {
    vi.spyOn(api, "deleteDevice").mockRejectedValue(new Error("409"));
    open([device(), { ...OLD, revoked: true }]);
    await openLine("Old tracker");
    // A revoked tracker can only be deleted.
    expect(screen.queryByRole("button", { name: "Rename" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Tap again to delete" }));
    expect(await screen.findByText("couldn't delete it. Try again.")).toBeInTheDocument();
  });

  it("reads them again after a change, so a revoked one says so", async () => {
    vi.spyOn(api, "revokeDevice").mockResolvedValue();
    const list = vi
      .spyOn(api, "listLocationDevices")
      .mockResolvedValueOnce([device(), OLD])
      .mockResolvedValue([device(), { ...OLD, revoked: true }]);
    render(
      <DeviceSettingsScreen deviceLabel="Test" onLogout={() => {}} initialCategory="trackers" />,
    );
    await openLine("Old tracker");
    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    fireEvent.click(screen.getByRole("button", { name: "Tap again" }));
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("revoked")).toBeInTheDocument();
  });

  it("lets the phone the app tracks from be renamed, never revoked or deleted here", async () => {
    // Two taps on Delete would erase its whole location history.
    open([device(), OLD]);
    await openLine("Pixel 10 Pro");
    expect(screen.getByRole("button", { name: "Rename" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
    expect(
      screen.getByText("This is the phone the app tracks from; revoke it under Phones & watch."),
    ).toBeInTheDocument();
  });
});
