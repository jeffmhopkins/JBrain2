// JHealth (docs/plans/FOOD_TRACKER_PLAN.md F1-F4; binding mocks docs/mocks/food-tracker/
// and its health-tabs/): three tabs, Today / Trends / Log, over the docked bar (Weight,
// Favourites, Type, Photo). Today is F1's page (mock B with A's sheets). A photo or a typed
// meal goes to the box at once and is counted there, but it is logged only when the owner
// approves the count; until then it waits on Today as Needs review, so leaving loses nothing.
// A logged meal can be starred (or held) to save it as a favourite, logged again in one tap.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, foodPhotoUrl } from "../api/client";
import { PhotoCamera } from "../components/PhotoCamera";
import { TopBarVitals } from "../components/TopBarVitals";
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  DatabaseIcon,
  ImageIcon,
  ScaleIcon,
  StarIcon,
} from "../components/icons";
import { type StartCamera, cameraSupported, startCamera } from "../faceCam";
import { DockedBar } from "../food/DockedBar";
import { FavouritesSheet, MakeFavouriteSheet } from "../food/FavouriteSheets";
import { FixLineSheet } from "../food/FixLineSheet";
import { FoodRefsSheet } from "../food/FoodRefsSheet";
import { LogTab } from "../food/LogTab";
import { MealSheet } from "../food/MealSheet";
import { SleepCard } from "../food/SleepCard";
import { SleepNight } from "../food/SleepNight";
import { TrendsView } from "../food/TrendsView";
import { TypeSheet, slotTime } from "../food/TypeSheet";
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
import { type TakenAt, photoTakenAt } from "../food/photoTime";
import type { Favourite, FoodDay, Meal, MealLabel, WeightUnit } from "../food/types";
import type { SyncStatus } from "../notes/useNotes";
import { FOOD_PHOTO_MAX, shrinkPhoto } from "../voicePhoto";

/** The home-screen "JHealth" shortcut's address (vite.config.ts manifest `shortcuts`). */
export const FOOD_SHORTCUT_PATH = "/food/camera";

export const POLL_MS = 2000;
// The box's vision model answers in seconds; past this the sheet offers Try again instead of
// polling a job that is not coming back.
export const POLL_GIVE_UP_MS = 120_000;
const PENDING = "pending-";
// A held press on a logged meal opens Make a favourite, as its star does.
export const LONG_PRESS_MS = 550;
export const TOAST_MS = 6000;

export type FoodTab = "today" | "trends" | "log";
const TABS: Array<{ key: FoodTab; label: string }> = [
  { key: "today", label: "Today" },
  { key: "trends", label: "Trends" },
  { key: "log", label: "Log" },
];

/** The tab kept in the address (`?tab=`), so Back and a reload land where the owner was. */
function readTab(): FoodTab {
  const t = new URLSearchParams(globalThis.location?.search ?? "").get("tab");
  return t === "trends" || t === "log" ? t : "today";
}

function writeTab(tab: FoodTab): void {
  const url = new URL(window.location.href);
  if (tab === "today") url.searchParams.delete("tab");
  else url.searchParams.set("tab", tab);
  window.history.replaceState(window.history.state, "", url);
}

type SheetState =
  | { kind: "meal"; id: string }
  | { kind: "fix"; mealId: string; itemId: string }
  | { kind: "weight" }
  | { kind: "type" }
  | { kind: "favourites" }
  | { kind: "makeFav"; mealId: string }
  | { kind: "refs" }
  | null;

interface Toast {
  text: string;
  undo?: () => Promise<void>;
}

/** A capture on its way to the box: a photo, a typed sentence, or both. */
interface PendingPhoto {
  clientId: string;
  blob?: Blob;
  note?: string;
  eatenAt: string;
}

interface FoodScreenProps {
  onClose: () => void;
  syncStatus?: SyncStatus | undefined;
  onOpenVitals?: (() => void) | undefined;
  /** Shrinks the photo before upload; swapped in tests, where jsdom has no canvas. */
  shrink?: ((f: Blob) => Promise<Blob>) | undefined;
  /** Opened from the home-screen "JHealth" shortcut: go straight to the camera. */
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
    approved_at: null,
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
  const [tab, setTabState] = useState<FoodTab>(readTab);
  const setTab = useCallback((next: FoodTab) => {
    setTabState(next);
    writeTab(next);
  }, []);
  const [favourites, setFavourites] = useState<Favourite[]>([]);
  const [toast, setToast] = useState<Toast | null>(null);
  // Bumped when something was logged or fixed here, so the Log tab reads its first page again.
  const [logged, setLogged] = useState(0);
  // A browser opens the file picker only inside a tap, and a shortcut launch is not one, so
  // the shortcut usually lands here with the camera button pulsing for the owner's one tap.
  const [cue, setCue] = useState(false);
  const [date, setDate] = useState(today);
  // The dock logs onto the day Today shows; on the Log tab, whose day picker is hidden,
  // it logs onto today, never onto a past day left open on the Today tab.
  const logDate = tab === "today" ? date : today;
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
  /** The night whose stage lanes are open, by the date it ended. */
  const [night, setNight] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const fileRef = useRef<HTMLInputElement>(null);
  // The phone's photo picker, for a picture taken earlier: no `capture`, so it opens the gallery.
  const libraryRef = useRef<HTMLInputElement>(null);
  // Meals from a picture chosen from the phone, by meal id, and where their time came from:
  // the review says so beside the time, which the owner may need to change.
  const [picked, setPicked] = useState<ReadonlyMap<string, TakenAt["from"] | "now">>(new Map());
  // Our own full-screen viewfinder where the page can open the camera, else the phone's app.
  const [shooting, setShooting] = useState(false);
  const pendingPhotos = useRef(new Map<string, PendingPhoto>());
  // Photos deleted while still uploading: their meal is deleted again once the box answers.
  const cancelled = useRef(new Set<string>());
  const pollStart = useRef(new Map<string, number>());
  // The last account seen per meal: while it keeps growing the box is still working the
  // meal out, so the give-up clock starts over rather than calling a busy estimate stale.
  const lastAnalysis = useRef(new Map<string, string>());
  const [accounts, setAccounts] = useState(() => new Map<string, string>());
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
        // A meal waiting for approval sits on the day's list too, marked Needs review.
        setDay({ ...d, date, meals: [...d.meals, ...(d.needs_review ?? [])] });
        // A fresh read is the box's current word, so an earlier refusal no longer stands.
        setRefused(new Map());
        flush();
        const seen = new Set([...d.meals, ...(d.needs_review ?? [])].map((m) => m.id));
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
    // Lists leave a meal's account out (it can run to 40,000 characters); keep the last one
    // a meal's own GET brought, so a day refresh doesn't blank an open sheet's.
    const said = meal.analysis;
    if (typeof said === "string") setAccounts((a) => new Map(a).set(meal.id, said));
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
            const next = await api.foodMeal(id);
            const said = next.analysis ?? "";
            if (said !== (lastAnalysis.current.get(id) ?? "")) {
              lastAnalysis.current.set(id, said);
              pollStart.current.set(id, Date.now());
            }
            putMeal(next);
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
        ...(job.blob ? { photo: job.blob } : {}),
        ...(job.note ? { note: job.note } : {}),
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
    setPicked((m) => {
      const from = m.get(pid);
      if (from === undefined) return m;
      const next = new Map(m);
      next.delete(pid);
      return next.set(meal.id, from);
    });
    setSheet((s) => (s?.kind === "meal" && s.id === pid ? { kind: "meal", id: meal.id } : s));
  }

  async function onPhoto(file: File, chosen = false) {
    // Read before shrinking: a redrawn picture has lost its EXIF.
    const taken = chosen ? await photoTakenAt(file) : null;
    let blob: Blob = file;
    try {
      blob = await shrink(file);
    } catch {
      // a picture this browser can't redraw still goes up as taken
    }
    const clientId = crypto.randomUUID();
    const pid = `${PENDING}${clientId}`;
    const at = taken?.at ?? new Date();
    const eatenAt = at.toISOString();
    const url = URL.createObjectURL(blob);
    objectUrls.current.add(url);
    pendingPhotos.current.set(pid, { clientId, blob, eatenAt });
    setPhotos((p) => ({ ...p, [pid]: url }));
    if (chosen) setPicked((m) => new Map(m).set(pid, taken?.from ?? "now"));
    setLocal((list) => [...list, { ...blankMeal(pid, eatenAt), meal_label: guessLabel(at) }]);
    setDate(localDate(at));
    setSheet({ kind: "meal", id: pid });
    await save(pid);
  }

  /** A typed meal: sent like a photo with no picture, counted from the words on the box. */
  async function onTyped(text: string, slot: MealLabel) {
    const clientId = crypto.randomUUID();
    const pid = `${PENDING}${clientId}`;
    const base = logDate === today ? new Date() : new Date(noonOf(logDate));
    const when = slotTime(slot, guessLabel(base), base);
    const eatenAt = when.toISOString();
    pendingPhotos.current.set(pid, { clientId, note: text, eatenAt });
    setLocal((list) => [
      ...list,
      { ...blankMeal(pid, eatenAt), meal_label: slot, note_text: text },
    ]);
    setDate(logDate);
    setSheet({ kind: "meal", id: pid });
    await save(pid);
  }

  function say(next: Toast) {
    setToast(next);
  }

  // A toast stays long enough to reach Undo, then goes.
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), TOAST_MS);
    return () => clearTimeout(timer);
  }, [toast]);

  const loadFavourites = useCallback(() => {
    api
      .foodFavourites()
      .then(setFavourites)
      .catch(() => undefined);
  }, []);

  useEffect(loadFavourites, []);

  async function approve(id: string) {
    const meal = await api.foodApproveMeal(id);
    putMeal(meal);
    setSheet(null);
    setLogged((n) => n + 1);
    say({ text: `Logged · ${kcalText(meal.kcal)} kcal` });
  }

  async function addLine(meal: Meal) {
    const next = await api.foodAddItem(meal.id, { name: "Something else", kcal: 0, plain: true });
    putMeal(next);
    const added = next.items.find((i) => !meal.items.some((o) => o.id === i.id));
    if (added) setSheet({ kind: "fix", mealId: next.id, itemId: added.id });
  }

  /** Approve can't log a meal that counts nothing, so "nothing" is said as one 0 kcal line. */
  async function logZero(meal: Meal) {
    const name = meal.note_text?.trim().slice(0, 200) || "Nothing counted";
    putMeal(await api.foodAddItem(meal.id, { name, kcal: 0, plain: true }));
    await approve(meal.id);
  }

  async function logFavourite(f: Favourite) {
    const meal = await api.foodLogFavourite(f.id, {
      client_id: crypto.randomUUID(),
      ...(logDate === today ? {} : { eaten_at: noonOf(logDate) }),
      tz_offset_minutes: logDate === today ? tzOffsetMinutes() : tzOffsetFor(logDate),
    });
    setSheet(null);
    setReloads((n) => n + 1);
    setLogged((n) => n + 1);
    loadFavourites();
    say({
      text: `Logged ${f.name} · ${kcalText(meal.kcal)} kcal`,
      undo: async () => {
        await api.foodDeleteMeal(meal.id);
        setReloads((n) => n + 1);
        setLogged((n) => n + 1);
      },
    });
  }

  async function makeFavourite(meal: Meal, name: string) {
    await api.foodCreateFavourite(meal.id, name);
    setSheet(null);
    loadFavourites();
    say({ text: `Saved "${name}" as a favourite` });
  }

  /** The owner retyped what he had: a meal still waiting is counted again, so it polls anew. */
  /** Move a meal to when it was eaten; Today follows it to that day. */
  async function retime(id: string, eatenAt: string) {
    const meal = await api.foodRetimeMeal(id, eatenAt, tzOffsetMinutes(new Date(eatenAt)));
    putMeal(meal);
    setPicked((m) => {
      if (!m.has(id)) return m;
      const next = new Map(m);
      next.delete(id);
      return next;
    });
    setDate(localDate(new Date(meal.eaten_at)));
    setReloads((n) => n + 1);
    setLogged((n) => n + 1);
  }

  async function retext(id: string, text: string) {
    const meal = await api.foodRetextMeal(id, text);
    if (meal.status === "estimating") pollStart.current.set(id, Date.now());
    putMeal(meal);
    setLogged((n) => n + 1);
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
      setLogged((n) => n + 1);
    }
    dropPhoto(id);
    setSheet(null);
  }

  async function saveWeight(value: number, unit: WeightUnit, clientId: string) {
    await api.foodLogWeight({
      client_id: clientId,
      value,
      unit,
      ...(logDate === today ? {} : { measured_at: noonOf(logDate) }),
    });
    setSheet(null);
    setReloads((n) => n + 1);
    setLogged((n) => n + 1);
    flush();
  }

  function takePhoto() {
    setCue(false);
    if (cameraSupported()) setShooting(true);
    else fileRef.current?.click();
  }

  const photoOf = (m: Meal): string | null =>
    photos[m.id] ?? (m.photo_attachment_id ? foodPhotoUrl(m.photo_attachment_id) : null);
  const openMeal = sheet?.kind === "meal" ? meals.find((m) => m.id === sheet.id) : undefined;
  const openId = openMeal?.id ?? null;
  const openAccount = openId === null ? undefined : accounts.get(openId);
  const openCounted = openMeal !== undefined && openMeal.status !== "estimating";
  // A counted meal opened from a list has no account yet: its own GET carries it, once. One
  // still estimating gets it from the poll.
  useEffect(() => {
    if (openId === null || openId.startsWith(PENDING) || !openCounted) return;
    if (openAccount !== undefined) return;
    let gone = false;
    api
      .foodMeal(openId)
      .then((m) => {
        if (!gone) putMeal(m);
      })
      .catch(() => {
        // the sheet still shows its lines; the account is only extra
      });
    return () => {
      gone = true;
    };
  }, [openId, openCounted, openAccount, putMeal]);
  const fixMeal = sheet?.kind === "fix" ? meals.find((m) => m.id === sheet.mealId) : undefined;
  const fixItem =
    sheet?.kind === "fix" ? fixMeal?.items.find((i) => i.id === sheet.itemId) : undefined;
  const favMeal = sheet?.kind === "makeFav" ? meals.find((m) => m.id === sheet.mealId) : undefined;
  const isToday = date === today;

  const vitals = syncStatus && <TopBarVitals syncStatus={syncStatus} onOpen={onOpenVitals} />;

  return (
    <section className="subscreen food-screen">
      <header className="food-top">
        <button type="button" className="back-btn" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={22} />
          <span className="screen-title">
            {tab === "today" ? dayTitle(date, today) : tab === "trends" ? "Trends" : "Log"}
          </span>
        </button>
        <div className="food-top-right">
          {tab === "today" && (
            <>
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
            </>
          )}
          <button
            type="button"
            className="food-day-btn"
            aria-label="Food references"
            onClick={() => setSheet({ kind: "refs" })}
          >
            <DatabaseIcon />
          </button>
          {vitals}
        </div>
      </header>
      <fieldset className="seg-row food-tabs" aria-label="JHealth">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            aria-pressed={tab === t.key}
            className={`seg${tab === t.key ? " seg-on" : ""}`}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </fieldset>

      {tab === "trends" ? (
        <main className="food-body ft-body">
          <TrendsView onBack={() => setTab("today")} health={health} refresh={burnedSyncs} />
        </main>
      ) : tab === "log" ? (
        <main className="food-body">
          <LogTab
            refresh={logged}
            onOpenMeal={(m) => {
              // A meal opens on its own day, where its sheet's fixes and approval land.
              setDate(localDate(new Date(m.eaten_at)));
              // Read fresh: the Log may hold a newer copy than the day last read here.
              setReloads((n) => n + 1);
              setTab("today");
              setSheet({ kind: "meal", id: m.id });
            }}
          />
        </main>
      ) : (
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
              <SleepCard
                sleep={shown.sleep ?? null}
                restingBpm={shown.resting_bpm ?? null}
                isToday={isToday}
                onCheckAgain={health.held.includes("sleep") ? health.checkAgain : undefined}
                onOpen={() => setNight(shown.date)}
              />
              {health.state === "ask" && (
                <section className="food-card food-pad food-hc" aria-label="Health Connect">
                  <span className="food-lab">Calories burned</span>
                  <p className="food-hc-text">
                    Show what your watch says you burned each day beside what you ate, with your
                    sleep and resting heart rate. Health Connect asks about every type it holds;
                    JBrain sends your box calories burned, sleep and heart rate, and nothing else.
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
                    Calories burned is connected. Allow the rest of what Health Connect holds: sleep
                    and heart rate show here, and the others (steps and more) stay on this phone
                    until a feature uses them.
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
                      <span className="food-lab">
                        Weight · {clockTime(shown.weight.measured_at)}
                      </span>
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
                    ? "Nothing logged yet — take a photo or type what you ate."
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
                      onHold={
                        m.approved_at !== null && m.status === "ready" && m.items.length > 0
                          ? () => setSheet({ kind: "makeFav", mealId: m.id })
                          : undefined
                      }
                    />
                  ))}
                </div>
              )}
            </>
          ) : null}
        </main>
      )}

      {tab !== "trends" && (
        <>
          <div className="food-dock-fade" aria-hidden="true" />
          <DockedBar
            cue={cue}
            onWeight={() => setSheet({ kind: "weight" })}
            onFavourites={() => {
              loadFavourites();
              setSheet({ kind: "favourites" });
            }}
            onType={() => {
              loadFavourites();
              setSheet({ kind: "type" });
            }}
            onPhoto={takePhoto}
          />
        </>
      )}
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
      <input
        ref={libraryRef}
        className="food-file"
        type="file"
        accept="image/*"
        data-testid="food-library"
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) void onPhoto(f, true);
        }}
      />
      {toast && (
        <output className="food-toast">
          <span className="food-grow">{toast.text}</span>
          {toast.undo && (
            <button
              type="button"
              className="food-toast-undo"
              onClick={() => {
                const undo = toast.undo;
                setToast(null);
                void undo?.().catch(() => undefined);
              }}
            >
              Undo
            </button>
          )}
        </output>
      )}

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
          onLibrary={() => libraryRef.current?.click()}
        />
      )}

      {openMeal && (
        <MealSheet
          meal={{ ...openMeal, analysis: openMeal.analysis ?? openAccount ?? null }}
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
          onApprove={() => approve(openMeal.id)}
          onFavourite={() => setSheet({ kind: "makeFav", mealId: openMeal.id })}
          onAddLine={() => addLine(openMeal)}
          onLogZero={() => logZero(openMeal)}
          onRetext={(text) => retext(openMeal.id, text)}
          onRetime={(at) => retime(openMeal.id, at)}
          takenFrom={picked.get(openMeal.id)}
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
      {night && <SleepNight date={night} onClose={() => setNight(null)} />}
      {sheet?.kind === "weight" && shown && (
        <WeightSheet
          last={shown.last_weight}
          when={logDate === today ? "now" : dayTitle(logDate, today)}
          onClose={() => setSheet(null)}
          onSave={saveWeight}
        />
      )}
      {sheet?.kind === "type" && (
        <TypeSheet
          guessed={guessLabel(new Date())}
          favourites={favourites}
          onClose={() => setSheet(null)}
          onCount={onTyped}
          onFavourite={logFavourite}
        />
      )}
      {sheet?.kind === "refs" && <FoodRefsSheet onClose={() => setSheet(null)} />}
      {sheet?.kind === "favourites" && (
        <FavouritesSheet
          favourites={favourites}
          onClose={() => setSheet(null)}
          onLog={logFavourite}
          onRename={async (f, name) => {
            await api.foodRenameFavourite(f.id, name);
            loadFavourites();
          }}
          onDelete={async (f) => {
            await api.foodDeleteFavourite(f.id);
            setFavourites((list) => list.filter((x) => x.id !== f.id));
          }}
        />
      )}
      {favMeal && (
        <MakeFavouriteSheet
          meal={favMeal}
          onClose={() => setSheet({ kind: "meal", id: favMeal.id })}
          onSave={(name) => makeFavourite(favMeal, name)}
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
  // Only what the owner approved counts; the rest is waiting for him, not eaten yet.
  const logged = meals.filter((m) => m.approved_at !== null);
  const waiting = meals.length - logged.length;
  const total = logged.reduce((s, m) => s + (m.status === "ready" ? (m.kcal ?? 0) : 0), 0);
  const entries = logged.filter((m) => m.status === "ready").length;
  const estimating = logged.filter((m) => m.status === "estimating").length;
  const failed = logged.filter((m) => m.status === "failed").length;
  const parts = [`${entries} ${entries === 1 ? "entry" : "entries"}`];
  if (estimating > 0) parts.push(`${estimating} estimating`);
  if (failed > 0) parts.push(`${failed} not estimated`);
  if (waiting > 0) parts.push(`${waiting} to review`);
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
  onHold,
}: {
  meal: Meal;
  photo: string | null;
  unsaved: boolean;
  stale: boolean;
  onOpen: () => void;
  /** A held press: Make a favourite, offered on a logged meal only. */
  onHold?: (() => void) | undefined;
}) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const held = useRef(false);
  const release = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };
  const press = onHold
    ? {
        onPointerDown: () => {
          held.current = false;
          release();
          timer.current = setTimeout(() => {
            held.current = true;
            onHold();
          }, LONG_PRESS_MS);
        },
        onPointerUp: release,
        onPointerLeave: release,
        onPointerCancel: release,
        // Android's own long press and a desktop right-click arrive as this.
        onContextMenu: (e: { preventDefault: () => void }) => {
          e.preventDefault();
          release();
          held.current = true;
          onHold();
        },
      }
    : {};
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
    const waiting = meal.approved_at === null;
    body = (
      <>
        <span className="food-meal-t">
          <span className="food-ell">{mealTitle(meal)}</span>
          <span className={`food-meal-sub${waiting ? " food-review" : ""}`}>
            {waiting ? "Needs review · tap to approve" : mealSub(meal)}
          </span>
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
      <div className="food-meal-wrap">
        <button
          type="button"
          className={`food-card food-meal${meal.approved_at === null ? " food-meal-waiting" : ""}`}
          onClick={() => {
            // The click that ends a held press is not a tap on the row.
            if (held.current) {
              held.current = false;
              return;
            }
            onOpen();
          }}
          data-meal={meal.id}
          {...press}
        >
          {photo ? (
            <img className="food-thumb" src={photo} alt="" />
          ) : (
            <span className="food-thumb food-thumb-none" aria-hidden="true">
              <ImageIcon />
            </span>
          )}
          {body}
        </button>
        {onHold && (
          <button
            type="button"
            className="food-meal-star"
            aria-label={`Make ${mealTitle(meal)} a favourite`}
            onClick={onHold}
          >
            <StarIcon size={16} />
          </button>
        )}
      </div>
    </>
  );
}
