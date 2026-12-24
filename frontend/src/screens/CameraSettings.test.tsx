import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type CameraSetting, type DetectionSettings, api } from "../api/client";
import { CameraAlerts, CameraLines, camerasSummary, useCameras } from "./CameraSettings";

function Cameras() {
  const c = useCameras();
  return (
    <>
      <p>{camerasSummary(c.cameras)}</p>
      <CameraLines c={c} />
    </>
  );
}

const line = (name: RegExp) => screen.getByRole("button", { name });

// What has to hold: the list never shows a password, an edit that leaves the password blank
// sends none (so the box keeps it), a 422 from the box is shown in its words, Remove takes two
// taps, and Test shows the camera's still or its error.

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const PORCH: CameraSetting = {
  id: "c1",
  name: "Porch",
  host: "192.168.1.40",
  user: "root",
  has_password: true,
};

interface Opts {
  cameras?: CameraSetting[];
  putStatus?: number;
  test?: unknown;
}

function fakeBox(opts: Opts = {}) {
  const state = { cameras: opts.cameras ?? [PORCH] };
  const calls: { method: string; path: string; body?: unknown }[] = [];
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path, body });
    if (path === "/api/settings/cameras" && method === "GET") return json(state);
    if (path === "/api/settings/cameras" && method === "PUT") {
      if (opts.putStatus === 422) return json({ detail: "a camera's address must be its IP" }, 422);
      if (opts.putStatus) return json({ detail: "boom" }, opts.putStatus);
      const sent = body.cameras as {
        id?: string;
        name: string;
        host: string;
        user: string;
        password?: string;
      }[];
      state.cameras = sent.map((c, i) => ({
        id: c.id ?? `new${i}`,
        name: c.name,
        host: c.host,
        user: c.user,
        has_password: Boolean(c.password) || Boolean(c.id),
      }));
      return json(state);
    }
    if (path === "/api/settings/cameras/test") {
      return json(
        opts.test ?? {
          ok: true,
          detail: "Got a still and the position (pan 50%, tilt 50%).",
          image: "data:image/jpeg;base64,AAAA",
          pan_pct: 50,
          tilt_pct: 50,
        },
      );
    }
    return json({ detail: "unexpected" }, 500);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { state, calls };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Device settings → Cameras", () => {
  it("lists the saved cameras without a password", async () => {
    fakeBox();
    render(<Cameras />);
    const row = await screen.findByRole("button", { name: /^Porch/ });
    expect(row).toHaveTextContent("192.168.1.40");
    expect(screen.getByText("1 set up")).toBeInTheDocument();
    expect(screen.queryByText(/no password/)).toBeNull();
    // The password field opens with the line, and is never filled in.
    fireEvent.click(row);
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });

  it("says none are set up and adds one with its password", async () => {
    const { calls } = fakeBox({ cameras: [] });
    render(<Cameras />);
    expect(await screen.findByText("None")).toBeInTheDocument();
    fireEvent.click(line(/^Add a camera/));
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: " Garage " } });
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "10.0.0.9" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(save);
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: "PUT",
        path: "/api/settings/cameras",
        body: { cameras: [{ name: "Garage", host: "10.0.0.9", user: "root", password: "pw" }] },
      }),
    );
    expect(await screen.findByRole("button", { name: /^Garage/ })).toBeInTheDocument();
    // The Add form starts over blank for the next one.
    expect(screen.getByLabelText("Name")).toHaveValue("");
  });

  it("an edit with a blank password sends none, so the saved one is kept", async () => {
    const { calls } = fakeBox();
    render(<Cameras />);
    fireEvent.click(await screen.findByRole("button", { name: /^Porch/ }));
    expect(screen.getByLabelText("Password")).toHaveAttribute("placeholder", "•••••• (saved)");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Front porch" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: "PUT",
        path: "/api/settings/cameras",
        body: {
          cameras: [{ id: "c1", name: "Front porch", host: "192.168.1.40", user: "root" }],
        },
      }),
    );
  });

  it("shows the box's words when a save is refused", async () => {
    fakeBox({ cameras: [], putStatus: 422 });
    render(<Cameras />);
    await screen.findByText("None");
    fireEvent.click(line(/^Add a camera/));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Out" } });
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "8.8.8.8" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("a camera's address must be its IP")).toBeInTheDocument();
  });

  it("says a save failed for any other reason", async () => {
    fakeBox({ putStatus: 500 });
    render(<Cameras />);
    fireEvent.click(await screen.findByRole("button", { name: /^Porch/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove Porch?" }));
    expect(await screen.findByText("Could not save.")).toBeInTheDocument();
  });

  it("removes a camera on the second tap", async () => {
    const { calls } = fakeBox();
    render(<Cameras />);
    fireEvent.click(await screen.findByRole("button", { name: /^Porch/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Remove Porch?" }));
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: "PUT",
        path: "/api/settings/cameras",
        body: { cameras: [] },
      }),
    );
    expect(await screen.findByText("None")).toBeInTheDocument();
  });

  it("Test shows what the camera sees", async () => {
    const { calls } = fakeBox();
    render(<Cameras />);
    fireEvent.click(await screen.findByRole("button", { name: /^Porch/ }));
    fireEvent.click(screen.getByRole("button", { name: "Test" }));
    const still = await screen.findByRole("img", { name: "What the camera sees" });
    expect(still).toHaveAttribute("src", "data:image/jpeg;base64,AAAA");
    expect(screen.getByText(/pan 50%, tilt 50%/)).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "POST",
      path: "/api/settings/cameras/test",
      body: { id: "c1", name: "Porch", host: "192.168.1.40", user: "root" },
    });
  });

  it("Test shows a camera's error with no still", async () => {
    fakeBox({
      test: {
        ok: false,
        detail: "No still: the camera refused the user name or password.",
        image: null,
        pan_pct: null,
        tilt_pct: null,
      },
    });
    render(<Cameras />);
    await screen.findByText("1 set up");
    fireEvent.click(line(/^Add a camera/));
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "192.168.1.50" } });
    fireEvent.click(screen.getByRole("button", { name: "Test" }));
    const error = await screen.findByText(/refused the user name or password/);
    expect(error).toHaveClass("settings-error");
    expect(screen.queryByRole("img")).toBeNull();
    // Folding the line away is how an add is abandoned.
    fireEvent.click(line(/^Add a camera/));
    expect(screen.queryByLabelText("Address")).toBeNull();
  });
});

// A camera's alert basics, moved from its motion page (CameraMotion.test.tsx now asserts they are
// gone there). Saved as that page saved them: the slider once it settles, the newest answer wins,
// and a refusal falls back to what the box last confirmed.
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

async function flush() {
  await act(async () => {
    for (let i = 0; i < 8; i++) await Promise.resolve();
  });
}

describe("Device settings → Cameras → a camera's alerts", () => {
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
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("sits on the camera's own line, beside its address", async () => {
    fakeBox();
    vi.mocked(api.motionSettings).mockResolvedValue({
      camera_id: "c1",
      settings: SETTINGS,
      has_webhook: false,
      detector_ready: true,
    });
    render(<Cameras />);
    fireEvent.click(await screen.findByRole("button", { name: /^Porch/ }));
    const alerts = await screen.findByRole("region", { name: "Alerts" });
    expect(await within(alerts).findByRole("switch", { name: "Detection" })).toBeTruthy();
    expect(api.motionSettings).toHaveBeenCalledWith("c1");
  });

  it("turns detection off at once", async () => {
    render(<CameraAlerts cameraId="porch" />);
    const on = await screen.findByRole("switch", { name: "Detection" });
    expect(on.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(on);
    await flush();
    expect(api.saveMotionSettings).toHaveBeenCalledWith("porch", { ...SETTINGS, enabled: false });
    expect(on.getAttribute("aria-checked")).toBe("false");
  });

  it("turns quiet hours on with a default window and asks what they do", async () => {
    render(<CameraAlerts cameraId="porch" />);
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
    render(<CameraAlerts cameraId="porch" />);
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
    render(<CameraAlerts cameraId="porch" />);
    const slider = await screen.findByRole("slider", { name: "Sensitivity" });
    fireEvent.change(slider, { target: { value: "70" } });
    fireEvent.click(screen.getByRole("switch", { name: "Quiet hours" }));
    await flush();
    await act(async () => {
      vi.advanceTimersByTime(700);
    });
    await flush();
    expect(api.saveMotionSettings).toHaveBeenLastCalledWith("porch", {
      ...SETTINGS,
      sensitivity: 70,
      quiet_hours: { start: "23:00", end: "06:30" },
    });
  });

  it("saves a slider still settling when the line closes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { unmount } = render(<CameraAlerts cameraId="porch" />);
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
    render(<CameraAlerts cameraId="porch" />);
    fireEvent.click(await screen.findByRole("switch", { name: "Quiet hours" }));
    fireEvent.click(screen.getByRole("switch", { name: "Detection" }));
    answers[1]?.(SETTINGS);
    await flush();
    answers[0]?.(SETTINGS);
    await flush();
    // The first save's answer (detection still on) must not undo the second's.
    expect(screen.getByRole("switch", { name: "Detection" }).getAttribute("aria-checked")).toBe(
      "false",
    );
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
    render(<CameraAlerts cameraId="porch" />);
    fireEvent.click(await screen.findByRole("switch", { name: "Quiet hours" }));
    fireEvent.click(screen.getByRole("switch", { name: "Detection" }));
    answers[0]?.ok(SETTINGS);
    await flush();
    expect(screen.getByRole("switch", { name: "Detection" }).getAttribute("aria-checked")).toBe(
      "false",
    );
    answers[1]?.no(new Error("down"));
    await flush();
    expect(screen.getByText("Couldn't save: down")).toBeTruthy();
    expect(screen.getByRole("switch", { name: "Detection" }).getAttribute("aria-checked")).toBe(
      "true",
    );
    expect(screen.getByRole("switch", { name: "Quiet hours" }).getAttribute("aria-checked")).toBe(
      "true",
    );
  });

  it("says so when the settings can't be read", async () => {
    vi.mocked(api.motionSettings).mockRejectedValue(new Error("motion detection is not running"));
    render(<CameraAlerts cameraId="porch" />);
    expect(
      await screen.findByText(
        "Couldn't read the detection settings: motion detection is not running",
      ),
    ).toBeTruthy();
  });
});
