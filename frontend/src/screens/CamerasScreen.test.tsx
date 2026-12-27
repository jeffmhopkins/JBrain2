import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  type CameraActivity,
  type CameraStatus,
  type CastTv,
  type DetectionSettings,
  type MotionEvent,
  api,
} from "../api/client";
import { clearLastValues, readLastValue, setLastValueOwner, writeLastValue } from "../lastValue";
import { CamerasScreen, keptCameras } from "./CamerasScreen";

function cam(over: Partial<CameraStatus> = {}): CameraStatus {
  return {
    id: "porch",
    name: "Porch",
    online: true,
    detail: "",
    pan_pct: 48,
    tilt_pct: 40,
    view: null,
    watch_view: "Gate",
    ...over,
  };
}

function act1(over: Partial<CameraActivity> = {}): CameraActivity {
  return {
    id: "a1",
    camera_id: "porch",
    camera_name: "Porch",
    kind: "look",
    action: "",
    actor: "jerv",
    session_id: "s1",
    session_title: "Anyone at the door?",
    task_id: null,
    task_name: null,
    from_pan: null,
    from_tilt: null,
    to_pan: null,
    to_tilt: null,
    view_name: null,
    image_id: "img1",
    ok: true,
    detail: "",
    created_at: new Date(Date.now() - 4 * 60_000).toISOString(),
    ...over,
  };
}

const TWO = [cam(), cam({ id: "living", name: "Living room", pan_pct: 40, tilt_pct: 30 })];
const ROWS = [
  act1(),
  act1({
    id: "a2",
    camera_id: "living",
    camera_name: "Living room",
    actor: "task",
    session_id: null,
    session_title: null,
    task_id: "t1",
    task_name: "Pet check",
  }),
  act1({
    id: "a3",
    kind: "move",
    action: "view",
    actor: "owner",
    session_id: null,
    session_title: null,
    view_name: "Gate",
    image_id: null,
  }),
];
const VIEWS = [
  { id: "v1", camera_id: "porch", name: "Gate", pan_pct: 46, tilt_pct: 20, is_watch: true },
  { id: "v2", camera_id: "porch", name: "Driveway", pan_pct: 92, tilt_pct: 45, is_watch: false },
];

const DETECT: DetectionSettings = {
  enabled: true,
  sensitivity: 50,
  quiet_hours: null,
  quiet_mode: "jerv_decides",
  repeat_s: 300,
  daily_wake_cap: 20,
  retention_days: 7,
  keep_dropped_stills: true,
  history_days: 30,
  return_after_s: 120,
  detector: true,
  packages: {
    enabled: false,
    view_id: null,
    zone_id: null,
    gone_after_s: 60,
    still_out_after_h: null,
    tell_taken: false,
  },
  cast_live: false,
  cast_tvs: [],
};

function ev(over: Partial<MotionEvent> = {}): MotionEvent {
  return {
    id: "e1",
    camera_id: "porch",
    camera_name: "Porch",
    source: "detector",
    outcome: "wake",
    reason: "",
    zone_id: "z1",
    zone_name: "Path & gate",
    classes: ["person"],
    confidence: 0.9,
    box: null,
    quiet: false,
    image_id: null,
    alert_state: "sent",
    alert_session_id: "s-alerts",
    jerv_said: "",
    created_at: new Date(Date.now() - 2 * 60_000).toISOString(),
    ...over,
  };
}

async function flush() {
  await act(async () => {
    for (let i = 0; i < 6; i++) await Promise.resolve();
  });
}

function renderScreen() {
  const props = { onOpenSession: vi.fn(), onOpenTasks: vi.fn(), onOpenSettings: vi.fn() };
  render(<CamerasScreen {...props} />);
  return props;
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  URL.createObjectURL = vi.fn(() => `blob:still-${Math.random()}`);
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(api, "camerasStatus").mockResolvedValue(TWO);
  vi.spyOn(api, "cameraActivity").mockResolvedValue(ROWS);
  vi.spyOn(api, "cameraStill").mockResolvedValue(new Blob(["jpeg"], { type: "image/jpeg" }));
  vi.spyOn(api, "cameraViews").mockResolvedValue(VIEWS);
  vi.spyOn(api, "cameraLiveCasts").mockResolvedValue([]);
  // Motion is off on both until a test says otherwise, so the wall reads as it did before it.
  vi.spyOn(api, "motionSettings").mockImplementation(async (id) => ({
    camera_id: id,
    settings: { ...DETECT, enabled: false },
    has_webhook: false,
    detector_ready: true,
  }));
  vi.spyOn(api, "motionEvents").mockResolvedValue([]);
  vi.spyOn(api, "motionCounts").mockResolvedValue({ timezone: "UTC", days: [] });
  vi.spyOn(api, "doorState").mockResolvedValue({
    waiting: false,
    answers_in_s: null,
    talk_id: null,
  });
  vi.spyOn(api, "doorTalks").mockResolvedValue([]);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("the wall", () => {
  it("shows each camera's still, where it points and the newest thing done with it", async () => {
    renderScreen();
    const porch = await screen.findByRole("region", { name: "Porch" });
    await waitFor(() => expect(within(porch).getByAltText("Porch, latest still")).toBeTruthy());
    expect(within(porch).getByText("pan 48 · tilt 40")).toBeTruthy();
    expect(within(porch).getByText("now")).toBeTruthy();
    expect(within(porch).getByText(/jerv looked .* “Anyone at the door\?”/)).toBeTruthy();
    const living = screen.getByRole("region", { name: "Living room" });
    expect(within(living).getByText(/Pet check task looked/)).toBeTruthy();
    expect(api.cameraStill).toHaveBeenCalledWith("porch", expect.any(AbortSignal));
    expect(api.cameraStill).toHaveBeenCalledWith("living", expect.any(AbortSignal));
  });

  it("puts up the last visit's wall before the box answers, still checking each camera", async () => {
    setLastValueOwner("owner-1");
    writeLastValue("cameras.status", [cam({ id: "porch", name: "Porch", online: false })]);
    vi.spyOn(api, "camerasStatus").mockImplementation(() => new Promise(() => {}));
    try {
      renderScreen();
      const porch = screen.getByRole("region", { name: "Porch" });
      // An old "not answering" is not today's: the dot says it is being checked.
      expect(within(porch).getByRole("img", { name: "checking" })).toBeTruthy();
      expect(within(porch).queryByText(/Not answering/)).toBeNull();
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });

  it("still says checking, not online, when the first read fails", async () => {
    setLastValueOwner("owner-1");
    writeLastValue("cameras.status", [cam({ id: "porch", name: "Porch", online: true })]);
    vi.mocked(api.camerasStatus).mockRejectedValue(new Error("box away"));
    try {
      renderScreen();
      await flush();
      const porch = screen.getByRole("region", { name: "Porch" });
      expect(within(porch).getByRole("img", { name: "checking" })).toBeTruthy();
      expect(within(porch).queryByRole("img", { name: "online" })).toBeNull();
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });

  it("keeps a move made on the kept wall when the older read lands", async () => {
    setLastValueOwner("owner-1");
    writeLastValue("cameras.status", [
      cam({ view: "Driveway", pan_pct: 92, tilt_pct: 45 }),
      { ...(TWO[1] as CameraStatus), watch_view: null },
    ]);
    let answer: (c: CameraStatus[]) => void = () => {};
    vi.mocked(api.camerasStatus)
      .mockImplementationOnce(
        () =>
          new Promise((r) => {
            answer = r;
          }),
      )
      .mockResolvedValue([
        cam({ view: "Gate", pan_pct: 46, tilt_pct: 20 }),
        TWO[1] as CameraStatus,
      ]);
    vi.mocked(api.motionSettings).mockImplementation(async (id) => ({
      camera_id: id,
      settings: DETECT,
      has_webhook: false,
      detector_ready: true,
    }));
    vi.spyOn(api, "moveCamera").mockResolvedValue({
      ok: true,
      detail: "",
      pan_pct: 46,
      tilt_pct: 20,
      view: "Gate",
    });
    try {
      renderScreen();
      const porch = screen.getByRole("region", { name: "Porch" });
      fireEvent.click(await within(porch).findByRole("button", { name: "Go back now" }));
      await flush();

      // The read asked for before the move answers with the old aim.
      await act(async () => answer([cam({ view: "Driveway", pan_pct: 92, tilt_pct: 45 })]));
      await flush();

      expect(within(porch).getByText("pan 46 · tilt 20")).toBeTruthy();
      // The retired read is asked again, and its answer is what says the camera is up.
      expect(api.camerasStatus).toHaveBeenCalledTimes(2);
      expect(within(porch).getByRole("img", { name: "online" })).toBeTruthy();
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });

  it("looks again on a tap, and refreshes the stills while the wall is up", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    await flush();
    const before = vi.mocked(api.cameraStill).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Look again through Porch" }));
    await flush();
    expect(vi.mocked(api.cameraStill).mock.calls.length).toBe(before + 1);
    await act(async () => {
      vi.advanceTimersByTime(15_000);
    });
    await flush();
    expect(vi.mocked(api.cameraStill).mock.calls.length).toBeGreaterThanOrEqual(before + 3);
  });

  function stillsOf(id: string): number {
    return vi.mocked(api.cameraStill).mock.calls.filter((c) => c[0] === id).length;
  }

  async function wait15s() {
    await act(async () => {
      vi.advanceTimersByTime(15_000);
    });
    await flush();
  }

  it("stops refreshing the wall under the Aim sheet", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Aim Porch" }));
    await screen.findByRole("dialog");
    await flush();
    // The sheet reads its own camera fast; the other card is the wall's alone.
    const before = stillsOf("living");
    await wait15s();
    expect(stillsOf("living")).toBe(before);
  });

  it("stops refreshing the wall on the Activity tab", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: /^Activity/ }));
    await flush();
    const before = vi.mocked(api.cameraStill).mock.calls.length;
    await wait15s();
    expect(vi.mocked(api.cameraStill).mock.calls.length).toBe(before);
  });

  it("stops refreshing the wall with the app in the background", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    await flush();
    const state = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    const before = vi.mocked(api.cameraStill).mock.calls.length;
    await wait15s();
    expect(vi.mocked(api.cameraStill).mock.calls.length).toBe(before);
    state.mockRestore();
  });

  it("revokes a still's URL when the next one replaces it, and all of them on leaving", async () => {
    const { unmount } = render(
      <CamerasScreen onOpenSession={vi.fn()} onOpenTasks={vi.fn()} onOpenSettings={vi.fn()} />,
    );
    const porch = await screen.findByRole("region", { name: "Porch" });
    const first = (await within(porch).findByAltText("Porch, latest still")) as HTMLImageElement;
    const firstUrl = first.getAttribute("src");
    expect(URL.revokeObjectURL).not.toHaveBeenCalledWith(firstUrl);
    fireEvent.click(screen.getByRole("button", { name: "Look again through Porch" }));
    await flush();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith(firstUrl);
    const minted = vi.mocked(URL.createObjectURL).mock.results.map((r) => r.value as string);
    unmount();
    const revoked = vi.mocked(URL.revokeObjectURL).mock.calls.map((c) => c[0]);
    for (const u of minted) expect(revoked).toContain(u);
  });

  it("aborts a still still out on leaving, and mints no URL if it lands anyway", async () => {
    let land: (b: Blob) => void = () => {};
    let signal: AbortSignal | undefined;
    vi.mocked(api.cameraStill).mockImplementation((_id, s) => {
      signal = s;
      return new Promise<Blob>((resolve) => {
        land = resolve;
      });
    });
    const { unmount } = render(
      <CamerasScreen onOpenSession={vi.fn()} onOpenTasks={vi.fn()} onOpenSettings={vi.fn()} />,
    );
    await screen.findByRole("region", { name: "Porch" });
    await flush();
    unmount();
    expect(signal?.aborted).toBe(true);
    land(new Blob(["late"], { type: "image/jpeg" }));
    await flush();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("says a camera that doesn't answer is not answering", async () => {
    vi.mocked(api.camerasStatus).mockResolvedValue([
      cam({ online: false, detail: "timed out", pan_pct: null, tilt_pct: null }),
    ]);
    vi.mocked(api.cameraStill).mockRejectedValue(new Error("Porch: timed out"));
    renderScreen();
    expect(await screen.findByText(/Not answering · Porch: timed out/)).toBeTruthy();
    expect(screen.getByText("No picture")).toBeTruthy();
    expect(screen.getByRole("img", { name: "not answering" })).toBeTruthy();
  });

  it("points at Settings with no cameras, and from under the wall", async () => {
    vi.mocked(api.camerasStatus).mockResolvedValue([]);
    const props = renderScreen();
    expect(await screen.findByText("No cameras yet")).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", {
        name: "Add or change a camera in Device settings → Cameras",
      }),
    );
    expect(props.onOpenSettings).toHaveBeenCalled();
  });

  it("says when the cameras can't be read", async () => {
    vi.mocked(api.camerasStatus).mockRejectedValue(new Error("boom"));
    renderScreen();
    expect(await screen.findByText("Couldn't read the cameras")).toBeTruthy();
  });

  it("refreshes everything from the refresh button, asking for a fresh probe", async () => {
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: "Refresh all" }));
    await flush();
    expect(api.camerasStatus).toHaveBeenCalledWith(true);
  });
});

describe("activity", () => {
  async function openActivity() {
    const props = renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: /^Activity/ }));
    await screen.findByText("Today");
    return props;
  }

  it("lists looks and moves, and a row opens its chat or its task", async () => {
    const props = await openActivity();
    expect(screen.getByText("Moved")).toBeTruthy();
    expect(screen.getByText("Porch to Gate")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Looked · Porch/ }));
    expect(props.onOpenSession).toHaveBeenCalledWith("s1");
    fireEvent.click(screen.getByRole("button", { name: /Looked · Living room/ }));
    expect(props.onOpenTasks).toHaveBeenCalled();
    // The owner's own move has no chat to open.
    expect(screen.queryByRole("button", { name: /Moved Porch to Gate/ })).toBeNull();
  });

  it("filters by camera and by who", async () => {
    await openActivity();
    const bar = screen.getByRole("toolbar", { name: "Filter activity" });
    fireEvent.click(within(bar).getByRole("button", { name: "Living room" }));
    expect(screen.queryByText("Porch to Gate")).toBeNull();
    expect(screen.getByRole("button", { name: /Looked · Living room/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Looked · Porch/ })).toBeNull();
    fireEvent.click(within(bar).getByRole("button", { name: "All" }));
    fireEvent.click(within(bar).getByRole("button", { name: "You" }));
    expect(screen.getByText("Porch to Gate")).toBeTruthy();
    expect(screen.queryByText("Pet check")).toBeNull();
    fireEvent.click(within(bar).getByRole("button", { name: "jerv" }));
    expect(screen.queryByText("Porch to Gate")).toBeNull();
  });

  it("falls back to a glyph when a look's still is gone", async () => {
    await openActivity();
    const img = document.querySelector("img.cam-thumb") as HTMLImageElement;
    fireEvent.error(img);
    expect(document.querySelectorAll(".cam-thumb.none").length).toBe(2);
  });

  it("pages older rows", async () => {
    const page = Array.from({ length: 50 }, (_, i) => act1({ id: `p${i}` }));
    vi.mocked(api.cameraActivity).mockResolvedValueOnce(page).mockResolvedValueOnce(page);
    await openActivity();
    vi.mocked(api.cameraActivity).mockResolvedValueOnce([act1({ id: "old" })]);
    fireEvent.click(await screen.findByRole("button", { name: "Show older" }));
    await flush();
    expect(api.cameraActivity).toHaveBeenLastCalledWith({
      before: page[49]?.created_at,
      limit: 50,
    });
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
  });

  it("drops an older page that lands after the list was read again", async () => {
    const page = Array.from({ length: 50 }, (_, i) => act1({ id: `p${i}` }));
    vi.mocked(api.cameraActivity).mockResolvedValueOnce(page).mockResolvedValueOnce(page);
    await openActivity();
    let land: (rows: CameraActivity[]) => void = () => {};
    vi.mocked(api.cameraActivity).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          land = resolve;
        }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Show older" }));
    vi.mocked(api.cameraActivity).mockResolvedValueOnce(ROWS);
    fireEvent.click(screen.getByRole("button", { name: /^Activity/ }));
    await flush();
    land([act1({ id: "stale", session_title: "From the old list" })]);
    await flush();
    expect(screen.queryByText(/From the old list/)).toBeNull();
    expect(screen.getByText("Porch to Gate")).toBeTruthy();
  });

  it("says when there is nothing yet", async () => {
    vi.mocked(api.cameraActivity).mockResolvedValue([]);
    await renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: /^Activity/ }));
    expect(await screen.findByText(/Nothing yet/)).toBeTruthy();
  });
});

describe("the Aim sheet", () => {
  async function openAim() {
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: "Aim Porch" }));
    const sheet = await screen.findByRole("dialog");
    await within(sheet).findByRole("button", { name: /Gate/ });
    return sheet;
  }

  it("nudges by the picked step and moves the bars, ticking where it was", async () => {
    const move = vi
      .spyOn(api, "moveCamera")
      .mockResolvedValue({ ok: true, detail: "", pan_pct: 73, tilt_pct: 40, view: null });
    const sheet = await openAim();
    fireEvent.click(within(sheet).getByRole("button", { name: "25%" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Right" }));
    await flush();
    expect(move).toHaveBeenCalledWith("porch", {
      action: "nudge",
      direction: "right",
      amount_pct: 25,
    });
    expect(within(sheet).getByRole("meter", { name: "Pan" }).getAttribute("aria-valuenow")).toBe(
      "73",
    );
    expect(sheet.querySelector(".cam-axis em")).toBeTruthy();
  });

  it("says why a move didn't happen", async () => {
    vi.spyOn(api, "moveCamera").mockResolvedValue({
      ok: false,
      detail: "Porch is already at its left end.",
      pan_pct: 0,
      tilt_pct: 40,
      view: null,
    });
    const sheet = await openAim();
    fireEvent.click(within(sheet).getByRole("button", { name: "Left" }));
    expect(await within(sheet).findByText("Porch is already at its left end.")).toBeTruthy();
  });

  it("moves the bars to where a refused nudge says the camera stands", async () => {
    vi.spyOn(api, "moveCamera").mockResolvedValue({
      ok: false,
      detail: "Porch is already at its left end.",
      pan_pct: 0,
      tilt_pct: 40,
      view: null,
    });
    const sheet = await openAim();
    fireEvent.click(within(sheet).getByRole("button", { name: "Left" }));
    await within(sheet).findByText("Porch is already at its left end.");
    expect(within(sheet).getByRole("meter", { name: "Pan" }).getAttribute("aria-valuenow")).toBe(
      "0",
    );
  });

  it("reads an unknown position as unknown, on a 0 to 100 scale", async () => {
    vi.mocked(api.camerasStatus).mockResolvedValue([cam({ pan_pct: null, tilt_pct: null })]);
    const sheet = await openAim();
    const pan = within(sheet).getByRole("meter", { name: "Pan" });
    expect(pan.getAttribute("aria-valuemin")).toBe("0");
    expect(pan.getAttribute("aria-valuemax")).toBe("100");
    expect(pan.hasAttribute("aria-valuenow")).toBe(false);
    expect(pan.getAttribute("aria-valuetext")).toBe("unknown");
  });

  it("closes with Cast when Cast opens from it, so one Escape shuts the lot", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue({ tvs: [] });
    const sheet = await openAim();
    await waitFor(() =>
      expect(
        (within(sheet).getByRole("button", { name: "Cast still" }) as HTMLButtonElement).disabled,
      ).toBe(false),
    );
    fireEvent.click(within(sheet).getByRole("button", { name: "Cast still" }));
    const cast = await screen.findByRole("dialog", { name: "Cast Porch" });
    expect(within(cast).getByRole("button", { name: "Still" }).getAttribute("aria-pressed")).toBe(
      "true",
    );
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(cast.isConnected).toBe(false));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("goes home and to a saved view", async () => {
    const move = vi
      .spyOn(api, "moveCamera")
      .mockResolvedValue({ ok: true, detail: "", pan_pct: 46, tilt_pct: 20, view: "Gate" });
    const sheet = await openAim();
    fireEvent.click(within(sheet).getByRole("button", { name: "Home" }));
    await flush();
    expect(move).toHaveBeenCalledWith("porch", { action: "home" });
    fireEvent.click(within(sheet).getByRole("button", { name: /Driveway/ }));
    await flush();
    expect(move).toHaveBeenCalledWith("porch", { action: "view", view: "Driveway" });
    expect(within(sheet).getByRole("button", { name: /Gate/ }).getAttribute("aria-pressed")).toBe(
      "true",
    );
  });

  it("refreshes its still every few seconds while open", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await openAim();
    await flush();
    const before = vi.mocked(api.cameraStill).mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(3_000);
    });
    await flush();
    expect(vi.mocked(api.cameraStill).mock.calls.length).toBeGreaterThan(before);
  });

  it("saves where the camera points as a named view", async () => {
    const create = vi.spyOn(api, "createCameraView").mockResolvedValue({
      id: "v3",
      camera_id: "porch",
      name: "Mailbox",
      pan_pct: 48,
      tilt_pct: 40,
      is_watch: false,
    });
    const sheet = await openAim();
    vi.mocked(api.cameraViews).mockResolvedValue([
      ...VIEWS,
      { id: "v3", camera_id: "porch", name: "Mailbox", pan_pct: 48, tilt_pct: 40, is_watch: false },
    ]);
    await flush();
    const stills = vi.mocked(api.cameraStill).mock.calls.length;
    fireEvent.click(within(sheet).getByRole("button", { name: "+ Save here" }));
    fireEvent.change(within(sheet).getByLabelText("Name this view"), {
      target: { value: " Mailbox " },
    });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    await flush();
    expect(create).toHaveBeenCalledWith("porch", { name: "Mailbox" });
    expect(await screen.findByText("Saved Mailbox")).toBeTruthy();
    // The camera is at the view it just saved, and editing a view takes no new picture.
    expect(
      (await within(sheet).findByRole("button", { name: /Mailbox/ })).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(vi.mocked(api.cameraStill).mock.calls.length).toBe(stills);
  });

  it("renames, marks the watch view and deletes (on a second tap)", async () => {
    const update = vi.spyOn(api, "updateCameraView").mockResolvedValue(VIEWS[1] as never);
    const del = vi.spyOn(api, "deleteCameraView").mockResolvedValue();
    const sheet = await openAim();
    fireEvent.click(within(sheet).getByRole("button", { name: "Edit" }));

    fireEvent.click(within(sheet).getAllByRole("button", { name: "Watch" })[1] as HTMLElement);
    await flush();
    expect(update).toHaveBeenCalledWith("porch", "v2", { watch: true });

    fireEvent.click(within(sheet).getByRole("button", { name: "Rename Driveway" }));
    fireEvent.change(within(sheet).getByLabelText("New name"), { target: { value: "Drive" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Rename" }));
    await flush();
    expect(update).toHaveBeenCalledWith("porch", "v2", { name: "Drive" });

    fireEvent.click(within(sheet).getByRole("button", { name: "Delete Gate" }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(within(sheet).getByRole("button", { name: "Really delete Gate" }));
    await flush();
    expect(del).toHaveBeenCalledWith("porch", "v1");
  });

  it("says a view the box refused", async () => {
    const { ApiError } = await import("../api/client");
    vi.spyOn(api, "createCameraView").mockRejectedValue(
      new ApiError(422, "Porch already has a view called Gate."),
    );
    const sheet = await openAim();
    fireEvent.click(within(sheet).getByRole("button", { name: "+ Save here" }));
    fireEvent.change(within(sheet).getByLabelText("Name this view"), { target: { value: "Gate" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Porch already has a view called Gate.")).toBeTruthy();
  });
});

/** The sheet opens on Live; Still waits for the camera's still to land. */
async function pickStill(sheet: HTMLElement) {
  const still = within(sheet).getByRole("button", { name: "Still" }) as HTMLButtonElement;
  await waitFor(() => expect(still.disabled).toBe(false));
  fireEvent.click(still);
}

describe("casting a still", () => {
  const TVS = [
    { id: "tv1", name: "Living room TV", state: "idle", why: "", castable: true },
    { id: "tv2", name: "Kitchen", state: "busy", why: "YouTube", castable: false },
  ].map((t) => ({
    model: null,
    reading: { app_id: null, display_name: null, connected: true },
    ...t,
  }));

  it("sends the still to the TVs that would take it, for the picked time", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue({ tvs: TVS as CastTv[] });
    const send = vi.spyOn(api, "castSend").mockResolvedValue({
      sent: {
        id: "n1",
        tvs: [{ tv_id: "tv1", name: "Living room TV", outcome: "shown", why: "" }],
      } as never,
    });
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: "Cast Porch" }));
    const sheet = await screen.findByRole("dialog");
    await pickStill(sheet);
    const go = await within(sheet).findByRole("button", { name: "Cast to Living room TV" });
    expect(
      within(sheet)
        .getByRole("button", { name: /Kitchen/ })
        .getAttribute("aria-pressed"),
    ).toBe("false");
    fireEvent.click(within(sheet).getByRole("button", { name: "1 min" }));
    fireEvent.click(go);
    await waitFor(() => expect(send).toHaveBeenCalled());
    const body = send.mock.calls[0]?.[0];
    expect(body?.tv_ids).toEqual(["tv1"]);
    expect(body?.seconds).toBe(60);
    expect(body?.title).toMatch(/^Porch · \d\d:\d\d$/);
    expect(body?.picture_b64).toBe(btoa("jpeg"));
    expect(await screen.findByText("Cast to 1 of 1")).toBeTruthy();
  });

  it("words the box's refusal and a missing TV finder", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue({ tvs: TVS as CastTv[] });
    vi.spyOn(api, "castSend").mockResolvedValue({
      refused: { status: 415, reason: "bad_picture" },
    });
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: "Cast Porch" }));
    const sheet = await screen.findByRole("dialog");
    await pickStill(sheet);
    fireEvent.click(await within(sheet).findByRole("button", { name: "Cast to Living room TV" }));
    expect(await within(sheet).findByText("The TVs couldn't read that still.")).toBeTruthy();
  });

  it("says when the TVs can't be found", async () => {
    const { ApiError } = await import("../api/client");
    vi.spyOn(api, "castTvs").mockRejectedValue(new ApiError(503, "no sidecar"));
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: "Cast Porch" }));
    expect(await screen.findByText("The box can't reach its TV finder right now.")).toBeTruthy();
  });
});

describe("casting a camera live", () => {
  const TVS = [
    { id: "tv1", name: "Living room TV", state: "idle", why: "Ambient", castable: true },
    { id: "tv2", name: "Kitchen", state: "busy", why: "Netflix", castable: false },
  ].map((t) => ({
    model: null,
    reading: { app_id: null, display_name: null, connected: true },
    ...t,
  }));
  const LIVE = {
    notice_id: "live-1",
    camera_id: "porch",
    camera_name: "Porch",
    sender: "owner",
    until: new Date(Date.now() + 5 * 60_000).toISOString(),
    tvs: [{ tv_id: "tv1", name: "Living room TV", outcome: "shown", why: "" }],
  };

  it("opens on Live and casts the camera to the picked TVs for the picked time", async () => {
    vi.spyOn(api, "cameraLiveCasts").mockResolvedValue([]);
    vi.spyOn(api, "castTvs").mockResolvedValue({ tvs: TVS as CastTv[] });
    const go = vi
      .spyOn(api, "castCameraLive")
      .mockResolvedValue({ notice_id: "live-1", tvs: LIVE.tvs, live: LIVE });
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: "Cast Porch" }));
    const sheet = await screen.findByRole("dialog", { name: "Cast Porch" });
    expect(within(sheet).getByRole("button", { name: "Live" }).getAttribute("aria-pressed")).toBe(
      "true",
    );
    fireEvent.click(within(sheet).getByRole("button", { name: "Until I stop" }));
    fireEvent.click(
      await within(sheet).findByRole("button", { name: "Cast live to Living room TV" }),
    );
    await waitFor(() =>
      expect(go).toHaveBeenCalledWith("porch", { tv_ids: ["tv1"], seconds: 7200 }),
    );
    expect(await screen.findByText("Live on Living room TV")).toBeTruthy();
  });

  it("says why a TV didn't take it", async () => {
    vi.spyOn(api, "cameraLiveCasts").mockResolvedValue([]);
    vi.spyOn(api, "castTvs").mockResolvedValue({ tvs: TVS as CastTv[] });
    vi.spyOn(api, "castCameraLive").mockResolvedValue({
      notice_id: "live-1",
      tvs: [{ tv_id: "tv1", name: "Living room TV", outcome: "skipped", why: "Netflix open" }],
      live: null,
    });
    renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: "Cast Porch" }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(
      await within(sheet).findByRole("button", { name: "Cast live to Living room TV" }),
    );
    expect(await screen.findByText("Living room TV didn't take it: Netflix open")).toBeTruthy();
  });

  it("badges a camera that is live on a TV, with more time and Stop", async () => {
    vi.spyOn(api, "cameraLiveCasts").mockResolvedValue([LIVE]);
    const more = vi
      .spyOn(api, "extendCameraLive")
      .mockResolvedValue({ notice_id: "live-2", tvs: LIVE.tvs, live: LIVE });
    const stop = vi.spyOn(api, "stopCameraLive").mockResolvedValue();
    renderScreen();
    const card = await screen.findByRole("region", { name: "Porch" });
    expect(await within(card).findByText("LIVE ON TV")).toBeTruthy();
    expect(within(card).getByText(/^On Living room TV · \d min left$/)).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: "+5 min" }));
    await waitFor(() => expect(more).toHaveBeenCalledWith("live-1", 300));
    expect(await screen.findByText("5 more minutes")).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: "Stop Porch on the TV" }));
    await waitFor(() => expect(stop).toHaveBeenCalledWith("live-1"));
    await waitFor(() => expect(within(card).queryByText("LIVE ON TV")).toBeNull());
    expect(await screen.findByText("Porch is off the TV")).toBeTruthy();
  });

  it("shows nothing live when the box can't say", async () => {
    vi.spyOn(api, "cameraLiveCasts").mockRejectedValue(new Error("404"));
    renderScreen();
    const card = await screen.findByRole("region", { name: "Porch" });
    expect(within(card).queryByText("LIVE ON TV")).toBeNull();
    expect(within(card).getByRole("button", { name: "Cast Porch" })).toBeTruthy();
  });
});

describe("motion", () => {
  async function openActivity() {
    const props = renderScreen();
    await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(screen.getByRole("button", { name: /^Activity/ }));
    await screen.findByText("Today");
    return props;
  }

  const DROPS = [
    ev({ id: "d1", outcome: "dropped", reason: "ignore_zone", zone_name: "Street" }),
    ev({ id: "d2", outcome: "dropped", reason: "ignore_zone", zone_name: "Street" }),
    ev({ id: "d3", outcome: "dropped", reason: "nothing_found", zone_name: null }),
  ];

  it("adds events to Activity, folds dropped motion, and heads it with today's counts", async () => {
    vi.mocked(api.motionEvents).mockResolvedValue([ev(), ...DROPS]);
    const today = new Intl.DateTimeFormat("en-CA", { timeZone: "UTC" }).format(new Date());
    vi.mocked(api.motionCounts).mockResolvedValue({
      timezone: "UTC",
      days: [{ day: today, motion: 4, dropped: 3, logged: 0, notify: 0, wake: 1, reasons: {} }],
    });
    await openActivity();
    const strip = screen.getByRole("region", { name: "Today's motion" });
    expect(within(strip).getByText("woke jerv")).toBeTruthy();
    expect(within(strip).getByText("3")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: /Person · Path & gate woke jerv · told you/ }),
    ).toBeTruthy();
    const fold = screen.getByRole("button", { name: /3 dropped/ });
    expect(within(fold).getByText("Street 2 · nothing found 1")).toBeTruthy();
    fireEvent.click(fold);
    expect(await screen.findByText("Street (ignore zone)")).toBeTruthy();
  });

  it("filters to motion alone with Events, and to the log alone with a who", async () => {
    vi.mocked(api.motionEvents).mockResolvedValue([ev()]);
    await openActivity();
    const bar = screen.getByRole("toolbar", { name: "Filter activity" });
    fireEvent.click(within(bar).getByRole("button", { name: "Events" }));
    expect(screen.getByRole("button", { name: /Person · Path & gate/ })).toBeTruthy();
    expect(screen.queryByText("Porch to Gate")).toBeNull();
    fireEvent.click(within(bar).getByRole("button", { name: "You" }));
    expect(screen.queryByRole("button", { name: /Person · Path & gate/ })).toBeNull();
    expect(screen.queryByRole("region", { name: "Today's motion" })).toBeNull();
    fireEvent.click(within(bar).getByRole("button", { name: "Living room" }));
    await flush();
    expect(api.motionCounts).toHaveBeenLastCalledWith({ cameraId: "living", days: 1 });
  });

  it("opens a motion row's event, and back returns to Activity", async () => {
    vi.mocked(api.motionEvents).mockResolvedValue([ev()]);
    vi.spyOn(api, "motionEvent").mockResolvedValue(ev({ jerv_said: "TELL: Someone at the gate." }));
    vi.spyOn(api, "cameraZones").mockResolvedValue({ view_id: "v1", zones: [] });
    await openActivity();
    fireEvent.click(screen.getByRole("button", { name: /Person · Path & gate/ }));
    expect(await screen.findByText("Someone at the gate.")).toBeTruthy();
    expect(api.motionEvent).toHaveBeenCalledWith("e1");
    fireEvent.click(screen.getByRole("button", { name: "Back a page" }));
    expect(await screen.findByRole("toolbar", { name: "Filter activity" })).toBeTruthy();
  });

  it("pages events and the log back together, without showing rows out of order", async () => {
    const evPage = Array.from({ length: 50 }, (_, i) =>
      ev({ id: `e${i}`, created_at: new Date(Date.now() - (60 + i) * 60_000).toISOString() }),
    );
    vi.mocked(api.motionEvents).mockResolvedValue(evPage);
    await openActivity();
    // The log's rows are newer than the events' oldest; the events' page sets the floor.
    vi.mocked(api.motionEvents).mockResolvedValueOnce([
      ev({ id: "older", created_at: new Date(Date.now() - 300 * 60_000).toISOString() }),
    ]);
    fireEvent.click(await screen.findByRole("button", { name: "Show older" }));
    await flush();
    const last = evPage[49] as MotionEvent;
    expect(api.motionEvents).toHaveBeenLastCalledWith({
      before: last.created_at,
      beforeId: last.id,
      limit: 50,
    });
    expect(api.cameraActivity).not.toHaveBeenCalledWith(
      expect.objectContaining({ before: expect.anything() }),
    );
  });

  it("notes a camera aimed off its watch view, and sends it back", async () => {
    vi.mocked(api.camerasStatus).mockResolvedValue([
      cam({ view: "Driveway", pan_pct: 92, tilt_pct: 45 }),
      // No watch view: nothing to be away from.
      { ...(TWO[1] as CameraStatus), watch_view: null },
    ]);
    vi.mocked(api.motionSettings).mockImplementation(async (id) => ({
      camera_id: id,
      settings: DETECT,
      has_webhook: false,
      detector_ready: true,
    }));
    vi.spyOn(api, "moveCamera").mockResolvedValue({
      ok: true,
      detail: "",
      pan_pct: 46,
      tilt_pct: 20,
      view: "Gate",
    });
    renderScreen();
    const porch = await screen.findByRole("region", { name: "Porch" });
    expect(await within(porch).findByText("Not watching")).toBeTruthy();
    expect(within(porch).getByText(/At Driveway, so alerts are paused/)).toBeTruthy();
    expect(
      within(screen.getByRole("region", { name: "Living room" })).queryByText("Not watching"),
    ).toBeNull();
    fireEvent.click(within(porch).getByRole("button", { name: "Go back now" }));
    await flush();
    expect(api.moveCamera).toHaveBeenCalledWith("porch", { action: "view", view: "Gate" });
    expect(within(porch).queryByText("Not watching")).toBeNull();
  });

  it("opens detection settings and zones from the card's menu", async () => {
    vi.spyOn(api, "cameraZones").mockResolvedValue({ view_id: "v1", zones: [] });
    renderScreen();
    fireEvent.click(await screen.findByRole("button", { name: "More for Porch" }));
    fireEvent.click(await screen.findByRole("button", { name: /Detection settings/ }));
    expect(await screen.findByText("Porch · Detection")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Zones/ }));
    expect(await screen.findByText("Zones · Porch")).toBeTruthy();
    // Back from Zones returns to Detection, not the wall.
    fireEvent.click(screen.getByRole("button", { name: "Back a page" }));
    expect(await screen.findByText("Porch · Detection")).toBeTruthy();
  });

  it("opens the menu's Motion events as Activity filtered to the camera's events", async () => {
    vi.mocked(api.motionEvents).mockResolvedValue([ev()]);
    renderScreen();
    fireEvent.click(await screen.findByRole("button", { name: "More for Living room" }));
    fireEvent.click(await screen.findByRole("button", { name: /Motion events/ }));
    const bar = await screen.findByRole("toolbar", { name: "Filter activity" });
    expect(
      within(bar).getByRole("button", { name: "Living room" }).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(within(bar).getByRole("button", { name: "Events" }).getAttribute("aria-pressed")).toBe(
      "true",
    );
  });

  it("opens the event a notification names", async () => {
    vi.spyOn(api, "motionEvent").mockResolvedValue(ev({ jerv_said: "QUIET: Just the wind." }));
    vi.spyOn(api, "cameraZones").mockResolvedValue({ view_id: "v1", zones: [] });
    const done = vi.fn();
    render(
      <CamerasScreen
        onOpenSession={vi.fn()}
        onOpenTasks={vi.fn()}
        onOpenSettings={vi.fn()}
        openEvent="e9"
        onOpenEventDone={done}
      />,
    );
    expect(await screen.findByText("Just the wind.")).toBeTruthy();
    expect(api.motionEvent).toHaveBeenCalledWith("e9");
    expect(done).toHaveBeenCalled();
  });
});

describe("the front door", () => {
  it("opens from a camera's menu, and Visitors lists the talks", async () => {
    renderScreen();
    const porch = await screen.findByRole("region", { name: "Porch" });
    fireEvent.click(within(porch).getByRole("button", { name: "More for Porch" }));
    fireEvent.click(await screen.findByRole("button", { name: /Talk through it/ }));
    expect(await screen.findByRole("button", { name: /Let jerv answer/ })).toBeTruthy();
    expect(api.doorState).toHaveBeenCalledWith("porch");
    fireEvent.click(screen.getByRole("button", { name: "Back a page" }));
    fireEvent.click(await screen.findByRole("button", { name: /Visitors/ }));
    expect(await screen.findByText(/No one has talked at a door yet/)).toBeTruthy();
  });

  it("opens over a motion alert when the door is waiting on the owner", async () => {
    vi.spyOn(api, "motionEvent").mockResolvedValue(ev());
    vi.spyOn(api, "cameraZones").mockResolvedValue({ view_id: "v1", zones: [] });
    vi.mocked(api.doorState).mockResolvedValue({ waiting: true, answers_in_s: 12, talk_id: null });
    // As the app does: the event is handed over once, then taken back.
    const props = { onOpenSession: vi.fn(), onOpenTasks: vi.fn(), onOpenSettings: vi.fn() };
    const { rerender } = render(<CamerasScreen {...props} openEvent="e1" />);
    rerender(<CamerasScreen {...props} openEvent={null} />);
    expect(await screen.findByText(/Jerv answers in 1[12] s/)).toBeTruthy();
    // The event is a page back.
    fireEvent.click(screen.getByRole("button", { name: "Back a page" }));
    expect(await screen.findByRole("button", { name: /Look now/ })).toBeTruthy();
  });

  it("opens straight from a door notification", async () => {
    vi.spyOn(api, "doorTalk").mockResolvedValue({
      id: "t9",
      camera_id: "porch",
      camera_name: "Porch",
      event_id: null,
      started_by: "owner",
      live: false,
      taken_over: true,
      end_reason: "silence",
      summary: "From the door: a parcel for next door",
      lines: [],
      audio_s: 12,
      created_at: new Date().toISOString(),
      ended_at: new Date().toISOString(),
    });
    const done = vi.fn();
    render(
      <CamerasScreen
        onOpenSession={vi.fn()}
        onOpenTasks={vi.fn()}
        onOpenSettings={vi.fn()}
        openDoor={{ camera: "porch", talk: "t9" }}
        onOpenDoorDone={done}
      />,
    );
    // The notification's talk has ended: it opens on its summary.
    expect(await screen.findByText("From the door: a parcel for next door")).toBeTruthy();
    expect(api.doorTalk).toHaveBeenCalledWith("t9");
    expect(done).toHaveBeenCalled();
  });
});

describe("the kept wall", () => {
  it("keeps no camera's error text on the device", () => {
    expect(keptCameras([cam({ online: false, detail: "timeout to 10.0.0.9" })])[0]?.detail).toBe(
      "",
    );
  });

  it("is written without the error text when the box answers", async () => {
    setLastValueOwner("owner-1");
    vi.mocked(api.camerasStatus).mockResolvedValue([cam({ online: false, detail: "timeout" })]);
    try {
      renderScreen();
      await screen.findByRole("region", { name: "Porch" });
      await waitFor(() =>
        expect(readLastValue<CameraStatus[]>("cameras.status")?.value[0]?.detail).toBe(""),
      );
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });
});
