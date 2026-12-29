// The composer's pictures (FOOD_TRACKER_PLAN.md "One composer"): a shot or a picked picture waits
// here as a thumbnail, beside the words, until the owner sends the meal. Nothing is counted until
// then, so he can take the plate and the sauce's label and say which is which.

import { useCallback, useEffect, useRef, useState } from "react";
import type { Shot } from "../components/PhotoCamera";
import type { Taken } from "./MealSheet";
import { LOG_NOW_AFTER_MS, type TakenAt, photoTakenAt } from "./photoTime";
import type { MealLabel } from "./types";

/** The box's cap (`food/logic.py` MAX_MEAL_PHOTOS): every picture is read by the on-box vision
 *  model, whose time grows with each one, and the review waits on it. Four covers a plate, a
 *  label, a side and a drink. */
export const MAX_MEAL_PHOTOS = 4;

export interface DraftPhoto {
  id: string;
  /** Shrunk for the upload; null while it is still being made. */
  blob: Blob | null;
  /** The thumbnail: the picture as picked, or a shot's preview, until the upload's own is made.
   *  Empty while a shot has nothing to show yet. */
  url: string;
  /** Chosen from the phone rather than shot just now, and when it was taken, read before the
   *  shrink drops its EXIF. */
  chosen: boolean;
  taken: TakenAt | null;
}

/** Only object URLs are let go: a shot's preview is a data URL, which holds nothing. */
function drop(url: string): void {
  if (url.startsWith("blob:")) URL.revokeObjectURL(url);
}

/** When a meal of these pictures was eaten, by its first, as a single photo always was: a shot
 *  is now; a chosen one is its taken time, unless that is days old, when it is most likely what
 *  he's eating now and is logged now with its own time one tap away. `taken` says so for the
 *  review; undefined for a shot or no pictures. */
export function draftTime(
  photos: readonly DraftPhoto[],
  now: Date,
): { at: Date | null; taken: Taken | undefined } {
  const first = photos[0];
  if (!first?.chosen) return { at: first ? now : null, taken: undefined };
  const t = first.taken;
  const old = t !== null && now.getTime() - t.at.getTime() > LOG_NOW_AFTER_MS;
  const at = t && !old ? t.at : now;
  const taken: Taken =
    t && old ? { from: "old", at: t.at.toISOString() } : { from: t?.from ?? "now" };
  return { at, taken };
}

/** The composer's draft, kept by the Food screen so it outlives the sheet while the viewfinder
 *  is up: the words, the pictures, and the slot if the owner picked one. */
export function useDraft(shrink: (f: Blob) => Promise<Blob>) {
  const [photos, setPhotos] = useState<DraftPhoto[]>([]);
  const [text, setText] = useState("");
  const [slot, setSlot] = useState<MealLabel | null>(null);
  // The pictures as they are this moment: a shrink that finishes reads and writes them here, not
  // through a render's copy that may be older.
  const live = useRef<DraftPhoto[]>([]);
  const jobs = useRef(new Map<string, Promise<void>>());
  const mounted = useRef(true);
  // Counts clears, so a send waiting on its pictures can tell the draft went from under it.
  const generation = useRef(0);
  const commit = useCallback((next: DraftPhoto[]) => {
    live.current = next;
    setPhotos(next);
  }, []);

  /** Makes a picture's upload behind the composer, which is up already with its thumbnail. */
  const finish = useCallback(
    async (id: string, item: File | Shot, chosen: boolean): Promise<void> => {
      let blob: Blob | null = null;
      if (item instanceof Blob) {
        // Read before shrinking: a redrawn picture has lost its EXIF. Held at once, not after
        // the shrink, so the slot it guesses is right while the shrink runs.
        if (chosen) {
          const taken = await photoTakenAt(item);
          const cur = live.current.find((p) => p.id === id);
          if (!mounted.current || !cur) return;
          commit(live.current.map((p) => (p.id === id ? { ...cur, taken } : p)));
        }
        try {
          blob = await shrink(item);
        } catch {
          // a picture this browser can't redraw still goes up as taken
          blob = item;
        }
      } else {
        // A shot comes encoded at the size kept, so there's nothing to shrink.
        blob = await item.file.catch(() => null);
      }
      const cur = live.current.find((p) => p.id === id);
      // Removed, cleared or the screen gone while it was made: nothing is left to hold it.
      if (!mounted.current || !cur) return;
      if (!blob) {
        drop(cur.url);
        commit(live.current.filter((p) => p.id !== id));
        return;
      }
      // A picture that went up as picked keeps the thumbnail it has, which is already of it.
      const same = blob === item && cur.url !== "";
      if (!same) drop(cur.url);
      const done = { ...cur, blob, url: same ? cur.url : URL.createObjectURL(blob) };
      commit(live.current.map((p) => (p.id === id ? done : p)));
    },
    [shrink, commit],
  );

  /** Adds pictures at once, thumbnails first: each one's upload is made after (`ready`). */
  const add = useCallback(
    (items: readonly (File | Shot)[], chosen: boolean): void => {
      const room = MAX_MEAL_PHOTOS - live.current.length;
      const made = items.slice(0, Math.max(0, room)).map((item) => ({
        item,
        photo: {
          id: crypto.randomUUID(),
          blob: null,
          url: item instanceof Blob ? URL.createObjectURL(item) : item.preview,
          chosen,
          taken: null,
        } satisfies DraftPhoto,
      }));
      if (made.length === 0) return;
      commit([...live.current, ...made.map((m) => m.photo)]);
      for (const { item, photo } of made) {
        const job: Promise<void> = finish(photo.id, item, chosen).finally(() => {
          if (jobs.current.get(photo.id) === job) jobs.current.delete(photo.id);
        });
        jobs.current.set(photo.id, job);
      }
    },
    [commit, finish],
  );

  /** The pictures once every upload is made, any that couldn't be left out. */
  const ready = useCallback(async (): Promise<DraftPhoto[]> => {
    await Promise.all(live.current.map((p) => jobs.current.get(p.id)));
    return live.current.filter((p) => p.blob !== null);
  }, []);

  const remove = useCallback(
    (id: string) => {
      const gone = live.current.find((p) => p.id === id);
      if (gone) drop(gone.url);
      jobs.current.delete(id);
      commit(live.current.filter((p) => p.id !== id));
    },
    [commit],
  );

  /** Empties the draft. `keepUrls` when the pictures went into a meal, whose row shows them. */
  const clear = useCallback(
    (keepUrls = false) => {
      if (!keepUrls) for (const p of live.current) drop(p.url);
      generation.current += 1;
      jobs.current.clear();
      commit([]);
      setText("");
      setSlot(null);
    },
    [commit],
  );

  // Leaving the screen drops whatever was never sent.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      for (const p of live.current) drop(p.url);
    };
  }, []);

  return {
    photos,
    text,
    setText,
    slot,
    setSlot,
    add,
    ready,
    /** Which draft this is: it moves on with each clear. */
    generation: () => generation.current,
    remove,
    clear,
    full: photos.length >= MAX_MEAL_PHOTOS,
  };
}

export type Draft = ReturnType<typeof useDraft>;
