// The song page's new parts (YUE2_MUSIC_PLAN Y3, the owner's pick A with B's ask bar,
// docs/mocks/music-reimagined/): the song's sections as bands on its timeline, the ask bar
// that plans an edit, and the Score tab. Every edit renders through the screen's one render
// path (`onRender`), so a song from an edit lands, plays and lists like any other.

import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  type GenerateMusicRequest,
  type GeneratedMusicOut,
  type LyricLine,
  MUSIC_YUE2_MODEL_ID,
  type MusicEditPlan,
  api,
} from "../api/client";
import { useLyricCheck, wantsLyricCheck } from "./LyricSheet";
import type { TrackPlayer } from "./MusicPlayer";

export interface Section {
  name: string;
  /** Which time this name is sung, from 1: "the second chorus" is Chorus 2. */
  nth: number;
  start: number;
  end: number;
}

/** The song's sections in order with their times, from its lyric check's lines: runs of
 * lines under one tag, grouped over every line so an unheard verse still splits the choruses
 * either side of it, then kept only where a line was heard. The same rule as the backend's
 * `splice.section_runs`, so "the second chorus" is the same run on the page and to jerv. */
export function sectionsOf(lines: LyricLine[]): Section[] {
  const runs: { name: string; lines: LyricLine[] }[] = [];
  for (const line of lines) {
    const name = line.section.trim() || "Song";
    const last = runs[runs.length - 1];
    if (last && last.name === name) last.lines.push(line);
    else runs.push({ name, lines: [line] });
  }
  const out: Section[] = [];
  for (const run of runs) {
    const starts = run.lines.flatMap((l) => (l.start_ms === null ? [] : [l.start_ms]));
    const ends = run.lines.flatMap((l) => (l.end_ms === null ? [] : [l.end_ms]));
    if (starts.length === 0 || ends.length === 0) continue;
    const nth = out.filter((s) => s.name === run.name).length + 1;
    out.push({
      name: run.name,
      nth,
      start: Math.min(...starts) / 1000,
      end: Math.max(...ends) / 1000,
    });
  }
  return out;
}

export function sectionLabel(s: Section, all: Section[]): string {
  const repeats = all.filter((x) => x.name === s.name).length > 1;
  return repeats ? `${s.name} ${s.nth}` : s.name;
}

function clock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** The song's lyric check, polled while it runs, and its sections from it: one read shared
 * with the Lyrics tab, so a check that finishes (or a Check again) draws the bands at once.
 * No sections for an instrumental or a song not checked yet: the page then shows no bands. */
export function useSongCheck(track: GeneratedMusicOut): {
  lyric: ReturnType<typeof useLyricCheck>;
  sections: Section[];
} {
  const lyric = useLyricCheck(track.id, wantsLyricCheck(track));
  const check = lyric.check;
  const sections = useMemo(
    () => (check?.state === "done" ? sectionsOf(check.lines ?? []) : []),
    [check],
  );
  return { lyric, sections };
}

export function SectionBands({
  track,
  sections,
  selected,
  onSelect,
}: {
  track: GeneratedMusicOut;
  sections: Section[];
  selected: Section | null;
  onSelect: (s: Section | null) => void;
}): ReactNode {
  if (sections.length === 0) return null;
  const total = Math.max(track.durationS, sections[sections.length - 1]?.end ?? 0) || 1;
  return (
    <fieldset className="musections" aria-label="Sections">
      {sections.map((s) => {
        const on = selected === s;
        return (
          <button
            key={`${s.name}-${s.nth}`}
            type="button"
            className={`musection${on ? " on" : ""}`}
            style={{
              left: `${(s.start / total) * 100}%`,
              width: `${((s.end - s.start) / total) * 100}%`,
            }}
            aria-pressed={on}
            aria-label={`${sectionLabel(s, sections)}, ${clock(s.start)} to ${clock(s.end)}`}
            onClick={() => onSelect(on ? null : s)}
          >
            <span>{sectionLabel(s, sections)}</span>
          </button>
        );
      })}
    </fieldset>
  );
}

/** A YuE2 render request from a stored song: its words, seed and language, rendered from
 * `score` with `prompt`, over `window` when one is given, or kept up to `extendFrom` and
 * carried on from there by the longer score (Y6). */
export function editRequest(
  track: GeneratedMusicOut,
  change: {
    prompt: string;
    score: string;
    lyrics?: string;
    window?: [number, number] | null;
    extendFrom?: number | null;
  },
): GenerateMusicRequest {
  return {
    prompt: change.prompt,
    durationS: null,
    seed: track.seed,
    lyrics: change.lyrics ?? track.lyrics,
    language: track.language || "en",
    model: MUSIC_YUE2_MODEL_ID,
    score: change.score,
    sourceId: track.id,
    windowStartS: change.window ? change.window[0] : null,
    windowEndS: change.window ? change.window[1] : null,
    extendFromS: change.extendFrom ?? null,
  };
}

/** A plan's request: the ask bar's and the Reshape panel's are applied the same way. */
function planRequest(track: GeneratedMusicOut, p: MusicEditPlan): GenerateMusicRequest {
  const window: [number, number] | null =
    p.windowStartS !== null && p.windowEndS !== null ? [p.windowStartS, p.windowEndS] : null;
  return editRequest(track, {
    prompt: p.prompt,
    score: p.score,
    lyrics: p.lyrics,
    window,
    extendFrom: p.extendFromS,
  });
}

/** A plan read before anything renders: its steps (or why it can't be done), what of the
 * take it keeps, and Apply. */
function PlanCard({
  plan,
  busy,
  onApply,
  onDismiss,
}: {
  plan: MusicEditPlan;
  busy: boolean;
  onApply: () => void;
  onDismiss: () => void;
}): ReactNode {
  return (
    <section className="muplan" aria-label="The plan">
      {plan.refusal ? (
        <p className="munote">{plan.refusal}</p>
      ) : (
        <>
          <ol>
            {plan.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
          {Boolean(plan.remove?.length || plan.keep?.length) && (
            <p className="munote">
              The exact take, split into stems and mixed again; nothing is rendered.
            </p>
          )}
          {plan.windowStartS !== null && plan.windowEndS !== null && (
            <p className="munote">
              Only {clock(plan.windowStartS)}–{clock(plan.windowEndS)} is rendered again; the rest
              stays the take you have.
            </p>
          )}
          {plan.extendFromS !== null && (
            <p className="munote">
              Up to {clock(plan.extendFromS)} stays the take you have; the new bars are cut on after
              it.
            </p>
          )}
          <div className="muplanacts">
            <button type="button" className="muact" onClick={onDismiss}>
              Not this
            </button>
            <button type="button" className="mubtn" disabled={busy} onClick={onApply}>
              Apply
            </button>
          </div>
        </>
      )}
    </section>
  );
}

/** The ask bar: say what to change, read the plan, apply it. Nothing renders until Apply. */
export function AskBar({
  track,
  busy,
  onRender,
  onStems,
}: {
  track: GeneratedMusicOut;
  busy: boolean;
  onRender: (req: GenerateMusicRequest) => void;
  /** A stems edit ("remove the drums"): a mix of the exact take, not a render. */
  onStems?: (plan: MusicEditPlan) => void;
}): ReactNode {
  const [text, setText] = useState("");
  const [asking, setAsking] = useState(false);
  const [plan, setPlan] = useState<MusicEditPlan | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function ask(): Promise<void> {
    const words = text.trim();
    if (!words || asking) return;
    setAsking(true);
    setError(null);
    setPlan(null);
    try {
      setPlan(await api.askMusicEdit(track.id, words));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "The plan couldn't be made; try again.");
    } finally {
      setAsking(false);
    }
  }

  function apply(p: MusicEditPlan): void {
    if (p.remove?.length || p.keep?.length) {
      onStems?.(p);
      setPlan(null);
      setText("");
      return;
    }
    onRender(planRequest(track, p));
    setPlan(null);
    setText("");
  }

  return (
    <div className="muask">
      <form
        className="muaskrow"
        onSubmit={(e) => {
          e.preventDefault();
          void ask();
        }}
      >
        <input
          type="text"
          className="muaskbox"
          aria-label="Change something"
          placeholder="Change something… “remove the drums”, “redo the second chorus”"
          value={text}
          maxLength={600}
          onChange={(e) => setText(e.target.value)}
        />
        <button type="submit" className="mubtn muasksend" disabled={!text.trim() || asking}>
          {asking ? "Planning…" : "Plan"}
        </button>
      </form>
      {error && (
        <p className="munote muerr" role="alert">
          {error}
        </p>
      )}
      {plan && (
        <PlanCard
          plan={plan}
          busy={busy}
          onApply={() => apply(plan)}
          onDismiss={() => setPlan(null)}
        />
      )}
    </div>
  );
}

type Abc = { renderAbc: (el: HTMLElement, abc: string, opts: object) => unknown };

/** The score drawn as notation by abcjs, loaded on first use so it costs the rest of the
 * PWA nothing (YUE2_MUSIC_PLAN §6). Read-only: edits happen in the text. */
function Notation({ score }: { score: string }): ReactNode {
  const ref = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    const timer = window.setTimeout(() => {
      import("abcjs").then(
        (mod) => {
          const abc = ((mod as { default?: Abc }).default ?? mod) as Abc;
          if (live && ref.current) abc.renderAbc(ref.current, score, { responsive: "resize" });
        },
        () => live && setFailed(true),
      );
    }, 250);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [score]);
  if (failed) return null;
  return <div className="munotation" ref={ref} aria-label="The score as notation" />;
}

/** The Score tab: the notation, the ABC text and the style, and a render from them; with a
 * section picked, only that stretch is rendered again. */
export function ScoreTab({
  track,
  section,
  sections,
  busy,
  onRender,
}: {
  track: GeneratedMusicOut;
  section: Section | null;
  sections: Section[];
  busy: boolean;
  onRender: (req: GenerateMusicRequest) => void;
}): ReactNode {
  const [original, setOriginal] = useState<string | null>(null);
  const [score, setScore] = useState("");
  const [style, setStyle] = useState(track.prompt);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.getMusicScore(track.id).then(
      (text) => {
        if (!live) return;
        setOriginal(text);
        setScore(text);
      },
      () => live && setError("The score didn't load."),
    );
    return () => {
      live = false;
    };
  }, [track.id]);
  if (error) return <p className="munote">{error}</p>;
  if (original === null) return <p className="munote">Loading the score…</p>;
  const edited = score !== original || style.trim() !== track.prompt;
  const label = section
    ? `Redo ${sectionLabel(section, sections)} · ${clock(section.start)}–${clock(section.end)}`
    : "Render from this score";
  return (
    <div className="muscore">
      <Notation score={score} />
      <label className="musheet-label" htmlFor="muScoreText">
        ABC text
      </label>
      <textarea
        id="muScoreText"
        className="muscoretext"
        spellCheck={false}
        value={score}
        onChange={(e) => setScore(e.target.value)}
      />
      <label className="musheet-label" htmlFor="muScoreStyle">
        style (the instruments come from here)
      </label>
      <textarea
        id="muScoreStyle"
        className="muscorestyle"
        value={style}
        maxLength={2000}
        onChange={(e) => setStyle(e.target.value)}
      />
      {edited && (
        <button
          type="button"
          className="mulink"
          onClick={() => {
            setScore(original);
            setStyle(track.prompt);
          }}
        >
          Undo all
        </button>
      )}
      <button
        type="button"
        className="mubtn mugo"
        disabled={busy || !score.trim() || !style.trim()}
        onClick={() =>
          onRender(
            editRequest(track, {
              prompt: style.trim(),
              score,
              window: section ? [section.start, section.end] : null,
            }),
          )
        }
      >
        {label}
      </button>
      <p className="munote">
        {section
          ? "A new take cut in on bar lines; the rest stays as it is."
          : "Same seed, a new version linked to this one: close, but every note is played anew."}
      </p>
      <Reshape track={track} busy={busy} onRender={onRender} />
    </div>
  );
}

const SHARP_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#", "A", "Bb", "B"];
const FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"];
const PITCH: Record<string, number> = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
const SHIFTS = [-6, -5, -4, -3, -2, -1, 1, 2, 3, 4, 5, 6];
const LONGER_BARS = [4, 8, 16];

/** The key `semitones` from a stored key ("D minor"), for the picker's labels only: the
 * server spells the score's own key in code. Minor keys read in sharps (C# minor), major in
 * flats (Db major), the way each is usually written. */
export function movedKey(keyscale: string, semitones: number): string | null {
  const m = /^([A-G])([#b]?) (major|minor)$/.exec(keyscale);
  if (!m) return null;
  const pitch = (PITCH[m[1] ?? "C"] ?? 0) + (m[2] === "#" ? 1 : m[2] === "b" ? -1 : 0);
  const names = m[3] === "minor" ? SHARP_NAMES : FLAT_NAMES;
  return `${names[(((pitch + semitones) % 12) + 12) % 12]} ${m[3]}`;
}

function shiftLabel(keyscale: string, n: number): string {
  const way = `${n > 0 ? "Up" : "Down"} ${Math.abs(n)}`;
  const to = movedKey(keyscale, n);
  return to ? `${way} · ${to}` : way;
}

/** Key, tempo and length (Y6): changed in the score in code, shown as a plan, rendered on
 * Apply. A key or tempo renders the whole song again; longer keeps the take and adds bars. */
function Reshape({
  track,
  busy,
  onRender,
}: {
  track: GeneratedMusicOut;
  busy: boolean;
  onRender: (req: GenerateMusicRequest) => void;
}): ReactNode {
  const [shift, setShift] = useState(0);
  const [tempo, setTempo] = useState(String(track.bpm));
  const [longer, setLonger] = useState(0);
  const [plan, setPlan] = useState<MusicEditPlan | null>(null);
  const [planning, setPlanning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bpm = Number.parseInt(tempo, 10);
  const newTempo = Number.isFinite(bpm) && bpm !== track.bpm ? bpm : null;
  const changed = shift !== 0 || newTempo !== null || longer > 0;

  async function planIt(): Promise<void> {
    setPlanning(true);
    setError(null);
    setPlan(null);
    try {
      setPlan(
        await api.reshapeMusic(track.id, {
          key: shift ? `${shift > 0 ? "+" : ""}${shift}` : null,
          tempo: newTempo,
          longer: longer || null,
        }),
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "That change couldn't be planned.");
    } finally {
      setPlanning(false);
    }
  }

  return (
    <section className="mureshape" aria-label="Key, tempo and length">
      <span className="musheet-label">Key, tempo and length</span>
      <div className="mureshaperow">
        <label>
          Key
          <select
            value={shift}
            disabled={longer > 0}
            onChange={(e) => {
              setShift(Number(e.target.value));
              setPlan(null);
            }}
          >
            <option value={0}>{track.keyscale} (as is)</option>
            {SHIFTS.map((n) => (
              <option key={n} value={n}>
                {shiftLabel(track.keyscale, n)}
              </option>
            ))}
          </select>
        </label>
        <label>
          BPM
          <input
            type="number"
            inputMode="numeric"
            min={40}
            max={200}
            value={tempo}
            disabled={longer > 0}
            onChange={(e) => {
              setTempo(e.target.value);
              setPlan(null);
            }}
          />
        </label>
        <label>
          Longer
          <select
            value={longer}
            disabled={shift !== 0 || newTempo !== null}
            onChange={(e) => {
              setLonger(Number(e.target.value));
              setPlan(null);
            }}
          >
            <option value={0}>No</option>
            {LONGER_BARS.map((n) => (
              <option key={n} value={n}>
                +{n} bars
              </option>
            ))}
          </select>
        </label>
      </div>
      <button
        type="button"
        className="mubtn"
        disabled={!changed || planning}
        onClick={() => void planIt()}
      >
        {planning ? "Planning…" : "Plan"}
      </button>
      {error && (
        <p className="munote muerr" role="alert">
          {error}
        </p>
      )}
      {plan && (
        <PlanCard
          plan={plan}
          busy={busy}
          onApply={() => {
            onRender(planRequest(track, plan));
            setPlan(null);
          }}
          onDismiss={() => setPlan(null)}
        />
      )}
      <p className="munote">
        A new key or tempo plays the whole song again; longer keeps the take you have and adds bars
        after it.
      </p>
    </section>
  );
}

/** Which tabs a track's page has: Score only for a song written from one, Lyrics only for a
 * sung one, Stems for any track but a loop. Versions and More (its exports) on every track,
 * and Details (the prompt, the numbers, Delete) always last. */
export function songTabs(track: GeneratedMusicOut): SongTab[] {
  const tabs: SongTab[] = [];
  if (track.hasScore) tabs.push("score");
  if (track.lyrics) tabs.push("lyrics");
  if (track.loopBars == null) tabs.push("stems");
  tabs.push("versions", "more", "details");
  return tabs;
}

export type SongTab = "score" | "lyrics" | "stems" | "versions" | "more" | "details";

export const SONG_TAB_LABEL: Record<SongTab, string> = {
  score: "Score",
  lyrics: "Lyrics",
  versions: "Versions",
  more: "More",
  stems: "Stems",
  details: "Details",
};

/** Seek to a section's start when it is picked, so the owner hears what they chose. */
export function seekTo(player: TrackPlayer, track: GeneratedMusicOut, s: Section | null): void {
  if (s && player.now.id === track.id) player.seek(track, s.start);
}

/** Sketch the score (Create, YuE2 only): the plan of melody, chords and words in seconds,
 * read and edited before minutes go into audio; the render then sings exactly this score. */
export function SketchPanel({
  request,
  busy,
  onRender,
}: {
  request: GenerateMusicRequest;
  busy: boolean;
  onRender: (req: GenerateMusicRequest) => void;
}): ReactNode {
  const [phase, setPhase] = useState<"idle" | "running" | "done">("idle");
  const [score, setScore] = useState("");
  const [seed, setSeed] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ready = request.prompt.trim() !== "";
  const stop = useRef<AbortController | null>(null);
  useEffect(() => () => stop.current?.abort(), []);
  // A sketch sings the words it was written for: new style or lyrics make it stale.
  // biome-ignore lint/correctness/useExhaustiveDependencies: a change of either is the trigger
  useEffect(() => {
    stop.current?.abort();
    setScore("");
    setSeed(null);
    setPhase("idle");
  }, [request.prompt, request.lyrics]);

  async function sketch(): Promise<void> {
    setPhase("running");
    setError(null);
    stop.current?.abort();
    const ctl = new AbortController();
    stop.current = ctl;
    try {
      const out = await api.sketchMusic(
        {
          prompt: request.prompt,
          lyrics: request.lyrics ?? "",
          bpm: request.bpm ?? null,
          keyscale: request.keyscale ?? null,
          language: request.language ?? null,
          seed: request.seed ?? null,
          model: request.model ?? "",
        },
        ctl.signal,
      );
      if (ctl.signal.aborted) return;
      setScore(out.score);
      setSeed(out.seed);
      setPhase("done");
    } catch (err) {
      if (ctl.signal.aborted) return;
      setError(err instanceof ApiError ? err.message : "The sketch didn't come back.");
      setPhase(score ? "done" : "idle");
    }
  }

  return (
    <div className="musketch">
      <button
        type="button"
        className="mubtn"
        disabled={busy || !ready || phase === "running"}
        onClick={() => void sketch()}
      >
        {phase === "running"
          ? "Sketching…"
          : phase === "done"
            ? "Sketch again"
            : "Sketch the score"}
      </button>
      {error && (
        <p className="muerr" role="alert">
          {error}
        </p>
      )}
      {phase === "done" && score && (
        <div className="muscore">
          <Notation score={score} />
          <label className="musect" htmlFor="muSketchText">
            score
          </label>
          <textarea
            id="muSketchText"
            className="muscoretext"
            value={score}
            spellCheck={false}
            onChange={(e) => setScore(e.target.value)}
          />
          <button
            type="button"
            className="mubtn mugo"
            disabled={busy || !score.trim()}
            onClick={() => onRender({ ...request, score, seed: seed ?? request.seed ?? null })}
          >
            Render this score
          </button>
        </div>
      )}
    </div>
  );
}
