import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { type ReactNode, useCallback } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { closeTopModalLayer, useModalLayerCount } from "../backLayers";
import type { StartCamera } from "../faceCam";
import { encodeJpeg, thumbnail } from "../photoEncode";
import { useBackGesture } from "../useBackGesture";
import { PhotoCamera, type Shot, chip, zoomStops } from "./PhotoCamera";

// The encode is held open by each test, to show what is up before the JPEG is.
vi.mock("../photoEncode", () => ({ encodeJpeg: vi.fn(), thumbnail: vi.fn(() => "data:thumb") }));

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
    // The dark screen keeps its X, for a picker canceled without the page losing focus.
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

    // App's own wiring: the open layers mirrored into history, a popstate closing the top one.
    function WithBack({ children }: { children: ReactNode }) {
      const depth = useModalLayerCount();
      useBackGesture(
        depth,
        useCallback(() => void closeTopModalLayer(), []),
      );
      return children;
    }

    async function shot(onClose = vi.fn(), withBack = false) {
      // jsdom has no object URLs of its own.
      URL.createObjectURL = vi.fn(() => "blob:still");
      URL.revokeObjectURL = vi.fn();
      const stop = vi.fn();
      const grab = vi.fn(async () => still);
      let fail: () => void = () => undefined;
      const camera = vi.fn<StartCamera>(async (_facing, onFail) => {
        fail = onFail;
        return { stream: null, stop, grab };
      });
      const onPhoto = vi.fn();
      const ui = (
        <PhotoCamera
          camera={camera}
          onPhoto={onPhoto}
          onClose={onClose}
          onPhoneCamera={vi.fn()}
          onLibrary={vi.fn()}
          review
        />
      );
      render(withBack ? <WithBack>{ui}</WithBack> : ui);
      await act(async () => undefined);
      const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
      vi.spyOn(video, "pause").mockImplementation(() => undefined);
      const play = vi.spyOn(video, "play").mockResolvedValue(undefined);
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      return { onPhoto, camera, stop, grab, play, onClose, video, fail: () => act(() => fail()) };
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
      const { onPhoto, camera, stop, grab, play, video } = await shot();
      fireEvent.click(screen.getByRole("button", { name: /Retake/ }));
      expect(screen.queryByRole("img", { name: "The shot just taken" })).toBeNull();
      expect(play).toHaveBeenCalled();
      expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:still");
      // The same lens, never let go: Retake is live at once.
      expect(camera).toHaveBeenCalledTimes(1);
      expect(stop).not.toHaveBeenCalled();
      // Not on the paused frame: the shutter waits for the lens to play again.
      expect(screen.getByRole("button", { name: "Take photo" })).toBeDisabled();
      fireEvent.playing(video);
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

    it("gives the still its own history entry, so Back retakes and stays in the camera", async () => {
      const push = vi.spyOn(window.history, "pushState");
      const go = vi.spyOn(window.history, "go").mockImplementation(() => undefined);
      const onClose = vi.fn();
      await shot(onClose, true);
      // The root trap, the camera, and the still: one entry each.
      expect(push).toHaveBeenCalledTimes(3);
      act(() => window.dispatchEvent(new PopStateEvent("popstate")));
      expect(screen.queryByRole("img", { name: "The shot just taken" })).toBeNull();
      expect(onClose).not.toHaveBeenCalled();
      // The still's entry was the one Back used: the camera's is still there, nothing re-pushed.
      expect(push).toHaveBeenCalledTimes(3);
      expect(go).not.toHaveBeenCalled();
      act(() => window.dispatchEvent(new PopStateEvent("popstate")));
      expect(onClose).toHaveBeenCalledTimes(1);
    });

    it("unwinds the still's entry when it is used, not one more", async () => {
      const push = vi.spyOn(window.history, "pushState");
      const go = vi.spyOn(window.history, "go").mockImplementation(() => undefined);
      await shot(vi.fn(), true);
      fireEvent.click(screen.getByRole("button", { name: "Use photo" }));
      expect(go).toHaveBeenCalledTimes(1);
      expect(go).toHaveBeenCalledWith(-1);
      expect(push).toHaveBeenCalledTimes(3);
    });

    it("puts focus on Use photo, and shows the still as kept, not mirrored", async () => {
      await shot();
      expect(screen.getByRole("button", { name: "Use photo" })).toHaveFocus();
      fireEvent.click(screen.getByRole("button", { name: /Retake/ }));
      fireEvent.click(screen.getByRole("button", { name: "Flip camera" }));
      await act(async () => undefined);
      const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
      vi.spyOn(video, "pause").mockImplementation(() => undefined);
      fireEvent.playing(video);
      expect(video).toHaveClass("mirror");
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      expect(screen.getByRole("img", { name: "The shot just taken" })).not.toHaveClass("mirror");
    });

    it("keeps the still clear of a lens that fails under it", async () => {
      const { fail } = await shot();
      fail();
      expect(screen.queryByRole("alert")).toBeNull();
      expect(screen.getByRole("button", { name: "Use photo" })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: /Retake/ }));
      expect(screen.getByRole("alert")).toHaveTextContent("Couldn’t open the camera here.");
    });

    it("lets go of a still the camera closes over", async () => {
      await shot();
      // The camera unmounts with its still up: backed out of, or the screen left.
      cleanup();
      expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:still");
    });
  });

  describe("from a camera that snaps its frame", () => {
    beforeEach(() => {
      vi.mocked(encodeJpeg).mockClear();
      vi.mocked(thumbnail).mockClear();
    });

    function snapper() {
      let encoded: (b: Blob) => void = () => undefined;
      let failed: (e: Error) => void = () => undefined;
      vi.mocked(encodeJpeg).mockImplementation(
        () =>
          new Promise<Blob>((resolve, reject) => {
            encoded = resolve;
            failed = reject;
          }),
      );
      const frame = document.createElement("canvas");
      const snap = vi.fn(() => frame);
      const grab = vi.fn();
      const camera: StartCamera = async () => ({ stream: null, stop: vi.fn(), grab, snap });
      return {
        camera,
        frame,
        snap,
        grab,
        encode: (b: Blob) => act(async () => encoded(b)),
        fail: () => act(async () => failed(new Error("no"))),
      };
    }

    async function tap() {
      await act(async () => undefined);
      const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
      vi.spyOn(video, "pause").mockImplementation(() => undefined);
      vi.spyOn(video, "play").mockResolvedValue(undefined);
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      return video;
    }

    it("shows the frame as the still before its JPEG is made, and hands it on at once", async () => {
      const c = snapper();
      const onShot = vi.fn<(s: Shot) => void>();
      const onPhoto = vi.fn();
      render(
        <PhotoCamera
          camera={c.camera}
          onPhoto={onPhoto}
          onShot={onShot}
          photoMax={1280}
          onClose={vi.fn()}
          onPhoneCamera={vi.fn()}
          review
        />,
      );
      await tap();
      // The encode hasn't answered, and the still and its check are up already.
      expect(c.grab).not.toHaveBeenCalled();
      expect(encodeJpeg).toHaveBeenCalledWith(c.frame, 1280);
      const still = screen.getByRole("img", { name: "The shot just taken" });
      expect(still).toContainElement(c.frame);
      fireEvent.click(screen.getByRole("button", { name: "Use photo" }));
      expect(onShot).toHaveBeenCalledOnce();
      const shot = onShot.mock.calls[0]?.[0];
      expect(shot?.preview).toBe("data:thumb");
      expect(thumbnail).toHaveBeenCalledWith(c.frame);
      await c.encode(new Blob(["x"], { type: "image/jpeg" }));
      const file = await shot?.file;
      expect(file?.name).toBe("photo.jpg");
      expect(file?.type).toBe("image/jpeg");
      expect(onPhoto).not.toHaveBeenCalled();
    });

    it("snaps once for a double tap on the shutter", async () => {
      const c = snapper();
      render(
        <PhotoCamera
          camera={c.camera}
          onPhoto={vi.fn()}
          onClose={vi.fn()}
          onPhoneCamera={vi.fn()}
          review
        />,
      );
      await act(async () => undefined);
      const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
      vi.spyOn(video, "pause").mockImplementation(() => undefined);
      fireEvent.playing(video);
      const shutter = screen.getByRole("button", { name: "Take photo" });
      await act(async () => {
        shutter.click();
        shutter.click();
      });
      expect(c.snap).toHaveBeenCalledTimes(1);
      expect(encodeJpeg).toHaveBeenCalledTimes(1);
    });

    it("drops the still's canvas on Retake and snaps a fresh one", async () => {
      const c = snapper();
      render(
        <PhotoCamera
          camera={c.camera}
          onPhoto={vi.fn()}
          onClose={vi.fn()}
          onPhoneCamera={vi.fn()}
          review
        />,
      );
      const video = await tap();
      fireEvent.click(screen.getByRole("button", { name: /Retake/ }));
      expect(c.frame.isConnected).toBe(false);
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      expect(c.snap).toHaveBeenCalledTimes(2);
    });

    it("waits for the JPEG where the screen takes only files, and runs on when it fails", async () => {
      const c = snapper();
      const onPhoto = vi.fn();
      render(
        <PhotoCamera
          camera={c.camera}
          onPhoto={onPhoto}
          onClose={vi.fn()}
          onPhoneCamera={vi.fn()}
        />,
      );
      const video = await tap();
      expect(screen.getByRole("button", { name: "Take photo" })).toBeDisabled();
      await c.fail();
      expect(onPhoto).not.toHaveBeenCalled();
      expect(video.play).toHaveBeenCalled();
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      await c.encode(new Blob(["x"], { type: "image/jpeg" }));
      expect(onPhoto).toHaveBeenCalledOnce();
    });

    it("runs the viewfinder on when there's no frame to snap", async () => {
      const c = snapper();
      c.snap.mockReturnValue(null as unknown as HTMLCanvasElement);
      render(
        <PhotoCamera
          camera={c.camera}
          onPhoto={vi.fn()}
          onClose={vi.fn()}
          onPhoneCamera={vi.fn()}
          review
        />,
      );
      const video = await tap();
      expect(video.play).toHaveBeenCalled();
      expect(screen.queryByRole("button", { name: "Use photo" })).toBeNull();
      expect(encodeJpeg).not.toHaveBeenCalled();
    });
  });
});
