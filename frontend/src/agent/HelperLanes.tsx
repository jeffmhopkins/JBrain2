// Helpers that run beside jerv (docs/plans/JERV_HELPERS_PLAN.md H2): while a chat turn's
// helpers work, each hangs off jerv's card as a hook line (owner's pick A of
// docs/mocks/helper-hooks/: glyph, label, role, state, the newest line of its work, and a short
// step underline while it works) instead of the full accordion, so jerv's own stream stays the
// thing you read; the desk files each one holds or read hook in under it. A tap opens that
// helper's own chat (owner 2026-12-19: "the clicking of them brings to that entire chat view"),
// back returning here; with no chat to open it shows the accordion. Semantic color only, as the
// fan: steel running, green done, rose failed (DESIGN.md "Sub-agent spawning surfaces"); the
// role mark is the one exception, helper violet and builder amber (BUILDER_AGENTS_PLAN B3).

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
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
    const s = (c.summary ?? "").replace(/\s+/g, " ").trim();
    return s.slice(0, LINE_MAX) || c.phase;
  }
  if (c.activity) return c.activity;
  const trace = c.liveTrace ?? [];
  const last = trace.at(-1);
  if (c.liveText?.trim()) return tail(c.liveText);
  if (last?.kind === "tool") {
    const word = TOOL_WORD[last.name] ?? last.name;
    return last.arg ? `${word} · ${last.arg}` : word;
  }
  if (last?.kind === "reasoning") return tail(last.text);
  return c.phase || "queued";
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

/** Where each desk file shows (owner 2026-12-24, pick A of `docs/mocks/helper-hooks/`, files
 * "tabbed over to the helper it was shared to"): under the helper that owns it, which is the one
 * that saved it or was handed it; a file jerv or the owner shared, under each helper that read
 * it; one nobody has read yet, on jerv's own line after the crew. Each list is newest first. */
export function deskPlaces(
  files: readonly PadFile[],
  crew: readonly SubagentChild[],
): { byChild: Map<string, PadFile[]>; loose: PadFile[] } {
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
  // ISO stamps from one clock sort as text; the pad lists by name.
  const newest = files
    .filter((f) => isDesk(f.name))
    .sort((x, y) => y.updated_at.localeCompare(x.updated_at) || x.name.localeCompare(y.name));
  for (const f of newest) {
    const owner = f.author?.split(":", 2)[1];
    const under = owner && ids.has(owner) ? [owner] : (readers.get(f.name) ?? []);
    if (under.length === 0) loose.push(f);
    for (const id of under) byChild.set(id, [...(byChild.get(id) ?? []), f]);
  }
  return { byChild, loose };
}

// A helper's own hook shows this many of its files; the rest are one tap away in the sheet.
const FILES_SHOWN = 2;

/** One desk file on its hook: its name, who it came from when that is not the helper above,
 * and its age; a tap reads it in the Desk sheet. */
function DeskFile({
  f,
  from,
  onOpen,
}: {
  f: PadFile;
  from: string;
  onOpen: (name: string) => void;
}): ReactNode {
  const name = f.name.slice(DESK.length);
  const age = shortAgo(f.updated_at);
  return (
    <button
      type="button"
      className="fb-hl-fl"
      onClick={() => onOpen(f.name)}
      aria-label={`${name}${from ? `, from ${from}` : ""}, ${age}. Read it`}
    >
      <span className="fb-hl-hook" aria-hidden="true" />
      <span className="fb-hl-fl-ic" aria-hidden="true">
        ▤
      </span>
      <span className="fb-hl-fl-nm">{name}</span>
      <span className="fb-hl-fl-by" aria-hidden="true">
        {from && `from ${from} · `}
        {age}
      </span>
    </button>
  );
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
      onClick={() => {
        const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        document
          .getElementById(lanesAnchor(callId))
          ?.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "nearest" });
      }}
      aria-label={`${head}, ${ended} of ${n} done. ${pinned ? "Show their live work" : allEnded ? "Show them below" : "Show their live work below"}`}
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
        {pinned ? "Live above ↑" : allEnded ? "Below ↓" : "Live below ↓"}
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
    const lanes = document.getElementById(lanesAnchor(c.callId));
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
  // A file's age ("4m") goes stale once the turn stops repainting, so it re-renders each minute.
  const [, setMinute] = useState(0);
  const deskCount = files.filter((f) => isDesk(f.name)).length;
  useEffect(() => {
    if (deskCount === 0 || open) return;
    const id = window.setInterval(() => setMinute((m) => m + 1), 60_000);
    return () => window.clearInterval(id);
  }, [deskCount, open]);
  const labels = useMemo(() => new Map(children.map((c) => [c.childId, c.label])), [children]);
  const { byChild, loose } = useMemo(() => deskPlaces(files, children), [files, children]);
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
  return (
    <section className="fb-hl" id={anchor} aria-label="Helpers">
      <output className="fb-hl-sr">
        {live > 0
          ? `${live} helper${live === 1 ? "" : "s"} running`
          : `${children.length} helpers finished`}
      </output>
      <div className="fb-hl-lanes">
        {children.map((c) => {
          const builder = isBuilder(c);
          const file = laneFile(c);
          const kind = builder ? "builder" : c.persona === "reviewer" ? "reviewer" : "helper";
          const state = c.status === "running" ? c.phase || "running" : c.status;
          const mine = byChild.get(c.childId) ?? [];
          const more = mine.length - FILES_SHOWN;
          return (
            <div key={c.childId} className="fb-hl-item">
              <button
                type="button"
                className={`fb-hl-lane ${c.status}${builder ? " bld" : ""}`}
                onClick={() => (onOpen ? onOpen(c.childId) : setOpen(true))}
                aria-label={`${c.label}, ${kind}, ${state}${file ? `, on ${file}` : ""}. ${onOpen ? "Open its chat" : "Show details"}`}
              >
                <span className="fb-hl-hook" aria-hidden="true" />
                <span className="fb-hl-body">
                  <span className="fb-hl-top">
                    {glyph(c)}
                    <span className="fb-hl-nm">{c.label}</span>
                    <span className={`fb-hl-role${builder ? " b" : ""}`} aria-hidden="true">
                      {kind}
                    </span>
                    <span className="fb-hl-st" aria-hidden="true">
                      {c.status === "running" ? "working" : c.status}
                    </span>
                  </span>
                  {file && (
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
                  {mine.slice(0, FILES_SHOWN).map((f) => (
                    <DeskFile
                      key={f.name}
                      f={f}
                      from={f.author?.split(":", 2)[1] === c.childId ? "" : who(f.author, labels)}
                      onOpen={setSheet}
                    />
                  ))}
                  {more > 0 && (
                    <button
                      type="button"
                      className="fb-hl-fl-more"
                      onClick={() => setSheet(null)}
                      aria-label={`${more} more of ${c.label}'s files. Open the desk`}
                    >
                      +{more} more ›
                    </button>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
      {/* jerv's own line: the files no helper holds or read yet, and always the way to the
          whole desk once anything is on it. */}
      {deskCount > 0 && (
        <div className="fb-hl-desk">
          <span className="fb-hl-hook" aria-hidden="true" />
          {first && (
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
              </span>
            </>
          )}
          <button
            type="button"
            className="fb-hl-desk-all"
            onClick={() => setSheet(null)}
            aria-label={
              first
                ? `${rest > 0 ? `+${rest} more, ` : ""}desk of ${deskCount} file${deskCount === 1 ? "" : "s"}. Open the desk`
                : `Desk, ${deskCount} file${deskCount === 1 ? "" : "s"}. Open the desk`
            }
          >
            {first ? (rest > 0 ? `+${rest} ›` : "›") : `Desk · ${deskCount} ›`}
          </button>
        </div>
      )}
      {chatId && sheet !== undefined && (
        <DeskSheet
          sessionId={chatId}
          files={files}
          labels={labels}
          stamp={stamp}
          initial={sheet}
          onChanged={reread}
          onClose={() => setSheet(undefined)}
        />
      )}
    </section>
  );
}
