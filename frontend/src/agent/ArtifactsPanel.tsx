// The Artifacts panel (left swipe in a chat; it took the Proposals panel's place, owner
// 2026-12-14): everything this conversation made or was given — jerv's images, canvases
// and rendered pages, music, recorded narration, research reports, Markdown documents and video
// analyses, and the files the owner attached. Per conversation by construction: it is folded from the open chat's own
// transcript (`collectArtifacts`). A tap opens or plays the thing where it stands: a still
// in the full-screen viewer, a track or report on its own card here in the panel (a document
// in full, with Share, Download and Copy), an
// uploaded recording in the browser's player, any other file in a new tab. A video's tile
// is a still from it under a play badge (owner, 2026-12-15), not a glyph card.

import {
  type MouseEvent,
  type PointerEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import {
  type ArtifactLabel,
  type ChatTask,
  api,
  chatAttachmentSmallUrl,
  chatAttachmentThumbUrl,
  chatAttachmentUrl,
  generatedImageSmallUrl,
  generatedImageUrl,
  generatedVideoPosterUrl,
} from "../api/client";
import { Sheet } from "../components/Sheet";
import {
  CheckSquareIcon,
  DiamondIcon,
  FileIcon,
  ImageIcon,
  MicIcon,
  MusicIcon,
  NoteIcon,
  PersonSolidIcon,
  PinIcon,
  PlaySolidIcon,
  PlusIcon,
  SpeakerIcon,
  StarIcon,
  UsersIcon,
  VideoIcon,
} from "../components/icons";
import { ArtifactLabelBar, type FinalRef, type LabelChange } from "./ArtifactLabelBar";
import { PadFileView, PadShelf, usePadFiles } from "./PadFiles";
import { PdfViewer } from "./PdfViewer";
import { SharedPadShelf } from "./SharedPads";
import { useLive } from "./WidgetCard";
import { artifactFile, downloadArtifact } from "./artifactDownload";
import {
  type Artifact,
  collectArtifacts,
  isMine,
  isPdf,
  pdfAttachment,
  planProgress,
  planWork,
  shelfMatch,
  withCrew,
  withShelved,
} from "./artifacts";
import { SHELF_ACCEPT, type ShelfUpload, dismissUpload, shelveFiles, useShelf } from "./shelf";
import type { TranscriptMessage } from "./transcript";
import type { LinkedItem } from "./types";
import { fromTurn } from "./useFullBrain";
import { Lightbox } from "./views/Lightbox";
import { DocumentCard } from "./views/documentCard";
import { getLiveWidget, loadLiveWidget } from "./views/liveWidget";
import { NarrationCard } from "./views/narrationCard";
import { ToolView } from "./views/registry";
import { MAX_WAVE_BYTES, loadPeaks } from "./waveform";

interface Props {
  messages: readonly TranscriptMessage[];
  /** The chat whose labels (names, notes, Final / Source marks) the shelf reads and writes; without
   * one (a chat not yet saved) the shelf shows no labels and offers none. */
  sessionId?: string | undefined;
  onClose: () => void;
  /** The panel is on screen. The full-screen viewer is portaled out of the panel, so
   * when the panel closes (back gesture, swipe) the viewer is dropped with it rather
   * than left over the bare chat. */
  shown?: boolean;
  /** A plan opened here was approved, stopped or edited: the chat's plan pill re-reads. */
  onPlanChanged?: (() => void) | undefined;
  /** Inside the tabbed chat panel, whose own bar names the chat: the shelf draws no bar. */
  bare?: boolean;
  /** Open another chat: where a thing another chat lent this one lives. */
  onOpenChat?: ((id: string) => void) | undefined;
}

/** What other chats lent this one (CROSS_CHAT_MESSAGES_PLAN.md §5a), read as the panel opens
 * and as the chat moves on. A box without the route lends nothing. */
function useLinked(
  sessionId: string | undefined,
  shown: boolean,
  turns: number,
): [LinkedItem[], (id: string) => void] {
  const [got, setGot] = useState<{ chat: string; items: LinkedItem[] } | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: turns is the re-read trigger
  useEffect(() => {
    if (!sessionId || !shown) return;
    let live = true;
    api.linkedItems(sessionId).then(
      (items) => live && setGot({ chat: sessionId, items }),
      () => {},
    );
    return () => {
      live = false;
    };
  }, [sessionId, shown, turns]);
  const drop = useCallback(
    (id: string) => {
      setGot((g) => g && { ...g, items: g.items.filter((l) => l.item.id !== id) });
      // A refused Unlink puts the tile back as the server still holds it.
      api.unlinkItem(id).catch(() => {
        if (!sessionId) return;
        api.linkedItems(sessionId).then(
          (items) => setGot({ chat: sessionId, items }),
          () => {},
        );
      });
    },
    [sessionId],
  );
  return [got && got.chat === sessionId ? got.items : [], drop];
}

/** The ↙ tiles: each opens the chat where the original lives, never a copy. */
function LinkedShelf({
  items,
  onOpenChat,
  onUnlink,
}: {
  items: LinkedItem[];
  onOpenChat?: ((id: string) => void) | undefined;
  onUnlink: (id: string) => void;
}): ReactNode {
  if (items.length === 0) return null;
  return (
    <div className="art-linked">
      <p className="art-linked-h">Linked from other chats</p>
      <ul className="art-linked-list">
        {items.map(({ item, maker, live }) => {
          const img = live && item.key.startsWith("img:") ? item.key.slice(4) : null;
          return (
            <li key={item.id} className={`art-linked-it${live ? "" : " gone"}`}>
              <button
                type="button"
                className="art-linked-open"
                disabled={!live || !onOpenChat}
                aria-label={`${item.title || "Untitled"}, from ${maker.title || "another chat"}`}
                onClick={() => onOpenChat?.(maker.id)}
              >
                <span className="art-linked-pv" aria-hidden="true">
                  {img ? <img src={generatedImageSmallUrl(img)} alt="" loading="lazy" /> : "↙"}
                </span>
                <span className="art-linked-m">
                  <b>{item.title || "Untitled"}</b>
                  <small>
                    {live
                      ? `↙ ${maker.title || "another chat"} · ${
                          item.mode === "edit" ? "Can edit" : "Read only"
                        }`
                      : "No longer available: that chat changed"}
                  </small>
                </span>
              </button>
              <button
                type="button"
                className="art-linked-x"
                aria-label={`Unlink ${item.title || "it"}`}
                onClick={() => onUnlink(item.id)}
              >
                Unlink
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** A widget's tile shows its newest picture, read through the card store (the same one its
 *  cards in the chat show), so every run replaces it rather than adding a tile. */
function useWidgetPicture(a: Artifact, small = true): string | null {
  const id =
    "view" in a && a.view.view === "widget_card" ? String(a.view.data.widget_id ?? "") : "";
  const live = useLive(id || null);
  useEffect(() => {
    if (id && !getLiveWidget(id)) void loadLiveWidget(id);
  }, [id]);
  if (!id || !("view" in a)) return null;
  const seeded = typeof a.view.data.image_id === "string" ? a.view.data.image_id : null;
  const image = live?.state.image_id ?? seeded;
  if (!image) return null;
  return small ? generatedImageSmallUrl(image) : generatedImageUrl(image);
}

function stillSrc(a: Artifact): string | null {
  if (a.kind !== "image" || "view" in a) return null;
  if (a.imageId) return generatedImageUrl(a.imageId);
  if (a.attachmentId) return chatAttachmentUrl(a.attachmentId);
  return null;
}

// What a tile shows: the box's small version, so opening the dock fetches tens of KB a
// picture rather than megabytes. The lightbox still opens `stillSrc`, the full file.
function tileSrc(a: Artifact): string | null {
  // A PDF's small version is its first page.
  const pdf = pdfAttachment(a);
  if (pdf) return chatAttachmentSmallUrl(pdf);
  if (a.kind !== "image" || "view" in a) return null;
  if (a.imageId) return generatedImageSmallUrl(a.imageId);
  if (a.attachmentId) return chatAttachmentSmallUrl(a.attachmentId);
  return null;
}

// A video's length as the payload states it, in seconds: a render's once it finished (a
// card stored while it was still rendering has none), an analysis's always.
function knownDuration(a: Artifact): number {
  if (a.kind !== "video" || !("view" in a)) return 0;
  const { duration_s: s, duration_ms: ms } = a.view.data;
  if (typeof s === "number" && s > 0) return s;
  return typeof ms === "number" && ms > 0 ? ms / 1000 : 0;
}

// The player's way of writing a length: 0:07, 4:32, 1:02:09.
export function fmtLength(seconds: number): string {
  const t = Math.max(0, Math.round(seconds));
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const ss = String(t % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

// A video tile's picture: a rendered video's poster, an analysis's first sampled frame, or
// for a bare upload the clip itself, paused on an early frame. The clip stays (its header
// is the only place a bare upload's length is known) but wears the box's small first frame
// as its poster, so the tile has a picture before the header arrives.
type VideoThumb = { img: string } | { clip: string; poster: string };

const thumbSrc = (t: VideoThumb): string => ("img" in t ? t.img : t.clip);

// How often a tile asks after a render still running (the chat card polls faster).
const RENDER_POLL_MS = 5000;

/** `ready`: a render's poster exists only once it finished (the route 404s before). */
function videoThumb(a: Artifact, ready: boolean): VideoThumb | null {
  if (a.kind !== "video") return null;
  if (!("view" in a))
    return {
      clip: `${chatAttachmentUrl(a.attachmentId)}#t=0.1`,
      poster: chatAttachmentSmallUrl(a.attachmentId),
    };
  const d = a.view.data;
  if (a.view.view === "generated_video")
    return ready && typeof d.video_id === "string"
      ? { img: generatedVideoPosterUrl(d.video_id) }
      : null;
  if (a.view.view === "video_analysis" && Array.isArray(d.frames)) {
    const attachmentId = typeof d.attachment_id === "string" ? d.attachment_id : "";
    for (const f of d.frames) {
      if (typeof f !== "object" || f === null) continue;
      const o = f as Record<string, unknown>;
      // A stream's frames carry their own small inline still; only a chat attachment's
      // stored frames have a served route (a note attachment's have none).
      if (typeof o.thumb_data_uri === "string" && o.thumb_data_uri)
        return { img: o.thumb_data_uri };
      if (d.source === "chat" && attachmentId && typeof o.thumb_id === "string")
        return { img: chatAttachmentThumbUrl(attachmentId, o.thumb_id) };
    }
  }
  return null;
}

// Where an audio tile's sound is fetched from, for its waveform: an upload by its
// attachment id, jerv's track by its music id. A loop or report has none.
function waveSource(a: Artifact): { kind: "att" | "music"; id: string } | null {
  if (a.kind !== "audio") return null;
  if (!("view" in a))
    return (a.sizeBytes ?? 0) > MAX_WAVE_BYTES ? null : { kind: "att", id: a.attachmentId };
  const id = a.view.data.music_id;
  return a.view.view === "generated_music" && typeof id === "string" && id
    ? { kind: "music", id }
    : null;
}

/** The sound's shape as bars, centered on a midline, in the card's own tint. */
function Waveform({ peaks }: { peaks: readonly number[] }): ReactNode {
  const h = 20;
  return (
    <svg
      className="art-card-wave"
      viewBox={`0 0 ${peaks.length} ${h}`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {peaks.map((p, i) => {
        // A floor, so a silent stretch still draws a line rather than a gap.
        const bar = Math.max(0.08, p) * h;
        return (
          // biome-ignore lint/suspicious/noArrayIndexKey: the bars are positional and fixed
          <rect key={i} x={i + 0.2} y={(h - bar) / 2} width={0.6} height={bar} rx={0.3} />
        );
      })}
    </svg>
  );
}

/** Whether `el` has come on screen (and stays true once it has). With no observer (an
 * old engine, a test DOM) everything counts as seen. */
function useSeen(el: Element | null): boolean {
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (!el || seen) return;
    if (typeof IntersectionObserver === "undefined") {
      setSeen(true);
      return;
    }
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) setSeen(true);
    });
    io.observe(el);
    return () => io.disconnect();
  }, [el, seen]);
  return seen;
}

function origin(a: Artifact): string {
  if ("fromTask" in a && a.fromTask) return "from the task, read only";
  if (isMine(a)) return "you attached";
  const crew = a.by ? `made by ${a.by}, of this chat's crew` : "";
  if (a.origin === "web") return crew ? `saved from the web, ${crew}` : "saved from the web";
  return crew || "made in this chat";
}

function RowIcon({ a }: { a: Artifact }): ReactNode {
  if (a.kind === "audio") {
    if (!("view" in a)) return <SpeakerIcon size={18} />;
    return a.view.view === "narration_lines" ? <MicIcon size={18} /> : <MusicIcon size={18} />;
  }
  if (a.kind === "video") return <VideoIcon size={18} />;
  if (a.kind === "report" || a.kind === "document") return <NoteIcon size={18} />;
  if (a.kind === "image") return <ImageIcon size={18} />;
  if (a.kind === "plan") return <CheckSquareIcon size={18} />;
  return <FileIcon size={18} />;
}

type Labels = Record<string, ArtifactLabel>;

/** The longest key the box takes (`ArtifactLabelSet.key`): a document whose title runs past
 * it can't be labeled, so it gets no bar rather than one whose every tap is refused. */
const MAX_KEY = 400;

export function canLabel(key: string): boolean {
  return key.length <= MAX_KEY;
}

function emptyLabel(key: string): ArtifactLabel {
  return { key, name: "", note: "", role: "", source_for: "", kept: false };
}

/** What a task can hold: the kinds the box copies (`tasks/attachments.py` COPYABLE_PREFIXES),
 *  and never a file the task itself handed the run. */
const TASK_COPYABLE = ["att:", "img:", "music:", "genvideo:", "doc:", "report:", "video:"];
const MAX_TASK_ATTACHMENTS = 10;
export function canAddToTask(a: Artifact): boolean {
  if ("fromTask" in a && a.fromTask) return false;
  return TASK_COPYABLE.some((p) => a.key.startsWith(p));
}

/** Whether the box can keep this past its chat (`kept_artifacts.can_keep`): a narration plays
 * from its chat's manifest, a plan card reads the chat's plan, a crop set its source picture
 * through the chat, and a widget is a live view of the chat's widget, and all four go with the
 * chat. */
export function canKeep(key: string): boolean {
  return !["narr:", "plan:", "crops:", "widget:"].some((p) => key.startsWith(p));
}

/** A change as the box applies it (`ArtifactLabelRepo.set`), so the shelf shows at once what
 * the save will return: a link to a final makes a source, and only a source keeps one. */
export function applyLabel(was: ArtifactLabel, c: LabelChange): ArtifactLabel {
  const next = { ...was, ...c };
  if (c.source_for) next.role = "source";
  if (next.role !== "source") next.source_for = "";
  return next;
}

/** The chat's labels, read when the shelf opens and again whenever a turn settles: jerv
 * names and keeps things too (`name_artifact`), and its labels should show up here. */
function useLabels(
  sessionId: string | undefined,
  messages: readonly TranscriptMessage[],
): [Labels, Record<string, string>, (key: string, change: LabelChange) => void, boolean] {
  const [labels, setLabels] = useState<Labels>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  // Every save takes the next number. Per key: the newest save's number, how many are
  // still out, and whether one was refused. A read keeps the shelf's own value for any key
  // saved since the read went out, so neither a slow reply nor an old read undoes a tap.
  const writes = useRef(0);
  // Whether the box's labels have been read at least once: until then no tile can say it is
  // unmarked.
  const [loaded, setLoaded] = useState(false);
  const seq = useRef<Record<string, number>>({});
  const pending = useRef<Record<string, number>>({});
  const refused = useRef<Record<string, boolean>>({});
  const settled = messages.length > 0 && !messages[messages.length - 1]?.streaming;
  const turns = messages.length;
  const load = useCallback((sid: string, isLive: () => boolean = () => true) => {
    const sent = writes.current;
    return api
      .listArtifactLabels(sid)
      .then((rows) => {
        if (!isLive()) return;
        setLoaded(true);
        setLabels((cur) => {
          const next: Labels = Object.fromEntries(rows.map((r) => [r.key, r]));
          for (const key of Object.keys(seq.current)) {
            const busy = (pending.current[key] ?? 0) > 0;
            if (!busy && (seq.current[key] ?? 0) <= sent) continue;
            const mine = cur[key];
            if (mine) next[key] = mine;
            else delete next[key];
          }
          return next;
        });
      })
      .catch(() => {});
  }, []);
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read when a turn settles.
  useEffect(() => {
    if (!sessionId) return;
    let live = true;
    void load(sessionId, () => live);
    return () => {
      live = false;
    };
  }, [sessionId, turns, settled, load]);
  const change = useCallback(
    (key: string, c: LabelChange) => {
      if (!sessionId) return;
      writes.current += 1;
      const n = writes.current;
      seq.current[key] = n;
      pending.current[key] = (pending.current[key] ?? 0) + 1;
      setErrors((cur) => {
        if (!(key in cur)) return cur;
        const next = { ...cur };
        delete next[key];
        return next;
      });
      setLabels((cur) => ({ ...cur, [key]: applyLabel(cur[key] ?? emptyLabel(key), c) }));
      api
        .setArtifactLabel(sessionId, { key, ...c })
        .then((saved) => {
          if (seq.current[key] !== n) return;
          setLabels((cur) => {
            const next = { ...cur };
            if (saved.name || saved.note || saved.role || saved.kept) next[key] = saved;
            else delete next[key];
            return next;
          });
        })
        .catch((e: unknown) => {
          refused.current[key] = true;
          const why = e instanceof Error && e.message ? e.message : "Couldn't save that.";
          setErrors((cur) => ({ ...cur, [key]: why }));
        })
        .finally(() => {
          pending.current[key] = Math.max(0, (pending.current[key] ?? 1) - 1);
          // Once the key's last save is back, a refused one puts the shelf back to what the
          // box holds: read only now, so no earlier save still on its way can land after.
          if (pending.current[key] === 0 && refused.current[key]) {
            refused.current[key] = false;
            seq.current[key] = 0;
            void load(sessionId);
          }
        });
    },
    [sessionId, load],
  );
  return [labels, errors, change, loaded];
}

type CrewWork = { name: string; messages: TranscriptMessage[] };

/** What the chat's helpers and builders made, each member's turns as messages. A box
 * without the route, or a chat with no crew, folds in nothing. */
function useCrew(
  sessionId: string | undefined,
  shown: boolean,
  messages: readonly TranscriptMessage[],
): CrewWork[] {
  const [crew, setCrew] = useState<CrewWork[]>([]);
  // A member's turns are stored as it finishes, while jerv's turn still streams, so the
  // shelf reads again when that turn settles as well as when a new one starts.
  const turns = messages.length;
  const settled = turns > 0 && !messages[turns - 1]?.streaming;
  // biome-ignore lint/correctness/useExhaustiveDependencies: turns and settled are re-read triggers
  useEffect(() => {
    if (!sessionId || !shown) return;
    let live = true;
    api.getCrew(sessionId).then(
      (got) => {
        if (live)
          setCrew(got.map((m) => ({ name: m.title || m.agent, messages: m.turns.map(fromTurn) })));
      },
      // A failed read keeps what the shelf already showed; a box without the route shows none.
      () => {},
    );
    return () => {
      live = false;
    };
  }, [sessionId, shown, turns, settled]);
  return crew;
}

export function ArtifactsPanel({
  messages,
  sessionId,
  onClose,
  shown = true,
  onPlanChanged,
  bare = false,
  onOpenChat,
}: Props): ReactNode {
  const [linked, unlink] = useLinked(sessionId, shown, messages.length);
  // The crew's work is read again as the chat moves on: a helper or builder makes things the
  // chat's own transcript doesn't hold.
  const crew = useCrew(sessionId, shown, messages);
  // What the owner shelved since the last turn is here before any message holds it.
  const shelf = useShelf(sessionId, shown, messages.length);
  const pickRef = useRef<HTMLInputElement>(null);
  const everything = useMemo(
    () => withCrew(withShelved(collectArtifacts(messages), shelf.pending), crew),
    [messages, crew, shelf.pending],
  );
  const [labels, labelErrors, setLabel, labelsLoaded] = useLabels(sessionId, messages);
  const [query, setQuery] = useState("");
  // Finals and Sources toggle on their own, so both on shows a chat's finals with their parts.
  const [roles, setRoles] = useState<("final" | "source")[]>([]);
  const toggleRole = (r: "final" | "source") =>
    setRoles((on) => (on.includes(r) ? on.filter((x) => x !== r) : [...on, r]));
  // The crew's work alone (BUILDER_AGENTS_PLAN B3, mock 4), offered once the shelf holds any.
  const [crewOnly, setCrewOnly] = useState(false);
  const hasCrew = everything.some((a) => a.by);
  const artifacts = useMemo(
    () =>
      everything.filter((a) => (!crewOnly || a.by) && shelfMatch(a, labels[a.key], query, roles)),
    [everything, labels, query, roles, crewOnly],
  );
  // The chat's finals, which a source is linked to from its label bar.
  const finals = useMemo<FinalRef[]>(
    () =>
      everything
        .filter((a) => labels[a.key]?.role === "final")
        .map((a) => ({ key: a.key, title: labels[a.key]?.name || a.title })),
    [everything, labels],
  );
  const finalsBut = (key: string) => finals.filter((f) => f.key !== key);
  // How many sources a final has, for its bar's Built from pill.
  const sourceCount = (key: string) =>
    labels[key]?.role === "final"
      ? everything.filter((a) => labels[a.key]?.source_for === key).length
      : 0;
  const labelled = Boolean(sessionId);
  // The chat's pad files, read again as the chat moves on (a turn that edited one).
  const [padFiles, rereadPad] = usePadFiles(sessionId, shown, messages.length);
  const [padOpen, setPadOpen] = useState<string | null>(null);
  const [sharedPads, setSharedPads] = useState(0);
  // What is open, as a trail: a plan opens over the shelf, and a thing its steps made opens
  // over the plan, so Back from that thing returns to the plan rather than the shelf.
  const [trail, setTrail] = useState<Artifact[]>([]);
  const open = trail[trail.length - 1] ?? null;
  const openOver = (a: Artifact) => setTrail((t) => [...t, a]);
  // The artifact whose tile was long-pressed: its Final / Source / Name / Open menu.
  const [menu, setMenu] = useState<Artifact | null>(null);
  // A task's run chat offers *Add to the task* in that menu (TASK_ATTACHMENTS_PLAN A3).
  const [chatTask, setChatTask] = useState<ChatTask | null>(null);
  const [adding, setAdding] = useState<{
    key: string;
    note: string;
    state: "busy" | "done" | "error";
  } | null>(null);
  // Another chat's task never carries over: the panel stays mounted as the chat changes.
  // biome-ignore lint/correctness/useExhaustiveDependencies: cleared on each new chat
  useEffect(() => {
    setChatTask(null);
    setAdding(null);
  }, [sessionId]);
  useEffect(() => {
    if (!sessionId || !shown) return;
    let live = true;
    api.chatTask(sessionId).then((t) => {
      if (live) setChatTask(t);
    });
    return () => {
      live = false;
    };
  }, [sessionId, shown]);
  async function addToTask(a: Artifact): Promise<void> {
    if (!sessionId || !chatTask) return;
    const task = chatTask;
    setAdding({ key: a.key, note: "Adding…", state: "busy" });
    try {
      await api.addToTask(sessionId, a.key);
      setChatTask((t) => (t && t.task_id === task.task_id ? { ...t, count: t.count + 1 } : t));
      setAdding({
        key: a.key,
        note: `Added to “${task.name}”. Every run gets it from now on.`,
        state: "done",
      });
    } catch (err) {
      setAdding({
        key: a.key,
        note: err instanceof Error ? err.message : String(err),
        state: "error",
      });
    }
  }
  // Uploads' shapes, learned as their pictures load (the payload carries none).
  const [ratios, setRatios] = useState<Record<string, number>>({});
  // The stills as they stood when one was opened full screen, and which: the viewer pages
  // through them in the panel's order. A snapshot, so a still the chat makes while the
  // viewer is open can't shift the newest-first list under the picture being looked at.
  const [lightbox, setLightbox] = useState<{
    items: { key: string; src: string; alt: string; title: string }[];
    at: number;
  } | null>(null);
  useEffect(() => {
    if (!shown) setLightbox(null);
  }, [shown]);

  const stills = useMemo(() => artifacts.filter((a) => a.kind === "image"), [artifacts]);
  // The stills the viewer can show (a crop set opens on its card instead).
  const gallery = useMemo(
    () =>
      stills.flatMap((a) => {
        const src = stillSrc(a);
        return src
          ? [{ key: a.key, src, alt: labels[a.key]?.name || a.title, title: a.title }]
          : [];
      }),
    [stills, labels],
  );

  const galleryOf = useCallback(
    (items: readonly Artifact[]) =>
      items.flatMap((a) => {
        const src = a.kind === "image" ? stillSrc(a) : null;
        return src
          ? [{ key: a.key, src, alt: labels[a.key]?.name || a.title, title: a.title }]
          : [];
      }),
    [labels],
  );
  // What sits under the open thing, from the whole shelf (a search that hides a picture from
  // the shelf doesn't hide it here): a plan's work, or the sources a final was built from.
  const work = useMemo(
    () =>
      !open
        ? []
        : open.kind === "plan"
          ? planWork(everything, open.key)
          : labels[open.key]?.role === "final"
            ? everything.filter((a) => labels[a.key]?.source_for === open.key)
            : [],
    [everything, open, labels],
  );

  // A still pages through its own list: the shelf's, or the open plan's work.
  const tap = (a: Artifact, among: typeof gallery = gallery) => {
    const at = among.findIndex((g) => g.key === a.key);
    if (at >= 0) setLightbox({ items: among, at });
    else openOver(a);
  };

  // The long-press menu and the full-screen viewer stand over the shelf and over an open
  // plan alike: a picture a plan made opens and is labeled from inside the plan.
  const menuFile = menu && artifactFile(menu, labels[menu.key]?.name || menu.title);
  const overlays = (
    <>
      {menu &&
        shown &&
        // Out of the panel's stacking context, so the sheet covers the composer too.
        createPortal(
          <Sheet title={labels[menu.key]?.name || menu.title} onClose={() => setMenu(null)}>
            <ArtifactLabelBar
              tone="panel"
              bare
              keepable={canKeep(menu.key)}
              title={menu.title}
              label={labels[menu.key]}
              finals={finalsBut(menu.key)}
              sources={sourceCount(menu.key)}
              onSources={() => {
                setMenu(null);
                openOver(menu);
              }}
              error={labelErrors[menu.key]}
              onChange={(c) => setLabel(menu.key, c)}
            />
            {!(menu.kind === "file" && !("view" in menu) && !isPdf(menu)) && (
              <button
                type="button"
                className="sheet-action"
                onClick={() => {
                  setMenu(null);
                  const inWork = work.some((w) => w.key === menu.key);
                  tap(menu, inWork ? galleryOf(work) : gallery);
                }}
              >
                Open
              </button>
            )}
            {menuFile && (
              <button
                type="button"
                className="sheet-action"
                onClick={() => {
                  setMenu(null);
                  downloadArtifact(menuFile);
                }}
              >
                Download
              </button>
            )}
            {chatTask && canAddToTask(menu) && (
              <>
                <button
                  type="button"
                  className="sheet-action"
                  disabled={
                    (adding?.key === menu.key && adding.state !== "error") ||
                    chatTask.count >= MAX_TASK_ATTACHMENTS
                  }
                  onClick={() => void addToTask(menu)}
                >
                  Add to the task
                </button>
                <p className="art-addtask-note">
                  {adding?.key === menu.key
                    ? adding.note
                    : chatTask.count >= MAX_TASK_ATTACHMENTS
                      ? `“${chatTask.name}” holds ${MAX_TASK_ATTACHMENTS} files already.`
                      : `Copies it into “${chatTask.name}”, for every run after this one.`}
                </p>
              </>
            )}
          </Sheet>,
          document.body,
        )}
      {lightbox && shown && lightbox.items[lightbox.at] && (
        <Lightbox
          src={lightbox.items[lightbox.at]?.src ?? ""}
          alt={lightbox.items[lightbox.at]?.alt ?? ""}
          // The order is the snapshot's; the names are live, so a rename reads at once.
          items={lightbox.items.map((it) => ({ ...it, alt: labels[it.key]?.name || it.title }))}
          startIndex={lightbox.at}
          onClose={() => setLightbox(null)}
          footer={
            labelled
              ? (i) => {
                  const item = lightbox.items[i];
                  return item && canLabel(item.key) ? (
                    <ArtifactLabelBar
                      // One bar per still: a half-typed name never carries to the next.
                      key={item.key}
                      tone="viewer"
                      keepable={canKeep(item.key)}
                      title={item.title}
                      label={labels[item.key]}
                      finals={finalsBut(item.key)}
                      sources={sourceCount(item.key)}
                      // A still opens in the viewer, which has no room for a grid: its
                      // sources open on the panel, under the picture's own card.
                      onSources={() => {
                        const a = everything.find((x) => x.key === item.key);
                        setLightbox(null);
                        if (a) openOver(a);
                      }}
                      error={labelErrors[item.key]}
                      onChange={(c) => setLabel(item.key, c)}
                    />
                  ) : null;
                }
              : undefined
          }
        />
      )}
    </>
  );

  // The tiles under an open plan or final, paging among themselves in the viewer.
  const workGrid = (
    <div className="art-grid">
      {work.map((a) => (
        <ArtifactTile
          key={a.key}
          a={a}
          label={labels[a.key]}
          ratio={ratios[a.key] ?? knownRatio(a)}
          onTap={(x) => tap(x, galleryOf(work))}
          onHold={labelled && canLabel(a.key) ? setMenu : undefined}
          onRatio={(r) => setRatios((cur) => (cur[a.key] === r ? cur : { ...cur, [a.key]: r }))}
          inPlan={open?.kind === "plan"}
          labelsLoaded={labelsLoaded}
        />
      ))}
      <span className="art-grid-end" aria-hidden="true" />
    </div>
  );

  if (padOpen && sessionId) {
    return (
      <section className="panel-content" aria-label={padOpen}>
        <div className="panel-bar">
          <button
            type="button"
            className="back"
            aria-label="Back to artifacts"
            onClick={() => setPadOpen(null)}
          >
            ‹
          </button>
          <span className="ttl">{padOpen}</span>
          <span className="sub">pad</span>
        </div>
        <div className="panel-body art-viewer">
          <PadFileView
            sessionId={sessionId}
            name={padOpen}
            stamp={messages.length}
            onChanged={rereadPad}
            onDeleted={() => {
              setPadOpen(null);
              rereadPad();
            }}
          />
        </div>
      </section>
    );
  }

  if (open) {
    return (
      <section className="panel-content" aria-label={labels[open.key]?.name || open.title}>
        <div className="panel-bar">
          <button
            type="button"
            className="back"
            aria-label={
              trail.length < 2
                ? "Back to artifacts"
                : trail[trail.length - 2]?.kind === "plan"
                  ? "Back to the plan"
                  : "Back"
            }
            onClick={() => setTrail((t) => t.slice(0, -1))}
          >
            ‹
          </button>
          <span className="ttl">{labels[open.key]?.name || open.title}</span>
        </div>
        <div className="panel-body art-viewer">
          {labelled && canLabel(open.key) && (
            <ArtifactLabelBar
              tone="panel"
              keepable={canKeep(open.key)}
              title={open.title}
              label={labels[open.key]}
              finals={finalsBut(open.key)}
              error={labelErrors[open.key]}
              onChange={(c) => setLabel(open.key, c)}
            />
          )}
          {pdfAttachment(open) ? (
            <PdfViewer
              key={open.key}
              attachmentId={pdfAttachment(open) ?? ""}
              title={labels[open.key]?.name || open.title}
            />
          ) : "view" in open && open.view.view === "markdown_document" ? (
            <DocumentCard data={open.view.data} full />
          ) : "view" in open && open.view.view === "narration_lines" ? (
            // ToolView's frame, but every line: the panel is where a long recording opens whole.
            <div className={`tool-view surface-${open.view.surface}`}>
              <NarrationCard data={open.view.data} full />
            </div>
          ) : "view" in open && open.kind === "plan" ? (
            // The live plan: the card reads the plan itself and keeps reading it while it
            // runs, so tasks, progress lines and notes move here as the plan works.
            <>
              <ToolView payload={open.view} onPlanChanged={onPlanChanged} />
              <div className="art-plan-work">
                <div className="art-plan-work-head">
                  Made for this plan{work.length > 0 ? ` · ${work.length}` : ""}
                </div>
                {work.length === 0 ? (
                  <div className="panel-empty">
                    Nothing yet. Images, reports and documents its steps make collect here.
                  </div>
                ) : (
                  workGrid
                )}
              </div>
            </>
          ) : "view" in open ? (
            <ToolView payload={open.view} />
          ) : open.kind === "audio" ? (
            // biome-ignore lint/a11y/useMediaCaption: the owner's own recording has no captions
            <audio controls autoPlay src={chatAttachmentUrl(open.attachmentId)} />
          ) : open.kind === "video" ? (
            // biome-ignore lint/a11y/useMediaCaption: the owner's own recording has no captions
            <video controls autoPlay playsInline src={chatAttachmentUrl(open.attachmentId)} />
          ) : null}
          {open.kind !== "plan" && work.length > 0 && (
            <div className="art-plan-work">
              <div className="art-plan-work-head">Built from · {work.length}</div>
              {workGrid}
            </div>
          )}
        </div>
        {overlays}
      </section>
    );
  }

  return (
    <section className="panel-content" aria-label="Artifacts">
      {!bare && (
        <div className="panel-bar">
          <button type="button" className="back" aria-label="Back to chat" onClick={onClose}>
            ‹
          </button>
          <span className="ttl">Artifacts</span>
          <span className="sub">
            this chat{everything.length > 0 ? ` · ${everything.length}` : ""}
          </span>
        </div>
      )}
      <div className="panel-body">
        {labelled && (
          <div className="art-find">
            {/* A file added here is the chat's, but jerv is only told its name (owner,
                2026-12-22): a long video to cast costs the conversation one line. */}
            <button
              type="button"
              className="art-find-add"
              aria-label="Add a file to Artifacts"
              onClick={() => pickRef.current?.click()}
            >
              <PlusIcon size={22} />
            </button>
            <input
              ref={pickRef}
              type="file"
              multiple
              hidden
              accept={SHELF_ACCEPT}
              data-testid="art-add-input"
              onChange={(e) => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = "";
                if (sessionId && files.length) shelveFiles(sessionId, files);
              }}
            />
            {everything.length > 0 && (
              <>
                <input
                  className="art-find-in"
                  type="search"
                  value={query}
                  placeholder="Search names, notes, prompts"
                  aria-label="Search artifacts"
                  onChange={(e) => setQuery(e.target.value)}
                />
                <button
                  type="button"
                  className={`art-find-keep${roles.includes("final") ? " on" : ""}`}
                  aria-pressed={roles.includes("final")}
                  onClick={() => toggleRole("final")}
                >
                  <span className="ico-inline">
                    <StarIcon filled />
                  </span>
                  Finals
                </button>
                <button
                  type="button"
                  className={`art-find-keep art-find-source${roles.includes("source") ? " on" : ""}`}
                  aria-pressed={roles.includes("source")}
                  onClick={() => toggleRole("source")}
                >
                  <span className="ico-inline">
                    <DiamondIcon filled />
                  </span>
                  Sources
                </button>
                {hasCrew && (
                  <button
                    type="button"
                    className={`art-find-keep art-find-crew${crewOnly ? " on" : ""}`}
                    aria-pressed={crewOnly}
                    onClick={() => setCrewOnly((on) => !on)}
                  >
                    <span className="ico-inline">
                      <UsersIcon />
                    </span>
                    Crew
                  </button>
                )}
              </>
            )}
          </div>
        )}
        {everything.length > 0 && artifacts.length === 0 && (
          <div className="panel-empty">
            {crewOnly && !query
              ? "Nothing the crew made matches."
              : roles.length === 1 && !query
                ? roles[0] === "final"
                  ? "No finals yet. Tap Final on a finished piece to mark it."
                  : "No sources yet. Tap Source on a part a final was built from."
                : roles.length === 2 && !query
                  ? "No finals or sources yet. Tap Final or Source in a piece's viewer."
                  : "Nothing matches."}
          </div>
        )}
        <SharedPadShelf
          sessionId={sessionId}
          shown={shown}
          stamp={messages.length}
          onCount={setSharedPads}
        />
        <PadShelf files={padFiles} onOpen={setPadOpen} />
        <LinkedShelf items={linked} onOpenChat={onOpenChat} onUnlink={unlink} />
        {everything.length === 0 &&
          padFiles.length === 0 &&
          sharedPads === 0 &&
          linked.length === 0 &&
          shelf.uploading.length === 0 && (
            <div className="panel-empty">
              Nothing here yet. Images, music, reports, documents, plans and the files you attach in
              this chat collect here.
              {labelled && " Tap + to put a file here without sending it to jerv."}
            </div>
          )}
        {(artifacts.length > 0 || shelf.uploading.length > 0) && (
          // One shelf in the chat's own order, newest first and read row by row: a track
          // made between two pictures sits between them (owner, 2026-12-15).
          <div className="art-grid">
            {shelf.uploading.map((u) => (
              <UploadTile key={u.id} u={u} />
            ))}
            {artifacts.map((a) => (
              <ArtifactTile
                key={a.key}
                a={a}
                label={labels[a.key]}
                ratio={ratios[a.key] ?? knownRatio(a)}
                onTap={tap}
                onHold={labelled && canLabel(a.key) ? setMenu : undefined}
                onRatio={(r) =>
                  setRatios((cur) => (cur[a.key] === r ? cur : { ...cur, [a.key]: r }))
                }
                labelsLoaded={labelsLoaded}
              />
            ))}
            {/* Soaks up the last row's slack, so its tiles keep their row height. */}
            <span className="art-grid-end" aria-hidden="true" />
          </div>
        )}
      </div>
      {overlays}
    </section>
  );
}

/** A file on its way to the shelf: its own picture or a glyph, under a progress bar. A failed
 * one says why, and a tap clears it. */
function UploadTile({ u }: { u: ShelfUpload }): ReactNode {
  const pct = u.total > 0 ? Math.min(100, Math.round((u.sent / u.total) * 100)) : 0;
  const ratio = u.mediaType.startsWith("video/") ? 16 / 9 : 1;
  const style = { flexGrow: ratio, flexBasis: `calc(${ratio} * var(--art-row-h) + 2px)` };
  const mb = (n: number) => `${Math.max(0.1, n / (1024 * 1024)).toFixed(1)} MB`;
  const status = u.error || `${u.name} · ${mb(u.sent)} of ${mb(u.total)}`;
  const body = (
    <>
      <span className="art-upload-face" style={{ aspectRatio: `${ratio}` }}>
        {u.preview && u.mediaType.startsWith("image/") ? (
          <img src={u.preview} alt="" />
        ) : u.preview && u.mediaType.startsWith("video/") ? (
          <video src={`${u.preview}#t=0.1`} muted playsInline preload="metadata" />
        ) : (
          <span className="art-card-ic">{u.mediaType.startsWith("audio/") ? "♪" : "▦"}</span>
        )}
      </span>
      <span className="art-tile-tag art-tile-mark">
        <PersonSolidIcon size={12} />
      </span>
      <span className="art-upload-status">{status}</span>
      {!u.error && (
        <span className="art-upload-bar" aria-hidden="true">
          <i style={{ width: `${pct}%` }} />
        </span>
      )}
    </>
  );
  // Nothing to do with one still going up; a failed one is a button that clears it.
  return u.error ? (
    <button
      type="button"
      className="art-tile art-tile-mine art-upload art-upload-failed"
      style={style}
      aria-label={`${u.name} didn't upload: ${u.error}. Tap to clear.`}
      onClick={() => dismissUpload(u.id)}
    >
      {body}
    </button>
  ) : (
    <output className="art-tile art-tile-mine art-upload" style={style} aria-label={status}>
      {body}
    </output>
  );
}

// A still's width over its height, when the payload says it; an upload's is learned
// when its picture loads. Everything that isn't a picture is a square.
function knownRatio(a: Artifact): number {
  if (a.kind === "video" && "view" in a && a.view.view === "generated_video") {
    const { width: w, height: h } = a.view.data;
    return typeof w === "number" && typeof h === "number" && w > 0 && h > 0 ? w / h : 1;
  }
  if (a.kind !== "image" || "view" in a) return 1;
  return "width" in a && a.width && a.height ? a.width / a.height : 1;
}

function ArtifactTile({
  a,
  label: mark,
  ratio,
  onTap,
  onHold,
  onRatio,
  inPlan = false,
  labelsLoaded = false,
}: {
  a: Artifact;
  label?: ArtifactLabel | undefined;
  ratio: number;
  onTap: (a: Artifact) => void;
  /** A long press (or right-click): the tile's Final / Source / Name menu. */
  onHold?: ((a: Artifact) => void) | undefined;
  onRatio: (ratio: number) => void;
  /** Shown inside its plan, where a "plan" tag would only repeat the heading. */
  inPlan?: boolean;
  /** The labels have been read, so a crew piece with no role is known to be a draft. */
  labelsLoaded?: boolean;
}): ReactNode {
  // The small version, or the full file once the small one failed (a GIF, which the box
  // leaves whole, or a box too busy to make it): the tile never shows a broken picture.
  const [smallFailed, setSmallFailed] = useState(false);
  const widgetPic = useWidgetPicture(a, !smallFailed);
  const src = widgetPic ?? (smallFailed ? stillSrc(a) : tileSrc(a));
  // A render's card is stored when the render starts, so its payload may say "rendering"
  // with no length long after the video finished: ask the video's status, and keep asking
  // while it renders, so the tile gains its poster and length when the render lands.
  const renderId =
    "view" in a && a.view.view === "generated_video" ? String(a.view.data.video_id ?? "") : "";
  const payloadReady = "view" in a && a.view.data.status === "ready";
  const [rendered, setRendered] = useState(false);
  // A length learned after the payload: a render's status, or an upload clip's header.
  const [learned, setLearned] = useState(0);
  const seconds = learned || knownDuration(a);
  const settled =
    (payloadReady && knownDuration(a) > 0) || ("view" in a && a.view.data.status === "failed");
  useEffect(() => {
    if (!renderId || settled) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let misses = 0;
    const check = () => {
      api
        .getGeneratedVideo(renderId)
        .then((v) => {
          if (!live) return;
          if (v.duration_s) setLearned(v.duration_s);
          if (v.status === "ready") setRendered(true);
          else if (v.status === "rendering") timer = setTimeout(check, RENDER_POLL_MS);
        })
        .catch(() => {
          // A blip mid-render is not the end: try again, a few times.
          misses += 1;
          if (live && misses < 5) timer = setTimeout(check, RENDER_POLL_MS);
        });
    };
    check();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [renderId, settled]);
  // A track jerv renders beside the turn is on the shelf from its start, with no audio yet:
  // its waveform waits for the render to land, and a render that never does draws none.
  const musicRenderId =
    "view" in a && a.view.view === "generated_music" && a.view.data.status === "rendering"
      ? String(a.view.data.music_id ?? "")
      : "";
  const [trackReady, setTrackReady] = useState(false);
  useEffect(() => {
    if (!musicRenderId) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let misses = 0;
    const check = () => {
      api.getMusicRender(musicRenderId).then(
        (r) => {
          if (!live) return;
          if (r.state === "done") setTrackReady(true);
          else if (r.state === "rendering") timer = setTimeout(check, RENDER_POLL_MS);
        },
        () => {
          // A blip is not the end, as for a video's tile: try again, a few times.
          misses += 1;
          if (live && misses < 5) timer = setTimeout(check, RENDER_POLL_MS);
        },
      );
    };
    check();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [musicRenderId]);
  const wave = musicRenderId && !trackReady ? null : waveSource(a);
  const waveKind = wave?.kind ?? "";
  const waveId = wave?.id ?? "";
  const [peaks, setPeaks] = useState<number[] | null>(null);
  const [tileEl, setTileEl] = useState<HTMLElement | null>(null);
  // Fetched only once the tile scrolls into view: a waveform costs the whole file, and a
  // long chat's tracks below the fold shouldn't download the moment the panel opens.
  const seen = useSeen(waveId ? tileEl : null);
  useEffect(() => {
    setPeaks(null);
    if (!waveId || !seen) return;
    let live = true;
    const fetchBlob = () =>
      waveKind === "music" ? api.fetchMusicAudio(waveId) : api.fetchChatAttachment(waveId);
    loadPeaks(`${waveKind}:${waveId}`, fetchBlob).then((p) => {
      if (live && p && p.length > 0) setPeaks(p);
    });
    return () => {
      live = false;
    };
  }, [waveKind, waveId, seen]);
  // A still that won't load (an old frame pruned, a clip the browser can't open) falls
  // back to the glyph card rather than an empty box; keyed by its src, so a new src tries.
  const [badSrc, setBadSrc] = useState("");
  const wanted = videoThumb(a, payloadReady || rendered);
  const thumb = wanted && thumbSrc(wanted) !== badSrc ? wanted : null;
  const readLength = (d: number) => {
    if (Number.isFinite(d) && d > 0) setLearned(d);
  };
  const made = isPdf(a) ? "pdf" : "made" in a && a.made ? a.made : "";
  const mine = isMine(a);
  // A card's kind is visible text the label would otherwise hide from a screen reader.
  const progress = planProgress(a);
  const kindText =
    progress && progress.total > 0
      ? `${KIND_LABEL[a.kind]} · ${progress.done}/${progress.total}`
      : isPdf(a)
        ? "pdf"
        : KIND_LABEL[a.kind];
  // Made by a plan's step: the shelf says so, so a plan's work reads apart from the rest.
  const fromPlan = "plan" in a && Boolean(a.plan) && !inPlan;
  // A crew piece jerv hasn't marked final or source yet is a draft (mock 4).
  const by = a.by ? `by ${a.by}${labelsLoaded && !mark?.role ? " · draft" : ""}` : "";
  const baseTag = made && fromPlan ? `${made} · plan` : made || (fromPlan ? "plan" : "");
  const fromTask = "fromTask" in a && a.fromTask === true;
  const tagText = fromTask ? "read only" : baseTag && by ? `${baseTag} · ${by}` : baseTag || by;
  const kind = src ? made : kindText;
  const length = thumb && seconds > 0 ? ` · ${fmtLength(seconds)}` : "";
  // A name the owner or jerv gave it stands in for the prompt or file name.
  const title = mark?.name || a.title;
  const role = mark?.role === "final" ? " · final" : mark?.role === "source" ? " · source" : "";
  const planned = fromPlan ? " · made for a plan" : "";
  const label = `${title} · ${kind ? `${kind} · ` : ""}${origin(a)}${planned}${length}${role}`;
  // Justified rows: a tile grows in proportion to its shape, so every tile in a row
  // shares one height and each keeps its own aspect ratio, uncropped.
  // The basis carries the 2px border too, so every picture's height comes out equal.
  const style = { flexGrow: ratio, flexBasis: `calc(${ratio} * var(--art-row-h) + 2px)` };
  const learn = (w: number, h: number) => {
    if (w > 0 && h > 0) onRatio(w / h);
  };
  const inner = thumb ? (
    <span className="art-video-thumb">
      {"img" in thumb ? (
        <img
          src={thumb.img}
          alt=""
          loading="lazy"
          style={{ aspectRatio: `${ratio}` }}
          onLoad={(e) => learn(e.currentTarget.naturalWidth, e.currentTarget.naturalHeight)}
          onError={() => setBadSrc(thumb.img)}
        />
      ) : (
        <video
          src={thumb.clip}
          poster={thumb.poster}
          muted
          playsInline
          preload="metadata"
          tabIndex={-1}
          style={{ aspectRatio: `${ratio}` }}
          onLoadedMetadata={(e) => {
            learn(e.currentTarget.videoWidth, e.currentTarget.videoHeight);
            readLength(e.currentTarget.duration);
          }}
          onError={() => setBadSrc(thumb.clip)}
        />
      )}
      <span className="art-video-play" aria-hidden="true">
        <PlaySolidIcon />
      </span>
      {seconds > 0 && <span className="art-video-length">{fmtLength(seconds)}</span>}
      <span className="art-video-title">{title}</span>
    </span>
  ) : src ? (
    <img
      src={src}
      alt=""
      loading="lazy"
      style={{ aspectRatio: `${ratio}` }}
      onLoad={(e) => {
        const { naturalWidth: w, naturalHeight: h } = e.currentTarget;
        if (w > 0 && h > 0) onRatio(w / h);
      }}
      onError={() => setSmallFailed(true)}
    />
  ) : (
    <span className={`art-card art-${a.kind}`}>
      <span className="art-card-ic" aria-hidden="true">
        <RowIcon a={a} />
      </span>
      <span className={`art-card-title${peaks ? " art-card-title-short" : ""}`}>{title}</span>
      {peaks && <Waveform peaks={peaks} />}
      <span className="art-card-kind">{kindText}</span>
    </span>
  );
  // What the owner sent wears a person mark on every kind (owner, 2026-12-15: "a little
  // emoji of a generic person … to signify it's mine", picked over a "yours" pill for its
  // width). A glyph card's sits top-right, clear of its glyph; a picture's and a video's
  // top-left, clear of a caption or a length.
  const end = !src && !thumb ? " art-tile-tag-end" : "";
  const tagEl = mine ? (
    <span className={`art-tile-tag art-tile-mark${end}`}>
      <PersonSolidIcon size={12} />
    </span>
  ) : tagText ? (
    <span className={`art-tile-tag${end}`}>{tagText}</span>
  ) : null;
  // A final's star (amber) or a source's diamond (violet): top-right on a picture, under the
  // length on a video, and at the foot of a glyph card, whose top-right holds the person mark.
  const where = thumb ? " art-tile-star-video" : !src ? " art-tile-star-card" : "";
  const marks = (
    <>
      {src && !thumb && mark?.name && <span className="art-tile-name">{mark.name}</span>}
      {mark?.role === "final" && (
        <span className={`art-tile-star${where}`} aria-hidden="true">
          ★
        </span>
      )}
      {mark?.role === "source" && (
        <span className={`art-tile-star art-tile-source${where}`} aria-hidden="true">
          ◆
        </span>
      )}
      {mark?.kept && (
        <span className={`art-tile-kept${src && !thumb ? "" : " art-tile-kept-card"}`}>
          <span className="ico-inline">
            <PinIcon />
          </span>
          Kept
        </span>
      )}
    </>
  );
  const cls = `art-tile${mine ? " art-tile-mine" : ""}`;
  const hold = useHold(onHold ? () => onHold(a) : undefined);
  // A file the panel can't show opens in a new tab, as its chat chip does; a PDF opens in
  // the panel's own viewer.
  if (a.kind === "file" && !("view" in a) && !isPdf(a)) {
    return (
      <a
        ref={setTileEl}
        className={cls}
        style={style}
        aria-label={label}
        href={chatAttachmentUrl(a.attachmentId)}
        target="_blank"
        rel="noreferrer"
        {...hold}
      >
        {inner}
        {tagEl}
        {marks}
      </a>
    );
  }
  return (
    <button
      type="button"
      ref={setTileEl}
      className={cls}
      style={style}
      aria-label={label}
      {...hold}
      onClick={() => onTap(a)}
    >
      {inner}
      {tagEl}
      {marks}
    </button>
  );
}

const HOLD_MS = 500;
// A finger that drifts this far is scrolling the shelf, not holding a tile.
const HOLD_SLOP_PX = 10;

/** A long press on a tile, as the launcher's tiles read one (owner 2026-12-16: "long
 * press of an artifact should pull up a menu"); a right-click or the keyboard's menu key
 * opens the same menu. The menu opens while the finger is still down, so the click its
 * lift makes (on the tile, or on the sheet's scrim now under it) is swallowed, and only
 * that one: Escape, Back and the next tap close the sheet as usual. */
function useHold(onHold: (() => void) | undefined): {
  onPointerDown?: (e: PointerEvent) => void;
  onPointerMove?: (e: PointerEvent) => void;
  onPointerUp?: () => void;
  onPointerCancel?: () => void;
  onContextMenu?: (e: MouseEvent) => void;
} {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const press = useRef<{ id: number; x: number; y: number; fired: boolean } | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  if (!onHold) return {};
  const stop = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };
  const fire = () => {
    stop();
    const p = press.current;
    if (p) {
      p.fired = true;
      // The lift may land on the sheet, never reaching this tile's own handlers.
      swallowLift(p.id, () => {
        if (press.current === p) press.current = null;
      });
    }
    try {
      navigator.vibrate?.(10);
    } catch {
      // a WebView without the permission: the menu is the cue on its own
    }
    onHold();
  };
  return {
    onPointerDown: (e) => {
      if (e.isPrimary === false) return;
      stop();
      press.current = null;
      if (e.button !== 0) return;
      press.current = { id: e.pointerId, x: e.clientX, y: e.clientY, fired: false };
      timer.current = setTimeout(fire, HOLD_MS);
    },
    onPointerMove: (e) => {
      const p = press.current;
      if (!p || p.id !== e.pointerId || p.fired) return;
      if (Math.hypot(e.clientX - p.x, e.clientY - p.y) > HOLD_SLOP_PX) {
        stop();
        press.current = null;
      }
    },
    onPointerUp: () => {
      stop();
      press.current = null;
    },
    onPointerCancel: () => {
      stop();
      press.current = null;
    },
    onContextMenu: (e) => {
      e.preventDefault();
      // Android's own long-press arrives here mid-hold: the hold opens the menu once.
      if (press.current?.fired) return;
      if (timer.current) fire();
      else onHold();
    },
  };
}

/** Eat the one click that the held pointer's lift makes, wherever it lands. */
function swallowLift(pointerId: number, onLift: () => void): void {
  const eat = (e: Event) => {
    e.preventDefault();
    e.stopPropagation();
    done();
  };
  const lifted = (e: Event) => {
    if ((e as globalThis.PointerEvent).pointerId !== pointerId) return;
    window.removeEventListener("pointerup", lifted, true);
    window.removeEventListener("pointercancel", lifted, true);
    onLift();
    // The click, if the browser makes one, follows the lift at once.
    setTimeout(done, 400);
  };
  const done = () => {
    window.removeEventListener("click", eat, true);
    window.removeEventListener("pointerup", lifted, true);
    window.removeEventListener("pointercancel", lifted, true);
  };
  window.addEventListener("click", eat, true);
  // A lift the page never hears of must not leave a later tap eaten.
  setTimeout(done, 15_000);
  window.addEventListener("pointerup", lifted, true);
  window.addEventListener("pointercancel", lifted, true);
}

const KIND_LABEL: Record<Artifact["kind"], string> = {
  image: "crops",
  audio: "audio",
  video: "video",
  report: "report",
  document: "doc",
  plan: "plan",
  file: "file",
};
