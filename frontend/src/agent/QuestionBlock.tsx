// The question block: what a note thread shows when its pass ends on an `ask_owner`
// (AGENT_INGEST_REWRITE §3b I6, mock `docs/mocks/agent-ingest-thread/note-thread.html`).
//
// One row per question, each carrying WHY IT BLOCKS, the question in plain words, and its
// answer affordance — tappable candidates where the resolver had them, a text field where
// it did not, and on a candidate row BOTH: "Something else" reveals the same field, so a
// candidate the model's prose lost is still answerable in words (see `QuestionRow`).
// Before this the question reached the owner only as a collapsed Worked step ("Asked you
// a question", the question as its inline arg), so answering meant expanding a disclosure
// to find out what was being asked.
//
// THE BLOCK CANNOT START A TURN, and that is the point of it rather than a detail of it.
// Selecting a candidate or typing in a field is local state: nothing posts, nothing
// enqueues, nothing flips a conversation state, and the component imports no client. A
// half-answered block costs nothing and a stray tap cannot burn a pass (tap a chosen
// candidate again to unpick it).
//
// This is a deliberate departure from the app's other interactive-in-transcript component.
// `InlineProposal` posts its own server-authored outcome back as a follow-up turn, which
// is right for a proposal — there the enact IS the event. Here it would be wrong for an
// arithmetic reason: three answers that each posted would be three turns, three
// clarification blocks and three re-reads of the note, which is exactly the cost the
// batched ask exists to remove (O9). The submit is borrowed from the composer instead
// (§3b I7) — the omnibox send is the one submit in the app, inside a thread as everywhere
// else.
//
// Amber, not the mock's rose, for I1's reason one surface over: rose is the MEDICAL domain
// in the shipped palette, so a rose block says the same thing twice on a medical note and
// something false on a financial one. Amber is the open-ask register the stream chip and
// the inbox already use, and the words carry it either way.

import { type ReactNode, useState } from "react";
import type { AskCandidate, AskedQuestion, SentOutcome } from "./asked";

/** The pick mark and the "Something else" pen — drawn, so they scale with the row. */
function Check(): ReactNode {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d="M3.5 8.5l3 3 6-6.5" />
    </svg>
  );
}

function Pen(): ReactNode {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d="M10.5 2.5l3 3L6 13H3v-3z" />
    </svg>
  );
}

/** One option, as a row of the question's list: a radio mark, the name, and the detail
 * that tells it apart under it. Every row is the column's full width (the owner's pick of
 * three mocks, `docs/mocks/question-card/`), because chips sized to their words wrapped
 * into a ragged heap the moment one option was a sentence. */
function Candidate({
  candidate,
  picked,
  onPick,
  frozen,
}: {
  candidate: AskCandidate;
  picked: boolean;
  onPick: () => void;
  frozen: boolean;
}): ReactNode {
  return (
    <button
      type="button"
      className={`fb-q-opt${picked ? " fb-q-picked" : ""}`}
      aria-pressed={picked}
      disabled={frozen}
      onClick={onPick}
    >
      <span className="fb-q-radio" aria-hidden="true">
        {picked && <Check />}
      </span>
      <span className="fb-q-opt-body">
        <span className="fb-q-opt-name">{candidate.label}</span>
        {candidate.detail && <span className="fb-q-opt-detail">{candidate.detail}</span>}
      </span>
      {candidate.recommended && <span className="fb-q-rec">Suggested</span>}
    </button>
  );
}

/** The number a row leads with, or a check once it holds an answer — the same count the
 * header's progress makes, pinned to the row it is about. */
function RowMark({ n, done }: { n: number; done: boolean }): ReactNode {
  return (
    <span className={`fb-q-n${done ? " fb-q-n-done" : ""}`} aria-hidden="true">
      {done ? <Check /> : n}
    </span>
  );
}

/** The row's head: its mark, what it blocks, and the question. */
function RowHead({
  question,
  n,
  done,
}: {
  question: AskedQuestion;
  n: number;
  done: boolean;
}): ReactNode {
  return (
    <div className="fb-q-head">
      <RowMark n={n} done={done} />
      <div className="fb-q-hd">
        {question.blocks && (
          <p className="fb-q-why">
            Blocks <b>{question.blocks}</b>
          </p>
        )}
        <p className="fb-q-text">{question.question}</p>
      </div>
    </div>
  );
}

/** What a FROZEN row says about itself, and the whole of R3f's second review, finding 1.
 *
 * The row has to distinguish three things the old rendering collapsed into one: the words
 * that were paired to it, a prose-only reply whose words are the turn itself, and a
 * question the send LEFT OPEN. Saying "answered in your reply" over the third is a lie
 * the owner cannot check and the agent immediately contradicts — it re-asks exactly those
 * questions on its next turn, because `owner_reply_notice` was told the truth.
 *
 * A pair claimed with blank words (a reply turn hand-edited to `A:` and nothing) falls to
 * the middle line rather than an empty row: the pair IS on the turn, it just says
 * nothing. */
function Settled({ outcome }: { outcome: SentOutcome }): ReactNode {
  if (outcome.kind === "open") {
    return <p className="fb-q-open">still open — not answered in your reply</p>;
  }
  if (outcome.kind === "paired" && outcome.answer !== "") {
    return <p className="fb-q-answered">{outcome.answer}</p>;
  }
  return <p className="fb-q-answered">answered in your reply</p>;
}

/** One question's row: what it blocks, the question, and its answer affordance.
 *
 * Its own component because the typed ESCAPE is per-question local state, and because
 * that state is UI and nothing else — the answer itself still lives in the caller's
 * draft, so the block stays as inert as I6 requires.
 *
 * **Why a candidate row ALSO gets a way to type** (R3f's review, finding 4). The
 * candidates are not a structured set: they reach the PWA as ONE string (the tool's
 * list, joined by `asktools._candidates`, or a ledger row from before the list) that
 * `parseCandidates` splits, and the model retypes the resolver's set in its own words. Measured against real output, one unclosed paren makes a candidate
 * unreachable — and a row that renders candidates OR a field, never both, then has no
 * way at all to say "Dr. Ray Chen". Hardening the parser cannot fix that: every repair
 * available invents candidates the model never wrote, and a candidate the owner taps is
 * a sentence in his own note. The escape is the robust fix — the same field the
 * no-candidate row gets, one tap away — and it also answers the ordinary case the mock
 * never drew: none of the candidates is right. */
function QuestionRow({
  question,
  n,
  answer,
  onAnswer,
  outcome,
  readOnly,
}: {
  question: AskedQuestion;
  /** Its place in the set, counted from 1. */
  n: number;
  answer: string;
  onAnswer: (questionId: string, answer: string) => void;
  /** What the reply that settled this block did to THIS question — null while it is
   * live. Its presence is what freezes the row. */
  outcome: SentOutcome | null;
  /** The row can be READ but not answered here — see `QuestionBlock`. */
  readOnly: boolean;
}): ReactNode {
  const q = question;
  const frozen = outcome !== null;
  const [escaped, setEscaped] = useState(false);
  const picked = q.candidates.some((c) => c.value === answer);
  // Revealed by a tap, and revealed anyway while it holds words that are not a candidate
  // — a draft restored after a failed send has to come back visible, not stranded.
  const typing = q.candidates.length > 0 && (escaped || (answer !== "" && !picked));
  // The row's mark: on a live block, whether it holds an answer yet; on a frozen one,
  // whether the send actually answered it — never the same claim made from the draft.
  const done = frozen ? outcome.kind !== "open" : answer !== "";
  // The question and what it blocks, and nothing to answer WITH. Not disabled controls:
  // a grayed candidate invites a tap that cannot work, and the whole point of the state
  // is that this row has no id worth posting. The block's foot says where to answer.
  if (readOnly) {
    return (
      <div className="fb-q">
        <RowHead question={q} n={n} done={false} />
      </div>
    );
  }
  // A frozen row keeps only the option it was answered with: the rest were choices, and
  // a reopened thread reads as a receipt of what was said rather than a form to re-fill.
  const shown = frozen ? q.candidates.filter((c) => c.value === answer) : q.candidates;
  return (
    <div className="fb-q">
      <RowHead question={q} n={n} done={done} />
      <div className="fb-q-body">
        {q.candidates.length > 0 ? (
          <>
            {(shown.length > 0 || !frozen) && (
              <div className="fb-q-opts">
                {shown.map((c, i) => (
                  <Candidate
                    // The list is parsed from one string and never reorders; two
                    // identical candidates would otherwise collide on a value key.
                    // biome-ignore lint/suspicious/noArrayIndexKey: fixed, ordered list
                    key={i}
                    candidate={c}
                    picked={answer === c.value}
                    frozen={frozen}
                    // Tapping the picked one unpicks it: a stray tap has to be undoable
                    // for "nothing here commits anything" to be true in practice.
                    onPick={() => {
                      setEscaped(false);
                      onAnswer(q.id, answer === c.value ? "" : c.value);
                    }}
                  />
                ))}
                {!frozen && (
                  <button
                    type="button"
                    className={`fb-q-opt fb-q-else${typing ? " fb-q-picked" : ""}`}
                    aria-pressed={typing}
                    onClick={() => {
                      setEscaped(!typing);
                      // Opening it drops the pick it replaces; closing it drops the words.
                      // Either way the row is left saying one thing, and both are undoable.
                      if (answer !== "") onAnswer(q.id, "");
                    }}
                  >
                    <span className="fb-q-radio" aria-hidden="true">
                      <Pen />
                    </span>
                    <span className="fb-q-opt-body">
                      <span className="fb-q-opt-name">Something else</span>
                    </span>
                  </button>
                )}
              </div>
            )}
            {/* A frozen block whose answer was none of the candidates (typed free text, or
                a set answered from another device) still says what landed; a row the reply
                did not answer says THAT. */}
            {outcome !== null && !(outcome.kind === "paired" && picked) && (
              <Settled outcome={outcome} />
            )}
            {typing && !frozen && (
              <input
                className="fb-q-input"
                type="text"
                value={answer}
                autoComplete="off"
                placeholder="Type your answer"
                // biome-ignore lint/a11y/noAutofocus: the tap that revealed it asked for it
                autoFocus
                aria-label={q.question}
                onChange={(e) => onAnswer(q.id, e.target.value)}
              />
            )}
          </>
        ) : outcome !== null ? (
          <Settled outcome={outcome} />
        ) : (
          <input
            className="fb-q-input"
            type="text"
            value={answer}
            autoComplete="off"
            placeholder="Type your answer"
            aria-label={q.question}
            onChange={(e) => onAnswer(q.id, e.target.value)}
          />
        )}
      </div>
    </div>
  );
}

/** The whole block: the header's count, a row per question, and the foot that says what
 * the block does not do.
 *
 * **READ-ONLY is a third state, and it is the deploy window** (R3f's fourth review,
 * finding 2). Every ask persisted before the id echo shipped has a step carrying the
 * model's raw arguments and no ids, while its ledger row holds the real `q########` ones —
 * so a thread left waiting across the deploy would render tappable rows whose ids are
 * `asked.askedQuestions`' positional stand-ins. Sending those posts ids no open question
 * has: `clarify._pair` drops every one, `claim_waiting` consumes the set anyway, nothing
 * reaches the note, and the turn text then degrades to bare prose — which the frozen block
 * reads back as "answered in your reply" over rows that were never answered. Day one on
 * the live box, on the one screen the owner has.
 *
 * So the questions are SHOWN and nothing is offered to answer them with. The composer
 * still works: free text alone is `_pair`'s degrade and answers the oldest open question,
 * which is the first row here, so he is never stuck and nothing can be dropped as an
 * unknown id. **This state can be deleted once no `waiting_on_owner` thread predates the
 * echo** — with it, `askStep`'s legacy fallback and `asktools._refused`'s empty record. */
export function QuestionBlock({
  questions,
  answers,
  onAnswer,
  sent,
  readOnly = false,
}: {
  questions: readonly AskedQuestion[];
  /** The live draft, keyed by question id — the caller holds it until the composer
   * sends. On a frozen block this is the WORDS of `sent`, so a candidate the owner
   * tapped still draws as picked. */
  answers: Readonly<Record<string, string>>;
  /** Record one answer. LOCAL STATE ONLY — the caller holds it until the composer sends. */
  onAnswer: (questionId: string, answer: string) => void;
  /** What the reply that settled this block did to each question (`asked.sentOutcomes`),
   * or null while the block is live. Its presence is what freezes the block, and its
   * contents are what the header is allowed to claim. */
  sent: Readonly<Record<string, SentOutcome>> | null;
  /** The block can be read but not answered — see above. Live blocks only. */
  readOnly?: boolean;
}): ReactNode {
  if (questions.length === 0) return null;
  const n = questions.length;
  // What was ACTUALLY answered, never the size of the set. A send that answers one of
  // three is one of three on the header too — the count is the first thing the owner
  // reads, and "3 questions · answered" over a partial send is the same false report the
  // rows used to make, made once more in the loudest place on the block. A row `sent`
  // somehow has no entry for counts as OPEN, which is the honest side to fail to.
  const answered =
    sent === null ? 0 : questions.filter((q) => (sent[q.id]?.kind ?? "open") !== "open").length;
  const live = sent === null;
  // The live progress: rows holding an answer in the draft. It is what the composer's carry
  // strip counts too, said here beside the rows it counts.
  const drafted = questions.filter((q) => (answers[q.id] ?? "") !== "").length;
  const title = !live
    ? answered === n
      ? `${n} question${n === 1 ? "" : "s"} · answered`
      : answered === 0
        ? `${n} question${n === 1 ? "" : "s"} · still open`
        : `${n} questions · ${answered} answered, ${n - answered} still open`
    : readOnly
      ? `${n} question${n === 1 ? "" : "s"} · answer in your reply`
      : `${n === 1 ? "A question" : `${n} questions`} for you`;
  return (
    <section className={`fb-qblock${live ? "" : " fb-qblock-done"}`} aria-label="Questions">
      <header className="fb-qblock-head">
        <span className="fb-qblock-mark" aria-hidden="true">
          {live ? "?" : <Check />}
        </span>
        <div className="fb-qblock-hd">
          <p className="fb-qblock-title">{title}</p>
          {/* States what the block cannot do, where the owner would otherwise assume it
              does — the line that used to be the block's foot, said before the rows. */}
          {live && !readOnly && (
            <p className="fb-qblock-sub">
              Nothing here sends — your answers ride with your next message.
            </p>
          )}
        </div>
        {live && !readOnly && n > 1 && (
          <span className="fb-qblock-prog" role="img" aria-label={`${drafted} of ${n} answered`}>
            {questions.map((q) => (
              <i key={q.id} className={(answers[q.id] ?? "") !== "" ? "on" : undefined} />
            ))}
            <span aria-hidden="true">
              {drafted}/{n}
            </span>
          </span>
        )}
      </header>
      {questions.map((q, i) => (
        <QuestionRow
          key={q.id}
          question={q}
          n={i + 1}
          answer={answers[q.id] ?? ""}
          onAnswer={onAnswer}
          outcome={live ? null : (sent[q.id] ?? { kind: "open" })}
          readOnly={readOnly && live}
        />
      ))}
      {live && readOnly && (
        <p className="fb-q-foot">
          This ask predates the update, so it can only be answered in words: reply in the composer
          and your words answer the first question above. The rest stay open, and the agent is told
          so.
        </p>
      )}
    </section>
  );
}
