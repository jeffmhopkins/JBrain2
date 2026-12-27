// Fix a line (mock A frame 3): the grams on a stepper with the new calories shown as they
// change, a rename, Remove line, and Remember, which makes this the owner's usual so the next
// photo of the same food takes these numbers over the model's guess.

import { useState } from "react";
import { api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { MinusIcon, PlusIcon } from "../components/icons";
import { kcalText, mealKcalWith, previewKcal, stepGrams } from "./format";
import type { FoodItem, ItemPatch, Meal } from "./types";

interface FixLineSheetProps {
  meal: Meal;
  item: FoodItem;
  /** Back to the estimate sheet, unchanged. */
  onClose: () => void;
  /** The meal as the box has it after the fix or the removal. */
  onDone: (meal: Meal) => void;
}

// The tables a line's basis can name, as the Food references sheet titles them.
const REF_NAMES = { usda: "USDA", off: "Open Food Facts" } as const;

export function FixLineSheet({ meal, item, onClose, onDone }: FixLineSheetProps) {
  const [grams, setGrams] = useState(Math.round(item.grams ?? 0));
  const [name, setName] = useState("");
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const kcal = previewKcal(item, grams);
  const mealNow = mealKcalWith(meal, item, kcal);
  const shownName = name.trim() || item.name;
  const changed = grams !== Math.round(item.grams ?? 0) || name.trim() !== "" || remember;

  async function run(act: () => Promise<Meal>) {
    setBusy(true);
    setError(null);
    try {
      onDone(await act());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  function save() {
    if (!changed) return onClose();
    const patch: ItemPatch = {};
    if (grams !== Math.round(item.grams ?? 0)) patch.grams = grams;
    if (name.trim()) patch.name = name.trim();
    if (remember) patch.remember = true;
    void run(() => api.foodPatchItem(item.id, patch));
  }

  return (
    <Sheet title="Fix a line" onClose={onClose}>
      <div className="food-fix">
        <div className="food-fix-head">
          <span className="food-fix-name">{shownName}</span>
          <span className="food-mid" aria-live="polite" data-testid="fix-kcal">
            {kcalText(kcal)}
            <small>kcal</small>
          </span>
        </div>
        <div className="food-stepper">
          <button
            type="button"
            className="food-step-btn"
            aria-label="Less"
            disabled={grams <= 1}
            onClick={() => setGrams((g) => stepGrams(g, -1))}
          >
            <MinusIcon />
          </button>
          <output className="food-stepper-v" data-testid="fix-grams">
            {grams} g
          </output>
          <button
            type="button"
            className="food-step-btn"
            aria-label="More"
            onClick={() => setGrams((g) => stepGrams(g, 1))}
          >
            <PlusIcon />
          </button>
          {item.grams !== null && (
            <span className="food-was">
              was {item.source === "model" ? "~" : ""}
              {Math.round(item.grams)} g
            </span>
          )}
        </div>
        {item.ref_source && item.ref_name && (
          <p className="food-hint food-fix-basis">
            Based on {REF_NAMES[item.ref_source]}: {item.ref_name}
          </p>
        )}
        <input
          className="food-input"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder={`Not ${item.name.toLowerCase()}? Type what it is`}
          aria-label="What it is"
          autoComplete="off"
        />
        <label className="food-check">
          <input
            type="checkbox"
            checked={remember}
            onChange={(e) => setRemember(e.target.checked)}
          />
          <span>
            Remember "{shownName}, {grams} g" as my usual
          </span>
        </label>
        {error && (
          <p className="food-error-line" role="alert">
            {error}
          </p>
        )}
        <div className="food-fix-actions">
          <button
            type="button"
            className="food-btn"
            disabled={busy}
            onClick={() => void run(() => api.foodDeleteItem(item.id))}
          >
            Remove line
          </button>
          <button
            type="button"
            className="food-btn food-btn-primary food-fix-save"
            disabled={busy}
            onClick={save}
          >
            Save · meal now {kcalText(mealNow)} kcal
          </button>
        </div>
      </div>
    </Sheet>
  );
}
