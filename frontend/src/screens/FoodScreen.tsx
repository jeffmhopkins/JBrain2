// Food & weight (docs/plans/FOOD_TRACKER_PLAN.md F1; binding mocks docs/mocks/food-tracker/,
// the owner's "B with A"): the Today page of mock B, with mock A's estimate and fix-a-line
// sheets. A photo is saved as a meal the moment it is taken and shows as "Estimating…" until
// the box's vision model answers; nothing waits on a confirm.

import { useCallback, useEffect, useRef, useState } from "react";
import { api, foodPhotoUrl } from "../api/client";
import { TopBarVitals } from "../components/TopBarVitals";
import {
  CameraIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ImageIcon,
  ScaleIcon,
} from "../components/icons";
import { FixLineSheet } from "../food/FixLineSheet";
import { MealSheet } from "../food/MealSheet";
import { WeightSheet } from "../food/WeightSheet";
import {
  clockTime,
  dayTitle,
  kcalText,
  localDate,
  mealLabel,
  mealSub,
  mealTitle,
  noonOf,
  shiftDate,
  tzOffsetMinutes,
  weightText,
} from "../food/format";
import type { FoodDay, Meal, WeightUnit } from "../food/types";
import type { SyncStatus } from "../notes/useNotes";
import { FOOD_PHOTO_MAX, shrinkPhoto } from "../voicePhoto";

export const POLL_MS = 2000;
// The box's vision model answers in seconds; past this the sheet offers Try again instead of
// polling a job that is not coming back.
export const POLL_GIVE_UP_MS = 120_000;
const PENDING = "pending-";

type SheetState =
  | { kind: "meal"; id: string }
  | { kind: "fix"; mealId: string; itemId: string }
  | { kind: "weight" }
  | null;

interface PendingPhoto {
  clientId: string;
  blob: Blob;
  eatenAt: string;
}

interface FoodScreenProps {
  onClose: () => void;
  syncStatus?: SyncStatus | undefined;
  onOpenVitals?: (() => void) | undefined;
  /** Shrinks the photo before upload; swapped in tests, where jsdom has no canvas. */
  shrink?: ((f: Blob) => Promise<Blob>) | undefined;
}

function blankMeal(id: string, eatenAt: string): Meal {
  return {
    id,
    note_id: "",
    eaten_at: eatenAt,
    meal_label: "snack",
    note_text: null,
    status: "estimating",
    photo_attachment_id: null,
    kcal: null,
    protein_g: null,
    carbs_g: null,
    fat_g: null,
    items: [],
  };
}

function guessLabel(at: Date): Meal["meal_label"] {
  const h = at.getHours();
  if (h >= 5 && h < 11) return "breakfast";
  if (h >= 11 && h < 15) return "lunch";
  if (h >= 17 && h < 22) return "dinner";
  return "snack";
}

export function FoodScreen({
  onClose,
  syncStatus,
  onOpenVitals,
  shrink = (f) => shrinkPhoto(f, FOOD_PHOTO_MAX),
}: FoodScreenProps) {
  const today = localDate();
  const [date, setDate] = useState(today);
  const [day, setDay] = useState<FoodDay | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);
  // Photos taken here but not yet acknowledged by the box: shown on Today at once.
  const [pending, setPending] = useState<Meal[]>([]);
  const [unsaved, setUnsaved] = useState<ReadonlySet<string>>(new Set());
  const [stale, setStale] = useState<ReadonlySet<string>>(new Set());
  // The picture just taken, so the row and sheet never wait on the box to show it back.
  const [photos, setPhotos] = useState<Record<string, string>>({});
  const [sheet, setSheet] = useState<SheetState>(null);
  const [tick, setTick] = useState(0);
  const fileRef = useRef<HTMLInputElement>(null);
  const pendingPhotos = useRef(new Map<string, PendingPhoto>());
  const pollStart = useRef(new Map<string, number>());

  // biome-ignore lint/correctness/useExhaustiveDependencies: `reloads` asks for the same day again.
  useEffect(() => {
    let gone = false;
    setError(null);
    api
      .foodDay(date, tzOffsetMinutes())
      .then((d) => {
        if (!gone) setDay(d);
      })
      .catch((e: unknown) => {
        if (!gone) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      gone = true;
    };
  }, [date, reloads]);

  const putMeal = useCallback((meal: Meal) => {
    setDay((d) => {
      if (!d) return d;
      const has = d.meals.some((m) => m.id === meal.id);
      if (has) return { ...d, meals: d.meals.map((m) => (m.id === meal.id ? meal : m)) };
      if (localDate(new Date(meal.eaten_at)) !== d.date) return d;
      return { ...d, meals: [...d.meals, meal] };
    });
  }, []);

  // Poll every meal the box is still estimating; one that runs past the cap is left for
  // Try again rather than polled forever.
  // biome-ignore lint/correctness/useExhaustiveDependencies: `tick` re-arms the poll after a round whose reads all failed.
  useEffect(() => {
    const waiting = (day?.meals ?? []).filter((m) => m.status === "estimating" && !stale.has(m.id));
    if (waiting.length === 0) return;
    const timer = setTimeout(async () => {
      for (const meal of waiting) {
        const started = pollStart.current.get(meal.id) ?? Date.now();
        pollStart.current.set(meal.id, started);
        if (Date.now() - started > POLL_GIVE_UP_MS) {
          setStale((s) => new Set(s).add(meal.id));
          continue;
        }
        try {
          putMeal(await api.foodMeal(meal.id));
        } catch {
          // a missed poll is retried on the next round
        }
      }
      setTick((t) => t + 1);
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [day, stale, tick, putMeal]);

  async function save(pid: string) {
    const job = pendingPhotos.current.get(pid);
    if (!job) return;
    setUnsaved((s) => {
      const next = new Set(s);
      next.delete(pid);
      return next;
    });
    try {
      const meal = await api.foodCreateMeal({
        clientId: job.clientId,
        photo: job.blob,
        eatenAt: job.eatenAt,
        tzOffsetMinutes: tzOffsetMinutes(),
      });
      pendingPhotos.current.delete(pid);
      pollStart.current.set(meal.id, Date.now());
      setPhotos((p) => {
        const url = p[pid];
        return url ? { ...p, [meal.id]: url } : p;
      });
      setPending((list) => list.filter((m) => m.id !== pid));
      putMeal(meal);
      setSheet((s) => (s?.kind === "meal" && s.id === pid ? { kind: "meal", id: meal.id } : s));
    } catch {
      setUnsaved((s) => new Set(s).add(pid));
    }
  }

  async function onPhoto(file: File) {
    let blob: Blob = file;
    try {
      blob = await shrink(file);
    } catch {
      // a picture this browser can't redraw still goes up as taken
    }
    const clientId = crypto.randomUUID();
    const pid = `${PENDING}${clientId}`;
    const now = new Date();
    const eatenAt = now.toISOString();
    pendingPhotos.current.set(pid, { clientId, blob, eatenAt });
    setPhotos((p) => ({ ...p, [pid]: URL.createObjectURL(blob) }));
    setPending((list) => [...list, { ...blankMeal(pid, eatenAt), meal_label: guessLabel(now) }]);
    setDate(localDate(now));
    setSheet({ kind: "meal", id: pid });
    await save(pid);
  }

  async function retryEstimate(id: string) {
    const meal = await api.foodEstimate(id);
    pollStart.current.set(id, Date.now());
    setStale((s) => {
      const next = new Set(s);
      next.delete(id);
      return next;
    });
    putMeal(meal);
  }

  async function deleteMeal(id: string) {
    if (id.startsWith(PENDING)) {
      pendingPhotos.current.delete(id);
      setPending((list) => list.filter((m) => m.id !== id));
    } else {
      await api.foodDeleteMeal(id);
      setDay((d) => d && { ...d, meals: d.meals.filter((m) => m.id !== id) });
    }
    setSheet(null);
  }

  async function saveWeight(value: number, unit: WeightUnit) {
    await api.foodLogWeight({
      client_id: crypto.randomUUID(),
      value,
      unit,
      ...(date === today ? {} : { measured_at: noonOf(date) }),
    });
    setSheet(null);
    setReloads((n) => n + 1);
  }

  const meals = [...(day?.meals ?? []), ...(date === today ? pending : [])].sort((a, b) =>
    a.eaten_at.localeCompare(b.eaten_at),
  );
  const photoOf = (m: Meal): string | null =>
    photos[m.id] ?? (m.photo_attachment_id ? foodPhotoUrl(m.photo_attachment_id) : null);
  const openMeal = sheet?.kind === "meal" ? meals.find((m) => m.id === sheet.id) : undefined;
  const fixMeal = sheet?.kind === "fix" ? meals.find((m) => m.id === sheet.mealId) : undefined;
  const fixItem =
    sheet?.kind === "fix" ? fixMeal?.items.find((i) => i.id === sheet.itemId) : undefined;
  const isToday = date === today;

  return (
    <section className="subscreen food-screen">
      <header className="food-top">
        <button type="button" className="back-btn" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={22} />
          <span className="screen-title">{dayTitle(date, today)}</span>
        </button>
        <div className="food-top-right">
          <button
            type="button"
            className="food-day-btn"
            aria-label="Previous day"
            onClick={() => setDate((d) => shiftDate(d, -1))}
          >
            <ChevronLeftIcon />
          </button>
          <button
            type="button"
            className="food-day-btn"
            aria-label="Next day"
            disabled={isToday}
            onClick={() => setDate((d) => (d < today ? shiftDate(d, 1) : d))}
          >
            <ChevronRightIcon />
          </button>
          {syncStatus && <TopBarVitals syncStatus={syncStatus} onOpen={onOpenVitals} />}
        </div>
      </header>

      <main className="food-body">
        {error ? (
          <div className="food-card food-pad food-error" role="alert">
            <p>Couldn't load this day — {error}</p>
            <button type="button" className="food-btn" onClick={() => setReloads((n) => n + 1)}>
              Try again
            </button>
          </div>
        ) : day ? (
          <>
            <EatenCard meals={meals} avg28={day.kcal_avg28} isToday={isToday} />
            <button
              type="button"
              className="food-card food-pad food-weight-card"
              onClick={() => setSheet({ kind: "weight" })}
            >
              <span className="food-weight-ico">
                <ScaleIcon />
              </span>
              <span className="food-grow">
                {day.weight ? (
                  <>
                    <span className="food-lab">Weight · {clockTime(day.weight.measured_at)}</span>
                    <span className="food-mid">
                      {weightText(day.weight.value)}
                      <small>{day.weight.unit}</small>
                    </span>
                  </>
                ) : (
                  <>
                    <span className="food-lab">Weight</span>
                    <span className="food-weight-none">No weigh-in yet</span>
                  </>
                )}
              </span>
              {day.weight_avg7 !== null && (
                <span className="food-avg">
                  <span className="food-avg-lab">7-day avg</span>
                  <span className="food-avg-v">{weightText(day.weight_avg7)}</span>
                </span>
              )}
            </button>
            {meals.length === 0 ? (
              <p className="food-empty">
                {isToday
                  ? "Nothing logged yet — tap the camera to add a meal."
                  : "Nothing was logged this day."}
              </p>
            ) : (
              <div className="food-tl">
                {meals.map((m) => (
                  <MealRow
                    key={m.id}
                    meal={m}
                    photo={photoOf(m)}
                    unsaved={unsaved.has(m.id)}
                    stale={stale.has(m.id)}
                    onOpen={() => setSheet({ kind: "meal", id: m.id })}
                  />
                ))}
              </div>
            )}
          </>
        ) : null}
      </main>

      <div className="food-fabs">
        <button
          type="button"
          className="food-fab-weight"
          onClick={() => setSheet({ kind: "weight" })}
        >
          <ScaleIcon />
          Weight
        </button>
        <button
          type="button"
          className="food-fab-cam"
          aria-label="Photograph a meal"
          onClick={() => fileRef.current?.click()}
        >
          <CameraIcon size={28} />
        </button>
        <input
          ref={fileRef}
          className="food-file"
          type="file"
          accept="image/*"
          capture="environment"
          data-testid="food-camera"
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (f) void onPhoto(f);
          }}
        />
      </div>

      {openMeal && (
        <MealSheet
          meal={openMeal}
          photo={photoOf(openMeal)}
          saving={openMeal.id.startsWith(PENDING) && !unsaved.has(openMeal.id)}
          unsaved={unsaved.has(openMeal.id)}
          stale={stale.has(openMeal.id)}
          onClose={() => setSheet(null)}
          onFix={(item) => setSheet({ kind: "fix", mealId: openMeal.id, itemId: item.id })}
          onRetry={() =>
            openMeal.id.startsWith(PENDING) ? save(openMeal.id) : retryEstimate(openMeal.id)
          }
          onDelete={() => deleteMeal(openMeal.id)}
        />
      )}
      {fixMeal && fixItem && (
        <FixLineSheet
          meal={fixMeal}
          item={fixItem}
          onClose={() => setSheet({ kind: "meal", id: fixMeal.id })}
          onDone={(meal) => {
            putMeal(meal);
            setSheet({ kind: "meal", id: meal.id });
          }}
        />
      )}
      {sheet?.kind === "weight" && day && (
        <WeightSheet
          last={day.last_weight}
          when={isToday ? "now" : dayTitle(date, today)}
          onClose={() => setSheet(null)}
          onSave={saveWeight}
        />
      )}
    </section>
  );
}

function EatenCard({
  meals,
  avg28,
  isToday,
}: {
  meals: Meal[];
  avg28: number | null;
  isToday: boolean;
}) {
  const total = meals.reduce((s, m) => s + (m.status === "ready" ? (m.kcal ?? 0) : 0), 0);
  const entries = meals.filter((m) => m.status === "ready").length;
  const estimating = meals.filter((m) => m.status === "estimating").length;
  const failed = meals.filter((m) => m.status === "failed").length;
  const parts = [`${entries} ${entries === 1 ? "entry" : "entries"}`];
  if (estimating > 0) parts.push(`${estimating} estimating`);
  if (failed > 0) parts.push(`${failed} not estimated`);
  if (avg28 !== null) parts.push(`4-week average ${kcalText(avg28)}`);
  return (
    <div className="food-card food-pad food-eaten">
      <span className="food-lab">{isToday ? "Eaten today" : "Eaten"}</span>
      <span className="food-big">
        {kcalText(total)}
        <small>kcal</small>
      </span>
      <span className="food-eaten-sub">{parts.join(" · ")}</span>
    </div>
  );
}

function MealRow({
  meal,
  photo,
  unsaved,
  stale,
  onOpen,
}: {
  meal: Meal;
  photo: string | null;
  unsaved: boolean;
  stale: boolean;
  onOpen: () => void;
}) {
  let body: JSX.Element;
  if (unsaved) {
    body = (
      <span className="food-meal-t">
        <span className="food-ell">Not saved yet</span>
        <span className="food-meal-sub">Couldn't reach the box — tap to try again</span>
      </span>
    );
  } else if (meal.status === "estimating") {
    body = (
      <span className="food-meal-t">
        <span className="food-pending" aria-hidden="true" />
        <span className="food-meal-sub">
          {stale ? "Taking longer than usual — tap to try again" : "Estimating…"}
        </span>
      </span>
    );
  } else if (meal.status === "failed") {
    body = (
      <span className="food-meal-t">
        <span className="food-ell">{meal.note_text?.trim() || "Couldn't estimate"}</span>
        <span className="food-meal-sub">Tap to try again</span>
      </span>
    );
  } else {
    body = (
      <>
        <span className="food-meal-t">
          <span className="food-ell">{mealTitle(meal)}</span>
          <span className="food-meal-sub">{mealSub(meal)}</span>
        </span>
        <span className="food-meal-k">{kcalText(meal.kcal)}</span>
      </>
    );
  }
  return (
    <>
      <div className="food-when">
        {mealLabel(meal.meal_label)} · {clockTime(meal.eaten_at)}
      </div>
      <button type="button" className="food-card food-meal" onClick={onOpen} data-meal={meal.id}>
        {photo ? (
          <img className="food-thumb" src={photo} alt="" />
        ) : (
          <span className="food-thumb food-thumb-none" aria-hidden="true">
            <ImageIcon />
          </span>
        )}
        {body}
      </button>
    </>
  );
}
