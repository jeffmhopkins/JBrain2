// Jerv's `log_food` card (docs/plans/FOOD_TRACKER_PLAN.md F6): the meal he counted, with the
// owner's own Approve and log and Discard. The buttons call the same owner routes as the Food
// page's review sheet, so a tap here is the owner acting, never the model. The card re-reads
// the meal on mount, so a replayed chat shows what the meal is now (logged by a typed yes,
// discarded on Today), and polls while the count is still coming. Item names are a vision
// model's read of a photo: rendered as text, never markup (DESIGN.md "Agent tool views").

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import { localHHMM, mealLabel, shortClock } from "../food/format";
import type { Meal, MealLabel } from "../food/types";

const POLL_MS = 3000;
const MAX_POLLS = 60;

export interface MealCardData {
  id: string;
  status: string;
  approved: boolean;
  loggedNow: boolean;
  label: string;
  eatenAt: string;
  kcal: number;
  // Null when the payload has none (a card from before it carried protein).
  protein: number | null;
  items: { id: string; name: string; grams: number; kcal: number }[];
}

const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);

export function mealCard(data: Record<string, unknown>): MealCardData | null {
  const id = typeof data.meal_id === "string" ? data.meal_id : "";
  if (!id) return null;
  const items = Array.isArray(data.items) ? data.items : [];
  return {
    id,
    status: typeof data.status === "string" ? data.status : "estimating",
    approved: data.approved === true,
    loggedNow: data.logged_now === true,
    label: typeof data.meal_label === "string" ? data.meal_label : "Meal",
    eatenAt: typeof data.eaten_at === "string" ? data.eaten_at : "",
    kcal: num(data.kcal),
    protein:
      typeof data.protein_g === "number" && Number.isFinite(data.protein_g) ? data.protein_g : null,
    items: items.map((raw, i) => {
      const o = (raw ?? {}) as Record<string, unknown>;
      return {
        id: typeof o.id === "string" ? o.id : String(i),
        name: String(o.name ?? ""),
        grams: num(o.grams),
        kcal: num(o.kcal),
      };
    }),
  };
}

function fromMeal(meal: Meal, loggedNow: boolean): MealCardData {
  return {
    id: meal.id,
    status: meal.status,
    approved: meal.approved_at !== null,
    loggedNow,
    label: meal.meal_label,
    eatenAt: meal.eaten_at,
    kcal: meal.kcal ?? 0,
    protein: meal.protein_g,
    items: meal.items.map((i) => ({
      id: i.id,
      name: i.name,
      grams: i.grams ?? 0,
      kcal: i.kcal ?? 0,
    })),
  };
}

const kcal = (v: number) => `${Math.round(v).toLocaleString("en-US")} kcal`;
const LABELS = new Set<string>(["breakfast", "lunch", "dinner", "snack"]);

/** "Lunch · 12:00p": the meal's slot as Today names it, at its time in the app's clock. */
export function mealHeading(label: string, eatenAt: string): string {
  const key = label.toLowerCase();
  const name = LABELS.has(key)
    ? mealLabel(key as MealLabel)
    : label.charAt(0).toUpperCase() + label.slice(1);
  const at = new Date(eatenAt);
  return Number.isNaN(at.getTime()) ? name : `${name} · ${shortClock(localHHMM(eatenAt))}`;
}

/** Whether the meal was eaten today on this device's clock: Undo is for a log just made, and a
 *  replayed card from an older day would delete a past meal. */
function today(iso: string, now: Date = new Date()): boolean {
  const at = new Date(iso);
  return !Number.isNaN(at.getTime()) && at.toDateString() === now.toDateString();
}

function Fold({ children }: { children: ReactNode }): ReactNode {
  return (
    <div className="pc-receipt meal-receipt">
      <span className="pc-receipt-txt">{children}</span>
    </div>
  );
}

export function MealCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const first = mealCard(data);
  const [meal, setMeal] = useState<MealCardData | null>(first);
  const [gone, setGone] = useState<"discarded" | "undone" | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const id = first?.id;
  const loggedNow = first?.loggedNow ?? false;
  const counting = meal?.status === "estimating" && gone === null;

  const refresh = useCallback(async () => {
    if (!id) return;
    try {
      setMeal(fromMeal(await api.foodMeal(id), loggedNow));
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) setGone("discarded");
    }
  }, [id, loggedNow]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!counting) return;
    let polls = 0;
    const timer = setInterval(() => {
      polls += 1;
      if (polls > MAX_POLLS) clearInterval(timer);
      else void refresh();
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [counting, refresh]);

  const act = useCallback(
    async (what: "approve" | "discard" | "undo") => {
      if (!meal || busy) return;
      setBusy(true);
      setError("");
      try {
        if (what === "approve") {
          setMeal(fromMeal(await api.foodApproveMeal(meal.id), false));
        } else {
          await api.foodDeleteMeal(meal.id);
          setGone(what === "undo" ? "undone" : "discarded");
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.");
        await refresh();
      } finally {
        setBusy(false);
        setConfirm(false);
      }
    },
    [busy, meal, refresh],
  );

  if (!meal) return null;
  const heading = mealHeading(meal.label, meal.eatenAt);
  if (gone === "discarded")
    return (
      <Fold>
        <b>Discarded</b> · {heading}
      </Fold>
    );
  if (gone === "undone")
    return (
      <Fold>
        <b>Undone</b> · {heading} is off today’s log
      </Fold>
    );

  // As the approve route: a failed count the owner filled in by hand is his to log.
  const ready = meal.status !== "estimating" && meal.items.length > 0;
  const chip = meal.approved ? (
    <output className="ft-chip ok">Logged</output>
  ) : (
    <output className="ft-chip amb">Needs review</output>
  );
  return (
    <div className={`plan-card meal-card${meal.approved ? "" : " meal-ask"}`}>
      <div className="plan-head meal-head">
        <span className="meal-hm">
          <span className="plan-title meal-title">{heading}</span>
          {ready && meal.protein !== null && (
            <span className="meal-sub">{Math.round(meal.protein)} g protein</span>
          )}
        </span>
        {chip}
      </div>
      {meal.status === "estimating" ? (
        <p className="meal-words">Counting calories…</p>
      ) : meal.status === "failed" && meal.items.length === 0 ? (
        <p className="meal-words">
          Couldn’t count this one. Fix it on the Food page or discard it.
        </p>
      ) : (
        <ul className="meal-lines">
          {meal.items.map((i) => (
            <li key={i.id} className="meal-line">
              <span className="meal-name">{i.name}</span>
              <span className="meal-g">{Math.round(i.grams)} g</span>
              <span className="meal-k">{kcal(i.kcal)}</span>
            </li>
          ))}
          <li className="meal-line meal-total">
            <span className="meal-name">Total</span>
            <span className="meal-k">{kcal(meal.kcal)}</span>
          </li>
        </ul>
      )}
      {error && (
        <p className="meal-error" role="alert">
          {error}
        </p>
      )}
      {meal.approved ? (
        meal.loggedNow &&
        today(meal.eatenAt) && (
          <div className="meal-acts">
            <button
              type="button"
              className="meal-act meal-quiet"
              disabled={busy}
              onClick={() => void act("undo")}
            >
              Undo
            </button>
          </div>
        )
      ) : (
        <div className="meal-acts">
          <button
            type="button"
            className="meal-act meal-quiet"
            disabled={busy}
            onClick={() => (confirm ? void act("discard") : setConfirm(true))}
          >
            {confirm ? "Tap again to discard" : "Discard"}
          </button>
          <button
            type="button"
            className="meal-act meal-yes"
            disabled={busy || !ready}
            onClick={() => void act("approve")}
          >
            Approve and log
          </button>
        </div>
      )}
    </div>
  );
}
