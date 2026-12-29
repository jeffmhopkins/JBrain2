// Puppets — the talking presenters a video can put on screen (docs/plans/PUPPETS_PLAN.md P3,
// mock docs/mocks/puppets/e-generate). One screen: the puppet on top, a box to say what new
// one you want, then Keep or Try again. Under the puppet, a line to make it say, so how a
// puppet talks is checked here before a video spends minutes rendering it.

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiError, type Puppet, type PuppetSaid, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { CheckIcon, LockIcon, PlayIcon, RefreshIcon, StopIcon, ZapIcon } from "../components/icons";
import { mountPuppet } from "../puppets/puppet";
import "./puppets.css";

const POLL_MS = 1500;
const HOLD_MS = 500;
const HOLD_SLOP_PX = 10;
const SAY_MAX = 300;

function errorText(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.status === 503)
    return "The box has no voice service running right now.";
  if (!(err instanceof Error) || !err.message) return fallback;
  // The box answers in short lowercase phrases; on screen each is a sentence.
  const m = err.message.trim();
  return `${m.charAt(0).toUpperCase()}${m.slice(1)}${/[.!?]$/.test(m) ? "" : "."}`;
}

const REDUCED =
  typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? () => window.matchMedia("(prefers-reduced-motion: reduce)").matches
    : () => false;

/** One puppet, inlined and driven by the renderer's own driver. While `said` plays, its mouth
 *  follows the line's cues off the audio's clock; otherwise it idles, blinking. */
function PuppetStage({
  puppet,
  said,
  audio,
}: {
  puppet: Puppet;
  said: PuppetSaid | null;
  audio: HTMLAudioElement | null;
}) {
  const host = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    // A fresh copy on every mount: the driver rewrites the mouth's insides as it draws.
    el.innerHTML = puppet.svg;
    if (!puppet.svg) return;
    const draw = mountPuppet(puppet, puppet.key, said);
    if (!draw) return;
    // Reduced motion keeps the puppet still while idle; talking is the point, so it stays.
    if (!said && REDUCED()) {
      draw(0);
      return;
    }
    const begun = performance.now();
    let frame = 0;
    const tick = () => {
      // The idle clock wraps where the driver's blink schedule ends.
      const t = said && audio ? audio.currentTime : ((performance.now() - begun) / 1000) % 900;
      draw(t);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [puppet, said, audio]);

  if (!puppet.svg) {
    return (
      <p className="muted pup-empty">This puppet's drawing no longer passes the box's checks.</p>
    );
  }
  return <div className="pup-svg" ref={host} role="img" aria-label={puppet.name} />;
}

/** A still of a puppet for the Saved strip, under its own key so it never shares an id with
 *  the preview above it. */
function Thumb({ puppet }: { puppet: Puppet }) {
  const host = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    el.innerHTML = puppet.thumb;
    mountPuppet(puppet, `${puppet.key}t`, null)?.(0);
  }, [puppet]);
  return <div className="pup-svg" ref={host} />;
}

export function PuppetsScreen() {
  const [saved, setSaved] = useState<Puppet[]>([]);
  const [current, setCurrent] = useState<Puppet | null>(null);
  // A drawing not kept yet: it shows with New, Keep and Try again until one is tapped.
  const [fresh, setFresh] = useState<Puppet | null>(null);
  const [prompt, setPrompt] = useState("");
  const [drawing, setDrawing] = useState(false);
  const [line, setLine] = useState("");
  const [saying, setSaying] = useState(false);
  const [said, setSaid] = useState<PuppetSaid | null>(null);
  const [audio, setAudio] = useState<HTMLAudioElement | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<Puppet | null>(null);
  const [keeping, setKeeping] = useState(false);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    api.puppets().then(
      (list) => {
        if (!alive.current) return;
        setSaved(list.puppets);
        setCurrent((c) => c ?? list.puppets[0] ?? null);
      },
      (err) => alive.current && setError(errorText(err, "The puppets didn't load.")),
    );
    return () => {
      alive.current = false;
    };
  }, []);

  const stop = useCallback(() => {
    audio?.pause();
    setAudio(null);
    setSaid(null);
  }, [audio]);

  useEffect(() => () => audio?.pause(), [audio]);

  const shown = fresh ?? current;
  const shownId = useRef<string | null>(null);
  const held = useRef<{ id: string; el: HTMLAudioElement; out: PuppetSaid } | null>(null);
  shownId.current = shown?.id ?? null;

  function pick(p: Puppet) {
    stop();
    setFresh(null);
    setCurrent(p);
  }

  async function generate(words: string) {
    const trimmed = words.trim();
    if (!trimmed || drawing) return;
    stop();
    setError(null);
    setDrawing(true);
    const discard = fresh;
    try {
      let job = await api.puppetGenerate(trimmed);
      while (job.status === "drawing") {
        await new Promise((r) => setTimeout(r, POLL_MS));
        if (!alive.current) return;
        job = await api.puppetJob(job.job_id);
      }
      if (!alive.current) return;
      if (job.status === "failed" || !job.puppet) {
        setError(job.error || "That puppet didn't come out. Try different words.");
        return;
      }
      setFresh(job.puppet);
      // Try again replaces the drawing it was shown instead of piling up unkept drafts.
      if (discard) void api.puppetDelete(discard.id).catch(() => undefined);
    } catch (err) {
      if (alive.current) setError(errorText(err, "The box couldn't start a drawing."));
    } finally {
      if (alive.current) setDrawing(false);
    }
  }

  async function keep() {
    if (!fresh || keeping) return;
    setKeeping(true);
    try {
      const kept = await api.puppetUpdate(fresh.id, { kept: true });
      if (!alive.current) return;
      // Where the box lists it on the next load: newest of the owner's, after Tom and Scout.
      setSaved((list) => {
        const rest = list.filter((x) => x.id !== kept.id);
        const at = rest.findIndex((x) => !x.locked);
        return at < 0 ? [...rest, kept] : [...rest.slice(0, at), kept, ...rest.slice(at)];
      });
      setCurrent(kept);
      setFresh(null);
    } catch (err) {
      if (alive.current) setError(errorText(err, "That puppet wasn't saved."));
    } finally {
      if (alive.current) setKeeping(false);
    }
  }

  function playHeld(): boolean {
    const line = held.current;
    held.current = null;
    if (!line || line.id !== shown?.id) return false;
    setError(null);
    setSaid(line.out);
    setAudio(line.el);
    line.el.currentTime = 0;
    line.el.play().catch(() => {
      setAudio(null);
      setSaid(null);
    });
    return true;
  }

  async function say(text: string) {
    const words = text.trim().slice(0, SAY_MAX);
    if (!shown || !words || saying) return;
    held.current = null;
    stop();
    setError(null);
    setSaying(true);
    try {
      const asked = shown.id;
      const out = await api.puppetSay(asked, words);
      // The owner moved to another puppet while it was voiced: this one's line is not theirs.
      if (!alive.current || shownId.current !== asked) return;
      const el = new Audio(`data:${out.media_type};base64,${out.audio}`);
      el.onended = () => {
        setAudio(null);
        setSaid(null);
      };
      setSaid(out);
      setAudio(el);
      try {
        await el.play();
      } catch (err) {
        // A phone can refuse sound that starts after a wait; the stage must not freeze on it.
        // The line is held, so the next tap on play starts it inside that tap, which a phone
        // allows, rather than asking the box again and waiting into the same refusal.
        setAudio(null);
        setSaid(null);
        if (err instanceof DOMException && err.name === "NotAllowedError" && alive.current) {
          held.current = { id: asked, el, out };
          setError("The phone held the sound back. Tap play to hear it.");
        }
      }
    } catch (err) {
      if (alive.current) setError(errorText(err, "The puppet couldn't say that."));
    } finally {
      if (alive.current) setSaying(false);
    }
  }

  async function rename(p: Puppet, name: string) {
    const next = name.trim();
    if (!next || next === p.name) {
      setEditing(null);
      return;
    }
    try {
      const out = await api.puppetUpdate(p.id, { name: next });
      setSaved((list) => list.map((x) => (x.id === out.id ? out : x)));
      setCurrent((c) => (c?.id === out.id ? out : c));
      setEditing(null);
    } catch (err) {
      setError(errorText(err, "That name didn't save."));
    }
  }

  async function remove(p: Puppet) {
    try {
      await api.puppetDelete(p.id);
      const rest = saved.filter((x) => x.id !== p.id);
      setSaved(rest);
      if (current?.id === p.id && rest[0]) {
        // A drawing on the stage stays there; only what sits under it changes.
        if (fresh) setCurrent(rest[0]);
        else pick(rest[0]);
      }
      setEditing(null);
    } catch (err) {
      setError(errorText(err, "That puppet wasn't deleted."));
    }
  }

  const talking = said !== null;
  const greeting = shown ? `Hi, I'm ${shown.name}.` : "";

  return (
    <main className="screen-body pup-screen">
      <div className="pup-stage">
        {shown ? (
          <PuppetStage puppet={shown} said={said} audio={audio} />
        ) : (
          <p className="muted pup-empty">{error ? "" : "Loading the puppets…"}</p>
        )}
        {drawing && (
          <output className="pup-busy">
            <div>
              <div className="pup-spin" aria-hidden="true" />
              Making a new puppet…
            </div>
          </output>
        )}
      </div>

      {shown && (
        <div className="pup-row">
          <span className="pup-name">{shown.name}</span>
          {fresh ? (
            <span className="pup-chip pup-chip-new">
              <ZapIcon size={13} />
              New
            </span>
          ) : (
            shown.locked && (
              <span className="pup-chip">
                <LockIcon size={13} />
                Locked
              </span>
            )
          )}
          <button
            type="button"
            className="pup-ghost pup-play"
            aria-label={talking ? "Stop" : "Play"}
            disabled={saying}
            onClick={() => (talking ? stop() : playHeld() || void say(line || greeting))}
          >
            {talking ? <StopIcon size={18} /> : <PlayIcon size={18} />}
          </button>
        </div>
      )}

      {shown && (
        <form
          className="pup-say"
          onSubmit={(e) => {
            e.preventDefault();
            void say(line);
          }}
        >
          <input
            type="text"
            value={line}
            maxLength={SAY_MAX}
            placeholder="Say something…"
            aria-label="Say something"
            onChange={(e) => setLine(e.target.value)}
          />
          <button type="submit" className="pup-ghost" disabled={saying || !line.trim()}>
            {saying ? "Saying" : "Say"}
          </button>
        </form>
      )}

      <div className="pup-gen">
        <textarea
          value={prompt}
          placeholder="Describe a new puppet…"
          aria-label="Describe a new puppet"
          onChange={(e) => setPrompt(e.target.value)}
        />
        <button
          type="button"
          className="pup-primary pup-gen-btn"
          disabled={drawing || !prompt.trim()}
          onClick={() => void generate(prompt)}
        >
          <ZapIcon size={18} />
          {drawing ? "Working" : "Generate"}
        </button>
      </div>

      {fresh && !drawing && (
        <div className="pup-actions">
          <button
            type="button"
            className="pup-primary"
            disabled={keeping}
            onClick={() => void keep()}
          >
            <CheckIcon size={18} />
            Keep
          </button>
          <button
            type="button"
            className="pup-ghost"
            disabled={keeping}
            onClick={() => void generate(fresh.prompt || prompt)}
          >
            <RefreshIcon size={18} />
            Try again
          </button>
        </div>
      )}

      {error && (
        <p className="pup-error" role="alert">
          {error}
        </p>
      )}

      {saved.length > 0 && (
        <>
          <div className="pup-label">Saved</div>
          <div className="pup-strip">
            {saved.map((p) => (
              <SavedThumb
                key={p.id}
                puppet={p}
                on={!fresh && current?.id === p.id}
                onPick={() => pick(p)}
                onHold={() => !p.locked && setEditing(p)}
              />
            ))}
          </div>
        </>
      )}

      {editing && (
        <EditSheet
          puppet={editing}
          onClose={() => setEditing(null)}
          onRename={(name) => void rename(editing, name)}
          onDelete={() => void remove(editing)}
        />
      )}
    </main>
  );
}

/** A tile in the Saved strip: a tap switches to it, a long press opens rename and delete. */
function SavedThumb({
  puppet,
  on,
  onPick,
  onHold,
}: {
  puppet: Puppet;
  on: boolean;
  onPick: () => void;
  onHold: () => void;
}) {
  const timer = useRef<number | null>(null);
  const held = useRef(false);
  const start = useRef<[number, number] | null>(null);
  const clear = () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    start.current = null;
  };
  // A tile removed mid-press must not open the sheet for a puppet that is gone.
  useEffect(
    () => () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    },
    [],
  );
  return (
    <button
      type="button"
      className={`pup-th${on ? " on" : ""}`}
      aria-pressed={on}
      title={puppet.locked ? puppet.name : `${puppet.name}: long press to rename or delete`}
      onPointerDown={(e) => {
        held.current = false;
        clear();
        start.current = [e.clientX, e.clientY];
        timer.current = window.setTimeout(() => {
          held.current = true;
          onHold();
        }, HOLD_MS);
      }}
      onPointerMove={(e) => {
        // A swipe along the strip is a scroll, not a press.
        const at = start.current;
        if (at && Math.hypot(e.clientX - at[0], e.clientY - at[1]) > HOLD_SLOP_PX) clear();
      }}
      onPointerUp={clear}
      onPointerLeave={clear}
      onPointerCancel={clear}
      onContextMenu={(e) => {
        e.preventDefault();
        clear();
        held.current = true;
        onHold();
      }}
      onClick={() => {
        if (held.current) {
          held.current = false;
          return;
        }
        onPick();
      }}
    >
      <Thumb puppet={puppet} />
      <span>{puppet.name}</span>
    </button>
  );
}

function EditSheet({
  puppet,
  onClose,
  onRename,
  onDelete,
}: {
  puppet: Puppet;
  onClose: () => void;
  onRename: (name: string) => void;
  onDelete: () => void;
}) {
  const [name, setName] = useState(puppet.name);
  return (
    <Sheet title={puppet.name} onClose={onClose}>
      <form
        className="pup-edit"
        onSubmit={(e) => {
          e.preventDefault();
          onRename(name);
        }}
      >
        <input
          type="text"
          value={name}
          maxLength={40}
          aria-label="Name"
          onChange={(e) => setName(e.target.value)}
        />
        <button type="submit" className="pup-primary">
          Rename
        </button>
        <button type="button" className="pup-ghost pup-danger" onClick={onDelete}>
          Delete
        </button>
      </form>
    </Sheet>
  );
}
