// The left-swipe panel of a chat, tabbed (owner 2026-12-21; mock docs/mocks/chat-panel-tabs/):
// Artifacts is the shelf as it was, Settings gathers what is otherwise scattered over the Chats
// rail and the composer (name, read scope, public link, past-chat search, archive, delete), and
// Sub agents lists the helpers and builders this chat started. Every control here saves at once
// through the same calls the Chats rail makes, so the two never disagree.

import { type ReactNode, useContext, useRef, useState } from "react";
import { type DeletePreview, api } from "../api/client";
import { ArtifactsPanel } from "./ArtifactsPanel";
import { ChatShareSheet } from "./ChatShareSheet";
import { type PastChats, PastChatsContext, SearchableSwitch } from "./PastChats";
import { ScopeSheet, agentById, scopeKind } from "./SessionsPanel";
import { type AgentSession, RETENTION_DAYS, type RetentionAction } from "./types";
import type { FullBrain } from "./useFullBrain";

export type ChatPanelTab = "artifacts" | "settings" | "subagents";

const TABS: { id: ChatPanelTab; label: string }[] = [
  { id: "artifacts", label: "Artifacts" },
  { id: "settings", label: "Settings" },
  { id: "subagents", label: "Sub agents" },
];

interface Props {
  fb: FullBrain;
  onClose: () => void;
  shown: boolean;
}

export function ChatPanel({ fb, onClose, shown }: Props): ReactNode {
  // The open chat's past-chat search, where jerv can search: its grant shows in Settings.
  const pastChats = useContext(PastChatsContext);
  const [tab, setTab] = useState<ChatPanelTab>("artifacts");
  const chat = fb.active;
  const children = chat ? fb.sessions.filter((s) => s.parent_session_id === chat.id) : [];
  return (
    <section className="panel-content cp" aria-label="This chat">
      <div className="panel-bar">
        <button type="button" className="back" aria-label="Back to chat" onClick={onClose}>
          ‹
        </button>
        <span className="ttl">{chat?.title || "New chat"}</span>
        {chat && <span className="sub">{agentById(chat.agent).label}</span>}
      </div>
      <div className="seg-row chat-seg cp-tabs" role="tablist" aria-label="Chat panel">
        {TABS.map((t) => {
          const count = t.id === "subagents" ? children.length : 0;
          return (
            <button
              type="button"
              role="tab"
              key={t.id}
              id={`cp-tab-${t.id}`}
              aria-controls={`cp-pane-${t.id}`}
              aria-label={count ? `${t.label}, ${count}` : t.label}
              className={`seg${tab === t.id ? " seg-on" : ""}`}
              aria-selected={tab === t.id}
              onClick={() => setTab(t.id)}
            >
              {t.label}
              {count > 0 && (
                <span className="seg-n" aria-hidden="true">
                  {count}
                </span>
              )}
            </button>
          );
        })}
      </div>
      {/* The shelf stays mounted under the other tabs, so a track keeps playing and an opened
          item stays open while the owner glances at Settings. */}
      <div
        className="cp-pane"
        id="cp-pane-artifacts"
        role="tabpanel"
        aria-labelledby="cp-tab-artifacts"
        hidden={tab !== "artifacts"}
      >
        <ArtifactsPanel
          messages={fb.messages}
          sessionId={chat?.id}
          onClose={onClose}
          shown={shown && tab === "artifacts"}
          onPlanChanged={fb.reloadSessions}
          bare
        />
      </div>
      {tab === "settings" && (
        <div
          className="cp-pane"
          id="cp-pane-settings"
          role="tabpanel"
          aria-labelledby="cp-tab-settings"
        >
          {chat ? (
            <ChatSettings fb={fb} chat={chat} pastChats={pastChats} onClose={onClose} />
          ) : (
            <div className="panel-body">
              <div className="panel-empty">
                Send a first message, and this chat’s settings show here.
              </div>
            </div>
          )}
        </div>
      )}
      {tab === "subagents" && (
        <div
          className="cp-pane"
          id="cp-pane-subagents"
          role="tabpanel"
          aria-labelledby="cp-tab-subagents"
        >
          <SubAgents
            fb={fb}
            parentId={chat?.id ?? null}
            kids={children}
            onOpen={(s) => {
              onClose();
              fb.open(s);
            }}
          />
        </div>
      )}
    </section>
  );
}

function Row({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: ReactNode;
  children?: ReactNode;
}): ReactNode {
  return (
    <div className="cp-row">
      <span className="cp-meta">
        <b>{title}</b>
        {hint && <small>{hint}</small>}
      </span>
      {children}
    </div>
  );
}

const DAY = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });

function keepLabel(days: number | null): string {
  if (days === null) return "Forever";
  return days === 365 ? "1 year" : `${days} days`;
}

/** When the sweep will act, counted from the last message as the server counts it. */
function nextLapse(chat: AgentSession, days: number, action: RetentionAction): string {
  if (action === "archive" && chat.status === "archived") return "Already archived";
  const at = chat.retention_due_at
    ? new Date(chat.retention_due_at)
    : new Date(new Date(chat.last_active_at).getTime() + days * 86_400_000);
  const verb = action === "delete" ? "Deletes" : "Archives";
  return at.getTime() <= Date.now() ? `${verb} within the hour` : `${verb} ${DAY.format(at)}`;
}

/** A row of choices, one on: the mock's segmented options. */
function Choice({
  label,
  options,
  value,
  onPick,
}: {
  label: string;
  options: { key: string; label: string; warn?: boolean }[];
  value: string;
  onPick: (key: string) => void;
}): ReactNode {
  return (
    <fieldset className="cp-opts" aria-label={label}>
      {options.map((o) => (
        <button
          key={o.key}
          type="button"
          className={`cp-opt${o.warn ? " warn" : ""}`}
          aria-pressed={o.key === value}
          onClick={() => {
            if (o.key !== value) onPick(o.key);
          }}
        >
          {o.label}
        </button>
      ))}
    </fieldset>
  );
}

function ChatSettings({
  fb,
  chat,
  pastChats,
  onClose,
}: {
  fb: FullBrain;
  chat: AgentSession;
  pastChats: PastChats | null;
  onClose: () => void;
}): ReactNode {
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState(chat.title);
  const [scoping, setScoping] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  // How many of its artifacts are tagged Keep, read as Delete arms: they go to the Kept shelf.
  const [keeping, setKeeping] = useState<DeletePreview | null>(null);
  const keepAsk = useRef(0);
  const agent = agentById(chat.agent);
  const scope = scopeKind(chat.domain_scopes);
  const turns = chat.turn_count ?? fb.sessions.find((s) => s.id === chat.id)?.turn_count;
  const archived = chat.status === "archived";
  const facts = [
    agent.label,
    `started ${DAY.format(new Date(chat.created_at))}`,
    turns ? `${turns} ${turns === 1 ? "turn" : "turns"}` : "",
  ].filter(Boolean);

  function saveName(): void {
    const title = draft.trim();
    setRenaming(false);
    if (title && title !== chat.title) fb.rename(chat.id, title);
  }

  const setPolicy = fb.setPolicy;
  const days = chat.retention_days ?? null;
  const action = chat.retention_action ?? "archive";
  const used = chat.context_tokens ?? null;
  const win = chat.context_window ?? null;
  return (
    <div className="panel-body cp-settings">
      <div className="cp-group">
        <div className="cp-hero">
          {renaming ? (
            <input
              className="cp-name-in"
              aria-label="Chat name"
              value={draft}
              // biome-ignore lint/a11y/noAutofocus: the owner just tapped Rename to type here
              autoFocus
              onChange={(e) => setDraft(e.target.value)}
              onBlur={saveName}
              onKeyDown={(e) => {
                if (e.key === "Enter") saveName();
                if (e.key === "Escape") setRenaming(false);
              }}
            />
          ) : (
            <span className="cp-meta">
              <b className="cp-name">{chat.title || "Untitled chat"}</b>
              <small>{facts.join(" · ")}</small>
            </span>
          )}
          {!renaming && (
            <button
              type="button"
              className="plan-mini"
              onClick={() => {
                setDraft(chat.title);
                setRenaming(true);
              }}
            >
              Rename
            </button>
          )}
        </div>
        {agent.readsKb && (
          <Row title="Can read">
            <button type="button" className="plan-mini" onClick={() => setScoping(true)}>
              {scope.label}
            </button>
          </Row>
        )}
        <Row
          title="Public link"
          hint={
            chat.shared
              ? "On. Anyone with the link can read this chat."
              : pastChats
                ? "Off. Turning it on stops this chat searching past chats."
                : "Off."
          }
        >
          <button type="button" className="plan-mini" onClick={() => setSharing(true)}>
            {chat.shared ? "Manage" : "Create"}
          </button>
        </Row>
      </div>

      {(chat.search_eligible || pastChats || chat.could_search_chats) && (
        <>
          <p className="cp-sec">Search</p>
          <div className="cp-group">
            {chat.search_eligible && (
              <SearchableSwitch
                className="cp-switch"
                on={chat.searchable ?? false}
                hint={
                  chat.searchable
                    ? "Only when you ask, and only after you allow it."
                    : "Barred. No other chat can find it."
                }
                onChange={(on) => fb.setSearchable(chat.id, on)}
              />
            )}
            {chat.past_chats_never ? (
              <Row
                title="Jerv searching your past chats"
                hint="Never. Jerv won’t ask to search them in this chat."
              />
            ) : (
              pastChats && <PastChatsRow st={pastChats} />
            )}
            {chat.could_search_chats && setPolicy && (
              <Choice
                label="Jerv searching your past chats"
                options={[
                  { key: "ask", label: "Ask each time" },
                  { key: "never", label: "Never" },
                ]}
                value={chat.past_chats_never ? "never" : "ask"}
                onPick={(k) => setPolicy(chat.id, { past_chats_never: k === "never" })}
              />
            )}
          </div>
        </>
      )}

      {setPolicy && !chat.parent_session_id && (
        <>
          <p className="cp-sec">Keep this chat</p>
          <div className="cp-group">
            <Row
              title="Keep for"
              hint="Counted from the last message. Set the default for new chats in Settings."
            />
            <Choice
              label="Keep this chat"
              options={RETENTION_DAYS.map((d) => ({ key: String(d), label: keepLabel(d) }))}
              value={String(days)}
              onPick={(k) =>
                setPolicy(chat.id, { retention_days: k === "null" ? null : Number(k) })
              }
            />
            {days !== null && (
              <>
                <Row
                  title="When it runs out"
                  hint={
                    action === "delete"
                      ? "Deleting takes its artifacts with it. A reminder still to go off holds it."
                      : "A reminder still to go off holds it."
                  }
                />
                <Choice
                  label="When it runs out"
                  options={[
                    { key: "archive", label: "Archive it" },
                    { key: "delete", label: "Delete it", warn: true },
                  ]}
                  value={action}
                  onPick={(k) =>
                    setPolicy(chat.id, { retention_action: k === "delete" ? "delete" : "archive" })
                  }
                />
                <Row title="Next">
                  <output className="cp-val">{nextLapse(chat, days, action)}</output>
                </Row>
              </>
            )}
          </div>
        </>
      )}

      {used !== null && win ? (
        <>
          <p className="cp-sec">Memory</p>
          <div className="cp-group">
            <Row
              title="Context"
              hint={`${fmtTokens(used)} of ${fmtTokens(win)} · ${Math.round((used / win) * 100)}%`}
            />
          </div>
        </>
      ) : null}

      <div className="cp-danger">
        <button
          type="button"
          className="plan-mini"
          onClick={() => {
            if (archived) {
              fb.unarchive(chat.id);
            } else {
              fb.archive(chat.id);
              onClose();
            }
          }}
        >
          {archived ? "Unarchive" : "Archive now"}
        </button>
        <button
          type="button"
          className={`plan-mini cp-delete${confirmDelete ? " armed" : ""}`}
          onClick={() => {
            if (!confirmDelete) {
              setConfirmDelete(true);
              setKeeping(null);
              const ask = ++keepAsk.current;
              api
                .deletePreview(chat.id)
                // Unread, the note says how Keep works rather than guess a count.
                .catch(() => ({ kept: 0, images: 0, tracks: 0, videos: 0 }))
                .then((n) => {
                  if (ask === keepAsk.current) setKeeping(n);
                });
              return;
            }
            onClose();
            fb.remove(chat.id);
          }}
        >
          {confirmDelete ? "Tap again to delete" : "Delete chat"}
        </button>
      </div>
      {confirmDelete && keeping !== null && <p className="cp-delete-note">{deleteNote(keeping)}</p>}

      {scoping && (
        <ScopeSheet
          sheetTitle="Change scope"
          lead="Adjust what this chat can read — scope is a rail you nudge, not frozen at the start."
          seed={chat.domain_scopes}
          actionLabel="Save scope"
          onClose={() => setScoping(false)}
          onSubmit={(next) => {
            fb.rescope(chat.id, next);
            setScoping(false);
          }}
        />
      )}
      {sharing && (
        <ChatShareSheet
          session={chat}
          onClose={() => setSharing(false)}
          onChanged={fb.reloadSessions}
        />
      )}
    </div>
  );
}

function fmtTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n % 1_000_000 === 0 ? 0 : 1)}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}K`;
  return String(n);
}

/** Whether jerv may search past chats here. A grant is only ever given on an ask in the chat,
 * so this shows it and takes it back; it never grants one. */
function PastChatsRow({ st }: { st: PastChats }): ReactNode {
  const waiting = st.ask?.state === "waiting";
  return (
    <>
      <Row
        title="Jerv searching your past chats"
        hint={
          st.linked
            ? "Off while this chat has a public link."
            : waiting
              ? "Jerv is asking in the chat now."
              : st.allowed
                ? "Allowed for the rest of this chat."
                : "Asks you in the chat each time."
        }
      >
        {st.allowed ? (
          <button type="button" className="plan-mini" disabled={st.busy} onClick={st.stop}>
            Stop
          </button>
        ) : (
          <output className={`plan-chip${waiting ? " flag-not_approved" : ""}`}>
            {st.linked ? "Off" : waiting ? "Needs your OK" : "Asks first"}
          </output>
        )}
      </Row>
      {st.error && <p className="pc-error">{st.error}</p>}
    </>
  );
}

function SubAgents({
  fb,
  parentId,
  kids,
  onOpen,
}: {
  fb: FullBrain;
  parentId: string | null;
  kids: AgentSession[];
  onOpen: (s: AgentSession) => void;
}): ReactNode {
  if (kids.length === 0) {
    return (
      <div className="panel-body">
        <div className="panel-empty">
          No sub agents yet. When this chat sends off a helper or a builder, it shows here.
        </div>
      </div>
    );
  }
  // A sub agent works inside its parent's turn, as the Chats rail reads it: a run row still saying
  // running after that turn ended is a stale read, not a sub agent at work.
  const running = new Set(fb.activeTurns.map((t) => t.sessionId));
  const parentLive = parentId !== null && running.has(parentId);
  const working = kids.filter(
    (k) => running.has(k.id) || (parentLive && k.last_run_status === "running"),
  );
  const rest = kids.filter((k) => !working.includes(k));
  const row = (k: AgentSession) => {
    const live = working.includes(k);
    const failed = !live && k.last_run_status === "error";
    const turns = k.turn_count ?? 0;
    return (
      <button key={k.id} type="button" className="cp-row cp-kid" onClick={() => onOpen(k)}>
        <span className="cp-meta">
          <b>{k.title || agentById(k.agent).label}</b>
          <small>
            {[agentById(k.agent).label, turns ? `${turns} ${turns === 1 ? "turn" : "turns"}` : ""]
              .filter(Boolean)
              .join(" · ")}
          </small>
        </span>
        <output
          className={`plan-chip${live ? " flag-not_approved" : failed ? " flag-failed" : " flag-approved"}`}
        >
          {live ? "Working" : failed ? "Failed" : "Done"}
        </output>
        <span className="cp-chev" aria-hidden="true">
          ›
        </span>
      </button>
    );
  };
  return (
    <div className="panel-body cp-settings">
      {working.length > 0 && (
        <>
          <p className="cp-sec">Working</p>
          <div className="cp-group">{working.map(row)}</div>
        </>
      )}
      {rest.length > 0 && (
        <>
          <p className="cp-sec">Done</p>
          <div className="cp-group">{rest.map(row)}</div>
        </>
      )}
      <p className="cp-note">
        Every sub agent this chat sent off. A tap opens its own chat; what they make lands on the
        Artifacts tab too.
      </p>
    </div>
  );
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The delete prompt's line: what moves to Kept, and what goes with the chat for good. */
export function deleteNote(p: DeletePreview): string {
  const kept =
    p.kept > 0
      ? `${plural(p.kept, "kept artifact moves", "kept artifacts move")} to Kept.`
      : "Tag an artifact 📌 Keep first to save it past this chat.";
  const media = [
    p.images && plural(p.images, "picture", "pictures"),
    p.tracks && plural(p.tracks, "track", "tracks"),
    p.videos && plural(p.videos, "video", "videos"),
  ].filter((m): m is string => Boolean(m));
  const last = media.pop();
  if (last === undefined) return kept;
  const list = media.length ? `${media.join(", ")} and ${last}` : last;
  const one = !media.length && last.startsWith("1 ");
  return `${kept} ${list} ${one ? "goes" : "go"} with it for good.`;
}
