/* The phone's camera for Test recognition (docs/plans/FACE_ID_PLAN.md F1b): a live preview,
 * and a frame grabbed on demand as a JPEG no wider than FRAME_MAX, which is all YuNet needs to
 * find a face across a room and keeps each frame to a few tens of KB on the way to the box. */

export const FRAME_MAX = 640;
const QUALITY = 0.8;

export type Facing = "user" | "environment";

export interface Frame {
  jpeg: Blob;
  /** The frame's own size, in which the box's face boxes come back. */
  width: number;
  height: number;
}

export interface Camera {
  /** For the preview; null in tests. */
  stream: MediaStream | null;
  /** The newest frame, or null before the camera has one. `from` is the on-page preview,
   *  read first: a phone may never paint frames into a video that isn't on the page. */
  grab: (from?: HTMLVideoElement | null) => Promise<Frame | null>;
  /** The newest frame drawn on a canvas of its own, at once and not yet encoded: a still to
   *  show the moment the shutter is tapped, its JPEG made after. Null before a frame. */
  snap?: (from?: HTMLVideoElement | null) => HTMLCanvasElement | null;
  stop: () => void;
  /** The lens's own zoom range, when the camera lets a page set it (Chrome on Android does,
   *  once asked for with `zoom`); absent everywhere else. */
  zoom?: Zoom;
}

export interface Zoom {
  min: number;
  max: number;
  set: (z: number) => Promise<void>;
}

/** `max` is the long side of a grabbed frame: a face needs FRAME_MAX, a photo to ask about more. */
export type StartCamera = (
  facing: Facing,
  onLost: () => void,
  max?: number,
  opts?: { zoom?: boolean },
) => Promise<Camera>;

export function cameraSupported(): boolean {
  return typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia;
}

export function frameSize(w: number, h: number, max = FRAME_MAX): { w: number; h: number } {
  const k = Math.min(1, max / Math.max(w, h));
  return {
    w: Math.max(1, Math.round(w * k)),
    h: Math.max(1, Math.round(h * k)),
  };
}

/** Opens the camera. Rejects when it is blocked or there is none. */
export const startCamera: StartCamera = async (facing, onLost, maxSide, opts) => {
  const max = maxSide ?? FRAME_MAX;
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: false,
    video: {
      facingMode: facing,
      width: { ideal: max > 1280 ? 1920 : 1280 },
      height: { ideal: max > 1280 ? 1440 : 720 },
      // Only a hint: where the zoom permission is refused or unknown, the camera still opens.
      ...(opts?.zoom ? { zoom: true } : {}),
    } as MediaTrackConstraints,
  });
  // A video element of its own, off the page, so a grab never depends on the preview's state.
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.srcObject = stream;
  try {
    await video.play();
  } catch (e) {
    // The caller never gets the stream to stop, so the camera light would stay on.
    for (const t of stream.getTracks()) t.stop();
    video.srcObject = null;
    throw e;
  }
  for (const t of stream.getVideoTracks()) t.addEventListener("ended", onLost);
  const canvas = document.createElement("canvas");
  const draw = (from: HTMLVideoElement | null | undefined, to: HTMLCanvasElement) => {
    // Only the preview when there is one: a fallback to the off-page video would send black
    // frames, and the sheet could never say the camera gives no picture.
    const src = from ?? video;
    if (!src.videoWidth || !src.videoHeight || src.readyState < 2) return null;
    const size = frameSize(src.videoWidth, src.videoHeight, max);
    to.width = size.w;
    to.height = size.h;
    const ctx = to.getContext("2d");
    if (!ctx) return null;
    ctx.drawImage(src, 0, 0, size.w, size.h);
    return size;
  };
  return {
    stream,
    ...(opts?.zoom ? zoomOf(stream) : {}),
    snap: (from) => {
      // A canvas per shot: the still shown keeps it while the next shot is taken.
      const still = document.createElement("canvas");
      return draw(from, still) ? still : null;
    },
    grab: async (from) => {
      const size = draw(from, canvas);
      if (!size) return null;
      const jpeg = await new Promise<Blob | null>((r) => canvas.toBlob(r, "image/jpeg", QUALITY));
      return jpeg ? { jpeg, width: size.w, height: size.h } : null;
    },
    stop: () => {
      for (const t of stream.getTracks()) {
        t.removeEventListener("ended", onLost);
        t.stop();
      }
      video.srcObject = null;
    },
  };
};

function zoomOf(stream: MediaStream): { zoom?: Zoom } {
  const track = stream.getVideoTracks()[0];
  const caps = track?.getCapabilities?.() as { zoom?: { min: number; max: number } } | undefined;
  if (!track || !caps?.zoom || !(caps.zoom.max > caps.zoom.min)) return {};
  return {
    zoom: {
      min: caps.zoom.min,
      max: caps.zoom.max,
      // applyConstraints replaces the whole set: keep the size asked for, or a zoom tap could
      // drop the camera to a default (640x480) format and shrink every photo after it.
      set: (z) =>
        track.applyConstraints({
          ...sizeOf(track.getConstraints()),
          advanced: [{ zoom: z } as MediaTrackConstraintSet],
        }),
    },
  };
}

/** The constraints a zoom keeps, without getUserMedia's `zoom: true` permission hint, which
 *  applyConstraints may refuse as a value. */
function sizeOf(c: MediaTrackConstraints): MediaTrackConstraints {
  const { zoom: _hint, ...rest } = c as MediaTrackConstraints & { zoom?: unknown };
  return rest;
}
