// The Log tab (FOOD_TRACKER_PLAN.md F4; mock docs/mocks/food-tracker/health-tabs/dir-a-cards.html):
// every entry by day, newest first, under filter chips, 14 days at a time. A meal opens its
// review or fix sheet on its own day; a weigh-in opens the weight sheet to fix or delete it.
// Calories burned rides the day's header, read-only: the watch is where it is corrected.

import { useEffect, useState } from "react";
import { api, foodPhotoUrl } from "../api/client";
import { ImageIcon, ScaleIcon } from "../components/icons";
import { WeightSheet } from "./WeightSheet";
import {
  clockTime,
  dayTitle,
  kcalText,
  localDate,
  mealLabel,
  mealSub,
  mealTitle,
  tzOffsetMinutes,
  weightText,
} from "./format";
import type { FoodLog, LogDay, LogKind, Meal, WeightEntry, WeightUnit } from "./types";

type Filter = "all" | "meal" | "weight" | "review";

const FILTERS: Array<{ key: Filter; label: string; kinds: LogKind[] }> = [
  { key: "all", label: "All", kinds: ["meal", "weight", "review"] },
  { key: "meal", label: "Meals", kinds: ["meal"] },
  { key: "weight", label: "Weight", kinds: ["weight"] },
  { key: "review", label: "Needs review", kinds: ["review"] },
];

export function LogTab({
  onOpenMeal,
  refresh = 0,
}: {
  /** Open a meal's sheet on its own day. */
  onOpenMeal: (meal: Meal) => void;
  /** Bumped when something was logged elsewhere on the screen: the first page is read again. */
  refresh?: number;
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const [pages, setPages] = useState<FoodLog[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [reloads, setReloads] = useState(0);
  const [weight, setWeight] = useState<WeightEntry | null>(null);
  const kinds = FILTERS.find((f) => f.key === filter)?.kinds ?? [];
  const today = localDate();

  // biome-ignore lint/correctness/useExhaustiveDependencies: `reloads` and `refresh` read the first page again.
  useEffect(() => {
    let gone = false;
    setError(null);
    setLoading(true);
    api
      .foodLog(tzOffsetMinutes(), { kinds })
      .then((page) => {
        if (!gone) setPages([page]);
      })
      .catch((e: unknown) => {
        if (!gone) setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!gone) setLoading(false);
      });
    return () => {
      gone = true;
    };
  }, [filter, reloads, refresh]);

  async function more() {
    const before = pages.at(-1)?.next_before;
    if (!before) return;
    setLoading(true);
    try {
      const page = await api.foodLog(tzOffsetMinutes(), { before, kinds });
      setPages((p) => [...p, page]);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }

  const days: LogDay[] = pages.flatMap((p) => p.days);
  const next = pages.at(-1)?.next_before ?? null;

  async function saveWeight(entry: WeightEntry, value: number, unit: WeightUnit) {
    await api.foodPatchWeight(entry.id, { value, unit });
    setWeight(null);
    setReloads((n) => n + 1);
  }

  async function deleteWeight(entry: WeightEntry) {
    await api.foodDeleteWeight(entry.id);
    setWeight(null);
    setReloads((n) => n + 1);
  }

  return (
    <>
      <fieldset className="food-filters" aria-label="Show">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            aria-pressed={filter === f.key}
            className={`food-chip${filter === f.key ? " food-chip-on" : ""}`}
            onClick={() => setFilter(f.key)}
          >
            {f.label}
          </button>
        ))}
      </fieldset>
      {error ? (
        <div className="food-card food-pad food-error" role="alert">
          <p>Couldn't load the log — {error}</p>
          <button type="button" className="food-btn" onClick={() => setReloads((n) => n + 1)}>
            Try again
          </button>
        </div>
      ) : days.length === 0 && !loading ? (
        <p className="food-empty">
          {filter === "review" ? "Nothing is waiting for review." : "Nothing logged yet."}
        </p>
      ) : (
        days.map((d) => (
          <section key={d.date} className="food-log-day" aria-label={dayTitle(d.date, today)}>
            <header className="food-log-head">
              <span>{dayTitle(d.date, today)}</span>
              <span className="food-log-sum">
                {kcalText(dayEaten(d))} eaten
                {d.burned_kcal !== null ? ` · ${kcalText(d.burned_kcal)} burned` : ""}
              </span>
            </header>
            <div className="food-card food-log-list">
              {entries(d).map((e) =>
                e.kind === "meal" ? (
                  <button
                    key={e.meal.id}
                    type="button"
                    className="food-log-row"
                    onClick={() => onOpenMeal(e.meal)}
                  >
                    {e.meal.photo_attachment_id ? (
                      <img
                        className="food-log-ico"
                        src={foodPhotoUrl(e.meal.photo_attachment_id)}
                        alt=""
                      />
                    ) : (
                      <span className="food-log-ico food-thumb-none" aria-hidden="true">
                        <ImageIcon />
                      </span>
                    )}
                    <span className="food-meal-t">
                      <span className="food-ell">{mealTitle(e.meal)}</span>
                      <span className="food-meal-sub">
                        {mealLabel(e.meal.meal_label)} · {clockTime(e.meal.eaten_at)}
                        {e.meal.approved_at === null ? " · Needs review" : ` · ${mealSub(e.meal)}`}
                      </span>
                    </span>
                    <span className="food-meal-k">
                      {e.meal.status === "ready" ? kcalText(e.meal.kcal) : "–"}
                    </span>
                  </button>
                ) : (
                  <button
                    key={e.weight.id}
                    type="button"
                    className="food-log-row"
                    onClick={() => setWeight(e.weight)}
                  >
                    <span className="food-log-ico food-weight-ico" aria-hidden="true">
                      <ScaleIcon />
                    </span>
                    <span className="food-meal-t">
                      <span className="food-ell">Weigh-in</span>
                      <span className="food-meal-sub">{clockTime(e.weight.measured_at)}</span>
                    </span>
                    <span className="food-meal-k">
                      {weightText(e.weight.value)} {e.weight.unit}
                    </span>
                  </button>
                ),
              )}
            </div>
          </section>
        ))
      )}
      {next && !error && (
        <button type="button" className="food-btn" disabled={loading} onClick={() => void more()}>
          {loading ? "Loading…" : "Show older days"}
        </button>
      )}
      {weight && (
        <WeightSheet
          last={null}
          editing={weight}
          when={dayTitle(localDate(new Date(weight.measured_at)), today)}
          onClose={() => setWeight(null)}
          onSave={(value, unit) => saveWeight(weight, value, unit)}
          onDelete={() => deleteWeight(weight)}
        />
      )}
    </>
  );
}

type Entry =
  | { kind: "meal"; at: string; meal: Meal }
  | { kind: "weight"; at: string; weight: WeightEntry };

/** A day's entries newest first, meals and weigh-ins together. */
function entries(d: LogDay): Entry[] {
  return [
    ...d.meals.map((meal): Entry => ({ kind: "meal", at: meal.eaten_at, meal })),
    ...d.weights.map((weight): Entry => ({ kind: "weight", at: weight.measured_at, weight })),
  ].sort((a, b) => b.at.localeCompare(a.at));
}

/** What the day counts: logged meals only, as Today does. */
function dayEaten(d: LogDay): number {
  return d.meals.reduce(
    (t, m) => t + (m.approved_at !== null && m.status === "ready" ? (m.kcal ?? 0) : 0),
    0,
  );
}
