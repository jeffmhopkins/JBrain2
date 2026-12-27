// A full-screen camera for taking one photo (Food's meal shots). A file input with `capture`
// hands off to the phone's own camera app, and Android's opens that in its "photo for another
// app" mode: a 4:3 box between black bars, which no page can restyle (owner, 2026-12-27: "the
// camera looks like this instead of the full screen"). So the viewfinder is our own, edge to
// edge, with the phone's camera one tap away for its extra lenses and night processing.

import { type ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useBackLayer } from "../backLayers";
import { type Camera, type Facing, type StartCamera, type Zoom, startCamera } from "../faceCam";
import { FlipIcon, ImageIcon, XIcon } from "./icons";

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

interface Props {
  onPhoto: (file: File) => void;
  onClose: () => void;
  /** Hands off to the phone's own camera app instead. The camera stays up, dark, until the
   *  page has focus again: closing it would pop its history entry while the phone's camera
   *  is opening, and a chooser open across a history move may lose its photo. */
  onPhoneCamera: () => void;
  /** Opens the phone's photo picker instead, for a picture already taken: where a phone
   *  camera keeps its gallery, left of the shutter. Handed off like the phone's camera. */
  onLibrary?: () => void;
  camera?: StartCamera;
}

export function PhotoCamera({
  onPhoto,
  onClose,
  onPhoneCamera,
  onLibrary,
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

  async function shoot() {
    const c = cam.current;
    if (!c || busy) return;
    setBusy(true);
    const v = preview.current;
    // Held on the frame it takes, so the viewfinder never runs on past the tap while it encodes.
    v?.pause();
    try {
      const frame = await c.grab(v);
      if (!mounted.current) return;
      if (frame) {
        onPhoto(new File([frame.jpeg], "photo.jpg", { type: "image/jpeg" }));
        return;
      }
      void v?.play().catch(() => undefined);
    } catch {
      void v?.play().catch(() => undefined);
    } finally {
      if (mounted.current) setBusy(false);
    }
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
      // Still a way out where the page never loses focus (a cancelled picker over the page).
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
      <div className="photo-camera-top">
        <button
          type="button"
          className="photo-camera-btn"
          aria-label="Close camera"
          onClick={onClose}
        >
          <XIcon size={20} />
        </button>
        <button type="button" className="photo-camera-pill" onClick={phoneCamera}>
          Phone camera
        </button>
      </div>
      {failed && (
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
    </section>,
    document.body,
  );
}
