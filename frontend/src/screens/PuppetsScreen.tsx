// Puppets — the talking presenters a video can put on screen (docs/plans/PUPPETS_PLAN.md P3,
// mock docs/mocks/puppets/e-generate). One screen: the puppet on top, a box to say what new
// one you want, then Keep or Try again. Under the puppet, a line to make it say, so how a
// puppet talks is checked here before a video spends minutes rendering it, and a line to say
// what to change, which redraws that puppet as a second version.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type Puppet, type PuppetJob, type PuppetSaid, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import {
  CheckIcon,
  LockIcon,
  PencilIcon,
  PlayIcon,
  RefreshIcon,
  StopIcon,
  ZapIcon,
} from "../components/icons";
import { PuppetStage, Thumb } from "../puppets/PuppetStage";
import "./puppets.css";

const POLL_MS = 1500;
const HOLD_MS = 500;
// Polls in a row that may fail before the screen stops watching a drawing.
const POLL_MISSES = 8;
const HOLD_SLOP_PX = 10;
const SAY_MAX = 300;
const CHANGE_MAX = 500;
// What the screen keeps of a drawing's thinking, as the box's own tail does.
const THINKING_MAX = 6000;
const LIVE_RETRY_MS = 1000;
// Which puppet each redrawn draft came from, kept on the phone so Try again still redoes the
// change after the screen reopens. A draft is swept in a day, so the list stays short.
const BASES_KEY = "jb.puppet-bases";
const BASES_KEPT = 40;

function bases(): [string, string][] {
  try {
    const got: unknown = JSON.parse(localStorage.getItem(BASES_KEY) ?? "[]");
    return Array.isArray(got) ? (got as [string, string][]) : [];
  } catch {
    return [];
  }
}

function baseOf(draft: string): string | null {
  return bases().find(([d]) => d === draft)?.[1] ?? null;
}

function rememberBase(draft: string, base: string) {
  const list = [[draft, base], ...bases().filter(([d]) => d !== draft)].slice(0, BASES_KEPT);
  try {
    localStorage.setItem(BASES_KEY, JSON.stringify(list));
  } catch {
    // A phone that refuses storage only loses the base on reopening.
  }
}

/** A painted puppet carries its pictures in its rig. The language model can't redraw one,
 *  so it gets no change line; Try again paints it anew. */
function painted(p: Puppet): boolean {
  return p.svg.includes("<image");
}

function errorText(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.status === 503)
    return "The box has no voice service running right now.";
  if (!(err instanceof Error) || !err.message) return fallback;
  // The box answers in short lowercase phrases; on screen each is a sentence.
  const m = err.message.trim();
  return `${m.charAt(0).toUpperCase()}${m.slice(1)}${/[.!?]$/.test(m) ? "" : "."}`;
}

export function PuppetsScreen() {
  const [saved, setSaved] = useState<Puppet[]>([]);
  const [current, setCurrent] = useState<Puppet | null>(null);
  // A drawing not kept yet: it shows with New, Keep and Try again until one is tapped.
  const [fresh, setFresh] = useState<Puppet | null>(null);
  // The puppet a shown drawing was redrawn from, so Try again redoes that change on it
  // rather than drawing the change's words as a puppet of their own.
  const [freshFrom, setFreshFrom] = useState<string | null>(null);
  const [change, setChange] = useState("");
  // How a new puppet is made: drawn as SVG by the language model, or painted by the image
  // model in whatever style the words ask for (owner, 2026-12-30: "I like").
  const [mode, setMode] = useState<"drawing" | "picture">("drawing");
  const [prompt, setPrompt] = useState("");
  const [drawing, setDrawing] = useState(false);
  const [line, setLine] = useState("");
  const [saying, setSaying] = useState(false);
  const [said, setSaid] = useState<PuppetSaid | null>(null);
  const [audio, setAudio] = useState<HTMLAudioElement | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<Puppet | null>(null);
  const [keeping, setKeeping] = useState(false);
  // The drawing's work as it happens: the model's thinking and how much it has written.
  const [work, setWork] = useState<{ thinking: string; written: number } | null>(null);
  const [drafts, setDrafts] = useState<Puppet[]>([]);
  const [tries, setTries] = useState<PuppetJob[]>([]);
  const following = useRef<string | null>(null);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    // Drafts too: a drawing that finished while the screen was closed is one of them, and
    // showing only kept puppets hid two that worked (owner, 2026-12-30: "the new puppet
    // doesn't appear").
    api.puppets(true).then(
      (list) => {
        if (!alive.current) return;
        const kept = list.puppets.filter((p) => p.kept);
        setSaved(kept);
        setDrafts(list.puppets.filter((p) => !p.kept));
        setCurrent((c) => c ?? kept[0] ?? null);
      },
      (err) => alive.current && setError(errorText(err, "The puppets didn't load.")),
    );
    // A drawing still running when the screen opens is picked back up, and the last tries
    // are there to read: what the model thought and, for one that failed, why.
    api.puppetJobs().then(
      (jobs) => {
        if (!alive.current) return;
        setTries(jobs);
        // A change that finished while the screen was closed was never followed here.
        for (const j of jobs) if (j.puppet && j.start_from) rememberBase(j.puppet.id, j.start_from);
        const running = jobs.find((j) => j.status === "drawing");
        if (running) void follow(running);
      },
      () => undefined,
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
    setFreshFrom(null);
    setChange("");
    setCurrent(p);
  }

  /** Watch one drawing to its end. A poll that fails is tried again (a phone waking up, a
   *  blip on the wire); only the box saying the job is gone ends the watch early. */
  async function follow(
    started: PuppetJob,
    discard: Puppet | null = null,
    from: string | null = null,
  ): Promise<Puppet | null> {
    // One watch per drawing: the mount's pick-up and a Generate tapped as the screen opened
    // can both find the same running job.
    if (following.current === started.job_id) return null;
    const base = from ?? (started.start_from || null);
    following.current = started.job_id;
    setDrawing(true);
    setWork({ thinking: started.thinking ?? "", written: started.written ?? 0 });
    const live = watchLive(started.job_id);
    let job = started;
    let misses = 0;
    try {
      while (job.status === "drawing") {
        await new Promise((r) => setTimeout(r, POLL_MS));
        if (!alive.current) return null;
        try {
          job = await api.puppetJob(job.job_id);
          misses = 0;
        } catch (err) {
          if (err instanceof ApiError && err.status === 404) {
            setError("The box restarted while it was drawing, so that drawing was lost.");
            return null;
          }
          misses += 1;
          if (misses >= POLL_MISSES) throw err;
        }
      }
      live.stop();
      setWork({ thinking: job.thinking ?? "", written: job.written ?? 0 });
      if (!alive.current) return null;
      const done = job;
      setTries((list) => [done, ...list.filter((t) => t.job_id !== done.job_id)]);
      if (job.status === "failed" || !job.puppet) {
        const why = (job.error || "the model gave nothing usable").replace(/[.\s]+$/, "");
        setError(`The drawing failed: ${why}. Its thinking is below.`);
        return null;
      }
      const made = job.puppet;
      if (base) rememberBase(made.id, base);
      setFresh(made);
      setFreshFrom(base);
      setDrafts((list) => [made, ...list.filter((d) => d.id !== made.id && d.id !== discard?.id)]);
      // Try again replaces the drawing it was shown instead of piling up unkept drafts.
      if (discard) void api.puppetDelete(discard.id).catch(() => undefined);
      return made;
    } catch (err) {
      if (alive.current) setError(errorText(err, "The box stopped answering about the drawing."));
      return null;
    } finally {
      live.stop();
      if (following.current === started.job_id) following.current = null;
      if (alive.current) setDrawing(false);
    }
  }

  /** The drawing's thinking streamed piece by piece as the model writes it, like the chat's
   *  reasoning, painted once a frame. The poll carries only the result, never the thinking
   *  (owner, 2026-12-30: "Reasoning traces need real streaming… disallow the chunked path");
   *  a feed that drops reconnects, and its snapshot picks up where the drawing is. */
  function watchLive(jobId: string) {
    const abort = new AbortController();
    let text = "";
    let written = 0;
    let frame = 0;
    const paint = () => {
      frame = 0;
      if (alive.current && !abort.signal.aborted) setWork({ thinking: text, written });
    };
    const soon = () => {
      if (!frame) frame = requestAnimationFrame(paint);
    };
    void (async () => {
      while (!abort.signal.aborted) {
        try {
          for await (const event of api.puppetJobLive(jobId, abort.signal)) {
            if (event.type === "snapshot") {
              text = event.thinking;
              written = event.written;
            } else if (event.type === "thinking") {
              text += event.text;
              if (text.length > THINKING_MAX) text = `…${text.slice(-THINKING_MAX)}`;
            } else if (event.type === "written") {
              written = event.written;
            } else return;
            soon();
          }
        } catch (err) {
          // A drawing the box no longer has is the poll's to report.
          if (err instanceof ApiError && err.status === 404) return;
        }
        await new Promise((r) => setTimeout(r, LIVE_RETRY_MS));
      }
    })();
    return {
      stop: () => {
        abort.abort();
        if (frame) cancelAnimationFrame(frame);
        frame = 0;
      },
    };
  }

  /** Draw a puppet from the words, or with `from`, redraw that puppet with the words as the
   *  change. `replace` throws away the unkept drawing on the stage once the new one lands
   *  (Try again); a change keeps it in the drafts, so a worse second version loses nothing. */
  async function generate(
    words: string,
    from: string | null = null,
    replace = true,
    how: "drawing" | "picture" = mode,
  ): Promise<Puppet | null> {
    const trimmed = words.trim();
    if (!trimmed || drawing) return null;
    stop();
    setError(null);
    // Busy from the tap, not from the box's answer, so a second tap can't start a second.
    setDrawing(true);
    const discard = replace ? fresh : null;
    let job: PuppetJob;
    try {
      job = from
        ? await api.puppetGenerate(trimmed, from)
        : how === "picture"
          ? await api.puppetGenerate(trimmed, undefined, "picture")
          : await api.puppetGenerate(trimmed);
    } catch (err) {
      if (alive.current) {
        // A refusal while another drawing is being watched leaves that one busy.
        if (!following.current) setDrawing(false);
        setError(errorText(err, "The box couldn't start a drawing."));
      }
      return null;
    }
    return alive.current ? follow(job, discard?.kept ? null : discard, from) : null;
  }

  async function redraw() {
    if (!shown || !change.trim()) return;
    const words = change;
    // Cleared only once a version lands: a refused or failed drawing keeps the words to retry.
    const made = await generate(words, shown.id, false);
    if (made && alive.current) setChange((c) => (c === words ? "" : c));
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
      setDrafts((list) => list.filter((d) => d.id !== kept.id));
      setCurrent(kept);
      setFresh(null);
      setFreshFrom(null);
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

      <div className="seg-row pup-mode" role="tablist" aria-label="How to make it">
        {(["drawing", "picture"] as const).map((m) => (
          <button
            type="button"
            key={m}
            role="tab"
            aria-selected={mode === m}
            className={`seg${mode === m ? " seg-on" : ""}`}
            disabled={drawing}
            onClick={() => setMode(m)}
          >
            {m === "drawing" ? "Drawing" : "Picture"}
          </button>
        ))}
      </div>
      <div className="pup-gen">
        <textarea
          value={prompt}
          placeholder={
            mode === "picture"
              ? "Describe it and its style: a black lab in watercolor…"
              : "Describe a new puppet…"
          }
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

      {work && (drawing || work.thinking) && <Thinking work={work} drawing={drawing} />}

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
            onClick={() =>
              void generate(
                fresh.prompt || prompt,
                freshFrom,
                true,
                painted(fresh) ? "picture" : "drawing",
              )
            }
          >
            <RefreshIcon size={18} />
            Try again
          </button>
        </div>
      )}

      {shown && !drawing && !painted(shown) && (
        <form
          className="pup-say pup-change"
          onSubmit={(e) => {
            e.preventDefault();
            void redraw();
          }}
        >
          <input
            type="text"
            value={change}
            maxLength={CHANGE_MAX}
            placeholder={`What should change? "The collar looks funny"`}
            aria-label={`What should change about ${shown.name}`}
            onChange={(e) => setChange(e.target.value)}
          />
          <button type="submit" className="pup-ghost" disabled={keeping || !change.trim()}>
            <PencilIcon size={16} />
            Change
          </button>
        </form>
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

      {drafts.length > 0 && (
        <>
          <div className="pup-label">Today's drawings, not kept yet</div>
          <div className="pup-strip">
            {drafts.map((p) => (
              <button
                key={p.id}
                type="button"
                className={`pup-th${fresh?.id === p.id ? " on" : ""}`}
                aria-pressed={fresh?.id === p.id}
                onClick={() => {
                  stop();
                  setFresh(p);
                  setFreshFrom(baseOf(p.id));
                  setChange("");
                  setPrompt((w) => w || p.prompt);
                }}
              >
                <Thumb puppet={p} />
                <span>{p.name}</span>
              </button>
            ))}
          </div>
        </>
      )}

      {tries.some((t) => t.status !== "drawing") && (
        <>
          <div className="pup-label">Recent tries</div>
          <ul className="pup-tries">
            {tries
              .filter((t) => t.status !== "drawing")
              .map((t) => (
                <li key={t.job_id}>
                  <details>
                    <summary>
                      <span className={t.status === "failed" ? "pup-bad" : "pup-good"}>
                        {t.status === "failed" ? "Failed" : "Drew"}
                      </span>{" "}
                      {t.puppet ? `${t.puppet.name}, from ` : ""}“{t.words}”
                      {t.seconds !== undefined ? ` · ${Math.round(t.seconds)} s` : ""}
                    </summary>
                    {t.error && <p className="pup-error">{t.error}</p>}
                    {t.thinking ? (
                      <pre className="pup-think-text">{t.thinking}</pre>
                    ) : (
                      <p className="muted">The model showed no thinking for this one.</p>
                    )}
                  </details>
                </li>
              ))}
          </ul>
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

/** The model's thinking as it draws, kept to its latest lines and scrolled to the end, open
 *  while it works and folded once the drawing is in, where a tap reads it back. */
function Thinking({
  work,
  drawing,
}: {
  work: { thinking: string; written: number };
  drawing: boolean;
}) {
  const box = useRef<HTMLPreElement>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: scroll on each new line
  useEffect(() => {
    const el = box.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [work.thinking]);
  const status = drawing
    ? work.written > 0
      ? `Drawing: ${work.written.toLocaleString()} characters written`
      : work.thinking
        ? "Thinking"
        : "Waiting for the model"
    : "How it thought";
  return (
    <details className="pup-think" open={drawing || undefined}>
      <summary>{status}</summary>
      {work.thinking ? (
        <pre ref={box} aria-live="off">
          {work.thinking}
        </pre>
      ) : (
        <p className="muted">
          {drawing ? "Nothing yet. A model that doesn't think out loud shows nothing here." : ""}
        </p>
      )}
    </details>
  );
}
