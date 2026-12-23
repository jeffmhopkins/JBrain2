// Shared pads in the app (docs/archive/SHARED_PADS_PLAN.md S3, binding mock docs/mocks/shared-pads/):
// a chat's Shared pads section in its Settings tab, the All pads sheet with one pad's Text,
// History and Chats, the receipt card a pad change leaves in the chat, and the lines the
// Context sheet adds for what pads cost a turn.
//
// SAFETY: pad text is the model's and the web's, so it reaches the DOM only as text (React
// text nodes and the numbered listing PadFiles uses), never as markup.

import { type ReactNode, useCallback, useEffect, useState } from "react";
import {
  ApiError,
  type ChatSharedPads,
  type SharedPad,
  type SharedPadChat,
  type SharedPadMark,
  type SharedPadMode,
  type SharedPadText,
  type SharedPadVersion,
  api,
} from "../api/client";
import { PickOne } from "../components/PickOne";
import { Sheet } from "../components/Sheet";
import { Listing } from "./PadFiles";
import { SettingRow, SettingSheet } from "./SettingRow";

// The pad store's own limits (backend models/shared_pads.py MAX_PADS, MAX_TOP_LINES).
const MAX_PADS = 12;
const MAX_TOP_LINES = 40;
const DEFAULT_TOP_LINES = 3;

export const MODES: { key: SharedPadMode; label: string }[] = [
  { key: "off", label: "Off" },
  { key: "read", label: "Read" },
  { key: "edit", label: "Edit" },
];

const DAY = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const TIME = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

export function fmtSize(bytes: number): string {
  return bytes < 1000 ? `${bytes} B` : `${(bytes / 1000).toFixed(1)} KB`;
}

/** About how many tokens some text costs a turn: four characters a token, as the brief counts. */
export function aboutTokens(chars: number): number {
  return Math.max(1, Math.round(chars / 4));
}

/** "2 min ago", "Today 10:44", "Dec 19": how long since a change, in the mock's words. */
export function ago(iso: string, now: Date = new Date()): string {
  const at = new Date(iso);
  const mins = Math.floor((now.getTime() - at.getTime()) / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  if (at.toDateString() === now.toDateString()) return `Today ${TIME.format(at)}`;
  return DAY.format(at);
}

/** Who made a change: the owner, a chat by its title, or a chat since deleted. */
export function writerName(writer: string, title: string | undefined): string {
  if (writer === "owner") return "You";
  return title || "A deleted chat";
}

function failure(err: unknown): string {
  if (err instanceof ApiError) return err.message || "The box refused that.";
  return "The box didn't answer. Try again.";
}

export function Initial({
  name,
  mode = "edit",
}: { name: string; mode?: SharedPadMode }): ReactNode {
  return (
    <span className={`spad-initial ${mode}`} aria-hidden="true">
      {name.charAt(0).toUpperCase()}
    </span>
  );
}

function Switch({
  label,
  on,
  onChange,
  disabled = false,
}: {
  label: string;
  on: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
}): ReactNode {
  return (
    <button
      type="button"
      role="switch"
      aria-label={label}
      aria-checked={on}
      disabled={disabled}
      className={`settings-switch${on ? " on" : ""}`}
      onClick={() => onChange(!on)}
    >
      <span className="knob" />
    </button>
  );
}

// ---- The chat's Settings tab ------------------------------------------------------------

/** A chat's Shared pads section: off by default; on, each pad is Off, Read or Edit here. */
export function SharedPadsSection({
  sessionId,
  publicLink,
  load = api.chatSharedPads,
}: {
  sessionId: string;
  /** A chat with a public link can't use pads; the server refuses the switch too. */
  publicLink: boolean;
  load?: (sessionId: string) => Promise<ChatSharedPads>;
}): ReactNode {
  const [st, setSt] = useState<ChatSharedPads | null>(null);
  const [error, setError] = useState("");
  const [allPads, setAllPads] = useState(false);
  const [open, setOpen] = useState(false);
  // One change at a time: answers that came back out of order could show a stale mode.
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: tick re-reads after All pads
  useEffect(() => {
    let live = true;
    load(sessionId).then(
      (got) => {
        if (live) setSt(got);
      },
      () => {
        if (live) setSt(null);
      },
    );
    return () => {
      live = false;
    };
  }, [load, sessionId, tick]);

  if (st === null) return null;
  const act = (make: () => Promise<ChatSharedPads>) => {
    if (busy) return;
    setError("");
    setBusy(true);
    make()
      .then(setSt, (e: unknown) => setError(failure(e)))
      .finally(() => setBusy(false));
  };
  const count = st.pads.length;
  const using = st.pads.filter((p) => p.mode !== "off").length;
  return (
    <>
      <SettingRow
        title="Shared pads"
        value={st.on ? `On · ${using} in use` : "Off"}
        changed={st.on}
        onOpen={() => setOpen(true)}
      />
      {open && (
        <SettingSheet
          title="Shared pads"
          hint="Pads are notes that outlast a chat: running lists, decisions, project state. Jerv gets a short list of the pads it may use each turn, not their text, and reads a pad when it needs to. A pad made later starts Off here."
          onClose={() => setOpen(false)}
        >
          <div className="cp-group">
            <div className="settings-switch-row cp-switch">
              <span className="settings-meta">
                <b>Use shared pads in this chat</b>
                <br />
                {st.on
                  ? "On. Jerv sees each pad's name and reads the ones set below."
                  : publicLink
                    ? "Off. A chat with a public link can't use pads."
                    : `Off. This chat can't see or change any of your ${count} ${count === 1 ? "pad" : "pads"}.`}
              </span>
              <Switch
                label="Use shared pads in this chat"
                on={st.on}
                disabled={busy || (publicLink && !st.on)}
                onChange={(on) => act(() => api.switchChatSharedPads(sessionId, on))}
              />
            </div>
            {st.on &&
              st.pads.map((p) => (
                <div key={p.id} className="spad-mode-row">
                  <Initial name={p.name} mode={p.mode} />
                  <span className="cp-meta">
                    <b>{p.name}</b>
                    <small>
                      {fmtSize(p.size)}
                      {p.top_lines ? " · loads its top" : ""}
                    </small>
                  </span>
                  <PickOne
                    label={`${p.name} in this chat`}
                    className="spad-pick"
                    options={MODES.map((m) => ({ ...m, disabled: busy }))}
                    value={p.mode}
                    onPick={(mode) => act(() => api.setChatSharedPad(sessionId, p.id, mode))}
                  />
                </div>
              ))}
            <div className="cp-row">
              <span className="cp-meta">
                <b>All pads</b>
                <small>Open, edit, see history</small>
              </span>
              <button type="button" className="plan-mini" onClick={() => setAllPads(true)}>
                Open
              </button>
            </div>
          </div>
          {error && <p className="pc-error">{error}</p>}
        </SettingSheet>
      )}
      {allPads && (
        <SharedPadsSheet
          onClose={() => {
            setAllPads(false);
            setTick((t) => t + 1);
          }}
        />
      )}
    </>
  );
}

// ---- The All pads sheet -----------------------------------------------------------------

/** Every pad, and one pad opened; `padId` opens straight to that pad (a receipt's View). */
export function SharedPadsSheet({
  padId,
  task = false,
  onClose,
}: {
  padId?: string | undefined;
  /** `padId` is a scheduled task's own pad: no chat holds it, so it has no Chats tab. */
  task?: boolean;
  onClose: () => void;
}): ReactNode {
  const [open, setOpen] = useState<string | null>(padId ?? null);
  const [title, setTitle] = useState("Shared pads");
  return (
    <Sheet title={open ? title : "Shared pads"} onClose={onClose}>
      <div className="spad-sheet">
        {open ? (
          <PadView
            padId={open}
            task={task}
            onTitle={setTitle}
            onBack={padId ? undefined : () => setOpen(null)}
            onGone={() => (padId ? onClose() : setOpen(null))}
          />
        ) : (
          <PadList onOpen={setOpen} />
        )}
      </div>
    </Sheet>
  );
}

function PadList({ onOpen }: { onOpen: (id: string) => void }): ReactNode {
  const [pads, setPads] = useState<SharedPad[] | null>(null);
  const [gone, setGone] = useState<SharedPad[] | null>(null);
  const [making, setMaking] = useState(false);
  const [name, setName] = useState("");
  const [error, setError] = useState("");

  const reload = useCallback(() => {
    api.sharedPads().then(setPads, (e: unknown) => setError(failure(e)));
  }, []);
  useEffect(() => reload(), [reload]);

  const make = () => {
    const wanted = name.trim();
    if (!wanted) return;
    setError("");
    api.createSharedPad(wanted).then(
      (made) => {
        setMaking(false);
        setName("");
        onOpen(made.id);
      },
      (e: unknown) => setError(failure(e)),
    );
  };
  const showGone = () => {
    api.sharedPads(true).then(setGone, (e: unknown) => setError(failure(e)));
  };
  const bringBack = (id: string) => {
    api.undeleteSharedPad(id).then(
      () => {
        setGone((g) => g?.filter((p) => p.id !== id) ?? null);
        reload();
      },
      (e: unknown) => setError(failure(e)),
    );
  };

  if (pads === null) return error ? <p className="pc-error">{error}</p> : null;
  return (
    <>
      <p className="spad-count">
        {pads.length} of {MAX_PADS}
      </p>
      {pads.length === 0 ? (
        <p className="spad-empty">
          No pads yet. Make one here, or Jerv makes one when it needs to.
        </p>
      ) : (
        <ul className="spad-list">
          {pads.map((p) => (
            <li key={p.id}>
              <button type="button" className="spad-row" onClick={() => onOpen(p.id)}>
                <Initial name={p.name} />
                <span className="spad-row-meta">
                  <b>{p.name}</b>
                  <small>
                    {fmtSize(p.size)} ·{" "}
                    {p.chats === 0 ? "no chats" : `${p.chats} ${p.chats === 1 ? "chat" : "chats"}`}
                    {p.top_lines ? " · loads its top" : ""}
                  </small>
                  <small>
                    Edited {ago(p.updated_at)}{" "}
                    {p.last_writer === "owner"
                      ? "by you"
                      : `in ${writerName(p.last_writer, p.last_writer_title)}`}
                  </small>
                </span>
                <span className="spad-chev" aria-hidden="true">
                  ›
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {making ? (
        <div className="spad-new">
          <input
            aria-label="New pad name"
            value={name}
            maxLength={48}
            placeholder="Name"
            // biome-ignore lint/a11y/noAutofocus: the owner just tapped New pad to type here
            autoFocus
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") make();
              if (e.key === "Escape") setMaking(false);
            }}
          />
          <button type="button" className="plan-mini" onClick={make}>
            Make
          </button>
        </div>
      ) : (
        pads.length < MAX_PADS && (
          <button type="button" className="plan-mini spad-wide" onClick={() => setMaking(true)}>
            + New pad
          </button>
        )
      )}
      {error && <p className="pc-error">{error}</p>}
      <p className="spad-note">
        Up to {MAX_PADS} pads of 64 KB each. Deleting a pad keeps it in Recently deleted for 30
        days.
      </p>
      {gone === null ? (
        <button type="button" className="plan-mini spad-wide" onClick={showGone}>
          Recently deleted
        </button>
      ) : (
        <>
          <p className="spad-sec">Recently deleted</p>
          {gone.length === 0 ? (
            <p className="spad-empty">Nothing deleted in the last 30 days.</p>
          ) : (
            <ul className="spad-list">
              {gone.map((p) => (
                <li key={p.id} className="spad-row">
                  <Initial name={p.name} />
                  <span className="spad-row-meta">
                    <b>{p.name}</b>
                    <small>
                      {fmtSize(p.size)} · deleted {p.deleted_at ? ago(p.deleted_at) : ""}
                    </small>
                  </span>
                  <button type="button" className="plan-mini" onClick={() => bringBack(p.id)}>
                    Bring back
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </>
  );
}

// ---- One pad ----------------------------------------------------------------------------

type Tab = "text" | "history" | "chats";

function PadView({
  padId,
  task,
  onTitle,
  onBack,
  onGone,
}: {
  padId: string;
  task: boolean;
  onTitle: (title: string) => void;
  onBack?: (() => void) | undefined;
  onGone: () => void;
}): ReactNode {
  const [pad, setPad] = useState<SharedPad | null>(null);
  const [tab, setTab] = useState<Tab>("text");
  const [versions, setVersions] = useState<SharedPadVersion[]>([]);
  const [chats, setChats] = useState<SharedPadChat[]>([]);
  const [error, setError] = useState("");
  const [stamp, setStamp] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: stamp re-reads after a change
  useEffect(() => {
    let live = true;
    // The list route is the one that carries a pad's facts; one pad is one row of it.
    Promise.all([
      api.sharedPads(false, task),
      api.sharedPadVersions(padId),
      task ? Promise.resolve([]) : api.sharedPadChats(padId),
    ]).then(
      ([all, kept, held]) => {
        if (!live) return;
        const found = all.find((p) => p.id === padId) ?? null;
        setPad(found);
        setVersions(kept);
        setChats(held);
        if (found) onTitle(found.name);
        else setError("This pad was deleted.");
      },
      (e: unknown) => {
        if (live) setError(failure(e));
      },
    );
    return () => {
      live = false;
    };
  }, [padId, task, stamp]);

  const changed = () => setStamp((s) => s + 1);
  if (pad === null) return error ? <p className="pc-error">{error}</p> : null;
  return (
    <div className="spad-pad">
      <div className="spad-pad-head">
        {onBack && (
          <button type="button" className="plan-mini" onClick={onBack}>
            ‹ All pads
          </button>
        )}
        <span className="spad-version">v{pad.version}</span>
      </div>
      <div className="seg-row spad-tabs" role="tablist" aria-label="Pad">
        {(
          [
            ["text", "Text", null],
            ["history", "History", versions.length],
            ...(task ? [] : ([["chats", "Chats", chats.length]] as const)),
          ] as const
        ).map(([key, label, n]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={`seg${tab === key ? " seg-on" : ""}`}
            onClick={() => setTab(key)}
          >
            {label}
            {n !== null && <small>{n}</small>}
          </button>
        ))}
      </div>
      {tab === "text" && <TextTab pad={pad} stamp={stamp} onChanged={changed} onGone={onGone} />}
      {tab === "history" && <HistoryTab pad={pad} versions={versions} onChanged={changed} />}
      {tab === "chats" && <ChatsTab chats={chats} />}
    </div>
  );
}

/** The characters a top of `lines` lines loads, as the turn's brief counts them. */
export function topChars(content: string, lines: number): number {
  return content.split("\n").slice(0, lines).join("\n").length;
}

/** The pad's lines in runs: a marked span is one run, fenced with where it came from. */
export function runs(
  content: string,
  marks: readonly SharedPadMark[],
): { from: number; lines: string[]; mark: SharedPadMark | null }[] {
  const lines = content === "" ? [] : content.replace(/\n$/, "").split("\n");
  const out: { from: number; lines: string[]; mark: SharedPadMark | null }[] = [];
  let n = 1;
  while (n <= lines.length) {
    const mark = marks.find((m) => m.from <= n && n <= m.to) ?? null;
    const end = mark ? Math.min(mark.to, lines.length) : nextMark(marks, n, lines.length);
    out.push({ from: n, lines: lines.slice(n - 1, end), mark });
    n = end + 1;
  }
  return out;
}

function nextMark(marks: readonly SharedPadMark[], after: number, last: number): number {
  const starts = marks.map((m) => m.from).filter((f) => f > after);
  return starts.length ? Math.min(Math.min(...starts) - 1, last) : last;
}

function markDay(at: string): string {
  const d = new Date(at);
  return Number.isNaN(d.getTime()) ? at : DAY.format(d);
}

function TextTab({
  pad,
  stamp,
  onChanged,
  onGone,
}: {
  pad: SharedPad;
  stamp: number;
  onChanged: () => void;
  onGone: () => void;
}): ReactNode {
  const [text, setText] = useState<SharedPadText | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [armed, setArmed] = useState(false);
  const [error, setError] = useState("");

  // biome-ignore lint/correctness/useExhaustiveDependencies: stamp re-reads after a change
  useEffect(() => {
    let live = true;
    api.readSharedPad(pad.id).then(
      (t) => {
        if (live) setText(t);
      },
      (e: unknown) => {
        if (live) setError(failure(e));
      },
    );
    return () => {
      live = false;
    };
  }, [pad.id, stamp]);

  const act = (p: Promise<unknown>, after?: () => void) => {
    setError("");
    p.then(
      () => {
        after?.();
        onChanged();
      },
      (e: unknown) => setError(failure(e)),
    );
  };

  if (text === null) return error ? <p className="pc-error">{error}</p> : null;
  const top = pad.top_lines;
  return (
    <>
      {editing !== null ? (
        <div className="spad-edit">
          <textarea
            aria-label={`Edit ${pad.name}`}
            value={editing}
            onChange={(e) => setEditing(e.target.value)}
            spellCheck={false}
          />
          <div className="spad-actions">
            <button
              type="button"
              className="plan-mini"
              onClick={() =>
                act(api.writeSharedPad(pad.id, editing, text.version), () => setEditing(null))
              }
            >
              Save
            </button>
            <button type="button" className="plan-mini" onClick={() => setEditing(null)}>
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <div className="spad-text">
          {text.content === "" && <p className="spad-empty">This pad is empty.</p>}
          {runs(text.content, text.marks).map((run) => (
            <div
              key={run.from}
              className={run.mark ? "spad-marked" : undefined}
              aria-label={run.mark ? "From outside the chat" : undefined}
            >
              {run.mark && (
                <div className="spad-mark-head">
                  <span>From outside · {markDay(run.mark.at)}</span>
                  <button
                    type="button"
                    className="spad-link"
                    onClick={() => act(api.clearSharedPadMark(pad.id, run.from, text.version))}
                  >
                    Clear mark
                  </button>
                </div>
              )}
              {run.lines.map((line, i) => (
                <div
                  // Lines are positional: the same text may repeat, its place never does.
                  // biome-ignore lint/suspicious/noArrayIndexKey: a line is its position
                  key={i}
                  className={`spad-line${run.from + i <= top ? " top" : ""}`}
                >
                  {line || " "}
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
      {error && <p className="pc-error">{error}</p>}
      {editing === null && (
        <div className="spad-actions">
          <button type="button" className="plan-mini" onClick={() => setEditing(text.content)}>
            Edit
          </button>
          {renaming === null ? (
            <button type="button" className="plan-mini" onClick={() => setRenaming(pad.name)}>
              Rename
            </button>
          ) : (
            <span className="spad-new">
              <input
                aria-label="Pad name"
                value={renaming}
                maxLength={48}
                onChange={(e) => setRenaming(e.target.value)}
              />
              <button
                type="button"
                className="plan-mini"
                onClick={() =>
                  act(api.changeSharedPad(pad.id, { name: renaming.trim() }), () =>
                    setRenaming(null),
                  )
                }
              >
                Save
              </button>
            </span>
          )}
          {/* A task's own pad goes with its task; its switch, on the Edit task page, is the off. */}
          {pad.task_id === null && (
            <button
              type="button"
              className={`plan-mini spad-delete${armed ? " armed" : ""}`}
              onClick={() => {
                if (!armed) {
                  setArmed(true);
                  return;
                }
                api.deleteSharedPad(pad.id).then(onGone, (e: unknown) => setError(failure(e)));
              }}
            >
              {armed ? "Delete pad?" : "Delete"}
            </button>
          )}
        </div>
      )}
      <div className="spad-group">
        <div className="settings-switch-row spad-switch-row">
          <span className="settings-meta">
            <b>Load the top into chats</b>
            <br />
            {top
              ? `The first ${top} ${top === 1 ? "line" : "lines"}, about ${aboutTokens(topChars(text.content, top))} tokens in every chat that may use it`
              : "Off. Chats see its name and read it when they need to."}
          </span>
          <Switch
            label="Load the top into chats"
            on={top > 0}
            onChange={(on) =>
              act(api.changeSharedPad(pad.id, { top_lines: on ? DEFAULT_TOP_LINES : 0 }))
            }
          />
        </div>
        {top > 0 && (
          <div className="spad-crow">
            <span className="spad-row-meta">
              <b>Lines in the top</b>
            </span>
            <button
              type="button"
              className="plan-mini"
              aria-label="One line fewer"
              disabled={top <= 1}
              onClick={() => act(api.changeSharedPad(pad.id, { top_lines: top - 1 }))}
            >
              −
            </button>
            <span className="spad-val">{top}</span>
            <button
              type="button"
              className="plan-mini"
              aria-label="One line more"
              disabled={top >= MAX_TOP_LINES}
              onClick={() => act(api.changeSharedPad(pad.id, { top_lines: top + 1 }))}
            >
              +
            </button>
          </div>
        )}
      </div>
    </>
  );
}

function HistoryTab({
  pad,
  versions,
  onChanged,
}: {
  pad: SharedPad;
  versions: SharedPadVersion[];
  onChanged: () => void;
}): ReactNode {
  const [picked, setPicked] = useState<number | null>(null);
  const [diff, setDiff] = useState<SharedPadText | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    setDiff(null);
    setError("");
    if (picked === null) return;
    let live = true;
    // The first kept version has no version before it to compare with: show its text.
    const before = versions.some((v) => v.version === picked - 1);
    const read = before
      ? api.readSharedPad(pad.id, picked, picked - 1)
      : api.readSharedPad(pad.id, picked);
    read.then(
      (d) => {
        if (live) setDiff(d);
      },
      (e: unknown) => {
        if (live) setError(failure(e));
      },
    );
    return () => {
      live = false;
    };
  }, [pad.id, picked, versions]);

  return (
    <>
      <ul className="spad-list">
        {versions.map((v) => (
          <li key={v.version} className={`spad-ver${picked === v.version ? " on" : ""}`}>
            <button type="button" className="spad-row" onClick={() => setPicked(v.version)}>
              <span className="spad-vnum">v{v.version}</span>
              <span className="spad-row-meta">
                <b>{writerName(v.writer, v.writer_title)}</b>
                <small>
                  {ago(v.created_at)}
                  {v.note ? ` · ${v.note}` : ` · ${v.kind}`}
                  {v.marked ? " · marked from outside" : ""}
                </small>
              </span>
            </button>
            {picked === v.version && v.version !== pad.version && (
              <button
                type="button"
                className="plan-mini"
                onClick={() => {
                  setError("");
                  api.restoreSharedPad(pad.id, v.version).then(
                    () => {
                      setPicked(null);
                      onChanged();
                    },
                    (e: unknown) => setError(failure(e)),
                  );
                }}
              >
                Restore
              </button>
            )}
          </li>
        ))}
      </ul>
      {error && <p className="pc-error">{error}</p>}
      {diff &&
        (diff.diff_from == null ? (
          <Listing code={diff.content} lang="text" />
        ) : diff.content === "" ? (
          <p className="spad-empty">v{picked} left the text as it was.</p>
        ) : (
          <Listing code={diff.content} lang="diff" />
        ))}
      <p className="spad-note">
        Kept: the last 50 versions of each pad, for 90 days. Every change is a version, stamped with
        the chat or with you. Restoring makes a new version, so nothing is lost. Undo on a chat's
        receipt takes back only that edit, so other chats' later changes stay.
      </p>
    </>
  );
}

function ChatsTab({ chats }: { chats: SharedPadChat[] }): ReactNode {
  if (chats.length === 0) {
    return (
      <p className="spad-empty">
        No chat may use this pad. Turn it on in a chat's Settings tab, under Shared pads.
      </p>
    );
  }
  return (
    <ul className="spad-list">
      {chats.map((c) => (
        <li key={c.id} className="spad-row">
          <span className="spad-row-meta">
            <b>{c.title || "Untitled chat"}</b>
            <small>
              {c.mode === "edit" ? "Edit" : "Read"}
              {c.on ? "" : " · shared pads off in that chat"}
            </small>
          </span>
        </li>
      ))}
    </ul>
  );
}

// ---- The receipt card -------------------------------------------------------------------

/** A pad change in the chat: what changed, the version, Open and Undo. Open reads the pad,
 * where it is renamed too; a pad Jerv just made (its first version) is undone by deleting it,
 * which Recently deleted keeps. One word for both, because "Rename" on a just-made pad hid that
 * it opened the pad at all (owner, 2026-12-23). */
export function SharedPadReceipt({ data }: { data: Record<string, unknown> }): ReactNode {
  const padId = typeof data.pad_id === "string" ? data.pad_id : "";
  const name = typeof data.name === "string" ? data.name : "a pad";
  const version = typeof data.version === "number" ? data.version : 0;
  const what = typeof data.what === "string" ? data.what : "Changed";
  const detail = typeof data.detail === "string" ? data.detail : "";
  const marked = data.marked === true;
  const made = version === 1;
  const undoable = data.undo !== false && version >= 1;
  const [viewing, setViewing] = useState(false);
  const [undone, setUndone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sub = [detail, marked ? "marked as from outside" : "", `v${version}`]
    .filter(Boolean)
    .join(" · ");
  const undo = () => {
    if (busy) return;
    setError("");
    setBusy(true);
    const done = made
      ? api.deleteSharedPad(padId).then(() => "Deleted. Recently deleted keeps it for 30 days.")
      : api.undoSharedPad(padId, version).then((p) => `Undone as v${p.version}`);
    done.then(setUndone, (e: unknown) => setError(failure(e))).finally(() => setBusy(false));
  };
  return (
    <div className="spad-receipt">
      <Initial name={name} />
      <span className="spad-row-meta">
        <b>
          {what} {name}
        </b>
        <small>{undone ?? sub}</small>
        {error && <small className="pc-error">{error}</small>}
      </span>
      {padId && !undone && (
        <button type="button" className="plan-mini" onClick={() => setViewing(true)}>
          Open
        </button>
      )}
      {padId && undoable && undone === null && (
        <button type="button" className="plan-mini" disabled={busy} onClick={undo}>
          Undo
        </button>
      )}
      {viewing && <SharedPadsSheet padId={padId} onClose={() => setViewing(false)} />}
    </div>
  );
}

// ---- The Artifacts tab's shelf ----------------------------------------------------------

/** The shared pads this chat may use, on the chat's Artifacts tab, so a pad it made or reads
 * is a tap away rather than three sheets deep in Settings (owner, 2026-12-23). A pad that is
 * Off here, or every pad while the chat's switch is off, isn't this chat's and stays out. */
export function SharedPadShelf({
  sessionId,
  shown,
  stamp,
  onCount,
  load = api.chatSharedPads,
}: {
  sessionId: string | undefined;
  shown: boolean;
  /** Re-read when it moves: a turn that made or changed a pad. */
  stamp: number;
  /** How many rows it shows, for the panel's empty line. */
  onCount?: ((n: number) => void) | undefined;
  load?: (sessionId: string) => Promise<ChatSharedPads>;
}): ReactNode {
  const [st, setSt] = useState<ChatSharedPads | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: stamp and tick only trigger a re-read
  useEffect(() => {
    if (!sessionId) {
      // One panel serves every chat: a new chat with no id yet holds none of the last one's.
      setSt(null);
      return;
    }
    if (!shown) return;
    let live = true;
    load(sessionId).then(
      (got) => {
        if (live) setSt(got);
      },
      () => {
        if (live) setSt(null);
      },
    );
    return () => {
      live = false;
    };
  }, [load, sessionId, shown, stamp, tick]);
  const pads = st?.on ? st.pads.filter((p) => p.mode !== "off") : [];
  const count = pads.length;
  useEffect(() => {
    onCount?.(count);
  }, [onCount, count]);
  if (count === 0) return null;
  return (
    <div className="art-pad art-spad">
      <div className="art-plan-work-head">Shared pads · {count}</div>
      <ul className="art-pad-list">
        {pads.map((p) => (
          <li key={p.id}>
            <button type="button" className="art-pad-row" onClick={() => setOpen(p.id)}>
              <Initial name={p.name} mode={p.mode} />
              <span className="art-pad-name">{p.name}</span>
              <span className="art-pad-meta">
                {p.mode === "edit" ? "Edit" : "Read"} · {fmtSize(p.size)}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {open && (
        <SharedPadsSheet
          padId={open}
          onClose={() => {
            setOpen(null);
            setTick((t) => t + 1);
          }}
        />
      )}
    </div>
  );
}

// ---- The Context sheet's lines ----------------------------------------------------------

// The brief's fixed words and each pad's row, in characters (agent/sharedpadtools.pads_block).
const BRIEF_HEAD_CHARS = 330;
const BRIEF_ROW_CHARS = 90;

/** What shared pads cost this chat each turn: the pad list and any tops it loads. */
export function PadContextLines({
  sessionId,
  load = api.chatSharedPads,
}: {
  sessionId: string;
  load?: (sessionId: string) => Promise<ChatSharedPads>;
}): ReactNode {
  const [st, setSt] = useState<ChatSharedPads | null>(null);
  useEffect(() => {
    let live = true;
    load(sessionId).then(
      (got) => {
        if (live) setSt(got);
      },
      () => {
        if (live) setSt(null);
      },
    );
    return () => {
      live = false;
    };
  }, [load, sessionId]);
  if (!st?.on) return null;
  const used = st.pads.filter((p) => p.mode !== "off");
  const tops = used.filter((p) => (p.top_chars ?? 0) > 0);
  const list = BRIEF_HEAD_CHARS + BRIEF_ROW_CHARS * used.length;
  return (
    <>
      <p className="ctxs-head">Shared pads, every turn</p>
      <ul className="ctxs-list" aria-label="Shared pads, every turn">
        <li className="spad-ctx">
          <span className="spad-row-meta">
            <b>Pad list</b>
            <small>
              {used.length} {used.length === 1 ? "pad" : "pads"} this chat may use: names, sizes,
              last change
            </small>
          </span>
          <span className="spad-val">about {aboutTokens(list)} tokens</span>
        </li>
        {tops.map((p) => (
          <li key={p.id} className="spad-ctx">
            <span className="spad-row-meta">
              <b>{p.name}, top</b>
              <small>
                Its first {p.top_lines} {p.top_lines === 1 ? "line" : "lines"}
              </small>
            </span>
            <span className="spad-val">about {aboutTokens(p.top_chars ?? 0)} tokens</span>
          </li>
        ))}
      </ul>
      <p className="ctxs-empty">Whole pads load only when Jerv reads one, as a tool result.</p>
    </>
  );
}
