// Helpers that run beside jerv (docs/plans/JERV_HELPERS_PLAN.md H2): while a chat turn's
// helpers work, each shows as a compact lane (label, glyph, the newest line of its work, a
// step bar) instead of the full accordion, so jerv's own stream stays the thing you read. A
// tap opens that helper's own chat (owner 2026-12-19: "the clicking of them brings to that
// entire chat view"), back returning here; with no chat to open it shows the accordion. Semantic color only, as the fan:
// steel running, green done, rose failed (DESIGN.md "Sub-agent spawning surfaces"); the role
// mark is the one exception, helper violet and builder amber (BUILDER_AGENTS_PLAN B3, mock 1).

import { useMemo, useState } from "react";
import type { ReactNode } from "react";
import { DeskSheet, isDesk, usePadFiles } from "./PadFiles";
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
    const name = t.arg.replace(/^pad:/, "").replace(/^desk:/, "desk/");
    if (!name.startsWith("desk/")) continue;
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

/** The crew's Desk button and its sheet, shown once anything is on the desk. */
function DeskButton({
  chatId,
  crew,
  moved,
}: {
  chatId: string;
  crew: readonly SubagentChild[];
  moved: number;
}): ReactNode {
  const children = crew;
  const stamp = deskStamp(children) + moved;
  const [files, reread] = usePadFiles(chatId, true, stamp);
  const [open, setOpen] = useState(false);
  const labels = useMemo(() => new Map(children.map((c) => [c.childId, c.label])), [children]);
  const desk = files.filter((f) => isDesk(f.name));
  // An open sheet stays while it is read, even once its last file is deleted from it.
  if (desk.length === 0 && !open) return null;
  return (
    <div className="fb-hl-head">
      <button
        type="button"
        className="fb-hl-desk"
        onClick={() => setOpen(true)}
        aria-label={`Desk, ${desk.length} file${desk.length === 1 ? "" : "s"}`}
      >
        <span className="fb-hl-desk-ic" aria-hidden="true">
          ▤
        </span>{" "}
        Desk · {desk.length}
      </button>
      {open && (
        <DeskSheet
          sessionId={chatId}
          files={files}
          labels={labels}
          stamp={stamp}
          onChanged={reread}
          onClose={() => setOpen(false)}
        />
      )}
    </div>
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
}: {
  fan: Fan;
  callId: string;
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
      className="fb-hsm"
      onClick={() => {
        const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        document
          .getElementById(lanesAnchor(callId))
          ?.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "nearest" });
      }}
      aria-label={`${head}, ${ended} of ${n} done. ${allEnded ? "Show them below" : "Show their live work below"}`}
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
        {allEnded ? "Below ↓" : "Live below ↓"}
      </span>
    </button>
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
  /** jerv's chat, whose pad holds the desk the crew shares; absent, no Desk button. */
  chatId?: string | undefined;
  /** How many of jerv's own pad and desk calls this turn has settled: the desk is read
   * again when jerv shares, hands over or deletes a file, not only when a helper stashes. */
  deskMoved?: number | undefined;
}): ReactNode {
  const [open, setOpen] = useState(false);
  const children = fan.children;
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
  return (
    <section className="fb-hl" id={anchor} aria-label="Helpers">
      {chatId && <DeskButton chatId={chatId} crew={children} moved={deskMoved} />}
      <output className="fb-hl-sr">
        {live > 0
          ? `${live} helper${live === 1 ? "" : "s"} running`
          : `${children.length} helpers finished`}
      </output>
      <div className="fb-hl-lanes">
        {children.map((c) => {
          const builder = isBuilder(c);
          const file = laneFile(c);
          const kind = builder ? "builder" : "helper";
          const state = c.status === "running" ? c.phase || "running" : c.status;
          return (
            <button
              key={c.childId}
              type="button"
              className={`fb-hl-lane ${c.status}${builder ? " bld" : ""}`}
              onClick={() => (onOpen ? onOpen(c.childId) : setOpen(true))}
              aria-label={`${c.label}, ${kind}, ${state}${file ? `, on ${file}` : ""}. ${onOpen ? "Open its chat" : "Show details"}`}
            >
              <span className="fb-hl-top">
                {glyph(c)}
                <span className="fb-hl-nm">{c.label}</span>
              </span>
              <span className={`fb-hl-role${builder ? " b" : ""}`} aria-hidden="true">
                {kind}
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
            </button>
          );
        })}
      </div>
    </section>
  );
}
