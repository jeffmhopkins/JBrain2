// The left-swipe panel of a chat, tabbed (owner 2026-12-21; mock docs/mocks/chat-panel-tabs/):
// Artifacts is the shelf as it was, Settings gathers what is otherwise scattered over the Chats
// rail and the composer (name, read scope, public link, reasoning, past-chat search,
// cameras, the TVs jerv casts to without asking, archive, delete) as one line per setting
// whose sheet holds its choices (owner's pick A of docs/mocks/chat-settings/, 2026-12-23),
// and Sub agents lists the helpers and builders this chat started, and under Other chats the messages it sent other chats (↗) or was sent (↙)
// (option A, docs/mocks/cross-chat/), and Tasks lists what this chat runs on its own: its
// watches, future tasks and widgets (WIDGETS_PLAN.md §7, layout A of
// docs/mocks/widgets/tasks-tab.html). Every control here saves at once through the same calls
// the Chats rail and the chat's cards make, so they never disagree.

import { type ReactNode, useContext, useEffect, useRef, useState } from "react";
import { ApiError, type DeletePreview, api } from "../api/client";
import { fmtContext } from "../components/ContextSheet";
import { PickOne } from "../components/PickOne";
import { Settle } from "../components/Settle";
import { ArtifactsPanel } from "./ArtifactsPanel";
import { ChatCamerasSection } from "./ChatCameras";
import { ChatShareSheet } from "./ChatShareSheet";
import { ChatTasks, useChatTasks } from "./ChatTasks";
import { ChatTvsSection } from "./ChatTvs";
import { ConversationModel } from "./ConversationModel";
import { FutureTasksSection } from "./FutureTasks";
import { HealthStatsSection } from "./HealthStats";
import { LocationAccessSection } from "./LocationAccess";
import { type PastChats, PastChatsContext, SearchableSwitch } from "./PastChats";
import { ScopeSheet, agentById, scopeKind } from "./SessionsPanel";
import { SettingRow, SettingSheet } from "./SettingRow";
import { SharedPadsSection } from "./SharedPads";
import {
  type AgentSession,
  type ChatRelay,
  RETENTION_DAYS,
  type RetentionAction,
  type SessionPolicy,
} from "./types";
import type { ChatPanelTab, FullBrain } from "./useFullBrain";
import { requestWatchJump } from "./watchJump";

const TABS: { id: ChatPanelTab; label: string }[] = [
  { id: "artifacts", label: "Artifacts" },
  { id: "settings", label: "Settings" },
  { id: "subagents", label: "Sub agents" },
  { id: "tasks", label: "Tasks" },
];

interface Props {
  fb: FullBrain;
  onClose: () => void;
  shown: boolean;
}

export function ChatPanel({ fb, onClose, shown }: Props): ReactNode {
  // The open chat's past-chat search, where jerv can search: its grant shows in Settings.
  const pastChats = useContext(PastChatsContext);
  // Held by useFullBrain, so the omnibox's long-press can open this panel on Settings.
  const tab = fb.chatTab;
  const setTab = fb.setChatTab;
  const chat = fb.active;
  const children = chat ? fb.sessions.filter((s) => s.parent_session_id === chat.id) : [];
  const relays = useChatRelays(chat?.id ?? null, shown, fb.busy);
  const tasks = useChatTasks(chat?.id ?? null, chat?.agent, shown, fb.busy);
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
          const count =
            t.id === "subagents"
              ? children.length + relays.length
              : t.id === "tasks"
                ? tasks.count
                : 0;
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
          onOpenChat={(id) => {
            onClose();
            fb.openLinked(id);
          }}
          bare
        />
      </div>
      {/* Settings reads its rows as it opens, so it holds its first paint until those reads
          are in (a chat switched to remounts it). */}
      {tab === "settings" && (
        <Settle
          key={chat?.id ?? ""}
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
        </Settle>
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
            relays={relays}
            onOpen={(s) => {
              onClose();
              fb.openChild(s.id);
            }}
            onOpenChat={(id) => {
              onClose();
              fb.openLinked(id);
            }}
          />
        </div>
      )}
      {tab === "tasks" && (
        <div className="cp-pane" id="cp-pane-tasks" role="tabpanel" aria-labelledby="cp-tab-tasks">
          <ChatTasks
            chatId={chat?.id ?? null}
            data={tasks}
            ask={(text, widgetId) => fb.send(text, { widgetAsk: widgetId })}
            onJump={(w) => {
              onClose();
              requestWatchJump(w.session_id, w.id);
            }}
          />
        </div>
      )}
    </section>
  );
}

const DAY = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });

function keepLabel(days: number | null): string {
  if (days === null) return "Forever";
  return days === 365 ? "1 year" : `${days} days`;
}

/** "Archives Jan 5" read mid-line, the month keeping its capital. */
function lowerFirst(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1);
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

/** Read answers aloud, this chat's own (it moved here from Server settings → Voice, owner
 * 2026-12-31): the play button on its answers, and the wall speaking its turns. */
export function ReadAloudSwitch({
  chat,
  setPolicy,
}: {
  chat: AgentSession;
  setPolicy: (id: string, policy: SessionPolicy) => void;
}): ReactNode {
  const on = chat.read_aloud !== false;
  return (
    <div className="settings-switch-row cp-switch">
      <span className="settings-meta">
        <b>Read answers aloud</b>
        <br />
        {on
          ? "A play button on each answer, and the wall speaks this chat."
          : "No play button here, and the wall stays quiet for this chat."}
      </span>
      <button
        type="button"
        role="switch"
        aria-label="Read answers aloud in this chat"
        aria-checked={on}
        className={`settings-switch${on ? " on" : ""}`}
        onClick={() => setPolicy(chat.id, { read_aloud: !on })}
      >
        <span className="knob" />
      </button>
    </div>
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
  // The sheet a row of this tab opened; the rows that need loaded state open their own.
  const [sheet, setSheet] = useState<"search" | "findable" | "keep" | null>(null);
  const [searchError, setSearchError] = useState("");
  const searchBusy = useRef(false);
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
  const searchPolicy = chat.could_search_chats && setPolicy !== null;

  // Always allow is the grant the card's "Allow for the rest of this chat" gives, so Ask each
  // time from it is Stop; the server lifts a Never as it grants.
  async function pickSearch(key: string): Promise<void> {
    // One at a time: a quick Always then Ask could otherwise land in either order.
    if (searchBusy.current) return;
    searchBusy.current = true;
    setSearchError("");
    try {
      if (key === "never") {
        setPolicy?.(chat.id, { past_chats_never: true });
        return;
      }
      if (key === "always") {
        await api.allowPastChats(chat.id);
      } else if (chat.past_chats_never) {
        setPolicy?.(chat.id, { past_chats_never: false });
        return;
      } else {
        await api.stopPastChats(chat.id);
      }
      fb.reloadSessions();
    } catch (err) {
      setSearchError(err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.");
    } finally {
      searchBusy.current = false;
    }
  }

  // The composer meter's own reading, so the two never show different counts. A fresh chat's
  // seeded 0 is the composer's capacity hint, not a fill worth showing.
  const meter = fb.usage;
  const fill = meter && meter.window > 0 && meter.used > 0 ? meter : null;
  const showSearch = chat.past_chats_never || pastChats !== null || searchPolicy;
  const searchPick = chat.past_chats_never ? "never" : chat.past_chats_allowed ? "always" : "ask";
  const close = () => setSheet(null);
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
        {fill && (
          <div className="cp-mem">
            <span className="cp-mem-l">
              <span>Memory used</span>
              <span>
                {`${fmtContext(fill.used, fill.window)} of ${fmtContext(fill.window, fill.window)} · ${Math.round(Math.min(fill.used / fill.window, 1) * 100)}%`}
              </span>
            </span>
            <span className="cp-mem-bar" aria-hidden="true">
              <span style={{ width: `${Math.min(fill.used / fill.window, 1) * 100}%` }} />
            </span>
          </div>
        )}
      </div>

      {/* A row that has nothing to show here (no cameras, a route that doesn't reason) draws
          nothing, so the CSS hides a card left empty and its heading. */}
      <p className="cp-sec">What {agent.label} can do here</p>
      <div className="cp-group">
        <FutureTasksSection chat={chat} setPolicy={setPolicy} />
        <HealthStatsSection chat={chat} setPolicy={setPolicy} />
        <LocationAccessSection chat={chat} setPolicy={setPolicy} />
        <ConversationModel effort={fb.effortOverride} onChooseEffort={fb.setEffortOverride} />
        {showSearch && (
          <SettingRow
            title="Search your past chats"
            value={pastValue(chat, pastChats)}
            changed={pastValue(chat, pastChats) !== "Asks first"}
            onOpen={() => setSheet("search")}
          />
        )}
        {chat.agent === "jerv" && !chat.parent_session_id && (
          <SharedPadsSection sessionId={chat.id} publicLink={chat.shared ?? false} />
        )}
        {chat.agent === "jerv" && !chat.parent_session_id && !archived && (
          <ChatCamerasSection chatId={chat.id} />
        )}
        {chat.agent === "jerv" && !chat.parent_session_id && !archived && (
          <ChatTvsSection chatId={chat.id} />
        )}
        {agent.readsKb && (
          <SettingRow
            title="Can read"
            value={scope.label.charAt(0).toUpperCase() + scope.label.slice(1)}
            onOpen={() => setScoping(true)}
          />
        )}
      </div>

      {setPolicy && !chat.parent_session_id && (
        <>
          <p className="cp-sec">Hearing it</p>
          <div className="cp-group">
            <ReadAloudSwitch chat={chat} setPolicy={setPolicy} />
          </div>
        </>
      )}

      <p className="cp-sec">Who can see it</p>
      <div className="cp-group">
        <SettingRow
          title="Public link"
          value={chat.shared ? "On" : "Off"}
          changed={chat.shared === true}
          onOpen={() => setSharing(true)}
        />
        {chat.search_eligible && (
          <SettingRow
            title="Other chats can search this"
            value={chat.searchable ? "On" : "Off"}
            onOpen={() => setSheet("findable")}
          />
        )}
      </div>

      {setPolicy && !chat.parent_session_id && (
        <>
          <p className="cp-sec">Housekeeping</p>
          <div className="cp-group">
            <SettingRow
              title="Keep this chat"
              value={
                days === null
                  ? "Forever"
                  : `${keepLabel(days)} · ${lowerFirst(nextLapse(chat, days, action))}`
              }
              onOpen={() => setSheet("keep")}
            />
          </div>
        </>
      )}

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

      {sheet === "search" && (
        <SettingSheet
          title="Jerv searching your past chats"
          hint={pastHint(chat, pastChats)}
          onClose={close}
        >
          {searchPolicy && (
            <PickOne
              label="Jerv searching your past chats"
              options={[
                { key: "ask", label: "Ask each time" },
                { key: "always", label: "Always allow" },
                { key: "never", label: "Never" },
              ]}
              value={searchPick}
              onPick={(k) => void pickSearch(k)}
            />
          )}
          {/* Without the pick, Stop is how a grant from the card is taken back. */}
          {!searchPolicy && !chat.past_chats_never && pastChats?.allowed && (
            <button
              type="button"
              className="plan-mini"
              disabled={pastChats.busy}
              onClick={pastChats.stop}
            >
              Stop
            </button>
          )}
          {pastChats?.error && <p className="pc-error">{pastChats.error}</p>}
          {searchError && <p className="pc-error">{searchError}</p>}
        </SettingSheet>
      )}
      {sheet === "findable" && (
        <SettingSheet title="Other chats can search this" onClose={close}>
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
        </SettingSheet>
      )}
      {sheet === "keep" && setPolicy && (
        <SettingSheet title="Keep this chat" onClose={close}>
          <p className="cp-sheet-label">Keep for</p>
          <PickOne
            label="Keep this chat"
            options={RETENTION_DAYS.map((d) => ({ key: String(d), label: keepLabel(d) }))}
            value={String(days)}
            onPick={(k) => setPolicy(chat.id, { retention_days: k === "null" ? null : Number(k) })}
          />
          <p className="cp-sheet-hint">
            Counted from the last message. Set the default for new chats in Settings.
          </p>
          {days !== null && (
            <>
              <p className="cp-sheet-label">When it runs out</p>
              <PickOne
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
              <p className="cp-sheet-hint">
                {action === "delete"
                  ? "Deleting takes its artifacts with it. A reminder still to go off holds it."
                  : "A reminder still to go off holds it."}{" "}
                {nextLapse(chat, days, action)}.
              </p>
            </>
          )}
        </SettingSheet>
      )}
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
          note={
            pastChats && !chat.shared
              ? "Turning it on stops this chat searching past chats."
              : undefined
          }
          onClose={() => setSharing(false)}
          onChanged={fb.reloadSessions}
        />
      )}
    </div>
  );
}

/** The past-chat search row's value: what jerv does now, the waiting ask first. */
function pastValue(chat: AgentSession, st: PastChats | null): string {
  if (chat.past_chats_never) return "Never";
  if (st?.linked) return "Off";
  if (st?.ask?.state === "waiting") return "Needs your OK";
  return st?.allowed || chat.past_chats_allowed ? "Allowed" : "Asks first";
}

/** What the current past-chat search setting means, under the sheet's pick. */
function pastHint(chat: AgentSession, st: PastChats | null): string {
  if (chat.past_chats_never) return "Never. Jerv won’t ask to search them in this chat.";
  if (st?.linked) return "Off while this chat has a public link.";
  if (st?.ask?.state === "waiting") return "Jerv is asking in the chat now.";
  if (st?.allowed || chat.past_chats_allowed) return "Allowed for the rest of this chat.";
  return "Asks you in the chat each time.";
}

/** This chat's messages with other chats, read when the panel opens and after each turn. */
function useChatRelays(chatId: string | null, shown: boolean, busy: boolean): ChatRelay[] {
  const [got, setGot] = useState<{ chat: string; relays: ChatRelay[] } | null>(null);
  const relays = got && got.chat === chatId ? got.relays : [];
  const moving = relays.some(
    (r) => r.state === "sent" || r.state === "read" || r.reply_state === "due",
  );
  // A turn starting or ending is what changes a message on this side, so it re-reads on both;
  // while one is on its way it re-reads every few seconds too, as the other chat moves it.
  // biome-ignore lint/correctness/useExhaustiveDependencies: busy is the re-read trigger
  useEffect(() => {
    if (!chatId || !shown) return;
    let live = true;
    const read = () =>
      api.chatRelays(chatId).then(
        (got) => live && setGot({ chat: chatId, relays: got }),
        () => undefined,
      );
    void read();
    const every = moving ? setInterval(read, 5000) : null;
    return () => {
      live = false;
      if (every) clearInterval(every);
    };
  }, [chatId, shown, busy, moving]);
  return relays;
}

const RELAY_FLAG: Record<ChatRelay["state"], [string, string]> = {
  waiting: ["Needs your OK", "flag-not_approved"],
  replaced: ["Replaced", "flag-failed"],
  declined: ["Canceled", "flag-failed"],
  sent: ["Sent", "flag-not_approved"],
  taken_back: ["Taken back", "flag-failed"],
  read: ["Working", "flag-not_approved"],
  done: ["Answered", "flag-approved"],
  failed: ["Failed", "flag-failed"],
};

function OtherChats({
  here,
  relays,
  onOpenChat,
}: {
  here: string;
  relays: ChatRelay[];
  onOpenChat: (id: string) => void;
}): ReactNode {
  return (
    <>
      <p className="cp-sec">Other chats</p>
      <div className="cp-group">
        {relays.map((r) => {
          const out = r.from_chat.id === here;
          const other = out ? r.to : r.from_chat;
          const [label, flag] = RELAY_FLAG[r.state];
          const when = r.asked_at
            ? new Date(r.asked_at).toLocaleDateString(undefined, {
                month: "short",
                day: "numeric",
              })
            : "";
          const words = r.words.length > 60 ? `${r.words.slice(0, 60)}…` : r.words;
          return (
            <button
              key={r.id}
              type="button"
              className="cp-row cp-kid cp-relay"
              aria-label={`${out ? "Asked" : "Asked by"} ${other.title || "a chat"}: ${label}`}
              onClick={() => onOpenChat(other.id)}
            >
              <span className="cp-relay-dir" aria-hidden="true">
                {out ? "↗" : "↙"}
              </span>
              <span className="cp-meta">
                <b>{other.title || "Untitled chat"}</b>
                <small>{[`“${words}”`, when].filter(Boolean).join(" · ")}</small>
              </span>
              <output className={`plan-chip ${flag}`}>{label}</output>
              <span className="cp-chev" aria-hidden="true">
                ›
              </span>
            </button>
          );
        })}
      </div>
    </>
  );
}

function SubAgents({
  fb,
  parentId,
  kids,
  relays,
  onOpen,
  onOpenChat,
}: {
  fb: FullBrain;
  parentId: string | null;
  kids: AgentSession[];
  relays: ChatRelay[];
  onOpen: (s: AgentSession) => void;
  onOpenChat: (id: string) => void;
}): ReactNode {
  const others =
    parentId && relays.length > 0 ? (
      <OtherChats here={parentId} relays={relays} onOpenChat={onOpenChat} />
    ) : null;
  if (kids.length === 0) {
    return others ? (
      <div className="panel-body cp-settings">
        {others}
        <p className="cp-note">
          ↗ chats this one asked, ↙ chats that asked this one. A tap opens that chat.
        </p>
      </div>
    ) : (
      <div className="panel-body">
        <div className="panel-empty">
          No sub agents yet. When this chat sends off a helper or a builder, or messages another
          chat, it shows here.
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
      {/* One list, working first: each row's chip already says its state, so headings over
          it only repeated the chips. */}
      <div className="cp-group">{[...working, ...rest].map(row)}</div>
      {others}
      {others && (
        <p className="cp-note">
          ↗ chats this one asked, ↙ chats that asked this one. A tap opens that chat.
        </p>
      )}
    </div>
  );
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The delete prompt's line: what moves to Kept, and what goes with the chat for good. */
export function deleteNote(p: DeletePreview): string {
  const kept =
    p.kept > 0
      ? `${plural(p.kept, "kept artifact moves", "kept artifacts move")} to Kept.`
      : "Tag an artifact Keep first to save it past this chat.";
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
