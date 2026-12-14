// The music launcher (docs/reference/DESIGN.md "The music launcher"; binding mock
// docs/mocks/music-launcher/music-a-form-and-shelf.html plus mock C's mood preset row).
// The image launcher's sibling: a card-launcher destination that renders instrumental
// tracks on-box with ACE-Step 1.5 turbo, beside the loaded language model (a render that
// won't fit is refused with the numbers, never by unloading it). Not a chat surface:
// one quiet line says jerv will take requests later. Teal music accent.
//
// The render is one synchronous call that runs tens of seconds to minutes, so the
// pending card shows elapsed time, not a progress bar it couldn't back. A failed render
// surfaces the backend's detail verbatim (the no-room refusal carries the numbers).

import { type ReactNode, type TouchEvent, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type GenerateMusicRequest,
  type GeneratedMusicOut,
  MUSIC_MODEL_ID,
  type MusicTimeSignature,
  api,
} from "../api/client";
import { EngineBanner } from "../components/EngineBanner";
import { Sheet } from "../components/Sheet";
import {
  AlertTriangleIcon,
  ChevronLeftIcon,
  DownloadIcon,
  ListIcon,
  MusicIcon,
  PauseIcon,
  PlayIcon,
  RefreshIcon,
  SlidersIcon,
} from "../components/icons";
import { useArmed } from "../review/useArmed";
import { type TrackPlayer, TrackPlayerView, fmtTime, useTrackPlayer } from "./MusicPlayer";

const ROOTS = [
  "C",
  "C#",
  "Db",
  "D",
  "D#",
  "Eb",
  "E",
  "F",
  "F#",
  "Gb",
  "G",
  "G#",
  "Ab",
  "A",
  "A#",
  "Bb",
  "B",
];
// The exact strings the API accepts: 17 spelled roots × major/minor.
export const KEYSCALES = ROOTS.flatMap((r) => [`${r} major`, `${r} minor`]);

const SIGS: Array<{ value: MusicTimeSignature; label: string }> = [
  { value: "2", label: "2/4" },
  { value: "3", label: "3/4" },
  { value: "4", label: "4/4" },
  { value: "6", label: "6/8" },
];
const SIG_LABEL: Record<string, string> = { "2": "2/4", "3": "3/4", "4": "4/4", "6": "6/8" };

const DURATIONS = [30, 60, 120, 180];
// After an edge timeout, when to look for the track the box was still finishing.
const RELIST_AFTER_MS = 90_000;
const BPM_MIN = 40;
const BPM_MAX = 200;
const BPM_DEFAULT = 90;
const BPM_STEP = 4;

// Mock C's moods. A preset fills the tags, tempo, key and meter; touching any of those
// afterwards makes the form Custom again.
interface Mood {
  id: string;
  label: string;
  tags: string[];
  bpm: number;
  keyscale: string;
  sig: MusicTimeSignature;
}
export const MOODS: Mood[] = [
  {
    id: "calm",
    label: "Calm space",
    tags: ["calm space", "ambient", "slow synth pads", "distant drones", "wide reverb"],
    bpm: 72,
    keyscale: "D minor",
    sig: "4",
  },
  {
    id: "tension",
    label: "Tension",
    tags: ["tension", "ticking pulse", "low strings", "sparse percussion"],
    bpm: 96,
    keyscale: "C minor",
    sig: "4",
  },
  {
    id: "combat",
    label: "Combat",
    tags: ["combat", "driving percussion", "distorted bass", "brass stabs"],
    bpm: 140,
    keyscale: "E minor",
    sig: "4",
  },
  {
    id: "starport",
    label: "Starport",
    tags: ["starport bustle", "warm keys", "soft electronic beat", "crowd hum"],
    bpm: 110,
    keyscale: "F major",
    sig: "4",
  },
  {
    id: "derelict",
    label: "Derelict",
    tags: ["derelict hull", "metallic creaks", "sparse piano", "cold drones"],
    bpm: 60,
    keyscale: "A minor",
    sig: "3",
  },
];

interface Form {
  mood: string;
  prompt: string;
  durationS: number;
  bpm: string;
  keyscale: string;
  sig: MusicTimeSignature;
  seed: string;
}
const BLANK: Form = {
  mood: "custom",
  prompt: "",
  durationS: 60,
  bpm: "",
  keyscale: "",
  sig: "4",
  seed: "",
};

type RenderState =
  | { phase: "idle" }
  | { phase: "running"; startedAt: number; durationS: number }
  | { phase: "done"; result: GeneratedMusicOut }
  | { phase: "error"; kind: "noroom" | "failed"; message: string; retry: GenerateMusicRequest };

type Gate = "unknown" | "ready" | "notinstalled" | "disabled";

function durLabel(s: number): string {
  if (s < 60) return `${s} s`;
  return s % 60 ? fmtTime(s) : `${s / 60} min`;
}

function parseIntOrNull(raw: string): number | null {
  const n = Number(raw.trim());
  return raw.trim() && Number.isFinite(n) ? Math.trunc(n) : null;
}

export function titleOf(prompt: string): string {
  const t = prompt
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean)
    .slice(0, 2)
    .join(" · ");
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : "Untitled track";
}

function modelLabel(model: string): string {
  return model === MUSIC_MODEL_ID ? "ACE-Step 1.5 turbo" : model;
}

function whenLabel(iso: string): string {
  const then = new Date(iso);
  const ms = Date.now() - then.getTime();
  if (ms < 60_000) return "just now";
  const today = new Date();
  if (then.toDateString() === today.toDateString()) return "today";
  const yesterday = new Date(today.getTime() - 86_400_000);
  if (then.toDateString() === yesterday.toDateString()) return "yesterday";
  return then.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function metaParts(t: GeneratedMusicOut, full: boolean): string[] {
  const parts = [
    durLabel(t.durationS),
    `${t.bpm} BPM`,
    t.keyscale,
    SIG_LABEL[t.timesignature] ?? t.timesignature,
    `seed ${t.seed}`,
  ];
  if (full) parts.push(modelLabel(t.model), `rendered in ${Math.round(t.renderSeconds)} s`);
  return parts;
}

// The owner-facing failure: the API's own detail wherever it gave one (a 503's carries
// the memory numbers), the plain fact for a 404 route, and a reachability line otherwise.
function failureOf(err: unknown): { kind: "noroom" | "failed"; message: string } {
  if (err instanceof ApiError) {
    if (err.status === 503) return { kind: "noroom", message: err.message };
    if (err.status === 404) return { kind: "failed", message: "Music isn't enabled on this box." };
    if (err.status === 409) {
      return { kind: "failed", message: err.message || "The render was stopped." };
    }
    return { kind: "failed", message: err.message };
  }
  return { kind: "failed", message: "the render didn't complete — is ComfyUI running?" };
}

function reducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

const SWIPE_DOWN_PX = 112;

export function MusicScreen({
  onClose,
  onOpenModels,
}: {
  onClose: () => void;
  /** Opens LLM Settings, where On-box models → Image models installs the music model. */
  onOpenModels: () => void;
}): ReactNode {
  const [form, setForm] = useState<Form>(BLANK);
  const [cardOpen, setCardOpen] = useState(true);
  const [render, setRender] = useState<RenderState>({ phase: "idle" });
  const [library, setLibrary] = useState<GeneratedMusicOut[] | null>(null);
  const [libraryError, setLibraryError] = useState(false);
  const [gate, setGate] = useState<Gate>("unknown");
  const [installSize, setInstallSize] = useState<number | null>(null);
  const [detail, setDetail] = useState<GeneratedMusicOut | null>(null);
  const [fresh, setFresh] = useState<string | null>(null);
  const [, setTick] = useState(0);
  const player = useTrackPlayer();
  const touchStart = useRef<number | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const libRef = useRef<HTMLDivElement>(null);
  const promptRef = useRef<HTMLTextAreaElement>(null);
  const relist = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(relist.current), []);

  // `quiet`: a background re-check that keeps what is shown when it fails.
  function loadLibrary(quiet = false): () => void {
    let stale = false;
    if (!quiet) setLibraryError(false);
    api
      .listGeneratedMusic()
      .then((list) => {
        if (stale) return;
        setLibrary(list);
        setGate((g) => (g === "disabled" ? "ready" : g));
      })
      .catch((err: unknown) => {
        if (stale || quiet) return;
        // The routes 404 on a box without music; any other failure is a load error.
        if (err instanceof ApiError && err.status === 404) setGate("disabled");
        else setLibraryError(true);
        setLibrary([]);
      });
    return () => {
      stale = true;
    };
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: load once on open
  useEffect(() => loadLibrary(), []);

  // The model's catalog row says whether the weights are on the box. No row (an older
  // backend) leaves the form usable: the render's own 400 then says what's missing.
  useEffect(() => {
    let stale = false;
    api
      .getImageSettings()
      .then((s) => {
        if (stale) return;
        const model = s.models.find((m) => m.id === MUSIC_MODEL_ID);
        if (model) setInstallSize(model.size_gb);
        setGate((g) => (g === "disabled" ? g : model && !model.enabled ? "notinstalled" : "ready"));
      })
      .catch(() => {
        if (!stale) setGate((g) => (g === "disabled" ? g : "ready"));
      });
    return () => {
      stale = true;
    };
  }, []);

  // A once-a-second repaint while a render runs, for the elapsed clock.
  useEffect(() => {
    if (render.phase !== "running") return;
    const id = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, [render.phase]);

  function edit(patch: Partial<Form>): void {
    setForm((f) => ({ ...f, ...patch, mood: "custom" }));
  }

  function pickMood(mood: Mood): void {
    setForm((f) => ({
      ...f,
      mood: mood.id,
      prompt: mood.tags.join(", "),
      bpm: String(mood.bpm),
      keyscale: mood.keyscale,
      sig: mood.sig,
    }));
  }

  function requestOf(f: Form): GenerateMusicRequest {
    const bpm = parseIntOrNull(f.bpm);
    return {
      prompt: f.prompt.trim(),
      durationS: f.durationS,
      bpm: bpm === null ? null : Math.max(BPM_MIN, Math.min(BPM_MAX, bpm)),
      keyscale: f.keyscale || null,
      timesignature: f.sig,
      seed: parseIntOrNull(f.seed),
    };
  }

  async function runRender(req: GenerateMusicRequest): Promise<void> {
    setRender({ phase: "running", startedAt: Date.now(), durationS: req.durationS });
    try {
      const result = await api.generateMusic(req);
      setLibrary((prev) => [result, ...(prev ?? []).filter((t) => t.id !== result.id)]);
      setFresh(result.id);
      setRender({ phase: "done", result });
    } catch (err) {
      const failure = failureOf(err);
      // The render core's words for missing weights (image_gen/render.py `_require`).
      if (err instanceof ApiError && err.status === 400 && /isn't downloaded/i.test(err.message)) {
        setGate("notinstalled");
      }
      setRender({ phase: "error", ...failure, retry: req });
      // A long track can outlast the tunnel's edge timeout while the box finishes and stores
      // it: look again now and once more later, quietly, so a track that lands is not missed.
      loadLibrary(true);
      if (err instanceof ApiError && (err.status === 504 || err.status === 524)) {
        relist.current = window.setTimeout(() => loadLibrary(true), RELIST_AFTER_MS);
      }
    }
  }

  function newSeed(t: GeneratedMusicOut): void {
    setDetail(null);
    void runRender({
      prompt: t.prompt,
      durationS: t.durationS,
      bpm: t.bpm,
      keyscale: t.keyscale,
      timesignature: (SIG_LABEL[t.timesignature] ? t.timesignature : "4") as MusicTimeSignature,
      seed: null,
    });
  }

  function reuse(t: GeneratedMusicOut): void {
    setForm({
      mood: "custom",
      prompt: t.prompt,
      durationS: t.durationS,
      bpm: String(t.bpm),
      keyscale: KEYSCALES.includes(t.keyscale) ? t.keyscale : "",
      sig: (SIG_LABEL[t.timesignature] ? t.timesignature : "4") as MusicTimeSignature,
      seed: String(t.seed),
    });
    setCardOpen(true);
    setDetail(null);
    bodyRef.current?.scrollTo?.({ top: 0, behavior: reducedMotion() ? "auto" : "smooth" });
  }

  async function download(t: GeneratedMusicOut): Promise<void> {
    let url: string;
    try {
      url = await player.urlFor(t.id);
    } catch {
      return;
    }
    const a = document.createElement("a");
    a.href = url;
    a.download = `${titleOf(t.prompt).split(" · ")[0]?.toLowerCase().replace(/\W+/g, "-") || "track"}-${t.seed}.mp3`;
    a.click();
  }

  async function remove(t: GeneratedMusicOut): Promise<void> {
    try {
      await api.deleteGeneratedMusic(t.id);
    } catch {
      return; // leave the row where it is if the delete didn't land
    }
    player.forget(t.id);
    setLibrary((prev) => (prev ?? []).filter((x) => x.id !== t.id));
    setRender((r) => (r.phase === "done" && r.result.id === t.id ? { phase: "idle" } : r));
    setDetail(null);
  }

  function onTouchStart(event: TouchEvent): void {
    if ((bodyRef.current?.scrollTop ?? 0) > 4) {
      touchStart.current = null;
      return;
    }
    touchStart.current = event.touches[0]?.clientY ?? null;
  }
  function onTouchMove(event: TouchEvent): void {
    const y = event.touches[0]?.clientY;
    if (touchStart.current !== null && y !== undefined && y - touchStart.current > SWIPE_DOWN_PX) {
      touchStart.current = null;
      onClose();
    }
  }

  const locked = gate === "notinstalled" || gate === "disabled";
  const running = render.phase === "running";
  const bpmShown = parseIntOrNull(form.bpm);
  const summary = [
    durLabel(form.durationS),
    bpmShown === null ? "auto BPM" : `${bpmShown} BPM`,
    form.keyscale || "auto key",
    SIG_LABEL[form.sig],
    form.seed.trim() ? `seed ${form.seed.trim()}` : "random seed",
  ].join(" · ");
  const dotClass = locked
    ? " off"
    : render.phase === "error" && render.kind === "noroom"
      ? " warn"
      : "";
  const tracks = library ?? [];

  function bumpBpm(delta: number): void {
    const v = parseIntOrNull(form.bpm) ?? BPM_DEFAULT;
    edit({ bpm: String(Math.max(BPM_MIN, Math.min(BPM_MAX, v + delta))) });
  }

  return (
    <div className="subscreen muscreen" onTouchStart={onTouchStart} onTouchMove={onTouchMove}>
      <header className="muscreen-nav">
        <button type="button" className="back-btn" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={22} />
          <span className="screen-title">Music</span>
        </button>
        <div className="muscreen-nav-right">
          <span
            className={`muscreen-dot${dotClass}`}
            role="status"
            aria-label={
              locked
                ? "Music model not ready"
                : "Music model ready, renders beside the language model"
            }
          />
          <button
            type="button"
            className="icon-btn muscreen-lib-btn"
            onClick={() =>
              libRef.current?.scrollIntoView?.({ behavior: reducedMotion() ? "auto" : "smooth" })
            }
            aria-label={`Jump to library (${tracks.length} tracks)`}
          >
            <ListIcon size={20} />
            {tracks.length > 0 && <span className="muscreen-badge">{tracks.length}</span>}
          </button>
        </div>
      </header>
      <EngineBanner />

      <div className="screen-body muscreen-body" ref={bodyRef}>
        <div className={`muresidency${locked ? " off" : ""}`}>
          <span>
            {gate === "disabled" ? (
              <>
                <b>music is off on this box</b> · nothing renders until it's enabled
              </>
            ) : gate === "notinstalled" ? (
              <>
                <b>music model not installed</b> · nothing renders until it is
              </>
            ) : (
              <>
                <b>renders on-box</b> · ACE-Step 1.5, beside the language model
              </>
            )}
          </span>
        </div>

        {gate === "notinstalled" && (
          <section className="mustate" aria-label="Music model not installed">
            <h3>Music model not installed</h3>
            <p>
              ACE-Step 1.5 turbo makes instrumental tracks on the box.
              {installSize !== null
                ? ` It's about a ${Math.round(installSize)} GB download`
                : " It's a one-time download"}{" "}
              and renders beside the language model.
            </p>
            <button type="button" className="mubtn" onClick={onOpenModels}>
              <DownloadIcon size={18} /> Install music model
            </button>
            <p className="munote">
              opens LLM Settings → On-box models → Image models · no terminal
            </p>
          </section>
        )}
        {gate === "disabled" && (
          <section className="mustate" aria-label="Music is off">
            <h3>Music isn't enabled on this box</h3>
            <p>This box doesn't serve the music routes yet, so there's nothing to render with.</p>
          </section>
        )}

        <fieldset className="muform" disabled={locked}>
          <div className="mumoods">
            {MOODS.map((m) => (
              <button
                key={m.id}
                type="button"
                className={`mumood${form.mood === m.id ? " on" : ""}`}
                aria-pressed={form.mood === m.id}
                onClick={() => pickMood(m)}
              >
                {m.label}
              </button>
            ))}
            <button
              type="button"
              className={`mumood${form.mood === "custom" ? " on" : ""}`}
              aria-pressed={form.mood === "custom"}
              onClick={() => {
                setForm((f) => ({ ...f, mood: "custom" }));
                promptRef.current?.focus();
              }}
            >
              Custom
            </button>
          </div>

          <div className="mufield">
            <label htmlFor="muPrompt">style &amp; mood</label>
            <textarea
              id="muPrompt"
              ref={promptRef}
              value={form.prompt}
              onChange={(e) => edit({ prompt: e.target.value })}
              placeholder="tags, comma-separated — a mood, instruments, a place"
            />
            <p className="munote muinstr">
              <MusicIcon size={13} /> instrumental only — no lyrics or vocals
            </p>
          </div>

          <div className={`mucard${cardOpen ? " open" : ""}`}>
            <button
              type="button"
              className="mucard-head"
              onClick={() => setCardOpen((v) => !v)}
              aria-expanded={cardOpen}
            >
              <span className="mucard-title">configuration</span>
              <span className="mucard-summary">{summary}</span>
              <span className="mucard-caret" aria-hidden="true">
                <ChevronLeftIcon size={16} />
              </span>
            </button>
            {cardOpen && (
              <div className="mucard-body">
                <div className="murow">
                  <div className="murow-head">
                    <span className="murow-label">length</span>
                    <span className="murow-hint">the model writes to this length</span>
                  </div>
                  <div className="mumseg">
                    {DURATIONS.map((d) => (
                      <button
                        key={d}
                        type="button"
                        className={form.durationS === d ? "on" : ""}
                        aria-pressed={form.durationS === d}
                        onClick={() => edit({ durationS: d })}
                      >
                        {durLabel(d)}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="murow">
                  <div className="murow-head">
                    <label className="murow-label" htmlFor="muBpm">
                      tempo
                    </label>
                    <span className="murow-hint">
                      {BPM_MIN}–{BPM_MAX} · blank = {BPM_DEFAULT}
                    </span>
                  </div>
                  <div className="mustepper">
                    <button type="button" aria-label="Slower" onClick={() => bumpBpm(-BPM_STEP)}>
                      −
                    </button>
                    <input
                      id="muBpm"
                      type="number"
                      inputMode="numeric"
                      min={BPM_MIN}
                      max={BPM_MAX}
                      placeholder="auto BPM"
                      value={form.bpm}
                      onChange={(e) => edit({ bpm: e.target.value })}
                    />
                    <button type="button" aria-label="Faster" onClick={() => bumpBpm(BPM_STEP)}>
                      +
                    </button>
                  </div>
                </div>
                <div className="murow mutwo">
                  <div>
                    <div className="murow-head">
                      <label className="murow-label" htmlFor="muKey">
                        key
                      </label>
                    </div>
                    <select
                      id="muKey"
                      value={form.keyscale}
                      onChange={(e) => edit({ keyscale: e.target.value })}
                    >
                      <option value="">auto (D minor)</option>
                      {KEYSCALES.map((k) => (
                        <option key={k} value={k}>
                          {k}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <div className="murow-head">
                      <label className="murow-label" htmlFor="muSeed">
                        seed
                      </label>
                    </div>
                    <input
                      id="muSeed"
                      type="text"
                      inputMode="numeric"
                      placeholder="random"
                      value={form.seed}
                      onChange={(e) => edit({ seed: e.target.value })}
                    />
                  </div>
                </div>
                <div className="murow">
                  <div className="murow-head">
                    <span className="murow-label">time signature</span>
                  </div>
                  <div className="mumseg">
                    {SIGS.map((s) => (
                      <button
                        key={s.value}
                        type="button"
                        className={form.sig === s.value ? "on" : ""}
                        aria-pressed={form.sig === s.value}
                        onClick={() => edit({ sig: s.value })}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>

          <button
            type="button"
            className="mubtn mugo"
            disabled={running || !form.prompt.trim()}
            onClick={() => void runRender(requestOf(form))}
          >
            {running ? (
              "Rendering…"
            ) : (
              <>
                <MusicIcon size={18} /> Render track
              </>
            )}
          </button>
        </fieldset>
        <p className="munote mujerv">you'll also be able to ask jerv for a track in chat, later</p>

        <RenderCard
          state={render}
          player={player}
          onRetry={(req) => void runRender(req)}
          onDownload={(t) => void download(t)}
          onNewSeed={newSeed}
          onReuse={reuse}
        />

        <div className="mulibhead" ref={libRef}>
          <span className="musect">library</span>
          {tracks.length > 0 && <span className="mucnt">{tracks.length} tracks</span>}
        </div>
        {libraryError ? (
          <div className="muempty">
            The library didn't load.{" "}
            <button type="button" className="mulink" onClick={() => loadLibrary()}>
              Try again
            </button>
          </div>
        ) : library === null ? null : tracks.length === 0 ? (
          <div className="muempty">
            No tracks yet — your first render lands here.
            <br />
            {!locked && (
              <button type="button" className="mulink" onClick={() => promptRef.current?.focus()}>
                Write a prompt above
              </button>
            )}
          </div>
        ) : (
          <ul className="murows">
            {tracks.map((t) => (
              <li
                key={t.id}
                className={`murowi${t.id === fresh ? " fresh" : ""}${
                  player.now.id === t.id ? " playing" : ""
                }`}
              >
                <button
                  type="button"
                  className="mupp sm"
                  onClick={() => player.toggle(t)}
                  aria-label={
                    player.now.id === t.id && player.now.playing
                      ? `Pause ${titleOf(t.prompt)}`
                      : `Play ${titleOf(t.prompt)}`
                  }
                >
                  {player.now.id === t.id && player.now.playing ? (
                    <PauseIcon size={16} />
                  ) : (
                    <PlayIcon size={16} />
                  )}
                </button>
                <button
                  type="button"
                  className="murow-open"
                  onClick={() => setDetail(t)}
                  aria-label={`Open ${titleOf(t.prompt)}`}
                >
                  <span className="murn">{titleOf(t.prompt)}</span>
                  <span className="murm">
                    <span className="mutag">{t.bpm} BPM</span>
                    <span className="mutag">{t.keyscale}</span>
                    <span className="murd">{whenLabel(t.createdAt)}</span>
                  </span>
                </button>
                <span className="murd">{fmtTime(t.durationS)}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* One element for the whole screen: only one track plays at a time. */}
      <audio ref={player.audioRef} preload="auto" hidden {...player.audioHandlers} />

      {detail && (
        <TrackSheet
          track={detail}
          player={player}
          onClose={() => setDetail(null)}
          onDownload={(t) => void download(t)}
          onNewSeed={newSeed}
          onReuse={reuse}
          onDelete={(t) => void remove(t)}
        />
      )}
    </div>
  );
}

function MetaLine({ track, full }: { track: GeneratedMusicOut; full: boolean }): ReactNode {
  return <div className="mumeta">{metaParts(track, full).join(" · ")}</div>;
}

function TrackActions({
  track,
  onDownload,
  onNewSeed,
  onReuse,
}: {
  track: GeneratedMusicOut;
  onDownload: (t: GeneratedMusicOut) => void;
  onNewSeed: (t: GeneratedMusicOut) => void;
  onReuse: (t: GeneratedMusicOut) => void;
}): ReactNode {
  return (
    <div className="muacts">
      <button type="button" className="muact" onClick={() => onDownload(track)}>
        <DownloadIcon size={15} /> Download
      </button>
      <button type="button" className="muact" onClick={() => onNewSeed(track)}>
        <RefreshIcon size={15} /> New seed
      </button>
      <button type="button" className="muact" onClick={() => onReuse(track)}>
        <SlidersIcon size={15} /> Reuse
      </button>
    </div>
  );
}

function RenderCard({
  state,
  player,
  onRetry,
  onDownload,
  onNewSeed,
  onReuse,
}: {
  state: RenderState;
  player: TrackPlayer;
  onRetry: (req: GenerateMusicRequest) => void;
  onDownload: (t: GeneratedMusicOut) => void;
  onNewSeed: (t: GeneratedMusicOut) => void;
  onReuse: (t: GeneratedMusicOut) => void;
}): ReactNode {
  if (state.phase === "idle") return null;

  if (state.phase === "running") {
    const elapsed = (Date.now() - state.startedAt) / 1000;
    return (
      <div className="muout mucardbox murend" aria-live="polite">
        <div className="murend-row">
          <span className="mupulse" aria-hidden="true">
            <i />
            <i />
            <i />
            <i />
            <i />
          </span>
          <span className="murend-ph">
            <b>rendering</b> · beside the language model
          </span>
          <span className="murend-el" aria-label="elapsed">
            {fmtTime(elapsed)}
          </span>
        </div>
        <p className="munote">
          {durLabel(state.durationS)} of audio · usually under a minute, longer tracks take a few ·
          the language model stays loaded
        </p>
      </div>
    );
  }

  if (state.phase === "error") {
    return (
      <div className={`muout mustate${state.kind === "noroom" ? " warn" : " err"}`} role="alert">
        <h3>
          <AlertTriangleIcon size={18} />
          {state.kind === "noroom" ? "Not enough room to render" : "The render didn't finish"}
        </h3>
        <p>{state.message}</p>
        <div className="muacts">
          <button type="button" className="muact" onClick={() => onRetry(state.retry)}>
            <RefreshIcon size={15} /> Try again
          </button>
        </div>
      </div>
    );
  }

  const t = state.result;
  return (
    <div className="muout mucardbox mures">
      <div className="mures-head">
        <div>
          <div className="mures-title">{titleOf(t.prompt)}</div>
          <div className="munote">just now · instrumental</div>
        </div>
        <span className="munew">new</span>
      </div>
      <TrackPlayerView track={t} player={player} bars={58} />
      <MetaLine track={t} full />
      <TrackActions track={t} onDownload={onDownload} onNewSeed={onNewSeed} onReuse={onReuse} />
    </div>
  );
}

function TrackSheet({
  track,
  player,
  onClose,
  onDownload,
  onNewSeed,
  onReuse,
  onDelete,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  onClose: () => void;
  onDownload: (t: GeneratedMusicOut) => void;
  onNewSeed: (t: GeneratedMusicOut) => void;
  onReuse: (t: GeneratedMusicOut) => void;
  onDelete: (t: GeneratedMusicOut) => void;
}): ReactNode {
  // Tap-again confirm for the destructive delete (DESIGN "Buttons").
  const [armed, tap] = useArmed();
  const deleteArmed = armed === "delete";
  return (
    <Sheet title={titleOf(track.prompt)} onClose={onClose}>
      <div className="musheet">
        <p className="munote">{whenLabel(track.createdAt)} · instrumental</p>
        <TrackPlayerView track={track} player={player} bars={60} />
        <div className="musheet-label">prompt</div>
        <div className="musheet-prompt">{track.prompt}</div>
        <MetaLine track={track} full />
        <TrackActions
          track={track}
          onDownload={onDownload}
          onNewSeed={onNewSeed}
          onReuse={onReuse}
        />
        <button
          type="button"
          className={`muact mudanger${deleteArmed ? " armed" : ""}`}
          onClick={() => {
            if (tap("delete")) onDelete(track);
          }}
          onBlur={() => deleteArmed && tap("delete")}
        >
          {deleteArmed ? "tap again — deletes this track" : "Delete"}
        </button>
      </div>
    </Sheet>
  );
}
