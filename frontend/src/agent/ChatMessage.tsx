// Jerv asks another chat (docs/archive/CROSS_CHAT_MESSAGES_PLAN.md, mocks in
// docs/mocks/cross-chat/): the card in the asking chat, where the owner reads the message, can edit
// it and lets it go, then follows it; and the "From another chat" bubble in the chat it went to.
// The server holds every rule; this shows its answers and sends the owner's.

import { type ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import { OpenChatContext } from "./openChat";
import { ShareModeContext } from "./shareMode";
import { stepLabel } from "./toolSummary";
import type {
  ChatRelay,
  ChatRelayAnswer,
  ChatRelayItem,
  ChatRelayQuestion,
  ChatRelayState,
  RelayCameIn,
  RelayEditCameIn,
  RelayNote,
  RelayQuestionCameIn,
  RelayReplyCameIn,
} from "./types";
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
    items: Array.isArray(data.items) ? (data.items as ChatRelayItem[]) : [],
  };
}

const KIND_LABEL: Record<ChatRelayItem["kind"], string> = {
  image: "image",
  audio: "track",
  video: "video",
  document: "doc",
  report: "report",
  file: "file",
};

const MODE_LABEL = { read: "Read only", edit: "Can edit" } as const;

/** The things a message links, each with its mode; while the card waits, ✕ takes one off and a
 * document's mode flips between Read only and Can edit. */
function Items({
  items,
  dropped,
  onDrop,
  modes,
  onMode,
  back,
}: {
  items: ChatRelayItem[];
  dropped?: Set<string> | undefined;
  onDrop?: ((key: string) => void) | undefined;
  modes?: Readonly<Record<string, "read" | "edit">> | undefined;
  onMode?: ((key: string, mode: "read" | "edit") => void) | undefined;
  back?: boolean;
}): ReactNode {
  const shown = items.filter((i) => !dropped?.has(i.key));
  if (shown.length === 0) return null;
  return (
    <ul className="cm-items" aria-label={back ? "What it linked back" : "Linked with it"}>
      {shown.map((i) => (
        <li key={i.key} className="cm-item">
          <span className="cm-item-m">
            <b>{i.title || "Untitled"}</b>
            <small>{[KIND_LABEL[i.kind], i.why].filter(Boolean).join(" · ")}</small>
          </span>
          {(() => {
            const mode = modes?.[i.key] ?? i.mode;
            // Only a document keeps every version, so only it can go Can edit.
            return onMode && i.kind === "document" ? (
              <button
                type="button"
                className={`cm-item-mode cm-item-mode-btn${mode === "edit" ? " edit" : ""}`}
                aria-label={`${i.title || "It"}: ${MODE_LABEL[mode]}. Tap for ${
                  MODE_LABEL[mode === "edit" ? "read" : "edit"]
                }`}
                onClick={() => onMode(i.key, mode === "edit" ? "read" : "edit")}
              >
                {MODE_LABEL[mode]}
              </button>
            ) : (
              <span className={`cm-item-mode${mode === "edit" ? " edit" : ""}`}>
                {MODE_LABEL[mode]}
              </span>
            );
          })()}
          {onDrop && (
            <button
              type="button"
              className="cm-item-x"
              aria-label={`Don't send ${i.title || "it"}`}
              onClick={() => onDrop(i.key)}
            >
              ✕
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}

/** The message as the server has it now, read on mount and again while it is on its way. */
function useRelay(first: ChatRelay | null): {
  relay: ChatRelay | null;
  set: (r: ChatRelay) => void;
} {
  const [relay, setRelay] = useState<ChatRelay | null>(first);
  const id = first?.id ?? null;
  const state = relay?.state ?? null;
  const replyState = relay?.reply_state ?? null;
  // Still on its way, there or back: the card keeps reading until it lands.
  const moving =
    state !== null &&
    (MOVING.has(state) || (state === "done" && (replyState === "due" || replyState === "read")));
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
    if (state === null || state === "waiting" || moving) pull();
    if (!moving) {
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
  }, [id, state, moving, gone]);
  // An answer the owner just gave outranks any read that left before it.
  const set = useCallback((r: ChatRelay) => {
    read.current += 1;
    setRelay(r);
  }, []);
  return { relay, set };
}

function chip(relay: ChatRelay): { text: string; flag: string } {
  if (relay.state === "read" && relay.questions?.some((q) => q.state === "waiting")) {
    return { text: "Asks you something", flag: " warn" };
  }
  switch (relay.state) {
    case "waiting":
      return { text: "Needs your OK", flag: " warn" };
    case "sent":
      return { text: "Waiting for it", flag: "" };
    case "read":
      return { text: "Working", flag: " warn" };
    case "done":
      return relay.reply_state === "done" || relay.reply_state === "read"
        ? { text: "Replied", flag: " ok" }
        : { text: "Replied", flag: "" };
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
  const [dropped, setDropped] = useState<Set<string>>(() => new Set());
  const [modes, setModes] = useState<Record<string, "read" | "edit">>({});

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
          // The server holds what it held: show its modes, not the taps that didn't go.
          setModes({});
          setBusy(false);
        },
      );
    },
    [set],
  );

  if (relay === null) return null;
  const answer = (a: ChatRelayAnswer) => {
    const words = editing && draft.trim() !== relay.words ? draft.trim() : undefined;
    run(() => api.answerChatRelay(relay.id, a, words, [...dropped], modes));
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
        <Items
          items={(relay.items ?? []).filter((i) => i.direction !== "back")}
          dropped={waiting ? dropped : undefined}
          onDrop={waiting && !busy ? (key) => setDropped((d) => new Set(d).add(key)) : undefined}
          modes={modes}
          onMode={
            waiting && !busy ? (key, m) => setModes((ms) => ({ ...ms, [key]: m })) : undefined
          }
        />
        {waiting &&
          (relay.items ?? []).some((i) => i.direction !== "back" && !dropped.has(i.key)) && (
            <p className="pc-note">
              Links, not copies: the files stay here. Read only lets it look and build its own from
              them. Can edit, for a document, also lets it write a new version, which lands here and
              keeps the one before.
            </p>
          )}
        {waiting ? (
          <p className="pc-note">It can read this message, not the rest of this chat.</p>
        ) : relay.sent_by === "grant" ? (
          <p className="pc-note">Sent under your OK for that chat, without a card.</p>
        ) : null}
        {relay.state === "read" && (relay.steps?.length ?? 0) > 0 && (
          <ol className="cm-steps" aria-label="Its steps so far">
            {relay.steps?.map((s, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: the steps only ever grow
              <li key={i} className={s.ok ? "" : "cm-step-bad"}>
                {stepLabel(s.name)}
              </li>
            ))}
          </ol>
        )}
        {relay.questions
          ?.filter((q) => q.state === "waiting")
          .map((q) => (
            <QuestionCard
              key={q.id}
              relayId={relay.id}
              questionId={q.id}
              question={q.question}
              options={q.options}
              asker={relay.to}
              inline
              known={relay}
            />
          ))}
        {relay.state === "done" && relay.reply && (
          <div className="cm-reply">
            <div className="cm-reply-h">Its reply</div>
            {relay.reply}
          </div>
        )}
        {relay.state === "done" && (
          <Items items={(relay.items ?? []).filter((i) => i.direction === "back")} back />
        )}
        {relay.state === "done" && (
          <p className="pc-note">
            {relay.reply_state === "done" || relay.reply_state === "read"
              ? "Jerv read the reply in this chat."
              : relay.reply_state === "failed"
                ? "The reply couldn’t come back here: one of the two chats changed."
                : relay.reply_state === "due"
                  ? "The reply comes back to this chat next."
                  : "Its reply is in that chat."}
          </p>
        )}
        {relay.state === "failed" && (
          <p className="pc-note">
            No reply came back: that chat changed so the two can’t talk, or its turn stopped or
            ended without an answer. Open that chat to see what it did.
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

/** What another chat sent, read by jerv at a step of a reply already running: a message for
 * this chat, or the reply to one it sent. */
export function RelayReadNote({ note, text }: { note: RelayNote; text: string }): ReactNode {
  const reply = note.kind === "reply";
  return (
    <div className="cm-incoming cm-midturn">
      <div className="cm-incoming-h">
        <CameInIcon />
        {reply ? "Reply" : "Read at this step"} from{" "}
        <ChatLink id={note.from.id} title={note.from.title} />
      </div>
      <div className="cm-incoming-body">{text}</div>
      {!reply && (
        <div className="cm-incoming-f">
          {note.sent_by === "grant" ? "sent under your standing OK, not reviewed" : "you OK’d it"}
        </div>
      )}
    </div>
  );
}

/** The reply that started this turn: another chat's answer to what this one asked it. */
export function ReplyBubble({ marker }: { marker: RelayReplyCameIn }): ReactNode {
  const { from, words, reply } = marker.relay_reply;
  return (
    <div className="cm-incoming">
      <div className="cm-incoming-h">
        <CameInIcon />
        Reply from <ChatLink id={from.id} title={from.title} />
      </div>
      <div className="cm-incoming-body">{reply}</div>
      <div className="cm-incoming-f">You had asked: {words}</div>
    </div>
  );
}

/** A new version of this chat's document, written by the chat it was lent to (X5b): the card
 * below it is that version, and the one before stays above. */
export function EditBubble({ marker }: { marker: RelayEditCameIn }): ReactNode {
  const { from, title, note } = marker.relay_edit;
  return (
    <div className="cm-incoming">
      <div className="cm-incoming-h">
        <CameInIcon />
        New version of “{title}” from <ChatLink id={from.id} title={from.title} />
      </div>
      {note && <div className="cm-incoming-body">{note}</div>}
      <div className="cm-incoming-f">
        You let it edit this document. The version before it stays above.
      </div>
    </div>
  );
}

/** The message that started this turn, from another of the owner's chats: its own violet bubble,
 * never drawn as his message, naming the chat that sent it and how he let it go. */
export function RelayBubble({ marker }: { marker: RelayCameIn }): ReactNode {
  const shared = useContext(ShareModeContext);
  const { from, words, sent_by } = marker.relay;
  return (
    <div className="cm-incoming">
      <div className="cm-incoming-h">
        <CameInIcon />
        From another chat
      </div>
      <div className="cm-incoming-body">{words}</div>
      {marker.relay.answered && !shared && (
        <div className="cm-incoming-f">
          It asked: {marker.relay.answered.question} ·{" "}
          {marker.relay.answered.passed
            ? "You let it go on without an answer"
            : `You said: ${marker.relay.answered.answer}`}
        </div>
      )}
      <div className="cm-incoming-f">
        Sent by jerv in <ChatLink id={from.id} title={from.title} /> ·{" "}
        {sent_by === "grant" ? "sent under your standing OK, not reviewed" : "you OK’d it"}
      </div>
    </div>
  );
}

function said(q: ChatRelayQuestion): string {
  return q.passed ? "You let it go on without an answer." : `You answered: ${q.answer ?? ""}`;
}

/** A question the chat reading a message asked the owner (X4): answered here with a tap on one
 * of its choices or his own words, or passed, which starts that chat's next turn on it. */
export function QuestionCard({
  relayId,
  questionId,
  question,
  options,
  asker,
  where,
  inline = false,
  known,
}: {
  relayId: string;
  questionId: string;
  question: string;
  options: string[];
  /** The chat that asks. */
  asker: { id: string; title: string };
  /** Shown in the chat that asks: the chat whose message it is about, where it's answered. */
  where?: { id: string; title: string } | undefined;
  inline?: boolean;
  /** The message as its own card already polls it: no second read. */
  known?: ChatRelay | undefined;
}): ReactNode {
  const shared = useContext(ShareModeContext);
  const [read, setRead] = useState<ChatRelay | null>(null);
  const [unread, setUnread] = useState(false);
  const relay = known ?? read;
  const [mine, setMine] = useState<ChatRelayQuestion | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const waiting =
    relay === null || relay.questions?.find((x) => x.id === questionId)?.state === "waiting";
  // Read while it waits, so an answer given on another of its cards shows here too.
  useEffect(() => {
    if (shared || known !== undefined || mine !== null || !waiting) return;
    let live = true;
    const pull = () =>
      api.chatRelay(relayId).then(
        (r) => {
          if (!live) return;
          setRead(r);
          setUnread(false);
        },
        () => live && setUnread(true),
      );
    pull();
    const timer = window.setInterval(pull, POLL_MS * 2);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [relayId, shared, known, mine, waiting]);
  if (shared) {
    return <p className="pc-note">A question from another chat, not included in shared chats</p>;
  }
  const q = mine ?? relay?.questions?.find((x) => x.id === questionId) ?? null;
  const open = q?.state === "waiting" && relay?.state === "read";
  const send = (answer: string | null) => {
    setBusy(true);
    setError("");
    api.answerChatRelayQuestion(relayId, questionId, answer).then(
      (got) => {
        setMine(got);
        setBusy(false);
      },
      (e: unknown) => {
        setError(
          e instanceof ApiError && e.status === 409
            ? e.message
            : "That didn’t go through. Try again.",
        );
        setBusy(false);
        // Answered elsewhere, perhaps: read where it stands.
        api.chatRelay(relayId).then(setRead, () => {});
      },
    );
  };
  return (
    <section
      className={
        inline ? "cm-question cm-question-inline" : "plan-card pc-card cm-card cm-question"
      }
      aria-label="A question from another chat"
    >
      <div className="cm-incoming-h">
        <CameInIcon />
        {where ? (
          <>
            Asked you, in <ChatLink id={where.id} title={where.title} />
          </>
        ) : (
          <>
            <ChatLink id={asker.id} title={asker.title} /> asks you
          </>
        )}
      </div>
      <p className="cm-question-q">{question}</p>
      {q === null ? (
        unread ? (
          <p className="pc-note">Couldn’t load where this stands. It tries again.</p>
        ) : null
      ) : open ? (
        <>
          {options.length > 0 && (
            // biome-ignore lint/a11y/useSemanticElements: a group of answers, not a form field set
            <div className="pc-acts cm-row" role="group" aria-label="Its choices">
              {options.map((o) => (
                <button
                  key={o}
                  type="button"
                  className="plan-mini"
                  aria-label={`Answer: ${o}`}
                  disabled={busy}
                  onClick={() => send(o)}
                >
                  {o}
                </button>
              ))}
            </div>
          )}
          <textarea
            className="cm-edit"
            aria-label="Your answer"
            placeholder="Or say it your way"
            value={draft}
            maxLength={2000}
            onChange={(e) => setDraft(e.target.value)}
          />
          <div className="pc-acts cm-row">
            <button
              type="button"
              className="plan-mini pc-yes"
              disabled={busy || !draft.trim()}
              onClick={() => send(draft.trim())}
            >
              Answer
            </button>
            <button
              type="button"
              className="plan-mini pc-no"
              disabled={busy}
              onClick={() => send(null)}
            >
              Go on without
            </button>
          </div>
          <p className="pc-note">It reads only your answer, and finishes the message with it.</p>
        </>
      ) : q.state === "waiting" || q.state === "failed" ? (
        <p className="pc-note">This can no longer be answered.</p>
      ) : (
        <p className="pc-note">{said(q)}</p>
      )}
      {error && (
        <p className="pc-note cm-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

/** The card a question shows as in the chat that sent its message. */
export function QuestionBubble({ marker }: { marker: RelayQuestionCameIn }): ReactNode {
  const m = marker.relay_question;
  return (
    <QuestionCard
      relayId={m.id}
      questionId={m.question_id}
      question={m.question}
      options={m.options}
      asker={m.from}
    />
  );
}

/** The ask_back step, in the chat that asked: the same card, naming where it's answered. */
export function ChatQuestionCard({ data }: ViewProps): ReactNode {
  const shared = useContext(ShareModeContext);
  if (shared) {
    return <p className="pc-note">A question from another chat, not included in shared chats</p>;
  }
  const d = data as {
    relay_id?: string;
    question_id?: string;
    question?: string;
    options?: string[];
    chat?: { id: string; title: string };
  };
  if (!d.relay_id || !d.question_id || !d.chat) return null;
  return (
    <QuestionCard
      relayId={d.relay_id}
      questionId={d.question_id}
      question={d.question ?? ""}
      options={d.options ?? []}
      asker={d.chat}
      where={d.chat}
    />
  );
}
