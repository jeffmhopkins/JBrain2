// Location for Jerv (agent/location_pass.py): the owner, 2026-12-27, "the same way that we have a
// toggle that we turn on, or an approval for the chat, for once or for the entire chat". The
// health statistics card and switch (HealthStats.tsx) copied: the card sits in the transcript
// where Jerv asked, the chat's Settings holds the switch, and the box holds the rule.

import { type ReactNode, createContext, useContext, useState } from "react";
import { ApiError, api } from "../api/client";
import { type HealthStats, waitingAsk } from "./HealthStats";
import { SettingRow, SettingSheet } from "./SettingRow";
import { answeredAsks } from "./cardAnswers";
import type { AgentSession, HealthStatsAnswer, SessionPolicy } from "./types";
import type { FullBrain } from "./useFullBrain";
import type { ViewProps } from "./views/registry";

export const LOCATION_ASK_VIEW = "location_access_ask";

/** The words the turn a tap starts carries (the box writes the same; no bubble is drawn). */
export const LOCATION_REPLY: Record<HealthStatsAnswer, string> = {
  once: "Go ahead and read my location history, just this once.",
  chat: "Go ahead and read my location history in this chat.",
};

/** The same shape as the health card's state: which chat, its switch, the live card. */
export type LocationAccess = HealthStats;

/** Set by the screen that owns the open chat; absent, a card only reads. */
export const LocationAccessContext = createContext<LocationAccess | null>(null);

export function useLocationAccess(fb: FullBrain, onScreen: boolean): LocationAccess | null {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const chat = onScreen ? fb.active : null;
  if (!chat) return null;
  const chatId = chat.id;
  return {
    chatId,
    on: chat.location_access === true,
    waiting: waitingAsk(fb.messages, LOCATION_ASK_VIEW),
    answered: answeredAsks(fb.messages, LOCATION_ASK_VIEW, "location"),
    busy,
    error,
    answer: (given) => {
      setBusy(true);
      setError("");
      void (async () => {
        try {
          await api.answerLocationAccess(chatId, given);
          if (given === "chat") fb.reloadSessions();
          // The tap is the answer: the box writes the turn's words and no bubble is drawn.
          const kind = given === "once" ? "location_once" : "location_chat";
          if (!(await fb.send(LOCATION_REPLY[given], { cardAnswer: { kind } }))) {
            // The reply a Just once was for never started: take the pass back so a later
            // turn doesn't read under it.
            if (given === "once") await api.answerLocationAccess(chatId, "drop");
            setError("Jerv is busy. Ask again when it’s done.");
          }
        } catch (err) {
          setError(err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.");
        } finally {
          setBusy(false);
        }
      })();
    },
  };
}

function PinIcon(): ReactNode {
  return (
    <svg
      width={14}
      height={14}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 21s-6-5.6-6-11a6 6 0 0 1 12 0c0 5.4-6 11-6 11Z" />
      <circle cx="12" cy="10" r="2.2" />
    </svg>
  );
}

/** The card Jerv raises when this chat's Location is off. */
export function LocationAccessAsk({ data }: ViewProps): ReactNode {
  const st = useContext(LocationAccessContext);
  const askId = typeof data.ask_id === "string" ? data.ask_id : null;
  const mine = st !== null && st.chatId === data.session_id;
  const live = mine && !st.on && askId !== null && st.waiting === askId;
  const given = mine && askId !== null ? st.answered.get(askId) : undefined;
  const chip =
    mine && st.on
      ? "On in this chat"
      : live
        ? "Needs your OK"
        : given === "once"
          ? "Allowed once"
          : given === "chat"
            ? "Allowed in this chat"
            : "Asked";
  return (
    <div className="plan-card pc-card">
      <div className="plan-head">
        <span className="plan-kb" aria-hidden="true">
          <PinIcon />
        </span>
        <span className="plan-title">Read your location history?</span>
        <output className={`plan-chip${live ? " flag-not_approved" : ""}`}>{chip}</output>
      </div>
      <div className="plan-body">
        <p>Where your phone has been: your stops, how long, and when you were at a place.</p>
        <p className="pc-note">
          Off in this chat until you allow it. Jerv can search the web with what it reads.
        </p>
      </div>
      {live && (
        <div className="pc-acts">
          <button
            type="button"
            className="plan-approve"
            disabled={st.busy}
            onClick={() => st.answer("once")}
          >
            Just once
            <small>This reply only</small>
          </button>
          <button
            type="button"
            className="plan-mini"
            disabled={st.busy}
            onClick={() => st.answer("chat")}
          >
            All chat
            <small>Turns Location on here</small>
          </button>
        </div>
      )}
      {live && st.error && (
        <p className="pc-error" role="alert">
          {st.error}
        </p>
      )}
    </div>
  );
}

/** The chat's Location switch, in a Jerv chat's Settings: the card's All chat, and its undo. */
export function LocationAccessSection({
  chat,
  setPolicy,
}: {
  chat: AgentSession;
  setPolicy: ((id: string, policy: SessionPolicy) => void) | null;
}): ReactNode {
  const [open, setOpen] = useState(false);
  // A Brain chat reads location by its own scopes and never asks.
  if (chat.parent_session_id || chat.agent !== "jerv") return null;
  const on = chat.location_access === true;
  return (
    <>
      <SettingRow
        title="Location history"
        value={on ? "On" : "Asks first"}
        changed={on}
        onOpen={() => setOpen(true)}
      />
      {open && (
        <SettingSheet
          title="Location history"
          hint="Your own phone's stops and places, never anyone else's. Jerv has the internet, so a stop's name or address can go into a web search; your exact coordinates never do."
          onClose={() => setOpen(false)}
        >
          <div className="settings-switch-row cp-switch">
            <span className="settings-meta">
              <b>Read in this chat</b>
              <br />
              {on
                ? "On: Jerv reads it here whenever you ask, aloud too."
                : "Off: Jerv asks first with a card, Just once or All chat."}
            </span>
            <button
              type="button"
              role="switch"
              aria-label="Read location history in this chat"
              aria-checked={on}
              disabled={!setPolicy}
              className={`settings-switch${on ? " on" : ""}`}
              onClick={() => setPolicy?.(chat.id, { location_access: !on })}
            >
              <span className="knob" />
            </button>
          </div>
        </SettingSheet>
      )}
    </>
  );
}
