// The composer (logging-flow.html "Type a meal", and FOOD_TRACKER_PLAN.md "One composer"): the
// words, the meal slot, up to MAX_MEAL_PHOTOS pictures as removable thumbnails, and the
// favorites as chips. Photo and Type both land here; nothing is counted until Count calories,
// which sends the pictures and the words together, so "the left one is oat milk" helps the
// count. The review that follows is where it is approved. Typing a favorite's name offers that
// favorite instead, since its count was approved already.

import { useState } from "react";
import { Sheet } from "../components/Sheet";
import { CameraIcon, ImageIcon, StarIcon, XIcon } from "../components/icons";
import { type DraftPhoto, MAX_MEAL_PHOTOS } from "./draftPhotos";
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

/** Favorites whose name the words contain, or that contain the words: the owner typing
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
  focusText = true,
  favourites,
  text,
  onText,
  slot: chosenSlot,
  onSlot,
  photos,
  onRemovePhoto,
  onCamera,
  onLibrary,
  onClose,
  onCount,
  onFavourite,
}: {
  guessed: MealLabel;
  /** Put the keyboard up on the words, as a typed meal wants; not where he came for a photo. */
  focusText?: boolean;
  favourites: Favourite[];
  /** Kept by the screen, with the pictures, so the draft outlives the viewfinder. */
  text: string;
  onText: (text: string) => void;
  /** The owner's own pick of slot, null until he makes one: until then the slot follows the
   *  pictures' time, which a photo chosen after the sheet opened can change. */
  slot: MealLabel | null;
  onSlot: (slot: MealLabel) => void;
  photos: readonly DraftPhoto[];
  onRemovePhoto: (id: string) => void;
  /** The in-app viewfinder, which comes back with the shot. */
  onCamera: () => void;
  /** The phone's picker, several at once. */
  onLibrary: () => void;
  onClose: () => void;
  onCount: (text: string, slot: MealLabel) => Promise<void>;
  onFavourite: (favourite: Favourite) => Promise<void>;
}) {
  const slot = chosenSlot ?? guessed;
  const full = photos.length >= MAX_MEAL_PHOTOS;
  const pictured = photos.length > 0;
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
    <Sheet title="Log a meal" onClose={onClose}>
      <div className="food-type">
        <div className="food-type-head">
          <span className="food-lab">What did you eat?</span>
          <button
            type="button"
            className="food-chip"
            aria-label={`Meal: ${mealLabel(slot)}, tap to change`}
            onClick={() => onSlot(SLOTS[(SLOTS.indexOf(slot) + 1) % SLOTS.length] ?? slot)}
          >
            {mealLabel(slot)}
            {slot === guessed ? " · now" : ""}
          </button>
        </div>
        {pictured && (
          <ul className="food-cmp-shots" aria-label="Photos">
            {photos.map((p, i) => (
              <li key={p.id} className="food-cmp-shot">
                {p.url ? (
                  <img src={p.url} alt={`Shot ${i + 1}`} />
                ) : (
                  // A shot whose picture is still being made holds its place.
                  <span role="img" aria-label={`Shot ${i + 1}`} />
                )}
                <button
                  type="button"
                  className="food-cmp-x"
                  aria-label={`Remove photo ${i + 1}`}
                  disabled={busy}
                  onClick={() => onRemovePhoto(p.id)}
                >
                  <XIcon size={14} />
                </button>
              </li>
            ))}
          </ul>
        )}
        <textarea
          className="food-type-box"
          aria-label="What you ate"
          placeholder={
            pictured
              ? 'Say what it is, if it helps: "oat milk latte, large"'
              : "2 eggs, toast with butter, black coffee"
          }
          rows={3}
          maxLength={500}
          // biome-ignore lint/a11y/noAutofocus: the owner opened this sheet to type.
          autoFocus={focusText && !pictured}
          value={text}
          onChange={(e) => onText(e.target.value)}
        />
        <div className="food-cmp-tools">
          <button
            type="button"
            className="food-cmp-tool"
            disabled={busy || full}
            onClick={onCamera}
          >
            <CameraIcon size={18} /> Camera
          </button>
          <button
            type="button"
            className="food-cmp-tool"
            disabled={busy || full}
            onClick={onLibrary}
          >
            <ImageIcon size={18} /> Choose from phone
          </button>
          <span className="food-cmp-count" aria-live="polite">
            {full
              ? `${MAX_MEAL_PHOTOS} photos is the most`
              : pictured
                ? `${photos.length} of ${MAX_MEAL_PHOTOS}`
                : ""}
          </span>
        </div>
        {!pictured && matches.length > 0 && (
          <div className="food-type-matches" aria-label="Matching favorites">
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
                  <span className="food-item-g">favorite · logs it now</span>
                </span>
                <span className="food-item-k">{kcalText(f.kcal)}</span>
              </button>
            ))}
          </div>
        )}
        {!pictured && favourites.length > 0 && matches.length === 0 && (
          <div className="food-type-favs" aria-label="Favorites">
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
          {pictured
            ? "Nothing is counted until you send it. You approve it before it is logged."
            : 'Amounts help the count most: "2 eggs" beats "eggs". You approve it before it is logged.'}
        </p>
        {error && (
          <p className="food-error-line" role="alert">
            {error}
          </p>
        )}
        <button
          type="button"
          className="food-btn food-btn-primary food-btn-block"
          disabled={busy || (text.trim() === "" && !pictured)}
          onClick={() => void run(() => onCount(text.trim(), slot))}
        >
          Count calories
        </button>
      </div>
    </Sheet>
  );
}
