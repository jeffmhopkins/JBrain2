// Settings → Connections → JControl. What matters is that the card can't mislead the owner
// about a pairing: a PC waiting on Approve says so and the card keeps asking until it
// answers, the squares shown are the ones the PC's prompt will show, and nothing here
// can be pressed before the box has JControl at all.

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { JControlPc, JControlState } from "../jcontrol";
import { binaryNote, pairingNote, swatch } from "../jcontrol";
import { JControlCard, WAIT_LIMIT_MS, WAIT_POLL_MS } from "./JControlCard";

function pc(over: Partial<JControlPc> = {}): JControlPc {
  return { pc: "Desk PC", running: true, exit_code: null, pairing: "paired", log: [], ...over };
}

function state(over: Partial<JControlState> = {}): JControlState {
  return { binary: { version: "0.1.5", error: null }, pcs: [], ...over };
}

beforeEach(() => {
  vi.spyOn(api, "getJControlAccess").mockResolvedValue({
    enabled: true,
    write: false,
    text: "ask",
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("JControlCard", () => {
  it("says what is installed and lists each PC with what its pairing means", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(
      state({ pcs: [pc({ log: [{ at: 1, line: "paired with Desk PC" }] })] }),
    );
    render(<JControlCard />);
    expect(await screen.findByText("JControl 0.1.5 is installed on the box.")).toBeInTheDocument();
    expect(screen.getByLabelText("Desk PC pairing")).toHaveTextContent(/^Paired/);
    expect(screen.getByText("paired with Desk PC")).toBeInTheDocument();
  });

  it("can't find or pair before the box has JControl", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(
      state({ binary: { version: null, error: "no release has the headless build yet" } }),
    );
    render(<JControlCard />);
    expect(await screen.findByText(/no release has the headless build yet/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Find PCs" })).toBeDisabled();
  });

  it("finds PCs with their fingerprint and squares, and pairs the one picked", async () => {
    const get = vi.spyOn(api, "getJControl").mockResolvedValue(state());
    vi.spyOn(api, "findJControlPcs").mockResolvedValue({
      pcs: [{ name: "Desk PC", fingerprint: "A1B2", squares: ["blue", "orange"], addresses: [] }],
      said: "",
    });
    const pair = vi.spyOn(api, "pairJControlPc").mockResolvedValue(pc({ pairing: "waiting" }));
    render(<JControlCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Find PCs" }));
    expect(await screen.findByText(/fingerprint A1B2/)).toHaveTextContent("blue, orange");
    get.mockResolvedValue(state({ pcs: [pc({ pairing: "waiting" })] }));
    fireEvent.click(screen.getByRole("button", { name: "Pair Desk PC" }));
    await waitFor(() => expect(pair).toHaveBeenCalledWith("Desk PC"));
    expect(await screen.findByLabelText("Desk PC pairing")).toHaveTextContent(/press Approve/);
    const offered = screen.getByRole("button", { name: "Pair Desk PC" });
    expect(offered).toHaveTextContent("Listed above");
    expect(offered).toBeDisabled();
  });

  it("says so when no PC is offering to pair", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state());
    vi.spyOn(api, "findJControlPcs").mockResolvedValue({ pcs: [], said: "" });
    render(<JControlCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Find PCs" }));
    expect(await screen.findByText(/no PC is offering to pair/)).toBeInTheDocument();
  });

  it("keeps asking while a PC waits on Approve, and stops after JControl gives up", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const get = vi
      .spyOn(api, "getJControl")
      .mockResolvedValue(state({ pcs: [pc({ pairing: "waiting" })] }));
    render(<JControlCard />);
    await screen.findByLabelText("Desk PC pairing");
    const first = get.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(WAIT_POLL_MS * 2 + 10);
    });
    expect(get.mock.calls.length).toBeGreaterThan(first);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(WAIT_LIMIT_MS + WAIT_POLL_MS * 2);
    });
    const settled = get.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(WAIT_POLL_MS * 5);
    });
    expect(get.mock.calls.length).toBe(settled);
  });

  it("forgets a PC and checks for a new release", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state({ pcs: [pc()] }));
    const forget = vi
      .spyOn(api, "forgetJControlPc")
      .mockResolvedValue({ pc: "Desk PC", forgot: true });
    const update = vi.spyOn(api, "updateJControl").mockResolvedValue(state().binary);
    render(<JControlCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Forget Desk PC" }));
    await waitFor(() => expect(forget).toHaveBeenCalledWith("Desk PC"));
    fireEvent.click(screen.getByRole("button", { name: "Check for a new JControl" }));
    await waitFor(() => expect(update).toHaveBeenCalled());
  });

  it("shows why when the box has no JControl sidecar", async () => {
    vi.spyOn(api, "getJControl").mockRejectedValue(new Error("There is no jcontrol sidecar."));
    render(<JControlCard />);
    expect(await screen.findByRole("alert")).toHaveTextContent("no jcontrol sidecar");
  });
});

describe("Jerv's access switch", () => {
  it("shows the switch, turns it off and says pairings are kept", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state({ pcs: [pc()] }));
    const set = vi
      .spyOn(api, "setJControlAccess")
      .mockResolvedValue({ enabled: false, write: false, text: "ask" });
    render(<JControlCard />);
    const group = await screen.findByLabelText("Jerv's access to JControl");
    await waitFor(() => expect(group.querySelector("[aria-pressed=true]")).toHaveTextContent("On"));
    fireEvent.click(screen.getByRole("button", { name: "Off" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith({ enabled: false }));
    expect(await screen.findByText(/Your PCs stay paired/)).toBeInTheDocument();
    expect(screen.getByLabelText("Desk PC pairing")).toHaveTextContent(/^Paired/);
  });

  it("still works with no sidecar on the box", async () => {
    vi.spyOn(api, "getJControl").mockRejectedValue(new Error("There is no jcontrol sidecar."));
    vi.spyOn(api, "getJControlAccess").mockResolvedValue({
      enabled: false,
      write: false,
      text: "ask",
    });
    const set = vi
      .spyOn(api, "setJControlAccess")
      .mockResolvedValue({ enabled: true, write: false, text: "ask" });
    render(<JControlCard />);
    await screen.findByText(/Your PCs stay paired/);
    fireEvent.click(screen.getByRole("button", { name: "On" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith({ enabled: true }));
  });
});

describe("read only or read and write", () => {
  it("starts read only and switches to read and write", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state());
    const set = vi
      .spyOn(api, "setJControlAccess")
      .mockResolvedValue({ enabled: true, write: true, text: "ask" });
    render(<JControlCard />);
    const group = await screen.findByLabelText("What Jerv may do on your PCs");
    await waitFor(() =>
      expect(group.querySelector("[aria-pressed=true]")).toHaveTextContent("Read only"),
    );
    expect(screen.getByText(/can't click, type or press keys/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Read and write" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith({ write: true }));
    expect(await screen.findByText(/may click, type and press keys/)).toBeInTheDocument();
  });

  it("can't be changed while Jerv's access is off", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state());
    vi.spyOn(api, "getJControlAccess").mockResolvedValue({
      enabled: false,
      write: false,
      text: "ask",
    });
    render(<JControlCard />);
    await screen.findByText(/Your PCs stay paired/);
    expect(screen.getByRole("button", { name: "Read and write" })).toBeDisabled();
  });
});

describe("jcontrol notes", () => {
  it("says each pairing state, and which ones are still moving", () => {
    expect(pairingNote(pc({ pairing: "declined" })).text).toMatch(/declined/);
    expect(pairingNote(pc({ pairing: "failed" })).settled).toBe(true);
    expect(pairingNote(pc({ pairing: "unknown", running: true })).settled).toBe(false);
    expect(pairingNote(pc({ pairing: "unknown", running: false })).text).toMatch(/Not running/);
  });

  it("says why there is no binary", () => {
    expect(binaryNote(state({ binary: { version: null, error: null } }))).toBe(
      "JControl isn't installed yet.",
    );
  });

  it("only lets a bare colour word become a CSS colour", () => {
    expect(swatch("Blue")).toBe("blue");
    expect(swatch("url(x)")).toBeUndefined();
    expect(swatch("red;background:red")).toBeUndefined();
  });
});

describe("text and Windows-key shortcuts", () => {
  it("shows only in read and write, asks first, and switches to always allow", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state());
    vi.spyOn(api, "getJControlAccess").mockResolvedValue({
      enabled: true,
      write: true,
      text: "ask",
    });
    const set = vi
      .spyOn(api, "setJControlAccess")
      .mockResolvedValue({ enabled: true, write: true, text: "allow" });
    render(<JControlCard />);
    const group = await screen.findByLabelText("Text and Windows-key shortcuts Jerv picks");
    await waitFor(() =>
      expect(group.querySelector("[aria-pressed=true]")).toHaveTextContent("Ask me first"),
    );
    expect(
      screen.getByText(/for 5 or 30 minutes, or for the rest of that chat/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Always allow" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith({ text: "allow" }));
    expect(await screen.findByText(/without asking/)).toBeInTheDocument();
  });

  it("is hidden while Jerv is read only", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state());
    render(<JControlCard />);
    await screen.findByLabelText("What Jerv may do on your PCs");
    expect(screen.queryByLabelText("Text and Windows-key shortcuts Jerv picks")).toBeNull();
  });
});
