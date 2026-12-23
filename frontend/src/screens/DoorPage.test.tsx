import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError,
  type CameraStatus,
  type DetectionSettings,
  type DoorTalk,
  api,
} from "../api/client";
import { startRecording } from "../voiceMessage";
import { DoorPage } from "./DoorPage";

const recorder = { stop: vi.fn(), cancel: vi.fn() };
vi.mock("../voiceMessage", () => ({
  PANEL_RATE: 16000,
  MAX_MESSAGE_MS: 30_000,
  startRecording: vi.fn(async () => recorder),
}));

const CAM: CameraStatus = {
  id: "a1b2c3d4e5f6",
  name: "Porch",
  online: true,
  detail: "",
  pan_pct: 48,
  tilt_pct: 40,
  view: null,
  watch_view: "Gate",
};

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
  cast_live: false,
  cast_tvs: [],
  listen: false,
  answer_door: true,
  answer_wait_s: 20,
  detector: true,
  packages: {
    enabled: false,
    view_id: null,
    zone_id: null,
    gone_after_s: 60,
    still_out_after_h: null,
    tell_taken: false,
  },
};

function talk(over: Partial<DoorTalk> = {}): DoorTalk {
  return {
    id: "t1",
    camera_id: CAM.id,
    camera_name: "Porch",
    event_id: null,
    started_by: "owner",
    live: true,
    taken_over: false,
    end_reason: "",
    summary: "",
    lines: [
      { who: "jerv", text: "Hi, I'm the house assistant." },
      { who: "visitor", text: "Checking meters on the street." },
    ],
    audio_s: null,
    created_at: new Date(Date.now() - 41_000).toISOString(),
    ended_at: null,
    ...over,
  };
}

function renderPage(props: Partial<Parameters<typeof DoorPage>[0]> = {}) {
  const all = {
    camera: CAM,
    stillUrl: "blob:still",
    onLook: vi.fn(),
    onBack: vi.fn(),
    onNotice: vi.fn(),
    ...props,
  };
  render(<DoorPage {...all} />);
  return all;
}

beforeEach(() => {
  vi.spyOn(api, "doorState").mockResolvedValue({
    waiting: false,
    answers_in_s: null,
    talk_id: null,
  });
  vi.spyOn(api, "motionSettings").mockResolvedValue({
    camera_id: CAM.id,
    settings: SETTINGS,
    has_webhook: false,
    detector_ready: true,
  });
  recorder.stop.mockReset();
  recorder.cancel.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("before anyone answers", () => {
  it("offers both choices, and starts the one picked under the alert's event", async () => {
    vi.spyOn(api, "startDoorTalk").mockResolvedValue(talk());
    vi.spyOn(api, "doorTalk").mockResolvedValue(talk());
    const props = renderPage({ eventId: "e1" });
    expect(await screen.findByText(/Jerv says first/)).toBeTruthy();
    expect(props.onLook).toHaveBeenCalled();
    const jerv = await screen.findByRole("button", { name: /Let jerv answer/ });
    await waitFor(() => expect((jerv as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(jerv);
    await waitFor(() =>
      expect(api.startDoorTalk).toHaveBeenCalledWith(CAM.id, { mode: "jerv", event_id: "e1" }),
    );
    expect(await screen.findByText("Checking meters on the street.")).toBeTruthy();
  });

  it("counts down jerv's answer, and Don't answer stops it", async () => {
    vi.mocked(api.doorState).mockResolvedValue({ waiting: true, answers_in_s: 14, talk_id: null });
    vi.spyOn(api, "holdDoor").mockResolvedValue();
    const props = renderPage();
    expect(await screen.findByText(/Jerv answers in 1[34] s if you don't pick/)).toBeTruthy();
    vi.mocked(api.doorState).mockResolvedValue({
      waiting: false,
      answers_in_s: null,
      talk_id: null,
    });
    fireEvent.click(screen.getByRole("button", { name: "Don't answer" }));
    await waitFor(() => expect(api.holdDoor).toHaveBeenCalledWith(CAM.id));
    await waitFor(() => expect(props.onNotice).toHaveBeenCalledWith("Jerv won't answer this one"));
    await waitFor(() => expect(screen.queryByText(/Jerv answers in/)).toBeNull());
  });

  it("shows what is running when someone else chose first", async () => {
    vi.spyOn(api, "startDoorTalk").mockRejectedValue(new ApiError(409, "busy"));
    vi.spyOn(api, "doorTalk").mockResolvedValue(talk());
    const props = renderPage();
    const me = await screen.findByRole("button", { name: /Talk myself/ });
    await waitFor(() => expect((me as HTMLButtonElement).disabled).toBe(false));
    vi.mocked(api.doorState).mockResolvedValue({
      waiting: false,
      answers_in_s: null,
      talk_id: "t1",
    });
    fireEvent.click(me);
    expect(await screen.findByText("Checking meters on the street.")).toBeTruthy();
    expect(props.onNotice).not.toHaveBeenCalled();
  });
});

describe("a conversation", () => {
  beforeEach(() => {
    vi.mocked(api.doorState).mockResolvedValue({
      waiting: false,
      answers_in_s: null,
      talk_id: "t1",
    });
  });

  it("lets the owner take over from jerv, or end it", async () => {
    vi.spyOn(api, "doorTalk").mockResolvedValue(talk());
    vi.spyOn(api, "doorTalkAct").mockResolvedValue();
    renderPage();
    expect(await screen.findByText("Checking meters on the street.")).toBeTruthy();
    expect(screen.getByText(/rec 0:4\d/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Talk myself.*jerv stops at once/ }));
    await waitFor(() => expect(api.doorTalkAct).toHaveBeenCalledWith("t1", "take-over"));
    fireEvent.click(screen.getByRole("button", { name: "End" }));
    await waitFor(() => expect(api.doorTalkAct).toHaveBeenCalledWith("t1", "end"));
  });

  it("talks while held, hands back, and says what's typed", async () => {
    vi.spyOn(api, "doorTalk").mockResolvedValue(talk({ taken_over: true }));
    vi.spyOn(api, "doorTalkAct").mockResolvedValue();
    vi.spyOn(api, "doorClip").mockResolvedValue(1.2);
    vi.spyOn(api, "doorSay").mockResolvedValue(2);
    recorder.stop.mockResolvedValue(new Int16Array([5, 6]).buffer);
    renderPage();
    const ptt = await screen.findByRole("button", { name: /Hold to talk/ });
    await act(async () => {
      fireEvent.pointerDown(ptt, { pointerId: 1 });
    });
    expect(await screen.findByRole("button", { name: /Talking/ })).toBeTruthy();
    await act(async () => {
      fireEvent.pointerUp(ptt, { pointerId: 1 });
    });
    await waitFor(() => expect(api.doorClip).toHaveBeenCalled());
    const [id, wav] = vi.mocked(api.doorClip).mock.calls[0] ?? [];
    expect(id).toBe("t1");
    expect((wav as Blob).type).toBe("audio/wav");
    expect((wav as Blob).size).toBe(44 + 4);

    fireEvent.change(screen.getByLabelText("Type something to say at the door"), {
      target: { value: "  On my way  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Say it" }));
    await waitFor(() => expect(api.doorSay).toHaveBeenCalledWith("t1", "On my way"));

    fireEvent.click(screen.getByRole("button", { name: /Hand back to jerv/ }));
    await waitFor(() => expect(api.doorTalkAct).toHaveBeenCalledWith("t1", "hand-back"));
  });

  it("lets go before the microphone opened: a tap sends nothing and leaves nothing on", async () => {
    vi.spyOn(api, "doorTalk").mockResolvedValue(talk({ taken_over: true }));
    vi.spyOn(api, "doorClip").mockResolvedValue(1);
    renderPage();
    const ptt = await screen.findByRole("button", { name: /Hold to talk/ });
    await act(async () => {
      fireEvent.pointerDown(ptt, { pointerId: 1 });
      fireEvent.pointerUp(ptt, { pointerId: 1 });
    });
    await waitFor(() => expect(recorder.cancel).toHaveBeenCalled());
    expect(recorder.stop).not.toHaveBeenCalled();
    expect(api.doorClip).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /Hold to talk/ })).toBeTruthy();
  });

  it("shuts a microphone that opens after the page has gone", async () => {
    vi.spyOn(api, "doorTalk").mockResolvedValue(talk({ taken_over: true }));
    let open: (r: typeof recorder) => void = () => {};
    vi.mocked(startRecording).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          open = resolve as (r: typeof recorder) => void;
        }),
    );
    const { unmount } = render(
      <DoorPage
        camera={CAM}
        stillUrl={null}
        onLook={vi.fn()}
        onBack={vi.fn()}
        onNotice={vi.fn()}
      />,
    );
    const ptt = await screen.findByRole("button", { name: /Hold to talk/ });
    fireEvent.pointerDown(ptt, { pointerId: 1 });
    unmount();
    await act(async () => open(recorder));
    expect(recorder.cancel).toHaveBeenCalled();
  });

  it("stops itself at the box's 30 seconds and sends what it has", async () => {
    vi.spyOn(api, "doorTalk").mockResolvedValue(talk({ taken_over: true }));
    vi.spyOn(api, "doorClip").mockResolvedValue(30);
    recorder.stop.mockResolvedValue(new Int16Array([1, 2]).buffer);
    renderPage();
    const ptt = await screen.findByRole("button", { name: /Hold to talk/ });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    await act(async () => {
      fireEvent.pointerDown(ptt, { pointerId: 1 });
    });
    await act(async () => {
      vi.advanceTimersByTime(30_000);
    });
    vi.useRealTimers();
    await waitFor(() => expect(api.doorClip).toHaveBeenCalledTimes(1));
  });

  it("drops a press cancelled by the system", async () => {
    vi.spyOn(api, "doorTalk").mockResolvedValue(talk({ taken_over: true }));
    vi.spyOn(api, "doorClip").mockResolvedValue(1);
    renderPage();
    const ptt = await screen.findByRole("button", { name: /Hold to talk/ });
    await act(async () => {
      fireEvent.pointerDown(ptt, { pointerId: 1 });
    });
    expect(await screen.findByRole("button", { name: /Talking/ })).toBeTruthy();
    fireEvent.pointerCancel(ptt, { pointerId: 1 });
    expect(recorder.cancel).toHaveBeenCalled();
    expect(api.doorClip).not.toHaveBeenCalled();
  });

  it("stays up with its summary once it ends", async () => {
    vi.spyOn(api, "doorTalk").mockResolvedValue(talk());
    renderPage();
    expect(await screen.findByText("Checking meters on the street.")).toBeTruthy();
    vi.mocked(api.doorState).mockResolvedValue({
      waiting: false,
      answers_in_s: null,
      talk_id: null,
    });
    vi.mocked(api.doorTalk).mockResolvedValue(
      talk({ live: false, end_reason: "silence", summary: "From the door: meters, side gate" }),
    );
    expect(
      await screen.findByText("From the door: meters, side gate", {}, { timeout: 3000 }),
    ).toBeTruthy();
    // Ended: read once more, then left alone.
    const reads = vi.mocked(api.doorTalk).mock.calls.length;
    await new Promise((r) => setTimeout(r, 1300));
    expect(vi.mocked(api.doorTalk).mock.calls.length).toBe(reads);
    expect(screen.getByRole("button", { name: /Let jerv answer/ })).toBeTruthy();
  });
});

describe("the door's settings", () => {
  it("say when they can't be read", async () => {
    vi.mocked(api.motionSettings).mockRejectedValue(new ApiError(500, "the box is busy"));
    renderPage();
    expect(
      await screen.findByText(/Couldn't read the door's settings: the box is busy/),
    ).toBeTruthy();
  });

  it("switch listening and how jerv answers, keeping the rest", async () => {
    vi.spyOn(api, "saveMotionSettings").mockImplementation(async (_id, s) => ({
      camera_id: CAM.id,
      settings: s,
      has_webhook: false,
      detector_ready: true,
    }));
    renderPage();
    const listen = await screen.findByRole("switch", { name: "Listen at the door" });
    fireEvent.click(listen);
    await waitFor(() =>
      expect(api.saveMotionSettings).toHaveBeenCalledWith(CAM.id, { ...SETTINGS, listen: true }),
    );
    expect(
      (screen.getByLabelText(/Wait for me, then jerv answers/) as HTMLInputElement).checked,
    ).toBe(true);
    fireEvent.click(screen.getByLabelText("Just alert me"));
    await waitFor(() =>
      expect(api.saveMotionSettings).toHaveBeenLastCalledWith(CAM.id, {
        ...SETTINGS,
        listen: true,
        answer_door: false,
      }),
    );
    expect(screen.queryByText(/Couldn't read/)).toBeNull();
    fireEvent.click(screen.getByLabelText("Jerv answers at once"));
    await waitFor(() =>
      expect(api.saveMotionSettings).toHaveBeenLastCalledWith(CAM.id, {
        ...SETTINGS,
        listen: true,
        answer_door: true,
        answer_wait_s: 0,
      }),
    );
  });
});
