// JHealth (docs/plans/FOOD_TRACKER_PLAN.md F1-F4; binding mocks docs/mocks/food-tracker/
// and its health-tabs/): three tabs, Today / Trends / Log, over the docked bar (Weight,
// Favorites, Type, Photo). Today is F1's page (mock B with A's sheets). A photo or a typed
// meal goes to the box at once and is counted there, but it is logged only when the owner
// approves the count; until then it waits on Today as Needs review, so leaving loses nothing.
// A logged meal can be starred (or held) to save it as a favorite, logged again in one tap.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, foodPhotoUrl } from "../api/client";
import { PhotoCamera, type Shot } from "../components/PhotoCamera";
import { TopBarVitals } from "../components/TopBarVitals";
import { ChevronLeftIcon, ChevronRightIcon, DatabaseIcon } from "../components/icons";
import { type StartCamera, cameraSupported, startCamera } from "../faceCam";
import { DockedBar } from "../food/DockedBar";
import { EnergyCard } from "../food/EnergyCard";
import { EnergyDay } from "../food/EnergyDay";
import { FavouritesSheet, MakeFavouriteSheet } from "../food/FavouriteSheets";
import { FixLineSheet } from "../food/FixLineSheet";
import { FoodRefsSheet } from "../food/FoodRefsSheet";
import { HeartCard } from "../food/HeartCard";
import { HeartDaySheet } from "../food/HeartDaySheet";
import { LogTab } from "../food/LogTab";
import { MealSheet, type Taken } from "../food/MealSheet";
import { type DoneNote, MealsCard } from "../food/MealsCard";
import { SleepCard } from "../food/SleepCard";
import { SleepNight } from "../food/SleepNight";
import { TrendsView } from "../food/TrendsView";
import { TypeSheet, slotTime } from "../food/TypeSheet";
import { WeightRow } from "../food/WeightRow";
import { WeightSheet } from "../food/WeightSheet";
import { flushCancels, queueCancel } from "../food/cancelQueue";
import { type DraftPhoto, draftTime, useDraft } from "../food/draftPhotos";
import {
  dayTitle,
  favouriteOf,
  localDate,
  noonOf,
  shiftDate,
  tzOffsetFor,
  tzOffsetMinutes,
} from "../food/format";
import { useBurnedSync } from "../food/healthConnect";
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
/** Sends of one meal turned away because an earlier send of it is still saving: past this it
 *  is left Not saved, to retry by hand. */
const BUSY_RETRIES = 5;
/** What the box refuses for what was sent rather than for being unreachable. */
const REFUSED_SEND = new Set([413, 415, 422]);
// A held press on a logged meal opens Make a favorite; MealsCard owns the timing.
export { LONG_PRESS_MS } from "../food/MealsCard";
/** How long a just-logged row keeps its highlight and its Logged · Undo chip. */
export const DONE_MS = 6000;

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
  /** `cued`: opened by Add while the shortcut's cue pulsed. */
  | { kind: "type"; cued?: true }
  | { kind: "favourites" }
  | { kind: "makeFav"; mealId: string }
  | { kind: "refs" }
  | { kind: "energy" }
  | null;

/** What just happened to a meal, said on its own row (MealsCard): nothing floats over the page,
 *  whose foot is the docked bar. */
type Done = DoneNote;

/** A capture on its way to the box: a photo, a typed sentence, or both. */
interface PendingPhoto {
  clientId: string;
  blobs?: Blob[];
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

/** The box's own rule (backend food/logic.py `meal_label`), so the optimistic row is labeled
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
  const [done, setDone] = useState<Done | null>(null);
  const [donePaused, setDonePaused] = useState(false);
  const doneLeft = useRef<{ of: Done | null; ms: number }>({ of: null, ms: DONE_MS });
  // Bumped when something was logged or fixed here, so the Log tab reads its first page again.
  const [logged, setLogged] = useState(0);
  // A browser opens the file picker only inside a tap, and a shortcut launch is not one, so
  // the shortcut usually lands here with Add pulsing for the owner's one tap.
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
  // The pictures just sent, so the row and sheet never wait on the box to show them back.
  const [photos, setPhotos] = useState<Record<string, string[]>>({});
  // The composer's words and pictures, kept here so they outlive the sheet while the
  // viewfinder is up.
  const draft = useDraft(shrink);
  const [sheet, setSheet] = useState<SheetState>(null);
  /** The night whose stage lanes are open, by the date it ended. */
  const [night, setNight] = useState<string | null>(null);
  const [heartDay, setHeartDay] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const fileRef = useRef<HTMLInputElement>(null);
  // The phone's photo picker, for a picture taken earlier: no `capture`, so it opens the gallery.
  const libraryRef = useRef<HTMLInputElement>(null);
  // Meals from a picture chosen from the phone, by meal id, and where their time came from:
  // the review says so beside the time, which the owner may need to change.
  const [picked, setPicked] = useState<ReadonlyMap<string, Taken>>(new Map());
  // Our own full-screen viewfinder where the page can open the camera, else the phone's app; and
  // whether the composer opened it, which backing out of it returns to.
  const [shooting, setShooting] = useState<null | "screen" | "composer">(null);
  const pendingPhotos = useRef(new Map<string, PendingPhoto>());
  // Photos deleted while still uploading: their meal is deleted again once the box answers.
  const cancelled = useRef(new Set<string>());
  const busyTries = useRef(new Map<string, number>());
  const busyTimers = useRef(new Set<number>());
  useEffect(
    () => () => {
      for (const timer of busyTimers.current) window.clearTimeout(timer);
    },
    [],
  );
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
    if (cameraSupported()) return setShooting("screen");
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
        // A fresh read is the box's current word, so an earlier refusal no longer stands; a
        // meal it refused to take is only here, and keeps its refusal.
        setRefused((r) => new Map([...r].filter(([id]) => id.startsWith(PENDING))));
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
  // Only what the owner approved and the box counted: the rest is waiting, not eaten yet.
  const counted = meals.filter((m) => m.approved_at !== null && m.status === "ready");
  const eatenKcal = counted.reduce((sum, m) => sum + (m.kcal ?? 0), 0);
  const eatenProtein = counted.reduce((sum, m) => sum + (m.protein_g ?? 0), 0);
  const waitingIds = meals
    .filter(
      (m) =>
        (m.status === "estimating" ||
          m.leftovers_status === "estimating" ||
          m.adjust_status === "estimating") &&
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
        ...(job.blobs?.length ? { photos: job.blobs } : {}),
        ...(job.note ? { note: job.note } : {}),
        eatenAt: job.eatenAt,
        tzOffsetMinutes: tzOffsetMinutes(new Date(job.eatenAt)),
      });
    } catch (e) {
      // A 409 with Retry-After: the box is still saving an earlier send of this same meal (a
      // retry that overlapped a slow upload). Sent again shortly, it finds that meal.
      const tries = busyTries.current.get(pid) ?? 0;
      if (
        e instanceof ApiError &&
        e.status === 409 &&
        e.retryAfterMs !== null &&
        tries < BUSY_RETRIES &&
        !cancelled.current.has(pid)
      ) {
        busyTries.current.set(pid, tries + 1);
        const timer = window.setTimeout(() => {
          busyTimers.current.delete(timer);
          void save(pid);
        }, e.retryAfterMs);
        busyTimers.current.add(timer);
        return;
      }
      busyTries.current.delete(pid);
      const gone = cancelled.current.delete(pid);
      if (e instanceof ApiError && e.status === 409 && e.retryAfterMs === null) {
        // That client_id's meal was deleted — nothing to keep.
        forget(pid);
        dropPhoto(pid);
      } else if (!gone) {
        setUnsaved((s) => new Set(s).add(pid));
        // Refused for what was sent (a photo the box can't read, too large): sending it
        // again won't help, so the sheet says why, in the box's words, and offers no retry.
        if (e instanceof ApiError && REFUSED_SEND.has(e.status)) {
          setRefused((r) => new Map(r).set(pid, e.message));
        }
      }
      return;
    }
    busyTries.current.delete(pid);
    pendingPhotos.current.delete(pid);
    // Deleted while uploading: the by-client delete in the queue removes it on the box.
    if (cancelled.current.delete(pid)) {
      flush();
      return;
    }
    flush();
    pollStart.current.set(meal.id, Date.now());
    setPhotos((p) => {
      const { [pid]: urls, ...rest } = p;
      return urls ? { ...rest, [meal.id]: urls } : p;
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

  /** A shot or picked pictures go to the composer, not to the box: nothing is counted until
   *  the owner sends them, with his words if he has any. */
  function addPhotos(files: (File | Shot)[], chosen: boolean) {
    if (files.length === 0) return;
    // Up at once with the thumbnails, each upload made behind it: awaiting the shrink first left
    // Today bare for 4 s after the check (owner, 2026-12-29).
    draft.add(files, chosen);
    loadFavourites();
    setSheet({ kind: "type" });
  }

  /** The time a composed meal starts from before its slot: its first picture's (a shot is now),
   *  else now on today or noon on the day shown. */
  function composeBase(
    now: Date,
    pics: readonly DraftPhoto[] = draft.photos,
  ): { base: Date; taken: Taken | undefined } {
    const { at, taken } = draftTime(pics, now);
    return { base: at ?? (logDate === today ? now : new Date(noonOf(logDate))), taken };
  }

  /** The composer's send: its pictures and words as one meal, counted on the box. */
  async function onCompose(text: string, slot: MealLabel) {
    // Long made by the time he's typed; a shot sent at once waits here for its JPEG.
    const had = draft.photos;
    const gen = draft.generation();
    const pics = had.every((p) => p.blob) ? had : await draft.ready();
    // Closed while its pictures were made: the owner backed out, so nothing is sent.
    if (draft.generation() !== gen) return;
    // A shot whose JPEG couldn't be made has left the draft: say so rather than log the meal
    // without it. The empty case is a guard: the sheet can't send nothing, but a meal with
    // neither words nor a picture must never be logged if it ever does.
    if (pics.length < had.length || (pics.length === 0 && !text)) {
      throw new Error("That photo couldn’t be saved; take it again.");
    }
    const clientId = crypto.randomUUID();
    const pid = `${PENDING}${clientId}`;
    const { base, taken } = composeBase(new Date(), pics);
    const when = slotTime(slot, guessLabel(base), base);
    const eatenAt = when.toISOString();
    pendingPhotos.current.set(pid, {
      clientId,
      ...(text ? { note: text } : {}),
      ...(pics.length ? { blobs: pics.flatMap((p) => (p.blob ? [p.blob] : [])) } : {}),
      eatenAt,
    });
    if (pics.length) {
      const urls = pics.map((p) => p.url);
      for (const url of urls) objectUrls.current.add(url);
      setPhotos((p) => ({ ...p, [pid]: urls }));
    }
    if (taken) setPicked((m) => new Map(m).set(pid, taken));
    draft.clear(true);
    setLocal((list) => [
      ...list,
      { ...blankMeal(pid, eatenAt), meal_label: slot, note_text: text || null },
    ]);
    setDate(localDate(when));
    setSheet({ kind: "meal", id: pid });
    await save(pid);
  }

  /** The composer's camera: our viewfinder, which comes back to the composer with the shot. */
  function composeCamera() {
    if (!cameraSupported()) return fileRef.current?.click();
    setSheet(null);
    setShooting("composer");
  }

  /** Confirm on the meal's own row, on Today, where it was logged. */
  function say(next: Done) {
    if (tab !== "today") {
      setDate(today);
      setTab("today");
    }
    doneLeft.current = { of: next, ms: DONE_MS };
    setDonePaused(false);
    setDone(next);
  }

  // Long enough to reach Undo, then the row settles; the time stops while the chip has his
  // pointer or focus, and runs on from where it stopped.
  useEffect(() => {
    if (!done || donePaused) return;
    const left = doneLeft.current.of === done ? doneLeft.current.ms : DONE_MS;
    const started = Date.now();
    const timer = setTimeout(() => setDone(null), left);
    return () => {
      clearTimeout(timer);
      if (doneLeft.current.of === done) {
        doneLeft.current = { of: done, ms: Math.max(0, left - (Date.now() - started)) };
      }
    };
  }, [done, donePaused]);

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
    // No route takes a log back, so the chip says it and the meal's sheet can delete it.
    say({ id: meal.id, kind: "log", text: "Logged" });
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
      id: meal.id,
      kind: "log",
      text: "Logged",
      undo: async () => {
        await api.foodDeleteMeal(meal.id);
        setReloads((n) => n + 1);
        setLogged((n) => n + 1);
      },
    });
  }

  async function makeFavourite(meal: Meal, name: string) {
    const fav = await api.foodCreateFavourite(meal.id, name);
    setSheet(null);
    // The box's own answer, so the row's star and its sheet's "Matches your favorite" show at
    // once; the meal itself is unchanged on the box, which matches it by its lines.
    setFavourites((list) => [...list.filter((f) => f.id !== fav.id), fav]);
    loadFavourites();
    say({
      id: meal.id,
      kind: "favorite",
      text: "Saved as a favorite",
      undo: async () => {
        // The usuals the favorite remembered for lines that had none stay: they are the
        // owner's counts for those foods, kept whether or not he wants the favorite.
        await api.foodDeleteFavourite(fav.id);
        loadFavourites();
        setReloads((n) => n + 1);
      },
    });
  }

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

  /** The owner retyped what he had: a meal still waiting is counted again, so it polls anew. */
  async function retext(id: string, text: string) {
    const meal = await api.foodRetextMeal(id, text);
    if (meal.status === "estimating") {
      pollStart.current.set(id, Date.now());
      // A new count: a give-up or refusal from the last one would keep it from being polled,
      // and the sheet would sit on Counting… with Approve off until a Try again.
      setStale((s) => {
        if (!s.has(id)) return s;
        const next = new Set(s);
        next.delete(id);
        return next;
      });
      setRefused((r) => {
        if (!r.has(id)) return r;
        const next = new Map(r);
        next.delete(id);
        return next;
      });
    }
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

  /** A pass over a counted meal started (its after photo, or a correction): poll it anew, past
   *  any earlier give-up. */
  function passStarted(meal: Meal) {
    pollStart.current.set(meal.id, Date.now());
    setStale((s) => {
      if (!s.has(meal.id)) return s;
      const next = new Set(s);
      next.delete(meal.id);
      return next;
    });
    putMeal(meal);
  }

  /** The plate after eating, and what the owner said of it: shrunk like any meal photo, then
   *  judged on the box. */
  async function addAfter(id: string, file: File, note?: string) {
    passStarted(await api.foodAddAfterPhoto(id, await shrink(file), note));
  }

  /** The owner's correction in words: the box recounts the meal from it. */
  async function adjust(id: string, text: string) {
    passStarted(await api.foodAdjustMeal(id, text));
  }

  /** The owner's yes to the correction: its lines replace the meal's; an after photo is judged
   *  against them again, so that pass is polled. */
  async function approveAdjust(id: string) {
    passStarted(await api.foodApproveAdjust(id));
  }

  async function scaleMeal(id: string, portion: number) {
    putMeal(await api.foodScaleMeal(id, portion));
  }

  async function dismissAdjust(id: string) {
    putMeal(await api.foodDismissAdjust(id));
  }

  async function removeAfter(id: string) {
    putMeal(await api.foodRemoveAfterPhoto(id));
  }

  async function retryLeftovers(id: string) {
    passStarted(await api.foodRetryLeftovers(id));
  }

  function dropPhoto(id: string) {
    setPhotos((p) => {
      const urls = p[id];
      if (!urls) return p;
      const { [id]: _, ...rest } = p;
      const kept = new Set(Object.values(rest).flat());
      for (const url of urls) {
        if (kept.has(url)) continue;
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

  /** Every picture of a meal: the ones just sent from here, else the box's, first first. */
  const photosOf = (m: Meal): string[] =>
    photos[m.id] ??
    (m.photo_attachment_ids?.length
      ? m.photo_attachment_ids
      : m.photo_attachment_id
        ? [m.photo_attachment_id]
        : []
    ).map(foodPhotoUrl);
  const photoOf = (m: Meal): string | null => photosOf(m)[0] ?? null;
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
              <EnergyCard
                eaten={eatenKcal}
                burned={shown.burned_kcal ?? null}
                meals={counted.map((m) => m.kcal ?? 0)}
                typicalEaten={shown.typical_eaten ?? null}
                typicalBurned={shown.typical_burned ?? null}
                typicalAt={isToday ? (shown.typical_at ?? null) : null}
                isToday={isToday}
                onOpen={() => setSheet({ kind: "energy" })}
              />
              <SleepCard
                sleep={shown.sleep ?? null}
                asleepAvg7={shown.asleep_avg7 ?? null}
                isToday={isToday}
                onCheckAgain={health.held.includes("sleep") ? health.checkAgain : undefined}
                onOpen={() => setNight(shown.date)}
              />
              <HeartCard
                date={shown.date}
                restingBpm={shown.resting_bpm ?? null}
                restingAvg7={shown.resting_avg7 ?? null}
                refresh={reloads + burnedSyncs}
                onOpen={() => setHeartDay(shown.date)}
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
              <WeightRow
                weight={shown.weight}
                latest={shown.weight_latest ?? null}
                day={logDate}
                today={today}
                avg7={shown.weight_avg7}
                onOpen={() => setSheet({ kind: "weight" })}
              />
              <MealsCard
                // A meal that matches a favorite is starred as its sheet names it.
                meals={meals.map((m) =>
                  !m.favourite && favouriteOf(m, favourites) ? { ...m, favourite: true } : m,
                )}
                isToday={isToday}
                photoOf={photoOf}
                unsaved={unsaved}
                stale={stale}
                done={done}
                onDonePause={setDonePaused}
                onUndo={(d) => {
                  setDone(null);
                  void d.undo?.().catch(() => undefined);
                }}
                onOpen={(m) => setSheet({ kind: "meal", id: m.id })}
                onHold={(m) =>
                  // A meal that already is a favorite has nothing to make: a held press does
                  // nothing more than a tap, which opens its sheet naming the favorite.
                  m.approved_at !== null &&
                  m.status === "ready" &&
                  m.items.length > 0 &&
                  !favouriteOf(m, favourites)
                    ? () => setSheet({ kind: "makeFav", mealId: m.id })
                    : undefined
                }
              />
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
            onAdd={() => {
              setCue(false);
              loadFavourites();
              // From the shortcut he came for the camera: no keyboard over Camera.
              setSheet(cue ? { kind: "type", cued: true } : { kind: "type" });
            }}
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
          if (f) addPhotos([f], false);
        }}
      />
      <input
        ref={libraryRef}
        className="food-file"
        type="file"
        accept="image/*"
        multiple
        data-testid="food-library"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          addPhotos(files, true);
        }}
      />

      {shooting && (
        <PhotoCamera
          camera={camera}
          // Each shot is shown as a still to accept or retake before it joins the meal.
          review
          onClose={() => {
            setShooting(null);
            // Backing out of the composer's camera goes back to it, draft and slot kept.
            if (shooting === "composer") setSheet({ kind: "type" });
          }}
          photoMax={FOOD_PHOTO_MAX}
          onPhoto={(f) => {
            setShooting(null);
            addPhotos([f], false);
          }}
          onShot={(shot) => {
            setShooting(null);
            addPhotos([shot], false);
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
          more={photosOf(openMeal).slice(1)}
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
          favourite={favouriteOf(openMeal, favourites)}
          onAddLine={() => addLine(openMeal)}
          onLogZero={() => logZero(openMeal)}
          onRetext={(text) => retext(openMeal.id, text)}
          onRetime={(at) => retime(openMeal.id, at)}
          taken={picked.get(openMeal.id)}
          after={
            openMeal.after_photo_attachment_id
              ? foodPhotoUrl(openMeal.after_photo_attachment_id)
              : null
          }
          onAfterPhoto={(file, note) => addAfter(openMeal.id, file, note)}
          onAdjust={(text) => adjust(openMeal.id, text)}
          onApproveAdjust={() => approveAdjust(openMeal.id)}
          onDismissAdjust={() => dismissAdjust(openMeal.id)}
          onPortion={(portion) => scaleMeal(openMeal.id, portion)}
          onRemoveAfter={() => removeAfter(openMeal.id)}
          onRetryLeftovers={() => retryLeftovers(openMeal.id)}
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
      {sheet?.kind === "energy" && shown && (
        <EnergyDay
          title={isToday ? "Energy today" : `Energy · ${dayTitle(date, today)}`}
          meals={counted.map((m) => {
            const at = new Date(m.eaten_at);
            return { id: m.id, minute: at.getHours() * 60 + at.getMinutes(), kcal: m.kcal ?? 0 };
          })}
          burned={shown.burned_kcal ?? null}
          protein={eatenProtein}
          typicalEaten={shown.typical_eaten ?? null}
          typicalBurned={shown.typical_burned ?? null}
          typicalAt={isToday ? (shown.typical_at ?? null) : null}
          nowMinute={isToday ? new Date().getHours() * 60 + new Date().getMinutes() : null}
          onClose={() => setSheet(null)}
        />
      )}
      {night && <SleepNight date={night} onClose={() => setNight(null)} />}
      {heartDay && <HeartDaySheet date={heartDay} onClose={() => setHeartDay(null)} />}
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
          focusText={!sheet.cued}
          guessed={guessLabel(composeBase(new Date()).base)}
          favourites={favourites}
          text={draft.text}
          onText={draft.setText}
          slot={draft.slot}
          onSlot={draft.setSlot}
          photos={draft.photos}
          onRemovePhoto={draft.remove}
          onCamera={composeCamera}
          onLibrary={() => libraryRef.current?.click()}
          onClose={() => {
            draft.clear();
            setSheet(null);
          }}
          onCount={onCompose}
          onFavourite={async (f) => {
            await logFavourite(f);
            draft.clear();
          }}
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
