// Jerv searching the owner's past chats (docs/archive/CHAT_SEARCH_PLAN.md; the screens are
// docs/mocks/chat-search/): the pull-up sheet that asks and shows what is allowed, the pill that
// reopens it, the "future chats can search this one" switch, and the card of what a search found.
// The server holds every rule here; this only shows its answers and sends the owner's.

import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { ApiError, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { SearchIcon } from "../components/icons";
import type { TranscriptMessage } from "./transcript";
import type { PastChatAnswer, PastChatAsk, ViewPayload } from "./types";
import type { FullBrain } from "./useFullBrain";
import type { ViewProps } from "./views/registry";

const ASK_VIEW = "past_chats_ask";
const RESULTS_VIEW = "past_chats_results";

export function SearchOffIcon({ size = 12 }: { size?: number }): ReactNode {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="11" cy="11" r="6.5" />
      <path d="m16 16 4.5 4.5M4 20 20 4" />
    </svg>
  );
}

/** Whether later chats may find this one. Drawn only where the server says one ever could. */
export function SearchableSwitch({
  on,
  hint,
  onChange,
  className = "",
}: {
  on: boolean;
  hint: string;
  onChange: (on: boolean) => void;
  className?: string;
}): ReactNode {
  return (
    <div className={`settings-switch-row pc-row ${className}`}>
      <span className="settings-meta">
        <b>Future chats can search this one</b>
        <br />
        {hint}
      </span>
      <button
        type="button"
        role="switch"
        aria-label="Future chats can search this one"
        aria-checked={on}
        className={`settings-switch${on ? " on" : ""}`}
        onClick={() => onChange(!on)}
      >
        <span className="knob" />
      </button>
    </div>
  );
}

// --- the ask in the open chat ------------------------------------------------------------

/** The newest time jerv asked in this chat, and whether the owner has written since. */
export function latestAsk(
  messages: readonly TranscriptMessage[],
): { id: string; movedOn: boolean } | null {
  let movedOn = false;
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const m = messages[i];
    if (!m) continue;
    const view = m.views.findLast((v) => v.view === ASK_VIEW);
    if (view && typeof view.data.ask_id === "string") return { id: view.data.ask_id, movedOn };
    if (m.role === "user") movedOn = true;
  }
  return null;
}

// The asks the sheet already opened for, so a reload or a return never pops one again.
const SEEN_KEY = "jbrain.pastChatAsksSeen";
const SEEN_MAX = 50;

/** True the first time only. */
function firstSight(key: string): boolean {
  try {
    const raw = JSON.parse(localStorage.getItem(SEEN_KEY) ?? "[]");
    const seen: unknown[] = Array.isArray(raw) ? raw : [];
    if (seen.includes(key)) return false;
    localStorage.setItem(SEEN_KEY, JSON.stringify([...seen, key].slice(-SEEN_MAX)));
  } catch {
    // Storage full or blocked: it may open again on a reload, nothing worse.
  }
  return true;
}

const LOST_REPLY_POLL_MS = 3000;

export interface PastChats {
  /** False where there is nothing to show: no chat open, or one that can't ask. */
  shown: boolean;
  /** The ask the sheet is about, while it still needs or explains something. */
  ask: PastChatAsk | null;
  allowed: boolean;
  open: boolean;
  setOpen: (open: boolean) => void;
  busy: boolean;
  error: string;
  answer: (answer: PastChatAnswer) => void;
  /** Start the reply an answer already given allows. */
  resume: () => void;
  stop: () => void;
}

/** The open chat's past-chat search. */
export function usePastChats(fb: FullBrain, onScreen: boolean): PastChats {
  const chat = onScreen && fb.active?.can_search_chats ? fb.active : null;
  const chatId = chat?.id ?? null;
  const latest = chat ? latestAsk(fb.messages) : null;
  const askId = latest?.id ?? null;
  // `settled`: read while no turn was running, so "ready" means its reply really isn't coming.
  const [read, setRead] = useState<{ ask: PastChatAsk; settled: boolean } | null>(null);
  const newestRead = useRef(0);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // What is on screen now: an answer still on its way when the owner opens another chat must not
  // put its news there.
  const shownAsk = useRef(askId);
  shownAsk.current = askId;
  const shownChat = useRef(chatId);
  shownChat.current = chatId;

  const reload = useCallback(async () => {
    if (askId === null || shownAsk.current !== askId) return;
    newestRead.current += 1;
    const mine = newestRead.current;
    try {
      const ask = await api.pastChatAsk(askId);
      if (mine === newestRead.current) setRead({ ask, settled: !fb.busy });
    } catch {
      // Offline: what is on screen stands until the next look.
    }
  }, [askId, fb.busy]);
  // An answer given on another device, or the reply it started settling, changes the state.
  useEffect(() => {
    void reload();
    const look = () => {
      if (document.visibilityState === "visible") void reload();
    };
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, [reload]);
  // A reply that failed at once can come and go between two draws, so `busy` never moved.
  useEffect(() => {
    if (read && !read.settled && !fb.busy) void reload();
  }, [read, fb.busy, reload]);
  // The box is still on a reply this screen lost sight of (its first answer never came back):
  // look until it ends, then show it.
  const lost = read !== null && read.ask.id === askId && read.settled && !fb.busy;
  const lostReply = lost && read.ask.state === "running";
  // biome-ignore lint/correctness/useExhaustiveDependencies: `fb` is new on every render; the reply being lost is the trigger
  useEffect(() => {
    if (!lostReply) return;
    const id = window.setInterval(() => void reload(), LOST_REPLY_POLL_MS);
    return () => {
      window.clearInterval(id);
      fb.reloadTranscript();
    };
  }, [lostReply]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: another chat's sheet closes with it
  useEffect(() => {
    setOpen(false);
    setError("");
  }, [chatId]);

  const current = read !== null && read.ask.id === askId ? read.ask : null;
  // While a turn runs, "ready" is only this screen not having seen the claim yet; a turn that
  // kept the reply from starting has said so in `error`.
  const starting = current?.state === "ready" && fb.busy && !error;
  const pending = current?.state === "waiting" || (current?.state === "ready" && !starting);
  const explains = current?.state === "lapsed" || current?.state === "unfinished";
  // A question he hasn't answered stays; the rest is only news until he writes again.
  const ask =
    current && (current.state === "waiting" || ((pending || explains) && !latest?.movedOn))
      ? current
      : null;
  const popFor =
    ask && pending && read?.settled && !fb.busy && !busy ? `${ask.id}:${ask.state}` : "";
  useEffect(() => {
    if (popFor && firstSight(popFor)) setOpen(true);
  }, [popFor]);

  async function act(work: () => Promise<void>): Promise<void> {
    const from = chatId;
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (err) {
      if (shownChat.current !== from) return;
      setError(err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.");
      void reload();
    } finally {
      setBusy(false);
    }
  }

  async function start(id: string): Promise<void> {
    // The chat can be busy with a turn the desk panel started: the sheet keeps Continue.
    if (!(await fb.send("", { chatSearchAsk: id }))) {
      setError("Jerv is busy. Press Continue when it’s done.");
      return;
    }
    setOpen(false);
  }

  return {
    shown: chat !== null,
    ask,
    allowed: chat?.past_chats_allowed ?? false,
    open,
    setOpen: (next) => {
      setError("");
      setOpen(next);
    },
    busy,
    error,
    answer: (given) =>
      void act(async () => {
        if (!ask) return;
        const answered = await api.answerPastChatAsk(ask.id, given);
        if (given === "chat") fb.reloadSessions();
        // He opened another chat meanwhile: this one offers Continue when he is back.
        if (shownAsk.current !== ask.id) return;
        await start(ask.id);
        if (shownAsk.current === ask.id) setRead({ ask: answered, settled: false });
      }),
    resume: () => void act(async () => (ask ? start(ask.id) : undefined)),
    stop: () =>
      void act(async () => {
        if (chatId === null) return;
        await api.stopPastChats(chatId);
        fb.reloadSessions();
        await reload();
      }),
  };
}

export function PastChatsPill({ fb, st }: { fb: FullBrain; st: PastChats }): ReactNode {
  const asking = st.ask?.state === "waiting" || st.ask?.state === "ready";
  const barred = fb.active?.search_eligible && !fb.active.searchable;
  const label = asking ? "search?" : st.allowed ? "past chats" : "";
  const flag = asking ? " flag-not_approved" : st.allowed ? " flag-approved" : "";
  const spoken = asking
    ? "Past chats: jerv is asking to search"
    : st.allowed
      ? "Past chats: allowed in this conversation"
      : barred
        ? "Past chats: this chat is barred from search"
        : "Past chats";
  return (
    <button
      type="button"
      className={`plan-pill pc-pill${flag}`}
      aria-label={spoken}
      onClick={() => st.setOpen(true)}
    >
      {!label && barred ? <SearchOffIcon size={14} /> : <SearchIcon size={14} />}
      {label}
    </button>
  );
}

// --- the sheet ----------------------------------------------------------------------------

function heading(st: PastChats): { title: string; chip: string; flag: string } {
  const amber = " flag-not_approved";
  const green = " flag-approved";
  switch (st.ask?.state) {
    case "waiting":
      return { title: "Let jerv search your past chats?", chip: "Needs your OK", flag: amber };
    case "ready":
      return st.ask.answer === "no"
        ? { title: "Searching past chats", chip: "Not allowed", flag: "" }
        : { title: "Searching past chats", chip: "Allowed", flag: green };
    case "lapsed":
      return { title: "Searching past chats", chip: "Expired", flag: "" };
    case "unfinished":
      return { title: "Searching past chats", chip: "Didn’t finish", flag: "" };
  }
  return st.allowed
    ? { title: "Searching past chats", chip: "Allowed", flag: green }
    : { title: "Searching past chats", chip: "Asks first", flag: "" };
}

/** One line and the button that acts on it, as the Plan sheet's running step reads. */
function Act({
  text,
  button,
  onPress,
  disabled,
}: {
  text: string;
  button: string;
  onPress: () => void;
  disabled: boolean;
}): ReactNode {
  return (
    <div className="plan-resume pc-on">
      <span className="plan-resume-body">
        <span className="plan-resume-txt">{text}</span>
      </span>
      <button type="button" className="plan-mini" disabled={disabled} onClick={onPress}>
        {button}
      </button>
    </div>
  );
}

function SheetBody({ fb, st }: { fb: FullBrain; st: PastChats }): ReactNode {
  const { ask, busy } = st;
  if (ask?.state === "waiting") {
    return (
      <>
        <div className="plan-body">
          <p>
            Looking for <b>{ask.words}</b>.
          </p>
          <p className="pc-note">
            Barred chats are never searched. Jerv can keep using what it finds in this chat.
          </p>
        </div>
        <div className="pc-acts">
          <button
            type="button"
            className="plan-approve"
            disabled={busy}
            onClick={() => st.answer("once")}
          >
            Allow
            <small>This reply only</small>
          </button>
          <button
            type="button"
            className="plan-mini"
            disabled={busy}
            onClick={() => st.answer("chat")}
          >
            Allow for rest of conversation
            <small>Until you press Stop</small>
          </button>
          <button
            type="button"
            className="plan-mini pc-no"
            disabled={busy}
            onClick={() => st.answer("no")}
          >
            Don’t allow
          </button>
        </div>
      </>
    );
  }
  if (ask?.state === "ready") {
    return (
      <>
        <Act
          text={
            ask.answer === "no"
              ? "Jerv hasn’t answered yet. It will do it without your past chats."
              : "Jerv hasn’t started its reply yet."
          }
          button="Continue"
          onPress={st.resume}
          disabled={busy || fb.busy}
        />
        {st.allowed && <Granted st={st} />}
      </>
    );
  }
  if (st.allowed) return <Granted st={st} />;
  const why =
    ask?.state === "lapsed"
      ? "That approval ran out before jerv used it. "
      : ask?.state === "unfinished"
        ? "Jerv stopped before it said anything. "
        : "";
  return (
    <div className="plan-body">
      <p>
        {fb.active?.shared
          ? "This chat has a public link, so jerv can’t search from here. Turn the link off, or start a new chat."
          : why
            ? `${why}Say “search my past chats” to be asked again.`
            : "Say “search my past chats” and jerv will ask you here first."}
      </p>
    </div>
  );
}

function Granted({ st }: { st: PastChats }): ReactNode {
  return (
    <Act
      text="Allowed for the rest of this conversation"
      button="Stop"
      onPress={st.stop}
      disabled={st.busy}
    />
  );
}

export function PastChatsSheet({ fb, st }: { fb: FullBrain; st: PastChats }): ReactNode {
  const chat = fb.active;
  const { title, chip, flag } = heading(st);
  return (
    <Sheet title="Past chats" onClose={() => st.setOpen(false)}>
      <div className="plan-sheet pc-sheet">
        <div className="plan-card">
          <div className="plan-head">
            <span className="plan-kb" aria-hidden="true">
              <SearchIcon size={14} />
            </span>
            <span className="plan-title">{title}</span>
            <output className={`plan-chip${flag}`}>{chip}</output>
          </div>
          <SheetBody fb={fb} st={st} />
          {st.error && (
            <p className="pc-error" role="alert">
              {st.error}
            </p>
          )}
          {chat?.search_eligible && (
            <SearchableSwitch
              on={chat.searchable ?? false}
              hint={
                chat.searchable
                  ? "Only when you ask, and only after you allow it."
                  : "Barred. No other chat can find it."
              }
              onChange={(on) => fb.setSearchable(chat.id, on)}
            />
          )}
        </div>
      </div>
    </Sheet>
  );
}

// --- what a search found --------------------------------------------------------------------

interface FoundChat {
  id: string;
  title: string;
  at: string | null;
  text: string;
}

/** How a found chat opens, and whether it still can. Absent where the transcript is read-only. */
export interface OpenChat {
  open: (id: string) => void;
  has: (id: string) => boolean;
}
export const OpenChatContext = createContext<OpenChat | null>(null);

function found(view: ViewPayload): FoundChat[] {
  const rows = Array.isArray(view.data.chats) ? view.data.chats : [];
  return rows.flatMap((r: unknown) => {
    const row = (r ?? {}) as Partial<Record<keyof FoundChat, unknown>>;
    if (typeof row.id !== "string") return [];
    return [
      {
        id: row.id,
        title: typeof row.title === "string" ? row.title : "",
        at: typeof row.at === "string" ? row.at : null,
        text: typeof row.text === "string" ? row.text : "",
      },
    ];
  });
}

/** A turn's views with every search and read of past chats folded into one card, where the first
 * was: jerv often searches twice and then opens what it found. The ask itself is the sheet's. */
export function foldPastChats(views: ViewPayload[]): ViewPayload[] {
  if (!views.some((v) => v.view === ASK_VIEW || v.view === RESULTS_VIEW)) return views;
  const chats = new Map<string, FoundChat>();
  for (const v of views) {
    if (v.view !== RESULTS_VIEW) continue;
    for (const c of found(v)) {
      const had = chats.get(c.id);
      if (!had || (!had.text && c.text)) chats.set(c.id, c);
    }
  }
  let placed = chats.size === 0;
  return views.flatMap((v) => {
    if (v.view === ASK_VIEW) return [];
    if (v.view !== RESULTS_VIEW) return [v];
    if (placed) return [];
    placed = true;
    return [{ ...v, data: { chats: [...chats.values()] } }];
  });
}

export function PastChatsFound({ data }: ViewProps): ReactNode {
  const nav = useContext(OpenChatContext);
  const chats = found({ view: RESULTS_VIEW, data } as ViewPayload);
  if (chats.length === 0) return null;
  return (
    <div className="pc-hits">
      <p className="pc-hits-h">From your past chats</p>
      {chats.map((c) => {
        const day = c.at
          ? new Date(c.at).toLocaleDateString(undefined, { month: "short", day: "numeric" })
          : "";
        const can = nav?.has(c.id) ?? false;
        return (
          <button
            key={c.id}
            type="button"
            className="pc-hit"
            disabled={!can}
            onClick={() => nav?.open(c.id)}
          >
            <span className="pc-hit-m">
              <span className="pc-hit-t">{c.title || "Untitled chat"}</span>
              <span className="pc-hit-s">{[day, c.text].filter(Boolean).join(" · ")}</span>
            </span>
            {can && (
              <svg
                width="15"
                height="15"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M9 6l6 6-6 6" />
              </svg>
            )}
          </button>
        );
      })}
    </div>
  );
}

/** Opens a found chat as any other: it isn't this one's child, so there is no way "back up". */
export function useOpenChat(fb: FullBrain): OpenChat {
  const now = useRef(fb);
  now.current = fb;
  const { sessions } = fb;
  return useMemo(
    () => ({
      open: (id) => now.current.requestOpen(id),
      has: (id) => sessions.some((s) => s.id === id),
    }),
    [sessions],
  );
}
