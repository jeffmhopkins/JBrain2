// Jerv searching the owner's past chats (docs/archive/CHAT_SEARCH_PLAN.md): the approval card in
// the chat where jerv asked (docs/mocks/chat-panel-tabs/; it replaced the pull-up sheet and its
// composer pill, owner 2026-12-21), the "future chats can search this one" switch, and the card
// of what a search found.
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
import { SearchIcon } from "../components/icons";
import { type OpenChat, OpenChatContext, askThisChat } from "./openChat";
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

const LOST_REPLY_POLL_MS = 3000;

export interface PastChats {
  /** False where there is nothing to show: no chat open, or one that can't ask. */
  shown: boolean;
  /** The ask the inline card offers buttons for, while it still needs or explains something. */
  ask: PastChatAsk | null;
  /** The newest ask's last read, whatever its state: its receipt once it is answered. */
  known: PastChatAsk | null;
  /** The chat's newest ask; only its receipt offers Stop or Ask again. */
  latestId: string | null;
  allowed: boolean;
  /** A turn is running in the chat. */
  replying: boolean;
  /** The chat has a public link, so jerv can't search from it. */
  linked: boolean;
  busy: boolean;
  error: string;
  answer: (answer: PastChatAnswer) => void;
  /** Start the reply an answer already given allows. */
  resume: () => void;
  stop: () => void;
  /** Ask in the owner's own words, after a Don't allow. */
  askAgain: (words: string) => void;
}

/** Set by the screen that owns the open chat; absent, an ask's card only reads. */
export const PastChatsContext = createContext<PastChats | null>(null);

/** The open chat's past-chat search. */
export function usePastChats(fb: FullBrain, onScreen: boolean): PastChats {
  const chat = onScreen && fb.active?.can_search_chats ? fb.active : null;
  const chatId = chat?.id ?? null;
  const latest = chat ? latestAsk(fb.messages) : null;
  const askId = latest?.id ?? null;
  // `settled`: read while no turn was running, so "ready" means its reply really isn't coming.
  const [read, setRead] = useState<{ ask: PastChatAsk; settled: boolean } | null>(null);
  const newestRead = useRef(0);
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
  // A grant can end without this screen pressing Stop (a public link made, Stop on another
  // device), or start without its card (Always allow in Settings answers a waiting ask): the
  // chat's flag moving either way changes what the card offers, so the ask is read again.
  const allowedNow = chat?.past_chats_allowed ?? false;
  const wasAllowed = useRef(allowedNow);
  useEffect(() => {
    if (wasAllowed.current !== allowedNow) void reload();
    wasAllowed.current = allowedNow;
  }, [allowedNow, reload]);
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

  // biome-ignore lint/correctness/useExhaustiveDependencies: another chat's error, or another ask's, is not this one's
  useEffect(() => {
    setError("");
  }, [chatId, askId]);
  // "Jerv is busy" is news only while it is: the turn that was in the way ending clears it.
  const wasBusy = useRef(fb.busy);
  useEffect(() => {
    if (wasBusy.current && !fb.busy) setError((e) => (e.startsWith("Jerv is busy") ? "" : e));
    wasBusy.current = fb.busy;
  }, [fb.busy]);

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
    // The chat can be busy with a turn the desk panel started: the card keeps Continue.
    if (!(await fb.send("", { chatSearchAsk: id }))) {
      setError("Jerv is busy. Press Continue when it’s done.");
    }
  }

  return {
    shown: chat !== null,
    ask,
    known: current,
    latestId: askId,
    allowed: chat?.past_chats_allowed ?? false,
    replying: fb.busy,
    linked: chat?.shared ?? false,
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
    askAgain: (words) =>
      void act(async () => {
        const ask = words.trim()
          ? `Search my past chats for ${words.trim()}.`
          : "Search my past chats.";
        if (!(await fb.send(ask))) {
          setError("Jerv is busy. Try again when it’s done.");
        }
      }),
  };
}

// --- the card in the chat ----------------------------------------------------------------

function heading(ask: PastChatAsk): { title: string; chip: string; flag: string } {
  switch (ask.state) {
    case "waiting":
      return {
        title: "Search your past chats?",
        chip: "Needs your OK",
        flag: " flag-not_approved",
      };
    case "ready":
      return ask.answer === "no"
        ? { title: "Searching past chats", chip: "Not allowed", flag: "" }
        : { title: "Searching past chats", chip: "Allowed", flag: " flag-approved" };
    case "lapsed":
      return { title: "Searching past chats", chip: "Expired", flag: "" };
    default:
      return { title: "Searching past chats", chip: "Didn’t finish", flag: "" };
  }
}

function Question({ st, ask }: { st: PastChats; ask: PastChatAsk }): ReactNode {
  const { busy } = st;
  if (ask.state === "waiting") {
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
            Allow for the rest of this chat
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
  if (ask.state === "ready") {
    return (
      <div className="plan-resume pc-on">
        <span className="plan-resume-body">
          <span className="plan-resume-txt">
            {ask.answer === "no"
              ? "Jerv hasn’t answered yet. It will do it without your past chats."
              : "Jerv hasn’t started its reply yet."}
          </span>
        </span>
        <button
          type="button"
          className="plan-mini"
          disabled={busy || st.replying}
          onClick={st.resume}
        >
          Continue
        </button>
      </div>
    );
  }
  const why =
    ask.state === "lapsed"
      ? "That approval ran out before jerv used it. "
      : "Jerv stopped before it said anything. ";
  return (
    <div className="plan-body">
      <p>
        {st.linked
          ? "This chat has a public link, so jerv can’t search from here. Turn the link off in Settings, or start a new chat."
          : `${why}Say “search my past chats” to be asked again.`}
      </p>
    </div>
  );
}

/** What became of an ask that needs nothing more: one line, and on the newest ask its Stop or
 * Ask again. */
function Receipt({
  st,
  ask,
  words,
}: {
  st: PastChats | null;
  ask: PastChatAsk | null;
  words: string;
}): ReactNode {
  const newest = st !== null && ask !== null && st.latestId === ask.id;
  let text: ReactNode = (
    <>
      Asked to search past chats for <b>{words || "something"}</b>
    </>
  );
  let action: { label: string; run: () => void } | null = null;
  const stopped = (
    <>
      <b>Allowed</b>, then stopped
    </>
  );
  if (ask?.state === "stopped") {
    text = stopped;
  } else if (ask?.answer === "chat") {
    // Stop ends the grant and marks its ask stopped, so the ask's own state is the one to read:
    // the chat's flag lags behind an Allow until the session list is read again.
    text = (
      <>
        <b>Allowed</b> for the rest of this chat
      </>
    );
    if (newest && st.allowed) action = { label: "Stop", run: st.stop };
  } else if (ask?.answer === "once") {
    text = (
      <>
        <b>Allowed</b> for one reply
      </>
    );
  } else if (ask?.answer === "no") {
    text = (
      <>
        <b>Not allowed</b> · searched nothing
      </>
    );
    const again = ask.words;
    if (newest && !st.linked) action = { label: "Ask again", run: () => st.askAgain(again) };
  } else if (ask?.state === "replaced") {
    text = "Replaced by a newer ask";
  } else if (ask?.state === "lapsed") {
    text = "Expired without an answer";
  }
  return (
    <div className="pc-receipt">
      <span className="pc-receipt-ic" aria-hidden="true">
        <SearchIcon size={12} />
      </span>
      <span className="pc-receipt-txt">{text}</span>
      {action && st && (
        <button
          type="button"
          className="plan-mini"
          disabled={st.busy || st.replying}
          onClick={action.run}
        >
          {action.label}
        </button>
      )}
    </div>
  );
}

/** An older ask's answer, read once: the newest one's comes from the screen's own reads. */
function useAskRecord(id: string | null, want: boolean): PastChatAsk | null {
  const [got, setGot] = useState<PastChatAsk | null>(null);
  useEffect(() => {
    if (!want || id === null) return;
    let live = true;
    api.pastChatAsk(id).then(
      (ask) => {
        if (live) setGot(ask);
      },
      // Offline or gone: the receipt says only what was asked.
      () => {},
    );
    return () => {
      live = false;
    };
  }, [id, want]);
  return got;
}

/** Jerv's ask, where it asked: the buttons while it needs an answer, then a one-line receipt
 * (owner, 2026-12-21: "if the request is asked, just do an inline approval component"). */
export function PastChatsAsk({ data }: ViewProps): ReactNode {
  const st = useContext(PastChatsContext);
  const id = typeof data.ask_id === "string" ? data.ask_id : null;
  const words = typeof data.words === "string" ? data.words : "";
  const live = st?.ask && st.ask.id === id ? st.ask : null;
  const newest = st?.known && st.known.id === id ? st.known : null;
  const record = useAskRecord(id, st !== null && live === null && newest === null);
  if (st && live) {
    const { title, chip, flag } = heading(live);
    return (
      <div className="plan-card pc-card">
        <div className="plan-head">
          <span className="plan-kb" aria-hidden="true">
            <SearchIcon size={14} />
          </span>
          <span className="plan-title">{title}</span>
          <output className={`plan-chip${flag}`}>{chip}</output>
        </div>
        <Question st={st} ask={live} />
        {st.error && (
          <p className="pc-error" role="alert">
            {st.error}
          </p>
        )}
      </div>
    );
  }
  return (
    <>
      <Receipt st={st} ask={newest ?? record} words={words} />
      {st?.error && newest && (
        <p className="pc-error" role="alert">
          {st.error}
        </p>
      )}
    </>
  );
}

// --- what a search found --------------------------------------------------------------------

interface FoundChat {
  id: string;
  title: string;
  at: string | null;
  text: string;
}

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

/** A turn's views without the lists jerv didn't choose to show: turns from before `show` existed
 * stored one for every search and read (owner, 2026-12-21: hide the list). */
export function dropUnshownChats(views: ViewPayload[]): ViewPayload[] {
  return views.filter((v) => v.view !== RESULTS_VIEW || v.data.shown === true);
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
        const ask = can && c.id !== nav?.here ? nav?.ask : undefined;
        return (
          <div key={c.id} className="pc-hit-row">
            <button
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
            {ask && (
              <button
                type="button"
                className="pc-hit-ask"
                aria-label={`Ask ${c.title || "that chat"}`}
                onClick={() => ask(c.id)}
              >
                ↗ Ask this chat
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** Opens a found chat as any other: it isn't this one's child, so there is no way "back up". */
export function useOpenChat(fb: FullBrain, onAsk?: (draft: string) => void): OpenChat {
  const now = useRef(fb);
  now.current = fb;
  const { sessions } = fb;
  const here = fb.active?.id;
  return useMemo(
    () => ({
      ...(here ? { here } : {}),
      open: (id) => now.current.openLinked(id),
      has: (id) => sessions.some((s) => s.id === id),
      settings: () => now.current.openChatSettings(),
      tasks: () => now.current.openChatTasks(),
      ...(onAsk
        ? {
            ask: (id: string) => onAsk(askThisChat(sessions.find((s) => s.id === id)?.title ?? "")),
          }
        : {}),
    }),
    [sessions, onAsk, here],
  );
}
