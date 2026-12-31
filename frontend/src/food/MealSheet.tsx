// The review sheet (FOOD_TRACKER_PLAN.md F4, logging-flow.html "Review" and "Photo"): what the
// box counted, line by line, each one fixable. A meal not yet approved counts nowhere until
// Approve and log; closing the sheet keeps it on the box as Needs review, and Discard deletes it.
// A logged meal shows the same lines, a star to make it a favorite, and Delete. Both deletes
// sit behind a second tap.

import { useEffect, useRef, useState } from "react";
import { BrainGlyph } from "../agent/glyphs";
import { Sheet } from "../components/Sheet";
import { CheckIcon, ChevronRightIcon, StarIcon } from "../components/icons";
import { useStreamFade } from "../streamFade";
import { FoodIcon } from "./FoodIcon";
import { iconForMeal } from "./foodIcons";
import { clockTime, dayTitle, kcalText, localDate, localInput, mealLabel } from "./format";
import { useMealLive } from "./mealLive";
import type { FoodItem, Meal } from "./types";

interface MealSheetProps {
  meal: Meal;
  photo: string | null;
  /** The meal's other pictures, after `photo`: a meal from the composer can have several. */
  more?: readonly string[] | undefined;
  /** Taken here and still on its way to the box. */
  saving: boolean;
  /** Taken here and the box couldn't be reached; Try again re-sends it. */
  unsaved: boolean;
  /** Estimating for longer than the screen polls. */
  stale: boolean;
  /** The box's 409 on Try again: final, so neither polls nor retries follow. */
  refusal: string | null;
  onClose: () => void;
  onFix: (item: FoodItem) => void;
  onRetry: () => Promise<void>;
  onDelete: () => Promise<void>;
  /** Approve and log; absent once the meal is logged. */
  onApprove?: (() => Promise<void>) | undefined;
  /** Open Make a favorite for a logged meal. */
  onFavourite?: (() => void) | undefined;
  /** The favorite this meal is (`favouriteOf`), named when the list is loaded: said in place of
   *  Make a favorite, so the sheet agrees with the row's star. */
  favourite?: { name: string | null; from: boolean } | null;
  /** Add a line the count missed, then open it to fix. */
  onAddLine?: (() => Promise<void>) | undefined;
  /** Approve a meal that counted nothing (water, black coffee) as one 0 kcal line. */
  onLogZero?: (() => Promise<void>) | undefined;
  /** Save a retyped description: a meal still waiting is counted again from it. */
  onRetext?: ((text: string) => Promise<void>) | undefined;
  /** Move the meal to when it was eaten, an ISO time. */
  onRetime?: ((eatenAt: string) => Promise<void>) | undefined;
  /** A picture chosen from the phone: where its time came from, said beside it. */
  taken?: Taken | undefined;
  /** The picture of what was left (F9), or null with none. */
  after?: string | null;
  /** Send a picture of the plate after eating, and what the owner says they ate or left: the
   *  box counts only what was eaten. */
  onAfterPhoto?: ((photo: File, note?: string) => Promise<void>) | undefined;
  /** Correct the counted meal in words (F9b): the box recounts just what it is about. */
  onAdjust?: ((text: string) => Promise<void>) | undefined;
  /** Apply the correction's proposed lines, or drop it and keep the meal as it is (F9c). */
  onApproveAdjust?: (() => Promise<void>) | undefined;
  onDismissAdjust?: (() => Promise<void>) | undefined;
  /** Scale the whole meal to a portion, 1 as counted (F9d). */
  onPortion?: ((portion: number) => Promise<void>) | undefined;
  /** Drop the after photo: the meal counts whole again. */
  onRemoveAfter?: (() => Promise<void>) | undefined;
  /** Work out what was left again, after that failed or stalled. */
  onRetryLeftovers?: (() => Promise<void>) | undefined;
}

/** Where a chosen picture's meal time came from. `old`: taken days ago, so logged now, with
 *  the photo's time (`at`) one tap away. */
export type Taken = { from: "photo" | "file" | "now" } | { from: "old"; at: string };

/** Retiming reaches back a year at most (the box refuses further). */
const RETIME_BACK_MS = 365 * 24 * 3600_000;

const TAKEN_HINT = {
  photo: "From when the photo was taken.",
  file: "From the picture's file date. Check it's right.",
  now: "The picture had no time on it. Set when you ate it.",
} as const;

/** "Dec 19", or "Dec 19, 2025" for another year. */
function takenDay(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    ...(d.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" }),
  });
}

/** "Today 8:10 AM", "Yesterday …", or a short weekday date. */
function eatenText(iso: string): string {
  return `${dayTitle(localDate(new Date(iso)), localDate())} ${clockTime(iso)}`;
}

function grams(n: number | null): string {
  return n === null ? "–" : `${Math.round(n)} g`;
}

/** The estimate's own account (F8b): open and following the newest words while the box
 *  works the meal out, then folded away under the lines as how it was worked out. */
function Analysis({ text, live }: { text: string; live: boolean }) {
  const [open, setOpen] = useState(live);
  const box = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  // The word fade every streaming surface shares, so it reads the way chat's reasoning does.
  useStreamFade(box, live, text);
  // biome-ignore lint/correctness/useExhaustiveDependencies: each new piece of text re-follows.
  useEffect(() => {
    const el = box.current;
    if (el && live && follow.current) el.scrollTop = el.scrollHeight;
  }, [text, live]);
  return (
    <details
      className="food-analysis"
      open={open}
      onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}
    >
      <summary className="food-analysis-sum">
        <BrainGlyph className="food-analysis-ic" />
        <span>{live ? "Working it out…" : "How this was worked out"}</span>
      </summary>
      <div
        className="food-analysis-trace"
        ref={box}
        onScroll={(e) => {
          const el = e.currentTarget;
          follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
        }}
      >
        {text}
      </div>
    </details>
  );
}

/** The meal's pictures: one large, and with more than one a strip under it whose tap shows that
 *  one large instead. */
function Photos({ first, more }: { first: string; more: readonly string[] }) {
  const all = [first, ...more];
  const [shown, setShown] = useState(0);
  const big = all[shown] ?? first;
  return (
    <>
      <img
        className="food-est-photo"
        src={big}
        alt={all.length > 1 ? `The meal, photo ${shown + 1}` : "The meal"}
      />
      {all.length > 1 && (
        <div className="food-est-shots" aria-label="Photos">
          {all.map((url, i) => (
            <button
              key={url}
              type="button"
              className={`food-est-shot${i === shown ? " on" : ""}`}
              aria-label={`Show photo ${i + 1}`}
              aria-pressed={i === shown}
              onClick={() => setShown(i)}
            >
              <img src={url} alt="" />
            </button>
          ))}
        </div>
      )}
    </>
  );
}

/** "50% eaten of 135 g": a line the after photo scaled down, said against what was served. */
function ateText(item: FoodItem): string | null {
  if (item.left_share == null) return null;
  const ate = Math.round((1 - item.left_share) * 100);
  return `${ate}% eaten of ${grams(item.served_grams ?? null)}`;
}

/** The kcal the plate held as served, when any line was left in part; else null. */
function servedKcal(items: readonly FoodItem[]): number | null {
  if (!items.some((i) => i.left_share != null)) return null;
  return items.reduce((n, i) => n + ((i.left_share != null ? i.served_kcal : i.kcal) ?? 0), 0);
}

/** What was left (F9): the after picture beside the before one, what the box made of it, and
 *  its own retake and remove. Without one, a single button that opens the phone's camera. */
function AfterPhoto({
  meal,
  before,
  after,
  stale,
  busy,
  onPick,
  onSay,
  onRemove,
  onRetry,
}: {
  meal: Meal;
  before: string | null;
  after: string | null;
  stale: boolean;
  busy: boolean;
  onPick: () => void;
  /** Say what was eaten in words instead of a picture: the meal's correction box. */
  onSay?: (() => void) | undefined;
  onRemove?: (() => void) | undefined;
  onRetry?: (() => void) | undefined;
}) {
  if (after === null) {
    return (
      <div className="food-after-add">
        <button type="button" className="food-btn food-btn-block" disabled={busy} onClick={onPick}>
          Didn't finish? Add an after photo
        </button>
        <p className="food-hint">
          JBrain works out what was left and counts only what you ate.
          {onSay && (
            <>
              {" "}
              <button type="button" className="food-est-when-use" disabled={busy} onClick={onSay}>
                Or just say what you ate
              </button>
            </>
          )}
        </p>
      </div>
    );
  }
  const status = meal.leftovers_status ?? null;
  return (
    <div className="food-after">
      <div className="food-after-pair">
        {before && (
          <figure className="food-after-shot">
            <img src={before} alt="The meal before" />
            <figcaption>Before</figcaption>
          </figure>
        )}
        <figure className="food-after-shot">
          <img src={after} alt="What was left" />
          <figcaption>After</figcaption>
        </figure>
      </div>
      {meal.after_note?.trim() && <p className="food-est-note">"{meal.after_note.trim()}"</p>}
      <p className="food-hint" aria-live="polite">
        {status === "estimating"
          ? stale
            ? "This is taking longer than usual."
            : "Working out what was left…"
          : status === "failed"
            ? "Couldn't work out what was left. The meal counts whole for now."
            : (meal.leftovers_note ?? "Counted what you ate.")}
      </p>
      <div className="food-hc-row">
        {onRetry && (status === "failed" || (status === "estimating" && stale)) && (
          <button
            type="button"
            className="food-btn food-btn-primary"
            disabled={busy}
            onClick={onRetry}
          >
            Try again
          </button>
        )}
        <button type="button" className="food-btn" disabled={busy} onClick={onPick}>
          Retake
        </button>
        {onRemove && (
          <button type="button" className="food-btn" disabled={busy} onClick={onRemove}>
            Remove
          </button>
        )}
      </div>
    </div>
  );
}

/** The after picture just taken, before it goes: what the owner ate or left can be said beside
 *  it, and the box reads both. */
function AfterCompose({
  url,
  busy,
  onSend,
  onCancel,
}: {
  url: string;
  busy: boolean;
  onSend: (note: string) => void;
  onCancel: () => void;
}) {
  const [note, setNote] = useState("");
  return (
    <div className="food-after">
      <div className="food-after-pair">
        <figure className="food-after-shot">
          <img src={url} alt="What was left" />
          <figcaption>After</figcaption>
        </figure>
      </div>
      <textarea
        className="food-est-input"
        aria-label="What you ate or left"
        placeholder="Anything to add? e.g. ate all the noodles, left most of the meat"
        value={note}
        maxLength={ADJUST_MAX}
        rows={2}
        onChange={(e) => setNote(e.target.value)}
      />
      <div className="food-hc-row">
        <button type="button" className="food-btn" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          className="food-btn food-btn-primary"
          disabled={busy}
          onClick={() => onSend(note.trim())}
        >
          Send
        </button>
      </div>
    </div>
  );
}

/** The box's caps on the owner's words about a counted meal (api/food.py AFTER_NOTE_MAX). */
const ADJUST_MAX = 1000;

const ADJUST_PLACEHOLDER = "e.g. I used ground turkey instead of beef";
const ATE_PLACEHOLDER = "e.g. I only ate about half the noodles";

/** The portions the sheet steps through: the box takes any from a quarter to four times. */
export const PORTIONS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4] as const;

/** "1.5×", "¾×": the portion as said on the sheet. */
export function portionText(p: number): string {
  const named: Record<string, string> = { "0.25": "¼", "0.5": "½", "0.75": "¾" };
  return `${named[String(p)] ?? String(Math.round(p * 100) / 100)}×`;
}

/** The whole meal scaled at once (F9d): smaller or bigger by steps, the totals above following
 *  live, and saved only on Save; Back to 1× undoes it. */
function Portion({
  saved,
  draft,
  busy,
  onDraft,
  onSave,
}: {
  saved: number;
  draft: number;
  busy: boolean;
  onDraft: (p: number) => void;
  onSave: (p: number) => void;
}) {
  // A portion between the steps (one saved some other way) steps to its neighbors.
  const lower = [...PORTIONS].reverse().find((p) => p < draft - 1e-6);
  const higher = PORTIONS.find((p) => p > draft + 1e-6);
  const changed = Math.abs(draft - saved) > 1e-6;
  return (
    <div className="food-portion">
      <span className="food-portion-lbl">Whole meal</span>
      <fieldset className="food-portion-step" aria-label="Whole meal portion">
        <button
          type="button"
          className="food-btn"
          aria-label="Smaller portion"
          disabled={busy || lower === undefined}
          onClick={() => lower !== undefined && onDraft(lower)}
        >
          −
        </button>
        <output className="food-portion-val" aria-live="polite">
          {portionText(draft)}
        </output>
        <button
          type="button"
          className="food-btn"
          aria-label="Bigger portion"
          disabled={busy || higher === undefined}
          onClick={() => higher !== undefined && onDraft(higher)}
        >
          +
        </button>
      </fieldset>
      {changed ? (
        <div className="food-hc-row">
          <button type="button" className="food-btn" disabled={busy} onClick={() => onDraft(saved)}>
            Cancel
          </button>
          <button
            type="button"
            className="food-btn food-btn-primary"
            disabled={busy}
            onClick={() => onSave(draft)}
          >
            Save portion
          </button>
        </div>
      ) : (
        Math.abs(saved - 1) > 1e-6 && (
          <button
            type="button"
            className="food-est-when-use"
            disabled={busy}
            onClick={() => onSave(1)}
          >
            Back to 1×
          </button>
        )
      )}
    </div>
  );
}

/** "+12 g" or "−5 g": a change said with its sign, nothing for none. */
function delta(now: number, next: number, unit: string): string {
  const d = Math.round(next) - Math.round(now);
  if (d === 0) return "no change";
  return `${d > 0 ? "+" : "−"}${Math.abs(d)}${unit}`;
}

/** What approving the correction would do (F9c): the meal's lines after it, those it drops,
 *  and how the totals move, with Approve and Dismiss. Nothing changes until Approve. */
function Proposal({
  meal,
  busy,
  onApprove,
  onDismiss,
}: {
  meal: Meal;
  busy: boolean;
  onApprove?: (() => void) | undefined;
  onDismiss?: (() => void) | undefined;
}) {
  const p = meal.adjust_proposal;
  if (!p) return null;
  const said = meal.adjust_text?.trim() ?? "";
  return (
    <section className="food-proposal" aria-label="Suggested change">
      <p className="food-hint">
        For "{said}", JBrain suggests{meal.adjust_note ? `: ${meal.adjust_note}` : ":"}
      </p>
      <div className="food-items">
        {p.items.map((it, i) => (
          <div
            // biome-ignore lint/suspicious/noArrayIndexKey: the proposal's lines have no ids.
            key={i}
            className={`food-item food-proposal-line${it.change === "same" ? "" : " changed"}`}
          >
            <span className="food-item-nm">
              {it.name}
              <span className="food-item-g">
                {grams(it.grams)}
                {it.change === "changed" ? " · changed" : it.change === "new" ? " · new" : ""}
              </span>
            </span>
            <span className="food-item-k">{kcalText(it.kcal)}</span>
          </div>
        ))}
        {p.removed.map((name) => (
          <div key={`gone-${name}`} className="food-item food-proposal-line removed">
            <span className="food-item-nm">
              <s>{name}</s>
              <span className="food-item-g">removed</span>
            </span>
          </div>
        ))}
      </div>
      <p className="food-proposal-sum">
        {kcalText(meal.kcal)} → <b>{kcalText(p.kcal)} kcal</b> (
        {delta(meal.kcal ?? 0, p.kcal, " kcal")}) · protein{" "}
        {delta(meal.protein_g ?? 0, p.protein_g, " g")} · carbs{" "}
        {delta(meal.carbs_g ?? 0, p.carbs_g, " g")} · fat {delta(meal.fat_g ?? 0, p.fat_g, " g")}
      </p>
      <div className="food-hc-row">
        {onDismiss && (
          <button type="button" className="food-btn" disabled={busy} onClick={onDismiss}>
            Dismiss
          </button>
        )}
        {onApprove && (
          <button
            type="button"
            className="food-btn food-btn-primary"
            disabled={busy}
            onClick={onApprove}
          >
            Approve change
          </button>
        )}
      </div>
    </section>
  );
}

/** A counted meal corrected in words (F9b): what was said, the recount from it and what it
 *  changed, and a box to say something else. The lines stay counted until the new ones land. */
function Adjust({
  meal,
  stale,
  busy,
  draft,
  placeholder,
  onOpen,
  onDraft,
  onCancel,
  onSend,
  onApprove,
  onDismiss,
}: {
  meal: Meal;
  stale: boolean;
  busy: boolean;
  draft: string | null;
  placeholder: string;
  onOpen: () => void;
  onDraft: (text: string) => void;
  onCancel: () => void;
  onSend: (text: string) => void;
  onApprove?: (() => void) | undefined;
  onDismiss?: (() => void) | undefined;
}) {
  const status = meal.adjust_status ?? null;
  const said = meal.adjust_text?.trim() ?? "";
  const working = status === "estimating";
  if (status === "proposed" && meal.adjust_proposal) {
    return (
      <div className="food-adjust">
        <Proposal meal={meal} busy={busy} onApprove={onApprove} onDismiss={onDismiss} />
      </div>
    );
  }
  return (
    <div className="food-adjust">
      {status && status !== "proposed" && said && (
        <>
          <p className="food-hint" aria-live="polite">
            {working
              ? stale
                ? "This is taking longer than usual."
                : `Adjusting for "${said}"…`
              : status === "failed"
                ? `Couldn't make that change ("${said}"). The meal is as it was.`
                : `You said "${said}". ${meal.adjust_note ?? "Counted again."}`}
          </p>
          {(status === "failed" || (working && stale)) && (
            <button
              type="button"
              className="food-btn food-btn-primary"
              disabled={busy}
              onClick={() => onSend(said)}
            >
              Try again
            </button>
          )}
        </>
      )}
      {draft !== null ? (
        <div className="food-est-edit">
          <textarea
            className="food-est-input"
            aria-label="What to change"
            placeholder={placeholder}
            value={draft}
            maxLength={ADJUST_MAX}
            rows={3}
            // biome-ignore lint/a11y/noAutofocus: the owner just asked to say what changed.
            autoFocus
            onChange={(e) => onDraft(e.target.value)}
          />
          <p className="food-hint">
            JBrain counts just that part again. Foods you weighed keep their weight.
          </p>
          <div className="food-hc-row">
            <button type="button" className="food-btn" disabled={busy} onClick={onCancel}>
              Cancel
            </button>
            <button
              type="button"
              className="food-btn food-btn-primary"
              disabled={busy || draft.trim() === ""}
              onClick={() => onSend(draft.trim())}
            >
              Count it again
            </button>
          </div>
        </div>
      ) : (
        !working && (
          <button
            type="button"
            className="food-btn food-btn-block"
            disabled={busy}
            onClick={onOpen}
          >
            Something different? Tell JBrain
          </button>
        )
      )}
    </div>
  );
}

export function MealSheet({
  meal,
  photo,
  more = [],
  saving,
  unsaved,
  stale,
  refusal,
  onClose,
  onFix,
  onRetry,
  onDelete,
  onApprove,
  onFavourite,
  favourite = null,
  onAddLine,
  onLogZero,
  onRetext,
  onRetime,
  taken,
  after = null,
  onAfterPhoto,
  onAdjust,
  onApproveAdjust,
  onDismissAdjust,
  onPortion,
  onRemoveAfter,
  onRetryLeftovers,
}: MealSheetProps) {
  const afterInput = useRef<HTMLInputElement>(null);
  // The after picture just taken, held here until Send so words can go with it.
  const [picked, setPicked] = useState<{ file: File; url: string } | null>(null);
  // The correction being written, or null while the box is closed.
  const [fixing, setFixing] = useState<string | null>(null);
  const [fixHint, setFixHint] = useState(ADJUST_PLACEHOLDER);
  useEffect(
    () => () => {
      if (picked) URL.revokeObjectURL(picked.url);
    },
    [picked],
  );
  const [armed, setArmed] = useState(false);
  // The description being retyped, or null while it is shown as said.
  const [draft, setDraft] = useState<string | null>(null);
  // When it was eaten, being changed (a `datetime-local` value), or null while shown.
  const [when, setWhen] = useState<string | null>(null);
  // A note with clarification answers on it can't be retyped without dropping them.
  const retextable = onRetext !== undefined && meal.note_editable !== false;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(act: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await act();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const ready = meal.status === "ready" && !unsaved;
  const canRetry =
    refusal === null &&
    (unsaved || meal.status === "failed" || (meal.status === "estimating" && stale));
  const items = [...meal.items].sort((a, b) => a.position - b.position);
  const logged = meal.approved_at !== null;
  const canApprove =
    !logged && !saving && !unsaved && meal.status !== "estimating" && items.length > 0;
  // A failed count can still be logged by hand: its lines are the owner's, added here.
  const showItems = (ready || meal.status === "failed") && items.length > 0;
  const canEdit = !logged && !saving && !unsaved && meal.status !== "estimating";
  const analysis = meal.analysis?.trim() ?? "";
  const servedAll = ready ? servedKcal(items) : null;
  // Only a counted meal has lines to judge the leftovers against, or to correct.
  const canAfter = onAfterPhoto !== undefined && ready && items.length > 0 && !saving;
  const canAdjust = onAdjust !== undefined && ready && items.length > 0 && !saving;
  // A pass reading the lines, or a correction waiting on them, holds the portion still.
  const canPortion =
    onPortion !== undefined &&
    ready &&
    items.length > 0 &&
    !saving &&
    meal.leftovers_status !== "estimating" &&
    meal.adjust_status !== "estimating" &&
    meal.adjust_status !== "proposed";
  const savedPortion = meal.portion ?? 1;
  const [portionDraft, setPortionDraft] = useState<number | null>(null);
  // A portion chosen but not saved is of these lines: a recount, another meal or a saved
  // portion from elsewhere starts it again.
  // biome-ignore lint/correctness/useExhaustiveDependencies: each of these is a fresh set of lines.
  useEffect(() => setPortionDraft(null), [meal.id, savedPortion, meal.estimate_run]);
  // While a portion is being chosen everything shown scales with it, before it is saved; once
  // the control hides (a pass started), so does the preview.
  const scale = canPortion && portionDraft !== null ? portionDraft / savedPortion : 1;
  const sc = (n: number | null) => (n === null ? null : n * scale);
  const served = sc(servedAll);
  // While it counts, the account streams in like a chat reply; the stored one is the record.
  const working = useMealLive(
    meal.id,
    meal.status === "estimating",
    meal.analysis ?? "",
    meal.estimate_run ?? null,
  ).trim();

  return (
    <Sheet title={`${mealLabel(meal.meal_label)} · ${clockTime(meal.eaten_at)}`} onClose={onClose}>
      <div className="food-est">
        {photo && <Photos first={photo} more={more} />}
        <div className="food-est-head">
          {/* What the row shows in the photo's place, so the sheet opens on the same meal. */}
          {!photo && <FoodIcon id={iconForMeal(meal)} className="food-est-icon" size={30} />}
          <span className="food-big">
            {ready ? kcalText(sc(meal.kcal)) : "–"}
            <small>kcal</small>
            {served !== null && <small className="food-served">of {kcalText(served)} served</small>}
          </span>
          {unsaved ? (
            <span className="food-chip food-chip-warn">Not saved</span>
          ) : saving ? (
            <span className="food-chip">Saving…</span>
          ) : logged ? (
            <span className="food-chip food-chip-ok">
              <CheckIcon size={13} />
              Logged
            </span>
          ) : (
            <span className="food-chip food-chip-warn">Needs review</span>
          )}
        </div>

        {ready && (
          <div className="food-macros">
            <span className="food-macro">
              <b>{grams(sc(meal.protein_g))}</b>
              <span>protein</span>
            </span>
            <span className="food-macro">
              <b>{grams(sc(meal.carbs_g))}</b>
              <span>carbs</span>
            </span>
            <span className="food-macro">
              <b>{grams(sc(meal.fat_g))}</b>
              <span>fat</span>
            </span>
          </div>
        )}

        {draft !== null ? (
          <div className="food-est-edit">
            <textarea
              className="food-est-input"
              aria-label="What you had"
              value={draft}
              maxLength={4000}
              rows={3}
              // biome-ignore lint/a11y/noAutofocus: the owner just tapped the words to change them.
              autoFocus
              onChange={(e) => setDraft(e.target.value)}
            />
            <p className="food-hint">
              {logged
                ? "The count stays as logged; fix a line below to change it."
                : "Saving counts it again from these words."}
            </p>
            <div className="food-hc-row">
              <button
                type="button"
                className="food-btn"
                disabled={busy}
                onClick={() => setDraft(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="food-btn food-btn-primary"
                disabled={busy || (draft.trim() === "" && !meal.photo_attachment_id)}
                onClick={() =>
                  run(async () => {
                    await onRetext?.(draft.trim());
                    setDraft(null);
                  })
                }
              >
                Save
              </button>
            </div>
          </div>
        ) : meal.note_text?.trim() ? (
          retextable && !saving && !unsaved ? (
            <button
              type="button"
              className="food-est-note"
              aria-label={`Edit what you had: ${meal.note_text.trim()}`}
              onClick={() => setDraft(meal.note_text?.trim() ?? "")}
            >
              "{meal.note_text.trim()}"
            </button>
          ) : (
            <p className="food-est-note">"{meal.note_text.trim()}"</p>
          )
        ) : (
          retextable &&
          !saving &&
          !unsaved && (
            <button type="button" className="food-est-add" onClick={() => setDraft("")}>
              Add what you had
            </button>
          )
        )}

        {onRetime &&
          !saving &&
          !unsaved &&
          (when !== null ? (
            <div className="food-est-edit">
              <input
                className="food-est-when-input"
                type="datetime-local"
                aria-label="When you ate it"
                value={when}
                min={localInput(new Date(Date.now() - RETIME_BACK_MS))}
                max={localInput(new Date())}
                onChange={(e) => setWhen(e.target.value)}
              />
              <div className="food-hc-row">
                <button
                  type="button"
                  className="food-btn"
                  disabled={busy}
                  onClick={() => setWhen(null)}
                >
                  Cancel
                </button>
                <button
                  type="button"
                  className="food-btn food-btn-primary"
                  disabled={busy || when === "" || Number.isNaN(new Date(when).getTime())}
                  onClick={() =>
                    run(async () => {
                      await onRetime(new Date(when).toISOString());
                      setWhen(null);
                    })
                  }
                >
                  Save
                </button>
              </div>
            </div>
          ) : (
            <div className="food-est-when">
              <button
                type="button"
                className="food-est-when-btn"
                aria-label={`Change when you ate it: ${eatenText(meal.eaten_at)}`}
                onClick={() => setWhen(localInput(new Date(meal.eaten_at)))}
              >
                <span>Eaten {eatenText(meal.eaten_at)}</span>
                <span className="food-est-when-change">Change</span>
              </button>
              {taken?.from === "old" ? (
                <p className="food-hint">
                  Photo taken {takenDay(taken.at)}, logged now
                  {Date.now() - Date.parse(taken.at) <= RETIME_BACK_MS && (
                    <>
                      {" · "}
                      <button
                        type="button"
                        className="food-est-when-use"
                        disabled={busy}
                        onClick={() => run(() => onRetime(taken.at))}
                      >
                        Use that time
                      </button>
                    </>
                  )}
                </p>
              ) : (
                taken && <p className="food-hint">{TAKEN_HINT[taken.from]}</p>
              )}
            </div>
          ))}

        {refusal !== null && meal.status !== "ready" ? (
          <p className="food-hint" aria-live="polite">
            {refusal}
          </p>
        ) : unsaved ? (
          <p className="food-hint">
            Couldn't reach the box — the photo is kept here until it goes.
          </p>
        ) : meal.status === "estimating" ? (
          <>
            {working ? (
              <Analysis text={working} live />
            ) : (
              <div className="food-skel" aria-hidden="true">
                <span className="food-pending" />
                <span className="food-pending" />
                <span className="food-pending" />
              </div>
            )}
            <p className="food-hint" aria-live="polite">
              {stale
                ? "This is taking longer than usual."
                : working
                  ? "Working it out… the lines land here when it's done."
                  : "Estimating… the lines land here in a few seconds."}
            </p>
          </>
        ) : meal.status === "failed" ? (
          <p className="food-hint" aria-live="polite">
            Couldn't estimate this one.
          </p>
        ) : null}

        {canRetry && (
          <button
            type="button"
            className="food-btn food-btn-primary"
            disabled={busy}
            onClick={() => void run(onRetry)}
          >
            Try again
          </button>
        )}

        {showItems && (
          <>
            <div className="food-items">
              {items.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  className="food-item"
                  onClick={() => onFix(item)}
                >
                  <span className="food-item-nm">
                    {item.name}
                    <span className="food-item-g">
                      {item.source === "model" ? "~" : ""}
                      {grams(sc(item.grams))}
                      {item.source === "usual" ? " · usual" : ""}
                      {item.source === "owner" ? " · fixed by you" : ""}
                      {ateText(item) ? ` · ${ateText(item)}` : ""}
                    </span>
                  </span>
                  <span className="food-item-k">{kcalText(sc(item.kcal))}</span>
                  <span className="food-item-chev" aria-hidden="true">
                    <ChevronRightIcon size={18} />
                  </span>
                </button>
              ))}
            </div>
            <p className="food-hint">
              Tap a line to fix it · about ±30% for a meal JBrain hasn't seen before
            </p>
          </>
        )}

        {canPortion && (
          <Portion
            saved={savedPortion}
            draft={portionDraft ?? savedPortion}
            busy={busy}
            onDraft={(p) => setPortionDraft(Math.abs(p - savedPortion) < 1e-6 ? null : p)}
            onSave={(p) =>
              void run(async () => {
                await onPortion?.(p);
                setPortionDraft(null);
              })
            }
          />
        )}

        {canAdjust && (
          <Adjust
            meal={meal}
            stale={stale}
            busy={busy}
            draft={fixing}
            placeholder={fixHint}
            onOpen={() => {
              setFixHint(ADJUST_PLACEHOLDER);
              setFixing("");
            }}
            onDraft={setFixing}
            onCancel={() => setFixing(null)}
            onApprove={onApproveAdjust ? () => void run(onApproveAdjust) : undefined}
            onDismiss={onDismissAdjust ? () => void run(onDismissAdjust) : undefined}
            onSend={(text) =>
              void run(async () => {
                await onAdjust?.(text);
                setFixing(null);
              })
            }
          />
        )}

        {canAfter && (
          <>
            {picked ? (
              <AfterCompose
                url={picked.url}
                busy={busy}
                onCancel={() => setPicked(null)}
                onSend={(note) =>
                  void run(async () => {
                    await onAfterPhoto?.(picked.file, note || undefined);
                    setPicked(null);
                  })
                }
              />
            ) : (
              <AfterPhoto
                meal={meal}
                before={photo}
                after={after}
                stale={stale}
                busy={busy}
                onPick={() => afterInput.current?.click()}
                onSay={
                  canAdjust &&
                  meal.adjust_status !== "estimating" &&
                  meal.adjust_status !== "proposed"
                    ? () => {
                        setFixHint(ATE_PLACEHOLDER);
                        setFixing("");
                      }
                    : undefined
                }
                onRemove={onRemoveAfter ? () => void run(onRemoveAfter) : undefined}
                onRetry={onRetryLeftovers ? () => void run(onRetryLeftovers) : undefined}
              />
            )}
            <input
              ref={afterInput}
              type="file"
              accept="image/*"
              capture="environment"
              hidden
              data-testid="food-after-input"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (file) setPicked({ file, url: URL.createObjectURL(file) });
              }}
            />
          </>
        )}

        {meal.status !== "estimating" && analysis && <Analysis text={analysis} live={false} />}

        {canEdit && (onAddLine || onLogZero) && (
          <div className="food-hc-row">
            {onAddLine && (
              <button
                type="button"
                className="food-btn"
                disabled={busy}
                onClick={() => void run(onAddLine)}
              >
                Add a line
              </button>
            )}
            {onLogZero && items.length === 0 && (
              <button
                type="button"
                className="food-btn"
                disabled={busy}
                onClick={() => void run(onLogZero)}
              >
                Log as 0 kcal
              </button>
            )}
          </div>
        )}
        {!logged && onApprove && (
          <button
            type="button"
            className="food-btn food-btn-primary food-btn-block"
            disabled={busy || !canApprove}
            onClick={() => void run(onApprove)}
          >
            {meal.status === "estimating" ? "Counting…" : "Approve and log"}
          </button>
        )}
        {logged && favourite ? (
          <p className="food-fav-from">
            <StarIcon size={16} filled />
            {favourite.name ? (
              <span>
                {favourite.from ? "From your favorite: " : "Matches your favorite: "}
                <b>{favourite.name}</b>
              </span>
            ) : (
              <span>From one of your favorites</span>
            )}
          </p>
        ) : (
          logged &&
          onFavourite &&
          meal.status === "ready" &&
          items.length > 0 && (
            <button type="button" className="food-btn food-btn-block" onClick={onFavourite}>
              <StarIcon size={16} /> Make a favorite
            </button>
          )
        )}

        {error && (
          <p className="food-error-line" role="alert">
            {error}
          </p>
        )}

        <button
          type="button"
          className={`sheet-action sheet-action-danger${armed ? " armed" : ""}`}
          disabled={busy}
          onClick={() => {
            if (!armed) {
              setArmed(true);
              return;
            }
            void run(onDelete);
          }}
          onBlur={() => setArmed(false)}
        >
          {logged
            ? armed
              ? "Tap again — deletes this meal and its note"
              : "Delete meal"
            : armed
              ? "Tap again — discards this meal and its photo"
              : "Discard"}
        </button>
      </div>
    </Sheet>
  );
}
