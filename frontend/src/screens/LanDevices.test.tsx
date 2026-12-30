import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type LanDevice, type LanDevices, type Task, api } from "../api/client";
import { HomeNetworkScreen } from "./HomeNetworkScreen";
import { POLL_MS, REREAD_MS, SLOW_POLL_MS, STEADY_MS } from "./LanDevices";
import { DAY, HOUR, MINUTE } from "./lanTime";

const NOW = new Date(2026, 11, 29, 14, 40).getTime();
const iso = (t: number) => new Date(t).toISOString();

function device(over: Partial<LanDevice> = {}): LanDevice {
  return {
    id: "d1",
    name: "Jeff's Pixel",
    mac: "6a:00:00:00:00:01",
    private: true,
    last_ip: "192.168.1.54",
    offline_after_s: 300,
    notify_offline: true,
    notify_online: true,
    online: true,
    state_since: iso(NOW - 2 * HOUR),
    last_seen_at: iso(NOW - 10_000),
    created_at: iso(NOW - 9 * DAY),
    online_s_24h: 0,
    online_s_7d: 0,
    spans: [
      { online_at: iso(NOW - 2 * HOUR), last_seen_at: iso(NOW), offline_at: null, closed_at: null },
      {
        online_at: iso(NOW - 6 * HOUR),
        last_seen_at: iso(NOW - 5 * HOUR),
        offline_at: iso(NOW - 5 * HOUR),
        closed_at: iso(NOW - 5 * HOUR + 5 * MINUTE),
      },
    ],
    ...over,
  };
}

const TV = device({
  id: "d2",
  name: "Living room TV",
  mac: "a8:00:00:00:00:03",
  private: false,
  online: false,
  state_since: iso(NOW - 35 * MINUTE),
  offline_after_s: 60,
  notify_offline: false,
  notify_online: false,
  spans: [],
});

function list(devices: LanDevice[], over: Partial<LanDevices> = {}): LanDevices {
  return {
    now: iso(NOW),
    range: "24h",
    devices,
    watch: { state: "ok", at: iso(NOW), checked_at: iso(NOW) },
    ...over,
  };
}

async function flush() {
  await act(async () => {
    for (let i = 0; i < 4; i++) await Promise.resolve();
  });
}

const TASK = {
  id: "t1",
  name: "Phone off the Wi-Fi",
  schedule_kind: "on_device",
  device_id: "d1",
  device_transition: "offline",
} as Task;

beforeEach(() => {
  vi.spyOn(api, "homeNetwork").mockRejectedValue(new Error("no AdGuard"));
  vi.spyOn(api, "homeNetworkRules").mockResolvedValue({ blocked: [], allowed: [] });
  vi.spyOn(api, "lanDevices").mockResolvedValue(list([device(), TV]));
  vi.spyOn(api, "lanDeviceSpans").mockImplementation(async (id) =>
    id === "d1" ? device().spans : [],
  );
  vi.spyOn(api, "tasks").mockResolvedValue([TASK]);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Watched devices on Home network", () => {
  it("draws a lane per device and the comings and goings", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    const lanes = screen.getAllByRole("button", { name: /Jeff's Pixel|Living room TV/ });
    expect(lanes[0]).toHaveTextContent("Online 2 h");
    expect(screen.getByText("Offline 35 min")).toBeInTheDocument();
    expect(screen.getByText("Jeff's Pixel went offline")).toBeInTheDocument();
    expect(screen.getAllByText("Jeff's Pixel came back online")).toHaveLength(2);
    // The DNS part below still says its own trouble.
    expect(screen.getByText("The house's DNS is not answering")).toBeInTheDocument();
  });

  it("reads the week when 7 days is picked", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "7 days" }));
    await flush();
    expect(api.lanDevices).toHaveBeenLastCalledWith("7d");
  });

  it("says when the box can't look, and when sharing is off", async () => {
    vi.mocked(api.lanDevices).mockResolvedValue(
      list([device()], { watch: { state: "failed", at: iso(NOW), checked_at: iso(NOW - HOUR) } }),
    );
    const { unmount } = render(<HomeNetworkScreen />);
    await flush();
    expect(screen.getByText("The box can't see the Wi-Fi right now")).toBeInTheDocument();
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    unmount();
    vi.mocked(api.lanDevices).mockResolvedValue(
      list([device()], { watch: { state: "paused", at: iso(NOW), checked_at: null } }),
    );
    render(<HomeNetworkScreen />);
    await flush();
    expect(screen.getByText("Location sharing is off")).toBeInTheDocument();
  });

  it("reads a watch that stopped reporting as failed, and leaves the gap out of the share", async () => {
    vi.mocked(api.lanDevices).mockResolvedValue(
      list(
        [
          device({
            spans: [
              {
                online_at: iso(NOW - DAY),
                last_seen_at: iso(NOW),
                offline_at: null,
                closed_at: null,
              },
            ],
          }),
        ],
        {
          watch: { state: "ok", at: iso(NOW - 6 * HOUR), checked_at: iso(NOW - 6 * HOUR) },
        },
      ),
    );
    render(<HomeNetworkScreen />);
    await flush();
    expect(screen.getByText("The box can't see the Wi-Fi right now")).toBeInTheDocument();
    expect(screen.getByText("Unknown")).toBeInTheDocument();
    // Online all of the 18 hours it could see: 100%, not 75%.
    expect(screen.getByText("· 100%")).toBeInTheDocument();
  });

  it("shows the downtime beside the uptime, as the owner's screenshot day reads", async () => {
    // Added at 1:23 PM, online 1:24 PM → 3:09 PM and 5:44 PM → now, at 5:57 PM.
    const at = (h: number, m: number, sec = 0) => new Date(2026, 11, 29, h, m, sec).getTime();
    const now = at(17, 57);
    const spans = [
      { online_at: iso(at(17, 44)), last_seen_at: iso(now), offline_at: null, closed_at: null },
      {
        online_at: iso(at(13, 24)),
        last_seen_at: iso(at(15, 9)),
        offline_at: iso(at(15, 9)),
        closed_at: iso(at(15, 14)),
      },
    ];
    const pixel = device({
      created_at: iso(at(13, 23, 50)),
      state_since: iso(at(17, 44)),
      last_seen_at: iso(now - 10_000),
      spans,
    });
    vi.mocked(api.lanDevices).mockResolvedValue(
      list([pixel], { now: iso(now), watch: { state: "ok", at: iso(now), checked_at: iso(now) } }),
    );
    vi.mocked(api.lanDeviceSpans).mockResolvedValue(spans);
    render(<HomeNetworkScreen />);
    await flush();
    // The overview lane, over its 24 h: the share, then the time offline.
    expect(screen.getByText("· 43% · 2h 35m off")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement);
    await flush();
    expect(screen.getByText("1 h 58 min online · 2 h 35 min offline")).toBeInTheDocument();
    // Today's lane: 43%, with 2h 35m under it; a day before it was added is a dash.
    const today = screen.getByRole("button", { name: /^Today/, pressed: true });
    expect(today).toHaveTextContent("43%2h 35m");
    const yesterday = screen.getByRole("button", { name: /^Yest\./ });
    expect(yesterday).toHaveTextContent("——");
    // The gap is a row between the two stretches, newest first.
    const rows = Array.from(document.querySelectorAll(".lan-list .lan-away")).map(
      (r) => r.textContent,
    );
    expect(rows).toEqual([
      "5:44 PM → nowonline13 min",
      "3:09 PM → 5:44 PMoffline2 h 35 min",
      "1:24 PM → 3:09 PMonline1 h 45 min",
    ]);
  });

  it("reads a device online since its first check as 100%, with no offline row", async () => {
    const at = (h: number, m: number, sec = 0) => new Date(2026, 11, 29, h, m, sec).getTime();
    const now = at(17, 57);
    const spans = [
      { online_at: iso(at(13, 24, 30)), last_seen_at: iso(now), offline_at: null, closed_at: null },
    ];
    const pixel = device({
      created_at: iso(at(13, 23, 50)),
      state_since: iso(at(13, 24, 30)),
      last_seen_at: iso(now - 10_000),
      spans,
    });
    vi.mocked(api.lanDevices).mockResolvedValue(
      list([pixel], { now: iso(now), watch: { state: "ok", at: iso(now), checked_at: iso(now) } }),
    );
    vi.mocked(api.lanDeviceSpans).mockResolvedValue(spans);
    render(<HomeNetworkScreen />);
    await flush();
    expect(screen.getByText("· 100%")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement);
    await flush();
    expect(document.querySelector(".lan-big")).toHaveTextContent("100%");
    expect(screen.getByRole("button", { name: /^Today/, pressed: true })).toHaveTextContent(
      /100%$/,
    );
    expect(document.querySelectorAll(".lan-gap")).toHaveLength(0);
    expect(screen.getByText("4 h 33 min online")).toBeInTheDocument();
  });

  it("asks for a first device when none is watched", async () => {
    vi.mocked(api.lanDevices).mockResolvedValue(list([]));
    render(<HomeNetworkScreen />);
    await flush();
    expect(screen.getByText("No devices watched yet.")).toBeInTheDocument();
    expect(screen.queryByText("Comings and goings")).not.toBeInTheDocument();
  });

  it("opens a device: its week, its settings, and the tasks that use it", async () => {
    const change = vi.spyOn(api, "changeLanDevice").mockResolvedValue(device());
    const onOpenTask = vi.fn();
    render(<HomeNetworkScreen onOpenTask={onOpenTask} />);
    await flush();
    fireEvent.click(screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement);
    await flush();
    expect(screen.getByRole("heading", { name: "Jeff's Pixel" })).toBeInTheDocument();
    expect(screen.getByText("Each day")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { pressed: true })[0]).toHaveTextContent("Today");
    expect(screen.getByRole("heading", { name: "Today" })).toBeInTheDocument();
    expect(screen.getByText("now")).toBeInTheDocument();
    expect(api.lanDeviceSpans).toHaveBeenCalledWith("d1", expect.any(String));

    fireEvent.click(screen.getByRole("button", { name: "10 min" }));
    await flush();
    expect(change).toHaveBeenCalledWith("d1", { offline_after_s: 600 });
    // Each way is its own switch.
    fireEvent.click(screen.getByRole("switch", { name: "Back on the Wi-Fi" }));
    await flush();
    expect(change).toHaveBeenCalledWith("d1", { notify_online: false });
    fireEvent.click(screen.getByRole("switch", { name: "Left the Wi-Fi" }));
    await flush();
    expect(change).toHaveBeenCalledWith("d1", { notify_offline: false });

    fireEvent.click(screen.getByRole("button", { name: /Phone off the Wi-Fi/ }));
    expect(onOpenTask).toHaveBeenCalledWith("t1");
    expect(screen.getByText(/Its task stays, but won't run/)).toBeInTheDocument();
  });

  it("takes two taps to stop watching, which deletes its history", async () => {
    const remove = vi.spyOn(api, "removeLanDevice").mockResolvedValue();
    render(<HomeNetworkScreen />);
    await flush();
    fireEvent.click(screen.getAllByRole("button", { name: /Living room TV/ })[0] as HTMLElement);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Stop watching" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again: stop and delete its history" }));
    await flush();
    expect(remove).toHaveBeenCalledWith("d2");
    expect(
      screen.getByText("Stopped watching Living room TV. Its history is deleted."),
    ).toBeInTheDocument();
  });

  it("renames a device", async () => {
    const change = vi.spyOn(api, "changeLanDevice").mockResolvedValue(device());
    render(<HomeNetworkScreen />);
    await flush();
    fireEvent.click(screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement);
    await flush();
    fireEvent.click(screen.getAllByRole("button", { name: "Rename" })[0] as HTMLElement);
    fireEvent.change(screen.getByRole("textbox", { name: "Device name" }), {
      target: { value: "Quorra's phone" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(change).toHaveBeenCalledWith("d1", { name: "Quorra's phone" });
  });
});

describe("the screens stay live", () => {
  let hidden = false;
  beforeEach(() => {
    hidden = false;
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() =>
      hidden ? "hidden" : "visible",
    );
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("re-reads every few seconds while visible, and at once on coming back", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    const reads = () => vi.mocked(api.lanDevices).mock.calls.length;
    const first = reads();
    vi.advanceTimersByTime(POLL_MS);
    await flush();
    expect(reads()).toBe(first + 1);
    // Put away: the timer reads nothing.
    hidden = true;
    vi.advanceTimersByTime(3 * POLL_MS);
    await flush();
    expect(reads()).toBe(first + 1);
    // Opened again (from a push, say), a while later: read at once, not at the next tick.
    const t0 = Date.now();
    const clock = vi.spyOn(Date, "now").mockReturnValue(t0 + 20_000);
    hidden = false;
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await flush();
    expect(reads()).toBe(first + 2);
    // The focus that comes with it is the same coming back: no second read.
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await flush();
    expect(reads()).toBe(first + 2);
    clock.mockReturnValue(t0 + 40_000);
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    await flush();
    expect(reads()).toBe(first + 3);
  });

  it("a device's page follows it back online, its day's stretches with it", async () => {
    const away = device({
      online: false,
      state_since: iso(NOW - 30 * MINUTE),
      last_seen_at: iso(NOW - 30 * MINUTE),
      spans: [
        {
          online_at: iso(NOW - 6 * HOUR),
          last_seen_at: iso(NOW - 30 * MINUTE),
          offline_at: iso(NOW - 30 * MINUTE),
          closed_at: iso(NOW - 25 * MINUTE),
        },
      ],
    });
    vi.mocked(api.lanDevices).mockResolvedValue(list([away]));
    vi.mocked(api.lanDeviceSpans).mockResolvedValue(away.spans);
    render(<HomeNetworkScreen />);
    await flush();
    fireEvent.click(screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement);
    await flush();
    expect(screen.getByText(/^Offline since/)).toBeInTheDocument();
    const back = device({ state_since: iso(NOW - MINUTE), last_seen_at: iso(NOW) });
    vi.mocked(api.lanDevices).mockResolvedValue(list([back], { now: iso(NOW + 5000) }));
    vi.mocked(api.lanDeviceSpans).mockResolvedValue(back.spans);
    const spanReads = vi.mocked(api.lanDeviceSpans).mock.calls.length;
    vi.advanceTimersByTime(POLL_MS);
    await flush();
    expect(screen.getByText(/^Online since/)).toBeInTheDocument();
    expect(vi.mocked(api.lanDeviceSpans).mock.calls.length).toBeGreaterThan(spanReads);
    expect(screen.getByText("now")).toBeInTheDocument();
  });
});

describe("the box's event stream", () => {
  class FakeSource {
    static made: FakeSource[] = [];
    onopen: (() => void) | null = null;
    onmessage: ((e: { data: string }) => void) | null = null;
    onerror: (() => void) | null = null;
    closed = false;
    constructor(readonly url: string) {
      FakeSource.made.push(this);
    }
    close() {
      this.closed = true;
    }
  }
  let hidden = false;
  beforeEach(() => {
    hidden = false;
    FakeSource.made = [];
    vi.stubGlobal("EventSource", FakeSource);
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() =>
      hidden ? "hidden" : "visible",
    );
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "setTimeout", "clearTimeout"] });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
  const reads = () => vi.mocked(api.lanDevices).mock.calls.length;
  const latest = () => FakeSource.made.at(-1) as FakeSource;

  it("re-reads on each event, and drops the fast poll while the stream is open", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    expect(latest().url).toBe("/api/lan-devices/events");
    act(() => latest().onopen?.());
    const first = reads();
    vi.advanceTimersByTime(3 * POLL_MS);
    await flush();
    expect(reads()).toBe(first);
    act(() => latest().onmessage?.({ data: '{"type":"change"}' }));
    act(() => {
      vi.advanceTimersByTime(REREAD_MS);
    });
    await flush();
    expect(reads()).toBe(first + 1);
    // A read a minute still backs the stream up.
    const t0 = Date.now();
    const clock = vi.spyOn(Date, "now").mockReturnValue(t0 + SLOW_POLL_MS);
    vi.advanceTimersByTime(POLL_MS);
    await flush();
    expect(reads()).toBe(first + 2);
    clock.mockRestore();
  });

  it("closes while hidden, opens again on coming back, and reopens a dropped stream", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    const s1 = latest();
    act(() => s1.onopen?.());
    hidden = true;
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(s1.closed).toBe(true);
    hidden = false;
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    const s2 = latest();
    expect(s2).not.toBe(s1);
    act(() => s2.onopen?.());
    // Dropped: polled fast meanwhile, opened again after a backoff, and read on reopening.
    act(() => s2.onerror?.());
    expect(s2.closed).toBe(true);
    const before = reads();
    vi.advanceTimersByTime(POLL_MS);
    await flush();
    expect(reads()).toBe(before + 1);
    expect(FakeSource.made).toHaveLength(3);
    const s3 = latest();
    act(() => s3.onopen?.());
    await flush();
    expect(reads()).toBe(before + 2);
  });

  it("reads once for a burst of events, and once more for one during the read", async () => {
    let finish: () => void = () => {};
    render(<HomeNetworkScreen />);
    await flush();
    act(() => latest().onopen?.());
    const first = reads();
    const real = vi.mocked(api.lanDevices).getMockImplementation();
    vi.mocked(api.lanDevices).mockImplementation(
      (range) =>
        new Promise((resolve) => {
          finish = () => resolve(real ? real(range) : (undefined as never));
        }),
    );
    for (let i = 0; i < 5; i++) act(() => latest().onmessage?.({ data: "{}" }));
    act(() => {
      vi.advanceTimersByTime(REREAD_MS);
    });
    expect(reads()).toBe(first + 1);
    // Events while that read is out: one more read, after it.
    for (let i = 0; i < 3; i++) act(() => latest().onmessage?.({ data: "{}" }));
    act(() => {
      vi.advanceTimersByTime(REREAD_MS);
    });
    expect(reads()).toBe(first + 1);
    if (real) vi.mocked(api.lanDevices).mockImplementation(real);
    await act(async () => {
      finish();
    });
    await flush();
    act(() => {
      vi.advanceTimersByTime(REREAD_MS);
    });
    await flush();
    expect(reads()).toBe(first + 2);
  });

  it("resets its backoff only after a stream stays up", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    const opened = () => FakeSource.made.length;
    // Accepted and cut at once, over and over: the waits keep doubling.
    act(() => latest().onopen?.());
    act(() => latest().onerror?.());
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(opened()).toBe(2);
    act(() => latest().onopen?.());
    act(() => latest().onerror?.());
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(opened()).toBe(2);
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(opened()).toBe(3);
    // Up for STEADY_MS: the next drop reopens after the shortest wait again.
    act(() => latest().onopen?.());
    act(() => {
      vi.advanceTimersByTime(STEADY_MS);
    });
    act(() => latest().onerror?.());
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(opened()).toBe(4);
  });

  it("keeps the stream open across a change of range", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    act(() => latest().onopen?.());
    const stream = latest();
    fireEvent.click(screen.getByRole("button", { name: "7 days" }));
    await flush();
    expect(api.lanDevices).toHaveBeenLastCalledWith("7d");
    expect(FakeSource.made).toHaveLength(1);
    expect(stream.closed).toBe(false);
    // And an event reads the range now shown.
    act(() => stream.onmessage?.({ data: "{}" }));
    act(() => {
      vi.advanceTimersByTime(REREAD_MS);
    });
    await flush();
    expect(api.lanDevices).toHaveBeenLastCalledWith("7d");
  });
});

describe("pinching and dragging the lanes", () => {
  const touch = (pointerId: number, clientX: number) => ({
    pointerId,
    clientX,
    pointerType: "touch",
  });
  beforeEach(() => {
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({
      left: 0,
      width: 300,
    } as DOMRect);
  });
  const lanesArea = () => document.querySelector(".lan-zoom") as HTMLElement;

  it("pinches the overview in, reads clock times at the ends, and goes back to now", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    const el = lanesArea();
    fireEvent.pointerDown(el, touch(1, 100));
    fireEvent.pointerDown(el, touch(2, 200));
    fireEvent.pointerMove(el, touch(2, 300));
    fireEvent.pointerUp(el, touch(2, 300));
    fireEvent.pointerUp(el, touch(1, 100));
    // The spread doubled: twelve hours, around the fingers, so away from now.
    expect(screen.getByRole("button", { name: "Back to now" })).toBeInTheDocument();
    expect(screen.getByText(/The share is over the time shown/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "24 h" })).not.toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.queryByRole("heading", { name: "Jeff's Pixel" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back to now" }));
    expect(screen.queryByRole("button", { name: "Back to now" })).not.toBeInTheDocument();
    expect(screen.getByText("now")).toBeInTheDocument();
  });

  it("drags back through the week, which reads the week, and a preset resets it", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    const el = lanesArea();
    const lane = screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement;
    fireEvent.pointerDown(lane, touch(1, 50));
    fireEvent.pointerMove(lane, touch(1, 200));
    fireEvent.pointerUp(lane, touch(1, 200));
    // A drag is not a tap: the lane's device stays closed.
    fireEvent.click(lane, { detail: 1 });
    await flush();
    expect(screen.queryByRole("heading", { name: "Jeff's Pixel" })).not.toBeInTheDocument();
    expect(api.lanDevices).toHaveBeenLastCalledWith("7d");
    expect(screen.getByRole("button", { name: "Back to now" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "24 h" }));
    await flush();
    expect(screen.queryByRole("button", { name: "Back to now" })).not.toBeInTheDocument();
    expect(api.lanDevices).toHaveBeenLastCalledWith("24h");
    expect(el.isConnected).toBe(true);
    // A tap still opens the device.
    fireEvent.click(screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement);
    await flush();
    expect(screen.getByRole("heading", { name: "Jeff's Pixel" })).toBeInTheDocument();
  });

  it("a keyboard's click after a drag still opens the device", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    const lane = screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement;
    fireEvent.pointerDown(lane, touch(1, 50));
    fireEvent.pointerMove(lane, touch(1, 200));
    fireEvent.pointerUp(lane, touch(1, 200));
    fireEvent.click(lane, { detail: 0 });
    await flush();
    expect(screen.getByRole("heading", { name: "Jeff's Pixel" })).toBeInTheDocument();
  });

  it("zooms with a trackpad pinch; a plain wheel is left to the page", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    const el = lanesArea();
    const plain = new WheelEvent("wheel", { deltaY: 100, cancelable: true, clientX: 150 });
    el.dispatchEvent(plain);
    expect(plain.defaultPrevented).toBe(false);
    const pinch = new WheelEvent("wheel", {
      deltaY: -100,
      ctrlKey: true,
      cancelable: true,
      clientX: 150,
    });
    act(() => {
      el.dispatchEvent(pinch);
    });
    expect(pinch.defaultPrevented).toBe(true);
    expect(screen.getByRole("button", { name: "Back to now" })).toBeInTheDocument();
  });

  it("zooms every day together on a device, reads back further, and a double tap resets", async () => {
    render(<HomeNetworkScreen />);
    await flush();
    fireEvent.click(screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement);
    await flush();
    const el = lanesArea();
    fireEvent.pointerDown(el, touch(1, 100));
    fireEvent.pointerDown(el, touch(2, 200));
    fireEvent.pointerMove(el, touch(2, 400));
    fireEvent.pointerUp(el, touch(2, 400));
    fireEvent.pointerUp(el, touch(1, 100));
    await flush();
    expect(screen.getByText(/^Each day .* to .*; the share it answered then/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back to now" })).toBeInTheDocument();
    // Seven lanes still, all on the same clock window.
    expect(el.querySelectorAll("button.lan-dayrow")).toHaveLength(7);

    // Dragged back past the week, the stretches are read from further back.
    const calls = vi.mocked(api.lanDeviceSpans).mock.calls.length;
    for (let i = 0; i < 6; i++) {
      fireEvent.pointerDown(el, touch(1, 0));
      fireEvent.pointerMove(el, touch(1, 300));
      fireEvent.pointerUp(el, touch(1, 300));
    }
    await flush();
    const since = vi.mocked(api.lanDeviceSpans).mock.calls.slice(calls).at(-1)?.[1];
    expect(Date.parse(since ?? "")).toBeLessThan(NOW - 7 * DAY);

    for (let i = 0; i < 2; i++) {
      fireEvent.pointerDown(el, touch(1, 150));
      fireEvent.pointerUp(el, touch(1, 150));
    }
    expect(screen.queryByRole("button", { name: "Back to now" })).not.toBeInTheDocument();
    expect(screen.getByText(/^Each day midnight to midnight/)).toBeInTheDocument();
  });

  it("says a device watched for less than the range is counted since then", async () => {
    vi.mocked(api.lanDevices).mockResolvedValue(
      list([device({ created_at: iso(NOW - 9 * HOUR) }), TV]),
    );
    render(<HomeNetworkScreen />);
    await flush();
    expect(
      screen.getByText(/for Jeff's Pixel, since you started watching it\./),
    ).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: /Jeff's Pixel/ })[0] as HTMLElement);
    await flush();
    expect(screen.getByText("since you started watching it")).toBeInTheDocument();
    expect(screen.queryByText("this week")).not.toBeInTheDocument();
  });
});

describe("Watch a device", () => {
  it("lists who is on the Wi-Fi now and watches a picked one", async () => {
    const discover = vi.spyOn(api, "discoverLanDevices").mockResolvedValue({
      address: "192.168.1.10",
      gateway: "192.168.1.1",
      devices: [
        {
          ip: "192.168.1.1",
          mac: "a8:00:00:00:00:10",
          private: false,
          hostname: "router.lan",
          watched: null,
        },
        {
          ip: "192.168.1.54",
          mac: "6a:00:00:00:00:01",
          private: true,
          hostname: null,
          watched: "d1",
        },
        {
          ip: "192.168.1.33",
          mac: "a8:00:00:00:00:11",
          private: false,
          hostname: "chromecast",
          watched: null,
        },
        {
          ip: "192.168.1.61",
          mac: "6a:00:00:00:00:13",
          private: true,
          hostname: null,
          watched: null,
        },
      ],
    });
    const add = vi
      .spyOn(api, "addLanDevice")
      .mockResolvedValue(device({ id: "d9", name: "Kitchen TV" }));
    render(<HomeNetworkScreen />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Watch a device" }));
    await flush();
    expect(discover).toHaveBeenCalledTimes(1);
    const sheet = screen.getByRole("dialog");
    expect(within(sheet).getByText("This box")).toBeInTheDocument();
    expect(within(sheet).getByRole("button", { name: /The router/ })).toBeDisabled();
    expect(within(sheet).getByRole("button", { name: /Jeff's Pixel/ })).toBeDisabled();
    expect(
      within(sheet).getByRole("button", { name: /192\.168\.1\.61.*private address/ }),
    ).toBeEnabled();
    fireEvent.click(within(sheet).getByRole("button", { name: /chromecast/ }));
    // An always-on device starts at a minute; the name is required.
    expect(screen.getByRole("button", { name: "1 min", pressed: true })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start watching" }));
    expect(screen.getByText("Give it a name first.")).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("chromecast"), {
      target: { value: "Kitchen TV" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Start watching" }));
    await flush();
    expect(add).toHaveBeenCalledWith({
      name: "Kitchen TV",
      mac: "a8:00:00:00:00:11",
      offline_after_s: 60,
      notify_offline: true,
      notify_online: true,
    });
    await waitFor(() => expect(screen.getByText("Watching Kitchen TV")).toBeInTheDocument());
  });

  it("takes a typed MAC, and says when it isn't one", async () => {
    vi.spyOn(api, "discoverLanDevices").mockRejectedValue(
      new Error("The lanwatch sidecar didn't answer"),
    );
    const add = vi.spyOn(api, "addLanDevice").mockResolvedValue(device({ id: "d9" }));
    render(<HomeNetworkScreen />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Watch a device" }));
    await flush();
    expect(screen.getByText("The lanwatch sidecar didn't answer")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Type a MAC" }));
    const input = screen.getByRole("textbox", { name: "Wi-Fi address (MAC)" });
    fireEvent.change(input, { target: { value: "not a mac" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText(/That isn't a MAC/)).toBeInTheDocument();
    fireEvent.change(input, { target: { value: "6A-00-00-00-00-20" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    // A private address is most often a phone: five minutes.
    expect(screen.getByRole("button", { name: "5 min", pressed: true })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Name" }), {
      target: { value: "Quorra's phone" },
    });
    // Both ways start on; this one only says when it's back.
    expect(screen.getByRole("switch", { name: "Back on the Wi-Fi" })).toBeChecked();
    fireEvent.click(screen.getByRole("switch", { name: "Left the Wi-Fi" }));
    fireEvent.click(screen.getByRole("button", { name: "Start watching" }));
    await flush();
    expect(add).toHaveBeenCalledWith({
      name: "Quorra's phone",
      mac: "6a:00:00:00:00:20",
      offline_after_s: 300,
      notify_offline: false,
      notify_online: true,
    });
  });
});
