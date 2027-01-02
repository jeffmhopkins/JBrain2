import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type WidgetCardState, api } from "../api/client";
import { POLL_MS, STALE_MS, WidgetAskContext, WidgetFixContext } from "./WidgetCard";
import { OpenChatContext } from "./openChat";
import type { ViewPayload } from "./types";
import { resetLiveWidgets, runLiveWidget, seedLiveWidget } from "./views/liveWidget";
import { ToolView } from "./views/registry";

const NOW = new Date("2026-12-26T15:23:00");
const view = (data: Record<string, unknown>): ViewPayload =>
  ({ view: "widget_card", surface: "inline", refs: [], data }) as unknown as ViewPayload;

const payload = {
  session_id: "s1",
  widget_id: "w1",
  name: "airspace-sweep",
  image_id: "img-1",
  as_of: NOW.toISOString(),
  fetched_at: NOW.toISOString(),
  ran_at: NOW.toISOString(),
  error: null,
  controls: false,
};

function state(over: Partial<WidgetCardState> = {}): WidgetCardState {
  return {
    id: "w1",
    session_id: "s1",
    name: "airspace-sweep",
    approved: true,
    running: false,
    image_id: "img-1",
    as_of: NOW.toISOString(),
    fetched_at: NOW.toISOString(),
    ran_at: NOW.toISOString(),
    ok_at: NOW.toISOString(),
    error: null,
    controls: [],
    values: {},
    ask: null,
    ...over,
  };
}

const CONTROLS: WidgetCardState["controls"] = [
  {
    type: "number",
    name: "radius",
    label: "Radius",
    min: 10,
    max: 60,
    step: 5,
    unit: "nm",
    default: 30,
  },
  { type: "choice", name: "show", label: "Show", options: ["all", "low"], default: "all" },
  { type: "toggle", name: "labels", label: "Labels", default: true },
  { type: "text", name: "note", label: "Note", default: "" },
  { type: "button", label: "Zoom in", action: "zoom-in" },
  { type: "ask", label: "Ask Dave", message: "What is inside {radius} nm?" },
];

const clock = (at: Date) => at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true, now: NOW });
  resetLiveWidgets();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("widget_card", () => {
  it("names the widget by its title, not its slug", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ title: "Where's the ISS" }));
    render(<ToolView payload={view({ ...payload, title: "Where's the ISS" })} />);
    expect(screen.getByRole("button", { name: /Refresh Where's the ISS/ })).toBeTruthy();
  });

  it("shows the picture with the data's time in the corner chip", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state());
    render(<ToolView payload={view(payload)} />);
    const chip = screen.getByRole("button", { name: /Refresh Airspace sweep/ });
    expect(chip.textContent).toContain(clock(NOW));
    expect(screen.queryByRole("button", { name: /Controls/ })).toBeNull();
    expect(screen.queryByText(/Stale/)).toBeNull();
  });

  it("goes stale past 15 minutes: amber chip, gray picture, the data's time below", async () => {
    const old = new Date(NOW.getTime() - STALE_MS - 60_000);
    vi.spyOn(api, "widgetCard").mockResolvedValue(
      state({ as_of: old.toISOString(), fetched_at: old.toISOString() }),
    );
    const { container } = render(
      <ToolView payload={view({ ...payload, as_of: old.toISOString() })} />,
    );
    const chip = screen.getByRole("button", { name: /stale/ });
    expect(chip.className).toContain("stale");
    expect(chip.textContent).toContain("stale");
    expect(container.querySelector(".wg-card.stale")).toBeTruthy();
    expect(screen.getByText(`Stale · data as of ${clock(old)}`)).toBeTruthy();
  });

  it("falls back to when the box fetched it when as_of is not a time", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ as_of: "1767" }));
    render(<ToolView payload={view({ ...payload, as_of: "1767" })} />);
    expect(screen.getByRole("button", { name: /Refresh/ }).textContent).toContain(clock(NOW));
  });

  it("a tap refreshes in place, and taps while it runs join that one run", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state());
    let finish: (s: WidgetCardState) => void = () => {};
    const run = vi.spyOn(api, "runWidget").mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const { container } = render(<ToolView payload={view(payload)} />);
    await waitFor(() => expect(api.widgetCard).toHaveBeenCalled());
    const chip = screen.getByRole("button", { name: /Refresh Airspace sweep/ });
    fireEvent.click(chip);
    fireEvent.click(screen.getByRole("button", { name: /Refreshing/ }));
    fireEvent.click(screen.getByRole("button", { name: /Refreshing/ }));
    expect(run).toHaveBeenCalledTimes(1);
    expect(run).toHaveBeenCalledWith("w1", null);
    const later = new Date(NOW.getTime() + 60_000);
    await act(async () => finish(state({ image_id: "img-2", as_of: later.toISOString() })));
    const img = container.querySelector("img");
    expect(img?.getAttribute("src")).toContain("img-2");
    expect(screen.getByRole("button", { name: /Refresh/ }).textContent).toContain(clock(later));
  });

  it("an old turn's card shows the newest run, not the copy baked into its result", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ image_id: "img-9" }));
    const { container } = render(<ToolView payload={view(payload)} />);
    await waitFor(() =>
      expect(container.querySelector("img")?.getAttribute("src")).toContain("img-9"),
    );
  });

  it("a failed run says so plainly over the last good picture, the error behind Details", async () => {
    const error = "the code failed: TypeError: not enough arguments for format string (line 46)";
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ error }));
    const { container } = render(<ToolView payload={view(payload)} />);
    const alert = await screen.findByRole("alert");
    await waitFor(() =>
      expect(alert.textContent).toContain(
        `This version didn’t run. Showing the last good picture, from ${clock(NOW)}.`,
      ),
    );
    expect(alert.textContent).not.toContain("TypeError");
    expect(container.querySelector("img")?.getAttribute("src")).toContain("img-1");
    const details = within(alert).getByRole("button", { name: "Details" });
    expect(details.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(details);
    expect(alert.querySelector(".wg-err-text")?.textContent).toBe(error);
    fireEvent.click(within(alert).getByRole("button", { name: "Hide details" }));
    expect(alert.querySelector(".wg-err-text")).toBeNull();
  });

  it("dates the last good picture by its successful run when the data has no time", async () => {
    const good = new Date(NOW.getTime() - 30 * 60_000);
    vi.spyOn(api, "widgetCard").mockResolvedValue(
      state({
        as_of: "1767",
        fetched_at: null,
        ok_at: good.toISOString(),
        error: "the code failed: boom",
      }),
    );
    render(<ToolView payload={view({ ...payload, as_of: "1767", fetched_at: null })} />);
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain(
        `Showing the last good picture, from ${clock(good)}.`,
      ),
    );
  });

  it("with no good picture it says the widget didn't run", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(
      state({ image_id: null, error: "the site answered 503" }),
    );
    render(<ToolView payload={view({ ...payload, image_id: null })} />);
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("The widget didn’t run."),
    );
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByRole("alert").textContent).toContain("503");
  });

  it("a refused tap says why in the box's own words", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state());
    render(<ToolView payload={view(payload)} />);
    await waitFor(() => expect(api.widgetCard).toHaveBeenCalled());
    vi.spyOn(api, "runWidget").mockRejectedValue(new ApiError(409, "already running"));
    fireEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("already running"));
  });

  it("puts the time chip and Controls in a row under the picture, never on it", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ controls: CONTROLS }));
    const { container } = render(<ToolView payload={view({ ...payload, controls: true })} />);
    await screen.findByRole("button", { name: /Controls/ });
    const pic = container.querySelector(".wg-pic");
    const bar = container.querySelector(".wg-bar");
    expect(pic?.querySelector(".wg-chip")).toBeNull();
    expect(bar?.querySelectorAll(".wg-chip")).toHaveLength(2);
    expect(bar?.lastElementChild?.className).toContain("wg-time");
  });
});

describe("widget_card controls sheet", () => {
  async function openSheet(over: Partial<WidgetCardState> = {}) {
    vi.spyOn(api, "widgetCard").mockResolvedValue(
      state({
        controls: CONTROLS,
        values: { radius: 30, show: "all", labels: true, note: "" },
        ask: "What is inside 30 nm?",
        ...over,
      }),
    );
    const ask = vi.fn().mockResolvedValue(true);
    render(
      <WidgetAskContext.Provider value={ask}>
        <ToolView payload={view({ ...payload, controls: true })} />
      </WidgetAskContext.Provider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Controls/ }));
    return ask;
  }

  it("draws each input with 44px controls and a plain Refresh", async () => {
    await openSheet();
    expect(screen.getByRole("dialog", { name: "Airspace sweep" })).toBeTruthy();
    expect(screen.getByLabelText("Radius").textContent).toBe("30 nm");
    const show = screen.getByRole("group", { name: "Show" });
    expect(within(show).getByRole("button", { name: "all" }).getAttribute("aria-pressed")).toBe(
      "true",
    );
    expect(screen.getByRole("switch", { name: "Labels" }).getAttribute("aria-checked")).toBe(
      "true",
    );
    expect(screen.getByRole("button", { name: /^Refresh$/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Zoom in" })).toBeTruthy();
  });

  it("a button stores only the changed values, then runs with its action", async () => {
    await openSheet();
    const put = vi
      .spyOn(api, "setWidgetControls")
      .mockResolvedValue(state({ controls: CONTROLS, values: { radius: 35, show: "low" } }));
    const run = vi.spyOn(api, "runWidget").mockResolvedValue(state({ controls: CONTROLS }));
    fireEvent.click(screen.getByRole("button", { name: "More Radius" }));
    fireEvent.click(
      within(screen.getByRole("group", { name: "Show" })).getByRole("button", { name: "low" }),
    );
    fireEvent.click(screen.getByRole("switch", { name: "Labels" }));
    fireEvent.click(screen.getByRole("switch", { name: "Labels" }));
    expect(screen.getByRole("button", { name: /Apply and refresh/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("w1", "zoom-in"));
    expect(put).toHaveBeenCalledWith("w1", { radius: 35, show: "low" });
  });

  it("an unchanged Refresh runs without storing anything", async () => {
    await openSheet();
    const put = vi.spyOn(api, "setWidgetControls");
    const run = vi.spyOn(api, "runWidget").mockResolvedValue(state());
    fireEvent.click(screen.getByRole("button", { name: /Refresh$/ }));
    await waitFor(() => expect(run).toHaveBeenCalledWith("w1", null));
    expect(put).not.toHaveBeenCalled();
  });

  it("the stepper stops at the ends of its range", async () => {
    await openSheet({ values: { radius: 60, show: "all", labels: true, note: "" } });
    expect(screen.getByRole("button", { name: "More Radius" }).hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Less Radius" }));
    expect(screen.getByLabelText("Radius").textContent).toBe("55 nm");
  });

  it("a refused value keeps the sheet open with the server's reason", async () => {
    await openSheet();
    vi.spyOn(api, "setWidgetControls").mockRejectedValue(new ApiError(422, "note must be 1 to 60"));
    const run = vi.spyOn(api, "runWidget");
    fireEvent.change(screen.getByRole("textbox", { name: "Note" }), { target: { value: "hi" } });
    fireEvent.click(screen.getByRole("button", { name: /Apply and refresh/ }));
    await waitFor(() =>
      expect(screen.getAllByRole("alert")[0]?.textContent).toBe("note must be 1 to 60"),
    );
    expect(run).not.toHaveBeenCalled();
  });

  it("Ask Dave shows the filled message word for word and Send posts exactly it", async () => {
    const ask = await openSheet();
    vi.spyOn(api, "setWidgetControls").mockResolvedValue(
      state({ controls: CONTROLS, values: { radius: 35 }, ask: "What is inside 35 nm?" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "More Radius" }));
    fireEvent.click(screen.getByRole("button", { name: "Ask Dave" }));
    expect(await screen.findByRole("dialog", { name: "Send this to Dave?" })).toBeTruthy();
    expect(screen.getByText("Written when the widget was saved, filled with your settings:"));
    expect(screen.getByText("What is inside 35 nm?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith("What is inside 35 nm?", "w1"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("Cancel posts nothing; a busy chat says to send it later", async () => {
    const ask = await openSheet();
    fireEvent.click(screen.getByRole("button", { name: "Ask Dave" }));
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(ask).not.toHaveBeenCalled();
    ask.mockResolvedValue(false);
    fireEvent.click(await screen.findByRole("button", { name: /Controls/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Ask Dave" }));
    fireEvent.click(await screen.findByRole("button", { name: "Send" }));
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain("Dave is answering"),
    );
  });
});

describe("widget_card, W2 review", () => {
  it("falls back to when it last ran, so a sourceless widget still goes stale", async () => {
    const old = new Date(NOW.getTime() - STALE_MS - 60_000);
    const bare = { as_of: null, fetched_at: null, ran_at: old.toISOString() };
    vi.spyOn(api, "widgetCard").mockResolvedValue(state(bare));
    render(<ToolView payload={view({ ...payload, ...bare })} />);
    const chip = await screen.findByRole("button", { name: /stale/ });
    expect(chip.textContent).toContain("stale");
    expect(screen.getByText(`Stale · data as of ${clock(old)}`)).toBeTruthy();
  });

  it("polls while a run it didn't start is going, then shows its picture", async () => {
    const card = vi
      .spyOn(api, "widgetCard")
      .mockResolvedValueOnce(state({ running: true }))
      .mockResolvedValueOnce(state({ running: true }))
      .mockResolvedValue(state({ running: false, image_id: "img-3" }));
    const { container } = render(<ToolView payload={view(payload)} />);
    await waitFor(() => expect(card).toHaveBeenCalledTimes(1));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    });
    await waitFor(() =>
      expect(container.querySelector("img")?.getAttribute("src")).toContain("img-3"),
    );
    const calls = card.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    });
    expect(card.mock.calls.length).toBe(calls);
  });

  it("a different tap while one runs waits and runs once next; a repeat joins", async () => {
    seedLiveWidget("w1", state());
    const finish: ((s: WidgetCardState) => void)[] = [];
    const run = vi.spyOn(api, "runWidget").mockImplementation(
      () =>
        new Promise((resolve) => {
          finish.push(resolve);
        }),
    );
    const first = runLiveWidget("w1", null);
    void runLiveWidget("w1", null);
    const zoom = runLiveWidget("w1", "zoom-in");
    const out = runLiveWidget("w1", "zoom-out");
    expect(run).toHaveBeenCalledTimes(1);
    await act(async () => {
      finish[0]?.(state());
      await first;
    });
    // The newest different tap took the waiting place; both its callers wait on that one run.
    expect(run).toHaveBeenCalledTimes(2);
    expect(run).toHaveBeenLastCalledWith("w1", "zoom-out");
    await act(async () => {
      finish[1]?.(state());
      await Promise.all([zoom, out]);
    });
    expect(run).toHaveBeenCalledTimes(2);
  });

  it("values stored since the run began make a refresh a new run, not a join", async () => {
    seedLiveWidget("w1", state({ values: { radius: 30 } }));
    const finish: ((s: WidgetCardState) => void)[] = [];
    const run = vi.spyOn(api, "runWidget").mockImplementation(
      () =>
        new Promise((resolve) => {
          finish.push(resolve);
        }),
    );
    vi.spyOn(api, "setWidgetControls").mockResolvedValue(state({ values: { radius: 35 } }));
    const first = runLiveWidget("w1", null);
    const { setLiveValues } = await import("./views/liveWidget");
    await setLiveValues("w1", { radius: 35 });
    const again = runLiveWidget("w1", null);
    await act(async () => {
      finish[0]?.(state({ values: { radius: 35 } }));
      await first;
    });
    expect(run).toHaveBeenCalledTimes(2);
    await act(async () => {
      finish[1]?.(state({ values: { radius: 35 } }));
      await again;
    });
  });
});

describe("widget_card, its watch (W3)", () => {
  const watch = (over: Partial<NonNullable<WidgetCardState["watch"]>> = {}) => ({
    id: "wa1",
    state: "watching" as const,
    every_seconds: 120,
    expires_at: new Date(NOW.getTime() + 2 * 3600_000).toISOString(),
    pushes_today: 1,
    wakes_today: 1,
    ...over,
  });

  it("shows the watch line under the card and in its sheet", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ watch: watch(), controls: CONTROLS }));
    render(<ToolView payload={view(payload)} />);
    const until = clock(new Date(NOW.getTime() + 2 * 3600_000));
    const line = `Watching every 2 min until ${until} · 1 push, 1 wake today`;
    expect(await screen.findByText(line)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Controls/ }));
    expect(screen.getAllByText(line)).toHaveLength(2);
  });

  it("puts the watch line on the chips' row, between Controls and the time chip", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ watch: watch(), controls: CONTROLS }));
    const { container } = render(<ToolView payload={view(payload)} />);
    await screen.findByRole("button", { name: /Controls/ });
    const bar = container.querySelector(".wg-bar");
    const kids = Array.from(bar?.children ?? []).map((el) => el.className);
    expect(kids).toEqual(["wg-chip", "wg-watch", expect.stringContaining("wg-time")]);
    // The full line rides its title, since a narrow phone truncates it.
    expect(bar?.querySelector(".wg-watch")?.getAttribute("title")).toMatch(/^Watching every/);
    expect(container.querySelectorAll(".wg-watch")).toHaveLength(1);
  });

  it("a paused or asking watch says so", async () => {
    const { watchLine } = await import("./WidgetCard");
    expect(watchLine(watch({ state: "paused" }))).toMatch(/^Watch paused · until /);
    expect(watchLine(watch({ state: "asking", every_seconds: 60 }))).toBe(
      "Watch waits for your OK · every minute",
    );
    expect(watchLine(watch({ every_seconds: 90, pushes_today: 3, wakes_today: 0 }))).toMatch(
      /every 90 s until .* · 3 pushes today$/,
    );
  });

  it("a watched card goes stale after twice its cadence, not fifteen minutes", async () => {
    const old = new Date(NOW.getTime() - 5 * 60_000);
    vi.spyOn(api, "widgetCard").mockResolvedValue(
      state({ as_of: old.toISOString(), fetched_at: old.toISOString(), watch: watch() }),
    );
    render(<ToolView payload={view({ ...payload, as_of: old.toISOString() })} />);
    expect(await screen.findByRole("button", { name: /stale/ })).toBeTruthy();
  });

  it("pings the box while the card is on screen, at most once every few minutes", async () => {
    const observers: ((entries: { isIntersecting: boolean }[]) => void)[] = [];
    class FakeObserver {
      constructor(cb: (entries: { isIntersecting: boolean }[]) => void) {
        observers.push(cb);
      }
      observe(): void {}
      disconnect(): void {}
    }
    vi.stubGlobal("IntersectionObserver", FakeObserver);
    vi.spyOn(api, "widgetCard").mockResolvedValue(state());
    const viewed = vi.spyOn(api, "widgetViewed").mockResolvedValue(state({ image_id: "img-2" }));
    render(<ToolView payload={view(payload)} />);
    await waitFor(() => expect(observers.length).toBeGreaterThan(0));
    act(() => observers[0]?.([{ isIntersecting: true }]));
    await waitFor(() => expect(viewed).toHaveBeenCalledTimes(1));
    // The picture a watch run left undrawn comes back with the ping.
    await waitFor(() => expect(screen.getByRole("img").getAttribute("src")).toContain("img-2"));
    act(() => observers[0]?.([{ isIntersecting: true }]));
    expect(viewed).toHaveBeenCalledTimes(1);
    const { VIEW_PING_MS } = await import("./views/liveWidget");
    await act(async () => {
      vi.advanceTimersByTime(VIEW_PING_MS + 1000);
    });
    await waitFor(() => expect(viewed).toHaveBeenCalledTimes(2));
    vi.unstubAllGlobals();
  });

  it("skips pings while the tab is hidden and fetches a watched card on its cadence", async () => {
    const observers: ((entries: { isIntersecting: boolean }[]) => void)[] = [];
    class FakeObserver {
      constructor(cb: (entries: { isIntersecting: boolean }[]) => void) {
        observers.push(cb);
      }
      observe(): void {}
      disconnect(): void {}
    }
    vi.stubGlobal("IntersectionObserver", FakeObserver);
    let hidden = true;
    const vis = vi
      .spyOn(document, "visibilityState", "get")
      .mockImplementation(() => (hidden ? "hidden" : "visible"));
    const card = vi
      .spyOn(api, "widgetCard")
      .mockResolvedValue(state({ watch: watch({ every_seconds: 120 }) }));
    const viewed = vi.spyOn(api, "widgetViewed").mockResolvedValue(state({ watch: watch() }));
    render(<ToolView payload={view(payload)} />);
    await waitFor(() => expect(observers.length).toBeGreaterThan(0));
    const cb = observers[observers.length - 1];
    act(() => cb?.([{ isIntersecting: true }]));
    expect(viewed).not.toHaveBeenCalled();
    const before = card.mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(121_000);
    });
    // Hidden: no fetch on the cadence either.
    expect(card.mock.calls.length).toBe(before);
    hidden = false;
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await waitFor(() => expect(viewed).toHaveBeenCalledTimes(1));
    await act(async () => {
      vi.advanceTimersByTime(121_000);
    });
    await waitFor(() => expect(card.mock.calls.length).toBeGreaterThan(before));
    vis.mockRestore();
    vi.unstubAllGlobals();
  });

  it("a failed ping is quiet", async () => {
    const { viewedLiveWidget } = await import("./views/liveWidget");
    vi.spyOn(api, "widgetViewed").mockRejectedValue(new Error("offline"));
    await viewedLiveWidget("w1");
  });
});

describe("widget_card, its research helper (W2c)", () => {
  const helper = {
    brief: "Today's top stories about NVDA",
    name: "outlook.json",
    produced_at: NOW.toISOString(),
    tried_at: NOW.toISOString(),
    stale: false,
    hosts: ["reuters.com", "cnbc.com"],
    error: null,
    session_id: "helper-chat",
    running: false,
    shape: "headline: text, 100 characters at most; stance: one of up, down, mixed",
    mode: "agent" as const,
    queries: ["NVDA premarket news"],
    rows: 5,
    max_age_h: 24,
    items: 3,
  };
  const schedule = {
    words: "weekdays at 7:00 AM",
    freq: "weekdays" as const,
    times: ["07:00"],
    days: [],
    tz: "America/Los_Angeles",
    next_run_at: new Date("2026-12-27T07:00:00").toISOString(),
    failures: 0,
  };

  async function openHelper(over: Partial<typeof helper> = {}) {
    vi.spyOn(api, "widgetCard").mockResolvedValue(
      state({ helper: { ...helper, ...over }, schedule }),
    );
    const runs = vi.spyOn(api, "widgetResearchRuns").mockResolvedValue([
      {
        run_id: "r1",
        started_at: NOW.toISOString(),
        ended_at: NOW.toISOString(),
        status: "done",
        stop_reason: "end_turn",
        steps: 6,
      },
    ]);
    const open = vi.fn();
    render(
      <OpenChatContext.Provider value={{ open, has: () => true }}>
        <ToolView payload={view(payload)} />
      </OpenChatContext.Provider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Its research helper/ }));
    return { open, runs };
  }

  function renderWithChat() {
    const open = vi.fn();
    render(
      <OpenChatContext.Provider value={{ open, has: () => true }}>
        <ToolView payload={view(payload)} />
      </OpenChatContext.Provider>,
    );
    return open;
  }

  it("refresh redraws from the sources, then starts the helper and offers to watch it live", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ helper }));
    const run = vi.spyOn(api, "runWidget").mockResolvedValue(state({ helper }));
    const update = vi
      .spyOn(api, "updateWidgetResearch")
      .mockResolvedValue(state({ helper: { ...helper, running: true } }));
    const open = renderWithChat();
    fireEvent.click(await screen.findByRole("button", { name: /^Refresh / }));
    await waitFor(() => expect(update).toHaveBeenCalledWith("w1"));
    expect(run).toHaveBeenCalledBefore(update);
    fireEvent.click(await screen.findByRole("button", { name: "Watch it live" }));
    expect(open).toHaveBeenCalledWith("helper-chat");
  });

  it("refresh still redraws when the helper can't rerun, and says why in a few words", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ helper }));
    const run = vi.spyOn(api, "runWidget").mockResolvedValue(state({ helper }));
    vi.spyOn(api, "updateWidgetResearch").mockRejectedValue(
      new ApiError(409, "its helper ran in the last 15 minutes"),
    );
    renderWithChat();
    fireEvent.click(await screen.findByRole("button", { name: /^Refresh / }));
    expect(
      await screen.findByText("Research not rerun: its helper ran in the last 15 minutes."),
    ).toBeTruthy();
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("a refresh while the helper researches only reads the card again", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ helper: { ...helper, running: true } }));
    const run = vi.spyOn(api, "runWidget");
    const update = vi.spyOn(api, "updateWidgetResearch");
    renderWithChat();
    fireEvent.click(await screen.findByRole("button", { name: /^Refresh / }));
    await waitFor(() => expect(api.widgetCard).toHaveBeenCalledTimes(2));
    expect(run).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it("a widget with no helper refreshes from its sources only", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state());
    vi.spyOn(api, "runWidget").mockResolvedValue(state());
    const update = vi.spyOn(api, "updateWidgetResearch");
    renderWithChat();
    fireEvent.click(await screen.findByRole("button", { name: /^Refresh / }));
    await waitFor(() => expect(api.runWidget).toHaveBeenCalled());
    expect(update).not.toHaveBeenCalled();
  });

  it("puts a research chip in the bottom row with the result's time", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ helper }));
    render(<ToolView payload={view(payload)} />);
    const chip = await screen.findByRole("button", { name: /Its research helper/ });
    expect(chip.textContent).toBe(`research ${clock(NOW)}`);
    expect(chip.closest(".wg-bar")).toBeTruthy();
  });

  it("reads stale, researching, and a failed run in the box's words", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(
      state({ helper: { ...helper, stale: true, error: "no pages found" } }),
    );
    render(<ToolView payload={view(payload)} />);
    const chip = await screen.findByRole("button", { name: /Its research helper/ });
    expect(chip.textContent).toBe("research · stale");
    expect(chip.className).toContain("stale");
    expect(
      screen.getByText(
        /Research didn’t finish \(no pages found\)\. Showing the last result, Today/,
      ),
    ).toBeTruthy();
  });

  it("the Helper tab shows what it looks for, when it runs, and its last and next run", async () => {
    await openHelper();
    expect(screen.getByRole("tab", { name: "✦ Helper" }).getAttribute("aria-selected")).toBe(
      "true",
    );
    expect(screen.getByText("Today's top stories about NVDA")).toBeTruthy();
    expect(screen.getByText(/Starts from “NVDA premarket news”/)).toBeTruthy();
    expect(screen.getByText("weekdays at 7:00 AM")).toBeTruthy();
    expect(screen.getByText("3 rows · reuters.com, cnbc.com")).toBeTruthy();
    expect(screen.getByText(/^Tomorrow /)).toBeTruthy();
  });

  it("Watch it work and each past run open the helper's own chat", async () => {
    const { open } = await openHelper();
    fireEvent.click(screen.getByRole("button", { name: "Watch it work" }));
    expect(open).toHaveBeenCalledWith("helper-chat");
    fireEvent.click(await screen.findByRole("button", { name: /done · 6 steps/ }));
    expect(open).toHaveBeenCalledTimes(2);
  });

  it("Update now starts it, and a refusal shows the box's reason", async () => {
    await openHelper();
    const update = vi
      .spyOn(api, "updateWidgetResearch")
      .mockRejectedValueOnce(new ApiError(409, "its helper ran in the last 15 minutes"))
      .mockResolvedValueOnce(state({ helper: { ...helper, running: true }, schedule }));
    fireEvent.click(screen.getByRole("button", { name: "Update now" }));
    expect(
      (await screen.findAllByText("its helper ran in the last 15 minutes")).length,
    ).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Update now" }));
    await waitFor(() => expect(update).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Researching now")).toBeTruthy();
  });

  it("Remove helper asks once, then removes it", async () => {
    await openHelper();
    const remove = vi.spyOn(api, "removeWidgetResearch").mockResolvedValue(state({ schedule }));
    fireEvent.click(screen.getByRole("button", { name: "Remove helper" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remove it and its runs" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("w1"));
  });

  it("the schedule editor saves the owner's days and times", async () => {
    await openHelper();
    const put = vi.spyOn(api, "setWidgetSchedule").mockResolvedValue(state({ helper, schedule }));
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Weekly" }));
    fireEvent.click(screen.getByLabelText("Thu"));
    fireEvent.click(screen.getByRole("button", { name: "Add a time" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith("w1", {
        freq: "weekly",
        times: ["07:00", "12:00"],
        days: [1, 4],
        until: null,
      }),
    );
    expect(await screen.findByText("weekdays at 7:00 AM")).toBeTruthy();
  });

  it("every few hours keeps one start time, a spacing and a last day", async () => {
    await openHelper();
    const put = vi.spyOn(api, "setWidgetSchedule").mockResolvedValue(state({ helper, schedule }));
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Add a time" }));
    fireEvent.click(screen.getByRole("button", { name: "Every few hours" }));
    // One time only: the first run's, and no way to add more.
    expect(screen.getByLabelText("Starting")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add a time" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Starting"), { target: { value: "03:00" } });
    fireEvent.change(screen.getByLabelText("Every"), { target: { value: "6" } });
    fireEvent.change(screen.getByLabelText("Until"), { target: { value: "2027-01-12" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith("w1", {
        freq: "hours",
        times: ["03:00"],
        days: [],
        until: "2027-01-12",
        every: 6,
      }),
    );
  });
});

describe("widget_card, after Remove helper", () => {
  it("the sheet falls back to its controls instead of going blank", async () => {
    const helped = state({
      approved: true,
      helper: {
        brief: "news",
        name: "outlook.json",
        produced_at: null,
        tried_at: null,
        stale: true,
        hosts: [],
        error: null,
        session_id: null,
        running: false,
        shape: "h: text",
        mode: "agent",
        queries: [],
        rows: 1,
        max_age_h: 24,
        items: 0,
      },
    });
    vi.spyOn(api, "widgetCard").mockResolvedValue(helped);
    vi.spyOn(api, "widgetResearchRuns").mockResolvedValue([]);
    vi.spyOn(api, "removeWidgetResearch").mockResolvedValue(state({ approved: true }));
    render(<ToolView payload={view(payload)} />);
    fireEvent.click(await screen.findByRole("button", { name: /Its research helper/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remove helper" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove it and its runs" }));
    expect(await screen.findByRole("button", { name: /^Refresh$/ })).toBeTruthy();
    expect(screen.queryByRole("tab")).toBeNull();
  });

  it("offers Ask Dave to fix it on a failed card, by its slug", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(
      state({ error: "source near.json answered 404" }),
    );
    const fix = vi.fn().mockResolvedValue(true);
    render(
      <WidgetFixContext.Provider value={fix}>
        <ToolView payload={view({ ...payload, error: "source near.json answered 404" })} />
      </WidgetFixContext.Provider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Ask Dave to fix it" }));
    expect(fix).toHaveBeenCalledWith("airspace-sweep");
  });

  it("puts the code back on Undo after Dave changed it, then runs it", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ undo_at: NOW.toISOString() }));
    const undo = vi.spyOn(api, "undoWidgetCode").mockResolvedValue(state({ undo_at: null }));
    const run = vi.spyOn(api, "runWidget").mockResolvedValue(state());
    render(<ToolView payload={view(payload)} />);
    expect(await screen.findByText(/Dave changed the code/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(undo).toHaveBeenCalledWith("w1"));
    await waitFor(() => expect(run).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByText(/Dave changed the code/)).toBeNull());
  });

  it("opens the big view Dave drew for it", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state({ big_view_id: "img-big" }));
    render(<ToolView payload={view(payload)} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open the big view" }));
    const big = await screen.findByAltText(/the big view/);
    expect(big.getAttribute("src")).toContain("img-big");
  });

  it("offers no big view when there is none", async () => {
    vi.spyOn(api, "widgetCard").mockResolvedValue(state());
    render(<ToolView payload={view(payload)} />);
    expect(await screen.findByRole("button", { name: /Open / })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open the big view" })).toBeNull();
  });
});
