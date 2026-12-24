/** *Test recognition* on the Voices tab (docs/plans/VOICE_ID_PLAN.md V2b, FACE_ID_PLAN.md F1b;
 *  binding mock docs/mocks/voice-id/d-test-face-and-voice.html, the owner's pick B, made one
 *  screen with one button at the owner's ask): *Start testing* opens the camera and the mic
 *  together. Every second and a half of talk the last three seconds go to the box
 *  (`POST /api/growbot/voices/identify`), and every FRAME_GAP_MS a frame does
 *  (`POST /api/growbot/faces/identify`), each one in flight at a time. Each face is boxed on a
 *  small live preview, and *who's here* marks every person seen, heard, or both, with the face
 *  and voice scores. Nothing is kept: clips and frames are compared and dropped. */
import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  type GrowbotFaceSeen,
  type GrowbotVoice,
  type GrowbotVoiceHeard,
  api,
} from "../api/client";
import {
  type Camera,
  type Facing,
  type StartCamera,
  cameraSupported,
  startCamera,
} from "../faceCam";
import {
  type HeardClip,
  type Listener,
  type StartListen,
  lineSupported,
  startListen,
} from "../voiceLine";
import { VoiceFace } from "./GrowbotVoiceFace";
import { Sheet } from "./Sheet";
import { FlipIcon, StopIcon } from "./icons";

/** The mic goes off by itself after this, so a sheet left open doesn't listen all evening. */
export const LISTEN_MAX_MS = 5 * 60_000;
/** A frame goes to the box this often while the camera is on (owner, 2026-12-24: "half second
 *  is perfect"); a slower answer just spaces them out, as only one is ever in flight. */
export const FRAME_GAP_MS = 500;
/** A face stays marked this long after its last frame, so one missed frame doesn't flicker it. */
export const FACE_HOLD_MS = 1500;
/** A voice stays marked this long after its answer: talk comes in clips, with gaps. */
export const VOICE_HOLD_MS = 4000;
/** Frames in a row the box can fail before the camera goes off with its words. */
const MISSES = 3;
/** Frames in a row with no picture before the sheet says so (about five seconds). */
const BLANK_FRAMES = 10;
const BARS = 28;
const RECENT = 6;
const VOICED = 0.15;

export interface Heard extends GrowbotVoiceHeard {
  at: number;
  n: number;
}

export interface Seen {
  faces: GrowbotFaceSeen[];
  width: number;
  height: number;
  at: number;
}

export interface HereRow {
  name: string;
  voice?: GrowbotVoice | undefined;
  face: { maybe: boolean; score: number } | null;
  heard: number | null;
  status: string;
}

export interface Here {
  people: HereRow[];
  /** Faces in view it doesn't know, and the guess for a voice it doesn't know ("" for none). */
  stranger: { faces: number; voice: string | null } | null;
}

function statusOf(face: HereRow["face"], heard: number | null): string {
  if (face && !face.maybe) return heard !== null ? "seen + heard" : "seen";
  if (heard !== null) return face ? "heard, maybe seen" : "heard";
  return face ? "maybe seen" : "not here";
}

const RANK: Record<string, number> = {
  "seen + heard": 0,
  seen: 1,
  "heard, maybe seen": 2,
  heard: 3,
  "maybe seen": 4,
  "not here": 5,
};

/** Who's here now: every person with their face and voice marks, those present first. */
export function whosHere(
  voices: GrowbotVoice[],
  seen: Seen | null,
  heard: Heard | undefined,
  now = Date.now(),
): Here {
  const faces = seen && now - seen.at <= FACE_HOLD_MS ? seen.faces : [];
  const voice = heard && now - heard.at <= VOICE_HOLD_MS ? heard : undefined;
  const scoreOf = (f: GrowbotFaceSeen, n: string) => f.scores.find((s) => s.name === n)?.score ?? 0;
  const people = voices.map((v): HereRow => {
    const named = faces.find((f) => f.name === v.name);
    const maybe = named ? undefined : faces.find((f) => f.maybe === v.name);
    const face = named
      ? { maybe: false, score: scoreOf(named, v.name) }
      : maybe
        ? { maybe: true, score: scoreOf(maybe, v.name) }
        : null;
    const h =
      voice && voice.name === v.name
        ? (voice.scores.find((s) => s.name === v.name)?.score ?? 0)
        : null;
    return {
      name: v.name,
      voice: v,
      face,
      heard: h,
      status: statusOf(face, h),
    };
  });
  people.sort((a, b) => (RANK[a.status] ?? 9) - (RANK[b.status] ?? 9));
  const strangers = faces.filter((f) => !f.name && !f.maybe).length;
  const odd = voice && !voice.name && voice.known ? voice.guess : null;
  return {
    people,
    stranger: strangers || odd !== null ? { faces: strangers, voice: odd } : null,
  };
}

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

interface Props {
  listen?: StartListen | undefined;
  /** The camera, swapped in tests. */
  camera?: StartCamera | undefined;
  /** The household, for *who's here*. */
  voices?: GrowbotVoice[] | undefined;
  frameGapMs?: number | undefined;
  onClose: () => void;
}

/** The preview's height on a phone: small enough that it, the live bar and a household of
 *  six fit on one screen with no scrolling (owner, 2026-12-24). */
const CAM_H = "min(30vh, 260px)";

export function GrowbotVoiceTest({
  listen = startListen,
  camera = startCamera,
  voices = [],
  frameGapMs = FRAME_GAP_MS,
  onClose,
}: Props) {
  const [on, setOn] = useState(false);
  const [talking, setTalking] = useState(false);
  const [bars, setBars] = useState<number[]>(() => Array(BARS).fill(0));
  const [heard, setHeard] = useState<Heard[]>([]);
  const [error, setError] = useState("");
  const [camOn, setCamOn] = useState(false);
  const [camStream, setCamStream] = useState<MediaStream | null>(null);
  const [facing, setFacing] = useState<Facing>("user");
  const [seen, setSeen] = useState<Seen | null>(null);
  const [camError, setCamError] = useState("");
  const [, setTick] = useState(0);
  // Set while the camera or mic is still opening (a permission prompt may be up), so the
  // sheet shows it has started.
  const [pending, setPending] = useState(0);
  const camSupported = cameraSupported() || camera !== startCamera;
  const micSupported = lineSupported() || listen !== startListen;

  const rec = useRef<Listener | null>(null);
  const cam = useRef<Camera | null>(null);
  const camStarting = useRef<object | null>(null);
  const camSession = useRef(0);
  const camTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const preview = useRef<HTMLVideoElement | null>(null);
  const lastSize = useRef<{ width: number; height: number } | null>(null);
  const misses = useRef(0);
  const blank = useRef(0);
  const starting = useRef<object | null>(null);
  const mounted = useRef(true);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // One clip at a time goes to the box; a newer one waits, and replaces any older one waiting,
  // so the answer shown is never behind the person talking.
  const sending = useRef(false);
  const waiting = useRef<HeardClip | null>(null);
  const seq = useRef(0);
  // Bumped on every start and stop, so an answer for an earlier listen is dropped.
  const session = useRef(0);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      starting.current = null;
      if (timer.current) clearTimeout(timer.current);
      rec.current?.stop();
      rec.current = null;
      camStarting.current = null;
      camSession.current++;
      if (camTimer.current) clearTimeout(camTimer.current);
      cam.current?.stop();
      cam.current = null;
    };
  }, []);

  useEffect(() => {
    const v = preview.current;
    if (!v) return;
    v.srcObject = camStream;
    // autoPlay alone is ignored by some phones when the stream is set after mount.
    if (camStream) v.play?.()?.catch(() => undefined);
  }, [camStream]);

  // Marks fade on their own (FACE_HOLD_MS, VOICE_HOLD_MS), so redraw while anything is on.
  useEffect(() => {
    if (!on && !camOn) return;
    const t = setInterval(() => setTick((n) => n + 1), 500);
    return () => clearInterval(t);
  }, [on, camOn]);

  function stopCam(why = "") {
    camSession.current++;
    camStarting.current = null;
    if (camTimer.current) clearTimeout(camTimer.current);
    camTimer.current = null;
    cam.current?.stop();
    cam.current = null;
    if (!mounted.current) return;
    setCamOn(false);
    setCamStream(null);
    setSeen(null);
    if (why) setCamError(why);
  }

  /** Frame after frame, one in flight, until the camera goes off or is turned round. */
  async function look(mine: number) {
    while (cam.current && camSession.current === mine && mounted.current) {
      const began = Date.now();
      try {
        const frame = await cam.current.grab(preview.current);
        if (camSession.current !== mine) return;
        // Never quiet about a camera that gives no picture: the preview may look live while
        // nothing reaches the box.
        blank.current = frame ? 0 : blank.current + 1;
        if (blank.current === BLANK_FRAMES) {
          setCamError("The camera isn't giving a picture yet. Stop and start again, or flip it.");
        }
        if (frame) {
          const faces = await api.identifyGrowbotFaces(frame.jpeg);
          if (camSession.current !== mine || !mounted.current) return;
          misses.current = 0;
          setCamError("");
          setSeen({ faces, width: frame.width, height: frame.height, at: Date.now() });
        }
      } catch (e) {
        if (camSession.current !== mine) return;
        const old = e instanceof ApiError && e.status === 404;
        // A blurred frame or a blip passes; an older box, or a few failures in a row, stops it.
        if (old || ++misses.current >= MISSES) {
          stopCam(old ? "This box can't test faces yet — run Ops → Update." : message(e));
          return;
        }
      }
      await sleep(Math.max(0, frameGapMs - (Date.now() - began)));
    }
  }

  function openCam(side: Facing) {
    if (camStarting.current) return;
    setCamError("");
    const token = {};
    camStarting.current = token;
    const mine = ++camSession.current;
    misses.current = 0;
    blank.current = 0;
    camera(side, () => stopCam("The camera stopped — stop and start to look again."))
      .then((c) => {
        if (camStarting.current !== token || !mounted.current) {
          c.stop();
          return;
        }
        camStarting.current = null;
        setPending((n) => Math.max(0, n - 1));
        setFacing(side);
        cam.current = c;
        camTimer.current = setTimeout(() => stopCam(), LISTEN_MAX_MS);
        setCamStream(c.stream);
        setCamOn(true);
        void look(mine);
      })
      .catch(() => {
        if (camStarting.current !== token) return;
        camStarting.current = null;
        setPending((n) => Math.max(0, n - 1));
        setCamError("Camera blocked — allow it in the browser to test faces.");
      });
  }

  /** One tap starts both, so face and voice are tested together; either may be refused and
   *  the other carries on. */
  function startAll() {
    setError("");
    setCamError("");
    setPending((camSupported ? 1 : 0) + (micSupported ? 1 : 0));
    if (camSupported) openCam(facing);
    if (micSupported) mic();
  }

  function stopAll() {
    setPending(0);
    stopCam();
    stop();
  }

  function flip() {
    const side: Facing = facing === "user" ? "environment" : "user";
    if (!cam.current) return;
    stopCam();
    setPending((n) => n + 1);
    // `facing` turns only once that side opens, so a refused side leaves the working one.
    openCam(side);
  }

  function stop(why = "") {
    session.current++;
    starting.current = null;
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    rec.current?.stop();
    rec.current = null;
    waiting.current = null;
    if (!mounted.current) return;
    setOn(false);
    setTalking(false);
    setBars(Array(BARS).fill(0));
    if (why) setError(why);
  }

  async function send(clip: HeardClip) {
    if (sending.current) {
      waiting.current = clip;
      return;
    }
    sending.current = true;
    const mine = session.current;
    try {
      const got = await api.identifyGrowbotVoice(clip.wav);
      if (mounted.current && rec.current && session.current === mine) {
        setError("");
        setHeard((h) => [{ ...got, at: Date.now(), n: ++seq.current }, ...h].slice(0, RECENT));
      }
    } catch (e) {
      // Too little voice in a clip is a cough or a word cut short: the next one will do.
      if (session.current === mine && !(e instanceof ApiError && e.status === 422)) {
        const old = e instanceof ApiError && e.status === 404;
        stop(old ? "This box can't test voices yet — run Ops → Update." : message(e));
      }
    } finally {
      sending.current = false;
    }
    const next = waiting.current;
    waiting.current = null;
    if (next && rec.current) void send(next);
  }

  function mic() {
    if (rec.current) {
      stop();
      return;
    }
    if (starting.current) return;
    setError("");
    const token = {};
    starting.current = token;
    session.current++;
    listen(
      (level, now) => {
        if (!mounted.current) return;
        setBars((b) => [...b.slice(1), level]);
        setTalking(now);
      },
      (clip) => void send(clip),
      () => stop("The microphone stopped — stop and start to listen again."),
    )
      .then((r) => {
        if (starting.current !== token || !mounted.current) {
          r.stop();
          return;
        }
        starting.current = null;
        setPending((n) => Math.max(0, n - 1));
        rec.current = r;
        timer.current = setTimeout(() => stop(), LISTEN_MAX_MS);
        setOn(true);
      })
      .catch(() => {
        if (starting.current !== token) return;
        starting.current = null;
        setPending((n) => Math.max(0, n - 1));
        setError("Microphone blocked — allow it in the browser to test voices.");
      });
  }

  const now = heard[0];
  const loud = bars[BARS - 1] ?? 0;
  const running = on || camOn || pending > 0;
  const status = on
    ? talking
      ? "Hearing someone…"
      : camOn
        ? "Looking and listening — talk, or take turns"
        : "Listening — talk, or take turns"
    : camOn
      ? "Looking — the mic is off"
      : "Starting…";

  const here = running ? whosHere(voices, seen, now) : null;
  const fresh = seen && Date.now() - seen.at <= FACE_HOLD_MS ? seen : null;
  // The last frame's shape holds while no new answer comes, so the preview doesn't jump.
  const size = fresh ?? lastSize.current;
  if (fresh) lastSize.current = { width: fresh.width, height: fresh.height };
  const ratio = size ? size.width / size.height : 3 / 4;
  const mirror = facing === "user";

  return (
    <Sheet title="Test recognition" onClose={onClose}>
      {!running && (
        <>
          <p className="gb-hint">
            The camera and the mic together: everyone in view, and anyone talking, shows up here as
            the creature would know them. Nothing is kept.
          </p>
          {camSupported || micSupported ? (
            <button type="button" className="gb-btn primary gb-vo-go" onClick={startAll}>
              Start testing
            </button>
          ) : (
            <p className="gb-msg bad">
              This browser can't use the camera or the mic. Open the app in Chrome or Safari.
            </p>
          )}
        </>
      )}
      {camOn && (
        <div
          className="gb-vo-cam"
          // Sized from the frame's own shape, so a box drawn in its pixels sits on the face.
          style={{ aspectRatio: `${ratio}`, width: `min(100%, calc(${CAM_H} * ${ratio}))` }}
        >
          <video
            ref={preview}
            className={mirror ? "mirror" : ""}
            autoPlay
            muted
            playsInline
            aria-label="Camera"
          />
          {fresh?.faces.map((f, i) => {
            // The box's corners, x1 y1 x2 y2, in the frame's pixels (rapidocr /faces/prints).
            const [x = 0, y = 0, x2 = 0, y2 = 0] = f.box;
            const left = mirror ? fresh.width - x2 : x;
            const kind = f.name ? " known" : f.maybe ? " maybe" : "";
            return (
              <span
                // biome-ignore lint/suspicious/noArrayIndexKey: a frame's faces have no ids
                key={i}
                className={`gb-vo-fbox${kind}`}
                style={{
                  left: `${(100 * left) / fresh.width}%`,
                  top: `${(100 * y) / fresh.height}%`,
                  width: `${(100 * (x2 - x)) / fresh.width}%`,
                  height: `${(100 * (y2 - y)) / fresh.height}%`,
                }}
              >
                <span className="gb-vo-ftag">{f.name ?? (f.maybe ? `${f.maybe}?` : "?")}</span>
              </span>
            );
          })}
          <button
            type="button"
            className="gb-vo-flip"
            aria-label={mirror ? "Use the back camera" : "Use the front camera"}
            onClick={flip}
          >
            <FlipIcon size={20} />
          </button>
        </div>
      )}
      {running && (
        <div className="gb-vo-livebar">
          <span className="gb-tx">
            <span
              className={`gb-vo-meter sm${on ? (loud > VOICED ? " live" : " quiet") : ""}`}
              aria-hidden="true"
            >
              {bars.map((v, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: the bars are positions, not items
                <i key={i} style={{ height: `${Math.round(3 + Math.min(1, v) * 15)}px` }} />
              ))}
            </span>
            <span className="gb-t2">{status}</span>
          </span>
          <button type="button" className="gb-btn gb-vo-stop" onClick={stopAll}>
            <StopIcon size={16} /> Stop
          </button>
        </div>
      )}
      {camError && (
        <p className="gb-msg bad" role="alert">
          {camError}
        </p>
      )}
      {error && (
        <p className="gb-msg bad" role="alert">
          {error}
        </p>
      )}
      {here && (
        <ul className="gb-vo-here" aria-label="Who's here">
          {here.people.map((r) => (
            <li key={r.name} className={r.status === "not here" ? "away" : ""}>
              {r.voice ? <VoiceFace v={r.voice} /> : <span className="gb-av">?</span>}
              <span className="gb-t1 gb-vo-hn">{r.name}</span>
              <span className={`gb-vo-chip${r.face ? (r.face.maybe ? " amb" : " on") : ""}`}>
                {r.face ? `face ${r.face.score.toFixed(2)}${r.face.maybe ? "?" : ""}` : "face —"}
              </span>
              <span className={`gb-vo-chip${r.heard !== null ? " on" : ""}`}>
                {r.heard !== null ? `voice ${r.heard.toFixed(2)}` : "voice —"}
              </span>
              <span
                className={`gb-vo-st ${r.status === "not here" ? "" : r.status === "maybe seen" ? "amb" : "on"}`}
              >
                {r.status}
              </span>
            </li>
          ))}
          {here.stranger && (
            <li>
              <span className="gb-av">?</span>
              <span className="gb-t1 gb-vo-hn">Someone new</span>
              {here.stranger.faces > 0 && (
                <span className="gb-vo-chip">
                  {here.stranger.faces === 1 ? "1 face" : `${here.stranger.faces} faces`}
                </span>
              )}
              {here.stranger.voice !== null && (
                <span className="gb-vo-chip">
                  {here.stranger.voice ? `maybe ${here.stranger.voice}` : "a voice"}
                </span>
              )}
              <span className="gb-vo-st">
                {here.stranger.faces && here.stranger.voice !== null
                  ? "seen + heard"
                  : here.stranger.faces
                    ? "seen"
                    : "heard"}
              </span>
            </li>
          )}
        </ul>
      )}
    </Sheet>
  );
}
