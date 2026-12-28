import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { closeTopModalLayer } from "../backLayers";
import type { StartCamera } from "../faceCam";
import { PhotoCamera, chip, zoomStops } from "./PhotoCamera";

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

describe("chip", () => {
  it("shows a lens's float range to one decimal", () => {
    expect(chip(0.6000000238418579)).toBe("0.6");
    expect(chip(2)).toBe("2×");
    expect(chip(5.000001)).toBe("5×");
  });
});

describe("PhotoCamera", () => {
  it("drops a still that finishes encoding after the camera closed", async () => {
    let finish: (f: typeof still) => void = () => undefined;
    const grab = vi.fn(
      () =>
        new Promise<typeof still>((r) => {
          finish = r;
        }),
    );
    const camera: StartCamera = async () => ({ stream: null, stop: vi.fn(), grab });
    const onPhoto = vi.fn();
    const { unmount } = render(
      <PhotoCamera
        camera={camera}
        onPhoto={onPhoto}
        onClose={() => undefined}
        onPhoneCamera={vi.fn()}
      />,
    );
    await act(async () => undefined);
    const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
    vi.spyOn(video, "pause").mockImplementation(() => undefined);
    fireEvent.playing(video);
    fireEvent.click(screen.getByRole("button", { name: "Take photo" }));
    unmount();
    await act(async () => finish(still));
    expect(onPhoto).not.toHaveBeenCalled();
  });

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
    expect(onPhoto.mock.calls[0]?.[0].name).toBe("photo.jpg");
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

  it("lets go of the lens before handing off to the phone's camera", async () => {
    const stop = vi.fn();
    const camera: StartCamera = async () => ({ stream: null, stop, grab: vi.fn() });
    const { onPhoneCamera } = open(camera);
    await act(async () => undefined);
    fireEvent.click(screen.getByRole("button", { name: "Phone camera" }));
    expect(stop).toHaveBeenCalledTimes(1);
    expect(onPhoneCamera).toHaveBeenCalledTimes(1);
    expect(screen.queryByLabelText("Viewfinder")).toBeNull();
  });

  it("opens the phone's photos left of the shutter, letting go of the lens first", async () => {
    const stop = vi.fn();
    const camera: StartCamera = async () => ({ stream: null, stop, grab: vi.fn() });
    const onLibrary = vi.fn();
    render(
      <PhotoCamera
        camera={camera}
        onPhoto={vi.fn()}
        onClose={vi.fn()}
        onPhoneCamera={vi.fn()}
        onLibrary={onLibrary}
      />,
    );
    await act(async () => undefined);
    fireEvent.click(screen.getByRole("button", { name: "Choose from phone" }));
    expect(stop).toHaveBeenCalledTimes(1);
    expect(onLibrary).toHaveBeenCalledTimes(1);
    expect(screen.queryByLabelText("Viewfinder")).toBeNull();
  });

  it("offers no photos button where the screen didn't ask for one", async () => {
    open(async () => ({ stream: null, stop: vi.fn(), grab: vi.fn() }));
    await act(async () => undefined);
    expect(screen.queryByRole("button", { name: "Choose from phone" })).toBeNull();
  });

  it("drops a camera still starting when it hands off, and closes once the page is back", async () => {
    let started: (c: Awaited<ReturnType<StartCamera>>) => void = () => undefined;
    const stop = vi.fn();
    const camera: StartCamera = () =>
      new Promise((r) => {
        started = r;
      });
    const onClose = vi.fn();
    render(
      <PhotoCamera camera={camera} onPhoto={vi.fn()} onClose={onClose} onPhoneCamera={vi.fn()} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Phone camera" }));
    await act(async () => started({ stream: null, stop, grab: vi.fn() }));
    expect(stop).toHaveBeenCalledTimes(1);
    // The dark screen keeps its X, for a picker cancelled without the page losing focus.
    expect(screen.getByRole("button", { name: "Close camera" })).toBeInTheDocument();
    act(() => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("leaves nothing listening once it closes from the dark screen", async () => {
    const camera: StartCamera = async () => ({ stream: null, stop: vi.fn(), grab: vi.fn() });
    const onClose = vi.fn();
    const { unmount } = render(
      <PhotoCamera camera={camera} onPhoto={vi.fn()} onClose={onClose} onPhoneCamera={vi.fn()} />,
    );
    await act(async () => undefined);
    fireEvent.click(screen.getByRole("button", { name: "Phone camera" }));
    unmount();
    window.dispatchEvent(new Event("focus"));
    expect(onClose).not.toHaveBeenCalled();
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

  describe("with a still to review", () => {
    afterEach(() => vi.restoreAllMocks());

    async function shot(onClose = vi.fn()) {
      // jsdom has no object URLs of its own.
      URL.createObjectURL = vi.fn(() => "blob:still");
      URL.revokeObjectURL = vi.fn();
      const stop = vi.fn();
      const grab = vi.fn(async () => still);
      const camera = vi.fn<StartCamera>(async () => ({ stream: null, stop, grab }));
      const onPhoto = vi.fn();
      render(
        <PhotoCamera
          camera={camera}
          onPhoto={onPhoto}
          onClose={onClose}
          onPhoneCamera={vi.fn()}
          onLibrary={vi.fn()}
          review
        />,
      );
      await act(async () => undefined);
      const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
      vi.spyOn(video, "pause").mockImplementation(() => undefined);
      const play = vi.spyOn(video, "play").mockResolvedValue(undefined);
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      return { onPhoto, camera, stop, grab, play, onClose };
    }

    it("holds the shot as a still, with a check to use it and Retake", async () => {
      const { onPhoto } = await shot();
      expect(onPhoto).not.toHaveBeenCalled();
      expect(screen.getByRole("img", { name: "The shot just taken" })).toHaveAttribute(
        "src",
        "blob:still",
      );
      // Nothing that would leave the still: no shutter, flip, phone camera or photos.
      expect(screen.queryByRole("button", { name: "Take photo" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Flip camera" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Phone camera" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Choose from phone" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Use photo" }));
      expect(onPhoto).toHaveBeenCalledTimes(1);
      expect(onPhoto.mock.calls[0]?.[0].name).toBe("photo.jpg");
      expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:still");
    });

    it("goes back to the live view on Retake, keeping the lens it has", async () => {
      const { onPhoto, camera, stop, grab, play } = await shot();
      fireEvent.click(screen.getByRole("button", { name: /Retake/ }));
      expect(screen.queryByRole("img", { name: "The shot just taken" })).toBeNull();
      expect(play).toHaveBeenCalled();
      expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:still");
      // The same lens, never let go: Retake is live at once.
      expect(camera).toHaveBeenCalledTimes(1);
      expect(stop).not.toHaveBeenCalled();
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      expect(grab).toHaveBeenCalledTimes(2);
      fireEvent.click(screen.getByRole("button", { name: "Use photo" }));
      expect(onPhoto).toHaveBeenCalledTimes(1);
    });

    it("takes Back from a still as Retake, and from the live view as close", async () => {
      const { onPhoto, onClose } = await shot();
      act(() => {
        closeTopModalLayer();
      });
      expect(screen.queryByRole("img", { name: "The shot just taken" })).toBeNull();
      expect(onClose).not.toHaveBeenCalled();
      act(() => {
        closeTopModalLayer();
      });
      expect(onClose).toHaveBeenCalledTimes(1);
      expect(onPhoto).not.toHaveBeenCalled();
    });

    it("lets go of a still the camera closes over", async () => {
      await shot();
      // The camera unmounts with its still up: backed out of, or the screen left.
      cleanup();
      expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:still");
    });
  });
});
