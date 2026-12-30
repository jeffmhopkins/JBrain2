// What the Artifacts dock lists (the left-swipe panel that replaced Proposals, owner
// 2026-12-14): the things a conversation MADE or was GIVEN, folded out of the transcript
// the chat already holds. Pure, so it is derived on every render from `fb.messages` and
// can never disagree with the conversation — a turn that streams a new image grows the
// dock in the same frame, and reopening a chat rebuilds it from the stored transcript with
// no store of its own to fall out of step.

import type { TranscriptMessage } from "./transcript";
import type { ChatAttachment, ViewPayload } from "./types";
import { prettyName } from "./watchWords";

export type ArtifactKind = "image" | "audio" | "video" | "report" | "document" | "plan" | "file";

export type Artifact =
  // A still the chat shows: jerv's render/edit/canvas/rendered page, or an owner upload.
  | {
      key: string;
      kind: "image";
      /** `web` is a file jerv kept with `save_file`: a chat attachment it didn't make. */
      origin: "made" | "upload" | "web";
      title: string;
      /** Generated image id, or chat-attachment id — `src` builds the URL. */
      imageId?: string;
      /** What made a still that isn't a plain render — a rendered page, a canvas — so a
       * captioned page reads apart from the picture it was laid over. */
      made?: string;
      /** The still's own shape, when the payload says it: the tile holds it before the
       * picture loads, so the column doesn't reflow under a lazy image. */
      width?: number;
      height?: number;
      attachmentId?: string;
      /** The plan whose step made it (`plan:<id>`), so the plan's tile lists its work. */
      plan?: string;
      /** The crew member that made it, for a thing folded in from a helper or builder. */
      by?: string;
      /** A run's read-only copy of one of its task's attachments. */
      fromTask?: boolean;
    }
  // A view the dock re-renders through the tool-view registry when tapped: a music track
  // (its own player), a rendered video, a research report, a video analysis, a set of crops.
  // `mine`: the view stands for a file the owner sent — an analysis of their own upload,
  // which absorbs the bare upload's tile — so it keeps the upload's "yours" mark.
  | {
      key: string;
      kind: ArtifactKind;
      origin: "made";
      title: string;
      view: ViewPayload;
      /** What made it when it isn't a plain view: a widget's newest picture. */
      made?: string;
      mine?: boolean;
      plan?: string;
      by?: string;
    }
  // A file on the box by its chat-attachment id: an owner upload, a file jerv saved from the
  // web, or a PDF jerv made (`made`). The panel plays it, shows it, or opens a PDF in its viewer.
  | {
      key: string;
      kind: "audio" | "video" | "file";
      origin: "upload" | "web" | "made";
      title: string;
      attachmentId: string;
      plan?: string;
      by?: string;
      mediaType: string;
      /** The file's size, when the upload said it: an audio tile skips a waveform too
       * big to decode before fetching it. */
      sizeBytes?: number;
      /** A run's read-only copy of one of its task's attachments. */
      fromTask?: boolean;
    };

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0);

function firstLine(text: string, max = 80): string {
  const line = text.split("\n")[0]?.trim() ?? "";
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

const IMAGE_ORIGIN: Record<string, string> = {
  canvas: "Canvas",
  html: "Rendered page",
  ffmpeg: "Video frame",
  web_fetch: "Image from the web",
  compare: "Side-by-side",
  jstream: "From JStream",
  jcontrol: "From JControl",
  desktop: "From Jerv's desktop",
};

// The tile's tag for a still that is more than a picture: a page laid out over one (a
// caption, a stat panel) looks like its source photo in a thumbnail without it.
const IMAGE_TAG: Record<string, string> = { html: "page", canvas: "canvas" };

const PLAN_HEADING = /^\s*#{1,6}\s+(.*)$/m;

function planTitle(d: Record<string, unknown>): string {
  const heading = str(d.body).match(PLAN_HEADING)?.[1] ?? "";
  return firstLine(str(d.title)) || firstLine(heading) || "Plan";
}

/** A plan's tasks done of all, from the plan write the chat holds (sub-tasks count apart
 * from their parent, as the card ticks them); null for a Markdown plan from before tasks. */
export function planProgress(a: Artifact): { done: number; total: number } | null {
  if (!("view" in a) || a.view.view !== "plan_card" || !Array.isArray(a.view.data.tasks))
    return null;
  let done = 0;
  let total = 0;
  const count = (t: unknown) => {
    if (!t || typeof t !== "object") return;
    const status = (t as { status?: unknown }).status;
    total += 1;
    if (status === "done" || status === "skipped") done += 1;
  };
  for (const t of a.view.data.tasks as unknown[]) {
    const subs = (t as { subtasks?: unknown })?.subtasks;
    if (Array.isArray(subs) && subs.length > 0) subs.forEach(count);
    else count(t);
  }
  return { done, total };
}

/** The plan a turn worked, as `plan:<id>`: the last plan its tools wrote that was past its
 * draft. A plan's step always writes it (a task ticked, a note, a progress line), so what
 * that turn made was made for the plan; a draft turn does no work, and a turn that wrote
 * no plan made nothing for one, however long a plan stays open around it. */
function turnPlan(views: readonly ViewPayload[]): string | undefined {
  for (let j = views.length - 1; j >= 0; j--) {
    const v = views[j];
    if (v?.view !== "plan_card") continue;
    const id = str(v.data.plan_id);
    if (id && str(v.data.status) !== "not_approved") return `plan:${id}`;
  }
  return undefined;
}

/** One tile per recording, however many lines it holds (owner 2026-12-17: "grouped into one
 * icon"): one line reads as its words, several lead with the count. The backend's
 * `_narration_title` folds the same. */
function narrationTitle(lines: unknown[]): string {
  const first = lines[0];
  const text = str(first && typeof first === "object" ? (first as { text?: unknown }).text : "");
  if (lines.length === 1) return firstLine(text) || "Narration";
  const head = `${lines.length} narration lines`;
  return firstLine(text.trim() ? `${head} · ${text.trim()}` : head);
}

function fromView(v: ViewPayload): Artifact | null {
  const d = v.data;
  switch (v.view) {
    case "generated_image": {
      const id = str(d.image_id);
      if (!id) return null;
      const title =
        firstLine(str(d.prompt)) ||
        IMAGE_ORIGIN[str(d.provenance)] ||
        (d.kind === "edit" ? "Edited image" : "Image");
      const made = IMAGE_TAG[str(d.provenance)];
      return {
        key: `img:${id}`,
        kind: "image",
        origin: "made",
        title,
        imageId: id,
        ...(made ? { made } : {}),
        ...(num(d.width) && num(d.height) ? { width: num(d.width), height: num(d.height) } : {}),
      };
    }
    case "generated_music": {
      const id = str(d.music_id);
      if (!id) return null;
      return {
        key: `music:${id}`,
        kind: "audio",
        origin: "made",
        title: firstLine(str(d.prompt)) || "Music track",
        view: v,
      };
    }
    case "narration_lines": {
      const id = str(d.manifest_id);
      const lines = Array.isArray(d.lines) ? d.lines : [];
      if (!id || lines.length === 0) return null;
      return {
        key: `narr:${id}`,
        kind: "audio",
        origin: "made",
        title: narrationTitle(lines),
        view: v,
      };
    }
    case "generated_video": {
      const id = str(d.video_id);
      if (!id) return null;
      return {
        key: `genvideo:${id}`,
        kind: "video",
        origin: "made",
        title: firstLine(str(d.title)) || "Video",
        view: v,
      };
    }
    case "deep_research_report": {
      const report = str(d.report_md);
      if (!report) return null;
      // No id rides the payload; the question plus the report's length tells two runs of
      // the same question apart while one report re-shown stays one row.
      const q = firstLine(str(d.question));
      const key = `report:${q}:${report.length}`;
      return { key, kind: "report", origin: "made", title: q || "Research report", view: v };
    }
    case "markdown_document": {
      if (!str(d.markdown)) return null;
      const full = str(d.title).trim();
      // Keyed by the whole title (the shown one is cut at 80): jerv revises a document by
      // writing it again under the same title, and the shelf keeps the newest version.
      return {
        key: `doc:${full}`,
        kind: "document",
        origin: "made",
        title: firstLine(full) || "Document",
        view: v,
      };
    }
    case "video_analysis": {
      const id = str(d.attachment_id) || str(d.youtube_id) || str(d.stream_url);
      if (!id) return null;
      return {
        key: `video:${id}`,
        kind: "video",
        origin: "made",
        title: firstLine(str(d.filename)) || "Video analysis",
        view: v,
      };
    }
    case "plan_card": {
      const id = str(d.plan_id);
      if (!id) return null;
      return { key: `plan:${id}`, kind: "plan", origin: "made", title: planTitle(d), view: v };
    }
    case "saved_file": {
      // jerv's save_file: a chat attachment, keyed as an upload is, but not the owner's.
      const id = str(d.attachment_id);
      if (!id) return null;
      const file = { id, filename: str(d.filename), media_type: str(d.media_type) };
      return fromUpload({ ...file, size_bytes: num(d.size_bytes) }, "web");
    }
    case "pdf_document": {
      // make_pdf's file: a chat attachment, keyed as an upload is, but jerv's making.
      const id = str(d.attachment_id);
      if (!id) return null;
      return {
        key: `att:${id}`,
        kind: "file",
        origin: "made",
        title: firstLine(str(d.title)) || str(d.filename) || "PDF",
        attachmentId: id,
        mediaType: "application/pdf",
        ...(num(d.size_bytes) ? { sizeBytes: num(d.size_bytes) } : {}),
      };
    }
    case "widget_card": {
      // One item per widget, whatever number of runs drew it: keyed by the widget, so the
      // newest card stands for them all, and its tile and its open card show the widget's
      // newest picture (chat_widgets.last_image_id, through the card store), not the run's.
      // Not a chat attachment, so it is never one of a widget's `files`.
      const id = str(d.widget_id);
      if (!id) return null;
      return {
        key: `widget:${id}`,
        kind: "image",
        origin: "made",
        title: str(d.title) || prettyName(str(d.name)),
        made: "widget",
        view: v,
      };
    }
    case "image_set": {
      const id = str(d.source_id);
      const crops = Array.isArray(d.crops) ? d.crops.length : 0;
      if (!id || crops === 0) return null;
      return {
        key: `crops:${id}:${str(d.label)}`,
        kind: "image",
        origin: "made",
        title: `${crops} crop${crops === 1 ? "" : "s"} · ${str(d.label) || "regions"}`,
        view: v,
      };
    }
    default:
      return null;
  }
}

function fromUpload(
  a: {
    id: string;
    filename: string;
    media_type: string;
    size_bytes?: number;
    from_task?: boolean;
  },
  origin: "upload" | "web" = "upload",
): Artifact {
  const title = a.filename || "Attachment";
  const task = a.from_task ? { fromTask: true } : {};
  if (a.media_type.startsWith("image/"))
    return { key: `att:${a.id}`, kind: "image", origin, title, attachmentId: a.id, ...task };
  const kind = a.media_type.startsWith("audio/")
    ? "audio"
    : a.media_type.startsWith("video/")
      ? "video"
      : "file";
  return {
    key: `att:${a.id}`,
    kind,
    origin,
    title,
    attachmentId: a.id,
    mediaType: a.media_type,
    ...(num(a.size_bytes) ? { sizeBytes: num(a.size_bytes) } : {}),
    ...task,
  };
}

/** Every artifact in the conversation, newest first, each once. A canvas re-shown after
 * an edit, a track shown again, or the same upload's later analysis keep only their
 * newest appearance — the dock is a shelf of things, not a log of mentions. */
export function collectArtifacts(messages: readonly TranscriptMessage[]): Artifact[] {
  const seen = new Set<string>();
  const out: Artifact[] = [];
  // The plan each made thing was made for: the earliest plan step that showed it. The walk
  // runs newest first, so an older plan step overwrites a newer one, and a later turn that
  // shows it again (a canvas re-shown by an unrelated turn, or by another plan) can't move it.
  const planOf = new Map<string, string>();
  const add = (a: Artifact | null, plan?: string) => {
    if (!a) return;
    if (plan && a.kind !== "plan") planOf.set(a.key, plan);
    if (seen.has(a.key)) return;
    seen.add(a.key);
    out.push(a);
  };
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (!m) continue;
    const plan = turnPlan(m.views);
    for (let j = m.views.length - 1; j >= 0; j--) {
      const v = m.views[j];
      if (v) add(fromView(v), plan);
    }
    const atts = m.attachments ?? [];
    for (let j = atts.length - 1; j >= 0; j--) {
      const a = atts[j];
      if (a) add(fromUpload(a));
    }
  }
  // An uploaded video and the analysis jerv ran on it are one thing to the owner: the
  // analysis card plays the video and says what's in it, so the bare upload row goes.
  const uploads = new Set(out.flatMap((a) => (a.origin === "upload" ? [a.attachmentId] : [])));
  return out.flatMap((a): Artifact[] => {
    if (a.origin === "upload" && a.kind === "video" && seen.has(`video:${a.attachmentId}`))
      return [];
    const plan = planOf.get(a.key);
    const withPlan = plan && a.origin !== "upload" ? { ...a, plan } : a;
    if ("view" in withPlan && withPlan.view.view === "video_analysis") {
      const id = str(withPlan.view.data.attachment_id);
      if (id && uploads.has(id)) return [{ ...withPlan, mine: true }];
    }
    return [withPlan];
  });
}

/** The files the owner shelved since the chat's last turn, ahead of everything the transcript
 * holds (newest first, as the shelf reads). Once a turn holds one, the fold lists it instead. */
export function withShelved(
  artifacts: readonly Artifact[],
  pending: readonly ChatAttachment[],
): Artifact[] {
  const held = new Set(artifacts.map((a) => a.key));
  const waiting = [...pending]
    .reverse()
    .map((a) => fromUpload(a))
    .filter((a) => !held.has(a.key));
  return waiting.length ? [...waiting, ...artifacts] : [...artifacts];
}

/** A PDF on the box, which the panel opens in its own viewer rather than leaving the app. */
export function isPdf(a: Artifact): boolean {
  return pdfAttachment(a) !== null;
}

/** The chat-attachment id of a PDF on the shelf, or null for anything else. */
export function pdfAttachment(a: Artifact): string | null {
  return "mediaType" in a && a.mediaType === "application/pdf" ? a.attachmentId : null;
}

/** What a plan's steps made, in the shelf's order. */
export function planWork(artifacts: readonly Artifact[], planKey: string): Artifact[] {
  return artifacts.filter((a) => "plan" in a && a.plan === planKey);
}

/** The owner sent this: an upload, or the analysis that stands in for one. */
export function isMine(a: Artifact): boolean {
  // A task's copy came in through the shelf as an upload does, but the owner didn't send it.
  if ("fromTask" in a && a.fromTask) return false;
  return a.origin === "upload" || ("mine" in a && a.mine === true);
}

/** Whether `a` passes the shelf's search and its Finals / Sources filter. The filter is the set
 * of roles toggled on, so Finals and Sources together show both; empty shows everything. Every
 * word of the query must be in its title, its name or its note, as jerv's `find_artifacts`
 * matches. */
export function shelfMatch(
  a: Artifact,
  label: { name: string; note: string; role: string } | undefined,
  query: string,
  roles: readonly ("final" | "source")[] = [],
): boolean {
  if (roles.length && !roles.some((r) => label?.role === r)) return false;
  const hay = `${a.title} ${label?.name ?? ""} ${label?.note ?? ""}`.toLowerCase();
  return query
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((w) => hay.includes(w));
}

/** The chat's shelf, then what its crew made that the chat doesn't already show, each marked
 * by who made it (`by`). A member's uploads are none of the crew's making, so they stay out;
 * so does its plan tie, which names a plan of the member's own session. */
export function withCrew(
  own: readonly Artifact[],
  crew: readonly { name: string; messages: readonly TranscriptMessage[] }[],
): Artifact[] {
  const seen = new Set(own.map((a) => a.key));
  const out = [...own];
  for (const member of crew) {
    for (const a of collectArtifacts(member.messages)) {
      if (seen.has(a.key) || a.origin === "upload") continue;
      seen.add(a.key);
      const { plan: _plan, ...rest } = a;
      out.push({ ...rest, by: member.name } as Artifact);
    }
  }
  return out;
}
