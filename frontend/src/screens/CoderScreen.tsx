// The Coder list (CODER_SESSIONS_PLAN C4; binding mock docs/mocks/coder-session/a-own-screen.html,
// "A · Own screen, two tabs", the owner's pick on 2026-12-12). Each row is one session's
// sandbox: repo · branch, its state, its network mode, and Start again when it is stopped.
// "+ New session" opens the setup sheet; a row opens the session, which stacks over this
// list as its own full-screen overlay. A self-contained overlay like jcode's.

import "./coder.css";
import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import { DesktopSwitch } from "../coder/DesktopSwitch";
import {
  LIVE_STATES,
  MOVING_STATES,
  NETWORK_MODES,
  isToday,
  networkLabel,
  normalizeRepoUrl,
  relative,
  repoLabel,
  rowDetail,
  stateDot,
  stateLabel,
} from "../coder/format";
import type { CoderSession, NetworkMode } from "../coder/types";
import { Sheet } from "../components/Sheet";
import { TopBarVitals } from "../components/TopBarVitals";
import { AlertTriangleIcon, ChevronLeftIcon, CodeIcon } from "../components/icons";
import type { SyncStatus } from "../notes/useNotes";
import { CoderSessionScreen } from "./CoderSessionScreen";

// How often the list re-reads while a row is still starting or being erased.
export const LIST_POLL_MS = 2000;
export const IDLE_POLL_MS = 15000;

type Bucket = "today" | "older";

type Load =
  | { kind: "loading" }
  | { kind: "ready"; rows: CoderSession[] }
  | { kind: "error"; detail: string };

function detailOf(err: unknown): string {
  return err instanceof ApiError || err instanceof Error ? err.message : "Something went wrong";
}

export function CoderScreen({
  onClose,
  onOpenVitals,
  syncStatus = "synced",
}: {
  onClose: () => void;
  /** The box vitals strip in the header opens the Vitals screen, as on every other screen. */
  onOpenVitals?: () => void;
  syncStatus?: SyncStatus;
}) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [bucket, setBucket] = useState<Bucket>("today");
  const [newOpen, setNewOpen] = useState(false);
  const [openSid, setOpenSid] = useState<string | null>(null);
  // A refused row action (Start again), said as the api said it.
  const [refusal, setRefusal] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [startingSid, setStartingSid] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const rows = await api.coderSessions();
      setLoad({ kind: "ready", rows: rows.filter((r) => r.state !== "deleted") });
      setPollError(null);
    } catch (err) {
      // A failed poll keeps the rows it had (and so keeps polling): a blip while a session
      // clones must not strand the list on an error until it is reopened.
      const detail = detailOf(err);
      setLoad((prev) => (prev.kind === "ready" ? prev : { kind: "error", detail }));
      setPollError(detail);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const rows = load.kind === "ready" ? load.rows : [];
  const moving = rows.some((r) => MOVING_STATES.has(r.state));
  // A running row changes too (a live turn, an idle stop, a lost sandbox), only slower.
  const live = rows.some((r) => r.state === "running");
  useEffect(() => {
    if ((!moving && !live) || openSid !== null) return;
    const timer = setInterval(() => void refresh(), moving ? LIST_POLL_MS : IDLE_POLL_MS);
    return () => clearInterval(timer);
  }, [moving, live, openSid, refresh]);

  async function startAgain(sid: string) {
    setRefusal(null);
    setStartingSid(sid);
    try {
      const row = await api.coderStart(sid);
      setLoad((cur) =>
        cur.kind === "ready"
          ? { kind: "ready", rows: cur.rows.map((r) => (r.sid === sid ? { ...r, ...row } : r)) }
          : cur,
      );
    } catch (err) {
      setRefusal(detailOf(err));
    } finally {
      setStartingSid(null);
    }
  }

  const openRow = rows.find((r) => r.sid === openSid);
  if (openSid !== null && openRow) {
    return (
      <CoderSessionScreen
        initial={openRow}
        onClose={() => {
          setOpenSid(null);
          void refresh();
        }}
        onOpenVitals={onOpenVitals}
        syncStatus={syncStatus}
      />
    );
  }

  const shown = rows.filter((r) => (bucket === "today" ? isToday(r) : !isToday(r)));
  // The model a live session already holds: every live Coder session shares one model, so
  // a new one runs on it, and the sheet says so rather than offering a choice it would refuse.
  const holder = rows.find((r) => LIVE_STATES.has(r.state));

  return (
    <section className="coder-screen" aria-label="Coder">
      <header className="coder-bar">
        <button type="button" className="coder-back" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={18} /> Back
        </button>
        <h2 className="coder-bar-title">Coder</h2>
        <span className="coder-vitals">
          <TopBarVitals syncStatus={syncStatus} onOpen={onOpenVitals} />
        </span>
      </header>
      <div className="coder-segwrap">
        <div className="coder-seg" role="tablist" aria-label="When">
          {(["today", "older"] as const).map((b) => (
            <button
              key={b}
              type="button"
              role="tab"
              aria-selected={bucket === b}
              className={bucket === b ? "on" : ""}
              onClick={() => setBucket(b)}
            >
              {b === "today" ? "Today" : "Older"}
            </button>
          ))}
        </div>
      </div>
      <div className="coder-body">
        {(refusal ?? (load.kind === "ready" ? pollError : null)) && (
          <p className="coder-refusal" role="alert">
            {refusal ?? pollError}
          </p>
        )}
        {load.kind === "loading" && <p className="coder-empty">Loading…</p>}
        {load.kind === "error" && (
          <p className="coder-refusal" role="alert">
            {load.detail}
          </p>
        )}
        {load.kind === "ready" && shown.length === 0 && (
          <p className="coder-empty">
            {bucket === "today" ? "No sessions today." : "No older sessions."}
          </p>
        )}
        {shown.length > 0 && (
          <div className="coder-rows">
            {shown.map((row) => (
              <SessionRow
                key={row.sid}
                row={row}
                starting={startingSid === row.sid}
                onOpen={() => setOpenSid(row.sid)}
                onStart={() => void startAgain(row.sid)}
              />
            ))}
          </div>
        )}
        <p className="coder-foot-note">Each session is its own gVisor sandbox with its own disk.</p>
      </div>
      <div className="coder-dock">
        <button type="button" className="coder-btn pri block" onClick={() => setNewOpen(true)}>
          + New session
        </button>
      </div>
      {newOpen && (
        <NewSessionSheet
          holder={holder}
          onClose={() => setNewOpen(false)}
          onCreated={(row) => {
            setNewOpen(false);
            setBucket("today");
            setLoad((cur) =>
              cur.kind === "ready" ? { kind: "ready", rows: [row, ...cur.rows] } : cur,
            );
          }}
        />
      )}
    </section>
  );
}

// The runner holds `turn_open_until` in the future for as long as a turn may still call
// the model, so it is the list's one cheap signal that a turn is live.
function turnLive(row: CoderSession): boolean {
  return (
    row.state === "running" &&
    row.turn_open_until !== null &&
    Date.parse(row.turn_open_until) > Date.now()
  );
}

function NetBadge({ mode }: { mode: NetworkMode }): ReactNode {
  return <span className={`coder-badge m-${mode}`}>{networkLabel(mode)}</span>;
}

function SessionRow({
  row,
  starting,
  onOpen,
  onStart,
}: {
  row: CoderSession;
  starting: boolean;
  onOpen: () => void;
  onStart: () => void;
}): ReactNode {
  const detail = rowDetail(row);
  const dot = stateDot(row.state);
  return (
    <div className={`coder-row${row.state === "running" ? " on" : ""}`}>
      <button type="button" className="coder-row-main" onClick={onOpen}>
        <span className="coder-glyph" aria-hidden="true">
          <CodeIcon size={15} />
        </span>
        <span className="coder-row-tx">
          <span className="coder-row-t1">
            {repoLabel(row.repo_url)} <span className="coder-br">@ {row.branch}</span>
          </span>
          <span className="coder-row-t2">
            <span className={`coder-dot ${dot}`} aria-hidden="true" />
            <span className={`coder-st ${dot}`}>{stateLabel(row.state)}</span>
            <span aria-hidden="true">·</span>
            <NetBadge mode={row.network_mode} />
            {detail && <span className="coder-row-detail">{detail}</span>}
          </span>
        </span>
      </button>
      <span className="coder-row-right">
        {row.state === "stopped" ? (
          <button type="button" className="coder-sbtn" disabled={starting} onClick={onStart}>
            {starting ? "Starting…" : "Start again"}
          </button>
        ) : (
          <>
            <span className="coder-when">{relative(row.last_owner_activity_at)}</span>
            {turnLive(row) && (
              <span className="coder-livedots" role="img" aria-label="A turn is running">
                <i />
                <i />
                <i />
              </span>
            )}
          </>
        )}
      </span>
    </div>
  );
}

function NewSessionSheet({
  holder,
  onClose,
  onCreated,
}: {
  holder: CoderSession | undefined;
  onClose: () => void;
  onCreated: (row: CoderSession) => void;
}): ReactNode {
  const [repo, setRepo] = useState("");
  const [branch, setBranch] = useState("main");
  const [mode, setMode] = useState<NetworkMode>("code");
  const [desktop, setDesktop] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const url = normalizeRepoUrl(repo);

  async function start() {
    // Empty is allowed: the session starts in an empty folder with a fresh git repo.
    if (repo.trim() && !url) {
      setError("Public https repos only: nothing private, no token.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      onCreated(
        await api.coderCreate({
          repo_url: url ?? "",
          branch: branch.trim() || "main",
          network_mode: mode,
          extra_hosts: [],
          desktop,
        }),
      );
    } catch (err) {
      setError(detailOf(err));
      setBusy(false);
    }
  }

  const modeLine = NETWORK_MODES.find((m) => m.id === mode)?.line ?? "";
  return (
    <Sheet title="New Coder session" onClose={onClose}>
      <div className="coder-form">
        <label className="coder-field">
          <span className="coder-k">Repository</span>
          <span className="coder-in">
            <span className="coder-pre">https://</span>
            <input
              value={repo}
              onChange={(e) => setRepo(e.target.value)}
              placeholder="github.com/owner/repo (optional)"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              aria-label="Repository"
            />
          </span>
          <span className="coder-hint">
            Public https repos only: nothing private, no token. Leave it empty to start in an empty
            folder.
          </span>
        </label>
        <label className="coder-field">
          <span className="coder-k">Branch</span>
          <span className="coder-in">
            <input
              value={branch}
              onChange={(e) => setBranch(e.target.value)}
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              aria-label="Branch"
            />
          </span>
        </label>
        <div className="coder-field">
          <span className="coder-k">Model</span>
          <span className="coder-in ro">
            {holder ? (
              <>
                {holder.model} <span className="coder-dim">· on box · Gufo</span>
              </>
            ) : (
              <span className="coder-dim">The model Gufo serves</span>
            )}
            <span className="coder-ro">read-only</span>
          </span>
          <span className="coder-hint">
            Every live Coder session shares one model.
            {holder ? ` ${repoLabel(holder.repo_url)} already holds ${holder.model}.` : ""}
          </span>
        </div>
        <div className="coder-field">
          <span className="coder-k">Network</span>
          <div className="coder-seg" aria-label="Network">
            {NETWORK_MODES.map((m) => (
              <button
                key={m.id}
                type="button"
                aria-pressed={mode === m.id}
                className={mode === m.id ? "on" : ""}
                onClick={() => setMode(m.id)}
              >
                {m.label}
              </button>
            ))}
          </div>
          <span className="coder-modeline">{modeLine}</span>
        </div>
        <DesktopSwitch on={desktop} onChange={setDesktop} />
        <p className="coder-residual">
          <span className="ico-inline">
            <AlertTriangleIcon />
          </span>
          Don't paste secrets here — the sandbox is untrusted.
        </p>
        {error && (
          <p className="coder-refusal" role="alert">
            {error}
          </p>
        )}
        <button
          type="button"
          className="coder-btn pri block"
          disabled={busy}
          onClick={() => void start()}
        >
          {busy ? "Starting…" : "Start session"}
        </button>
      </div>
    </Sheet>
  );
}
