// The sheet a hold of the phone's power button opens over whatever is on screen
// (docs/plans/PHONE_ASSISTANT_PLAN.md, mock docs/mocks/phone-assistant/a-peek-sheet.html).
// The Android app shows this page see-through in its own window; the app underneath stays
// visible past the scrim. It starts a new jerv chat, the snapshot of the screen in its first
// turn, and Open in JBrain carries that chat into the app as an ordinary one.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { Markdown } from "../agent/markdown";
import type { AgentSession } from "../agent/types";
import { api } from "../api/client";
import { closeTopModalLayer, useModalLayerCount } from "../backLayers";
import { DictationStrip } from "../components/DictationStrip";
import { ExpandIcon, MicIcon, PencilIcon, SendIcon, StopIcon, XIcon } from "../components/icons";
import { MarkupSheet } from "../markup/MarkupSheet";
import { useBackGesture } from "../useBackGesture";
import { useDictation } from "../useDictation";

export const ASSIST_PATH = "/assist";
/** Served by the Android app from memory, never by the box: the screen as the hold found it. */
export const SHOT_URL = "/__assist/shot.jpg";

declare global {
  interface Window {
    /** The Android app's side of the sheet (PageBridge.kt). Absent in a browser. */
    __jbrainAssist?: { open: (chatId: string) => void; close: () => void } | undefined;
  }
}

export const isAssistPath = (): boolean => window.location.pathname === ASSIST_PATH;

interface Turn {
  role: "user" | "assistant";
  text: string;
  /** The picture the turn carried, as an object URL. */
  picture?: string;
}

/** Where Open in JBrain goes: the app's own chat, or in a browser the web app's. */
export function openChat(id: string): void {
  if (window.__jbrainAssist) window.__jbrainAssist.open(id);
  else window.location.assign(`/#open=${encodeURIComponent(`chat:${id}`)}`);
}

export function closeSheet(): void {
  if (window.__jbrainAssist) window.__jbrainAssist.close();
  else window.location.assign("/");
}

/** Ends a chat's live turn whose id never came back: the box may take a moment to start it. */
async function cancelLive(chatId: string, tries = 3): Promise<void> {
  for (let i = 0; i < tries; i++) {
    const live = await api.sessionLiveRun(chatId).catch(() => null);
    if (live) {
      await api.cancelChatRun(live.runId).catch(() => undefined);
      return;
    }
    await new Promise((done) => setTimeout(done, 500));
  }
}

export function AssistApp(): ReactNode {
  const [shot, setShot] = useState<File | null>(null);
  const [shotUrl, setShotUrl] = useState<string | null>(null);
  const [marking, setMarking] = useState(false);
  const [text, setText] = useState("");
  const [session, setSession] = useState<AgentSession | null>(null);
  const [title, setTitle] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const textRef = useRef(text);
  textRef.current = text;
  const stopRef = useRef<AbortController | null>(null);
  // The turn runs on at the box when the stream is cut, so Stop also ends it there.
  const runRef = useRef<string | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const pictures = useRef<string[]>([]);
  useEffect(
    () => () => {
      for (const url of pictures.current) URL.revokeObjectURL(url);
    },
    [],
  );

  useEffect(() => {
    document.documentElement.classList.add("assist-root");
    return () => document.documentElement.classList.remove("assist-root");
  }, []);

  useEffect(() => {
    let live = true;
    fetch(SHOT_URL, { cache: "no-store" })
      .then(async (r) => (r.ok ? r.blob() : null))
      .then((blob) => {
        // A box answering the path with its own page would otherwise be attached as a picture.
        if (live && blob && blob.size > 0 && blob.type.startsWith("image/")) {
          setShot(new File([blob], "screen.jpg", { type: blob.type || "image/jpeg" }));
        }
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    if (!shot) return setShotUrl(null);
    const url = URL.createObjectURL(shot);
    setShotUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [shot]);

  const dictation = useDictation({
    onText: (phrase) => {
      const cur = textRef.current;
      // Kept in the ref at once, so a Send waiting on `settle` reads the last words.
      textRef.current = cur.trim() ? `${cur.trimEnd()} ${phrase}` : phrase;
      setText(textRef.current);
    },
  });
  const { start: listen, stop: stopListening, settle, supported } = dictation;

  // The hold is the ask to talk: the mic is on before a word is said, as with any assistant.
  const started = useRef(false);
  useEffect(() => {
    if (started.current || !supported) return;
    started.current = true;
    listen();
  }, [listen, supported]);

  // Mark up registers itself as a layer; with none open, back closes the sheet (the app's side).
  useBackGesture(useModalLayerCount(), closeTopModalLayer);

  const send = useCallback(async () => {
    // A tap while still talking carries the phrase being spoken too.
    if (dictation.state !== "off") await settle().catch(() => undefined);
    const words = textRef.current.trim();
    const picture = turns.length === 0 ? shot : null;
    if (busy || (!words && !picture)) return;
    stopListening();
    setBusy(true);
    setError("");
    setText("");
    const pictureUrl = picture ? URL.createObjectURL(picture) : undefined;
    if (pictureUrl) pictures.current.push(pictureUrl);
    setTurns((t) => [
      ...t,
      { role: "user", text: words, ...(pictureUrl ? { picture: pictureUrl } : {}) },
      { role: "assistant", text: "" },
    ]);
    const controller = new AbortController();
    stopRef.current = controller;
    // Once the POST is out the box has the words and runs the turn on its own, even before its
    // run id comes back: from then on the turn is kept, never taken back and sent twice.
    let posted = false;
    let chatId: string | null = session?.id ?? null;
    try {
      const chat = session ?? (await api.createSession({ domain_scopes: [], agent: "jerv" }));
      setSession(chat);
      chatId = chat.id;
      const ids = picture ? [(await api.uploadChatAttachment(chat.id, picture)).id] : [];
      const body = {
        session_id: chat.id,
        message: words,
        ...(ids.length ? { attachment_ids: ids } : {}),
      };
      if (controller.signal.aborted) throw new DOMException("stopped", "AbortError");
      posted = true;
      for await (const event of api.chat(body, controller.signal)) {
        if (event.type === "run") {
          runRef.current = event.run_id;
        } else if (event.type === "text_delta") {
          setTurns((t) => {
            const last = t[t.length - 1];
            if (!last || last.role !== "assistant") return t;
            return [...t.slice(0, -1), { ...last, text: last.text + event.text }];
          });
        } else if (event.type === "session_titled") {
          setTitle(event.title);
        }
      }
    } catch {
      // No run id and not stopped means the box turned the POST down (or never got it): no turn
      // started there either.
      if (!posted || (runRef.current === null && !controller.signal.aborted)) {
        // The turn never reached jerv, stopped or failed: take it back, so a retry sends the
        // screen again.
        if (pictureUrl) URL.revokeObjectURL(pictureUrl);
        setTurns((t) => t.slice(0, -2));
        setText(words);
        if (!controller.signal.aborted) setError("Couldn’t reach jerv. Try again.");
      } else if (controller.signal.aborted) {
        // Stopped before its id came back: find the run to end it at the box all the same.
        const id = chatId;
        if (runRef.current === null && id) void cancelLive(id);
        // Stopped: what was said stays in the chat, as it does in the app.
        setTurns((t) => {
          const last = t[t.length - 1];
          if (!last || last.role !== "assistant" || last.text) return t;
          return [...t.slice(0, -1), { ...last, text: "Stopped." }];
        });
      } else {
        setError("The answer was cut off. Open the chat in JBrain to see how it went.");
      }
    } finally {
      stopRef.current = null;
      runRef.current = null;
      setBusy(false);
    }
  }, [busy, dictation.state, session, settle, shot, stopListening, turns.length]);

  const stop = () => {
    const run = runRef.current;
    if (run) void api.cancelChatRun(run).catch(() => undefined);
    stopRef.current?.abort();
  };

  // biome-ignore lint/correctness/useExhaustiveDependencies: follows the reply as each turn grows
  useEffect(() => {
    const el = list.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns]);

  const answered = turns.length > 0;
  const canSend = text.trim() !== "" || (!answered && shot !== null);
  const listening = dictation.state !== "off";

  return (
    <div className="assist">
      <button type="button" className="assist-scrim" aria-label="Close" onClick={closeSheet} />
      <section className={`assist-sheet${answered ? " assist-tall" : ""}`} aria-label="jerv">
        <div className="assist-handle" aria-hidden="true" />
        <header className="assist-head">
          <b>jerv</b>
          <span className="assist-sub">· {title || "new chat"}</span>
          <span className="assist-grow" />
          {session && (
            <button
              type="button"
              className="assist-ibtn"
              aria-label="Open in JBrain"
              onClick={() => openChat(session.id)}
            >
              <ExpandIcon size={20} />
            </button>
          )}
        </header>

        {answered && (
          <div className="assist-turns" ref={list}>
            {turns.map((turn, i) =>
              turn.role === "user" ? (
                // biome-ignore lint/suspicious/noArrayIndexKey: turns are only ever appended
                <div key={i} className="assist-you">
                  {turn.picture && <img src={turn.picture} alt="Your screen" />}
                  {turn.text && <span>{turn.text}</span>}
                </div>
              ) : (
                // biome-ignore lint/suspicious/noArrayIndexKey: turns are only ever appended
                <div key={i} className="assist-jerv">
                  {turn.text ? (
                    <Markdown text={turn.text} streaming={busy && i === turns.length - 1} />
                  ) : (
                    <span className="assist-wait">Thinking…</span>
                  )}
                </div>
              ),
            )}
          </div>
        )}
        {error && <p className="assist-error">{error}</p>}

        {answered && session && !busy && (
          <div className="assist-actions">
            <button type="button" className="assist-btn" onClick={listen} disabled={listening}>
              <MicIcon size={18} /> Keep talking
            </button>
            <button
              type="button"
              className="assist-btn assist-pri"
              onClick={() => openChat(session.id)}
            >
              Open in JBrain
            </button>
          </div>
        )}

        <div className={`assist-comp${listening ? " assist-listen" : ""}`}>
          {!answered && shot && shotUrl && (
            <div className="assist-attach">
              <button
                type="button"
                className="assist-thumb"
                onClick={() => setMarking(true)}
                aria-label="Mark up your screen"
              >
                <img src={shotUrl} alt="" />
                <span className="assist-pen">
                  <PencilIcon size={12} />
                </span>
              </button>
              <button
                type="button"
                className="assist-unshot"
                onClick={() => setShot(null)}
                aria-label="Don’t send your screen"
              >
                <XIcon size={12} />
              </button>
              <span className="assist-chip">Your screen</span>
            </div>
          )}
          <DictationStrip dictation={dictation} />
          <textarea
            className="assist-input"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={
              answered ? "Ask a follow-up…" : shot ? "Ask about this screen…" : "Ask jerv…"
            }
            aria-label="Message jerv"
            rows={2}
          />
          <div className="assist-tools">
            <span className="assist-grow" />
            {!busy && canSend && (
              <button
                type="button"
                className="assist-ibtn"
                aria-label={listening ? "Stop listening" : "Talk"}
                onClick={listening ? stopListening : listen}
                disabled={!supported}
              >
                <MicIcon size={20} />
              </button>
            )}
            {busy ? (
              <button type="button" className="assist-send" aria-label="Stop" onClick={stop}>
                <StopIcon size={20} />
              </button>
            ) : canSend ? (
              <button
                type="button"
                className="assist-send"
                aria-label="Send"
                onClick={() => void send()}
              >
                <SendIcon size={20} />
              </button>
            ) : (
              <button
                type="button"
                className="assist-mic"
                aria-label={listening ? "Stop listening" : "Talk"}
                onClick={listening ? stopListening : listen}
                disabled={!supported}
              >
                <MicIcon size={20} />
              </button>
            )}
          </div>
        </div>
      </section>
      {marking && shot && (
        <MarkupSheet
          file={shot}
          onCancel={() => setMarking(false)}
          onDone={(marked) => {
            setShot(marked);
            setMarking(false);
          }}
        />
      )}
    </div>
  );
}
