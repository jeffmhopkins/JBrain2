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
  /** Send a picture of the plate after eating: the box counts only what was eaten. */
  onAfterPhoto?: ((photo: File) => Promise<void>) | undefined;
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
  onRemove,
  onRetry,
}: {
  meal: Meal;
  before: string | null;
  after: string | null;
  stale: boolean;
  busy: boolean;
  onPick: () => void;
  onRemove?: (() => void) | undefined;
  onRetry?: (() => void) | undefined;
}) {
  if (after === null) {
    return (
      <div className="food-after-add">
        <button type="button" className="food-btn food-btn-block" disabled={busy} onClick={onPick}>
          Didn't finish? Add an after photo
        </button>
        <p className="food-hint">JBrain works out what was left and counts only what you ate.</p>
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
  onRemoveAfter,
  onRetryLeftovers,
}: MealSheetProps) {
  const afterInput = useRef<HTMLInputElement>(null);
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
  const served = ready ? servedKcal(items) : null;
  // Only a counted meal has lines to judge the leftovers against.
  const canAfter = onAfterPhoto !== undefined && ready && items.length > 0 && !saving;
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
            {ready ? kcalText(meal.kcal) : "–"}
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
              <b>{grams(meal.protein_g)}</b>
              <span>protein</span>
            </span>
            <span className="food-macro">
              <b>{grams(meal.carbs_g)}</b>
              <span>carbs</span>
            </span>
            <span className="food-macro">
              <b>{grams(meal.fat_g)}</b>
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
                      {grams(item.grams)}
                      {item.source === "usual" ? " · usual" : ""}
                      {item.source === "owner" ? " · fixed by you" : ""}
                      {ateText(item) ? ` · ${ateText(item)}` : ""}
                    </span>
                  </span>
                  <span className="food-item-k">{kcalText(item.kcal)}</span>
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

        {canAfter && (
          <>
            <AfterPhoto
              meal={meal}
              before={photo}
              after={after}
              stale={stale}
              busy={busy}
              onPick={() => afterInput.current?.click()}
              onRemove={onRemoveAfter ? () => void run(onRemoveAfter) : undefined}
              onRetry={onRetryLeftovers ? () => void run(onRetryLeftovers) : undefined}
            />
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
                if (file) void run(async () => onAfterPhoto?.(file));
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
