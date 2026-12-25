// JControl's two homes: Device settings → PCs (pairing) and Server settings → Connections (what
// jerv may do). What matters is that neither can mislead the owner: a PC waiting on Approve
// says so and the list keeps asking until it answers, the squares shown are the ones the PC's
// prompt will show, nothing here can be pressed before the box has JControl at all, and the
// riskiest access carries its warning.

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { JControlPc, JControlState } from "../jcontrol";
import { binaryNote, pairingNote, swatch } from "../jcontrol";
import {
  JControlAccessLine,
  JControlPairing,
  WAIT_LIMIT_MS,
  WAIT_POLL_MS,
  useJControlAccess,
} from "./JControlSettings";

const escapeRe = (t: string) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const line = (title: string) =>
  screen.getByRole("button", { name: new RegExp(`^${escapeRe(title)}`) });

/** Device settings → PCs, with the line `open` opened. */
async function pairing(open?: string) {
  render(<JControlPairing />);
  if (open)
    fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${escapeRe(open)}`) }));
}

function AccessHarness() {
  return <JControlAccessLine j={useJControlAccess()} />;
}

/** Server settings → Connections: the JControl switch, and its "What jerv may do" line opened. */
function access() {
  render(<AccessHarness />);
  fireEvent.click(line("What jerv may do"));
}

const accessSwitch = () => screen.getByRole("switch", { name: "JControl" });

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

describe("Device settings → PCs", () => {
  it("says what is installed and lists each PC with what its pairing means", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(
      state({ pcs: [pc({ log: [{ at: 1, line: "paired with Desk PC" }] })] }),
    );
    await pairing("JControl on the box");
    expect(await screen.findByText("JControl 0.1.5 is installed on the box.")).toBeInTheDocument();
    expect(line("Desk PC")).toHaveTextContent("Paired");
    fireEvent.click(line("Desk PC"));
    expect(screen.getByLabelText("Desk PC pairing")).toHaveTextContent(/^Paired/);
    expect(screen.getByText("paired with Desk PC")).toBeInTheDocument();
  });

  it("can't find or pair before the box has JControl", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(
      state({ binary: { version: null, error: "no release has the headless build yet" } }),
    );
    await pairing("JControl on the box");
    expect(await screen.findByText(/no release has the headless build yet/)).toBeInTheDocument();
    fireEvent.click(line("Pair a PC"));
    expect(screen.getByRole("button", { name: "Find PCs" })).toBeDisabled();
  });

  it("finds PCs with their fingerprint and squares, and pairs the one picked", async () => {
    const get = vi.spyOn(api, "getJControl").mockResolvedValue(state());
    vi.spyOn(api, "findJControlPcs").mockResolvedValue({
      pcs: [{ name: "Desk PC", fingerprint: "A1B2", squares: ["blue", "orange"], addresses: [] }],
      said: "",
    });
    const pair = vi.spyOn(api, "pairJControlPc").mockResolvedValue(pc({ pairing: "waiting" }));
    await pairing("Pair a PC");
    await waitFor(() => expect(screen.getByRole("button", { name: "Find PCs" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Find PCs" }));
    expect(await screen.findByText(/fingerprint A1B2/)).toHaveTextContent("blue, orange");
    get.mockResolvedValue(state({ pcs: [pc({ pairing: "waiting" })] }));
    fireEvent.click(screen.getByRole("button", { name: "Pair Desk PC" }));
    await waitFor(() => expect(pair).toHaveBeenCalledWith("Desk PC"));
    await waitFor(() => expect(line("Desk PC")).toHaveTextContent("Waiting on Approve"));
    const offered = screen.getByRole("button", { name: "Pair Desk PC" });
    expect(offered).toHaveTextContent("Listed above");
    expect(offered).toBeDisabled();
  });

  it("says so when no PC is offering to pair", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state());
    vi.spyOn(api, "findJControlPcs").mockResolvedValue({ pcs: [], said: "" });
    await pairing("Pair a PC");
    await waitFor(() => expect(screen.getByRole("button", { name: "Find PCs" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Find PCs" }));
    expect(await screen.findByText(/No PC is offering to pair/)).toBeInTheDocument();
  });

  it("keeps asking while a PC waits on Approve, and stops after JControl gives up", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const get = vi
      .spyOn(api, "getJControl")
      .mockResolvedValue(state({ pcs: [pc({ pairing: "waiting" })] }));
    await pairing("Desk PC");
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
    await pairing("Desk PC");
    fireEvent.click(await screen.findByRole("button", { name: "Forget Desk PC" }));
    await waitFor(() => expect(forget).toHaveBeenCalledWith("Desk PC"));
    fireEvent.click(line("JControl on the box"));
    fireEvent.click(screen.getByRole("button", { name: "Check for a new JControl" }));
    await waitFor(() => expect(update).toHaveBeenCalled());
  });

  it("shows why when the box has no JControl sidecar", async () => {
    vi.spyOn(api, "getJControl").mockRejectedValue(new Error("There is no jcontrol sidecar."));
    await pairing();
    expect(await screen.findByRole("alert")).toHaveTextContent("no jcontrol sidecar");
  });
});

describe("Jerv's access switch", () => {
  it("shows the switch, turns it off and says pairings are kept", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state({ pcs: [pc()] }));
    const set = vi
      .spyOn(api, "setJControlAccess")
      .mockResolvedValue({ enabled: false, write: false, text: "ask" });
    access();
    // A plain on/off: the switch is the row, flipped in one tap.
    await waitFor(() => expect(accessSwitch()).toHaveAttribute("aria-checked", "true"));
    fireEvent.click(accessSwitch());
    await waitFor(() => expect(set).toHaveBeenCalledWith({ enabled: false }));
    expect(await screen.findByText(/Your PCs stay paired/)).toBeInTheDocument();
    expect(accessSwitch()).toHaveAttribute("aria-checked", "false");
    expect(line("What jerv may do")).toHaveTextContent("Off");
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
    access();
    await screen.findByText(/Your PCs stay paired/);
    fireEvent.click(accessSwitch());
    await waitFor(() => expect(set).toHaveBeenCalledWith({ enabled: true }));
  });
});

describe("read only or read and write", () => {
  it("starts read only and switches to read and write", async () => {
    vi.spyOn(api, "getJControl").mockResolvedValue(state());
    const set = vi
      .spyOn(api, "setJControlAccess")
      .mockResolvedValue({ enabled: true, write: true, text: "ask" });
    access();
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
    access();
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

  it("only lets a bare color word become a CSS color", () => {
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
    access();
    const group = await screen.findByLabelText("Clicks, text and Windows-key shortcuts");
    await waitFor(() =>
      expect(group.querySelector("[aria-pressed=true]")).toHaveTextContent("Ask me first"),
    );
    expect(screen.getByText(/5 or 30 minutes, or the rest of that chat/)).toBeInTheDocument();
    expect(screen.queryByText(/run a command/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Always allow" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith({ text: "allow" }));
    expect(await screen.findByText(/without asking/)).toBeInTheDocument();
    // Always allow is the one access with a caution: plain hint text beside the pick, never
    // amber on the row (owner, 2026-12-24).
    expect(screen.getByText(/could get it to run a command/)).toHaveClass("sl-hint");
    expect(accessSwitch()).not.toHaveTextContent(/run a command/);
    expect(line("What jerv may do")).not.toHaveTextContent(/run a command/);
  });

  it("is hidden while Jerv is read only", async () => {
    access();
    await screen.findByLabelText("What Jerv may do on your PCs");
    expect(screen.queryByLabelText("Clicks, text and Windows-key shortcuts")).toBeNull();
  });
});
