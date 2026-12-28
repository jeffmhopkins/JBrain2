// The Coder agent's question for the owner (`jbrain_ask`, owner 2026-12-13; mock
// docs/mocks/coder-session/views.html, the ask card): the question, two to four options
// with the agent's pick marked, and a tap that sends the option as the owner's next
// message. The agent has ended its turn to wait, so the answer is simply the next turn.

import { type ReactNode, createContext, useContext } from "react";
import type { CardAnswer } from "./cardAnswers";
import type { ViewProps } from "./views/registry";

export interface CoderAskState {
  /** This card's turn is the chat's last and nothing is running: a tap answers it. */
  live: boolean;
  /** What the owner wrote next, once they did: the card shows it as the answer. */
  answer: string | undefined;
  send: (text: string) => void;
  /** An approval card's tap: starts the turn with no bubble of the owner's (`cardAnswers.ts`). */
  sendCard?: (text: string, answer: CardAnswer) => void;
}

/** Set per assistant turn by the transcript; absent, a card only reads. */
export const CoderAskContext = createContext<CoderAskState | null>(null);

interface AskOption {
  label: string;
  description: string;
}

function parse(data: Record<string, unknown>): {
  question: string;
  options: AskOption[];
  recommended: number;
} | null {
  const { question, options, recommended } = data;
  if (typeof question !== "string" || !Array.isArray(options)) return null;
  const shaped: AskOption[] = [];
  for (const o of options.slice(0, 4)) {
    if (typeof o !== "object" || o === null) return null;
    const { label, description } = o as Record<string, unknown>;
    if (typeof label !== "string" || label === "") return null;
    shaped.push({ label, description: typeof description === "string" ? description : "" });
  }
  if (shaped.length < 2) return null;
  return {
    question,
    options: shaped,
    recommended: typeof recommended === "number" ? recommended : -1,
  };
}

export function CoderAskCard({ data }: ViewProps): ReactNode {
  const ask = parse(data);
  const state = useContext(CoderAskContext);
  if (!ask) return null;
  const answered = state?.answer;
  const live = state?.live === true && answered === undefined;
  return (
    <section className="coder-ask" aria-label="Question">
      <p className="coder-ask-q">{ask.question}</p>
      <div className="coder-ask-opts">
        {ask.options.map((o, i) => {
          const chosen = answered !== undefined && answered.trim() === o.label;
          return (
            <button
              // biome-ignore lint/suspicious/noArrayIndexKey: the options never reorder
              key={i}
              type="button"
              className={`coder-ask-opt${i === ask.recommended ? " rec" : ""}${chosen ? " chosen" : ""}`}
              disabled={!live}
              onClick={() => state?.send(o.label)}
            >
              <span className="coder-ask-label">
                {o.label}
                {i === ask.recommended && <span className="coder-ask-rec">Recommended</span>}
              </span>
              {o.description !== "" && <span className="coder-ask-desc">{o.description}</span>}
            </button>
          );
        })}
      </div>
      <p className="coder-ask-foot">
        {answered !== undefined
          ? `You answered: ${answered}`
          : live
            ? "Or type your own answer below."
            : "Waiting for your answer."}
      </p>
    </section>
  );
}
