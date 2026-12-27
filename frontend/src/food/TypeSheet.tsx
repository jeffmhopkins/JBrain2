// Type a meal (logging-flow.html "Type a meal"): a sentence of what was eaten, the meal slot,
// and the favourites as chips. Count calories sends the words to the box, whose model counts
// them like a photo; the review that follows is where it is approved. Typing a favourite's name
// offers that favourite instead, since its count was approved already.

import { useState } from "react";
import { Sheet } from "../components/Sheet";
import { StarIcon } from "../components/icons";
import { kcalText, mealLabel } from "./format";
import type { Favourite, MealLabel } from "./types";

const SLOTS: MealLabel[] = ["breakfast", "lunch", "dinner", "snack"];
/** The box files a meal under the slot its time falls in, so a picked slot is a time in it. */
const SLOT_TIME: Record<MealLabel, [number, number]> = {
  breakfast: [8, 0],
  lunch: [12, 30],
  dinner: [18, 30],
  snack: [15, 30],
};

/** The instant a typed meal is filed at: now when the slot is the hour's own, else that slot's
 *  usual time on `base`'s day. */
export function slotTime(slot: MealLabel, guessed: MealLabel, base: Date): Date {
  if (slot === guessed) return base;
  const [h, m] = SLOT_TIME[slot];
  const at = new Date(base);
  at.setHours(h, m, 0, 0);
  return at;
}

/** Favourites whose name the words contain, or that contain the words: the owner typing
 *  "coffee" is offered "Morning coffee". */
export function matchFavourites(text: string, favourites: Favourite[]): Favourite[] {
  const words = text.trim().toLowerCase();
  if (words.length < 3) return [];
  return favourites.filter((f) => {
    const name = f.name.toLowerCase();
    return name.includes(words) || words.includes(name);
  });
}

export function TypeSheet({
  guessed,
  favourites,
  onClose,
  onCount,
  onFavourite,
}: {
  guessed: MealLabel;
  favourites: Favourite[];
  onClose: () => void;
  onCount: (text: string, slot: MealLabel) => Promise<void>;
  onFavourite: (favourite: Favourite) => Promise<void>;
}) {
  const [text, setText] = useState("");
  const [slot, setSlot] = useState<MealLabel>(guessed);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const matches = matchFavourites(text, favourites);

  async function run(act: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await act();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  return (
    <Sheet title="Type a meal" onClose={onClose}>
      <div className="food-type">
        <div className="food-type-head">
          <span className="food-lab">What did you eat?</span>
          <button
            type="button"
            className="food-chip"
            aria-label={`Meal: ${mealLabel(slot)}, tap to change`}
            onClick={() => setSlot((s) => SLOTS[(SLOTS.indexOf(s) + 1) % SLOTS.length] ?? s)}
          >
            {mealLabel(slot)}
            {slot === guessed ? " · now" : ""}
          </button>
        </div>
        <textarea
          className="food-type-box"
          aria-label="What you ate"
          placeholder="2 eggs, toast with butter, black coffee"
          rows={3}
          maxLength={500}
          // biome-ignore lint/a11y/noAutofocus: the owner opened this sheet to type.
          autoFocus
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        {matches.length > 0 && (
          <div className="food-type-matches" aria-label="Matching favourites">
            {matches.slice(0, 3).map((f) => (
              <button
                key={f.id}
                type="button"
                className="food-item"
                disabled={busy}
                onClick={() => void run(() => onFavourite(f))}
              >
                <span className="food-item-nm">
                  <StarIcon size={14} filled /> {f.name}
                  <span className="food-item-g">favourite · logs it now</span>
                </span>
                <span className="food-item-k">{kcalText(f.kcal)}</span>
              </button>
            ))}
          </div>
        )}
        {favourites.length > 0 && matches.length === 0 && (
          <div className="food-type-favs" aria-label="Favourites">
            {favourites.slice(0, 6).map((f) => (
              <button
                key={f.id}
                type="button"
                className="food-chip"
                disabled={busy}
                onClick={() => void run(() => onFavourite(f))}
              >
                {f.name}
              </button>
            ))}
          </div>
        )}
        <p className="food-hint">
          Amounts help the count most: "2 eggs" beats "eggs". You approve it before it is logged.
        </p>
        {error && (
          <p className="food-error-line" role="alert">
            {error}
          </p>
        )}
        <button
          type="button"
          className="food-btn food-btn-primary food-btn-block"
          disabled={busy || text.trim() === ""}
          onClick={() => void run(() => onCount(text.trim(), slot))}
        >
          Count calories
        </button>
      </div>
    </Sheet>
  );
}
