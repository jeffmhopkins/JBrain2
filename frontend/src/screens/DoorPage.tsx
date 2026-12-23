// The front door's live view (docs/plans/DOOR_TALK_PLAN.md A4; the owner's pick is the mock,
// docs/mocks/door-talk/mock.html screens 2-4 and 6). Someone is at the door: the owner picks
// Let jerv answer or Talk myself, with jerv's countdown when an alert is waiting on them, and
// switches either way mid-conversation. Talking is hold-to-talk: the clip goes up as a WAV and
// plays through the camera's speaker. The words come in as they're said, read every second.

import { type PointerEvent, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type CameraStatus,
  type DetectionSettings,
  type DoorState,
  type DoorTalk,
  api,
} from "../api/client";
import { BotIcon, MicIcon, SendIcon } from "../components/icons";
import { clockLabel, lineText, speaker, wavFromPcm16 } from "../doorTalk";
import { useForeground } from "../visibility";
import { PANEL_RATE, type Recorder, startRecording } from "../voiceMessage";
import { Page, Switch } from "./CameraMotion";
import "./doorTalk.css";

const POLL_MS = 1000;
const STILL_MS = 3000;
// The mock's first line: the greeting says the conversation is recorded (§6a).
const GREETING = "Hi, I'm the house assistant. This conversation is recorded. How can I help?";

function errorText(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : String(e);
}

export interface DoorPageProps {
  camera: CameraStatus;
  /** The motion event the alert came from, when it did: the conversation is filed under it. */
  eventId?: string | null;
  stillUrl: string | null;
  onLook: () => void;
  onBack: () => void;
  onNotice: (words: string) => void;
}

export function DoorPage({
  camera,
  eventId = null,
  stillUrl,
  onLook,
  onBack,
  onNotice,
}: DoorPageProps) {
  const foreground = useForeground();
  const [door, setDoor] = useState<DoorState | null>(null);
  const [talk, setTalk] = useState<DoorTalk | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  // The waiting answer's due time on this clock, and the longest wait seen, for the bar.
  const [due, setDue] = useState<{ at: number; of: number } | null>(null);
  // The talk this page has shown: once it ends it stays up with its summary.
  const talkId = useRef<string | null>(null);

  async function read() {
    try {
      const state = await api.doorState(camera.id);
      setDoor(state);
      setProblem(null);
      if (state.answers_in_s === null) setDue(null);
      else {
        const at = Date.now() + state.answers_in_s * 1000;
        setDue((d) => ({ at, of: Math.max(d?.of ?? 0, state.answers_in_s ?? 0) }));
      }
      const id = state.talk_id ?? talkId.current;
      if (id) {
        talkId.current = id;
        setTalk(await api.doorTalk(id));
      }
    } catch (e) {
      setProblem(errorText(e));
    }
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: read is this camera's, re-made each render
  useEffect(() => {
    talkId.current = null;
    setTalk(null);
    void read();
  }, [camera.id]);

  // The words and the countdown only matter while the owner is looking.
  // biome-ignore lint/correctness/useExhaustiveDependencies: as above
  useEffect(() => {
    if (!foreground) return;
    const poll = window.setInterval(() => void read(), POLL_MS);
    const tick = window.setInterval(() => setNow(Date.now()), 250);
    return () => {
      window.clearInterval(poll);
      window.clearInterval(tick);
    };
  }, [foreground, camera.id]);

  // The latest onLook without restarting the timer: the screen hands a new one each render.
  const look = useRef(onLook);
  look.current = onLook;
  useEffect(() => {
    if (!foreground) return;
    look.current();
    const t = window.setInterval(() => look.current(), STILL_MS);
    return () => window.clearInterval(t);
  }, [foreground]);

  async function act(run: () => Promise<unknown>, failed: string) {
    setBusy(true);
    try {
      await run();
    } catch (e) {
      // Someone (jerv's own countdown, another phone) chose first: show what's running.
      if (!(e instanceof ApiError && e.status === 409)) onNotice(`${failed}: ${errorText(e)}`);
    } finally {
      setBusy(false);
      void read();
    }
  }

  function start(mode: "jerv" | "owner") {
    void act(async () => {
      const out = await api.startDoorTalk(camera.id, { mode, event_id: eventId });
      talkId.current = out.id;
      setTalk(out);
    }, "Couldn't start");
  }

  const live = talk?.live ? talk : null;
  const ended = talk && !talk.live ? talk : null;
  const left = due ? Math.max(0, Math.ceil((due.at - now) / 1000)) : null;
  const badge = live ? `rec ${clockLabel(live.created_at, now)}` : "live";

  return (
    <Page title={camera.name} onBack={onBack} action={<span className="door-live">● {badge}</span>}>
      <div className={`door-pic${live ? " short" : ""}`}>
        {stillUrl ? (
          <img src={stillUrl} alt={camera.name} />
        ) : (
          <div className="door-pic-empty">Looking…</div>
        )}
        {left !== null && !live && <span className="cam-badge tr">jerv in {left} s</span>}
      </div>
      {problem && (
        <div className="cam-banner bad">
          <div className="cam-banner-t">Couldn't reach the door</div>
          <p>{problem}</p>
        </div>
      )}

      {live ? (
        <LiveTalk talk={live} busy={busy} act={act} />
      ) : (
        <>
          {ended && <Ended talk={ended} />}
          <div className="door-pick">
            <button
              type="button"
              className="door-big jerv"
              disabled={busy || door === null}
              onClick={() => start("jerv")}
            >
              Let jerv answer<small>greets, takes a message</small>
            </button>
            <button
              type="button"
              className="door-big me"
              disabled={busy || door === null}
              onClick={() => start("owner")}
            >
              Talk myself<small>hold to talk</small>
            </button>
          </div>
          {left !== null && due && (
            <>
              <div className="door-count" aria-hidden="true">
                <i style={{ width: `${due.of ? (100 * left) / due.of : 0}%` }} />
              </div>
              <p className="cam-faint">
                Jerv answers in {left} s if you don't pick ·{" "}
                <button
                  type="button"
                  className="door-link"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await api.holdDoor(camera.id);
                      setDue(null);
                      onNotice("Jerv won't answer this one");
                    }, "Couldn't stop it")
                  }
                >
                  Don't answer
                </button>
              </p>
            </>
          )}
          {!ended && (
            <p className="door-callout">
              <b>Jerv says first:</b> "{GREETING}"
            </p>
          )}
        </>
      )}

      {/* Out of the way while someone is talking: the screen is the conversation then. */}
      {!live && <DoorSettings cameraId={camera.id} onNotice={onNotice} />}
    </Page>
  );
}

function Lines({ talk }: { talk: DoorTalk }) {
  const end = useRef<HTMLDivElement>(null);
  const count = talk.lines.length;
  useEffect(() => {
    if (count) end.current?.scrollIntoView?.({ block: "end" });
  }, [count]);
  if (!count) return <p className="cam-faint">Listening. Nothing said yet.</p>;
  return (
    <div className="door-say">
      {talk.lines.map((l, i) => (
        // Lines only ever append, so the position is the line.
        // biome-ignore lint/suspicious/noArrayIndexKey: an append-only transcript
        <div key={i} className={`door-line ${l.who}`}>
          <div className="door-who">{speaker(l.who)}</div>
          <div className="door-bubble">{lineText(l)}</div>
        </div>
      ))}
      <div ref={end} />
    </div>
  );
}

function LiveTalk({
  talk,
  busy,
  act,
}: {
  talk: DoorTalk;
  busy: boolean;
  act: (run: () => Promise<unknown>, failed: string) => Promise<void>;
}) {
  const end = (
    <button
      type="button"
      className="cam-btn ghost door-end"
      disabled={busy}
      onClick={() => void act(() => api.doorTalkAct(talk.id, "end"), "Couldn't end it")}
    >
      End
    </button>
  );
  return (
    <>
      <Lines talk={talk} />
      {talk.taken_over ? (
        <>
          <HoldToTalk talkId={talk.id} />
          <TypeToSay talkId={talk.id} />
          <div className="door-pick">
            <button
              type="button"
              className="door-big jerv slim"
              disabled={busy}
              onClick={() =>
                void act(() => api.doorTalkAct(talk.id, "hand-back"), "Couldn't hand it back")
              }
            >
              <span>
                <BotIcon size={16} /> Hand back to jerv
              </span>
            </button>
            {end}
          </div>
          <p className="cam-faint door-center">
            Plays through the camera's speaker about a second after you let go.
          </p>
        </>
      ) : (
        <div className="door-pick">
          <button
            type="button"
            className="door-big me"
            disabled={busy}
            onClick={() =>
              void act(() => api.doorTalkAct(talk.id, "take-over"), "Couldn't take over")
            }
          >
            Talk myself<small>jerv stops at once</small>
          </button>
          {end}
        </div>
      )}
    </>
  );
}

type Mic = "idle" | "starting" | "on" | "sending";

/** Press and hold: the microphone records until let go, then the clip goes to the door. */
function HoldToTalk({ talkId }: { talkId: string }) {
  const [mic, setMic] = useState<Mic>("idle");
  const [error, setError] = useState<string | null>(null);
  const rec = useRef<Recorder | null>(null);
  // Let go before the microphone opened: the recording stops as soon as it starts.
  const released = useRef(false);

  useEffect(() => () => rec.current?.cancel(), []);

  async function down(e: PointerEvent<HTMLButtonElement>) {
    e.currentTarget.setPointerCapture?.(e.pointerId);
    if (mic !== "idle") return;
    released.current = false;
    setError(null);
    setMic("starting");
    try {
      rec.current = await startRecording();
    } catch (err) {
      setMic("idle");
      setError(`The microphone didn't open: ${errorText(err)}`);
      return;
    }
    setMic("on");
    if (released.current) void up();
  }

  async function up() {
    released.current = true;
    const r = rec.current;
    if (!r) return;
    rec.current = null;
    setMic("sending");
    try {
      const pcm = await r.stop();
      if (pcm.byteLength > 0) await api.doorClip(talkId, wavFromPcm16(pcm, PANEL_RATE));
    } catch (err) {
      setError(`That didn't play: ${errorText(err)}`);
    } finally {
      setMic("idle");
    }
  }

  function cancel() {
    released.current = true;
    rec.current?.cancel();
    rec.current = null;
    setMic("idle");
  }

  const label =
    mic === "on"
      ? "Talking…"
      : mic === "sending"
        ? "Sending…"
        : mic === "starting"
          ? "…"
          : "Hold to talk";
  return (
    <>
      <button
        type="button"
        className={`door-ptt${mic === "on" ? " on" : ""}`}
        disabled={mic === "sending"}
        onPointerDown={(e) => void down(e)}
        onPointerUp={() => void up()}
        onPointerCancel={cancel}
        onContextMenu={(e) => e.preventDefault()}
      >
        <MicIcon size={26} />
        {label}
      </button>
      {error && <p className="cam-faint door-center door-err">{error}</p>}
    </>
  );
}

/** Typed words, said in the house voice: for when the owner can't speak out loud. */
function TypeToSay({ talkId }: { talkId: string }) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function send() {
    const words = text.trim();
    if (!words) return;
    setSending(true);
    setError(null);
    try {
      await api.doorSay(talkId, words);
      setText("");
    } catch (e) {
      setError(`That didn't play: ${errorText(e)}`);
    } finally {
      setSending(false);
    }
  }
  return (
    <form
      className="door-type"
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
    >
      <input
        value={text}
        maxLength={400}
        placeholder="Or type it, and it's said"
        aria-label="Type something to say at the door"
        onChange={(e) => setText(e.target.value)}
      />
      <button
        type="submit"
        className="cam-ibtn"
        aria-label="Say it"
        disabled={sending || !text.trim()}
      >
        <SendIcon size={20} />
      </button>
      {error && <p className="cam-faint door-err">{error}</p>}
    </form>
  );
}

function Ended({ talk }: { talk: DoorTalk }) {
  return (
    <section className="cam-card door-ended">
      <p>{talk.summary || "The conversation ended."}</p>
      <Lines talk={talk} />
    </section>
  );
}

type Answer = "wait" | "now" | "alert";

function answerOf(s: DetectionSettings): Answer {
  if (!s.answer_door) return "alert";
  return (s.answer_wait_s ?? 20) > 0 ? "wait" : "now";
}

/** The camera's door settings (mock screen 6): listening, and whether jerv answers by itself. */
function DoorSettings({ cameraId, onNotice }: { cameraId: string; onNotice: (w: string) => void }) {
  const [settings, setSettings] = useState<DetectionSettings | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    let alive = true;
    api
      .motionSettings(cameraId)
      .then((out) => alive && setSettings(out.settings))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [cameraId]);
  if (!settings) return null;

  async function save(change: Partial<DetectionSettings>) {
    if (!settings) return;
    setSaving(true);
    try {
      // The whole settings go back: a save replaces them, so the rest rides along unchanged.
      setSettings((await api.saveMotionSettings(cameraId, { ...settings, ...change })).settings);
    } catch (e) {
      onNotice(`Couldn't save: ${errorText(e)}`);
    } finally {
      setSaving(false);
    }
  }

  const answer = answerOf(settings);
  const wait = settings.answer_wait_s || 20;
  const ways: { way: Answer; label: string; sub?: string; change: Partial<DetectionSettings> }[] = [
    {
      way: "wait",
      label: "Wait for me, then jerv answers",
      sub: `after ${wait} s if you haven't picked`,
      change: { answer_door: true, answer_wait_s: wait },
    },
    { way: "now", label: "Jerv answers at once", change: { answer_door: true, answer_wait_s: 0 } },
    { way: "alert", label: "Just alert me", change: { answer_door: false } },
  ];
  return (
    <>
      <h3 className="door-sec">At the door</h3>
      <div className="cam-card door-set">
        <div className="door-srow">
          <div className="cam-grow">
            Listen at the door
            <small>Hears knocks, the doorbell and speech. Keeps nothing.</small>
          </div>
          <Switch
            on={!!settings.listen}
            label="Listen at the door"
            disabled={saving}
            onChange={(on) => void save({ listen: on })}
          />
        </div>
      </div>
      <h3 className="door-sec">When someone comes to the door</h3>
      <fieldset className="cam-card door-set" aria-label="When someone comes to the door">
        {ways.map((w) => (
          <label key={w.way} className="door-srow door-radio">
            <input
              type="radio"
              name={`door-answer-${cameraId}`}
              className="door-radio-in"
              checked={answer === w.way}
              disabled={saving}
              onChange={() => void save(w.change)}
            />
            <span className={`door-dot${answer === w.way ? " on" : ""}`} aria-hidden="true" />
            <span className="cam-grow">
              {w.label}
              {w.sub && <small>{w.sub}</small>}
            </span>
          </label>
        ))}
      </fieldset>
      <p className="cam-faint">
        Jerv answers alerts from the zones set to answer, in the zone editor. A quick drop-off with
        no knock stays quiet.
      </p>
    </>
  );
}
