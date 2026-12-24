import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type OwnerDevice, api } from "../api/client";
import type { NativeAnswer, NativeBridge } from "../watchWalk";
import { AddWatchSheet, JOIN_POLL_MS } from "./AddWatchSheet";

// What has to hold: each step asks the phone's bridge only for the raw step and the box for the
// rest, a failure shows its plain fix and Try again, and the walk picks up where it stopped.

function device(over: Partial<OwnerDevice>): OwnerDevice {
  return {
    id: "w1",
    label: "Pixel Watch",
    enrolled_at: "2026-12-24T10:00:00Z",
    last_seen_at: null,
    last_ingress: null,
    revoked: false,
    confirmed: false,
    lapsed: false,
    words: ["amber", "harbor", "willow"],
    ...over,
  };
}

type Call = { name: string; args: Record<string, unknown> };

function fakeBridge(
  answers: Record<
    string,
    NativeAnswer | ((c: Call, p?: (x: Record<string, unknown>) => void) => NativeAnswer)
  >,
) {
  const calls: Call[] = [];
  const bridge: NativeBridge = {
    version: 1,
    capabilities: () => ["watch.v1"],
    call: async (name, args, progress) => {
      const c = { name, args: args ?? {} };
      calls.push(c);
      const a = answers[name];
      return typeof a === "function" ? a(c, progress) : (a ?? { ok: false, fix: "UNKNOWN_CALL" });
    },
  };
  return { bridge, calls };
}

const tap = async (name: string | RegExp) => {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name }));
  });
};

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("AddWatchSheet", () => {
  it("walks a new watch from developer options to hello", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { bridge, calls } = fakeBridge({
      "watch.find": { ok: true, paired: false },
      "watch.pair": { ok: true },
      "watch.install": (_c, progress) => {
        progress?.({ putting: true, percent: 60 });
        return { ok: true, selfUpdate: true };
      },
      "watch.handOver": { ok: true },
      "watch.reach": { ok: true },
    });
    const joinedWatch = device({});
    const list = vi
      .spyOn(api, "ownerDevices")
      .mockResolvedValueOnce([])
      .mockResolvedValue([joinedWatch]);
    vi.spyOn(api, "showPairingCode").mockResolvedValue({
      expires_at: "",
      qr_svg: null,
      qr_text: "jbrain:qr",
    });
    const confirm = vi.spyOn(api, "confirmOwnerDevice").mockResolvedValue();
    render(<AddWatchSheet bridge={bridge} update={false} onClose={() => {}} />);

    expect(screen.getByText("Turn on developer options")).toBeInTheDocument();
    await tap("It says I'm a developer");
    await tap("Both are on");
    expect(screen.getByText("Pair with the code")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Six-digit code"), { target: { value: "123456" } });
    await tap("Pair");
    expect(calls.at(-1)).toEqual({ name: "watch.pair", args: { code: "123456", pairing: "" } });
    await tap("Install");
    expect(calls.at(-1)?.args).toMatchObject({ adding: true });
    expect(screen.getByText("Join the box")).toBeInTheDocument();
    await tap("Send the code");
    expect(calls.at(-1)).toEqual({
      name: "watch.handOver",
      args: { qr: "jbrain:qr", address: "" },
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(JOIN_POLL_MS);
    });
    expect(screen.getByText("Check the words")).toBeInTheDocument();
    expect(screen.getByText("amber · harbor · willow")).toBeInTheDocument();
    await tap("They match");
    expect(confirm).toHaveBeenCalledWith("w1");
    list.mockResolvedValue([
      device({
        confirmed: true,
        confirmed_at: "2026-12-24T10:00:00Z",
        last_seen_at: "2026-12-24T10:01:00Z",
      }),
    ]);
    await tap("I heard it");
    expect(screen.getByText("Your watch is set up")).toBeInTheDocument();
    expect(screen.getByText(/It updates itself from the box/)).toBeInTheDocument();
  });

  it("shows the phone's fix and tries the step again", async () => {
    const answers: Record<string, NativeAnswer> = {
      "watch.find": { ok: false, fix: "NOT_ON_WIFI" },
    };
    const { bridge } = fakeBridge(answers);
    localStorage.setItem("jbrain.watchWalk", JSON.stringify({ mode: "add", at: 1, done: false }));
    render(<AddWatchSheet bridge={bridge} update={false} onClose={() => {}} />);
    expect(screen.getByText("Welcome back. Step 1 is still done.")).toBeInTheDocument();
    await tap("Both are on");
    expect(screen.getByText(/This phone isn't on Wi-Fi/)).toBeInTheDocument();
    answers["watch.find"] = { ok: true, paired: true };
    await tap("Try again");
    expect(screen.getByText("Install JBrain")).toBeInTheDocument();
  });

  it("refuses a code that isn't six digits without asking the phone", async () => {
    const { bridge, calls } = fakeBridge({});
    localStorage.setItem("jbrain.watchWalk", JSON.stringify({ mode: "add", at: 2, done: false }));
    render(<AddWatchSheet bridge={bridge} update={false} onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText("Six-digit code"), { target: { value: "12" } });
    await tap("Pair");
    expect(
      screen.getByText("The code is the six digits under Pair new device."),
    ).toBeInTheDocument();
    expect(calls).toEqual([]);
  });

  it("asks the box for no code while the watch can't be reached", async () => {
    const { bridge } = fakeBridge({ "watch.reach": { ok: false, fix: "WATCH_NOT_FOUND" } });
    const show = vi.spyOn(api, "showPairingCode");
    localStorage.setItem(
      "jbrain.watchWalk",
      JSON.stringify({ mode: "add", at: 4, done: false, watchId: "a1" }),
    );
    render(<AddWatchSheet bridge={bridge} update={false} onClose={() => {}} />);
    await tap("Send the code");
    expect(screen.getByText(/I can't find your watch/)).toBeInTheDocument();
    expect(show).not.toHaveBeenCalled();
    expect(JSON.parse(localStorage.getItem("jbrain.watchWalk") ?? "{}").watchId).toBe("a1");
  });

  it("says a phone is waiting when the box won't make a code", async () => {
    const { bridge, calls } = fakeBridge({ "watch.reach": { ok: true } });
    vi.spyOn(api, "ownerDevices").mockResolvedValue([]);
    vi.spyOn(api, "showPairingCode").mockRejectedValue(new ApiError(409, "waiting"));
    localStorage.setItem("jbrain.watchWalk", JSON.stringify({ mode: "add", at: 4, done: false }));
    render(<AddWatchSheet bridge={bridge} update={false} onClose={() => {}} />);
    await tap("Send the code");
    expect(screen.getByText(/A phone was just added/)).toBeInTheDocument();
    expect(calls.map((c) => c.name)).toEqual(["watch.reach"]);
  });

  it("updates a watch over wireless debugging, keeping its pairing", async () => {
    const { bridge, calls } = fakeBridge({
      "watch.find": { ok: true, paired: true },
      "watch.install": {
        ok: false,
        fix: "INSTALL_FAILED",
        detail: "INSTALL_FAILED_INSUFFICIENT_STORAGE",
      },
    });
    localStorage.setItem(
      "jbrain.watchWalk",
      JSON.stringify({ mode: "add", at: 0, done: true, watchId: "w1" }),
    );
    render(<AddWatchSheet bridge={bridge} update={true} onClose={() => {}} />);
    await tap("Both are on");
    await tap("Install");
    expect(calls.at(-1)?.args).toMatchObject({ adding: false });
    expect(screen.getByText(/INSTALL_FAILED_INSUFFICIENT_STORAGE/)).toBeInTheDocument();
  });
});
