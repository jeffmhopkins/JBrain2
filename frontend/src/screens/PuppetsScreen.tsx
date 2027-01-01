// Puppets — the talking presenters a video can put on screen (docs/plans/PUPPETS_PLAN.md P3
// and P4, docs/reference/DESIGN.md "Puppets"). The puppet on top, with a line to make it say,
// so how a puppet talks is checked here before a video spends minutes rendering it. Under it
// two tabs: New makes a puppet from words or a photo, in a look, then Keep or Try again; Edit
// changes the one on the stage (its face in words, one mouth, where the mouth sits), and its
// name and voice. A change lands as a new version, so a worse one loses nothing.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  type Puppet,
  type PuppetJob,
  type PuppetLook,
  type PuppetProgress,
  type PuppetSaid,
  type VoiceClone,
  api,
} from "../api/client";
import { Dialog } from "../components/Dialog";
import { AddVoiceSheet } from "../components/VoiceClones";
import {
  CheckIcon,
  ChevronRightIcon,
  DiceIcon,
  ImageIcon,
  LockIcon,
  MicIcon,
  PencilIcon,
  PlaySolidIcon,
  RefreshIcon,
  StopIcon,
  TrashIcon,
  XIcon,
  ZapIcon,
} from "../components/icons";
import { MouthTile, MoveBox } from "../puppets/PuppetParts";
import { PuppetStage, Thumb } from "../puppets/PuppetStage";
import { VoiceMaker } from "../puppets/VoiceMaker";
import {
  type Box,
  isBodyRig,
  isPainted,
  lookOf,
  mouthBox,
  mouthLabel,
  mouthsOf,
  readPhoto,
} from "../puppets/rig";
import { rememberVoiceNames, voiceLabel } from "../voices";
import "./puppets.css";

const POLL_MS = 1500;
// Polls in a row that may fail before the screen stops watching a drawing.
const POLL_MISSES = 8;
const SAY_MAX = 300;
const CHANGE_MAX = 500;
// The box's puppets.NAME_MAX.
const NAME_MAX = 40;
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

// The mouths each painted look paints (backend puppet_picture CLAY / FELT shapes).
const CLAY_MOUTHS = ["mm", "ee", "eh", "ah", "oh", "oo", "fv"];
const FELT_MOUTHS = ["ee", "eh"];

const LOOKS: [PuppetLook, string, string][] = [
  ["drawing", "Drawing", "drawn shapes"],
  ["picture", "Clay", "stop-motion"],
  ["felt", "Felt", "hand puppet"],
  ["cartoon", "Cartoon", "painted 2D"],
  ["comic", "Comic", "inked hero"],
];

/** The voices a puppet can take: Kokoro's, Qwen3's and the owner's own, as the box lists them
 *  (its mouth follows Rhubarb, which reads any voice). The puppet's own voice stays listed
 *  whatever it is. */
function voicesFor(all: string[], own: string): string[] {
  return all.includes(own) ? all : [own, ...all];
}

/** One ask of the box, kept so Try again asks it again exactly. */
interface Ask {
  words: string;
  from: string | null;
  how: PuppetLook;
  photo?: string;
  mouth?: string;
  area?: Box;
  framing?: "waist";
}

// What each draft was asked with, so Try again redoes a mouth repaint or a moved mouth after
// the screen reopens. A photo is too big to keep here: only that there was one.
const ASKS_KEY = "jb.puppet-asks";
type KeptAsk = Omit<Ask, "photo"> & { photo?: boolean };

function asks(): [string, KeptAsk][] {
  try {
    const got: unknown = JSON.parse(localStorage.getItem(ASKS_KEY) ?? "[]");
    return Array.isArray(got) ? (got as [string, KeptAsk][]) : [];
  } catch {
    return [];
  }
}

function rememberAsk(draft: string, ask: Ask) {
  const kept: KeptAsk = { ...ask, photo: ask.photo !== undefined };
  const list = [[draft, kept], ...asks().filter(([d]) => d !== draft)].slice(0, BASES_KEPT);
  try {
    localStorage.setItem(ASKS_KEY, JSON.stringify(list));
  } catch {
    // A phone that refuses storage only loses Try again's ask on reopening.
  }
}

/** The ask that made `draft`, as Try again can send it again, or null when the phone no
 *  longer holds what it needs (a photo of the session before). */
function askOf(draft: string, photos: Map<string, string>): Ask | null {
  const kept = asks().find(([d]) => d === draft)?.[1];
  if (!kept) return null;
  const { photo, ...rest } = kept;
  if (!photo) return rest;
  const data = photos.get(draft);
  return data ? { ...rest, photo: data } : null;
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
  // What the shown drawing was asked with, so Try again redoes that ask (a change on its
  // puppet, one mouth, a moved mouth) rather than drawing the words as a puppet of their own.
  const [freshAsk, setFreshAsk] = useState<Ask | null>(null);
  const [tab, setTab] = useState<"new" | "edit">("new");
  const [change, setChange] = useState("");
  // How a new puppet is made: drawn as SVG by the language model, or painted by the image
  // model in clay, felt (a TV hand puppet), cartoon or comic (owner, 2026-12-30/31).
  const [mode, setMode] = useState<PuppetLook>("drawing");
  // Painted from the waist up, with arms that gesture (PUPPET_GESTURES_PLAN.md).
  const [waistUp, setWaistUp] = useState(false);
  const [photo, setPhoto] = useState<{ name: string; data: string } | null>(null);
  const [voices, setVoices] = useState<string[]>([]);
  // The Edit tab's pick: a mouth to show and repaint, or moving the mouth's box.
  const [mouth, setMouth] = useState<string | null>(null);
  const [moving, setMoving] = useState(false);
  const [moveTo, setMoveTo] = useState<Box | null>(null);
  const [mouthChange, setMouthChange] = useState("");
  const [prompt, setPrompt] = useState("");
  const [drawing, setDrawing] = useState(false);
  const [line, setLine] = useState("");
  const [saying, setSaying] = useState(false);
  const [said, setSaid] = useState<PuppetSaid | null>(null);
  const [audio, setAudio] = useState<HTMLAudioElement | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [naming, setNaming] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [keeping, setKeeping] = useState(false);
  // Save as new's name while it is asked for.
  const [savingAs, setSavingAs] = useState<string | null>(null);
  // The drawing's work as it happens: the model's thinking and how much it has written.
  const [work, setWork] = useState<{ thinking: string; written: number } | null>(null);
  // The picture the box is painting now, shown on the stage in place of the old puppet.
  const [painting, setPainting] = useState("");
  // How far the painting is, and when this screen first saw it, for the time left.
  const [bar, setBar] = useState<{ now: PuppetProgress; seen: Seen } | null>(null);
  const [stopping, setStopping] = useState(false);
  // The drawing Stop would end, known only once the box answered Generate.
  const [jobId, setJobId] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Puppet[]>([]);
  const [tries, setTries] = useState<PuppetJob[]>([]);
  // The puppet a voice is being made for, its maker open under Voice.
  const [voiceFor, setVoiceFor] = useState<string | null>(null);
  // Recording a voice: for the puppet being made ("new") or a shown one, by its id.
  const [recording, setRecording] = useState<string | null>(null);
  // A voice recorded for the puppet being made, given to it once it is painted; a ref too, so
  // the drawing's watch reads the one recorded while it painted.
  const [newVoice, setNewVoice] = useState<VoiceClone | null>(null);
  const pendingVoice = useRef<VoiceClone | null>(null);
  const following = useRef<string | null>(null);
  // The photos this session's drafts were painted from, for Try again on each.
  const photos = useRef(new Map<string, string>());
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
        // The owner's own voices are named by the box, as Settings' picker names them.
        if (list.names) rememberVoiceNames(list.names);
        setVoices(list.voices);
        setCurrent((c) => c ?? kept[0] ?? null);
      },
      (err) => alive.current && setError(errorText(err, "The puppets didn't load.")),
    );
    // A drawing still running when the screen opens is picked back up, and the last tries
    // are there to read: what the model thought and, for one that failed, why.
    api.puppetJobs().then(
      (jobs) => {
        if (!alive.current) return;
        // Voices made for puppets share the list; only drawings are tries.
        const drawings = jobs.filter((j) => (j.kind ?? "draw") === "draw");
        setTries(drawings);
        // A change that finished while the screen was closed was never followed here.
        for (const j of drawings)
          if (j.puppet && j.start_from) rememberBase(j.puppet.id, j.start_from);
        const running = drawings.find((j) => j.status === "drawing");
        // A voice still being made opens its maker, which follows it again.
        const voicing = jobs.find((j) => j.status === "drawing" && j.kind !== "draw" && j.kind);
        if (voicing?.start_from) setVoiceFor(voicing.start_from);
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
  const held = useRef<{
    id: string;
    el: HTMLAudioElement;
    out: PuppetSaid;
    words: string;
  } | null>(null);
  shownId.current = shown?.id ?? null;

  // The Edit tab's picks belong to the puppet they were made on.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset when the shown puppet changes
  useEffect(() => {
    setMouth(null);
    setMoving(false);
    setMoveTo(null);
    setMouthChange("");
    setDeleting(false);
    // The name is the puppet's, also while a change of it is on stage.
    const of = fresh?.change_of ? saved.find((x) => x.id === fresh.change_of) : undefined;
    setNaming(of?.name ?? shown?.name ?? "");
  }, [shown?.id]);

  function pick(p: Puppet) {
    stop();
    setFreshAsk(null);
    setChange("");
    setCurrent(p);
    // A puppet with a change not saved yet is shown modified, until it is saved or discarded
    // (owner, 2027-01-01: "a puppet is either saved or modified").
    const change = drafts.find((d) => d.change_of === p.id);
    setFresh(change ?? null);
    if (change) setFreshAsk(askOf(change.id, photos.current));
  }

  function showDraft(p: Puppet) {
    stop();
    setFresh(p);
    const from = baseOf(p.id);
    setFreshAsk(askOf(p.id, photos.current));
    setChange("");
    if (!from) setPrompt((w) => w || p.prompt);
  }

  /** The box's answer for a puppet put in place of the old one everywhere the screen holds
   *  it. */
  function replaced(out: Puppet) {
    const swap = (list: Puppet[]) => list.map((x) => (x.id === out.id ? out : x));
    setSaved(swap);
    setDrafts(swap);
    setCurrent((c) => (c?.id === out.id ? out : c));
    setFresh((f) => (f?.id === out.id ? out : f));
  }

  /** Watch one drawing to its end. A poll that fails is tried again (a phone waking up, a
   *  blip on the wire); only the box saying the job is gone ends the watch early. */
  async function follow(
    started: PuppetJob,
    discard: Puppet | null = null,
    ask: Ask | null = null,
  ): Promise<Puppet | null> {
    // One watch per drawing: the mount's pick-up and a Generate tapped as the screen opened
    // can both find the same running job.
    if (following.current === started.job_id) return null;
    const base = ask?.from ?? (started.start_from || null);
    following.current = started.job_id;
    setJobId(started.job_id);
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
      // Stopped by the owner: nothing to say beyond the stage going back to what it showed.
      if (job.status === "stopped") return null;
      if (job.status === "failed" || !job.puppet) {
        const why = (job.error || "the model gave nothing usable").replace(/[.\s]+$/, "");
        setError(`The drawing failed: ${why}. Its thinking is below.`);
        return null;
      }
      const made = job.puppet;
      if (base) rememberBase(made.id, base);
      if (ask) {
        rememberAsk(made.id, ask);
        if (ask.photo) photos.current.set(made.id, ask.photo);
      }
      setFresh(made);
      setFreshAsk(ask);
      // Only a puppet made from the form, not a change to one, takes the recorded voice.
      if (pendingVoice.current && !base && !made.locked) {
        const recorded = pendingVoice.current;
        pendingVoice.current = null;
        setNewVoice(null);
        void revoice(made, recorded.voice);
      }
      // A puppet has one change at a time: the box drops the one this replaces, and so does
      // the screen.
      setDrafts((list) => [
        made,
        ...list.filter(
          (d) =>
            d.id !== made.id &&
            d.id !== discard?.id &&
            !(made.change_of && d.change_of === made.change_of),
        ),
      ]);
      // Try again replaces the drawing it was shown instead of piling up unkept drafts.
      if (discard) void api.puppetDelete(discard.id).catch(() => undefined);
      return made;
    } catch (err) {
      if (alive.current) setError(errorText(err, "The box stopped answering about the drawing."));
      return null;
    } finally {
      live.stop();
      if (following.current === started.job_id) following.current = null;
      if (alive.current) setJobId(null);
      if (alive.current) setDrawing(false);
    }
  }

  /** Stop the drawing on the box itself, so the GPU is free, not just stop watching it. The
   *  follow loop then reads "stopped" and puts the stage back. */
  async function stopDrawing() {
    const id = jobId;
    if (!id) return;
    setStopping(true);
    try {
      await api.puppetStop(id);
    } catch (err) {
      setError(errorText(err, "The box didn't stop the drawing."));
    } finally {
      if (alive.current) setStopping(false);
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
    let picture = "";
    let progress: PuppetProgress | null = null;
    let seen: Seen | null = null;
    let frame = 0;
    const paint = () => {
      frame = 0;
      if (!alive.current || abort.signal.aborted) return;
      setWork({ thinking: text, written });
      setPainting(picture);
      setBar(progress && seen ? { now: progress, seen } : null);
    };
    const gauge = (p: PuppetProgress | null | undefined) => {
      progress = p ?? null;
      // Timed from the first picture this screen sees finish, so a screen that joins late
      // doesn't count the pictures painted before it opened as painted in no time.
      if (progress && (!seen || progress.done < seen.done)) {
        seen = { done: progress.done, part: share(progress), at: Date.now() };
      }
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
              picture = event.picture ?? "";
              gauge(event.progress);
            } else if (event.type === "progress") {
              gauge(event);
            } else if (event.type === "picture") {
              picture = event.picture;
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
        if (alive.current) {
          setPainting("");
          setBar(null);
        }
      },
    };
  }

  /** Ask the box for a puppet: drawn or painted from the words (and a photo), or with
   *  `from`, that puppet changed, in words, one mouth, or a moved mouth. `replace` throws away
   *  the unkept drawing on the stage once the new one lands (Try again); a change keeps it in
   *  the drafts, so a worse second version loses nothing. */
  async function generate(ask: Ask, replace = true): Promise<Puppet | null> {
    const words = ask.words.trim();
    const reshaping = ask.mouth !== undefined || ask.area !== undefined;
    if ((!words && !ask.photo && !reshaping && !ask.framing) || drawing) return null;
    stop();
    setError(null);
    // Busy from the tap, not from the box's answer, so a second tap can't start a second.
    setDrawing(true);
    const discard = replace ? fresh : null;
    let job: PuppetJob;
    try {
      job = await api.puppetGenerate(words, ask.from ?? undefined, ask.how, {
        ...(ask.photo ? { photo: ask.photo } : {}),
        ...(ask.mouth ? { mouth: ask.mouth } : {}),
        ...(ask.area ? { area: ask.area } : {}),
        ...(ask.framing ? { framing: ask.framing } : {}),
      });
    } catch (err) {
      if (alive.current) {
        // A refusal while another drawing is being watched leaves that one busy.
        if (!following.current) setDrawing(false);
        setError(errorText(err, "The box couldn't start a drawing."));
      }
      return null;
    }
    return alive.current ? follow(job, discard?.kept ? null : discard, ask) : null;
  }

  /** How the puppet on the stage is changed: painted ones by the image model, drawn ones by
   *  the language model. */
  function changeLook(p: Puppet): PuppetLook {
    return isPainted(p.svg) ? "picture" : "drawing";
  }

  async function redraw() {
    if (!shown || !change.trim()) return;
    const words = change;
    // Cleared only once a version lands: a refused or failed drawing keeps the words to retry.
    const made = await generate({ words, from: shown.id, how: changeLook(shown) }, false);
    if (made && alive.current) setChange((c) => (c === words ? "" : c));
  }

  async function repaintMouth() {
    const gone =
      shown !== null && mouth !== null && !mouthsOf(shown.svg, shown.key).includes(mouth);
    if (!shown || !mouth || (!gone && !mouthChange.trim())) return;
    const words = mouthChange;
    const made = await generate({ words, from: shown.id, how: "picture", mouth }, false);
    if (made && alive.current) setMouthChange((c) => (c === words ? "" : c));
  }

  async function moveMouth() {
    if (!shown || !moveTo) return;
    const made = await generate({ words: "", from: shown.id, how: "picture", area: moveTo }, false);
    if (made && alive.current) {
      setMoving(false);
      setMoveTo(null);
    }
  }

  /** What Try again sends for the shown draft: the ask that made it, or for one the phone
   *  holds no ask for, its words again. A painted change could have been a mouth or a move,
   *  and its stored words may be only the puppet's name, so none is guessed for it. */
  function retryOf(p: Puppet): Ask | null {
    // A change made on a change started from one the box has since replaced; it is tried
    // again from the puppet it changes.
    const known = (id: string | null) => !id || [...saved, ...drafts].some((x) => x.id === id);
    if (freshAsk && (known(freshAsk.from) || !p.change_of)) return freshAsk;
    if (freshAsk && p.change_of) return { ...freshAsk, from: p.change_of };
    const stored = baseOf(p.id);
    const from = known(stored) ? stored : (p.change_of ?? null);
    if (!isPainted(p.svg)) return { words: p.prompt || prompt, from, how: "drawing" };
    if (from || !p.prompt) return null;
    return {
      words: p.prompt,
      from: null,
      how: lookOf(p.svg, p.key),
      ...(isBodyRig(p.svg, p.key) ? { framing: "waist" as const } : {}),
    };
  }

  async function attach(file: File | undefined) {
    if (!file) return;
    try {
      const data = await readPhoto(file);
      if (!alive.current) return;
      setPhoto({ name: file.name || "Photo", data });
      // A photo is painted: a drawing can't start from one.
      setMode((m) => (m === "drawing" ? "picture" : m));
    } catch (err) {
      if (alive.current) setError(errorText(err, "That photo couldn't be read."));
    }
  }

  async function keep() {
    if (!fresh || keeping) return;
    setKeeping(true);
    try {
      const kept = await api.puppetUpdate(fresh.id, { kept: true });
      if (!alive.current) return;
      setSaved((list) => newest(list, kept));
      setDrafts((list) => list.filter((d) => d.id !== kept.id));
      setCurrent(kept);
      setFresh(null);
      setFreshAsk(null);
    } catch (err) {
      if (alive.current) setError(errorText(err, "That puppet wasn't saved."));
    } finally {
      if (alive.current) setKeeping(false);
    }
  }

  /** Save: the change written over the puppet it changes, which keeps its id. */
  async function saveOver(change: Puppet) {
    if (keeping) return;
    setKeeping(true);
    try {
      const out = await api.puppetSave(change.id);
      if (!alive.current) return;
      setSaved((list) =>
        list.some((x) => x.id === out.id)
          ? list.map((x) => (x.id === out.id ? out : x))
          : newest(list, out),
      );
      setDrafts((list) => list.filter((d) => d.id !== change.id && d.id !== out.id));
      setCurrent(out);
      setFresh(null);
      setFreshAsk(null);
    } catch (err) {
      if (alive.current) setError(errorText(err, "The change wasn't saved."));
    } finally {
      if (alive.current) setKeeping(false);
    }
  }

  /** Save as new: the change becomes a puppet of its own, and the one it changed stays. */
  async function saveAsNew(change: Puppet, name: string) {
    if (keeping) return;
    setKeeping(true);
    try {
      const out = await api.puppetUpdate(change.id, { kept: true, detach: true, name });
      if (!alive.current) return;
      setSaved((list) => newest(list, out));
      setDrafts((list) => list.filter((d) => d.id !== out.id));
      setCurrent(out);
      setFresh(null);
      setFreshAsk(null);
    } catch (err) {
      if (alive.current) setError(errorText(err, "The new puppet wasn't saved."));
    } finally {
      if (alive.current) setKeeping(false);
    }
  }

  /** Discard: the change thrown away, the puppet back as it was saved. */
  async function discard(change: Puppet) {
    try {
      await api.puppetDelete(change.id);
      if (!alive.current) return;
      setDrafts((list) => list.filter((d) => d.id !== change.id));
      const was = [...saved, ...drafts].find((x) => x.id === change.change_of);
      setFresh(null);
      setFreshAsk(null);
      if (was) setCurrent(was);
    } catch (err) {
      if (alive.current) setError(errorText(err, "The change wasn't thrown away."));
    }
  }

  /** Play the line the phone held back, if it is the one being asked for again: words typed
   *  since are a new line, to be voiced. */
  function playHeld(words: string): boolean {
    const line = held.current;
    held.current = null;
    if (!line || line.id !== shown?.id || line.words !== words) return false;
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
        // The line is held, so the next tap on Say starts it inside that tap, which a phone
        // allows, rather than asking the box again and waiting into the same refusal.
        setAudio(null);
        setSaid(null);
        if (err instanceof DOMException && err.name === "NotAllowedError" && alive.current) {
          held.current = { id: asked, el, out, words };
          setError("The phone held the sound back. Tap Say to hear it.");
        } else if (
          alive.current &&
          shownId.current === asked &&
          !(err instanceof DOMException && err.name === "AbortError")
        ) {
          // Any other refusal ended the line unheard and unmoved with no word of why; a Stop or
          // a move to another puppet aborts the start, and that is the owner's own doing.
          setError("The phone couldn't play that line.");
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
    // An emptied or refused name goes back to the one it keeps, so the field never misstates it.
    if (!next || next === p.name) {
      setNaming(p.name);
      return;
    }
    try {
      replaced(await api.puppetUpdate(p.id, { name: next }));
    } catch (err) {
      setNaming(p.name);
      setError(errorText(err, "That name didn't save."));
      return;
    }
    // Its change shows the same name, so the modified puppet on stage says it too; the puppet
    // is renamed either way, so a failure here is only the change's.
    const change = drafts.find((d) => d.change_of === p.id);
    if (!change) return;
    try {
      replaced(await api.puppetUpdate(change.id, { name: next }));
    } catch (err) {
      setError(errorText(err, "The puppet was renamed, but its change kept the old name."));
    }
  }

  async function revoice(p: Puppet, voice: string) {
    if (voice === p.voice) return;
    stop();
    held.current = null;
    try {
      replaced(await api.puppetUpdate(p.id, { voice }));
    } catch (err) {
      setError(errorText(err, "That voice didn't save."));
    }
  }

  /** A voice made for the puppet is one of the owner's own now, so the list learns its name. */
  function voiceMade(p: Puppet) {
    replaced(p);
    setVoiceFor(null);
    refreshVoices();
  }

  /** A voice recorded here (owner, 2026-12-31: "a button to record a custom voice right in
   *  the same window", so the person in the photo can read the line on the spot): given to
   *  the shown puppet, or held for the one being painted and given to it when it lands. */
  function voiceRecorded(c: VoiceClone) {
    const forWhom = recording;
    setRecording(null);
    rememberVoiceNames({ [c.voice]: c.name });
    refreshVoices();
    if (forWhom === "new") {
      // Held for the next puppet made from the form, never the draft still showing: that may
      // be the last subject's (Record a voice on Edit gives one to it).
      pendingVoice.current = c;
      setNewVoice(c);
      return;
    }
    const p = [fresh, current].find((x) => x?.id === forWhom);
    if (p) void revoice(p, c.voice);
  }

  function refreshVoices() {
    api.puppets(true).then(
      (list) => {
        if (!alive.current) return;
        if (list.names) rememberVoiceNames(list.names);
        setVoices(list.voices);
      },
      () => undefined,
    );
  }

  function randomVoice(p: Puppet) {
    const others = voicesFor(voices, p.voice).filter((v) => v !== p.voice);
    const next = others[Math.floor(Math.random() * others.length)];
    if (next) void revoice(p, next);
  }

  async function remove(p: Puppet) {
    try {
      await api.puppetDelete(p.id);
      const rest = saved.filter((x) => x.id !== p.id);
      setSaved(rest);
      // Its change went with it on the box.
      setDrafts((list) => list.filter((x) => x.id !== p.id && x.change_of !== p.id));
      if (fresh?.change_of === p.id) {
        // A modified puppet deleted: its change and it are gone, so the stage moves on.
        setFresh(null);
        setFreshAsk(null);
        if (rest[0]) pick(rest[0]);
        else setCurrent(null);
      } else if (fresh?.id === p.id) {
        setFresh(null);
        setFreshAsk(null);
      } else if (current?.id === p.id && rest[0]) {
        // A drawing on the stage stays there; only what sits under it changes.
        if (fresh) setCurrent(rest[0]);
        else pick(rest[0]);
      }
      if (current?.id === p.id && !rest[0]) setCurrent(null);
    } catch (err) {
      setError(errorText(err, "That puppet wasn't deleted."));
    }
  }

  const talking = said !== null;
  const greeting = shown ? `Hi, I'm ${shown.name}.` : "";
  const paintedShown = shown !== null && isPainted(shown.svg);
  const bodyShown = paintedShown && shown !== null && isBodyRig(shown.svg, shown.key);
  // A waist-up puppet's mouth box is in the stage's units, not its face's: it isn't moved here.
  const box = useMemo(
    () =>
      shown && isPainted(shown.svg) && !isBodyRig(shown.svg, shown.key)
        ? mouthBox(shown.svg, shown.key)
        : null,
    [shown],
  );
  const mouths = shown && paintedShown ? mouthsOf(shown.svg, shown.key) : [];
  // Every mouth the look paints, the ones the check never passed shown as missing to paint.
  const allMouths =
    shown && paintedShown
      ? lookOf(shown.svg, shown.key) === "felt"
        ? FELT_MOUTHS
        : CLAY_MOUTHS
      : [];
  const missing = mouth !== null && !mouths.includes(mouth);
  // The puppet the shown drawing is a change to, not saved yet: that puppet is Modified.
  const changed = fresh?.change_of
    ? ([...saved, ...drafts].find((x) => x.id === fresh.change_of) ?? null)
    : null;
  const newDrafts = drafts.filter((d) => !d.change_of);
  const retry = fresh ? retryOf(fresh) : null;
  const canGenerate = !drawing && (prompt.trim() !== "" || (photo !== null && mode !== "drawing"));
  // The mock's idle New tab shows only who is on stage; a draft brings its name, play and Say.
  const idleNew = tab === "new" && !fresh && !drawing;
  // A picked mouth is shown on the stage, still, until it talks (mock: "shown on stage").
  const stillMouth =
    tab === "edit" && mouth && shown && !talking && !moving && mouths.includes(mouth)
      ? mouth
      : null;

  const stage = (
    <div className="pup-stage">
      {drawing && painting ? (
        <img className="pup-painting" src={painting} alt="The puppet as it is painted" />
      ) : shown ? (
        stillMouth ? (
          <MouthTile puppet={shown} name={stillMouth} box={null} />
        ) : (
          <PuppetStage puppet={shown} said={said} audio={audio} />
        )
      ) : (
        <p className="muted pup-empty">{error ? "" : "Loading the puppets…"}</p>
      )}
      {idleNew && shown && <span className="pup-onstage">{`On stage: ${shown.name}`}</span>}
      {tab === "edit" && moving && box && !drawing && (
        <MoveBox box={moveTo ?? box} onBox={setMoveTo} />
      )}
      {drawing && bar && <PaintProgress now={bar.now} seen={bar.seen} />}
      {drawing && painting && !bar && (
        <output className="pup-painting-chip">
          <div className="pup-spin" aria-hidden="true" />
          {tab === "edit" ? "Changing the puppet…" : "Painting the new puppet…"}
        </output>
      )}
      {drawing && (
        <button
          type="button"
          className="pup-stop"
          disabled={stopping || !jobId}
          onClick={() => void stopDrawing()}
        >
          <StopIcon size={14} />
          {stopping ? "Stopping…" : "Stop"}
        </button>
      )}
      {drawing && !painting && (
        <output className="pup-busy">
          <div>
            <div className="pup-spin" aria-hidden="true" />
            {tab === "edit" ? "Changing the puppet…" : "Making a new puppet…"}
          </div>
        </output>
      )}
    </div>
  );

  const talk = shown && (
    <>
      <div className="pup-row">
        <span className="pup-name">{shown.name}</span>
        {!shown.kept ? (
          changed ? (
            <span className="pup-chip pup-chip-changed">Modified</span>
          ) : (
            <span className="pup-chip pup-chip-new">New</span>
          )
        ) : (
          shown.locked && (
            <span className="pup-chip">
              <LockIcon size={13} />
              Locked
            </span>
          )
        )}
      </div>
      {/* One button speaks, stops and plays a held line (owner, 2027-01-01: "Play button and
          say seem redundant?"); with the box empty it says the puppet's hello. */}
      <form
        className="pup-say"
        onSubmit={(e) => {
          e.preventDefault();
          const ask = line.trim() || greeting;
          if (talking) stop();
          else if (!playHeld(ask.slice(0, SAY_MAX))) void say(ask);
        }}
      >
        <input
          type="text"
          value={line}
          maxLength={SAY_MAX}
          placeholder={
            bodyShown ? "Say something, [wave] before a word to wave…" : "Say something…"
          }
          aria-label="Say something"
          onChange={(e) => setLine(e.target.value)}
        />
        <button type="submit" className="pup-ghost" disabled={saying}>
          {talking ? <StopIcon size={16} /> : <PlaySolidIcon size={16} />}
          {talking ? "Stop" : saying ? "Saying" : "Say"}
        </button>
      </form>
    </>
  );

  const keepRow = fresh && !drawing && (
    <div className="pup-actions">
      <button type="button" className="pup-accent" disabled={keeping} onClick={() => void keep()}>
        <CheckIcon size={18} />
        Keep
      </button>
      <button
        type="button"
        className="pup-ghost"
        disabled={keeping || !retry}
        onClick={() => retry && void generate(retry)}
      >
        <RefreshIcon size={18} />
        Try again
      </button>
    </div>
  );

  const saveCard = fresh && changed && !drawing && (
    <div className="pup-save-card">
      <span>
        {`You changed ${changed.name}${fresh.prompt ? `: "${clip(fresh.prompt)}"` : ""}. `}
        Save it to {changed.name}, or save it as a new puppet.
      </span>
      <div className="pup-actions">
        <button
          type="button"
          className="pup-accent"
          disabled={keeping}
          onClick={() => void saveOver(fresh)}
        >
          <CheckIcon size={18} />
          Save
        </button>
        <button
          type="button"
          className="pup-ghost"
          disabled={keeping}
          onClick={() => setSavingAs(`${changed.name} 2`.slice(0, NAME_MAX))}
        >
          Save as new…
        </button>
      </div>
      <span className="pup-hint">{`Save overwrites ${changed.name} with this change.`}</span>
      <div className="pup-actions">
        <button
          type="button"
          className="pup-ghost"
          disabled={keeping || !retry}
          onClick={() => retry && void generate(retry)}
        >
          <RefreshIcon size={18} />
          Try again
        </button>
        <button
          type="button"
          className="pup-ghost"
          disabled={keeping}
          onClick={() => void discard(fresh)}
        >
          Discard
        </button>
      </div>
      {savingAs !== null && (
        <Dialog
          title="Save as a new puppet"
          tone="primary"
          confirmLabel="Save"
          confirmDisabled={!savingAs.trim() || keeping}
          onCancel={() => setSavingAs(null)}
          onConfirm={() => {
            const name = savingAs.trim();
            setSavingAs(null);
            void saveAsNew(fresh, name);
          }}
        >
          <p>{`${changed.name} stays as it was. The new puppet gets this look and its voice.`}</p>
          <input
            type="text"
            className="pup-name-input"
            value={savingAs}
            maxLength={NAME_MAX}
            aria-label="The new puppet's name"
            onChange={(e) => setSavingAs(e.target.value)}
          />
        </Dialog>
      )}
    </div>
  );
  const choices = changed ? saveCard : keepRow;

  const thinking = work && (drawing || work.thinking) && <Thinking work={work} drawing={drawing} />;
  const alert = error && (
    <p className="pup-error" role="alert">
      {error}
    </p>
  );

  return (
    <main className="screen-body pup-screen">
      {recording !== null && (
        <AddVoiceSheet
          initialMode="rec"
          onClose={() => setRecording(null)}
          onSaved={voiceRecorded}
        />
      )}
      {saved.length > 0 && (
        <div className="pup-field">
          <span className="pup-label">Saved puppets</span>
          <div className="pup-strip">
            {saved.map((p) => {
              const on = (!fresh || fresh.change_of === p.id) && current?.id === p.id;
              const modified = drafts.some((d) => d.change_of === p.id);
              return (
                <button
                  key={p.id}
                  type="button"
                  className={`pup-th${on ? " on" : ""}`}
                  aria-pressed={on}
                  onClick={() => pick(p)}
                >
                  <Thumb puppet={p} />
                  {modified && <i className="pup-changed" aria-label="modified" />}
                  <span>{p.name}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}
      <div className="seg-row pup-tabs" role="tablist" aria-label="Puppets">
        {(
          [
            ["new", "New puppet"],
            ["edit", "Edit puppet"],
          ] as const
        ).map(([t, label]) => (
          <button
            type="button"
            key={t}
            role="tab"
            aria-selected={tab === t}
            className={`seg${tab === t ? " seg-on" : ""}`}
            onClick={() => setTab(t)}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "new" && (
        <>
          {stage}
          {!idleNew && talk}
          {choices}
          {fresh && !drawing && (
            <button type="button" className="pup-row-link" onClick={() => setTab("edit")}>
              <PencilIcon size={18} />
              <span>Something off? Edit this draft</span>
              <ChevronRightIcon size={16} />
            </button>
          )}
          {thinking}
          {alert}

          <div className="pup-field">
            <span className="pup-label">Look</span>
            <div className="pup-looks" role="radiogroup" aria-label="Look">
              {LOOKS.map(([m, label, note]) => (
                <button
                  type="button"
                  key={m}
                  // biome-ignore lint/a11y/useSemanticElements: a look card draws its name over a note; a native radio can't carry that two-line card.
                  role="radio"
                  aria-label={label}
                  aria-describedby={`pup-look-${m}`}
                  aria-checked={mode === m}
                  className={mode === m ? "on" : undefined}
                  disabled={drawing || (m === "drawing" && photo !== null)}
                  onClick={() => setMode(m)}
                >
                  <b>{label}</b>
                  <span id={`pup-look-${m}`}>{note}</span>
                </button>
              ))}
            </div>
          </div>
          {mode !== "drawing" && photo === null && (
            <div className="pup-field">
              <span className="pup-label">Framing</span>
              <div className="pup-looks" role="radiogroup" aria-label="Framing">
                {(
                  [
                    [false, "Head", "a close-up"],
                    [true, "Waist up", "arms that gesture"],
                  ] as const
                ).map(([on, label, note]) => (
                  <button
                    type="button"
                    key={label}
                    // biome-ignore lint/a11y/useSemanticElements: the same two-line card as a look's.
                    role="radio"
                    aria-label={label}
                    aria-checked={waistUp === on}
                    className={waistUp === on ? "on" : undefined}
                    disabled={drawing}
                    onClick={() => setWaistUp(on)}
                  >
                    <b>{label}</b>
                    <span>{note}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
          <div className="pup-field">
            <span className="pup-label">Who or what</span>
            <div className="pup-card-input">
              <textarea
                value={prompt}
                placeholder={
                  mode === "drawing"
                    ? "A grumpy wizard, a black lab, a kettle with a mustache…"
                    : photo
                      ? "Anything to add: a pirate hat, older…"
                      : "A grumpy wizard, a black lab, my uncle from this photo…"
                }
                aria-label="Describe a new puppet"
                onChange={(e) => setPrompt(e.target.value)}
              />
              <div className="pup-card-row">
                {photo ? (
                  <span className="pup-chip pup-photo">
                    <ImageIcon size={13} />
                    <span>{photo.name}</span>
                    <button
                      type="button"
                      className="pup-x"
                      aria-label="Remove the photo"
                      onClick={() => setPhoto(null)}
                    >
                      <XIcon size={13} />
                    </button>
                  </span>
                ) : (
                  <label className="pup-attach">
                    <ImageIcon size={18} />
                    Add a photo
                    <input
                      type="file"
                      accept="image/*"
                      aria-label="Add a photo"
                      disabled={drawing}
                      onChange={(e) => {
                        void attach(e.target.files?.[0]);
                        e.target.value = "";
                      }}
                    />
                  </label>
                )}
                <span className="pup-hint">
                  {mode === "drawing"
                    ? "Optional. A photo is painted in Clay, Felt, Cartoon or Comic."
                    : "Optional. A face to base it on."}
                </span>
              </div>
            </div>
          </div>
          <div className="pup-field">
            <span className="pup-label">Its voice</span>
            <div className="pup-card-row">
              {newVoice ? (
                <span className="pup-chip">
                  <MicIcon size={13} />
                  <span>{newVoice.name}</span>
                  <button
                    type="button"
                    className="pup-x"
                    aria-label="Don't use the recorded voice"
                    onClick={() => {
                      pendingVoice.current = null;
                      setNewVoice(null);
                    }}
                  >
                    <XIcon size={13} />
                  </button>
                </span>
              ) : (
                <button type="button" className="pup-attach" onClick={() => setRecording("new")}>
                  <MicIcon size={18} />
                  Record its voice
                </button>
              )}
              <span className="pup-hint">
                Optional. They read one line, even while it paints. Only clone voices of people who
                said yes.
              </span>
            </div>
          </div>
          <button
            type="button"
            className="pup-accent pup-generate"
            disabled={!canGenerate}
            onClick={() =>
              void generate({
                words: prompt,
                from: null,
                how: mode,
                ...(photo && mode !== "drawing" ? { photo: photo.data } : {}),
                ...(waistUp && mode !== "drawing" && !photo ? { framing: "waist" as const } : {}),
              })
            }
          >
            <ZapIcon size={18} />
            {drawing ? "Working" : "Generate"}
          </button>

          {newDrafts.length > 0 && (
            <div className="pup-field">
              <span className="pup-label">Today's drafts, not kept yet</span>
              <div className="pup-strip">
                {newDrafts.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    className={`pup-th${fresh?.id === p.id ? " on" : ""}`}
                    aria-pressed={fresh?.id === p.id}
                    onClick={() => showDraft(p)}
                  >
                    <Thumb puppet={p} />
                    <span>{p.name}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {tries.some((t) => t.status !== "drawing") && (
            <details className="pup-tries">
              <summary>Recent tries ({tries.filter((t) => t.status !== "drawing").length})</summary>
              <ul>
                {tries
                  .filter((t) => t.status !== "drawing")
                  .map((t) => (
                    <li key={t.job_id}>
                      <details>
                        <summary>
                          <span
                            className={
                              t.status === "failed"
                                ? "pup-bad"
                                : t.status === "stopped"
                                  ? "pup-stopped"
                                  : "pup-good"
                            }
                          >
                            {t.status === "failed"
                              ? "Failed"
                              : t.status === "stopped"
                                ? "Stopped"
                                : "Drew"}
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
            </details>
          )}
        </>
      )}

      {tab === "edit" && (
        <>
          {shown?.locked && (
            <span className="pup-hint">
              {shown.name} is locked: a change makes a new puppet and leaves this one as it is.
            </span>
          )}
          {stage}
          {talk}
          {choices}
          {thinking}
          {alert}

          {shown && paintedShown && (
            <div className="pup-field">
              <span className="pup-label">Arms</span>
              <div className="pup-card-row">
                {bodyShown ? (
                  <span className="pup-hint">
                    Painted from the waist up. Put [wave], [explain], [point], [shrug] or [together]
                    before a word it says, and its arms move there. Its face and mouths can't be
                    repainted here yet; make a new one to change them.
                  </span>
                ) : (
                  <>
                    <span className="pup-hint">
                      Paints it again from the waist up, with arms that wave, point and explain.
                      About 15 minutes.
                    </span>
                    <button
                      type="button"
                      className="pup-accent"
                      disabled={drawing || keeping}
                      onClick={() =>
                        void generate(
                          { words: "", from: shown.id, how: "picture", framing: "waist" },
                          false,
                        )
                      }
                    >
                      Give it arms
                    </button>
                  </>
                )}
              </div>
            </div>
          )}

          {shown && !bodyShown && (
            <div className="pup-field">
              <span className="pup-label">What should change?</span>
              <form
                className="pup-card-input"
                onSubmit={(e) => {
                  e.preventDefault();
                  void redraw();
                }}
              >
                <textarea
                  value={change}
                  maxLength={CHANGE_MAX}
                  placeholder="Make the hair messier, add a red tie, less angry…"
                  aria-label={`What should change about ${shown.name}`}
                  onChange={(e) => setChange(e.target.value)}
                />
                <div className="pup-card-row">
                  <span className="pup-hint">
                    {paintedShown
                      ? "Repaints the face from this one, then the blink and mouths, about 6 minutes."
                      : "Redraws it from this one, a few minutes."}
                  </span>
                  <button
                    type="submit"
                    className="pup-accent"
                    disabled={drawing || keeping || !change.trim()}
                  >
                    Change
                  </button>
                </div>
              </form>
            </div>
          )}

          {shown && box && mouths.length > 0 && (
            <div className="pup-field">
              <span className="pup-label">Mouths</span>
              <div className="pup-mouths">
                {[null, ...allMouths].map((m) => {
                  const on = m ? mouth === m : mouth === null;
                  const gone = m !== null && !mouths.includes(m);
                  return (
                    <button
                      key={m ?? "rest"}
                      type="button"
                      className={
                        [on ? "on" : "", gone ? "missing" : ""].join(" ").trim() || undefined
                      }
                      aria-pressed={on}
                      onClick={() => {
                        setMouth(m);
                        setMoving(false);
                        setMoveTo(null);
                      }}
                    >
                      {m ? mouthLabel(m) : "Rest"}
                      {gone && <small>missing</small>}
                    </button>
                  );
                })}
              </div>
              <div className="pup-mouth-panel">
                {moving ? (
                  <>
                    <span>Drag a box on the stage where the mouth should be.</span>
                    <div className="pup-say">
                      <button
                        type="button"
                        className="pup-accent"
                        disabled={drawing || !moveTo}
                        onClick={() => void moveMouth()}
                      >
                        Repaint here
                      </button>
                      <button
                        type="button"
                        className="pup-ghost"
                        onClick={() => {
                          setMoving(false);
                          setMoveTo(null);
                        }}
                      >
                        Cancel
                      </button>
                    </div>
                  </>
                ) : !mouth ? (
                  <span>The face at rest, as it shows between words.</span>
                ) : (
                  <>
                    <span>
                      {missing
                        ? `This puppet has no “${mouthLabel(mouth)}” mouth: the check turned down every painting of it. Paint it again, with words if you like.`
                        : `“${mouthLabel(mouth)}” mouth, shown on stage`}
                    </span>
                    <form
                      className="pup-say"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void repaintMouth();
                      }}
                    >
                      <input
                        type="text"
                        value={mouthChange}
                        maxLength={CHANGE_MAX}
                        placeholder="Open wider, show less teeth…"
                        aria-label={`What should change about the ${mouthLabel(mouth)} mouth`}
                        onChange={(e) => setMouthChange(e.target.value)}
                      />
                      <button
                        type="submit"
                        className="pup-accent"
                        disabled={drawing || (!missing && !mouthChange.trim())}
                      >
                        {missing ? "Paint it" : "Repaint"}
                      </button>
                    </form>
                  </>
                )}
                {!moving && (
                  <button
                    type="button"
                    className="pup-ghost pup-wide"
                    disabled={drawing}
                    onClick={() => setMoving(true)}
                  >
                    Move the mouth: drag its box on the stage
                  </button>
                )}
              </div>
            </div>
          )}

          {shown && !shown.locked && (
            <div className="pup-pair">
              <form
                className="pup-field"
                onSubmit={(e) => {
                  e.preventDefault();
                  void rename(changed ?? shown, naming);
                }}
              >
                <label className="pup-label" htmlFor="pup-name">
                  Name
                </label>
                <input
                  id="pup-name"
                  type="text"
                  value={naming}
                  maxLength={NAME_MAX}
                  onChange={(e) => setNaming(e.target.value)}
                  onBlur={() => void rename(changed ?? shown, naming)}
                />
              </form>
              <div className="pup-field">
                <label className="pup-label" htmlFor="pup-voice">
                  Voice
                </label>
                <div className="pup-voice">
                  <select
                    id="pup-voice"
                    value={shown.voice}
                    onChange={(e) => void revoice(shown, e.target.value)}
                  >
                    {voicesFor(voices, shown.voice).map((v) => (
                      <option key={v} value={v}>
                        {voiceLabel(v)}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="pup-ghost pup-dice"
                    aria-label="Randomize the voice"
                    title="Randomize the voice"
                    disabled={voicesFor(voices, shown.voice).length < 2}
                    onClick={() => randomVoice(shown)}
                  >
                    <DiceIcon size={18} />
                  </button>
                </div>
                {voiceFor !== shown.id && (
                  <button
                    type="button"
                    className="pup-ghost pup-make-voice"
                    disabled={drawing}
                    onClick={() => setVoiceFor(shown.id)}
                  >
                    Make a voice for it
                  </button>
                )}
                {voiceFor === shown.id && (
                  <VoiceMaker puppet={shown} onMade={voiceMade} onClose={() => setVoiceFor(null)} />
                )}
                {voiceFor !== shown.id && (
                  <button
                    type="button"
                    className="pup-ghost pup-make-voice"
                    onClick={() => setRecording(shown.id)}
                  >
                    <MicIcon size={16} /> Record a voice
                  </button>
                )}
              </div>
            </div>
          )}

          {shown && !shown.locked && (
            <>
              <button
                type="button"
                className="pup-ghost pup-danger pup-wide"
                onClick={() => setDeleting(true)}
              >
                <TrashIcon size={16} />
                Delete
              </button>
              {deleting && (
                <Dialog
                  title={`Delete ${(changed ?? shown).name}?`}
                  tone="danger"
                  confirmLabel="Delete"
                  onCancel={() => setDeleting(false)}
                  onConfirm={() => {
                    setDeleting(false);
                    // A modified puppet goes with its change, never only the change (Discard).
                    void remove(changed ?? shown);
                  }}
                >
                  A video that uses this puppet can't be made again once it is gone.
                </Dialog>
              )}
            </>
          )}
        </>
      )}
    </main>
  );
}

/** `list` with `p` where the box lists it on the next load: newest of the owner's, after Tom
 *  and Scout. */
function newest(list: Puppet[], p: Puppet): Puppet[] {
  const rest = list.filter((x) => x.id !== p.id);
  const at = rest.findIndex((x) => !x.locked);
  return at < 0 ? [...rest, p] : [...rest.slice(0, at), p, ...rest.slice(at)];
}

/** A change's words, short enough for the Save card's line. */
function clip(words: string): string {
  const w = words.trim();
  return w.length > 24 ? `${w.slice(0, 23)}…` : w;
}

/** When a screen first saw a painting's count: pictures done then, the share of the one
 *  being painted, and the time. */
interface Seen {
  done: number;
  part: number;
  at: number;
}

const share = (p: PuppetProgress) => (p.steps > 0 ? p.step / p.steps : 0);

/** The time left at the pace of the pictures this screen has watched finish, or "" before the
 *  first one has. */
export function timeLeft(now: PuppetProgress, seen: Seen, at: number): string {
  // Measured in pictures with the one being painted as its share, so a screen that joins
  // near a picture's end doesn't time that picture's last moments as the whole of it.
  const part = share(now);
  const finished = now.done + part - (seen.done + seen.part);
  if (now.done <= seen.done || finished <= 0 || now.total <= now.done) return "";
  const each = (at - seen.at) / finished;
  const left = Math.max(0, each * (now.total - now.done - part)) / 1000;
  if (left < 60) return "under a minute left";
  const minutes = Math.round(left / 60);
  return `about ${minutes} minute${minutes === 1 ? "" : "s"} left`;
}

/** A painting's two bars (owner, 2027-01-01: "for the whole puppet and for everything for each
 *  painting"): the whole puppet, picture by picture with the one being painted counted by its
 *  steps, and that one picture's own steps. */
function PaintProgress({ now, seen }: { now: PuppetProgress; seen: Seen }) {
  const total = Math.max(now.total, now.done, 1);
  const part = now.steps > 0 ? now.step / now.steps : 0;
  const whole = Math.min(
    100,
    Math.round(((now.done + (now.done < total ? part : 0)) / total) * 100),
  );
  const one = now.steps > 0 ? Math.round(part * 100) : null;
  const picture = Math.min(now.done + 1, total);
  const left = timeLeft(now, seen, Date.now());
  return (
    <output className="pup-progress" aria-live="polite">
      <div className="pup-progress-row">
        <b>
          {now.done >= total ? "Putting the puppet together" : `Picture ${picture} of ${total}`}
        </b>
        <span>{left || `${whole}%`}</span>
      </div>
      {/* biome-ignore lint/a11y/useFocusableInteractive: a progressbar is a live status
          region, not a focus target. */}
      <div
        className="tv-task-bar"
        role="progressbar"
        aria-label="The whole puppet"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={whole}
      >
        <div className="tv-task-fill" style={{ width: `${whole}%` }} />
      </div>
      {now.done < total && (
        <>
          <div className="pup-progress-row pup-progress-one">
            <span>
              {one === null
                ? "Loading the image model…"
                : `This picture: step ${now.step} of ${now.steps}`}
            </span>
          </div>
          {/* biome-ignore lint/a11y/useFocusableInteractive: a progressbar is a live status
              region, not a focus target. */}
          <div
            className={`tv-task-bar pup-progress-thin${one === null ? " is-indeterminate" : ""}`}
            role="progressbar"
            aria-label="This picture"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={one ?? undefined}
          >
            <div className="tv-task-fill" style={one === null ? undefined : { width: `${one}%` }} />
          </div>
        </>
      )}
    </output>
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
