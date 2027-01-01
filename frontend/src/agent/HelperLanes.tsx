// Helpers that run beside jerv (docs/plans/JERV_HELPERS_PLAN.md H2): while a chat turn's
// helpers work, each branches off one rail down from jerv's card (owner 2026-12-29, pick B of
// docs/mocks/helper-rail/, after pick A's separate hooks read as loose pieces with three
// builders: glyph, label, role, state, the newest line of its work, and a short step underline
// while it works) instead of the full accordion, so jerv's own stream stays the thing you read.
// Each helper's newest desk file branches off it, the rest a tap away; the rail ends on jerv's
// own desk line, and a tap on the rail folds the whole tree to one line. A tap on a helper opens
// its own chat (owner 2026-12-19: "the clicking of them brings to that entire chat view"), back
// returning here; with no chat to open it shows the accordion. Semantic color only, as the
// fan: steel running, green done, rose failed (DESIGN.md "Sub-agent spawning surfaces"); the
// role mark is the one exception, helper violet and builder amber (BUILDER_AGENTS_PLAN B3).

import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import type { ReactNode } from "react";
import type { PadFile } from "../api/client";
import { DESK, DeskSheet, isDesk, savedBy, usePadFiles } from "./PadFiles";
import { SubagentFan } from "./SubagentFan";
import type { SubagentFan as Fan, SubagentChild, ToolActivity } from "./transcript";

// A step bar needs a denominator the child never reports; this is the default research
// child's step cap (backend agent/tree.py CHILD_MAX_STEPS), so the bar reads "how far into
// its budget", and a child that ends early simply jumps to full.
const STEP_CAP = 42;
// A builder's default step cap (backend agent/crewroles.py BUILDER, at no effort named; medium
// and high give it more, which the fan event does not carry): its bar fills against its own
// budget rather than a helper's.
const BUILDER_STEP_CAP = 112;
const LINE_MAX = 140;
// How far the tray's grab bar must travel before a press counts as a drag, not a tap.
const DRAG_PX = 12;

const TOOL_WORD: Record<string, string> = {
  web_search: "Searching",
  web_fetch: "Reading",
  news: "Checking news",
  current_time: "Checking the time",
  // The crew talking: what it asked or shared, and what jerv told it.
  ask_jerv: "Asked jerv",
  report_progress: "Shared",
  tell_helper: "Told a helper",
  message_helper: "jerv says",
  // The desk (BUILDER_AGENTS_PLAN B1): what it read there, and what it stashed.
  pad_read: "Reading the desk",
  pad_write: "Stashed",
  // What a builder makes (BUILDER_AGENTS_PLAN B3).
  pad_edit: "Editing",
  canvas: "Rendering a page",
  write_document: "Writing",
  make_pdf: "Making a PDF",
  image_search: "Finding photos",
  fetch_image: "Keeping a photo",
  save_file: "Keeping a file",
  // What a reviewer (or a builder) looks at.
  view_images: "Looking",
  analyze_image: "Looking",
  // Working the plan jerv gave it.
  work_step: "Working its plan",
};

export function isBuilder(c: SubagentChild): boolean {
  return c.persona === "builder";
}

const MAKES = new Set(["pad_write", "pad_edit"]);

/** The desk file a builder last wrote, as the lane names it ("desk/ebikes.html"), or "". */
export function laneFile(c: SubagentChild): string {
  if (!isBuilder(c)) return "";
  const trace = c.liveTrace ?? [];
  for (let i = trace.length - 1; i >= 0; i -= 1) {
    const t = trace[i];
    if (t?.kind !== "tool" || !t.ok) continue;
    const name = stepFile(t.arg);
    if (!name) continue;
    // A file it deleted since is no longer the one it is on.
    if (t.name === "pad_delete") return "";
    if (MAKES.has(t.name)) return name;
  }
  return "";
}

/** The newest thing a helper did, as one plain line: what its running tool reports (a
 * render waiting its turn or rendering), else its last tool call, else the tail of its
 * thinking or answer, else its phase. */
export function laneLine(c: SubagentChild): string {
  if (c.status !== "running") {
    const s = plain(c.summary ?? "");
    return s.slice(0, LINE_MAX) || c.phase;
  }
  if (c.activity) return c.activity;
  if (isQueued(c)) return "Waiting to start";
  const trace = c.liveTrace ?? [];
  const last = trace.at(-1);
  if (c.liveText?.trim()) return tail(plain(c.liveText));
  if (last?.kind === "tool") {
    const word = TOOL_WORD[last.name] ?? last.name;
    return last.arg ? `${word} · ${last.arg}` : word;
  }
  if (last?.kind === "reasoning") return tail(last.text);
  return c.phase || "queued";
}

/** A helper's own words as one plain line: its summary and stream are markdown, and a lane
 * line is too short for the marks to mean anything, so they read as stray `**` and backticks. */
export function plain(text: string): string {
  return (
    text
      .replace(/\*\*|`/g, "")
      // Only paired emphasis, so a file like __init__.py keeps its name.
      .replace(/(^|[\s(])__([^\s_](?:[^_]*[^\s_])?)__(?=[\s,;:!?)]|\.(?:\s|$)|$)/g, "$1$2")
      .replace(/^#{1,6}\s+/gm, "")
      .replace(/\bpad:(desk\/)/g, "$1")
      .replace(/\s+/g, " ")
      .trim()
  );
}

/** Started by jerv but not yet running: the crew runs a few at a time, and the rest wait for
 * a slot (backend agent/spawn.py flips a child off "queued" only once it really starts). No
 * phase at all reads the same, as the accordion reads it (SubagentFan). */
export function isQueued(c: SubagentChild): boolean {
  // Anything it has streamed means it started, whichever event reached us first.
  return (
    c.status === "running" &&
    (!c.phase || c.phase === "queued") &&
    !c.step &&
    !c.liveTrace?.length &&
    !c.liveText?.trim() &&
    !c.activity
  );
}

function tail(text: string): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > LINE_MAX ? `…${flat.slice(-LINE_MAX)}` : flat;
}

function glyph(c: SubagentChild): ReactNode {
  if (c.status === "done")
    return (
      <span className="fb-hl-g done" aria-hidden="true">
        ✓
      </span>
    );
  if (c.status === "failed")
    return (
      <span className="fb-hl-g bad" aria-hidden="true">
        ✕
      </span>
    );
  if (isQueued(c)) return <span className="fb-hl-g wait" aria-hidden="true" />;
  return (
    <span className="fb-hl-g live" aria-hidden="true">
      <i />
      <i />
      <i />
    </span>
  );
}

function progress(c: SubagentChild): number {
  if (c.status !== "running") return 100;
  const cap = isBuilder(c) ? BUILDER_STEP_CAP : STEP_CAP;
  return Math.min(95, Math.round(((c.step ?? 0) / cap) * 100));
}

// The spawn's result line when it started helpers instead of blocking on them (backend
// agent/spawn.py `_start_helpers`); a blocking fan's line counts "agents" instead. Lanes
// show only while the turn streams: on settle the `subagent_synthesis` roster card takes
// over, as it does for a blocking fan, so a finished and a reopened chat read the same.
const CREW_BRIEF = /^\d+ helpers? started$/;

/** True when this call's fan is a crew running beside jerv, as opposed to a fan jerv
 * blocked on (which keeps the accordion). */
export function isCrewFan(t: ToolActivity): boolean {
  return Boolean(t.fan) && CREW_BRIEF.test(t.result ?? "");
}

/** How many desk saves the crew has made so far: the desk is read again when it moves. */
function deskStamp(children: readonly SubagentChild[]): number {
  let n = 0;
  for (const c of children) {
    if (c.status !== "running") n += 1;
    for (const t of c.liveTrace ?? []) if (t.kind === "tool" && t.name === "pad_write") n += 1;
  }
  return n;
}

/** Who a desk file came from, in a word: jerv, "You", or the helper by its label. */
function who(author: string | undefined, labels: ReadonlyMap<string, string>): string {
  if (author === "owner") return "You";
  return savedBy(author, labels).replace(/^(shared )?by /, "");
}

/** A file's age in the row's few characters: "now", "4m", "2h", "3d". */
export function shortAgo(iso: string, now: number = Date.now()): string {
  const mins = Math.floor((now - new Date(iso).getTime()) / 60_000);
  if (!(mins >= 1)) return "now";
  if (mins < 60) return `${mins}m`;
  if (mins < 1440) return `${Math.floor(mins / 60)}h`;
  return `${Math.floor(mins / 1440)}d`;
}

/** The desk file a trace step names, as the pad lists it ("desk/x.html"), or "". */
export function stepFile(arg: string): string {
  const name = arg.replace(/^pad:/, "").replace(/^desk:/, "desk/");
  return isDesk(name) ? name : "";
}

/** Where each desk file shows (owner 2026-12-24, files "tabbed over to the helper it was shared
 * to"): under the helper that owns it, which is the one that saved it or was handed it; a file
 * jerv or the owner shared, under the one helper that read it. A file two or more read is the
 * crew's common reference, so it shows once on jerv's own line with how many read it (owner
 * 2026-12-29: the same page.html under every builder read as noise); so does one nobody has read
 * yet. Each list is newest first. */
export function deskPlaces(
  files: readonly PadFile[],
  crew: readonly SubagentChild[],
): {
  byChild: Map<string, PadFile[]>;
  loose: PadFile[];
  readBy: Map<string, number>;
} {
  const ids = new Set(crew.map((c) => c.childId));
  const readers = new Map<string, string[]>();
  for (const c of crew)
    for (const t of c.liveTrace ?? []) {
      if (t.kind !== "tool" || !t.ok || t.name !== "pad_read") continue;
      const name = stepFile(t.arg);
      const got = readers.get(name) ?? [];
      if (name && !got.includes(c.childId)) readers.set(name, [...got, c.childId]);
    }
  const byChild = new Map<string, PadFile[]>();
  const loose: PadFile[] = [];
  const readBy = new Map<string, number>();
  // ISO stamps from one clock sort as text; the pad lists by name.
  const newest = files
    .filter((f) => isDesk(f.name))
    .sort((x, y) => y.updated_at.localeCompare(x.updated_at) || x.name.localeCompare(y.name));
  for (const f of newest) {
    const owner = f.author?.split(":", 2)[1];
    const read = readers.get(f.name) ?? [];
    const under = owner && ids.has(owner) ? owner : read.length === 1 ? read[0] : undefined;
    if (under) {
      byChild.set(under, [...(byChild.get(under) ?? []), f]);
      continue;
    }
    // Another crew's file that none of this crew read (an earlier set, in this turn or one
    // before): it belongs on that crew's line, not repeated on every crew's after it (owner
    // 2027-01-01). The desk link still counts it.
    if (owner && read.length === 0) continue;
    loose.push(f);
    if (read.length > 1) readBy.set(f.name, read.length);
  }
  // A file the crew shares leads jerv's line, so its "read by N" is never behind the +N.
  loose.sort((x, y) => Number(readBy.has(y.name)) - Number(readBy.has(x.name)));
  return { byChild, loose, readBy };
}

/** One desk file on its helper's branch: its name, who it came from when that is not the
 * helper above, and its age; a tap reads it in the Desk sheet. The newest one's row also holds
 * "+N more", which opens the rest of that helper's files in place. */
function DeskFile({
  f,
  from,
  onOpen,
  more,
}: {
  f: PadFile;
  from: string;
  onOpen: (name: string) => void;
  more?: ReactNode;
}): ReactNode {
  const name = f.name.slice(DESK.length);
  const age = shortAgo(f.updated_at);
  return (
    <div className="fb-hl-fl">
      <button
        type="button"
        className="fb-hl-fl-open"
        onClick={() => onOpen(f.name)}
        aria-label={`${name}${from ? `, from ${from}` : ""}, ${age}. Read it`}
      >
        <span className="fb-hl-fl-ic" aria-hidden="true">
          ▤
        </span>
        <span className="fb-hl-fl-nm">{name}</span>
        <span className="fb-hl-fl-by" aria-hidden="true">
          {from && `from ${from} · `}
          {age}
        </span>
      </button>
      {more}
    </div>
  );
}

/** The crew in one line, for the folded tree: "3 builders · 1 working · 2 done · Desk 4". */
export function crewGist(crew: readonly SubagentChild[], deskCount: number): string {
  const n = crew.length;
  const noun = crew.every(isBuilder) ? "builder" : "helper";
  const count = (want: (c: SubagentChild) => boolean) => crew.filter(want).length;
  const parts = [
    [count((c) => c.status === "running" && !isQueued(c)), "working"],
    [count(isQueued), "waiting"],
    [count((c) => c.status === "done"), "done"],
    [count((c) => c.status === "failed"), "failed"],
  ] as const;
  const said = parts.filter(([k]) => k > 0).map(([k, w]) => `${k} ${w}`);
  const desk = deskCount > 0 ? [`Desk ${deskCount}`] : [];
  return [`${n} ${noun}${n === 1 ? "" : "s"}`, ...said, ...desk].join(" · ");
}

// Which crews' trays are slid shut, by their lanes' anchor. The tray and its start marker sit
// apart in the turn (the marker in jerv's answer, the tray under it), and a shut tray leaves
// nothing below the reply (owner 2027-01-01), so the marker is where it opens again: both read
// this one store.
const shutCrews = new Set<string>();
// How many start markers for each crew are in the answer: with none, a shut tray keeps its
// one-line gist, so it is never a dead end (a deep-research card nests its lanes with none).
const markedCrews = new Map<string, number>();
const crewListeners = new Set<() => void>();

function crewsChanged(): void {
  for (const l of crewListeners) l();
}

function subscribeCrews(l: () => void): () => void {
  crewListeners.add(l);
  return () => {
    crewListeners.delete(l);
  };
}

function setCrewShut(anchor: string, shut: boolean): void {
  if (shutCrews.has(anchor) === shut) return;
  if (shut) shutCrews.add(anchor);
  else shutCrews.delete(anchor);
  crewsChanged();
}

function useCrewShut(anchor: string): boolean {
  return useSyncExternalStore(subscribeCrews, () => shutCrews.has(anchor));
}

function useCrewMarked(anchor: string): boolean {
  return useSyncExternalStore(subscribeCrews, () => (markedCrews.get(anchor) ?? 0) > 0);
}

/** Counts this marker as a way back to its crew's tray while it is on screen. */
function useMarksCrew(anchor: string, on: boolean): void {
  useEffect(() => {
    if (!on) return;
    markedCrews.set(anchor, (markedCrews.get(anchor) ?? 0) + 1);
    crewsChanged();
    return () => {
      const n = (markedCrews.get(anchor) ?? 1) - 1;
      if (n > 0) markedCrews.set(anchor, n);
      else markedCrews.delete(anchor);
      crewsChanged();
    };
  }, [anchor, on]);
}

/** The id the lanes of one spawn call carry, so its start marker can scroll to them. */
export function lanesAnchor(callId: string): string {
  return `fb-hl-${callId}`;
}

/** Where jerv started its helpers, while they run (owner's pick A of
 * `docs/mocks/helper-start-marker/`): a one-line bar with a segment per helper, steel while
 * it works and green or rose once it ends, and *Live below ↓* to the lanes, which sit
 * under the turn. On settle the roster card takes this same spot. */
export function HelperStartMarker({
  fan,
  callId,
  pinned = false,
}: {
  fan: Fan;
  callId: string;
  /** The copy pinned over the chat's top (`PinnedHelperMarkers`): the lanes are above it. */
  pinned?: boolean | undefined;
}): ReactNode {
  const children = fan.children;
  const anchor = lanesAnchor(callId);
  const shut = useCrewShut(anchor);
  // The pinned copy shows only while this one is mounted, so only this one counts.
  useMarksCrew(anchor, !pinned && children.length > 0);
  if (children.length === 0) return null;
  const ended = children.filter((c) => c.status !== "running").length;
  const n = children.length;
  const allEnded = ended === n;
  const head =
    ended === n
      ? `${n} helper${n === 1 ? "" : "s"} finished`
      : `${n} helper${n === 1 ? "" : "s"} working`;
  return (
    <button
      type="button"
      className={`fb-hsm${pinned ? " pinned" : ""}`}
      // The copy in the answer is the one a pin looks for.
      data-hsm={pinned ? undefined : callId}
      data-hsm-lanes={pinned ? undefined : anchor}
      // Only a shut tray makes this a toggle; open, a press just scrolls to it.
      aria-expanded={shut ? false : undefined}
      onClick={() => {
        const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        const reveal = () =>
          document.getElementById(anchor)?.scrollIntoView({
            behavior: still ? "auto" : "smooth",
            block: "nearest",
          });
        if (!shut) return reveal();
        // A shut tray opens first, and the scroll waits a frame for it to have a height.
        setCrewShut(anchor, false);
        requestAnimationFrame(reveal);
      }}
      aria-label={`${head}, ${ended} of ${n} done. ${shut ? "Show the helpers" : pinned ? "Show their live work" : allEnded ? "Show them below" : "Show their live work below"}`}
    >
      <span className={`fb-hsm-dot${ended === n ? " done" : ""}`} aria-hidden="true" />
      <span className="fb-hsm-tx">
        {head}
        {ended > 0 && ended < n && <span className="fb-hsm-sub"> · {ended} done</span>}
      </span>
      <span className="fb-hsm-segs" aria-hidden="true">
        {children.map((c) => (
          <i key={c.childId} className={c.status} />
        ))}
      </span>
      <span className="fb-hsm-jump" aria-hidden="true">
        {shut
          ? pinned
            ? "Show ↑"
            : "Show ↓"
          : pinned
            ? "Live above ↑"
            : allEnded
              ? "Below ↓"
              : "Live below ↓"}
      </span>
    </button>
  );
}

/** One spawn's crew, for the pin: its fan and the call that started it. */
export interface LiveCrew {
  fan: Fan;
  callId: string;
}

/** Of the live crews, those still working whose marker and lanes have both gone above the
 * chat's top edge: the reader has scrolled past where they work. */
function crewsAbove(chat: HTMLElement, crews: readonly LiveCrew[]): string[] {
  // Measured on every transcript change, so a chat with no working crew reads no layout.
  const working = crews.filter((c) => c.fan.children.some((k) => k.status === "running"));
  if (working.length === 0) return [];
  const top = chat.getBoundingClientRect().top;
  const out: string[] = [];
  for (const c of working) {
    const marker = chat.querySelector(`[data-hsm="${CSS.escape(c.callId)}"]`);
    // No marker in the answer (a deep-research turn nests its fan instead): nothing to pin.
    if (!marker) continue;
    // A shut tray has no box to measure: only its marker counts.
    const lanes = shutCrews.has(lanesAnchor(c.callId))
      ? null
      : document.getElementById(lanesAnchor(c.callId));
    const bottom = Math.max(
      marker.getBoundingClientRect().bottom,
      lanes?.getBoundingClientRect().bottom ?? Number.NEGATIVE_INFINITY,
    );
    if (bottom <= top) out.push(c.callId);
  }
  return out;
}

/** Working helpers stay in view (owner 2026-12-21, pick B of `docs/mocks/helper-sticky/`
 * with today's bar): once a crew's start marker and lanes scroll above the chat while any
 * of its helpers works, the same marker pins over the chat's top, under the reminder strip.
 * It lets go when the reader scrolls back to them or the last helper ends, and the marker
 * in the answer is then the ordinary one again. Drawn beside the chat, not in it, since the
 * chat is shifted by part of a pixel while a reply streams. */
export function PinnedHelperMarkers({
  chat,
  crews,
}: {
  chat: HTMLElement | null;
  crews: readonly LiveCrew[];
}): ReactNode {
  const [above, setAbove] = useState<readonly string[]>([]);
  const measure = useCallback(() => {
    const next = chat ? crewsAbove(chat, crews) : [];
    setAbove((prev) =>
      prev.length === next.length && prev.every((id, i) => id === next[i]) ? prev : next,
    );
  }, [chat, crews]);
  // Each transcript change can move the marker (a reply streaming in below it) or end a helper.
  useLayoutEffect(measure);
  // The scroll listener reads the newest measure through a ref, so a streamed delta (a new
  // crews array) does not re-subscribe it.
  const latest = useRef(measure);
  latest.current = measure;
  useEffect(() => {
    if (!chat) return;
    let frame = 0;
    const onScroll = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        latest.current();
      });
    };
    chat.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      chat.removeEventListener("scroll", onScroll);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [chat]);
  const pinned = crews.filter((c) => above.includes(c.callId));
  if (pinned.length === 0) return null;
  return (
    <div className="fb-hsm-pin">
      {pinned.map((c) => (
        <HelperStartMarker key={c.callId} fan={c.fan} callId={c.callId} pinned />
      ))}
    </div>
  );
}

export function HelperLanes({
  fan,
  anchor,
  running,
  onStop,
  onOpen,
  chatId,
  deskMoved = 0,
}: {
  fan: Fan;
  /** The element id its start marker scrolls to (`lanesAnchor`). */
  anchor?: string | undefined;
  running: boolean;
  onStop?: (() => void) | undefined;
  onOpen?: ((sessionId: string) => void) | undefined;
  /** jerv's chat, whose pad holds the desk the crew shares; absent, no desk files. */
  chatId?: string | undefined;
  /** How many of jerv's own pad and desk calls this turn has settled: the desk is read
   * again when jerv shares, hands over or deletes a file, not only when a helper stashes. */
  deskMoved?: number | undefined;
}): ReactNode {
  const [open, setOpen] = useState(false);
  const children = fan.children;
  const stamp = deskStamp(children) + deskMoved;
  const [files, reread] = usePadFiles(chatId, Boolean(chatId) && children.length > 0, stamp);
  // undefined: closed; null: the sheet's list; a name: that file, read in the sheet.
  const [sheet, setSheet] = useState<string | null | undefined>(undefined);
  // The tray slid shut (owner 2026-12-29: "collapsible if I click on it"), which leaves nothing
  // under the reply; its start marker opens it again (owner 2027-01-01). Keyed by the anchor the
  // marker knows; lanes with none (a test, say) keep their own key.
  const ownKey = useId();
  const key = anchor ?? ownKey;
  const folded = useCrewShut(key);
  const marked = useCrewMarked(key);
  useEffect(() => () => setCrewShut(key, false), [key]);
  // Set by a slide and cleared when its ease ends, so only a slide eases the tray's contents
  // in, never a mount (coming back from the accordion, say).
  const [slid, setSlid] = useState(false);
  const slide = (to: boolean, byKeyboard = false) => {
    // From the keyboard the control goes with the tray, so focus moves to what opens it again.
    // A tap leaves focus alone (a tap focuses the button it lands on too, so focus alone can't
    // tell them apart): moving it would scroll the reader up to the marker.
    if (to && byKeyboard) {
      if (marked)
        document
          .querySelector<HTMLElement>(`[data-hsm-lanes="${CSS.escape(key)}"]`)
          ?.focus({ preventScroll: true });
      else refocus.current = ".fb-hl-folded";
    }
    setCrewShut(key, to);
  };
  // Opening eases the lanes in from the lip, wherever it was opened from.
  const wasShut = useRef(folded);
  useEffect(() => {
    if (wasShut.current && !folded) setSlid(true);
    wasShut.current = folded;
  }, [folded]);
  // The grab bar's press: where it started, and whether it traveled far enough to be a drag
  // (the click that follows a drag is then swallowed, so it doesn't undo the slide).
  const drag = useRef<{ y: number; dragged: boolean } | null>(null);
  // Each toggle swaps one button for another, so focus would fall to the page: the control
  // that takes its place is focused instead, named by a selector inside this section.
  const section = useRef<HTMLElement>(null);
  const refocus = useRef("");
  useEffect(() => {
    if (!refocus.current) return;
    section.current?.querySelector<HTMLElement>(refocus.current)?.focus();
    refocus.current = "";
  });
  // The helpers whose whole file list is open on their branch; the rest show their newest.
  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(() => new Set());
  const fold = (id: string) =>
    setUnfolded((was) => {
      refocus.current = `[data-fold="${CSS.escape(id)}"]`;
      const next = new Set(was);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  // A file's age ("4m") goes stale once the turn stops repainting, so it re-renders each minute.
  const [, setMinute] = useState(0);
  const deskCount = files.filter((f) => isDesk(f.name)).length;
  useEffect(() => {
    if (deskCount === 0 || open) return;
    const id = window.setInterval(() => setMinute((m) => m + 1), 60_000);
    return () => window.clearInterval(id);
  }, [deskCount, open]);
  const labels = useMemo(() => new Map(children.map((c) => [c.childId, c.label])), [children]);
  const { byChild, loose, readBy } = useMemo(() => deskPlaces(files, children), [files, children]);
  if (children.length === 0) return null;
  if (open)
    return (
      <div className="fb-hl-wrap">
        <SubagentFan fan={fan} running={running} onStop={onStop} onOpen={onOpen} />
        <button type="button" className="fb-hl-less" onClick={() => setOpen(false)}>
          Show as lanes
        </button>
      </div>
    );
  const live = children.filter((c) => c.status === "running").length;
  const first = loose[0];
  const rest = loose.length - 1;
  const gist = crewGist(children, deskCount);
  const sheetNode = chatId && sheet !== undefined && (
    <DeskSheet
      sessionId={chatId}
      files={files}
      labels={labels}
      stamp={stamp}
      initial={sheet}
      onChanged={reread}
      onClose={() => setSheet(undefined)}
    />
  );
  const status = (
    <output className="fb-hl-sr">
      {live > 0
        ? `${live} helper${live === 1 ? "" : "s"} running`
        : `${children.length} helpers finished`}
    </output>
  );
  // Shut: nothing under the reply but the anchor its marker scrolls to and the live count a
  // screen reader hears.
  if (folded && marked)
    return (
      // No landmark: an empty "Helpers" region would be a stop with nothing in it.
      <section className="fb-hl-shut" id={anchor} ref={section}>
        {status}
        {sheetNode}
      </section>
    );
  return (
    <section
      className={`fb-hl${slid ? " slid" : ""}`}
      onAnimationEnd={(e) => {
        // The lanes' own ease; a helper's dots animate forever and never end one.
        if ((e.target as Element).classList.contains("fb-hl-lanes")) setSlid(false);
      }}
      id={anchor}
      aria-label="Helpers"
      ref={section}
    >
      {status}
      {folded ? (
        <div className="fb-hl-lanes" key="folded">
          <button
            type="button"
            className="fb-hl-folded"
            aria-expanded={false}
            onClick={() => {
              refocus.current = ".fb-hl-fold";
              slide(false);
            }}
            aria-label={`${gist}. Show the helpers`}
          >
            <span className={`fb-hl-folded-dot${live > 0 ? "" : " done"}`} aria-hidden="true" />
            <span className="fb-hl-folded-tx" aria-hidden="true">
              {gist}
            </span>
            <span className="fb-hl-folded-go" aria-hidden="true">
              ›
            </span>
          </button>
        </div>
      ) : (
        <div className="fb-hl-lanes" key="lanes">
          {/* The rail itself folds the tree: a strip down its whole length, so it never needs a
            header of its own. */}
          <button
            type="button"
            className="fb-hl-fold"
            aria-expanded
            onClick={(e) => slide(true, e.detail === 0)}
            aria-label={`Hide the helpers: ${gist}`}
          />
          {children.map((c) => {
            const builder = isBuilder(c);
            const file = laneFile(c);
            const kind = builder ? "builder" : c.persona === "reviewer" ? "reviewer" : "helper";
            const waiting = isQueued(c);
            const state = waiting
              ? "waiting"
              : c.status === "running"
                ? c.phase || "running"
                : c.status;
            const mine = byChild.get(c.childId) ?? [];
            const more = mine.length - 1;
            const showAll = more > 0 && unfolded.has(c.childId);
            const fromOf = (f: PadFile) =>
              f.author?.split(":", 2)[1] === c.childId ? "" : who(f.author, labels);
            return (
              <div key={c.childId} className="fb-hl-item">
                <button
                  type="button"
                  className={`fb-hl-lane ${c.status}${waiting ? " wait" : ""}${builder ? " bld" : ""}`}
                  onClick={() => (onOpen ? onOpen(c.childId) : setOpen(true))}
                  aria-label={`${c.label}, ${kind}, ${state}${file ? `, on ${file}` : ""}. ${onOpen ? "Open its chat" : "Show details"}`}
                >
                  <span className="fb-hl-body">
                    <span className="fb-hl-top">
                      {glyph(c)}
                      <span className="fb-hl-nm">{c.label}</span>
                      <span className={`fb-hl-role${builder ? " b" : ""}`} aria-hidden="true">
                        {kind}
                      </span>
                      <span className="fb-hl-st" aria-hidden="true">
                        {waiting ? "waiting" : c.status === "running" ? "working" : c.status}
                      </span>
                    </span>
                    {/* Named here only until its own row below shows it. */}
                    {file && !mine.some((f) => f.name === file) && (
                      <span className="fb-hl-file" aria-hidden="true">
                        {file}
                      </span>
                    )}
                    <span className="fb-hl-tx">{laneLine(c)}</span>
                    <span className="fb-hl-pr" aria-hidden="true">
                      <i style={{ width: `${progress(c)}%` }} />
                    </span>
                  </span>
                </button>
                {mine.length > 0 && (
                  <div className="fb-hl-files">
                    {(showAll ? mine : mine.slice(0, 1)).map((f, i) => (
                      <DeskFile
                        key={f.name}
                        f={f}
                        from={fromOf(f)}
                        onOpen={setSheet}
                        more={
                          i === 0 &&
                          more > 0 &&
                          !showAll && (
                            <button
                              type="button"
                              className="fb-hl-fl-more"
                              aria-expanded={false}
                              data-fold={c.childId}
                              onClick={() => fold(c.childId)}
                              aria-label={`${more} more of ${c.label}'s files. Show them`}
                            >
                              +{more} more ›
                            </button>
                          )
                        }
                      />
                    ))}
                    {showAll && (
                      <div className="fb-hl-fl">
                        <button
                          type="button"
                          className="fb-hl-fl-more"
                          aria-expanded
                          data-fold={c.childId}
                          onClick={() => fold(c.childId)}
                          aria-label={`Show only ${c.label}'s newest file`}
                        >
                          Show less ‹
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
          {/* jerv's own line, where the rail ends: the files no one helper holds, and always the
            way to the whole desk once anything is on it. */}
          {deskCount > 0 && (
            <div className="fb-hl-desk">
              {first ? (
                <>
                  <span className="fb-hl-desk-w">{who(first.author, labels)} shared</span>
                  <button
                    type="button"
                    className="fb-hl-desk-nm"
                    onClick={() => setSheet(first.name)}
                    aria-label={`${first.name.slice(DESK.length)}, shared by ${who(first.author, labels)}, ${shortAgo(first.updated_at)}. Read it`}
                  >
                    <span>{first.name.slice(DESK.length)}</span>
                  </button>
                  <span className="fb-hl-desk-by" aria-hidden="true">
                    · {shortAgo(first.updated_at)}
                    {readBy.has(first.name) && ` · read by ${readBy.get(first.name)}`}
                  </span>
                </>
              ) : (
                <span className="fb-hl-desk-w" aria-hidden="true">
                  <span className="fb-hl-fl-ic">▤</span> Desk
                </span>
              )}
              <button
                type="button"
                className="fb-hl-desk-all"
                onClick={() => setSheet(null)}
                aria-label={`${first && rest > 0 ? `+${rest} more, ` : ""}desk of ${deskCount} file${deskCount === 1 ? "" : "s"}. Open the desk`}
              >
                {first
                  ? `${rest > 0 ? `+${rest} · ` : ""}Desk · ${deskCount} ›`
                  : `${deskCount} file${deskCount === 1 ? "" : "s"} ›`}
              </button>
            </div>
          )}
        </div>
      )}
      {/* The tray's grab bar (owner 2027-01-01: "more like a slidable tray"): a tap or a drag
        up slides it shut. Pointer-only: the fold strip does the same from the keyboard and a
        screen reader, so a second control saying it again would only be noise there. */}
      {!folded && (
        <button
          type="button"
          className="fb-hl-handle"
          tabIndex={-1}
          aria-hidden="true"
          onPointerDown={(e) => {
            if (!e.isPrimary || e.button !== 0) return;
            drag.current = { y: e.clientY, dragged: false };
            e.currentTarget.setPointerCapture?.(e.pointerId);
          }}
          onPointerUp={(e) => {
            const d = drag.current;
            if (!d) return;
            const dy = e.clientY - d.y;
            if (Math.abs(dy) < DRAG_PX) return;
            // Down is a drag that goes nowhere: the tray is already open.
            d.dragged = true;
            if (dy < 0) slide(true);
          }}
          onPointerCancel={() => {
            drag.current = null;
          }}
          onClick={() => {
            // A touch that moved sends no click on some phones, so the next press starts fresh
            // in onPointerDown either way.
            const dragged = drag.current?.dragged;
            drag.current = null;
            if (!dragged) slide(true);
          }}
        >
          <i />
        </button>
      )}
      {sheetNode}
    </section>
  );
}
