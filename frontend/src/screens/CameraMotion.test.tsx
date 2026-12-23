import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  type CameraStatus,
  type CameraZone,
  type DetectionSettings,
  type MotionEvent,
  type PackageVisit,
  api,
} from "../api/client";
import { DEFAULT_FOLLOW } from "../cameraMotion";
import {
  DetectionPage,
  DroppedSheet,
  EventPage,
  PackagePage,
  ZoneEditor,
  ZoneRulesSheet,
} from "./CameraMotion";

const SETTINGS: DetectionSettings = {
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

const PORCH: CameraStatus = {
  id: "porch",
  name: "Porch",
  online: true,
  detail: "",
  pan_pct: 46,
  tilt_pct: 20,
  view: "Gate",
  watch_view: "Gate",
};

const PATH: CameraZone = {
  id: "z-path",
  camera_id: "porch",
  view_id: "v-gate",
  name: "Path & gate",
  kind: "watch",
  points: [
    [45, 63],
    [59, 63],
    [78, 100],
    [28, 100],
  ],
  rule: { classes: ["person"], min_dwell_s: 2, hours: null, action: "wake_jerv" },
};
const STREET: CameraZone = {
  ...PATH,
  id: "z-street",
  name: "Street",
  kind: "ignore",
  rule: { classes: null },
};

function ev(over: Partial<MotionEvent> = {}): MotionEvent {
  return {
    id: "e1",
    camera_id: "porch",
    camera_name: "Porch",
    source: "detector",
    outcome: "wake",
    reason: "",
    zone_id: "z-path",
    zone_name: "Path & gate",
    classes: ["person"],
    confidence: 0.91,
    box: { x: 50, y: 40, w: 5, h: 30 },
    quiet: false,
    image_id: "img1",
    alert_state: "sent",
    alert_session_id: "s-alerts",
    jerv_said: "TELL: A person at the gate, holding a box.",
    created_at: new Date().toISOString(),
    ...over,
  };
}

async function flush() {
  await act(async () => {
    for (let i = 0; i < 8; i++) await Promise.resolve();
  });
}

beforeEach(() => {
  vi.spyOn(api, "motionSettings").mockResolvedValue({
    camera_id: "porch",
    settings: SETTINGS,
    has_webhook: false,
    detector_ready: true,
  });
  vi.spyOn(api, "saveMotionSettings").mockImplementation(async (_id, s) => ({
    camera_id: "porch",
    settings: s,
    has_webhook: false,
    detector_ready: true,
  }));
  vi.spyOn(api, "cameraZones").mockResolvedValue({ view_id: "v-gate", zones: [PATH, STREET] });
  vi.spyOn(api, "motionCounts").mockResolvedValue({ timezone: "UTC", days: [] });
  vi.spyOn(api, "motionEvents").mockResolvedValue([ev()]);
  vi.spyOn(api, "castTvs").mockResolvedValue({
    tvs: [
      {
        id: "tv-living",
        name: "Living room TV",
        model: null,
        state: "idle",
        why: "",
        castable: true,
        reading: { app_id: null, display_name: null, connected: true },
      },
    ],
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function detection(onNotice = vi.fn(), onSettings = vi.fn()) {
  const onZones = vi.fn();
  render(
    <DetectionPage
      camera={PORCH}
      onBack={vi.fn()}
      onZones={onZones}
      onNotice={onNotice}
      onSettings={onSettings}
    />,
  );
  return { onZones, onNotice, onSettings };
}

describe("the detection settings page", () => {
  it("shows the camera's settings, and saves a change at once", async () => {
    const { onSettings } = detection();
    const on = await screen.findByRole("switch", { name: "Detection" });
    expect(on.getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("Gate")).toBeTruthy();
    expect(screen.getByText("1 watch · 1 ignore")).toBeTruthy();
    expect(screen.getByText("Person")).toBeTruthy();
    fireEvent.click(on);
    await flush();
    expect(api.saveMotionSettings).toHaveBeenCalledWith("porch", { ...SETTINGS, enabled: false });
    expect(onSettings).toHaveBeenCalledWith({ ...SETTINGS, enabled: false });
    fireEvent.click(
      within(screen.getByRole("group", { name: "Go back after aiming" })).getByText("Never"),
    );
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ return_after_s: null }),
    );
  });

  it("puts the door on the TVs picked, and keeps a gone TV listed to unpick", async () => {
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "porch",
      settings: { ...SETTINGS, cast_tvs: ["tv-gone"] },
      has_webhook: false,
      detector_ready: true,
    });
    detection();
    const sw = await screen.findByRole("switch", { name: "Cast live when someone's at the door" });
    expect(sw.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(sw);
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ cast_live: true, cast_tvs: ["tv-gone"] }),
    );
    fireEvent.click(await screen.findByRole("button", { name: /Living room TV/ }));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ cast_tvs: ["tv-gone", "tv-living"] }),
    );
    fireEvent.click(screen.getByRole("button", { name: /not on the network/ }));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ cast_tvs: ["tv-living"] }),
    );
  });

  it("says when the TVs can't be reached, and still lets a picked one go", async () => {
    vi.mocked(api.castTvs).mockRejectedValueOnce(new Error("no sidecar"));
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "porch",
      settings: { ...SETTINGS, cast_tvs: ["tv-a"] },
      has_webhook: false,
      detector_ready: true,
    });
    detection();
    expect(await screen.findByText("Couldn't reach the TVs to check")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /A TV picked before/ }));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ cast_tvs: [] }),
    );
    expect(screen.getByText("Couldn't reach the TVs right now.")).toBeTruthy();
  });

  it("turns following on and saves how it follows", async () => {
    detection();
    const sw = await screen.findByRole("switch", { name: "Follow what it sees" });
    expect(screen.getByText("Off: the camera stays on its watch view")).toBeTruthy();
    fireEvent.click(sw);
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ follow: expect.objectContaining({ enabled: true }) }),
    );
    fireEvent.click(
      within(screen.getByRole("group", { name: "How it moves" })).getByText("By saved views"),
    );
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({
        follow: expect.objectContaining({ enabled: true, mode: "views" }),
      }),
    );
    fireEvent.click(
      within(screen.getByRole("group", { name: "Follow for at most" })).getByText("3 min"),
    );
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ follow: expect.objectContaining({ max_follow_s: 180 }) }),
    );
    // The last class can't be taken away: a follow needs something to follow.
    fireEvent.click(within(screen.getByRole("group", { name: "Follow" })).getByText("Person"));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ follow: expect.objectContaining({ classes: ["person"] }) }),
    );
  });

  it("says when a slow camera follows by saved views instead", async () => {
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "porch",
      settings: { ...SETTINGS, follow: { ...DEFAULT_FOLLOW, enabled: true } },
      has_webhook: false,
      detector_ready: true,
      follow: { following: false, mode: "views", note: "Too slow to follow smoothly" },
    });
    detection();
    expect(await screen.findByText("Too slow to follow smoothly")).toBeTruthy();
  });

  it("puts a setting back when the box refuses it", async () => {
    vi.mocked(api.saveMotionSettings).mockRejectedValueOnce(new Error("down"));
    const { onNotice } = detection();
    fireEvent.click(await screen.findByRole("switch", { name: "Keep stills of dropped motion" }));
    await flush();
    expect(onNotice).toHaveBeenCalledWith("Couldn't save: down");
    expect(
      screen
        .getByRole("switch", { name: "Keep stills of dropped motion" })
        .getAttribute("aria-checked"),
    ).toBe("true");
  });

  it("turns quiet hours on with a default window and asks what they do", async () => {
    detection();
    fireEvent.click(await screen.findByRole("switch", { name: "Quiet hours" }));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ quiet_hours: { start: "23:00", end: "06:30" } }),
    );
    expect((screen.getByLabelText("Quiet from") as HTMLInputElement).value).toBe("23:00");
    fireEvent.click(screen.getByText("Log only"));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ quiet_mode: "log_only" }),
    );
  });

  it("saves the sensitivity once the slider settles", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    detection();
    const slider = await screen.findByRole("slider", { name: "Sensitivity" });
    fireEvent.change(slider, { target: { value: "70" } });
    fireEvent.change(slider, { target: { value: "80" } });
    expect(api.saveMotionSettings).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(700);
    });
    await flush();
    expect(api.saveMotionSettings).toHaveBeenCalledTimes(1);
    expect(api.saveMotionSettings).toHaveBeenCalledWith(
      "porch",
      expect.objectContaining({ sensitivity: 80 }),
    );
  });

  it("saves only the settled sensitivity on top of changes made while it settled", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    detection();
    const slider = await screen.findByRole("slider", { name: "Sensitivity" });
    fireEvent.change(slider, { target: { value: "70" } });
    fireEvent.click(screen.getByRole("switch", { name: "Keep stills of dropped motion" }));
    await flush();
    await act(async () => {
      vi.advanceTimersByTime(700);
    });
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith("porch", {
      ...SETTINGS,
      sensitivity: 70,
      keep_dropped_stills: false,
    });
  });

  it("saves a slider still settling when the page closes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { unmount } = render(
      <DetectionPage
        camera={PORCH}
        onBack={vi.fn()}
        onZones={vi.fn()}
        onNotice={vi.fn()}
        onSettings={vi.fn()}
      />,
    );
    fireEvent.change(await screen.findByRole("slider", { name: "Sensitivity" }), {
      target: { value: "30" },
    });
    unmount();
    expect(api.saveMotionSettings).toHaveBeenCalledWith("porch", { ...SETTINGS, sensitivity: 30 });
  });

  it("shows the newest save's answer when an older one lands after it", async () => {
    const answers: ((s: DetectionSettings) => void)[] = [];
    vi.mocked(api.saveMotionSettings).mockImplementation(
      (_id, s) =>
        new Promise((done) => {
          answers.push(() =>
            done({ camera_id: "porch", settings: s, has_webhook: false, detector_ready: true }),
          );
        }),
    );
    const { onSettings } = detection();
    const keep = await screen.findByRole("switch", { name: "Keep stills of dropped motion" });
    fireEvent.click(keep);
    fireEvent.click(screen.getByRole("switch", { name: "Detection" }));
    answers[1]?.(SETTINGS);
    await flush();
    answers[0]?.(SETTINGS);
    await flush();
    // The first save's answer (detection still on) must not undo the second's.
    expect(screen.getByRole("switch", { name: "Detection" }).getAttribute("aria-checked")).toBe(
      "false",
    );
    expect(onSettings).toHaveBeenCalledTimes(1);
    expect(onSettings).toHaveBeenLastCalledWith({
      ...SETTINGS,
      enabled: false,
      keep_dropped_stills: false,
    });
  });

  it("falls back to what the box last confirmed when the newest save is refused", async () => {
    const answers: { ok: (s: DetectionSettings) => void; no: (e: Error) => void }[] = [];
    vi.mocked(api.saveMotionSettings).mockImplementation(
      (_id, s) =>
        new Promise((ok, no) => {
          answers.push({
            ok: () =>
              ok({ camera_id: "porch", settings: s, has_webhook: false, detector_ready: true }),
            no,
          });
        }),
    );
    const { onNotice } = detection();
    const keep = await screen.findByRole("switch", { name: "Keep stills of dropped motion" });
    fireEvent.click(keep);
    fireEvent.click(screen.getByRole("switch", { name: "Detection" }));
    answers[0]?.ok(SETTINGS);
    await flush();
    // The older save landed, so the newer one shows until its own answer.
    expect(screen.getByRole("switch", { name: "Detection" }).getAttribute("aria-checked")).toBe(
      "false",
    );
    answers[1]?.no(new Error("down"));
    await flush();
    expect(onNotice).toHaveBeenCalledWith("Couldn't save: down");
    expect(screen.getByRole("switch", { name: "Detection" }).getAttribute("aria-checked")).toBe(
      "true",
    );
    expect(
      screen
        .getByRole("switch", { name: "Keep stills of dropped motion" })
        .getAttribute("aria-checked"),
    ).toBe("false");
  });

  it("keeps today's events when detection can't be turned off", async () => {
    vi.mocked(api.saveMotionSettings).mockRejectedValueOnce(new Error("down"));
    vi.spyOn(api, "clearMotionToday").mockResolvedValue(3);
    const { onNotice } = detection();
    fireEvent.click(
      await screen.findByRole("button", { name: "Turn off and clear today's events" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Tap again to turn off and clear" }));
    await flush();
    expect(onNotice).toHaveBeenCalledWith("Couldn't save: down");
    expect(api.clearMotionToday).not.toHaveBeenCalled();
    expect(screen.getByRole("switch", { name: "Detection" }).getAttribute("aria-checked")).toBe(
      "true",
    );
  });

  it("shows a minted webhook token once, with a copy button", async () => {
    vi.spyOn(api, "mintMotionWebhook").mockResolvedValue({
      token: "tok-123",
      path: "/api/cameras/porch/motion-hook",
    });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const { onNotice } = detection();
    fireEvent.click(await screen.findByRole("button", { name: "Make a token" }));
    await flush();
    expect(screen.getByText("tok-123")).toBeTruthy();
    expect(screen.getByText("/api/cameras/porch/motion-hook")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Copy the token" }));
    await flush();
    expect(writeText).toHaveBeenCalledWith("tok-123");
    expect(onNotice).toHaveBeenCalledWith("Copied");
  });

  it("asks twice before a new token replaces one, and clears it", async () => {
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "porch",
      settings: SETTINGS,
      has_webhook: true,
      detector_ready: true,
    });
    vi.spyOn(api, "mintMotionWebhook").mockResolvedValue({ token: "t2", path: "/p" });
    vi.spyOn(api, "clearMotionWebhook").mockResolvedValue();
    detection();
    fireEvent.click(await screen.findByRole("button", { name: "New token" }));
    expect(api.mintMotionWebhook).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Tap again: the old one stops/ }));
    await flush();
    expect(api.mintMotionWebhook).toHaveBeenCalledWith("porch");
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(api.clearMotionWebhook).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again: the camera's alarm stops" }));
    await flush();
    expect(api.clearMotionWebhook).toHaveBeenCalledWith("porch");
    expect(screen.getByText("No token")).toBeTruthy();
    expect(screen.queryByText("t2")).toBeNull();
  });

  it("turns detection off and clears today's events on a second tap", async () => {
    vi.spyOn(api, "clearMotionToday").mockResolvedValue(12);
    const { onNotice } = detection();
    const go = await screen.findByRole("button", { name: "Turn off and clear today's events" });
    fireEvent.click(go);
    expect(api.clearMotionToday).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to turn off and clear" }));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenCalledWith(
      "porch",
      expect.objectContaining({ enabled: false }),
    );
    expect(api.clearMotionToday).toHaveBeenCalledWith("porch");
    expect(onNotice).toHaveBeenCalledWith("Detection off · cleared 12 events from today");
  });

  it("says so when the settings can't be read", async () => {
    vi.mocked(api.motionSettings).mockRejectedValue(
      new ApiError(503, "motion detection is not running"),
    );
    detection();
    expect(await screen.findByText("Couldn't read the detection settings")).toBeTruthy();
  });
});

function editor(camera: CameraStatus = PORCH) {
  const props = {
    onLook: vi.fn(),
    onGoWatch: vi.fn().mockResolvedValue(undefined),
    onAim: vi.fn(),
    onBack: vi.fn(),
    onNotice: vi.fn(),
  };
  render(<ZoneEditor camera={camera} stillUrl="blob:still" {...props} />);
  return props;
}

/** The picture is 200 × 100 at the origin, so a tap at (x, y) is (x/2 %, y %). */
function sizePicture() {
  const pic = document.querySelector(".mo-draw") as HTMLElement;
  pic.getBoundingClientRect = () =>
    ({ left: 0, top: 0, width: 200, height: 100, right: 200, bottom: 100 }) as DOMRect;
  return document.querySelector(".mo-draw svg") as SVGElement;
}

function tap(svg: SVGElement, x: number, y: number) {
  fireEvent.pointerDown(svg, { clientX: x, clientY: y, pointerId: 1 });
}

describe("the zone editor", () => {
  it("lists the zones, reads the still, and draws today's motion as dots", async () => {
    const { onLook } = editor();
    expect(await screen.findByRole("button", { name: /Path & gate/ })).toBeTruthy();
    expect(screen.getByText("Watch · Person · stays 2 s · wakes jerv")).toBeTruthy();
    expect(screen.getByText("Ignore · everything")).toBeTruthy();
    expect(onLook).toHaveBeenCalledTimes(1);
    await flush();
    expect(screen.getByText("Today's motion · 1")).toBeTruthy();
    expect(document.querySelectorAll(".mo-dot")).toHaveLength(1);
    fireEvent.click(screen.getByRole("switch", { name: "Show today's motion" }));
    expect(document.querySelectorAll(".mo-dot")).toHaveLength(0);
  });

  it("draws a watch zone corner by corner, closes it on the first, and saves it", async () => {
    vi.spyOn(api, "createCameraZone").mockResolvedValue({ ...PATH, id: "z-new", name: "Door" });
    const { onNotice } = editor();
    await screen.findByRole("button", { name: /Path & gate/ });
    const svg = sizePicture();
    tap(svg, 20, 10);
    tap(svg, 100, 10);
    tap(svg, 100, 80);
    expect(screen.getByText("Tap the first dot to close")).toBeTruthy();
    tap(svg, 21, 11);
    fireEvent.change(screen.getByLabelText("Zone name"), { target: { value: "Door" } });
    fireEvent.click(screen.getByRole("button", { name: "Save zone" }));
    await flush();
    expect(api.createCameraZone).toHaveBeenCalledWith("porch", {
      name: "Door",
      kind: "watch",
      points: [
        [10, 10],
        [50, 10],
        [50, 80],
      ],
    });
    expect(onNotice).toHaveBeenCalledWith("Saved Door");
    // A new watch zone's rules open next.
    expect(await screen.findByRole("dialog")).toBeTruthy();
    expect(screen.getByRole("group", { name: "Then" })).toBeTruthy();
  });

  it("drags an ignore box that drops only some things", async () => {
    vi.spyOn(api, "createCameraZone").mockResolvedValue({ ...STREET, id: "z-new" });
    editor();
    await screen.findByRole("button", { name: /Path & gate/ });
    fireEvent.click(screen.getByRole("button", { name: "Ignore", exact: true } as never));
    fireEvent.click(screen.getByRole("button", { name: "Box" }));
    const svg = sizePicture();
    fireEvent.pointerDown(svg, { clientX: 0, clientY: 40, pointerId: 1 });
    fireEvent.pointerMove(svg, { clientX: 100, clientY: 50, pointerId: 1 });
    fireEvent.pointerUp(svg, { clientX: 200, clientY: 60, pointerId: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Only some things" }));
    fireEvent.click(screen.getByRole("button", { name: "Save zone" }));
    await flush();
    expect(api.createCameraZone).toHaveBeenCalledWith("porch", {
      name: "Ignore zone",
      kind: "ignore",
      points: [
        [0, 40],
        [100, 40],
        [100, 60],
        [0, 60],
      ],
      rule: { classes: ["vehicle"] },
    });
  });

  it("undoes a corner, and a box too small to hold anything is dropped", async () => {
    editor();
    await screen.findByRole("button", { name: /Path & gate/ });
    const svg = sizePicture();
    tap(svg, 20, 10);
    tap(svg, 100, 10);
    expect(svg.getAttribute("aria-label")).toBe("Drawing, 2 corners");
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(svg.getAttribute("aria-label")).toBe("Drawing, 1 corners");
    fireEvent.click(screen.getByRole("button", { name: "Box" }));
    fireEvent.pointerDown(svg, { clientX: 10, clientY: 10, pointerId: 1 });
    fireEvent.pointerUp(svg, { clientX: 10, clientY: 10, pointerId: 1 });
    expect(svg.getAttribute("aria-label")).toBe("Zones");
    expect(screen.queryByRole("button", { name: "Save zone" })).toBeNull();
  });

  it("won't draw on a picture that isn't the watch view, and offers to go there", async () => {
    const { onGoWatch } = editor({ ...PORCH, view: "Driveway" });
    await screen.findByRole("button", { name: /Path & gate/ });
    expect(screen.getByText(/Porch is at Driveway/)).toBeTruthy();
    const svg = sizePicture();
    tap(svg, 20, 10);
    expect(svg.getAttribute("aria-label")).toBe("Zones");
    fireEvent.click(screen.getByRole("button", { name: "Go to Gate to draw" }));
    await flush();
    expect(onGoWatch).toHaveBeenCalled();
  });

  it("drops a box drag the browser cancels, so the next drag starts fresh", async () => {
    editor();
    await screen.findByRole("button", { name: /Path & gate/ });
    fireEvent.click(screen.getByRole("button", { name: "Box" }));
    const svg = sizePicture();
    fireEvent.pointerDown(svg, { clientX: 0, clientY: 40, pointerId: 1 });
    fireEvent.pointerMove(svg, { clientX: 100, clientY: 50, pointerId: 1 });
    fireEvent.pointerCancel(svg, { pointerId: 1 });
    expect(svg.getAttribute("aria-label")).toBe("Zones");
    // A move after the cancel draws nothing: the drag is over.
    fireEvent.pointerMove(svg, { clientX: 150, clientY: 80, pointerId: 1 });
    expect(svg.getAttribute("aria-label")).toBe("Zones");
    fireEvent.pointerDown(svg, { clientX: 20, clientY: 20, pointerId: 2 });
    fireEvent.lostPointerCapture(svg, { pointerId: 2 });
    expect(svg.getAttribute("aria-label")).toBe("Zones");
  });

  it("stops adding corners at the most a zone keeps, and says so", async () => {
    editor();
    await screen.findByRole("button", { name: /Path & gate/ });
    const svg = sizePicture();
    for (let i = 0; i < 34; i++) tap(svg, 40 + i * 4, 30 + (i % 2) * 40);
    expect(svg.getAttribute("aria-label")).toBe("Drawing, 32 corners");
    expect(screen.getByText(/32 corners is the most a zone keeps/)).toBeTruthy();
    tap(svg, 40, 30);
    expect(screen.getByLabelText("Zone name").getAttribute("maxlength")).toBe("80");
  });

  it("counts today's motion in the owner's time zone", async () => {
    // 23:30 on 1 June in New York, already 2 June in UTC.
    vi.useFakeTimers({ shouldAdvanceTime: true, now: Date.parse("2026-06-02T03:30:00Z") });
    vi.mocked(api.motionCounts).mockResolvedValue({ timezone: "America/New_York", days: [] });
    // 16:00 on 1 June in New York (today there, not in UTC), and the day before.
    vi.mocked(api.motionEvents).mockResolvedValue([
      ev({ id: "a", created_at: "2026-06-01T20:00:00Z" }),
      ev({ id: "b", created_at: "2026-05-31T20:00:00Z" }),
    ]);
    editor();
    await screen.findByRole("button", { name: /Path & gate/ });
    await flush();
    expect(screen.getByText("Today's motion · 1")).toBeTruthy();
  });

  it("asks for a watch view when the camera has none", async () => {
    vi.mocked(api.cameraZones).mockResolvedValue({ view_id: null, zones: [] });
    const { onAim } = editor({ ...PORCH, view: null, watch_view: null });
    fireEvent.click(await screen.findByRole("button", { name: "Aim Porch" }));
    expect(onAim).toHaveBeenCalled();
  });
});

describe("a zone's rules", () => {
  it("saves what it alerts on, how long, when and who hears", async () => {
    vi.spyOn(api, "updateCameraZone").mockResolvedValue(PATH);
    const onDone = vi.fn();
    render(<ZoneRulesSheet camera={PORCH} zone={PATH} onDone={onDone} />);
    fireEvent.click(screen.getByRole("button", { name: "Package" }));
    fireEvent.click(
      within(screen.getByRole("group", { name: "Only if it stays" })).getByText("30 s"),
    );
    fireEvent.click(screen.getByText("Set hours"));
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "07:00" } });
    const then = screen.getByRole("group", { name: "Then" });
    fireEvent.click(within(then).getByRole("button", { name: "Tell me" }));
    expect(screen.getByText("No jerv, just “Person at Path & gate”")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(api.updateCameraZone).toHaveBeenCalledWith("porch", "z-path", {
      name: "Path & gate",
      rule: {
        classes: ["person", "package"],
        min_dwell_s: 30,
        hours: { start: "07:00", end: "20:00" },
        action: "notify",
      },
    });
    expect(onDone).toHaveBeenCalledWith("Saved Path & gate");
  });

  it("offers the door's sounds and the answer switch to a watch zone only", async () => {
    vi.spyOn(api, "updateCameraZone").mockResolvedValue(PATH);
    render(<ZoneRulesSheet camera={PORCH} zone={PATH} onDone={vi.fn()} />);
    expect(
      await screen.findByText(/Does nothing yet: this camera's door is set to Just alert me/),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Knock" }));
    expect(screen.getByText(/heard by the camera's microphone/)).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Answer at the door" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(api.updateCameraZone).toHaveBeenCalledWith("porch", "z-path", {
      name: "Path & gate",
      rule: expect.objectContaining({ classes: ["person", "knock"], answer: true }),
    });
  });

  it("says what answering does once the camera's door answers", async () => {
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "porch",
      settings: { ...SETTINGS, answer_door: true },
      has_webhook: false,
      detector_ready: true,
    });
    render(<ZoneRulesSheet camera={PORCH} zone={PATH} onDone={vi.fn()} />);
    expect(await screen.findByText(/jerv talks to whoever it is/)).toBeTruthy();
  });

  it("can't save a watch zone that alerts on nothing", () => {
    render(<ZoneRulesSheet camera={PORCH} zone={PATH} onDone={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Person" }));
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("narrows an ignore zone to some things", async () => {
    vi.spyOn(api, "updateCameraZone").mockResolvedValue(STREET);
    render(<ZoneRulesSheet camera={PORCH} zone={STREET} onDone={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Only some things" }));
    expect(screen.queryByRole("button", { name: "Knock" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Animal" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(api.updateCameraZone).toHaveBeenCalledWith("porch", "z-street", {
      name: "Street",
      rule: { classes: ["vehicle", "animal"] },
    });
  });

  it("deletes on a second tap, and says why a save was refused", async () => {
    vi.spyOn(api, "deleteCameraZone").mockResolvedValue();
    vi.spyOn(api, "updateCameraZone").mockRejectedValue(
      new ApiError(422, "a zone needs some area"),
    );
    const onDone = vi.fn();
    render(<ZoneRulesSheet camera={PORCH} zone={PATH} onDone={onDone} />);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("a zone needs some area")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(api.deleteCameraZone).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again" }));
    await flush();
    expect(api.deleteCameraZone).toHaveBeenCalledWith("porch", "z-path");
    expect(onDone).toHaveBeenCalledWith("Deleted Path & gate");
  });
});

function eventPage(id = "e1") {
  const props = {
    onBack: vi.fn(),
    onOpenSession: vi.fn(),
    onAim: vi.fn(),
    onZones: vi.fn(),
    onNotice: vi.fn(),
  };
  render(<EventPage eventId={id} {...props} />);
  return props;
}

describe("the event a motion alert opens", () => {
  it("shows the still with its box and zone, jerv's take, and its ways on", async () => {
    vi.spyOn(api, "motionEvent").mockResolvedValue(ev());
    const props = eventPage();
    expect(await screen.findByText("Person 91%")).toBeTruthy();
    expect(screen.getByText("A person at the gate, holding a box.")).toBeTruthy();
    expect(screen.getByText("woke jerv · told you")).toBeTruthy();
    await flush();
    expect(document.querySelector(".mo-zone.hi")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ask jerv" }));
    expect(props.onOpenSession).toHaveBeenCalledWith("s-alerts");
    fireEvent.click(screen.getByRole("button", { name: "Look now" }));
    expect(props.onAim).toHaveBeenCalledWith("porch");
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(props.onBack).toHaveBeenCalled();
  });

  it("has no Ask jerv when jerv wasn't woken", async () => {
    vi.spyOn(api, "motionEvent").mockResolvedValue(
      ev({ outcome: "notify", alert_session_id: null, jerv_said: "" }),
    );
    eventPage();
    await screen.findByText("told you");
    expect(screen.queryByRole("button", { name: "Ask jerv" })).toBeNull();
    expect(screen.queryByText("jerv looked")).toBeNull();
  });

  it("makes an ignore zone around the box from Not interesting", async () => {
    vi.spyOn(api, "motionEvent").mockResolvedValue(ev());
    vi.spyOn(api, "createCameraZone").mockResolvedValue({ ...STREET, name: "Anything here" });
    const props = eventPage();
    fireEvent.click(await screen.findByRole("button", { name: /Not interesting/ }));
    await flush();
    fireEvent.click(screen.getByRole("radio", { name: /People in this spot/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(api.createCameraZone).toHaveBeenCalledWith(
      "porch",
      expect.objectContaining({
        kind: "ignore",
        points: [
          [46, 36],
          [59, 36],
          [59, 74],
          [46, 74],
        ],
        rule: { classes: ["person"] },
        view_id: "v-gate",
      }),
    );
    expect(props.onNotice).toHaveBeenCalledWith("Made ignore zone Anything here");
  });

  it("sets the zone to just log from Not interesting", async () => {
    vi.spyOn(api, "motionEvent").mockResolvedValue(ev());
    vi.spyOn(api, "updateCameraZone").mockResolvedValue(PATH);
    const props = eventPage();
    fireEvent.click(await screen.findByRole("button", { name: /Not interesting/ }));
    await flush();
    fireEvent.click(screen.getByRole("radio", { name: /Path & gate: just log/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(api.updateCameraZone).toHaveBeenCalledWith("porch", "z-path", {
      rule: { classes: ["person"], min_dwell_s: 2, hours: null, action: "log" },
    });
    expect(props.onNotice).toHaveBeenCalledWith("Path & gate now just logs");
  });

  it("offers nothing it can't do for motion with no box and no zone", async () => {
    vi.spyOn(api, "motionEvent").mockResolvedValue(
      ev({ box: null, zone_id: null, zone_name: null, classes: ["motion"] }),
    );
    eventPage();
    fireEvent.click(await screen.findByRole("button", { name: /Not interesting/ }));
    await flush();
    for (const r of screen.getAllByRole("radio"))
      expect((r as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Nothing here fits this one/)).toBeTruthy();
  });

  it("forgets the last event's zones when it opens another", async () => {
    vi.spyOn(api, "motionEvent").mockImplementation(async (id) =>
      id === "e1" ? ev() : ev({ id: "e2", camera_id: "yard", camera_name: "Yard" }),
    );
    const props = {
      onBack: vi.fn(),
      onOpenSession: vi.fn(),
      onAim: vi.fn(),
      onZones: vi.fn(),
      onNotice: vi.fn(),
    };
    const { rerender } = render(<EventPage eventId="e1" {...props} />);
    await screen.findByText("Person 91%");
    await flush();
    expect(document.querySelector(".mo-zone.hi")).toBeTruthy();
    // The yard's zones never arrive; the porch's zone of the same id must not stand in.
    vi.mocked(api.cameraZones).mockReturnValue(new Promise(() => {}));
    rerender(<EventPage eventId="e2" {...props} />);
    await screen.findByText(/Yard ·/);
    await flush();
    expect(document.querySelector(".mo-zone.hi")).toBeNull();
  });

  it("says an event that aged out is gone", async () => {
    vi.spyOn(api, "motionEvent").mockRejectedValue(new ApiError(404, "no such event"));
    eventPage();
    await waitFor(() => expect(screen.getByText(/That event is gone/)).toBeTruthy());
  });
});

describe("the Dropped sheet", () => {
  it("says why, shows some of them, and opens the zones", () => {
    const onZones = vi.fn();
    const onOpen = vi.fn();
    const drops = [
      ev({ id: "d1", outcome: "dropped", reason: "ignore_zone", zone_name: "Street" }),
      ev({ id: "d2", outcome: "dropped", reason: "ignore_zone", zone_name: "Street" }),
      ev({ id: "d3", outcome: "dropped", reason: "nothing_found", zone_name: null }),
    ];
    render(<DroppedSheet events={drops} onOpen={onOpen} onZones={onZones} onClose={vi.fn()} />);
    expect(screen.getByText("Street (ignore zone)")).toBeTruthy();
    expect(screen.getByText("Nothing found")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: /Vehicle|Person/ })[0] as HTMLElement);
    expect(onOpen).toHaveBeenCalledWith(drops[0]);
    fireEvent.click(screen.getByRole("button", { name: /Edit Porch's zones/ }));
    expect(onZones).toHaveBeenCalledWith("porch");
  });
});

describe("the object model and packages at the door", () => {
  const DOOR = {
    id: "v-door",
    camera_id: "porch",
    name: "Door",
    pan_pct: 10,
    tilt_pct: 30,
    is_watch: false,
  };
  const STEP: CameraZone = { ...PATH, id: "z-step", view_id: "v-door", name: "Step" };

  beforeEach(() => {
    vi.spyOn(api, "cameraViews").mockResolvedValue([
      { ...DOOR, id: "v-gate", name: "Gate", is_watch: true },
      DOOR,
    ]);
  });

  it("switches the object model off, and says when it isn't answering", async () => {
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "porch",
      settings: SETTINGS,
      has_webhook: false,
      detector_ready: false,
    });
    detection();
    const model = await screen.findByRole("switch", { name: "Object model" });
    expect(screen.getByText(/^Not answering/)).toBeTruthy();
    fireEvent.click(model);
    await flush();
    expect(api.saveMotionSettings).toHaveBeenCalledWith(
      "porch",
      expect.objectContaining({ detector: false }),
    );
  });

  it("turns package alerts on and picks a door view, then an area on it", async () => {
    vi.mocked(api.cameraZones).mockImplementation(async (_id, view) =>
      view === "v-door"
        ? { view_id: "v-door", zones: [STEP] }
        : { view_id: "v-gate", zones: [PATH, STREET] },
    );
    detection();
    expect(screen.queryByRole("group", { name: "Door view" })).toBeNull();
    fireEvent.click(await screen.findByRole("switch", { name: "Package alerts" }));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ packages: expect.objectContaining({ enabled: true }) }),
    );
    const view = screen.getByRole("group", { name: "Door view" });
    expect(within(view).getByRole("button", { name: "Watch view (Gate)" })).toBeTruthy();
    fireEvent.click(within(view).getByRole("button", { name: "Door" }));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({
        packages: expect.objectContaining({ view_id: "v-door", zone_id: null }),
      }),
    );
    const area = screen.getByRole("group", { name: "Door area" });
    fireEvent.click(await within(area).findByRole("button", { name: "Step" }));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ packages: expect.objectContaining({ zone_id: "z-step" }) }),
    );
    const still = screen.getByRole("group", { name: "Still there after" });
    fireEvent.click(within(still).getByRole("button", { name: "4 h" }));
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith(
      "porch",
      expect.objectContaining({ packages: expect.objectContaining({ still_out_after_h: 4 }) }),
    );
  });

  it("says package alerts need the object model", async () => {
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "porch",
      settings: { ...SETTINGS, detector: false, packages: { ...SETTINGS.packages, enabled: true } },
      has_webhook: false,
      detector_ready: true,
    });
    detection();
    expect(await screen.findByText(/Needs the object model on/)).toBeTruthy();
  });

  it("says package alerts need the stream when the box has no camaudio relay", async () => {
    const on = { ...SETTINGS, packages: { ...SETTINGS.packages, enabled: true } };
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "porch",
      settings: on,
      has_webhook: false,
      detector_ready: true,
      stream_ready: false,
    });
    detection();
    expect(await screen.findByText(/the camaudio relay/)).toBeTruthy();
    expect(screen.getByText(/instead of going back to the watch view/)).toBeTruthy();
  });

  it("says nothing of the stream when the box reads it", async () => {
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "porch",
      settings: { ...SETTINGS, packages: { ...SETTINGS.packages, enabled: true } },
      has_webhook: false,
      detector_ready: true,
      stream_ready: true,
    });
    detection();
    await screen.findByRole("group", { name: "Door view" });
    expect(screen.queryByText(/the camaudio relay/)).toBeNull();
  });
});

describe("the package visit an alert opens", () => {
  const VISIT: PackageVisit = {
    id: "p1",
    camera_id: "porch",
    camera_name: "Porch",
    view_id: null,
    state: "left",
    reason: "",
    before_image_id: "b1",
    after_image_id: "a1",
    box: { x: 40, y: 60, w: 10, h: 10 },
    started_at: new Date().toISOString(),
    last_seen_at: new Date().toISOString(),
    checked_at: new Date().toISOString(),
    told_at: new Date().toISOString(),
    reminded_at: null,
    closed_at: null,
    alert_session_id: "s-alerts",
    jerv_said: "PACKAGE: A brown box on the step.",
    created_at: new Date().toISOString(),
  };

  it("shows the after still with the new thing boxed, the before still and jerv's line", async () => {
    vi.spyOn(api, "packageVisit").mockResolvedValue(VISIT);
    const onOpenSession = vi.fn();
    const onAim = vi.fn();
    render(
      <PackagePage packageId="p1" onBack={vi.fn()} onOpenSession={onOpenSession} onAim={onAim} />,
    );
    expect(await screen.findByAltText("Porch after the visit")).toBeTruthy();
    expect(screen.getByAltText("Porch before the visit")).toBeTruthy();
    expect(screen.getByText("New")).toBeTruthy();
    expect(screen.getByText("Package left")).toBeTruthy();
    expect(screen.getByText("A brown box on the step.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ask jerv" }));
    expect(onOpenSession).toHaveBeenCalledWith("s-alerts");
    fireEvent.click(screen.getByRole("button", { name: "Look now" }));
    expect(onAim).toHaveBeenCalledWith("porch");
  });

  it("says a visit that aged out is gone", async () => {
    vi.spyOn(api, "packageVisit").mockRejectedValue(new ApiError(404, "no such package visit"));
    render(<PackagePage packageId="p1" onBack={vi.fn()} onOpenSession={vi.fn()} onAim={vi.fn()} />);
    expect(await screen.findByText(/That visit is gone/)).toBeTruthy();
  });
});
