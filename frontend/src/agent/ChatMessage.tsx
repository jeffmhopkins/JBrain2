// Jerv asks another chat (docs/plans/CROSS_CHAT_MESSAGES_PLAN.md, mocks in
// docs/mocks/cross-chat/): the card in the asking chat, where the owner reads the message, can edit
// it and lets it go, then follows it; and the "From another chat" bubble in the chat it went to.
// The server holds every rule; this shows its answers and sends the owner's.

import { type ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import { OpenChatContext } from "./PastChats";
import type { ChatRelay, ChatRelayAnswer, ChatRelayState, RelayCameIn } from "./types";
import type { ViewProps } from "./views/registry";

const POLL_MS = 3000;
// Still on its way: the card keeps reading until it lands.
const MOVING: ReadonlySet<ChatRelayState> = new Set(["sent", "read"]);

function SendIcon({ size = 13 }: { size?: number }): ReactNode {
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
      <path d="M7 17 17 7M9 7h8v8" />
    </svg>
  );
}

function CameInIcon({ size = 12 }: { size?: number }): ReactNode {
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
      <path d="M17 7 7 17M15 17H7V9" />
    </svg>
  );
}

/** A chat's title as a chip that opens it, where the transcript can open chats. */
function ChatLink({ id, title }: { id: string; title: string }): ReactNode {
  const nav = useContext(OpenChatContext);
  const name = title || "Untitled chat";
  if (!nav?.has(id)) return <span className="cm-link">{name}</span>;
  return (
    <button type="button" className="cm-link" onClick={() => nav.open(id)}>
      {name}
    </button>
  );
}

function fromView(data: Record<string, unknown>): ChatRelay | null {
  const to = (data.to ?? {}) as { id?: unknown; title?: unknown };
  if (typeof data.relay_id !== "string" || typeof to.id !== "string") return null;
  const state = typeof data.state === "string" ? (data.state as ChatRelayState) : "waiting";
  const sentBy = data.sent_by === "card" || data.sent_by === "grant" ? data.sent_by : null;
  return {
    id: data.relay_id,
    from_chat: { id: "", title: "" },
    to: { id: to.id, title: typeof to.title === "string" ? to.title : "" },
    words: typeof data.words === "string" ? data.words : "",
    answer: sentBy === "grant" ? "chat" : null,
    sent_by: sentBy,
    state,
  };
}

/** The message as the server has it now, read on mount and again while it is on its way. */
function useRelay(first: ChatRelay | null): {
  relay: ChatRelay | null;
  set: (r: ChatRelay) => void;
} {
  const [relay, setRelay] = useState<ChatRelay | null>(first);
  const id = first?.id ?? null;
  const state = relay?.state ?? null;
  const read = useRef(0);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    if (id === null || gone) return;
    let live = true;
    const pull = () => {
      const n = ++read.current;
      api.chatRelay(id).then(
        (r) => {
          if (live && n === read.current) setRelay(r);
        },
        // Offline: the card keeps what it last knew and tries again. Gone (a chat deleted takes
        // its messages): it stops asking.
        (e: unknown) => {
          if (live && e instanceof ApiError && e.status === 404) setGone(true);
        },
      );
    };
    if (state === null || state === "waiting" || MOVING.has(state)) pull();
    if (state === null || !MOVING.has(state)) {
      return () => {
        live = false;
      };
    }
    const timer = window.setInterval(pull, POLL_MS);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
    // Read again when the state changes, so a sent message starts its polling.
  }, [id, state, gone]);
  // An answer the owner just gave outranks any read that left before it.
  const set = useCallback((r: ChatRelay) => {
    read.current += 1;
    setRelay(r);
  }, []);
  return { relay, set };
}

function chip(relay: ChatRelay): { text: string; flag: string } {
  switch (relay.state) {
    case "waiting":
      return { text: "Needs your OK", flag: " warn" };
    case "sent":
      return { text: "Waiting for it", flag: "" };
    case "read":
      return { text: "Working", flag: " warn" };
    case "done":
      return { text: "Replied", flag: " ok" };
    case "failed":
      return { text: "Didn’t get through", flag: " bad" };
    default:
      return { text: "", flag: "" };
  }
}

/** Jerv's message to another chat, where it asked: the card while it needs an answer, then a card
 * that follows it there, then a one-line receipt. */
export function ChatMessageCard({ data }: ViewProps): ReactNode {
  const { relay, set } = useRelay(fromView(data));
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = useCallback(
    (work: () => Promise<ChatRelay>) => {
      setBusy(true);
      setError("");
      work().then(
        (r) => {
          set(r);
          setEditing(false);
          setBusy(false);
        },
        (e: unknown) => {
          setError(
            e instanceof ApiError && e.status === 409
              ? e.message
              : "That didn’t go through. Try again.",
          );
          setBusy(false);
        },
      );
    },
    [set],
  );

  if (relay === null) return null;
  const answer = (a: ChatRelayAnswer) => {
    const words = editing && draft.trim() !== relay.words ? draft.trim() : undefined;
    run(() => api.answerChatRelay(relay.id, a, words));
  };
  const to = <ChatLink id={relay.to.id} title={relay.to.title} />;

  if (relay.state === "declined" || relay.state === "replaced" || relay.state === "taken_back") {
    const why = {
      declined: "Not sent",
      replaced: "Replaced by a newer message",
      taken_back: "Taken back before it was read",
    }[relay.state];
    return (
      <div className="pc-receipt cm-receipt">
        <span className="pc-receipt-ic cm-ic" aria-hidden="true">
          <SendIcon size={11} />
        </span>
        <span className="pc-receipt-txt">
          <b>{why}</b> · to {to}
        </span>
      </div>
    );
  }

  const { text, flag } = chip(relay);
  const waiting = relay.state === "waiting";
  return (
    <div className="plan-card pc-card cm-card">
      <div className="plan-head">
        <span className="plan-kb cm-ic" aria-hidden="true">
          <SendIcon />
        </span>
        <span className="plan-title">
          {waiting ? "Message another chat?" : "Asked another chat"}
          <span className="cm-to">to {to}</span>
        </span>
        {text && <output className={`plan-chip${flag}`}>{text}</output>}
      </div>
      <div className="plan-body">
        {editing ? (
          <textarea
            className="cm-edit"
            aria-label="Message"
            value={draft}
            maxLength={4000}
            onChange={(e) => setDraft(e.target.value)}
          />
        ) : (
          <blockquote className="cm-quote">
            {relay.words}
            {waiting && (
              <button
                type="button"
                className="cm-edit-btn"
                disabled={busy}
                onClick={() => {
                  setDraft(relay.words);
                  setEditing(true);
                }}
              >
                Edit
              </button>
            )}
          </blockquote>
        )}
        {waiting ? (
          <p className="pc-note">It can read this message, not the rest of this chat.</p>
        ) : relay.sent_by === "grant" ? (
          <p className="pc-note">Sent under your OK for that chat, without a card.</p>
        ) : null}
        {relay.state === "done" && <p className="pc-note">Its reply is in that chat.</p>}
        {relay.state === "failed" && (
          <p className="pc-note">
            It didn’t finish there: that chat changed so the two can’t talk, or its reply stopped or
            said nothing. Open that chat to see.
          </p>
        )}
      </div>
      {error && (
        <p className="pc-error" role="alert">
          {error}
        </p>
      )}
      {waiting ? (
        <div className="pc-acts">
          <button
            type="button"
            className="plan-approve cm-approve"
            disabled={busy || (editing && !draft.trim())}
            onClick={() => answer("once")}
          >
            Allow once
            <small>This message only</small>
          </button>
          <button
            type="button"
            className="plan-mini"
            disabled={busy || (editing && !draft.trim())}
            onClick={() => answer("chat")}
          >
            Allow for rest of chat
            <small>Later messages to that chat go without asking</small>
          </button>
          <button
            type="button"
            className="plan-mini pc-no"
            disabled={busy}
            onClick={() => answer("no")}
          >
            Cancel
          </button>
        </div>
      ) : relay.state === "sent" ? (
        <div className="pc-acts cm-row">
          <button
            type="button"
            className="plan-mini pc-no"
            disabled={busy}
            onClick={() => run(() => api.takeBackChatRelay(relay.id))}
          >
            Take back
          </button>
        </div>
      ) : null}
    </div>
  );
}

/** The message that started this turn, from another of the owner's chats: its own violet bubble,
 * never drawn as his message, naming the chat that sent it and how he let it go. */
export function RelayBubble({ marker }: { marker: RelayCameIn }): ReactNode {
  const { from, words, sent_by } = marker.relay;
  return (
    <div className="cm-incoming">
      <div className="cm-incoming-h">
        <CameInIcon />
        From another chat
      </div>
      <div className="cm-incoming-body">{words}</div>
      <div className="cm-incoming-f">
        Sent by jerv in <ChatLink id={from.id} title={from.title} /> ·{" "}
        {sent_by === "grant" ? "sent under your standing OK, not reviewed" : "you OK’d it"}
      </div>
    </div>
  );
}
