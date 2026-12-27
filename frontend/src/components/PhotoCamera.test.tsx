import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { StartCamera } from "../faceCam";
import { PhotoCamera, zoomStops } from "./PhotoCamera";

const still = { jpeg: new Blob(["x"], { type: "image/jpeg" }), width: 4, height: 3 };

function open(camera: StartCamera, onPhoneCamera = vi.fn()) {
  const onPhoto = vi.fn();
  render(
    <PhotoCamera
      camera={camera}
      onPhoto={onPhoto}
      onClose={() => undefined}
      onPhoneCamera={onPhoneCamera}
    />,
  );
  return { onPhoto, onPhoneCamera };
}

describe("zoomStops", () => {
  it("offers the usual stops inside the lens's range, starting at its widest", () => {
    expect(zoomStops({ min: 1, max: 8 })).toEqual([1, 2, 5]);
    expect(zoomStops({ min: 0.5, max: 10 })).toEqual([0.5, 1, 2, 5, 10]);
    expect(zoomStops({ min: 1, max: 1.5 })).toEqual([1]);
  });
});

describe("PhotoCamera", () => {
  it("takes a still once the viewfinder plays, and asks for zoom", async () => {
    const grab = vi.fn(async () => still);
    const camera = vi.fn<StartCamera>(async () => ({ stream: null, stop: vi.fn(), grab }));
    const { onPhoto } = open(camera);
    await act(async () => undefined);
    expect(camera.mock.calls[0]?.[3]).toEqual({ zoom: true });
    const shutter = screen.getByRole("button", { name: "Take photo" });
    expect(shutter).toBeDisabled();
    const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
    vi.spyOn(video, "pause").mockImplementation(() => undefined);
    fireEvent.playing(video);
    await act(async () => fireEvent.click(shutter));
    expect(onPhoto).toHaveBeenCalledTimes(1);
    expect(onPhoto.mock.calls[0]?.[0].name).toBe("meal.jpg");
  });

  it("runs the viewfinder on when no frame came, rather than freezing on it", async () => {
    const camera: StartCamera = async () => ({
      stream: null,
      stop: vi.fn(),
      grab: vi.fn(async () => null),
    });
    const { onPhoto } = open(camera);
    await act(async () => undefined);
    const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
    vi.spyOn(video, "pause").mockImplementation(() => undefined);
    const play = vi.spyOn(video, "play").mockImplementation(async () => undefined);
    fireEvent.playing(video);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
    expect(onPhoto).not.toHaveBeenCalled();
    expect(play).toHaveBeenCalledTimes(1);
  });

  it("shows the lens's zoom stops and sets the one tapped", async () => {
    const set = vi.fn(async () => undefined);
    const camera: StartCamera = async () => ({
      stream: null,
      stop: vi.fn(),
      grab: vi.fn(),
      zoom: { min: 1, max: 10, set },
    });
    open(camera);
    await act(async () => undefined);
    const two = screen.getByRole("button", { name: "2×" });
    expect(screen.getByRole("button", { name: "1×" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(two);
    expect(set).toHaveBeenCalledWith(2);
    expect(two).toHaveAttribute("aria-pressed", "true");
  });

  it("offers the phone's camera when ours won't open", async () => {
    const camera: StartCamera = async () => {
      throw new Error("NotAllowedError");
    };
    const { onPhoneCamera } = open(camera);
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn’t open the camera");
    fireEvent.click(screen.getByRole("button", { name: "Use the phone camera" }));
    expect(onPhoneCamera).toHaveBeenCalledTimes(1);
  });

  it("stops the camera when it closes", async () => {
    const stop = vi.fn();
    const camera: StartCamera = async () => ({ stream: null, stop, grab: vi.fn() });
    const { unmount } = render(
      <PhotoCamera
        camera={camera}
        onPhoto={vi.fn()}
        onClose={() => undefined}
        onPhoneCamera={vi.fn()}
      />,
    );
    await act(async () => undefined);
    unmount();
    expect(stop).toHaveBeenCalledTimes(1);
  });
});
