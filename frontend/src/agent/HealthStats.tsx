// Health statistics per chat (docs/plans/FOOD_TRACKER_PLAN.md, "Health statistics per chat"):
// the owner, 2026-12-27, "a toggle in session settings for health statistics, default off, but
// if I ask about it, presents me with an approval card with just once/all chat". The card sits in
// the transcript where Jerv asked; the chat's Settings holds the switch. The box holds the rule:
// this only shows its state and sends the owner's tap, then starts the reply.

import { type ReactNode, createContext, useContext, useState } from "react";
import { ApiError, api } from "../api/client";
import { SettingRow, SettingSheet } from "./SettingRow";
import { answeredAsks } from "./cardAnswers";
import type { TranscriptMessage } from "./transcript";
import type { AgentSession, HealthStatsAnswer, SessionPolicy } from "./types";
import type { FullBrain } from "./useFullBrain";
import type { ViewProps } from "./views/registry";

export const HEALTH_ASK_VIEW = "health_stats_ask";

/** The words the turn a tap starts carries (the box writes the same; no bubble is drawn). */
export const HEALTH_REPLY: Record<HealthStatsAnswer, string> = {
  once: "Go ahead and read my health statistics, just this once.",
  chat: "Go ahead and read my health statistics in this chat.",
};

/** The newest card in the chat, if the owner hasn't written since it was raised. */
export function waitingAsk(
  messages: readonly TranscriptMessage[],
  askView: string = HEALTH_ASK_VIEW,
): string | null {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const m = messages[i];
    if (!m) continue;
    if (m.role === "user") return null;
    const view = m.views.findLast((v) => v.view === askView);
    if (view) return typeof view.data.ask_id === "string" ? view.data.ask_id : null;
  }
  return null;
}

export interface HealthStats {
  chatId: string;
  /** The chat's switch is on. */
  on: boolean;
  /** The card whose buttons still answer; every other one only reads. */
  waiting: string | null;
  /** Each card's answer, by its ask id: the tap that followed it. */
  answered: Map<string, "once" | "chat">;
  busy: boolean;
  error: string;
  answer: (answer: HealthStatsAnswer) => void;
}

/** Set by the screen that owns the open chat; absent, a card only reads. */
export const HealthStatsContext = createContext<HealthStats | null>(null);

export function useHealthStats(fb: FullBrain, onScreen: boolean): HealthStats | null {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const chat = onScreen ? fb.active : null;
  if (!chat) return null;
  const chatId = chat.id;
  return {
    chatId,
    on: chat.health_stats === true,
    waiting: waitingAsk(fb.messages),
    answered: answeredAsks(fb.messages, HEALTH_ASK_VIEW, "health"),
    busy,
    error,
    answer: (given) => {
      setBusy(true);
      setError("");
      void (async () => {
        try {
          await api.answerHealthStats(chatId, given);
          if (given === "chat") fb.reloadSessions();
          // The tap is the answer: the box writes the turn's words and no bubble is drawn.
          const kind = given === "once" ? "health_once" : "health_chat";
          if (!(await fb.send(HEALTH_REPLY[given], { cardAnswer: { kind } }))) {
            // The reply a Just once was for never started: take the pass back so a later
            // turn doesn't read under it.
            if (given === "once") await api.answerHealthStats(chatId, "drop");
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

function HeartIcon(): ReactNode {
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
      <path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10Z" />
    </svg>
  );
}

/** The card Jerv raises when this chat's Health statistics are off. */
export function HealthStatsAsk({ data }: ViewProps): ReactNode {
  const st = useContext(HealthStatsContext);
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
          <HeartIcon />
        </span>
        <span className="plan-title">Read your health statistics?</span>
        <output className={`plan-chip${live ? " flag-not_approved" : ""}`}>{chip}</output>
      </div>
      <div className="plan-body">
        <p>Food, weight, sleep and heart rate, from JHealth.</p>
        <p className="pc-note">They’re off in this chat until you allow them.</p>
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
            <small>Turns Health statistics on here</small>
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

/** The chat's Health statistics switch, in its Settings: the card's All chat, and its undo. */
export function HealthStatsSection({
  chat,
  setPolicy,
}: {
  chat: AgentSession;
  setPolicy: ((id: string, policy: SessionPolicy) => void) | null;
}): ReactNode {
  const [open, setOpen] = useState(false);
  if (chat.parent_session_id || (chat.agent !== "jerv" && chat.agent !== "curator")) return null;
  const on = chat.health_stats === true;
  // On unless switched off (migration 0410); a box that doesn't send it yet reads it on too.
  const food = chat.food_log !== false;
  return (
    <>
      <SettingRow
        title="Health statistics"
        value={on ? "On" : food ? "Food log only" : "Asks first"}
        changed={on || !food}
        onOpen={() => setOpen(true)}
      />
      {open && (
        <SettingSheet
          title="Health statistics"
          hint="Your food, weight, sleep and heart rate from JHealth. Medical records are separate and never covered by this."
          onClose={() => setOpen(false)}
        >
          <div className="settings-switch-row cp-switch">
            <span className="settings-meta">
              <b>Read in this chat</b>
              <br />
              {on
                ? "On: Jerv reads them here whenever you ask, aloud too."
                : "Off: Jerv asks first with a card, Just once or All chat."}
            </span>
            <button
              type="button"
              role="switch"
              aria-label="Read health statistics in this chat"
              aria-checked={on}
              disabled={!setPolicy}
              className={`settings-switch${on ? " on" : ""}`}
              onClick={() => setPolicy?.(chat.id, { health_stats: !on })}
            >
              <span className="knob" />
            </button>
          </div>
          {/* A part of health (owner, 2026-12-27): health on allows all food, so the switch
              shows on and can't be turned off under it. */}
          <div className="settings-switch-row cp-switch settings-subswitch">
            <span className="settings-meta">
              <b>Food log</b>
              <br />
              {on
                ? "Included while health statistics are on."
                : food
                  ? "On: Jerv reads what you ate here without asking."
                  : "Off: reading what you ate asks first too."}
            </span>
            <button
              type="button"
              role="switch"
              aria-label="Read the food log in this chat"
              aria-checked={on || food}
              disabled={!setPolicy || on}
              className={`settings-switch${on || food ? " on" : ""}`}
              onClick={() => setPolicy?.(chat.id, { food_log: !food })}
            >
              <span className="knob" />
            </button>
          </div>
        </SettingSheet>
      )}
    </>
  );
}
