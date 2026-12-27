// The music launcher (docs/reference/DESIGN.md "The music launcher"; binding mock
// docs/mocks/music-launcher/music-a-form-and-shelf.html plus mock C's mood preset row).
// The image launcher's sibling: a card-launcher destination that renders tracks, instrumental
// or sung from the owner's lyrics, on-box with ACE-Step 1.5 turbo, beside the loaded language
// model (a render that won't fit is refused with the numbers, never by unloading it). Not a chat surface:
// one quiet line says jerv will take requests later. Teal music accent.
//
// The render is one synchronous call that runs tens of seconds to minutes, so the
// pending card shows elapsed time, not a progress bar it couldn't back. A failed render
// surfaces the backend's detail verbatim (the no-room refusal carries the numbers).

import { type ReactNode, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type GenerateMusicRequest,
  type GeneratedMusicOut,
  MUSIC_MODEL_ID,
  MUSIC_XL_MODEL_ID,
  MUSIC_YUE2_MODEL_ID,
  type MusicAssistMode,
  type MusicTimeSignature,
  api,
  musicFileExt,
} from "../api/client";
import { EngineBanner } from "../components/EngineBanner";
import { PickOne } from "../components/PickOne";
import { PictureSheet, usePictureEditor } from "../components/PictureEditor";
import { TopBarVitals } from "../components/TopBarVitals";
import { WriteHelp } from "../components/WriteHelp";
import {
  AlertTriangleIcon,
  ChevronLeftIcon,
  DownloadIcon,
  ImageIcon,
  MusicIcon,
  PencilIcon,
  RefreshIcon,
  RepeatIcon,
  ShareIcon,
  SlidersIcon,
  StarIcon,
  ZapIcon,
} from "../components/icons";
import { useLastValue } from "../lastValue";
import type { SyncStatus } from "../notes/useNotes";
import { useArmed } from "../review/useArmed";
import { LyricCheckPanel } from "./LyricSheet";
import { MusicLibrary, TITLE_MAX, TrackShareSheet, tidyLyrics, trackName } from "./MusicLibrary";
import { type TrackPlayer, TrackPlayerView, fmtTime, useTrackPlayer } from "./MusicPlayer";
import {
  AskBar,
  SONG_TAB_LABEL,
  ScoreTab,
  type Section,
  SectionBands,
  SketchPanel,
  type SongTab,
  sectionLabel,
  seekTo,
  songTabs,
  useSongCheck,
} from "./SongTools";
import { ExportTab, VersionsTab } from "./SongVersions";
import { type Levels, StemsTab, gainsFor } from "./StemsTab";
import { replaceCover, useCoverUrl } from "./musicCover";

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
// The languages the form offers for lyrics, by ACE-Step's code. The model reads more (the
// backend's MUSIC_LANGUAGES); these are the ones the owner is likely to sing in.
const LANGUAGES: ReadonlyArray<{ code: string; label: string }> = [
  { code: "en", label: "English" },
  { code: "es", label: "Spanish" },
  { code: "fr", label: "French" },
  { code: "de", label: "German" },
  { code: "it", label: "Italian" },
  { code: "pt", label: "Portuguese" },
  { code: "ja", label: "Japanese" },
  { code: "ko", label: "Korean" },
  { code: "zh", label: "Chinese" },
  { code: "ru", label: "Russian" },
];
// Matches the backend cap (api/music_render.py LYRICS_MAX).
const LYRICS_MAX = 4000;
const LYRICS_HINT = "[verse]\nfirst lines here\n\n[chorus]\nthe part that repeats";

const SIG_LABEL: Record<string, string> = { "2": "2/4", "3": "3/4", "4": "4/4", "6": "6/8" };

// The model row (owner's pick A of docs/mocks/yue2-music-model/: a third choice in the row).
type ModelChoice = "standard" | "xl" | "yue2";
const MODELS: ReadonlyArray<{ choice: ModelChoice; label: string }> = [
  { choice: "standard", label: "Standard" },
  { choice: "xl", label: "XL" },
  { choice: "yue2", label: "YuE2" },
];
const MODEL_ID: Record<ModelChoice, string | null> = {
  standard: null,
  xl: MUSIC_XL_MODEL_ID,
  yue2: MUSIC_YUE2_MODEL_ID,
};
function choiceOf(model: string): ModelChoice {
  if (model === MUSIC_XL_MODEL_ID) return "xl";
  if (model === MUSIC_YUE2_MODEL_ID) return "yue2";
  return "standard";
}
// YuE2 sings these two only (backend YUE2_LANGUAGES), and chooses its own length: its row is
// a maximum, with auto (no cap) first, up to its 6 min.
const YUE2_LANGUAGES: ReadonlyArray<{ code: string; label: string }> = [
  { code: "en", label: "English" },
  { code: "zh", label: "Chinese" },
];
const YUE2_DURATIONS = [60, 120, 180, 360];

const VOCALS = [
  { on: false, label: "Instrumental" },
  { on: true, label: "Lyrics" },
];

const DURATIONS = [30, 60, 120, 180, 300];
// The custom length, in minutes: up to the render's 8 min (owner, 2026-12-14: "5 to 8 minutes
// ones ... a couple presets and then a one we can manually set"). ACE-Step goes to 10.
const CUSTOM_MIN = 0.5;
const CUSTOM_MAX = 8;
const CUSTOM_FIRST_S = 360;
// The length row's "auto": sized from the lyrics at render time (`lyricsLengthS`).
const AUTO_LEN = 0;
const AUTO_FALLBACK_S = 60;
// Quarter-note beats in a bar of each metre; 6/8 is two dotted quarters, three quarters long.
const BAR_BEATS: Record<string, number> = { "2": 2, "3": 3, "4": 4, "6": 3 };
// After an edge timeout, when to look for the track the box was still finishing.
const RELIST_AFTER_MS = 90_000;
const BPM_MIN = 40;
const BPM_MAX = 200;
const BPM_DEFAULT = 90;
const BPM_STEP = 4;

// Mock C's moods. A preset fills the tags, tempo, key and meter; touching any of those
// afterwards makes the form Custom again. The tags follow ACE-Step 1.5's own tutorial
// (docs/en/Tutorial.md): cover several dimensions at once, since a one-dimension caption
// leaves the model guessing, in the order genre, mood, instruments, timbre, era or reference,
// production and rhythm; and keep tempo, key and metre OUT of the caption, because the
// encoder takes those as their own inputs. The first two tags title the track.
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
    tags: [
      "ambient space music",
      "serene",
      "weightless and contemplative",
      "lush analog synth pads",
      "slow glassy arpeggios",
      "soft sub drones",
      "warm airy texture",
      "80s cosmic synth",
      "cinematic sci-fi game soundtrack",
      "wide reverb, spacious stereo mix",
      "beatless, slowly evolving",
    ],
    bpm: 72,
    keyscale: "D minor",
    sig: "4",
  },
  {
    id: "tension",
    label: "Tension",
    tags: [
      "dark suspense underscore",
      "uneasy",
      "creeping dread",
      "low staccato strings",
      "ticking clock pulse",
      "muted taiko hits",
      "detuned synth drones",
      "cold metallic texture",
      "modern thriller film score",
      "sci-fi game soundtrack",
      "tight dry mix",
      "steady pulse, slowly building",
    ],
    bpm: 96,
    keyscale: "C minor",
    sig: "4",
  },
  {
    id: "combat",
    label: "Combat",
    tags: [
      "epic action combat music",
      "aggressive",
      "urgent and heroic",
      "pounding orchestral percussion",
      "driving distorted synth bass",
      "brass stabs",
      "fast string ostinatos",
      "gritty powerful texture",
      "hybrid orchestral electronic",
      "sci-fi video game battle theme",
      "big punchy mix",
      "relentless driving rhythm",
    ],
    bpm: 140,
    keyscale: "E minor",
    sig: "4",
  },
  {
    id: "starport",
    label: "Starport",
    tags: [
      "chill downtempo electronica",
      "relaxed",
      "bustling and friendly",
      "warm Rhodes electric piano",
      "soft electronic beat",
      "round bassline",
      "light synth plucks",
      "smooth warm texture",
      "retro-futuristic lounge",
      "sci-fi city game soundtrack",
      "clean polished mix",
      "laid-back groove",
    ],
    bpm: 110,
    keyscale: "F major",
    sig: "4",
  },
  {
    id: "derelict",
    label: "Derelict",
    tags: [
      "dark ambient",
      "desolate",
      "haunting and lonely",
      "sparse detuned piano",
      "bowed metal",
      "deep rumbling drones",
      "distant metallic creaks",
      "cold hollow texture",
      "sci-fi horror game soundtrack",
      "cavernous reverb",
      "slow, sparse, beatless",
    ],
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
  vocals: boolean;
  lyrics: string;
  language: string;
  model: ModelChoice;
}
const BLANK: Form = {
  mood: "custom",
  prompt: "",
  durationS: 60,
  bpm: "",
  keyscale: "",
  sig: "4",
  seed: "",
  vocals: false,
  lyrics: "",
  language: "en",
  model: "standard",
};

type RenderState =
  | { phase: "idle" }
  | {
      phase: "running";
      startedAt: number;
      // null: YuE2 chooses the length.
      durationS: number | null;
      // YuE2 reports a share done, not sampler steps, and runs at about real time.
      yue2: boolean;
      step?: number;
      total?: number;
      // The language model was unloaded for this render.
      freed?: boolean;
    }
  | { phase: "done"; result: GeneratedMusicOut }
  | { phase: "error"; kind: "noroom" | "failed"; message: string; retry: GenerateMusicRequest };

type Gate = "unknown" | "ready" | "notinstalled" | "disabled";

/** A length that fits the lyrics, since the model needs one up front: about two bars a sung
 *  line, a bar for each section tag's turn, and four bars of intro and outro, rounded up to
 *  10 s within 30 s to 8 min (owner, 2026-12-14: "is there a way to have time auto?"). */
export function lyricsLengthS(lyrics: string, bpm: number, sig: string): number {
  const lines = lyrics.split("\n").map((l) => l.trim());
  const tags = lines.filter((l) => /^\[[^\]]*\]$/.test(l)).length;
  const sung = lines.filter((l) => l && !/^\[[^\]]*\]$/.test(l)).length;
  const bar = ((BAR_BEATS[sig] ?? 4) * 60) / bpm;
  const seconds = bar * (2 * sung + tags + 4);
  return Math.min(CUSTOM_MAX * 60, Math.max(30, Math.ceil(seconds / 10) * 10));
}

function clampMinutes(m: number): number {
  return Math.max(CUSTOM_MIN, Math.min(CUSTOM_MAX, m));
}

function clampBpm(bpm: number | null): number | null {
  return bpm === null ? null : Math.max(BPM_MIN, Math.min(BPM_MAX, bpm));
}

function durLabel(raw: number): string {
  // A loop's length is fractional seconds; the label reads whole ones.
  const s = Math.round(raw);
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
  if (model === MUSIC_MODEL_ID) return "ACE-Step 1.5 turbo";
  if (model === MUSIC_XL_MODEL_ID) return "ACE-Step 1.5 XL turbo";
  if (model === MUSIC_YUE2_MODEL_ID) return "YuE2 3B";
  return model;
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

export function vocalsLabel(t: GeneratedMusicOut): string {
  if (!t.lyrics) return "instrumental";
  const lang = LANGUAGES.find((l) => l.code === t.language)?.label ?? t.language;
  return `vocals · ${lang}`;
}

function metaParts(t: GeneratedMusicOut, full: boolean): string[] {
  const parts = [
    durLabel(t.durationS),
    `${t.bpm} BPM`,
    t.keyscale,
    SIG_LABEL[t.timesignature] ?? t.timesignature,
    `seed ${t.seed}`,
  ];
  // YuE2 ran out of length before its plan did (`gufo.finish`); the audio still plays.
  if (t.finish === "truncated") parts.push("ended early");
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

export function MusicScreen({
  onClose,
  onOpenModels,
  onOpenVitals,
  syncStatus = "synced",
  openSong = null,
  onOpenSongConsumed,
}: {
  onClose: () => void;
  /** A song to open on its page as the screen comes up: a chat song card's track, which
   * need not be in the library. */
  openSong?: string | null;
  onOpenSongConsumed?: () => void;
  /** Opens LLM Settings, whose Models catalog downloads the music model. */
  onOpenModels: () => void;
  /** Opens Box vitals from the GPU chart top right, as every other screen's top bar does. */
  onOpenVitals?: () => void;
  syncStatus?: SyncStatus;
}): ReactNode {
  const [form, setForm] = useState<Form>(BLANK);
  // The form as it is now, for a render's catch: its closure holds the form from when Render
  // was pressed, and the owner may have changed it while the render ran.
  const formRef = useRef(form);
  formRef.current = form;
  const [cardOpen, setCardOpen] = useState(true);
  const [render, setRender] = useState<RenderState>({ phase: "idle" });
  // Opens on the list the last visit read, so the shelf is full at once.
  const [library, setLibrary] = useLastValue<GeneratedMusicOut[]>("music.library");
  // The kept shelf can be acted on before the fresh read lands, so every local change counts
  // here, and a list asked for before the latest change is dropped for a new read rather than
  // put back over it (a deleted track coming back, a rename reverting).
  const libraryEdits = useRef(0);
  const editLibrary = (next: (prev: GeneratedMusicOut[] | null) => GeneratedMusicOut[]) => {
    libraryEdits.current += 1;
    setLibrary(next);
  };
  const [libraryError, setLibraryError] = useState(false);
  const [gate, setGate] = useState<Gate>("unknown");
  const [installSize, setInstallSize] = useState<number | null>(null);
  // Whether XL's weights are on the box; null until the settings answer (or an older backend).
  const [xlReady, setXlReady] = useState<boolean | null>(null);
  // YuE2's weights on the box, or null when it isn't offered here (no catalog row, an older
  // api, or still probe-only before it is measured on the box).
  const [yue2Ready, setYue2Ready] = useState<boolean | null>(null);
  // Whether YuE2 may re-render one stretch of a song: off until its beat is checked on the box.
  const [redoPart, setRedoPart] = useState(false);
  // The models the owner switched off in Settings: not offered here, and refused by the api.
  const [offModels, setOffModels] = useState<ReadonlySet<ModelChoice>>(new Set());
  const [tab, setTab] = useState<Tab>("generate");
  // Songs is the list until a song is opened, then that song's page; the tab itself is the
  // way back (docs/mocks/music-reimagined A: Create | Songs).
  const [songOpen, setSongOpen] = useState(false);
  const [framing, setFraming] = useState(false);
  const [customText, setCustomText] = useState("");
  const [customLen, setCustomLen] = useState(false);
  const [frameNote, setFrameNote] = useState<string | null>(null);
  // The track the Playback tab shows; null falls back to what's playing, then the last render.
  const [detail, setDetailState] = useState<GeneratedMusicOut | null>(null);
  const [fresh, setFresh] = useState<string | null>(null);
  const [, setTick] = useState(0);
  const player = useTrackPlayer();
  const bodyRef = useRef<HTMLDivElement>(null);
  const promptRef = useRef<HTMLTextAreaElement>(null);
  const relist = useRef<number | undefined>(undefined);
  // Stops a background render's polling when the screen closes; the render itself goes on and
  // lands in the library.
  const leaving = useRef(new AbortController());
  useEffect(
    () => () => {
      window.clearTimeout(relist.current);
      leaving.current.abort();
    },
    [],
  );

  // Every read takes a number and only the newest may land, so a slow older answer can't paint
  // over a newer one; closing the screen moves the number on, which retires every read out.
  const libraryReads = useRef(0);
  // A quiet read that retires a loud one takes over its loudness, so the failure or the "no
  // music on this box" answer the owner is waiting for still shows.
  const loudPending = useRef(false);

  // `quiet`: a background re-check that keeps what is shown when it fails.
  function loadLibrary(quietAsked = false): () => void {
    const quiet = quietAsked && !loudPending.current;
    loudPending.current = !quiet;
    const n = ++libraryReads.current;
    if (!quiet) setLibraryError(false);
    const edits = libraryEdits.current;
    api
      .listGeneratedMusic()
      .then((list) => {
        if (n !== libraryReads.current) return;
        if (edits !== libraryEdits.current) {
          loadLibrary(quiet);
          return;
        }
        loudPending.current = false;
        setLibrary(list);
        setGate((g) => (g === "disabled" ? "ready" : g));
      })
      .catch((err: unknown) => {
        if (n !== libraryReads.current) return;
        loudPending.current = false;
        if (quiet) return;
        // The routes 404 on a box without music; any other failure is a load error.
        if (err instanceof ApiError && err.status === 404) {
          setGate("disabled");
          setLibrary([]);
        } else {
          setLibraryError(true);
          // A failed read keeps the last visit's list rather than blanking the shelf.
          setLibrary((prev) => prev ?? []);
        }
      });
    return () => {
      libraryReads.current += 1;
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
        const xl = s.models.find((m) => m.id === MUSIC_XL_MODEL_ID);
        setXlReady(xl ? xl.enabled : null);
        const yue2 = s.models.find((m) => m.id === MUSIC_YUE2_MODEL_ID);
        setYue2Ready(yue2 && !yue2.probe_only ? yue2.enabled : null);
        setRedoPart(Boolean(yue2?.redo_part));
        const off = new Set(
          s.models.filter((m) => m.off && m.kind === "music").map((m) => choiceOf(m.id)),
        );
        setOffModels(off);
        // A form left on a model just switched off moves to one that is on.
        if (off.has(formRef.current.model)) {
          const next = MODELS.find((m) => !off.has(m.choice) && m.choice !== "yue2");
          if (next) pickModel(next.choice);
        }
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

  // Opening a track opens its song page under Songs; null only clears the pick.
  function setDetail(t: GeneratedMusicOut | null): void {
    setDetailState(t);
    if (t) {
      setTab("library");
      setSongOpen(true);
    }
  }

  // Consumed at once, so the shell's copy clears; the fetch is the screen's own, and lands
  // unless the screen has closed since (a chat card's track need not be in the library).
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  useEffect(() => {
    if (!openSong) return;
    onOpenSongConsumed?.();
    api.getGeneratedMusic(openSong).then(
      (t) => {
        if (!mounted.current) return;
        setDetailState(t);
        setTab("library");
        setSongOpen(true);
      },
      () => {
        if (mounted.current) setTab("library");
      },
    );
  }, [openSong, onOpenSongConsumed]);

  // The writing help's draft for one field, from the form as it stands.
  function assist(field: "style" | "lyrics", mode: MusicAssistMode, change: string) {
    return api.assistMusic({
      field,
      mode,
      change,
      style: form.prompt,
      lyrics: form.vocals ? form.lyrics : "",
      language: form.language,
      duration_s: form.durationS === AUTO_LEN ? null : form.durationS,
      bpm: clampBpm(parseIntOrNull(form.bpm)),
      timesignature: form.sig,
    });
  }

  // A tempo and key that suit the style and lyrics, read by the agent's model (owner,
  // 2026-12-14). They fill the two controls; the owner can still change either.
  async function suggestFrame(): Promise<void> {
    setFraming(true);
    setFrameNote(null);
    try {
      const f = await api.suggestMusicFrame(form.prompt, form.vocals ? form.lyrics : "");
      edit({ bpm: String(f.bpm), keyscale: KEYSCALES.includes(f.keyscale) ? f.keyscale : "" });
      setFrameNote(`${f.bpm} BPM · ${f.keyscale}`);
    } catch (err) {
      setFrameNote(err instanceof ApiError ? err.message : "The model didn't answer; try again.");
    } finally {
      setFraming(false);
    }
  }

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
      durationS: lengthOf(f),
      bpm: bpm === null ? null : Math.max(BPM_MIN, Math.min(BPM_MAX, bpm)),
      keyscale: f.keyscale || null,
      // YuE2 ignores it: its score sets the metre.
      timesignature: f.sig,
      seed: parseIntOrNull(f.seed),
      lyrics: f.vocals ? f.lyrics.trim() : "",
      language: f.vocals ? f.language : null,
      model: MODEL_ID[f.model],
    };
  }

  async function runRender(req: GenerateMusicRequest): Promise<void> {
    setRender({
      phase: "running",
      startedAt: Date.now(),
      durationS: req.durationS,
      yue2: req.model === MUSIC_YUE2_MODEL_ID,
      freed: req.freeLlm === true,
    });
    try {
      const result = await api.renderMusic(req, {
        signal: leaving.current.signal,
        onStep: (step, total) =>
          setRender((r) => (r.phase === "running" ? { ...r, step, total } : r)),
      });
      if (leaving.current.signal.aborted) return;
      editLibrary((prev) => [result, ...(prev ?? []).filter((t) => t.id !== result.id)]);
      setFresh(result.id);
      setRender({ phase: "done", result });
      // Named after the render, in a request of its own (owner, 2026-12-14: "our
      // auto-generated titles need to be better"). Best effort: a track the model can't name
      // keeps its style-derived name, and Playback's Suggest a name asks again.
      api.nameGeneratedMusic(result.id, { onlyIfUnnamed: true }).then(named, () => {});
    } catch (err) {
      if (leaving.current.signal.aborted) return;
      const failure = failureOf(err);
      let retry = req;
      // The render core's words for missing weights (image_gen/render.py `_require`). Only the
      // standard model locks the screen; a missing XL drops the form, and the retry, back to
      // Standard.
      if (err instanceof ApiError && err.status === 400 && /isn't downloaded/i.test(err.message)) {
        if (req.model === MUSIC_XL_MODEL_ID || req.model === MUSIC_YUE2_MODEL_ID) {
          if (req.model === MUSIC_XL_MODEL_ID) setXlReady(false);
          else setYue2Ready(false);
          // Only a form still on the model that failed falls back; one the owner moved on keeps
          // their pick.
          if (MODEL_ID[formRef.current.model] === req.model) pickModel("standard");
          // A render from a score (an edit, or a sketch rendered from Create) is YuE2's alone:
          // ACE-Step takes no score, so its retry stays a YuE2 one, for after the download.
          const edit = Boolean(req.score);
          // ACE-Step needs a length: a song YuE2 would have sized is sized from its lyrics.
          retry = edit
            ? req
            : {
                ...req,
                model: null,
                durationS:
                  req.durationS ??
                  lengthOf({
                    ...form,
                    model: "standard",
                    durationS: AUTO_LEN,
                    vocals: Boolean(req.lyrics),
                    lyrics: req.lyrics ?? "",
                    bpm: req.bpm == null ? "" : String(req.bpm),
                    sig: req.timesignature ?? "4",
                  }) ??
                  AUTO_FALLBACK_S,
              };
        } else setGate("notinstalled");
      }
      setRender({ phase: "error", ...failure, retry });
      // A long track can outlast the tunnel's edge timeout while the box finishes and stores
      // it: look again now and once more later, quietly, so a track that lands is not missed.
      loadLibrary(true);
      if (err instanceof ApiError && (err.status === 504 || err.status === 524)) {
        relist.current = window.setTimeout(() => loadLibrary(true), RELIST_AFTER_MS);
      }
    }
  }

  // Cut a seamless loop from a track (the same path as jerv's make_loop) and open it. Resolves
  // to the words to show beside the picker: the failure, or a note on a join that scored rough.
  async function makeLoop(t: GeneratedMusicOut, bars: number | null): Promise<string | null> {
    try {
      const out = await api.makeMusicLoop(t.id, bars);
      editLibrary((prev) => [out.track, ...(prev ?? [])]);
      setFresh(out.track.id);
      setDetail(out.track);
      return out.seamOk ? null : "The join may be audible; another length may loop cleaner.";
    } catch (err) {
      return err instanceof ApiError ? err.message : "The loop couldn't be made.";
    }
  }

  function newSeed(t: GeneratedMusicOut): void {
    setTab("generate");
    const yue2 = t.model === MUSIC_YUE2_MODEL_ID;
    void runRender({
      prompt: t.prompt,
      // A new take of a YuE2 song chooses its own length again.
      durationS: yue2 ? null : t.durationS,
      bpm: t.bpm,
      keyscale: t.keyscale,
      timesignature: (SIG_LABEL[t.timesignature] ? t.timesignature : "4") as MusicTimeSignature,
      seed: null,
      lyrics: t.lyrics,
      language: t.lyrics ? t.language : null,
      model: t.model === MUSIC_XL_MODEL_ID || yue2 ? t.model : null,
      // Linked to the song it is a new take of, so it lists on that song's Versions tab.
      sourceId: t.id,
    });
  }

  function reuse(t: GeneratedMusicOut): void {
    const model = reusedModel(t.model);
    const wasYue2 = t.model === MUSIC_YUE2_MODEL_ID;
    // A YuE2 song's length was its own choice: the reuse lets it choose again rather than
    // capping it at what it chose. On ACE-Step (YuE2 gone from the box) a sung song sizes from
    // its lyrics and an instrumental takes the fallback.
    const durationS = !wasYue2
      ? t.durationS
      : model === "yue2" || t.lyrics
        ? AUTO_LEN
        : AUTO_FALLBACK_S;
    setForm({
      mood: "custom",
      prompt: t.prompt,
      bpm: String(t.bpm),
      keyscale: KEYSCALES.includes(t.keyscale) ? t.keyscale : "",
      sig: (SIG_LABEL[t.timesignature] ? t.timesignature : "4") as MusicTimeSignature,
      seed: String(t.seed),
      vocals: Boolean(t.lyrics),
      lyrics: t.lyrics,
      language: t.language || "en",
      model,
      durationS,
    });
    setCustomText(String(Math.round((t.durationS / 60) * 100) / 100));
    setCustomLen(!wasYue2 && !DURATIONS.includes(t.durationS));
    setCardOpen(true);
    setDetail(null);
    setTab("generate");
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
    a.download = `${(t.title || titleOf(t.prompt).split(" · ")[0] || "").toLowerCase().replace(/\W+/g, "-") || "track"}-${t.seed}.${musicFileExt(t.mediaType)}`;
    a.click();
  }

  // The track as the server now has it (a star, a name, tags): swapped in wherever it shows.
  function filed(t: GeneratedMusicOut): void {
    editLibrary((prev) => (prev ?? []).map((x) => (x.id === t.id ? t : x)));
    setDetailState((d) => (d?.id === t.id ? t : d));
    setRender((r) => (r.phase === "done" && r.result.id === t.id ? { ...r, result: t } : r));
  }

  // Only the name from the after-render ask: a star or tag the owner set while the model was
  // thinking may have landed since, and this row predates it.
  function named(t: GeneratedMusicOut): void {
    const rename = (x: GeneratedMusicOut) => (x.id === t.id ? { ...x, title: t.title } : x);
    editLibrary((prev) => (prev ?? []).map(rename));
    setDetailState((d) => (d ? rename(d) : d));
    setRender((r) => (r.phase === "done" ? { ...r, result: rename(r.result) } : r));
  }

  async function star(t: GeneratedMusicOut): Promise<void> {
    try {
      filed(await api.fileGeneratedMusic(t.id, { starred: !t.starred }));
    } catch {
      // the star stays as it was; the button shows the true state
    }
  }

  async function remove(t: GeneratedMusicOut): Promise<void> {
    try {
      await api.deleteGeneratedMusic(t.id);
    } catch (err) {
      // Already gone (deleted elsewhere, or a kept copy's track): the row goes all the same.
      // Any other failure leaves the row where it is, since the delete didn't land.
      if (!(err instanceof ApiError && err.status === 404)) return;
    }
    player.forget(t.id);
    if (t.cover) replaceCover(t.id);
    editLibrary((prev) => (prev ?? []).filter((x) => x.id !== t.id));
    setRender((r) => (r.phase === "done" && r.result.id === t.id ? { phase: "idle" } : r));
    setDetailState(null);
    setSongOpen(false);
  }

  function modelHint(choice: ModelChoice): string {
    if (choice === "yue2") return "YuE2 sings best and writes a score; about real time";
    if (xlReady === false) return "XL isn't downloaded yet: Ops → Update fetches it";
    return "XL is richer, about twice the memory";
  }

  // YuE2 takes a maximum (auto, its default: no cap) and sings English or Chinese; going back to ACE-Step
  // keeps a length it can render.
  function pickModel(choice: ModelChoice): void {
    const now = formRef.current;
    // Tapping the chosen model again keeps its length and language as they are.
    if (choice === now.model) return;
    if (choice === "yue2") setCustomLen(false);
    else if (now.model === "yue2" && ![AUTO_LEN, ...DURATIONS].includes(now.durationS)) {
      // A YuE2 cap ACE-Step has no preset for stays as a custom length.
      setCustomLen(true);
      setCustomText(String(Math.round((now.durationS / 60) * 100) / 100));
    }
    setForm((f) => {
      if (choice === "yue2") {
        // Auto is YuE2's default: a song sized by the model, not by the form.
        return {
          ...f,
          model: choice,
          durationS: AUTO_LEN,
          language: YUE2_LANGUAGES.some((l) => l.code === f.language) ? f.language : "en",
        };
      }
      const auto = f.durationS === AUTO_LEN && !f.vocals;
      return { ...f, model: choice, durationS: auto ? AUTO_FALLBACK_S : f.durationS };
    });
  }

  // Lyrics move the default model to YuE2, which sings best (owner, 2026-12-20: "anytime we
  // have vocals try and do yue2"), when it can take the song as jerv's routing does: a language
  // it sings, in 4/4. Only from the untouched default: a pick of XL stays XL, and going back to
  // Instrumental leaves an owner's YuE2 alone, with its note that it still sings.
  function followVocals(vocals: boolean): void {
    const now = formRef.current;
    const fits = YUE2_LANGUAGES.some((l) => l.code === now.language) && now.sig === "4";
    if (vocals && fits && now.model === "standard" && yue2Ready && !offModels.has("yue2")) {
      pickModel("yue2");
    }
  }

  // A reused track's model, when this box still offers it.
  function reusedModel(model: string): ModelChoice {
    const choice = choiceOf(model);
    const fallback = offModels.has("standard") && !offModels.has("xl") ? "xl" : "standard";
    if (choice === "xl" && (xlReady === false || offModels.has("xl"))) return fallback;
    if (choice === "yue2" && (!yue2Ready || offModels.has("yue2"))) return fallback;
    return choice;
  }

  // The seconds a render of this form asks for: "auto" sized from the lyrics, or 60 s when
  // there are none to size from. YuE2's auto is no cap at all: it chooses.
  function lengthOf(f: Form): number | null {
    if (f.model === "yue2") return f.durationS === AUTO_LEN ? null : f.durationS;
    if (f.durationS !== AUTO_LEN) return f.durationS;
    if (!f.vocals || !f.lyrics.trim()) return AUTO_FALLBACK_S;
    const bpm = parseIntOrNull(f.bpm) ?? BPM_DEFAULT;
    return lyricsLengthS(f.lyrics, Math.max(BPM_MIN, Math.min(BPM_MAX, bpm)), f.sig);
  }

  const locked = gate === "notinstalled" || gate === "disabled";
  const running = render.phase === "running";
  const bpmShown = parseIntOrNull(form.bpm);
  const yue2 = form.model === "yue2";
  const languages = yue2 ? YUE2_LANGUAGES : LANGUAGES;
  const durations = yue2 ? YUE2_DURATIONS : DURATIONS;
  const summary = [
    { standard: "standard", xl: "XL", yue2: "YuE2" }[form.model],
    yue2
      ? form.durationS === AUTO_LEN
        ? "auto length"
        : `up to ${durLabel(form.durationS)}`
      : form.durationS === AUTO_LEN
        ? `auto, ${durLabel(lengthOf(form) ?? AUTO_FALLBACK_S)}`
        : durLabel(form.durationS),
    bpmShown === null ? "auto BPM" : `${bpmShown} BPM${yue2 ? " hint" : ""}`,
    form.keyscale ? `${form.keyscale}${yue2 ? " hint" : ""}` : "auto key",
    ...(yue2 ? [] : [SIG_LABEL[form.sig]]),
    form.seed.trim() ? `seed ${form.seed.trim()}` : "random seed",
  ].join(" · ");
  const tracks = library ?? [];
  // Held as its own mode, not read off the length: a minute typed on the way to 1.5 is a
  // preset's length, and the box must not vanish under the owner's thumb.
  const custom = customLen && !yue2 && form.durationS !== AUTO_LEN;
  const shown =
    detail ??
    tracks.find((t) => t.id === player.now.id) ??
    (render.phase === "done" ? render.result : null);

  function bumpBpm(delta: number): void {
    const v = parseIntOrNull(form.bpm) ?? BPM_DEFAULT;
    edit({ bpm: String(Math.max(BPM_MIN, Math.min(BPM_MAX, v + delta))) });
  }

  return (
    <div className="subscreen muscreen">
      <header className="muscreen-nav">
        <button type="button" className="back-btn" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={22} />
          <span className="screen-title">Music</span>
        </button>
        {/* The house top bar's GPU chart, linking to Box vitals (owner, 2026-12-14). It
            replaced a library shortcut the Library tab made redundant and a readiness dot
            that said nothing the Generate tab's banner doesn't. */}
        <div className="muscreen-nav-right">
          <TopBarVitals syncStatus={syncStatus} onOpen={onOpenVitals} />
        </div>
      </header>
      <EngineBanner />
      {/* Tabs, not buttons: each shows its own panel (owner, 2026-12-14). The house segmented
          control, as Radio's. */}
      <div className="seg-row mutabs" role="tablist" aria-label="Music">
        {TABS.map((id) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={`seg${tab === id ? " seg-on" : ""}`}
            onClick={() => {
              if (id === "library" && tab === "library") setSongOpen(false);
              setTab(id);
            }}
          >
            {TAB_LABEL[id]}
            {/* Something is playing: three moving bars on Songs, from any tab (owner,
                2026-12-14). */}
            {id === "library" && player.now.playing && (
              <span className="mueq" role="img" aria-label="playing">
                <i />
                <i />
                <i />
              </span>
            )}
            {id === "library" && tracks.length > 0 && (
              <>
                {/* The space keeps the tab's name "Songs 2"; a flex gap draws none. */}{" "}
                <span className="seg-n">{tracks.length}</span>
              </>
            )}
          </button>
        ))}
      </div>

      <div className="screen-body muscreen-body" ref={bodyRef}>
        {tab === "generate" && (
          <>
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
                <p className="munote">opens LLM Settings → Models → Catalog · no terminal</p>
              </section>
            )}
            {gate === "disabled" && (
              <section className="mustate" aria-label="Music is off">
                <h3>Music isn't enabled on this box</h3>
                <p>
                  This box doesn't serve the music routes yet, so there's nothing to render with.
                </p>
              </section>
            )}

            <fieldset className="muform" disabled={locked}>
              {/* repick: a picked mood re-fills the form, and Custom still focuses the prompt. */}
              <PickOne
                label="Mood"
                className="mupick mumoods"
                repick
                options={[
                  ...MOODS.map((m) => ({ key: m.id, label: m.label })),
                  { key: "custom", label: "Custom" },
                ]}
                value={form.mood}
                onPick={(id) => {
                  const mood = MOODS.find((m) => m.id === id);
                  if (mood) {
                    pickMood(mood);
                    return;
                  }
                  setForm((f) => ({ ...f, mood: "custom" }));
                  promptRef.current?.focus();
                }}
              />

              <div className="mufield">
                <label htmlFor="muPrompt">style &amp; mood</label>
                <textarea
                  id="muPrompt"
                  ref={promptRef}
                  value={form.prompt}
                  onChange={(e) => edit({ prompt: e.target.value })}
                  placeholder="tags, comma-separated — a mood, instruments, a place"
                />
                <WriteHelp
                  label="style"
                  changeHint="What to change: darker, add a cello, a male voice instead"
                  value={form.prompt}
                  onSet={(text) => edit({ prompt: text })}
                  ask={(mode, change) => assist("style", mode, change)}
                />
              </div>

              <div className="mufield">
                <span className="mufield-label">vocals</span>
                {/* repick: a second tap on Instrumental still drops a lyrics-sized "auto". */}
                <PickOne
                  label="Vocals"
                  className="mupick"
                  repick
                  options={VOCALS.map((v) => ({ key: v.label, label: v.label }))}
                  value={VOCALS.find((v) => v.on === form.vocals)?.label ?? null}
                  onPick={(key) => {
                    const on = VOCALS.find((v) => v.label === key)?.on ?? false;
                    setForm((f) => ({
                      ...f,
                      vocals: on,
                      // "auto" sizes from lyrics, so an instrumental falls back to a fixed length.
                      durationS:
                        f.model !== "yue2" && !on && f.durationS === AUTO_LEN
                          ? AUTO_FALLBACK_S
                          : f.durationS,
                    }));
                    if (form.vocals !== on) followVocals(on);
                  }}
                />
                {form.vocals ? (
                  <>
                    <label className="mufield-sub" htmlFor="muLyrics">
                      lyrics
                    </label>
                    <textarea
                      id="muLyrics"
                      className="mulyrics"
                      value={form.lyrics}
                      onChange={(e) => setForm((f) => ({ ...f, lyrics: e.target.value }))}
                      placeholder={LYRICS_HINT}
                      maxLength={LYRICS_MAX}
                    />
                    <WriteHelp
                      label="lyrics"
                      changeHint="What to change: a sadder second verse, a shorter chorus, about a cat"
                      value={form.lyrics}
                      onSet={(text) =>
                        setForm((f) => ({ ...f, lyrics: text.slice(0, LYRICS_MAX) }))
                      }
                      ask={(mode, change) => assist("lyrics", mode, change)}
                    />
                    <label className="mufield-sub" htmlFor="muLang">
                      sung in
                    </label>
                    <select
                      id="muLang"
                      value={form.language}
                      onChange={(e) => setForm((f) => ({ ...f, language: e.target.value }))}
                    >
                      {languages.map((l) => (
                        <option key={l.code} value={l.code}>
                          {l.label}
                        </option>
                      ))}
                      {/* A reused track can carry any code the model reads, not just the short list. */}
                      {!languages.some((l) => l.code === form.language) && (
                        <option value={form.language}>{form.language}</option>
                      )}
                    </select>
                    <p className="munote muinstr">
                      <MusicIcon size={13} /> tag sections with [verse], [chorus], [bridge]; name a
                      voice in the style, like &ldquo;female vocals&rdquo;
                    </p>
                  </>
                ) : (
                  <p className="munote muinstr">
                    <MusicIcon size={13} /> no vocals, just the music
                  </p>
                )}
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
                        <span className="murow-label">model</span>
                        <span className="murow-hint">{modelHint(form.model)}</span>
                      </div>
                      <PickOne
                        label="Model"
                        className="mupick"
                        options={MODELS.filter(
                          (m) =>
                            !offModels.has(m.choice) && (m.choice !== "yue2" || yue2Ready !== null),
                        ).map((m) => ({
                          key: m.choice,
                          label: m.label,
                          disabled:
                            (m.choice === "xl" && xlReady === false) ||
                            (m.choice === "yue2" && yue2Ready === false),
                        }))}
                        value={form.model}
                        onPick={pickModel}
                      />
                      {/* Its own line, so XL's hint above still says what XL is. */}
                      {yue2Ready === false && !offModels.has("yue2") && (
                        <p className="munote">YuE2 isn't downloaded: Download it in Settings</p>
                      )}
                      {yue2 && !form.vocals && (
                        <p className="munote">
                          YuE2 sings even with no lyrics: use standard or XL for an instrumental
                        </p>
                      )}
                    </div>
                    <div className="murow">
                      <div className="murow-head">
                        <span className="murow-label">length</span>
                        <span className="murow-hint">
                          {yue2
                            ? "YuE2 chooses the length; this is the most it may run"
                            : form.durationS === AUTO_LEN
                              ? `auto: ${durLabel(lengthOf(form) ?? AUTO_FALLBACK_S)} for these lyrics`
                              : "the model writes to this length"}
                        </span>
                      </div>
                      <PickOne
                        label="Length"
                        className="mupick"
                        options={[
                          ...(yue2
                            ? [{ key: "auto", label: "auto", title: "YuE2 chooses the length" }]
                            : []),
                          ...durations.map((d) => ({ key: String(d), label: durLabel(d) })),
                          ...(form.vocals && !yue2
                            ? [
                                {
                                  key: "auto",
                                  label: "auto",
                                  title: "fits the length to the lyrics",
                                },
                              ]
                            : []),
                          ...(yue2 ? [] : [{ key: "custom", label: "custom" }]),
                        ]}
                        value={
                          form.durationS === AUTO_LEN
                            ? "auto"
                            : custom
                              ? "custom"
                              : String(form.durationS)
                        }
                        onPick={(key) => {
                          if (key === "custom") {
                            // The owner's last custom length, else six minutes.
                            const last = Number.parseFloat(customText);
                            const minutes = Number.isFinite(last)
                              ? clampMinutes(last)
                              : CUSTOM_FIRST_S / 60;
                            setCustomLen(true);
                            setCustomText(String(minutes));
                            edit({ durationS: Math.round(minutes * 60) });
                            return;
                          }
                          setCustomLen(false);
                          edit({ durationS: key === "auto" ? AUTO_LEN : Number(key) });
                        }}
                      />
                      {custom && (
                        <div className="mucustom">
                          <input
                            id="muCustomLen"
                            type="number"
                            inputMode="decimal"
                            min={CUSTOM_MIN}
                            max={CUSTOM_MAX}
                            step={0.5}
                            value={customText}
                            aria-label="custom length in minutes"
                            onChange={(e) => {
                              setCustomText(e.target.value);
                              const m = Number.parseFloat(e.target.value);
                              if (Number.isFinite(m)) {
                                edit({ durationS: Math.round(clampMinutes(m) * 60) });
                              }
                            }}
                            // Leaving the box shows the length that will be sent.
                            onBlur={() =>
                              setCustomText(String(Math.round((form.durationS / 60) * 100) / 100))
                            }
                          />
                          <span className="munote">
                            minutes, {CUSTOM_MIN}–{CUSTOM_MAX}; past 4 min a track can repeat or
                            wander, and the box refuses one that won't fit beside the language model
                          </span>
                        </div>
                      )}
                    </div>
                    <div className="muframe">
                      <button
                        type="button"
                        className="muact"
                        disabled={
                          framing || (!form.prompt.trim() && !(form.vocals && form.lyrics.trim()))
                        }
                        onClick={() => void suggestFrame()}
                      >
                        <ZapIcon size={15} /> {framing ? "Picking…" : "Suggest tempo & key"}
                      </button>
                      {frameNote && (
                        <span className="munote" aria-live="polite">
                          {frameNote}
                        </span>
                      )}
                    </div>
                    <div className="murow">
                      <div className="murow-head">
                        <label className="murow-label" htmlFor="muBpm">
                          tempo
                        </label>
                        <span className="murow-hint">
                          {yue2
                            ? "a hint, written into the prompt"
                            : `${BPM_MIN}–${BPM_MAX} · blank = ${BPM_DEFAULT}`}
                        </span>
                      </div>
                      <div className="mustepper">
                        <button
                          type="button"
                          aria-label="Slower"
                          onClick={() => bumpBpm(-BPM_STEP)}
                        >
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
                            {yue2 ? "key (a hint)" : "key"}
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
                    {yue2 ? (
                      <p className="munote">
                        No time signature for YuE2: its score sets it. It renders at about real
                        time, so a 3 min song takes about 3 min.
                      </p>
                    ) : null}
                    <div className="murow" hidden={yue2}>
                      <div className="murow-head">
                        <span className="murow-label">time signature</span>
                      </div>
                      <PickOne
                        label="Time signature"
                        className="mupick"
                        options={SIGS.map((s) => ({ key: s.value, label: s.label }))}
                        value={form.sig}
                        onPick={(sig) => edit({ sig })}
                      />
                    </div>
                  </div>
                )}
              </div>

              <button
                type="button"
                className="mubtn mugo"
                disabled={running || !form.prompt.trim() || (form.vocals && !form.lyrics.trim())}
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
            {yue2 && (
              <SketchPanel
                request={requestOf(form)}
                busy={running}
                onRender={(req) => void runRender(req)}
              />
            )}
            <p className="munote mujerv">
              you can also ask jerv for a track or a seamless loop in chat
            </p>

            <RenderCard
              state={render}
              player={player}
              onRetry={(req) => void runRender(req)}
              onDownload={(t) => void download(t)}
              onNewSeed={newSeed}
              onReuse={reuse}
              onLoop={makeLoop}
            />
          </>
        )}

        {tab === "library" && songOpen && shown && (
          <>
            <button type="button" className="mulink muback" onClick={() => setSongOpen(false)}>
              ‹ Songs
            </button>
            <PlaybackPane
              // A cover sheet opened on one track must not carry its preview to the next.
              key={shown.id}
              track={shown}
              player={player}
              onDownload={(t) => void download(t)}
              onNewSeed={newSeed}
              onReuse={reuse}
              onLoop={makeLoop}
              onDelete={(t) => void remove(t)}
              onStar={(t) => void star(t)}
              onFiled={filed}
              canDraw={gate !== "disabled"}
              busy={running}
              redoPart={redoPart}
              onOpen={setDetail}
              onMade={(t) => {
                editLibrary((prev) => [t, ...(prev ?? [])]);
                setFresh(t.id);
                setDetail(t);
              }}
              onRender={(req) => {
                setTab("generate");
                void runRender(req);
              }}
            />
          </>
        )}

        {tab === "library" && !(songOpen && shown) && (
          <>
            <div className="mulibhead">
              <span className="musect">songs</span>
              {tracks.length > 0 && <span className="mucnt">{tracks.length} tracks</span>}
            </div>
            {libraryError && tracks.length > 0 ? (
              <div className="muempty">
                The library didn't refresh; this is the last list.{" "}
                <button type="button" className="mulink" onClick={() => loadLibrary()}>
                  Try again
                </button>
              </div>
            ) : null}
            {libraryError && tracks.length === 0 ? (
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
                  <button type="button" className="mulink" onClick={() => setTab("generate")}>
                    Write a prompt
                  </button>
                )}
              </div>
            ) : (
              <MusicLibrary
                tracks={tracks}
                player={player}
                fresh={fresh}
                whenLabel={whenLabel}
                onOpen={setDetail}
                onFiled={filed}
                onDelete={(t) => void remove(t)}
              />
            )}
          </>
        )}
      </div>

      {/* One element for the whole screen: only one track plays at a time. */}
      <audio ref={player.audioRef} preload="auto" hidden {...player.audioHandlers} />
    </div>
  );
}

function MetaLine({ track, full }: { track: GeneratedMusicOut; full: boolean }): ReactNode {
  return <div className="mumeta">{metaParts(track, full).join(" · ")}</div>;
}

type LoopHandler = (t: GeneratedMusicOut, bars: number | null) => Promise<string | null>;

// Short cells for a chord bed, and Longest (null: as much of the track as fits, in whole
// 4-bar phrases) for game music that runs minutes (owner, 2026-12-14: "don't cut it all short").
const LOOP_BARS: (number | null)[] = [4, 8, 16, 32, null];

function TrackActions({
  track,
  onDownload,
  onNewSeed,
  onReuse,
  onLoop,
  onShare,
  extra,
  grid = false,
}: {
  track: GeneratedMusicOut;
  onDownload: (t: GeneratedMusicOut) => void;
  onNewSeed: (t: GeneratedMusicOut) => void;
  onReuse: (t: GeneratedMusicOut) => void;
  onLoop: LoopHandler;
  /** Playback's Share; the render card leaves it out. */
  onShare?: () => void;
  /** Playback's own actions (Cover) at the end of the same set. */
  extra?: ReactNode;
  /** Playback lays the set out as an even grid of short labels, so none wraps (owner,
   * 2026-12-14: "cleanup the UI at the bottom"). */
  grid?: boolean;
}): ReactNode {
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState<number | null | undefined>(undefined);
  const [note, setNote] = useState<string | null>(null);

  async function loop(bars: number | null): Promise<void> {
    setBusy(bars);
    setNote(null);
    const said = await onLoop(track, bars);
    setBusy(undefined);
    setNote(said);
    if (said === null) setPicking(false);
  }

  return (
    <>
      <div className={grid ? "muacts mugrid" : "muacts"}>
        <button type="button" className="muact" onClick={() => onDownload(track)}>
          <DownloadIcon size={15} /> Download
        </button>
        {onShare && (
          <button type="button" className="muact" onClick={onShare}>
            <ShareIcon size={15} /> Share
          </button>
        )}
        {/* A seamless loop is cut audio, not a render: re-rendering it from its length would
            make a plain track of loop length, and looping it again changes nothing, so it
            offers only Download. */}
        {track.loopBars == null && (
          <>
            <button type="button" className="muact" onClick={() => onNewSeed(track)}>
              <RefreshIcon size={15} /> New seed
            </button>
            <button type="button" className="muact" onClick={() => onReuse(track)}>
              <SlidersIcon size={15} /> Reuse
            </button>
            {/* Not a YuE2 song yet: its bar grid comes from the score's tempo, unchecked
                against the beat it played (YUE2_MUSIC_PLAN Y4). */}
            {track.model !== MUSIC_YUE2_MODEL_ID && (
              <button
                type="button"
                className={`muact${picking ? " on" : ""}`}
                aria-expanded={picking}
                onClick={() => setPicking((v) => !v)}
              >
                <RepeatIcon size={15} /> Loop
              </button>
            )}
          </>
        )}
        {extra}
      </div>
      {picking && track.loopBars == null && track.model !== MUSIC_YUE2_MODEL_ID && (
        <div className="muloop">
          <span className="munote">seamless loop of</span>
          <div className="mucuts">
            {LOOP_BARS.map((b) => (
              <button
                key={b ?? "longest"}
                type="button"
                disabled={busy !== undefined}
                onClick={() => void loop(b)}
              >
                {busy === b ? "cutting…" : b === null ? "Longest" : `${b} bars`}
              </button>
            ))}
          </div>
        </div>
      )}
      {note && (
        <p className="munote" aria-live="polite">
          {note}
        </p>
      )}
    </>
  );
}

function RenderCard({
  state,
  player,
  onRetry,
  onDownload,
  onNewSeed,
  onReuse,
  onLoop,
}: {
  state: RenderState;
  player: TrackPlayer;
  onRetry: (req: GenerateMusicRequest) => void;
  onDownload: (t: GeneratedMusicOut) => void;
  onNewSeed: (t: GeneratedMusicOut) => void;
  onReuse: (t: GeneratedMusicOut) => void;
  onLoop: LoopHandler;
}): ReactNode {
  const [asking, setAsking] = useState(false);
  const unloadRef = useRef<HTMLButtonElement>(null);
  // A new render, or a new result, closes a confirm left open on the one before.
  // biome-ignore lint/correctness/useExhaustiveDependencies: closing on any new state is the point
  useEffect(() => setAsking(false), [state]);
  const offerRef = useRef<HTMLButtonElement>(null);
  const wasAsking = useRef(false);
  useEffect(() => {
    // Into the confirm on open; back to the offer on Cancel, not lost to the page.
    if (asking) unloadRef.current?.focus();
    else if (wasAsking.current) offerRef.current?.focus();
    wasAsking.current = asking;
  }, [asking]);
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
            <b>rendering</b> ·{" "}
            {state.freed ? "language model unloaded" : "beside the language model"}
          </span>
          {state.total ? (
            <span className="murend-step">
              {state.yue2
                ? `${Math.round(((state.step ?? 0) / state.total) * 100)}% done`
                : `step ${state.step} of ${state.total}`}
            </span>
          ) : null}
          <span className="murend-el" aria-label="elapsed">
            {fmtTime(elapsed)}
          </span>
        </div>
        <p className="munote">
          {state.yue2
            ? state.durationS === null
              ? "a song of YuE2's own length · about real time ·"
              : `a song of up to ${durLabel(state.durationS)} · about real time ·`
            : `${durLabel(state.durationS ?? AUTO_FALLBACK_S)} of audio · usually under a minute, longer tracks take a few ·`}
          {state.freed
            ? " the language model reloads on its own when this ends"
            : " the language model stays loaded"}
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
        {asking && state.kind === "noroom" && !state.retry.freeLlm ? (
          <fieldset className="mulend">
            <legend>Unload the language model?</legend>
            <p>
              The language model unloads for this render
              {state.retry.durationS === null
                ? ", a song of up to 6 min."
                : `, about ${durLabel(state.retry.durationS)} of audio.`}{" "}
              Until it ends, jerv and chat can't answer and background jobs wait. It reloads on its
              own when the render finishes, fails or is stopped.
            </p>
            <div className="muacts">
              <button
                ref={unloadRef}
                type="button"
                className="muact"
                onClick={() => {
                  setAsking(false);
                  onRetry({ ...state.retry, freeLlm: true });
                }}
              >
                Unload and render
              </button>
              <button type="button" className="muact" onClick={() => setAsking(false)}>
                Cancel
              </button>
            </div>
          </fieldset>
        ) : (
          <div className="muacts">
            <button
              type="button"
              className="muact"
              // A yes covers one render: trying again asks again.
              onClick={() => onRetry({ ...state.retry, freeLlm: false })}
            >
              <RefreshIcon size={15} /> Try again
            </button>
            {state.kind === "noroom" && !state.retry.freeLlm ? (
              <button
                ref={offerRef}
                type="button"
                className="muact"
                onClick={() => setAsking(true)}
              >
                Unload the language model and render
              </button>
            ) : null}
          </div>
        )}
      </div>
    );
  }

  const t = state.result;
  return (
    <div className="muout mucardbox mures">
      <div className="mures-head">
        <div>
          <div className="mures-title">{trackName(t)}</div>
          <div className="munote">just now · {vocalsLabel(t)}</div>
        </div>
        <span className="munew">new</span>
      </div>
      <TrackPlayerView track={t} player={player} bars={58} />
      <MetaLine track={t} full />
      <TrackActions
        key={t.id}
        track={t}
        onDownload={onDownload}
        onNewSeed={onNewSeed}
        onReuse={onReuse}
        onLoop={onLoop}
      />
      <LyricCheckPanel key={t.id} track={t} player={player} onNewSeed={() => onNewSeed(t)} />
    </div>
  );
}

function PlaybackPane({
  track,
  player,
  onDownload,
  onNewSeed,
  onReuse,
  onLoop,
  onDelete,
  onStar,
  onFiled,
  canDraw,
  busy,
  onRender,
  redoPart,
  onOpen,
  onMade,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  onDownload: (t: GeneratedMusicOut) => void;
  onNewSeed: (t: GeneratedMusicOut) => void;
  onReuse: (t: GeneratedMusicOut) => void;
  onLoop: LoopHandler;
  onDelete: (t: GeneratedMusicOut) => void;
  onStar: (t: GeneratedMusicOut) => void;
  /** The track as the server now has it, after a new cover. */
  onFiled: (t: GeneratedMusicOut) => void;
  /** False on a box without on-box generation, where the cover route isn't mounted. */
  canDraw: boolean;
  /** A render is running: an edit waits for it. */
  busy: boolean;
  /** Render an edit of this song through the screen's one render path. */
  onRender: (req: GenerateMusicRequest) => void;
  /** The box can re-render one section; until then a picked section only seeks. */
  redoPart: boolean;
  /** Open another track's page: a version picked on the Versions tab. */
  onOpen: (t: GeneratedMusicOut) => void;
  /** A new version made on this page without a render (a stems mix): listed and opened. */
  onMade: (t: GeneratedMusicOut) => void;
}): ReactNode {
  const [sharing, setSharing] = useState(false);
  // The ask bar's stems edit, handed to the Stems tab to split and save.
  const [stemAsk, setStemAsk] = useState<Levels | null>(null);
  const { lyric, sections } = useSongCheck(track);
  const [section, setSection] = useState<Section | null>(null);
  const tabs = songTabs(track);
  const [songTab, setSongTab] = useState<SongTab>(
    // Opens on the song's own content (its score or words), else Details. Stems, Versions and
    // More open on a tap, never by themselves: splitting is a choice, not a landing.
    tabs.find((t) => t === "score" || t === "lyrics") ?? "details",
  );
  const cover = useCoverUrl(track);
  // The cover works like an RPG portrait (owner, 2026-12-14): a tap opens it large, with
  // Repaint, Edit by typed words and Choose a picture, each a preview until Keep. Every paint
  // and edit goes through the same one-at-a-time memory guard as a render.
  const editor = usePictureEditor({
    paint: () => api.paintMusicCover(track.id),
    edit: (change, source) => api.editMusicCover(track.id, change, source),
    keep: async (blob) => {
      const filed = await api.keepMusicCover(track.id, blob);
      replaceCover(track.id);
      onFiled(filed);
    },
  });
  // Tap-again confirm for the destructive delete (DESIGN "Buttons").
  const [armed, tap] = useArmed();
  const deleteArmed = armed === "delete";
  return (
    <section className="muout mucardbox musheet" aria-label={trackName(track)}>
      {cover && (
        <button
          type="button"
          className="mucoverbtn"
          aria-label={`Open the cover of ${trackName(track)}`}
          onClick={editor.show}
        >
          <img className="mucoverart" src={cover} alt={`Cover art for ${trackName(track)}`} />
        </button>
      )}
      <TrackTitle track={track} onFiled={onFiled} onStar={onStar} />
      {track.tags.length > 0 && (
        <div className="murm">
          {track.tags.map((tag) => (
            <span key={tag} className="mutag muowntag">
              {tag}
            </span>
          ))}
        </div>
      )}
      <p className="munote">
        {whenLabel(track.createdAt)} · {vocalsLabel(track)}
      </p>
      <TrackPlayerView track={track} player={player} bars={60}>
        <SectionBands
          track={track}
          sections={sections}
          selected={section}
          onSelect={(s) => {
            setSection(s);
            seekTo(player, track, s);
          }}
        />
      </TrackPlayerView>
      {section && (
        <div className="musectionctx">
          <b>
            {sectionLabel(section, sections)} · {fmtTime(section.start)}–{fmtTime(section.end)}
          </b>
          {track.hasScore && redoPart && (
            <button type="button" className="muact" onClick={() => setSongTab("score")}>
              Redo this part
            </button>
          )}
          <button type="button" className="muact" onClick={() => setSection(null)}>
            Whole song
          </button>
        </div>
      )}
      {track.hasScore && (
        <AskBar
          track={track}
          busy={busy}
          onRender={onRender}
          onStems={(plan) => {
            setStemAsk(gainsFor(plan.remove, plan.keep));
            setSongTab("stems");
          }}
        />
      )}
      <TrackActions
        track={track}
        onDownload={onDownload}
        onNewSeed={onNewSeed}
        onReuse={onReuse}
        onLoop={onLoop}
        onShare={() => setSharing(true)}
        grid
        extra={
          <button type="button" className="muact" onClick={editor.show}>
            <ImageIcon size={15} /> {track.cover ? "Cover" : "Add cover"}
          </button>
        }
      />
      {tabs.length > 1 && (
        <div className="seg-row musongtabs" role="tablist" aria-label="Song tools">
          {tabs.map((id) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={songTab === id}
              className={`seg${songTab === id ? " seg-on" : ""}`}
              onClick={() => setSongTab(id)}
            >
              {SONG_TAB_LABEL[id]}
            </button>
          ))}
        </div>
      )}
      {songTab === "score" && track.hasScore && (
        <ScoreTab
          key={track.id}
          track={track}
          section={redoPart ? section : null}
          sections={sections}
          busy={busy}
          onRender={onRender}
        />
      )}
      {songTab === "versions" && (
        <VersionsTab
          key={track.id}
          track={track}
          player={player}
          onOpen={onOpen}
          onFiled={onFiled}
        />
      )}
      {songTab === "more" && (
        <ExportTab key={track.id} track={track} player={player} onDownload={onDownload} />
      )}
      {songTab === "stems" && (
        <StemsTab
          key={track.id}
          track={track}
          player={player}
          onFiled={onFiled}
          onMade={onMade}
          ask={stemAsk}
          onAsked={() => setStemAsk(null)}
        />
      )}
      {songTab === "lyrics" && (
        <LyricCheckPanel
          key={track.id}
          track={track}
          player={player}
          lyric={lyric}
          onNewSeed={() => onNewSeed(track)}
        />
      )}
      {sharing && <TrackShareSheet track={track} onClose={() => setSharing(false)} />}
      {editor.open && (
        <PictureSheet
          editor={editor}
          current={cover}
          canRender={canDraw}
          words={{
            title: `Cover · ${trackName(track)}`,
            alt: `Cover art for ${trackName(track)}`,
            keep: "Keep this cover",
            paint: cover ? "Repaint" : "Paint a cover",
            changeHint: "What to change: make it night, add a red kite, softer colors.",
            footnote: canDraw
              ? "Painted from the song's style and words, with no lettering. Edits change the picture shown above."
              : "This box has no image model, so choose a picture for the cover.",
            fileLabel: "Cover file",
          }}
          empty={
            <span className="pic-img mucoverempty" aria-hidden="true">
              <MusicIcon size={64} />
            </span>
          }
        />
      )}
      {songTab === "details" && (
        <>
          <div className="musheet-label">prompt</div>
          <div className="musheet-prompt">{track.prompt}</div>
          {track.lyrics && (
            <>
              <div className="musheet-label">lyrics</div>
              <div className="musheet-prompt mulyrics-read">{tidyLyrics(track.lyrics)}</div>
            </>
          )}
          <MetaLine track={track} full />
          <button
            type="button"
            className={`mudelete${deleteArmed ? " armed" : ""}`}
            onClick={() => {
              if (tap("delete")) onDelete(track);
            }}
            onBlur={() => deleteArmed && tap("delete")}
          >
            {deleteArmed ? "Tap again to delete this track" : "Delete track"}
          </button>
        </>
      )}
    </section>
  );
}

/** Playback's title: the name, tap to rename in place (Enter or Save keeps it), and Suggest,
 * which asks the language model for a name from the lyrics and puts it in the field
 * (owner, 2026-12-14). */
function TrackTitle({
  track,
  onFiled,
  onStar,
}: {
  track: GeneratedMusicOut;
  onFiled: (t: GeneratedMusicOut) => void;
  onStar: (t: GeneratedMusicOut) => void;
}): ReactNode {
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState<"" | "save" | "name">("");
  const [note, setNote] = useState<string | null>(null);
  async function save(): Promise<void> {
    if (draft === null) return;
    const title = draft.trim();
    if (title === track.title) {
      setDraft(null);
      return;
    }
    setBusy("save");
    setNote(null);
    try {
      onFiled(await api.fileGeneratedMusic(track.id, { title }));
      setDraft(null);
    } catch (err) {
      setNote(err instanceof ApiError && err.message ? err.message : "The name didn't save.");
    } finally {
      setBusy("");
    }
  }
  async function suggest(): Promise<void> {
    setBusy("name");
    setNote(null);
    try {
      // Only a suggestion: it fills the field and is filed when the owner saves, so Cancel
      // keeps the old name.
      const suggested = await api.nameGeneratedMusic(track.id, { keep: false });
      setDraft(suggested.title);
    } catch (err) {
      setNote(err instanceof ApiError && err.message ? err.message : "No name came back.");
    } finally {
      setBusy("");
    }
  }
  return (
    <>
      <div className="mures-titlerow">
        {draft === null ? (
          <button
            type="button"
            className="mures-title mutitlebtn"
            aria-label={`Rename ${trackName(track)}`}
            onClick={() => setDraft(track.title)}
          >
            {trackName(track)} <PencilIcon size={14} />
          </button>
        ) : (
          <form
            className="mutitleform"
            onSubmit={(e) => {
              e.preventDefault();
              void save();
            }}
          >
            <input
              // biome-ignore lint/a11y/noAutofocus: the owner just tapped the title to rename it
              autoFocus
              aria-label="Track name"
              maxLength={TITLE_MAX}
              value={draft}
              placeholder={trackName({ title: "", prompt: track.prompt })}
              disabled={busy !== ""}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setDraft(null);
              }}
            />
            <button type="submit" className="muact" disabled={busy !== ""}>
              {busy === "save" ? "Saving…" : "Save"}
            </button>
          </form>
        )}
        <button
          type="button"
          className={`icon-btn mustarbtn${track.starred ? " on" : ""}`}
          aria-pressed={track.starred}
          aria-label={track.starred ? "Unstar" : "Star"}
          onClick={() => onStar(track)}
        >
          <StarIcon size={20} filled={track.starred} />
        </button>
      </div>
      {draft !== null && (
        <div className="mutitletools">
          <button
            type="button"
            className="mulink"
            disabled={busy !== ""}
            onClick={() => void suggest()}
          >
            {busy === "name" ? "Thinking of a name…" : "Suggest a name"}
          </button>
          <button type="button" className="mulink" onClick={() => setDraft(null)}>
            Cancel
          </button>
        </div>
      )}
      {note && (
        <p className="munote" role="alert">
          {note}
        </p>
      )}
    </>
  );
}

type Tab = "generate" | "library";
const TABS: Tab[] = ["generate", "library"];
const TAB_LABEL: Record<Tab, string> = {
  generate: "Create",
  library: "Songs",
};
