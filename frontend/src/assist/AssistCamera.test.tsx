import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AssistCamera } from "./AssistCamera";

describe("AssistCamera", () => {
  it("keeps the viewfinder hidden until its first frame plays", async () => {
    const camera = vi.fn(async () => ({ stream: null, stop: vi.fn(), grab: vi.fn() }));
    render(
      <AssistCamera
        grab={{ current: null }}
        onClose={() => undefined}
        onFail={() => undefined}
        camera={camera as never}
      />,
    );
    await act(async () => undefined);
    const video = screen.getByLabelText("Viewfinder");
    expect(video.classList.contains("on")).toBe(false);
    fireEvent.playing(video);
    expect(video.classList.contains("on")).toBe(true);
  });

  it("holds the viewfinder on the frame it takes, and runs on if it took none", async () => {
    let frame: { jpeg: Blob; width: number; height: number } | null = null;
    const take = vi.fn(async () => frame);
    const camera = vi.fn(async () => ({ stream: null, stop: vi.fn(), grab: take }));
    const grab: { current: (() => Promise<File | null>) | null } = { current: null };
    render(
      <AssistCamera
        grab={grab}
        onClose={() => undefined}
        onFail={() => undefined}
        camera={camera as never}
      />,
    );
    await act(async () => undefined);
    const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
    const pause = vi.spyOn(video, "pause").mockImplementation(() => undefined);
    const play = vi.spyOn(video, "play").mockImplementation(async () => undefined);
    expect(await grab.current?.()).toBeNull();
    expect(pause).toHaveBeenCalledTimes(1);
    expect(play).toHaveBeenCalledTimes(1);
    frame = { jpeg: new Blob(["x"], { type: "image/jpeg" }), width: 1, height: 1 };
    const still = await grab.current?.();
    expect(still?.name).toBe("camera.jpg");
    expect(pause).toHaveBeenCalledTimes(2);
    expect(play).toHaveBeenCalledTimes(1);
    // A grab that fails outright runs on too, never left frozen on a stale frame.
    take.mockRejectedValueOnce(new Error("InvalidStateError"));
    await expect(grab.current?.()).rejects.toThrow("InvalidStateError");
    expect(play).toHaveBeenCalledTimes(2);
  });
});
