// A full-screen camera for taking one photo (Food's meal shots). A file input with `capture`
// hands off to the phone's own camera app, and Android's opens that in its "photo for another
// app" mode: a 4:3 box between black bars, which no page can restyle (owner, 2026-12-27: "the
// camera looks like this instead of the full screen"). So the viewfinder is our own, edge to
// edge, with the phone's camera one tap away for its extra lenses and night processing.
//
// With `review`, the shutter freezes the shot as a still with a large check (use it) and Retake
// (owner, 2026-12-27: "take the picture and then show me the still, and then I hit a check mark
// to approve it"). The lens keeps running under the still, so Retake is live again at once.
//
// The still is the frame itself, drawn on a canvas the moment the shutter is tapped; its JPEG is
// encoded after, off the page's thread (photoEncode.ts). Encoding first held the viewfinder for
// about 13 s on the owner's phone (2026-12-29: "several long delays ... taking a picture").

import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useBackLayer } from "../backLayers";
import { type Camera, type Facing, type StartCamera, type Zoom, startCamera } from "../faceCam";
import { encodeJpeg, thumbnail } from "../photoEncode";
import { CheckIcon, FlipIcon, ImageIcon, RefreshIcon, XIcon } from "./icons";

/** The photo's long side: the screen that takes it shrinks it again to what it keeps. */
export const CAMERA_PHOTO_MAX = 1920;

const ZOOM_STOPS = [0.5, 1, 2, 5, 10];

/** The zoom chips a lens offers: the usual stops inside its range, and its widest always. */
export function zoomStops(z: Pick<Zoom, "min" | "max">): number[] {
  const inside = ZOOM_STOPS.filter((s) => s > z.min && s <= z.max);
  return [z.min, ...inside];
}

/** A lens reports its range as camera floats (0.6000000238…), so a chip shows one decimal. */
export function chip(s: number): string {
  const r = Math.round(s * 10) / 10;
  return s < 1 ? String(r) : `${r}×`;
}

/** A shot handed over before its JPEG is ready: `preview` to show now (empty when there's none
 *  yet), `file` once encoded. */
export interface Shot {
  file: Promise<File>;
  preview: string;
}

interface Props {
  onPhoto: (file: File) => void;
  /** Takes each shot at once, its JPEG still encoding, in place of `onPhoto`. */
  onShot?: (shot: Shot) => void;
  /** The long side the shot is encoded at: what the screen keeps, so it needn't shrink again. */
  photoMax?: number;
  onClose: () => void;
  /** Hands off to the phone's own camera app instead. The camera stays up, dark, until the
   *  page has focus again: closing it would pop its history entry while the phone's camera
   *  is opening, and a chooser open across a history move may lose its photo. */
  onPhoneCamera: () => void;
  /** Opens the phone's photo picker instead, for a picture already taken: where a phone
   *  camera keeps its gallery, left of the shutter. Handed off like the phone's camera. */
  onLibrary?: () => void;
  /** Show each shot as a still to accept or retake before it goes to `onPhoto`. */
  review?: boolean;
  camera?: StartCamera;
}

interface Still {
  file: Promise<File>;
  /** The frame as taken, shown as is. */
  canvas: HTMLCanvasElement | null;
  /** Or, from a camera that only grabs JPEGs, the JPEG's own object URL. */
  url: string | null;
  /** The JPEG when it was there from the start, so `onPhoto` needn't wait a tick for it. */
  jpeg: File | null;
}

function asFile(jpeg: Blob): File {
  return new File([jpeg], "photo.jpg", { type: "image/jpeg" });
}

/** On the Performance timeline from the shutter, for a phone's inspector to read. */
function measure(name: string, from: number): void {
  try {
    performance.measure(name, { start: from, end: performance.now() });
  } catch {
    // a browser without the User Timing level 3 options just goes unmeasured
  }
}

export function PhotoCamera({
  onPhoto,
  onShot,
  photoMax = CAMERA_PHOTO_MAX,
  onClose,
  onPhoneCamera,
  onLibrary,
  review = false,
  camera = startCamera,
}: Props): ReactNode {
  const [facing, setFacing] = useState<Facing>("environment");
  const [playing, setPlaying] = useState(false);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [zoom, setZoom] = useState<Zoom | null>(null);
  const [level, setLevel] = useState(1);
  const cam = useRef<Camera | null>(null);
  const preview = useRef<HTMLVideoElement>(null);
  // A still still encoding when the camera closes is dropped: the owner backed out of it.
  const mounted = useRef(true);
  // Set again on setup: StrictMode runs setup, cleanup, setup in dev.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const [away, setAway] = useState(false);
  const [still, setStill] = useState<Still | null>(null);
  const stillRef = useRef<Still | null>(null);
  stillRef.current = still;
  // Its picture is let go however the camera closes: accepted, retaken or backed out of.
  useEffect(
    () => () => {
      const url = stillRef.current?.url;
      if (url) URL.revokeObjectURL(url);
    },
    [],
  );
  // The check takes focus with the still, so the shutter's focus doesn't fall to the body.
  const acceptRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (still) acceptRef.current?.focus();
  }, [still]);
  useBackLayer(onClose);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  // Handed off: close once the page is back from the phone's camera, and only while this camera
  // is up, so a Back out of the dark screen leaves nothing behind to close a later one.
  useEffect(() => {
    if (!away) return;
    const back = () => {
      if (document.visibilityState !== "hidden") closeRef.current();
    };
    window.addEventListener("focus", back);
    document.addEventListener("visibilitychange", back);
    return () => {
      window.removeEventListener("focus", back);
      document.removeEventListener("visibilitychange", back);
    };
  }, [away]);

  useEffect(() => {
    // Away, the cleanup has stopped the lens, and a start still waiting is dropped.
    if (away) return;
    let live = true;
    setPlaying(false);
    setFailed(false);
    setZoom(null);
    camera(facing, () => live && setFailed(true), CAMERA_PHOTO_MAX, { zoom: true })
      .then((c) => {
        if (!live) return c.stop();
        cam.current = c;
        const v = preview.current;
        if (v && c.stream) v.srcObject = c.stream;
        if (c.zoom) {
          setZoom(c.zoom);
          setLevel(c.zoom.min <= 1 ? 1 : c.zoom.min);
          // A lens whose widest is below 1× opens at 1×, as the phone's own camera does.
          if (c.zoom.min < 1) void c.zoom.set(1).catch(() => undefined);
        }
      })
      .catch(() => {
        if (live) setFailed(true);
      });
    return () => {
      live = false;
      cam.current?.stop();
      cam.current = null;
      const v = preview.current;
      if (v) v.srcObject = null;
    };
  }, [camera, facing, away]);

  /** Hands a shot over: at once to `onShot`, or once encoded to `onPhoto`. */
  function deliver(shot: Still) {
    if (onShot) {
      onShot({ file: shot.file, preview: shot.canvas ? thumbnail(shot.canvas) : "" });
      return;
    }
    if (shot.jpeg) {
      onPhoto(shot.jpeg);
      return;
    }
    shot.file.then(
      (f) => mounted.current && onPhoto(f),
      () => undefined,
    );
  }

  async function shoot() {
    const c = cam.current;
    // A second tap before the still has rendered would snap over the first.
    if (!c || busy || stillRef.current) return;
    const v = preview.current;
    const resume = () => void v?.play().catch(() => undefined);
    // Held on the frame it takes, so the viewfinder never runs on past the tap.
    v?.pause();
    const t0 = performance.now();
    if (c.snap) {
      const canvas = c.snap(v);
      if (!canvas) return resume();
      const file = encodeJpeg(canvas, photoMax).then((b) => {
        measure("photo:encoded", t0);
        return asFile(b);
      });
      // Whoever takes the shot hears of a failed encode; this copy is only kept.
      file.catch(() => undefined);
      const shot: Still = { file, canvas, url: null, jpeg: null };
      if (review) {
        stillRef.current = shot;
        setStill(shot);
        measure("photo:still", t0);
        return;
      }
      if (onShot) return deliver(shot);
      setBusy(true);
      try {
        const f = await file;
        if (mounted.current) onPhoto(f);
      } catch {
        resume();
      } finally {
        if (mounted.current) setBusy(false);
      }
      return;
    }
    setBusy(true);
    try {
      const frame = await c.grab(v);
      if (!mounted.current) return;
      if (frame) {
        const file = asFile(frame.jpeg);
        const shot: Still = { file: Promise.resolve(file), canvas: null, url: null, jpeg: file };
        if (review) {
          setStill({ ...shot, url: URL.createObjectURL(file) });
          return;
        }
        deliver(shot);
        return;
      }
      resume();
    } catch {
      resume();
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  function retake() {
    const shown = stillRef.current;
    if (shown?.url) URL.revokeObjectURL(shown.url);
    setStill(null);
    // The shutter waits for the lens's next frame, so a tap can't grab the paused one again.
    setPlaying(false);
    void preview.current?.play().catch(() => undefined);
  }

  function accept() {
    const shown = stillRef.current;
    if (!shown) return;
    stillRef.current = null;
    if (shown.url) URL.revokeObjectURL(shown.url);
    setStill(null);
    deliver(shown);
  }

  function handOff(to: () => void) {
    // Let go of the lens now, before the effect's cleanup, or the phone's camera app can find it
    // busy.
    cam.current?.stop();
    cam.current = null;
    setAway(true);
    to();
  }

  const phoneCamera = () => handOff(onPhoneCamera);
  const library = onLibrary ? () => handOff(onLibrary) : undefined;

  function zoomTo(s: number) {
    setLevel(s);
    void zoom?.set(s).catch(() => undefined);
  }

  // On the body, so no transformed sheet it opens from can trap its fixed, full-screen box.
  if (away)
    return createPortal(
      // Still a way out where the page never loses focus (a canceled picker over the page).
      <section className="photo-camera" aria-label="Camera">
        <div className="photo-camera-top">
          <button
            type="button"
            className="photo-camera-btn"
            aria-label="Close camera"
            onClick={onClose}
          >
            <XIcon size={20} />
          </button>
        </div>
      </section>,
      document.body,
    );
  return createPortal(
    <section className="photo-camera" aria-label="Camera">
      <video
        ref={preview}
        className={[facing === "user" && "mirror", playing && "on"].filter(Boolean).join(" ")}
        onPlaying={() => setPlaying(true)}
        autoPlay
        muted
        playsInline
        aria-label="Viewfinder"
      />
      {still && (
        <>
          {/* Its own back layer and history entry: Back retakes, and the camera's entry stays
              for the Back that closes it. Unmirrored even from the front lens: the still is
              the picture as it will be kept, not the selfie view. */}
          <StillBack onBack={retake} />
          {still.canvas ? (
            <StillCanvas canvas={still.canvas} />
          ) : (
            still.url && (
              <img className="photo-camera-still" src={still.url} alt="The shot just taken" />
            )
          )}
        </>
      )}
      <div className="photo-camera-top">
        <button
          type="button"
          className="photo-camera-btn"
          aria-label="Close camera"
          onClick={onClose}
        >
          <XIcon size={20} />
        </button>
        {!still && (
          <button type="button" className="photo-camera-pill" onClick={phoneCamera}>
            Phone camera
          </button>
        )}
      </div>
      {failed && !still && (
        <div className="photo-camera-fail" role="alert">
          <p>Couldn’t open the camera here.</p>
          <button type="button" className="photo-camera-pill" onClick={phoneCamera}>
            Use the phone camera
          </button>
          {library && (
            <button type="button" className="photo-camera-pill" onClick={library}>
              Choose from phone
            </button>
          )}
        </div>
      )}
      {still ? (
        <div className="photo-camera-foot">
          <div className="photo-camera-row">
            <button type="button" className="photo-camera-retake" onClick={retake}>
              <RefreshIcon size={20} />
              Retake
            </button>
            <button
              type="button"
              className="photo-camera-accept"
              aria-label="Use photo"
              onClick={accept}
              ref={acceptRef}
            >
              <CheckIcon size={40} />
            </button>
            <span />
          </div>
        </div>
      ) : (
        <div className="photo-camera-foot">
          {zoom && (
            <fieldset className="photo-camera-zoom" aria-label="Zoom">
              {zoomStops(zoom).map((s) => (
                <button
                  key={s}
                  type="button"
                  className={s === level ? "on" : undefined}
                  aria-pressed={s === level}
                  onClick={() => zoomTo(s)}
                >
                  {chip(s)}
                </button>
              ))}
            </fieldset>
          )}
          <div className="photo-camera-row">
            {library ? (
              <button
                type="button"
                className="photo-camera-btn"
                aria-label="Choose from phone"
                onClick={library}
              >
                <ImageIcon size={22} />
              </button>
            ) : (
              <span />
            )}
            <button
              type="button"
              className="photo-camera-shutter"
              aria-label="Take photo"
              disabled={!playing || busy || failed}
              onClick={() => void shoot()}
            />
            <button
              type="button"
              className="photo-camera-btn"
              aria-label="Flip camera"
              onClick={() => setFacing((f) => (f === "environment" ? "user" : "environment"))}
            >
              <FlipIcon size={22} />
            </button>
          </div>
        </div>
      )}
    </section>,
    document.body,
  );
}

/** The shot's own canvas, put on the page as is: no encode or decode stands before it. */
function StillCanvas({ canvas }: { canvas: HTMLCanvasElement }): ReactNode {
  const host = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    host.current?.appendChild(canvas);
    return () => canvas.remove();
  }, [canvas]);
  return (
    <div ref={host} className="photo-camera-still" role="img" aria-label="The shot just taken" />
  );
}

function StillBack({ onBack }: { onBack: () => void }): null {
  useBackLayer(onBack);
  return null;
}
