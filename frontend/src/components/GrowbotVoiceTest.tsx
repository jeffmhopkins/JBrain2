/** *Test recognition* on the Voices tab (docs/plans/VOICE_ID_PLAN.md V2b): the phone listens
 *  until stopped, and every second and a half of talk it sends the last three seconds to the box
 *  (`POST /api/growbot/voices/identify`), so as people take turns the sheet shows, live, whose
 *  voice it is, or that it's one the box doesn't know with the man / woman / child guess the
 *  creature would hear. Each voice's score sits under it, against the line a match must clear.
 *  Nothing is kept: the clips are made into prints, compared, and dropped. */
import { useEffect, useRef, useState } from "react";
import { ApiError, type GrowbotVoiceHeard, api } from "../api/client";
import {
  type HeardClip,
  type Listener,
  type StartListen,
  lineSupported,
  startListen,
} from "../voiceLine";
import { Sheet } from "./Sheet";
import { MicIcon, StopIcon } from "./icons";

/** The score a voice must clear to be named (`MATCH_FLOOR` in jbrain/growbot/voices.py). */
export const MATCH_FLOOR = 0.45;
/** The mic goes off by itself after this, so a sheet left open doesn't listen all evening. */
export const LISTEN_MAX_MS = 5 * 60_000;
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

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

interface Props {
  listen?: StartListen | undefined;
  onClose: () => void;
}

export function GrowbotVoiceTest({ listen = startListen, onClose }: Props) {
  const [on, setOn] = useState(false);
  const [talking, setTalking] = useState(false);
  const [bars, setBars] = useState<number[]>(() => Array(BARS).fill(0));
  const [heard, setHeard] = useState<Heard[]>([]);
  const [error, setError] = useState("");

  const rec = useRef<Listener | null>(null);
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
    };
  }, []);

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

  return (
    <Sheet title="Test recognition" onClose={onClose}>
      <p className="gb-hint">
        Talk, or take turns talking. Every second or so it says whose voice it heard, as the
        creature would. Nothing is kept.
      </p>
      <output className={`gb-vo-now${now ? (now.name ? " known" : " stranger") : ""}`}>
        <span className="gb-av" aria-hidden="true">
          {now?.name ? now.name.charAt(0).toUpperCase() : "?"}
        </span>
        <span className="gb-tx">
          <span className="gb-vo-who">{head ? head.who : "Nobody yet"}</span>
          <span className="gb-t2">{head ? head.sub : "Waiting for a voice"}</span>
        </span>
      </output>
      {now && now.scores.length > 0 && (
        <ul className="gb-vo-scores" aria-label="How close each voice was">
          {now.scores.map((s) => (
            <li key={s.name} className={s.name === now.name ? "best" : ""}>
              <span className="gb-vo-sn">{s.name}</span>
              <span className="gb-vo-bar" aria-hidden="true">
                <i style={{ width: `${Math.round(Math.max(0, Math.min(1, s.score)) * 100)}%` }} />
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
      {heard.length > 1 && (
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
