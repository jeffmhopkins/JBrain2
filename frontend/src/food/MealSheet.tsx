// The estimate sheet (mock A frame 2): the meal is already saved, so this only shows what the
// box made of it and lets a line be fixed. Delete sits behind a second tap.

import { useState } from "react";
import { Sheet } from "../components/Sheet";
import { CheckIcon, ChevronRightIcon } from "../components/icons";
import { clockTime, kcalText, mealLabel } from "./format";
import type { FoodItem, Meal } from "./types";

interface MealSheetProps {
  meal: Meal;
  photo: string | null;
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
}

function grams(n: number | null): string {
  return n === null ? "–" : `${Math.round(n)} g`;
}

export function MealSheet({
  meal,
  photo,
  saving,
  unsaved,
  stale,
  refusal,
  onClose,
  onFix,
  onRetry,
  onDelete,
}: MealSheetProps) {
  const [armed, setArmed] = useState(false);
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

  return (
    <Sheet title={`${mealLabel(meal.meal_label)} · ${clockTime(meal.eaten_at)}`} onClose={onClose}>
      <div className="food-est">
        {photo && <img className="food-est-photo" src={photo} alt="The meal" />}
        <div className="food-est-head">
          <span className="food-big">
            {ready ? kcalText(meal.kcal) : "–"}
            <small>kcal</small>
          </span>
          {unsaved ? (
            <span className="food-chip food-chip-warn">Not saved</span>
          ) : saving ? (
            <span className="food-chip">Saving…</span>
          ) : (
            <span className="food-chip food-chip-ok">
              <CheckIcon size={13} />
              Saved
            </span>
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

        {meal.note_text?.trim() && <p className="food-est-note">"{meal.note_text.trim()}"</p>}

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
            <div className="food-skel" aria-hidden="true">
              <span className="food-pending" />
              <span className="food-pending" />
              <span className="food-pending" />
            </div>
            <p className="food-hint" aria-live="polite">
              {stale
                ? "This is taking longer than usual."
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

        {ready && items.length > 0 && (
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
          {armed ? "Tap again — deletes this meal and its note" : "Delete meal"}
        </button>
      </div>
    </Sheet>
  );
}
