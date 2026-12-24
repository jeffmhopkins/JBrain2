/** *Test recognition* on the Voices tab (docs/plans/VOICE_ID_PLAN.md V2b): the phone listens
 *  until stopped, and every second and a half of talk it sends the last three seconds to the box
 *  (`POST /api/growbot/voices/identify`), so as people take turns the sheet shows, live, whose
 *  voice it is, or that it's one the box doesn't know with the man / woman / child guess the
 *  creature would hear. Each voice's score sits under it, against the line a match must clear.
 *
 *  The camera (docs/plans/FACE_ID_PLAN.md F1b; binding mock
 *  docs/mocks/voice-id/d-test-face-and-voice.html, the owner's pick B): turned on, a frame goes
 *  to the box every FRAME_GAP_MS on its own (`POST /api/growbot/faces/identify`, one in flight),
 *  each face is boxed on the live preview, and the sheet becomes *who's here*: every person,
 *  marked seen, heard, or both. Nothing is kept: clips and frames are compared and dropped. */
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
import { MicIcon, StopIcon } from "./icons";

/** The score a voice must clear to be named (`MATCH_FLOOR` in jbrain/growbot/voices.py). */
export const MATCH_FLOOR = 0.45;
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
const BARS = 28;
const RECENT = 6;
const VOICED = 0.15;

export interface Heard extends GrowbotVoiceHeard {
  at: number;
  n: number;
}

/** The headline for one answer: the voice, or a stranger with the guess. */
export function heardWords(h: GrowbotVoiceHeard): { who: string; sub: string } {
  if (h.name) return { who: h.name, sub: "a voice it knows" };
  const guess = h.guess ? `maybe ${h.guess}` : "no guess";
  return h.known
    ? { who: "Someone it doesn't know", sub: guess }
    : { who: "No voices taught yet", sub: guess };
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

  const rec = useRef<Listener | null>(null);
  const cam = useRef<Camera | null>(null);
  const camStarting = useRef<object | null>(null);
  const camSession = useRef(0);
  const camTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const preview = useRef<HTMLVideoElement | null>(null);
  const lastSize = useRef<{ width: number; height: number } | null>(null);
  const misses = useRef(0);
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
    if (preview.current) preview.current.srcObject = camStream;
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
        const frame = await cam.current.grab();
        if (camSession.current !== mine) return;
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
    camera(side, () => stopCam("The camera stopped — tap it to look again."))
      .then((c) => {
        if (camStarting.current !== token || !mounted.current) {
          c.stop();
          return;
        }
        camStarting.current = null;
        cam.current = c;
        camTimer.current = setTimeout(() => stopCam(), LISTEN_MAX_MS);
        setCamStream(c.stream);
        setCamOn(true);
        void look(mine);
      })
      .catch(() => {
        if (camStarting.current !== token) return;
        camStarting.current = null;
        setCamError("Camera blocked — allow it in the browser to test faces.");
      });
  }

  function toggleCam() {
    if (cam.current) stopCam();
    else openCam(facing);
  }

  function flip() {
    const side: Facing = facing === "user" ? "environment" : "user";
    setFacing(side);
    if (!cam.current && !camStarting.current) return;
    stopCam();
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
      () => stop("The microphone stopped — tap it to listen again."),
    )
      .then((r) => {
        if (starting.current !== token || !mounted.current) {
          r.stop();
          return;
        }
        starting.current = null;
        rec.current = r;
        timer.current = setTimeout(() => stop(), LISTEN_MAX_MS);
        setOn(true);
      })
      .catch(() => {
        if (starting.current !== token) return;
        starting.current = null;
        setError("Microphone blocked — allow it in the browser to test voices.");
      });
  }

  const now = heard[0];
  const head = now ? heardWords(now) : null;
  const loud = bars[BARS - 1] ?? 0;
  const status = on
    ? talking
      ? "Hearing someone…"
      : "Listening — talk, or take turns talking"
    : heard.length
      ? "Stopped. Tap the mic to listen again."
      : "Tap the mic, then talk";

  const here = camOn ? whosHere(voices, seen, now) : null;
  const fresh = seen && Date.now() - seen.at <= FACE_HOLD_MS ? seen : null;
  // The last frame's shape holds while no new answer comes, so the preview doesn't jump.
  const size = fresh ?? lastSize.current;
  if (fresh) lastSize.current = { width: fresh.width, height: fresh.height };
  const mirror = facing === "user";

  return (
    <Sheet title="Test recognition" onClose={onClose}>
      <p className="gb-hint">
        Talk, or take turns talking. Every second or so it says whose voice it heard, as the
        creature would. Turn on the camera and it names faces too. Nothing is kept.
      </p>
      {(cameraSupported() || camera !== startCamera) && (
        <button
          type="button"
          className={`gb-vo-camtg${camOn ? " on" : ""}`}
          aria-pressed={camOn}
          onClick={toggleCam}
        >
          {camOn ? "Camera on — tap to turn off" : "Turn on the camera"}
        </button>
      )}
      {camError && (
        <p className="gb-msg bad" role="alert">
          {camError}
        </p>
      )}
      {camOn && (
        <div
          className="gb-vo-cam"
          style={{
            aspectRatio: size ? `${size.width} / ${size.height}` : "3 / 4",
          }}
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
            const w = x2 - x;
            const h = y2 - y;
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
                  width: `${(100 * w) / fresh.width}%`,
                  height: `${(100 * h) / fresh.height}%`,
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
            ⟲
          </button>
        </div>
      )}
      {here && (
        <ul className="gb-vo-here" aria-label="Who's here">
          {here.people.map((r) => (
            <li key={r.name} className={r.status === "not here" ? "away" : ""}>
              {r.voice ? <VoiceFace v={r.voice} /> : <span className="gb-av">?</span>}
              <span className="gb-tx">
                <span className="gb-t1">{r.name}</span>
                <span className="gb-vo-chips">
                  <span className={`gb-vo-chip${r.face ? (r.face.maybe ? " amb" : " on") : ""}`}>
                    {r.face
                      ? `face ${r.face.maybe ? "maybe " : ""}${r.face.score.toFixed(2)}`
                      : "face —"}
                  </span>
                  <span className={`gb-vo-chip${r.heard !== null ? " on" : ""}`}>
                    {r.heard !== null ? `voice ${r.heard.toFixed(2)}` : "voice —"}
                  </span>
                </span>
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
              <span className="gb-tx">
                <span className="gb-t1">Someone it doesn't know</span>
                <span className="gb-vo-chips">
                  {here.stranger.faces > 0 && (
                    <span className="gb-vo-chip">
                      {here.stranger.faces === 1 ? "1 face" : `${here.stranger.faces} faces`}
                    </span>
                  )}
                  {here.stranger.voice !== null && (
                    <span className="gb-vo-chip">
                      {here.stranger.voice ? `voice · maybe ${here.stranger.voice}` : "a voice"}
                    </span>
                  )}
                </span>
              </span>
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
      {!camOn && (
        <output className={`gb-vo-now${now ? (now.name ? " known" : " stranger") : ""}`}>
          <span className="gb-av" aria-hidden="true">
            {now?.name ? now.name.charAt(0).toUpperCase() : "?"}
          </span>
          <span className="gb-tx">
            <span className="gb-vo-who">{head ? head.who : "Nobody yet"}</span>
            <span className="gb-t2">{head ? head.sub : "Waiting for a voice"}</span>
          </span>
        </output>
      )}
      {!camOn && now && now.scores.length > 0 && (
        <ul className="gb-vo-scores" aria-label="How close each voice was">
          {now.scores.map((s) => (
            <li key={s.name} className={s.name === now.name ? "best" : ""}>
              <span className="gb-vo-sn">{s.name}</span>
              <span className="gb-vo-bar" aria-hidden="true">
                <i
                  style={{
                    width: `${Math.round(Math.max(0, Math.min(1, s.score)) * 100)}%`,
                  }}
                />
                <b style={{ left: `${MATCH_FLOOR * 100}%` }} />
              </span>
              <span className="gb-vo-sc">{s.score.toFixed(2)}</span>
            </li>
          ))}
        </ul>
      )}
      {lineSupported() || listen !== startListen ? (
        <div className="gb-vo-rec">
          <button
            type="button"
            className={`gb-vo-mic${on ? " on" : ""}`}
            aria-label={on ? "Stop listening" : "Start listening"}
            onClick={mic}
          >
            {on ? <StopIcon size={26} /> : <MicIcon size={26} />}
          </button>
          <span className="gb-tx">
            <span
              className={`gb-vo-meter${on ? (loud > VOICED ? " live" : " quiet") : ""}`}
              aria-hidden="true"
            >
              {bars.map((v, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: the bars are positions, not items
                <i key={i} style={{ height: `${Math.round(4 + Math.min(1, v) * 30)}px` }} />
              ))}
            </span>
            <span className="gb-t2">{status}</span>
          </span>
        </div>
      ) : (
        <p className="gb-msg bad">
          This browser can't record a voice. Open the app in Chrome or Safari.
        </p>
      )}
      {error && (
        <p className="gb-msg bad" role="alert">
          {error}
        </p>
      )}
      {!camOn && heard.length > 1 && (
        <>
          <p className="gb-vo-lab">Just before</p>
          <ul className="gb-vo-recent">
            {heard.slice(1).map((h) => {
              const w = heardWords(h);
              return (
                <li key={h.n}>
                  <span>{w.who}</span>
                  <span className="gb-t2">
                    {w.sub} · {Math.max(0, Math.round((Date.now() - h.at) / 1000))} s ago
                  </span>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </Sheet>
  );
}
