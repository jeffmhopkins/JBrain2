// One Coder session (CODER_SESSIONS_PLAN C4; binding mock
// docs/mocks/coder-session/a-own-screen.html): a slim header (back, state dot, repo · branch,
// the network chip, ⋯), then compact tabs Chat | Terminal | Preview, and Desktop when the
// session runs one (C6b). While the session runs, Terminal, Desktop and Preview split the
// stage: their view on top and the chat below, so the owner watches the agent reason while it
// works. Preview's expand button gives its page the whole stage.
//
// The chat is jerv's transcript (`AgentTranscript`, in its `.fb-shell`) on the session's own
// chat, driven by `useFullBrain` in its targeted-only `coder` mode, with THE omnibox below it,
// minus the home mode row. A held turn says why and for how long, from the api's `hold`. A
// stopped session keeps its chat readable and trades the composer for Start again. The box's
// Build | Plan tabs pick the OpenCode agent each turn runs as, and its plan pill holds the
// plan, as jerv's box does (`ModeBar`). The
// terminal is the shared xterm pane, dialed at the relay's `/pty` and only while running.

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { AgentTranscript } from "../agent/FullBrainSurface";
import { LinkHostContext } from "../agent/markdown";
import type { PlanEntry } from "../agent/types";
import { type FullBrainDeps, useFullBrain } from "../agent/useFullBrain";
import { ApiError, api } from "../api/client";
import { useBackLayer } from "../backLayers";
import { DesktopPane } from "../coder/DesktopPane";
import { DesktopSwitch } from "../coder/DesktopSwitch";
import {
  BUILD_PROMPT,
  ModeTabs,
  PLAN_HINT,
  PlanPill,
  planReady,
  useCoderMode,
} from "../coder/ModeBar";
import { PreviewPane } from "../coder/PreviewPane";
import {
  MOVING_STATES,
  NETWORK_MODES,
  elapsed,
  holdText,
  networkLabel,
  repoLabel,
  stateDot,
  stateLabel,
} from "../coder/format";
import type { CoderHold, CoderSession, NetworkMode } from "../coder/types";
import { Omnibox } from "../components/Omnibox";
import { Sheet } from "../components/Sheet";
import { TopBarVitals } from "../components/TopBarVitals";
import {
  ChatIcon,
  ChevronLeftIcon,
  CodeIcon,
  EyeIcon,
  MonitorIcon,
  MoreIcon,
  TerminalIcon,
} from "../components/icons";
import { useNativeViewing } from "../nativeOpen";
import type { SegState } from "../notes/modes";
import type { SyncStatus } from "../notes/useNotes";
import { TerminalPane } from "../terminal/TerminalPane";
import { coderPtyUrl, coderResize } from "../terminal/terminal";

// How often the session is re-read while it is starting or being erased, or while a turn
// is live (so a hold shows within a beat of the runner knowing it).
export const SESSION_POLL_MS = 2000;

// The relay's refusal close codes (`/pty`): the session is not running, or it already has
// as many terminals as it allows.
const CLOSE_NOT_RUNNING = 4404;
const CLOSE_TOO_MANY = 4429;

// The omnibox needs a mode state; the Coder box has no mode row, so this only picks the
// conversation styling (Research's has no capture destination row).
const SEG: SegState = { row: "main", mode: "research" };

type Tab = "chat" | "term" | "desktop" | "preview";

function detailOf(err: unknown): string {
  return err instanceof ApiError || err instanceof Error ? err.message : "Something went wrong";
}

export function CoderSessionScreen({
  initial,
  onClose,
  fbDeps,
  onOpenVitals,
  syncStatus = "synced",
}: {
  initial: CoderSession;
  onClose: () => void;
  /** The box vitals strip, as every screen's header carries it (owner, 2026-12-15). */
  onOpenVitals?: (() => void) | undefined;
  syncStatus?: SyncStatus;
  /** Injected in tests; the live api otherwise. */
  fbDeps?: FullBrainDeps;
}) {
  const [row, setRow] = useState<CoderSession>(initial);
  const [hold, setHold] = useState<CoderHold | null>(initial.hold ?? null);
  const [tab, setTab] = useState<Tab>("chat");
  const [menu, setMenu] = useState(false);
  const [netOpen, setNetOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  // Whether this is the desktop the owner gave Jerv as its browser (null until read).
  const [forJerv, setForJerv] = useState<boolean | null>(null);
  // The desktop a Start again asks for: one value for the chat's and the terminal's copy
  // of the stopped panel, back to the row's own whenever the row changes it.
  const [startDesktop, setStartDesktop] = useState(initial.desktop);
  // The terminal dials `/pty` (a shell and one of the session's four terminal slots) only
  // once the owner first opens its tab, then stays mounted so its scrollback survives.
  const [termOpened, setTermOpened] = useState(false);
  useEffect(() => {
    if (tab === "term") setTermOpened(true);
  }, [tab]);
  // A restart without the desktop takes its tab away.
  useEffect(() => {
    if (!row.desktop && tab === "desktop") setTab("chat");
  }, [row.desktop, tab]);
  const [termNote, setTermNote] = useState<string | null>(null);
  // Bumped to dial a fresh terminal (after a start, or Reconnect).
  const [termNonce, setTermNonce] = useState(0);
  const [acting, setActing] = useState(false);
  useBackLayer(onClose);

  const [mode, setMode] = useCoderMode(initial.sid);
  // Every send carries the pick, an ask card's answer included.
  const fb = useFullBrain("coder", fbDeps, false, mode);
  // The mode the chat's last turn was sent in: "Build this plan" offers itself only after a
  // plan turn. A best guess, kept on this device: a reopened chat starts from the remembered
  // pick, and an ask card's answer (sent in the current mode) leaves it as it was.
  const [sentMode, setSentMode] = useState(mode);
  // Its ask cards are a chat's questions too: no notification for one while its chat shows.
  // A running session's Terminal, Desktop and Preview keep the chat in view under them. Stopped, each
  // tab shows its own Start again panel alone, not two of them stacked.
  const running = row.state === "running";
  // The preview's expand button gives the page the whole stage, the chat set aside.
  const [previewFull, setPreviewFull] = useState(false);
  // Its toggle lives in the preview's own bar, so leaving the tab (or the session stopping)
  // gives the chat back.
  useEffect(() => {
    if (tab !== "preview" || !running) setPreviewFull(false);
  }, [tab, running]);
  const split = running && tab !== "chat";
  const full = split && tab === "preview" && previewFull;
  const chatShown = tab === "chat" || (split && !full);
  useNativeViewing(chatShown ? (fb.active?.id ?? null) : null);
  const { requestOpen } = fb;
  const sessionId = row.session_id;
  // biome-ignore lint/correctness/useExhaustiveDependencies: open once per chat id; requestOpen is a fresh closure each render
  useEffect(() => {
    if (sessionId) requestOpen(sessionId);
  }, [sessionId]);

  const reread = useCallback(async () => {
    try {
      const detail = await api.coderSession(row.sid);
      setRow(detail);
      setHold(detail.hold);
    } catch {
      // A missed read leaves the last known state; the next poll tries again.
    }
  }, [row.sid]);

  // Poll while the row is moving, while a turn streams here, and while the api says a turn
  // is held: a turn started elsewhere (or still running after a reload) holds too, and the
  // read that finds the hold gone is the one that ends the polling.
  const moving = MOVING_STATES.has(row.state);
  const held = hold !== null;
  useEffect(() => {
    if (!moving && !fb.busy && !held) return;
    const timer = setInterval(() => void reread(), SESSION_POLL_MS);
    return () => clearInterval(timer);
  }, [moving, fb.busy, held, reread]);

  useEffect(() => {
    setStartDesktop(row.desktop);
  }, [row.desktop]);

  async function act(run: () => Promise<CoderSession>) {
    if (acting) return;
    setRefusal(null);
    setActing(true);
    try {
      setRow(await run());
    } catch (err) {
      setRefusal(detailOf(err));
    } finally {
      setActing(false);
    }
  }

  const startAgain = () => {
    setTermNote(null);
    setTermNonce((n) => n + 1);
    // Sent only when changed: left out, the session keeps what it had.
    const desktop = startDesktop === row.desktop ? undefined : startDesktop;
    void act(() => api.coderStart(row.sid, { desktop }));
  };
  useEffect(() => {
    let live = true;
    api
      .coderJervDesktop()
      .then((state) => {
        if (live) setForJerv(state.sid === initial.sid);
      })
      .catch(() => {
        if (live) setForJerv(null);
      });
    return () => {
      live = false;
    };
  }, [initial.sid]);
  const toggleJerv = async () => {
    setMenu(false);
    setRefusal(null);
    try {
      const state = await api.coderGiveJervDesktop(forJerv ? null : row.sid);
      setForJerv(state.sid === row.sid);
    } catch (err) {
      setRefusal(detailOf(err));
    }
  };
  // A running sandbox's limits are not changed live (C6b): the desktop rides a restart
  // onto the same disk. Written out rather than one `act`, so a start refused after the
  // stop (no vision, the memory budget) leaves the screen on the stopped row it now is.
  const restartSwitchingDesktop = async () => {
    setMenu(false);
    if (acting) return;
    setRefusal(null);
    setActing(true);
    const desktop = !row.desktop;
    try {
      setRow(await api.coderStop(row.sid));
    } catch (err) {
      setRefusal(detailOf(err));
      setActing(false);
      return;
    }
    try {
      setRow(await api.coderStart(row.sid, { desktop }));
      setTermNote(null);
      setTermNonce((n) => n + 1);
    } catch (err) {
      setStartDesktop(desktop);
      setRefusal(`Stopped, but not started again: ${detailOf(err)}`);
    } finally {
      setActing(false);
    }
  };
  const stop = () => {
    setMenu(false);
    if (acting) return;
    void act(() => api.coderStop(row.sid));
  };
  const remove = async () => {
    setRefusal(null);
    setActing(true);
    try {
      await api.coderDelete(row.sid);
      onClose();
    } catch (err) {
      setConfirmDelete(false);
      setRefusal(detailOf(err));
      setActing(false);
    }
  };

  const dot = stateDot(row.state);
  const title = repoLabel(row.repo_url);
  // A plan turn that has answered is a proposal waiting on the owner, shown with only the
  // checklist that turn wrote; otherwise the newest checklist in the chat shows its progress.
  const last = fb.messages[fb.messages.length - 1];
  const proposal = sentMode === "plan" && planReady(fb.messages) && last ? last.text : null;
  const planEntries = proposal !== null ? [...(last?.plan ?? [])] : latestPlan(fb.messages);
  const planPill = (
    <PlanPill
      entries={planEntries}
      proposal={proposal}
      busy={fb.busy}
      onBuild={
        running
          ? async () => {
              if (!fb.active) return false;
              // Only a turn that starts moves the toggle: a refused send keeps the plan
              // and its Build button where they were.
              const ok = await fb.send(BUILD_PROMPT, { coderMode: "build" });
              if (ok) {
                setMode("build");
                setSentMode("build");
              }
              return ok;
            }
          : undefined
      }
    />
  );

  return (
    <section className="coder-screen" aria-label={`Coder session ${title}`}>
      <header className="coder-hdr">
        <button type="button" className="coder-ib" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={20} />
        </button>
        <span className="coder-ttl">
          <span
            className={`coder-dot ${dot}`}
            role="img"
            aria-label={`State: ${stateLabel(row.state)}`}
          />
          <span className="coder-ttl-repo">{title}</span>
          <span className="coder-br">· {row.branch}</span>
        </span>
        <button
          type="button"
          className={`coder-mchip m-${row.network_mode}`}
          onClick={() => setNetOpen(true)}
          aria-label={`Network: ${networkLabel(row.network_mode)}`}
        >
          <CodeIcon size={12} />
          <b>{networkLabel(row.network_mode)}</b> ▾
        </button>
        <span className="coder-vitals">
          <TopBarVitals syncStatus={syncStatus} onOpen={onOpenVitals} />
        </span>
        <button
          type="button"
          className="coder-ib"
          aria-label="More"
          aria-expanded={menu}
          onClick={() => setMenu((m) => !m)}
        >
          <MoreIcon size={20} />
        </button>
        {menu && (
          <SessionMenu
            canStop={row.state === "running" || row.state === "creating"}
            onStop={stop}
            desktop={row.desktop}
            canRestart={row.state === "running"}
            acting={acting}
            onRestart={() => void restartSwitchingDesktop()}
            forJerv={row.desktop ? forJerv : null}
            onJerv={() => void toggleJerv()}
            onDelete={() => {
              setMenu(false);
              setConfirmDelete(true);
            }}
            onDismiss={() => setMenu(false)}
          />
        )}
      </header>
      <div className="seg-row coder-tabs" role="tablist" aria-label="Session views">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "chat"}
          className={`seg${tab === "chat" ? " seg-on" : ""}`}
          onClick={() => setTab("chat")}
        >
          <span className="seg-ic">
            <ChatIcon size={16} />
          </span>
          Chat
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "term"}
          className={`seg${tab === "term" ? " seg-on" : ""}`}
          onClick={() => setTab("term")}
        >
          <span className="seg-ic">
            <TerminalIcon size={16} />
          </span>
          Terminal
        </button>
        {row.desktop && (
          <button
            type="button"
            role="tab"
            aria-selected={tab === "desktop"}
            className={`seg${tab === "desktop" ? " seg-on" : ""}`}
            onClick={() => setTab("desktop")}
          >
            <span className="seg-ic">
              <MonitorIcon size={16} />
            </span>
            Desktop
          </button>
        )}
        <button
          type="button"
          role="tab"
          aria-selected={tab === "preview"}
          className={`seg${tab === "preview" ? " seg-on" : ""}`}
          onClick={() => setTab("preview")}
        >
          <span className="seg-ic">
            <EyeIcon size={16} />
          </span>
          Preview
        </button>
      </div>
      {(refusal ?? fb.refusal) && (
        <p className="coder-refusal coder-refusal-bar" role="alert">
          {refusal ?? fb.refusal}
        </p>
      )}
      <div className={`coder-stage${split ? " coder-split" : ""}`}>
        <div
          className="coder-pane coder-split-chat"
          style={{ display: chatShown ? undefined : "none" }}
        >
          <div className="fb-shell">
            <LinkHostContext.Provider value={true}>
              <AgentTranscript
                fb={fb}
                noSessionText={
                  sessionId ? "Opening the chat…" : "This session has no chat to show."
                }
                emptyText="Tell the coder what to change."
              />
            </LinkHostContext.Provider>
          </div>
          {hold && running && <HoldLine hold={hold} />}
          {/* A stopped session has no agent to build a proposal, so only a checklist shows. */}
          {!running && planEntries.length > 0 && <div className="coder-modebar">{planPill}</div>}
          {running ? (
            <Omnibox
              seg={SEG}
              onSegChange={() => {}}
              onSend={() => {}}
              modeRow={false}
              header={<ModeTabs mode={mode} onMode={setMode} />}
              footPill={planPill}
              conversation
              placeholder={
                mode === "plan" ? `Ask the coder for a plan. ${PLAN_HINT}` : "Tell the coder…"
              }
              // Attached files go into the sandbox's ~/uploads, and the agent is told
              // where they are; any type, up to 25 MB each.
              onConversation={async (body, files) => {
                if (!fb.active) return false;
                const sent = mode;
                const ok = await fb.send(body, { files, coderMode: sent });
                if (ok) setSentMode(sent);
                return ok;
              }}
              busy={fb.busy}
              onStop={fb.stop}
              contextUsage={fb.active ? fb.usage : null}
              onOpenLauncher={() => {}}
            />
          ) : (
            <NotRunning
              row={row}
              acting={acting}
              desktop={startDesktop}
              onDesktop={setStartDesktop}
              onStart={startAgain}
            />
          )}
        </div>
        <div
          className="jcode-clipanel coder-pane coder-split-top"
          style={{ display: tab === "term" ? undefined : "none" }}
        >
          {running && termOpened && termNote === null ? (
            <TerminalPane
              key={`${row.sid}:${termNonce}`}
              url={coderPtyUrl(row.sid)}
              encodeResize={coderResize}
              visible={tab === "term"}
              onClosed={(code) => {
                if (code === CLOSE_TOO_MANY) {
                  setTermNote("Too many terminals are open on this session. Close one first.");
                } else if (code === CLOSE_NOT_RUNNING) {
                  setTermNote("The sandbox is not running.");
                  void reread();
                } else {
                  setTermNote("The terminal closed.");
                }
              }}
            />
          ) : running ? (
            <div className="coder-term-note">
              <p>{termNote}</p>
              <button
                type="button"
                className="coder-btn"
                onClick={() => {
                  setTermNote(null);
                  setTermNonce((n) => n + 1);
                }}
              >
                Reconnect
              </button>
            </div>
          ) : (
            <NotRunning
              row={row}
              acting={acting}
              desktop={startDesktop}
              onDesktop={setStartDesktop}
              onStart={startAgain}
            />
          )}
        </div>
        {tab === "preview" && (
          <div className={`coder-pane coder-split-top${full ? " coder-split-full" : ""}`}>
            {running ? (
              <PreviewPane sid={row.sid} full={previewFull} onFull={setPreviewFull} />
            ) : (
              <NotRunning
                row={row}
                acting={acting}
                desktop={startDesktop}
                onDesktop={setStartDesktop}
                onStart={startAgain}
              />
            )}
          </div>
        )}
        {tab === "desktop" && (
          <div className="coder-pane coder-split-top coder-split-desktop">
            {running ? (
              <DesktopPane sid={row.sid} onNotRunning={() => void reread()} />
            ) : (
              <NotRunning
                row={row}
                acting={acting}
                desktop={startDesktop}
                onDesktop={setStartDesktop}
                onStart={startAgain}
              />
            )}
          </div>
        )}
      </div>
      {netOpen && (
        <NetworkSheet
          row={row}
          onClose={() => setNetOpen(false)}
          onChanged={(next) => setRow((cur) => ({ ...cur, ...next }))}
        />
      )}
      {confirmDelete && (
        <Sheet title={`Delete ${title} · ${row.branch}?`} onClose={() => setConfirmDelete(false)}>
          <div className="coder-confirm">
            <p>
              This erases the session's disk: the clone and every change you haven't downloaded. It
              can't be undone.
            </p>
            <div className="coder-row2">
              <button type="button" className="coder-btn" onClick={() => setConfirmDelete(false)}>
                Cancel
              </button>
              <button
                type="button"
                className="coder-btn danger"
                disabled={acting}
                onClick={() => void remove()}
              >
                Delete
              </button>
            </div>
          </div>
        </Sheet>
      )}
    </section>
  );
}

/** The newest plan the agent wrote in this chat, if any. */
export function latestPlan(messages: readonly { plan?: readonly PlanEntry[] }[]): PlanEntry[] {
  for (let i = messages.length - 1; i >= 0; i--) {
    const plan = messages[i]?.plan;
    if (plan && plan.length > 0) return [...plan];
  }
  return [];
}

// Why the live turn is waiting, with a ticking count, so a held turn never reads as hung.
function HoldLine({ hold }: { hold: CoderHold }): ReactNode {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return (
    <output className="coder-held" aria-live="polite">
      <span className="coder-held-spin" aria-hidden="true" />
      <span className="coder-held-why">
        <b>{holdText(hold.reason)}</b> · {elapsed(hold.since, now)}
      </span>
      <span className="coder-held-sub">turn held, not hung</span>
    </output>
  );
}

// What stands in for the composer (and the terminal) while the sandbox is not running.
function NotRunning({
  row,
  acting,
  desktop,
  onDesktop,
  onStart,
}: {
  row: CoderSession;
  acting: boolean;
  desktop: boolean;
  onDesktop: (on: boolean) => void;
  onStart: () => void;
}): ReactNode {
  if (row.state === "creating") {
    return (
      <div className="coder-stopped">
        <span className="coder-stopped-h">
          <span className="coder-dot start" aria-hidden="true" /> Starting the sandbox…
        </span>
      </div>
    );
  }
  if (row.state === "deleting" || row.state === "deleted") {
    return (
      <div className="coder-stopped">
        <span className="coder-stopped-h">Erasing this session's disk…</span>
      </div>
    );
  }
  if (row.state === "lost") {
    return (
      <div className="coder-stopped">
        <span className="coder-stopped-h">
          <span className="coder-dot lost" aria-hidden="true" /> Lost
          {row.stopped_reason ? ` · ${row.stopped_reason}` : ""}
        </span>
        <p>The sandbox went away. Its chat stays here; Delete… in the ⋯ menu clears it.</p>
      </div>
    );
  }
  return (
    <div className="coder-stopped">
      <span className="coder-stopped-h">
        <span className="coder-dot stop" aria-hidden="true" /> Stopped · the disk is kept
      </span>
      <p>
        The clone and its changes are still here. Starting again boots a fresh sandbox on the same
        disk.
      </p>
      <DesktopSwitch on={desktop} onChange={onDesktop} disabled={acting} />
      <button type="button" className="coder-btn pri" disabled={acting} onClick={onStart}>
        {acting ? "Starting…" : "Start again"}
      </button>
    </div>
  );
}

function SessionMenu({
  canStop,
  onStop,
  desktop,
  canRestart,
  acting,
  onRestart,
  forJerv,
  onJerv,
  onDelete,
  onDismiss,
}: {
  canStop: boolean;
  onStop: () => void;
  desktop: boolean;
  canRestart: boolean;
  acting: boolean;
  onRestart: () => void;
  // Null hides the item: a session without its desktop, or the state not read.
  forJerv: boolean | null;
  onJerv: () => void;
  onDelete: () => void;
  onDismiss: () => void;
}): ReactNode {
  useBackLayer(onDismiss);
  return (
    <>
      <button
        type="button"
        className="coder-menu-scrim"
        aria-label="Close menu"
        onClick={onDismiss}
      />
      <div className="coder-menu" role="menu">
        {/* Built with the relay's bundle route in a later C4 wave. */}
        <button type="button" role="menuitem" disabled>
          <span>Download changes</span>
          <small>Coming soon</small>
        </button>
        {canStop && (
          <button type="button" role="menuitem" disabled={acting} onClick={onStop}>
            <span>Stop</span>
            <small>Ends the sandbox; the disk is kept</small>
          </button>
        )}
        {canRestart && (
          <button type="button" role="menuitem" disabled={acting} onClick={onRestart}>
            <span>{desktop ? "Restart without the desktop" : "Restart with the desktop"}</span>
            <small>A fresh sandbox on the same disk; a running turn ends</small>
          </button>
        )}
        {forJerv !== null && (
          <button type="button" role="menuitem" onClick={onJerv}>
            <span>
              {forJerv ? "Take this desktop back from Jerv" : "Give this desktop to Jerv"}
            </span>
            <small>
              {forJerv
                ? "Jerv can't use its browser after this"
                : "Jerv browses here with no approvals; code run here can use its logins"}
            </small>
          </button>
        )}
        <hr />
        <button type="button" role="menuitem" className="danger" onClick={onDelete}>
          <span>Delete…</span>
          <small>Erases the session's disk</small>
        </button>
      </div>
    </>
  );
}

function NetworkSheet({
  row,
  onClose,
  onChanged,
}: {
  row: CoderSession;
  onClose: () => void;
  onChanged: (row: CoderSession) => void;
}): ReactNode {
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function pick(mode: NetworkMode) {
    if (mode === row.network_mode || busy) return;
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const { tunnels_cut, ...next } = await api.coderSetNetwork(row.sid, mode);
      onChanged(next);
      if (tunnels_cut) {
        setNote(`Cut ${tunnels_cut} open download${tunnels_cut === 1 ? "" : "s"}.`);
      }
    } catch (err) {
      setError(detailOf(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet title="Network for this session" onClose={onClose}>
      <div className="coder-form">
        <div className="coder-opts" aria-label="Network">
          {NETWORK_MODES.map((m) => (
            <button
              key={m.id}
              type="button"
              aria-pressed={row.network_mode === m.id}
              className={`coder-opt${row.network_mode === m.id ? " on" : ""}`}
              disabled={busy}
              onClick={() => void pick(m.id)}
            >
              <span className="coder-rd" aria-hidden="true" />
              <span className="coder-opt-tx">
                <b>{m.label}</b>
                <span>{m.line}</span>
              </span>
            </button>
          ))}
        </div>
        <p className="coder-hint">Narrowing cuts open downloads at once. Only Off keeps data in.</p>
        {note && <p className="coder-hint">{note}</p>}
        {error && (
          <p className="coder-refusal" role="alert">
            {error}
          </p>
        )}
        <button type="button" className="coder-btn block" onClick={onClose}>
          Done
        </button>
      </div>
    </Sheet>
  );
}
