// Food & weight (docs/plans/FOOD_TRACKER_PLAN.md F1; binding mocks docs/mocks/food-tracker/,
// the owner's "B with A"): the Today page of mock B, with mock A's estimate and fix-a-line
// sheets. A photo is saved as a meal the moment it is taken and shows as "Estimating…" until
// the box's vision model answers; nothing waits on a confirm.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, foodPhotoUrl } from "../api/client";
import { PhotoCamera } from "../components/PhotoCamera";
import { TopBarVitals } from "../components/TopBarVitals";
import {
  BarChartIcon,
  CameraIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ImageIcon,
  ScaleIcon,
} from "../components/icons";
import { type StartCamera, cameraSupported, startCamera } from "../faceCam";
import { FixLineSheet } from "../food/FixLineSheet";
import { MealSheet } from "../food/MealSheet";
import { TrendsView } from "../food/TrendsView";
import { WeightSheet } from "../food/WeightSheet";
import { flushCancels, queueCancel } from "../food/cancelQueue";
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
  tzOffsetFor,
  tzOffsetMinutes,
  weightText,
} from "../food/format";
import { useBurnedSync } from "../food/healthConnect";
import type { FoodDay, Meal, WeightUnit } from "../food/types";
import type { SyncStatus } from "../notes/useNotes";
import { FOOD_PHOTO_MAX, shrinkPhoto } from "../voicePhoto";

/** The home-screen "Food" shortcut's address (vite.config.ts manifest `shortcuts`). */
export const FOOD_SHORTCUT_PATH = "/food/camera";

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
  /** Opened from the home-screen "Food" shortcut: go straight to the camera. */
  cameraCue?: boolean | undefined;
  /** The in-app viewfinder's camera; swapped in tests. */
  camera?: StartCamera | undefined;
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

/** The box's own rule (backend food/logic.py `meal_label`), so the optimistic row is labelled
 *  as the saved meal will be. */
export function guessLabel(at: Date): Meal["meal_label"] {
  const minute = at.getHours() * 60 + at.getMinutes();
  if (minute < 10 * 60 + 30) return "breakfast";
  if (minute < 15 * 60) return "lunch";
  if (minute >= 17 * 60 && minute < 21 * 60 + 30) return "dinner";
  return "snack";
}

export function FoodScreen({
  onClose,
  syncStatus,
  onOpenVitals,
  shrink = (f) => shrinkPhoto(f, FOOD_PHOTO_MAX),
  cameraCue = false,
  camera = startCamera,
}: FoodScreenProps) {
  const today = localDate();
  const [view, setView] = useState<"today" | "trends">("today");
  // A browser opens the file picker only inside a tap, and a shortcut launch is not one, so
  // the shortcut usually lands here with the camera button pulsing for the owner's one tap.
  const [cue, setCue] = useState(false);
  const [date, setDate] = useState(today);
  // Tagged with the date it was read for, so another day's meals never show under this one.
  const [day, setDay] = useState<FoodDay | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);
  // Meals made on this phone that no day read has carried yet: a photo still on its way
  // (`pending-…`), or one the box has saved. Kept until a read of their day includes them.
  const [local, setLocal] = useState<Meal[]>([]);
  const [unsaved, setUnsaved] = useState<ReadonlySet<string>>(new Set());
  const [stale, setStale] = useState<ReadonlySet<string>>(new Set());
  // Meals the box refused to estimate again (409), with its words: no more polls or retries.
  const [refused, setRefused] = useState<ReadonlyMap<string, string>>(new Map());
  // The picture just taken, so the row and sheet never wait on the box to show it back.
  const [photos, setPhotos] = useState<Record<string, string>>({});
  const [sheet, setSheet] = useState<SheetState>(null);
  const [tick, setTick] = useState(0);
  const fileRef = useRef<HTMLInputElement>(null);
  // Our own full-screen viewfinder where the page can open the camera, else the phone's app.
  const [shooting, setShooting] = useState(false);
  const pendingPhotos = useRef(new Map<string, PendingPhoto>());
  // Photos deleted while still uploading: their meal is deleted again once the box answers.
  const cancelled = useRef(new Set<string>());
  const pollStart = useRef(new Map<string, number>());
  const polling = useRef(false);
  const objectUrls = useRef(new Set<string>());
  // Calories burned from the phone's Health Connect: a sync that saved something reads the day again.
  // Trends reads again after each sync too, so a figure just sent is drawn.
  const [burnedSyncs, setBurnedSyncs] = useState(0);
  const health = useBurnedSync(() => {
    setReloads((r) => r + 1);
    setBurnedSyncs((n) => n + 1);
  });

  // biome-ignore lint/correctness/useExhaustiveDependencies: only the opening counts.
  useEffect(() => {
    if (!cameraCue) return;
    // A page needs no tap to open the camera itself, only to hand off to the phone's app.
    if (cameraSupported()) return setShooting(true);
    const nav = navigator as Navigator & { userActivation?: { isActive: boolean } };
    if (nav.userActivation?.isActive) fileRef.current?.click();
    else setCue(true);
  }, []);

  /** Send queued deletes; one that removed a meal may have removed a row on screen, so the
   *  day is read again (a by-client 204 doesn't say which meal it was). */
  function flush() {
    void flushCancels().then((deleted) => {
      if (deleted > 0) setReloads((r) => r + 1);
    });
  }

  // Deletes a past visit couldn't deliver go first, whether or not the day read answers.
  // biome-ignore lint/correctness/useExhaustiveDependencies: once, on opening.
  useEffect(() => {
    flush();
  }, []);

  useEffect(() => {
    const urls = objectUrls.current;
    return () => {
      for (const url of urls) URL.revokeObjectURL(url);
    };
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `reloads` asks for the same day again.
  useEffect(() => {
    let gone = false;
    setError(null);
    api
      .foodDay(date, tzOffsetFor(date))
      .then((d) => {
        if (gone) return;
        setDay({ ...d, date });
        // A fresh read is the box's current word, so an earlier refusal no longer stands.
        setRefused(new Map());
        flush();
        const seen = new Set(d.meals.map((m) => m.id));
        setLocal((list) => list.filter((m) => !seen.has(m.id)));
      })
      .catch((e: unknown) => {
        if (!gone) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      gone = true;
    };
  }, [date, reloads]);

  const putMeal = useCallback((meal: Meal) => {
    setDay((d) =>
      d?.meals.some((m) => m.id === meal.id)
        ? { ...d, meals: d.meals.map((m) => (m.id === meal.id ? meal : m)) }
        : d,
    );
    setLocal((list) => list.map((m) => (m.id === meal.id ? meal : m)));
  }, []);

  const shown = day?.date === date ? day : null;
  const inDay = new Set((shown?.meals ?? []).map((m) => m.id));
  const meals = [
    ...(shown?.meals ?? []),
    ...local.filter((m) => !inDay.has(m.id) && localDate(new Date(m.eaten_at)) === date),
  ].sort((a, b) => a.eaten_at.localeCompare(b.eaten_at));
  const waitingIds = meals
    .filter(
      (m) =>
        m.status === "estimating" &&
        !m.id.startsWith(PENDING) &&
        !stale.has(m.id) &&
        !refused.has(m.id),
    )
    .map((m) => m.id)
    .join(",");

  // Poll every meal the box is still estimating; one that runs past the cap is left for
  // Try again rather than polled forever. One round at a time: a slow box must not stack them.
  // biome-ignore lint/correctness/useExhaustiveDependencies: `tick` re-arms the poll after each round.
  useEffect(() => {
    if (!waitingIds) return;
    const timer = setTimeout(async () => {
      if (polling.current) return;
      polling.current = true;
      try {
        for (const id of waitingIds.split(",")) {
          const started = pollStart.current.get(id) ?? Date.now();
          pollStart.current.set(id, started);
          if (Date.now() - started > POLL_GIVE_UP_MS) {
            setStale((s) => new Set(s).add(id));
            continue;
          }
          try {
            putMeal(await api.foodMeal(id));
          } catch {
            // a missed poll is retried on the next round
          }
        }
      } finally {
        polling.current = false;
        setTick((t) => t + 1);
      }
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [waitingIds, tick, putMeal]);

  function forget(pid: string) {
    pendingPhotos.current.delete(pid);
    setLocal((list) => list.filter((m) => m.id !== pid));
    setSheet((s) => (s?.kind === "meal" && s.id === pid ? null : s));
  }

  async function save(pid: string) {
    const job = pendingPhotos.current.get(pid);
    if (!job) return;
    setUnsaved((s) => {
      const next = new Set(s);
      next.delete(pid);
      return next;
    });
    let meal: Meal;
    try {
      meal = await api.foodCreateMeal({
        clientId: job.clientId,
        photo: job.blob,
        eatenAt: job.eatenAt,
        tzOffsetMinutes: tzOffsetMinutes(new Date(job.eatenAt)),
      });
    } catch (e) {
      const gone = cancelled.current.delete(pid);
      // 409: that client_id's meal was deleted — nothing to keep.
      if (e instanceof ApiError && e.status === 409) {
        forget(pid);
        dropPhoto(pid);
      } else if (!gone) {
        setUnsaved((s) => new Set(s).add(pid));
      }
      return;
    }
    pendingPhotos.current.delete(pid);
    // Deleted while uploading: the by-client delete in the queue removes it on the box.
    if (cancelled.current.delete(pid)) {
      flush();
      return;
    }
    flush();
    pollStart.current.set(meal.id, Date.now());
    setPhotos((p) => {
      const { [pid]: url, ...rest } = p;
      return url ? { ...rest, [meal.id]: url } : p;
    });
    setLocal((list) => list.map((m) => (m.id === pid ? meal : m)));
    setSheet((s) => (s?.kind === "meal" && s.id === pid ? { kind: "meal", id: meal.id } : s));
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
    const url = URL.createObjectURL(blob);
    objectUrls.current.add(url);
    pendingPhotos.current.set(pid, { clientId, blob, eatenAt });
    setPhotos((p) => ({ ...p, [pid]: url }));
    setLocal((list) => [...list, { ...blankMeal(pid, eatenAt), meal_label: guessLabel(now) }]);
    setDate(localDate(now));
    setSheet({ kind: "meal", id: pid });
    await save(pid);
  }

  async function retryEstimate(id: string) {
    let meal: Meal;
    try {
      meal = await api.foodEstimate(id);
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 409)) throw e;
      // 409 is the box's last word on this meal: show it as the box has it, and stop asking.
      meal = await api.foodMeal(id);
      if (meal.status !== "ready") {
        setRefused((r) => new Map(r).set(id, e.message));
        putMeal(meal);
        return;
      }
    }
    pollStart.current.set(id, Date.now());
    setStale((s) => {
      const next = new Set(s);
      next.delete(id);
      return next;
    });
    putMeal(meal);
  }

  function dropPhoto(id: string) {
    setPhotos((p) => {
      const url = p[id];
      if (!url) return p;
      const { [id]: _, ...rest } = p;
      if (!Object.values(rest).includes(url)) {
        URL.revokeObjectURL(url);
        objectUrls.current.delete(url);
      }
      return rest;
    });
  }

  async function deleteMeal(id: string) {
    if (id.startsWith(PENDING)) {
      // No confirmed meal id yet (uploading, or never got through): delete by client_id, kept
      // on the phone until the box answers, and never show the upload's answer.
      const clientId = pendingPhotos.current.get(id)?.clientId ?? id.slice(PENDING.length);
      if (pendingPhotos.current.has(id) && !unsaved.has(id)) cancelled.current.add(id);
      queueCancel(clientId);
      flush();
      forget(id);
    } else {
      await api.foodDeleteMeal(id);
      setDay((d) => d && { ...d, meals: d.meals.filter((m) => m.id !== id) });
      setLocal((list) => list.filter((m) => m.id !== id));
    }
    dropPhoto(id);
    setSheet(null);
  }

  async function saveWeight(value: number, unit: WeightUnit, clientId: string) {
    await api.foodLogWeight({
      client_id: clientId,
      value,
      unit,
      ...(date === today ? {} : { measured_at: noonOf(date) }),
    });
    setSheet(null);
    setReloads((n) => n + 1);
    flush();
  }

  const photoOf = (m: Meal): string | null =>
    photos[m.id] ?? (m.photo_attachment_id ? foodPhotoUrl(m.photo_attachment_id) : null);
  const openMeal = sheet?.kind === "meal" ? meals.find((m) => m.id === sheet.id) : undefined;
  const fixMeal = sheet?.kind === "fix" ? meals.find((m) => m.id === sheet.mealId) : undefined;
  const fixItem =
    sheet?.kind === "fix" ? fixMeal?.items.find((i) => i.id === sheet.itemId) : undefined;
  const isToday = date === today;

  const vitals = syncStatus && <TopBarVitals syncStatus={syncStatus} onOpen={onOpenVitals} />;

  if (view === "trends") {
    return (
      <section className="subscreen food-screen">
        <header className="food-top">
          <button
            type="button"
            className="back-btn"
            onClick={() => setView("today")}
            aria-label="Back to Today"
          >
            <ChevronLeftIcon size={22} />
            <span className="screen-title">Trends</span>
          </button>
          <div className="food-top-right">{vitals}</div>
        </header>
        <main className="food-body ft-body">
          <TrendsView onBack={() => setView("today")} health={health} refresh={burnedSyncs} />
        </main>
      </section>
    );
  }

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
          <button
            type="button"
            className="food-day-btn"
            aria-label="Trends"
            onClick={() => setView("trends")}
          >
            <BarChartIcon />
          </button>
          {vitals}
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
        ) : shown ? (
          <>
            <EatenCard
              meals={meals}
              avg28={shown.kcal_avg28}
              burned={shown.burned_kcal ?? null}
              isToday={isToday}
            />
            {health.state === "ask" && (
              <section className="food-card food-pad food-hc" aria-label="Health Connect">
                <span className="food-lab">Calories burned</span>
                <p className="food-hc-text">
                  Show what your watch says you burned each day beside what you ate. Health Connect
                  asks about every type it holds; calories burned is all JBrain needs, and the only
                  one it sends to your box today.
                </p>
                <div className="food-hc-row">
                  <button
                    type="button"
                    className="food-btn food-btn-primary"
                    onClick={() => void health.connect()}
                  >
                    Connect Health Connect
                  </button>
                  <button type="button" className="food-btn" onClick={health.dismiss}>
                    Not now
                  </button>
                </div>
              </section>
            )}
            {health.state === "on" && health.more === "ask" && (
              <section className="food-card food-pad food-hc" aria-label="More health data">
                <span className="food-lab">More health data</span>
                <p className="food-hc-text">
                  Calories burned is connected. Allow the rest of what Health Connect holds (sleep,
                  steps, heart rate and more) so it can be used later; it stays on this phone until
                  a feature uses it.
                </p>
                <div className="food-hc-row">
                  <button
                    type="button"
                    className="food-btn food-btn-primary"
                    onClick={() => void health.allowMore()}
                  >
                    Allow more health data
                  </button>
                  <button type="button" className="food-btn" onClick={health.dismissMore}>
                    Not now
                  </button>
                </div>
              </section>
            )}
            <button
              type="button"
              className="food-card food-pad food-weight-card"
              onClick={() => setSheet({ kind: "weight" })}
            >
              <span className="food-weight-ico">
                <ScaleIcon />
              </span>
              <span className="food-grow">
                {shown.weight ? (
                  <>
                    <span className="food-lab">Weight · {clockTime(shown.weight.measured_at)}</span>
                    <span className="food-mid">
                      {weightText(shown.weight.value)}
                      <small>{shown.weight.unit}</small>
                    </span>
                  </>
                ) : (
                  <>
                    <span className="food-lab">Weight</span>
                    <span className="food-weight-none">No weigh-in yet</span>
                  </>
                )}
              </span>
              {shown.weight_avg7 !== null && (
                <span className="food-avg">
                  <span className="food-avg-lab">7-day avg</span>
                  <span className="food-avg-v">{weightText(shown.weight_avg7)}</span>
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
          className={`food-fab-cam${cue ? " food-fab-cue" : ""}`}
          aria-label="Photograph a meal"
          onClick={() => {
            setCue(false);
            if (cameraSupported()) setShooting(true);
            else fileRef.current?.click();
          }}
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

      {shooting && (
        <PhotoCamera
          camera={camera}
          onClose={() => setShooting(false)}
          onPhoto={(f) => {
            setShooting(false);
            void onPhoto(f);
          }}
          // The camera closes itself once the page is back from the phone's camera.
          onPhoneCamera={() => fileRef.current?.click()}
        />
      )}

      {openMeal && (
        <MealSheet
          meal={openMeal}
          photo={photoOf(openMeal)}
          saving={openMeal.id.startsWith(PENDING) && !unsaved.has(openMeal.id)}
          unsaved={unsaved.has(openMeal.id)}
          stale={stale.has(openMeal.id)}
          refusal={refused.get(openMeal.id) ?? null}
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
      {sheet?.kind === "weight" && shown && (
        <WeightSheet
          last={shown.last_weight}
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
  burned,
  isToday,
}: {
  meals: Meal[];
  avg28: number | null;
  burned: number | null;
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
      {burned !== null && (
        <span className="food-burned">
          Burned <b>{kcalText(burned)}</b>
          <small>{isToday ? "so far · " : ""}Health Connect, resting included</small>
        </span>
      )}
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
