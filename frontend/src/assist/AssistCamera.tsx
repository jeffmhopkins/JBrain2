// The assistant sheet's camera (docs/plans/PHONE_ASSISTANT_PLAN.md wave D, mock
// docs/mocks/phone-assistant/d-camera.html, D1): the sheet turns into a live viewfinder with the
// app's own box floating over its foot. Nothing is recorded: a still is taken only when the owner
// sends or taps the shutter, and the camera stops the moment the viewfinder closes.

import { type MutableRefObject, type ReactNode, useEffect, useRef, useState } from "react";
import { useBackLayer } from "../backLayers";
import { FlipIcon, XIcon } from "../components/icons";
import { type Camera, type Facing, type StartCamera, startCamera } from "../faceCam";

/** A still's long side: enough to read a label across a room, small enough to upload quickly. */
export const PHOTO_MAX = 1600;

export type Grab = () => Promise<File | null>;

interface Props {
  /** Filled while the camera has a picture: the sheet takes its still through it. */
  grab: MutableRefObject<Grab | null>;
  onClose: () => void;
  onFail: (why: string) => void;
  camera?: StartCamera;
}

export function AssistCamera({ grab, onClose, onFail, camera = startCamera }: Props): ReactNode {
  const [facing, setFacing] = useState<Facing>("environment");
  const [playing, setPlaying] = useState(false);
  const preview = useRef<HTMLVideoElement>(null);
  const failRef = useRef(onFail);
  failRef.current = onFail;
  useBackLayer(onClose);

  useEffect(() => {
    let live = true;
    let cam: Camera | null = null;
    setPlaying(false);
    camera(facing, () => failRef.current("The camera stopped."), PHOTO_MAX)
      .then((c) => {
        if (!live) return c.stop();
        cam = c;
        const v = preview.current;
        if (v && c.stream) v.srcObject = c.stream;
        grab.current = async () => {
          // Held on the frame it takes, the moment it is asked: the picture is still the tap's,
          // but the viewfinder ran on for the second or so of encoding and looked late (owner,
          // 2026-12-26: "the video still updates for a second or two… feels like huge delay").
          const v = preview.current;
          v?.pause();
          let frame: Awaited<ReturnType<typeof c.grab>> = null;
          try {
            frame = await c.grab(v);
          } finally {
            // With no picture taken it runs on, or the next tap would take this stale frame.
            if (!frame) void v?.play().catch(() => undefined);
          }
          return frame ? new File([frame.jpeg], "camera.jpg", { type: "image/jpeg" }) : null;
        };
      })
      .catch(() => {
        if (live) failRef.current("Couldn’t open the camera.");
      });
    return () => {
      live = false;
      grab.current = null;
      cam?.stop();
      const v = preview.current;
      if (v) v.srcObject = null;
    };
  }, [camera, facing, grab]);

  return (
    <section className="assist-camera" aria-label="Camera">
      <video
        ref={preview}
        className={[facing === "user" && "mirror", playing && "on"].filter(Boolean).join(" ")}
        onPlaying={() => setPlaying(true)}
        autoPlay
        muted
        playsInline
        aria-label="Viewfinder"
      />
      <div className="assist-camera-top">
        <button
          type="button"
          className="assist-camera-btn"
          aria-label="Close camera"
          onClick={onClose}
        >
          <XIcon size={20} />
        </button>
        <span className="assist-camera-hint">Point at it, then ask</span>
        <button
          type="button"
          className="assist-camera-btn"
          aria-label="Flip camera"
          onClick={() => setFacing((f) => (f === "environment" ? "user" : "environment"))}
        >
          <FlipIcon size={20} />
        </button>
      </div>
    </section>
  );
}
