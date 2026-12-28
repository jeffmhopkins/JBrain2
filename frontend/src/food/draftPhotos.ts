// The composer's pictures (FOOD_TRACKER_PLAN.md "One composer"): a shot or a picked picture waits
// here as a thumbnail, beside the words, until the owner sends the meal. Nothing is counted until
// then, so he can take the plate and the sauce's label and say which is which.

import { useCallback, useEffect, useRef, useState } from "react";
import type { Taken } from "./MealSheet";
import { LOG_NOW_AFTER_MS, type TakenAt, photoTakenAt } from "./photoTime";
import type { MealLabel } from "./types";

/** The box's cap (`food/logic.py` MAX_MEAL_PHOTOS): every picture is read by the on-box vision
 *  model, whose time grows with each one, and the review waits on it. Four covers a plate, a
 *  label, a side and a drink. */
export const MAX_MEAL_PHOTOS = 4;

export interface DraftPhoto {
  id: string;
  /** Shrunk for the upload. */
  blob: Blob;
  url: string;
  /** Chosen from the phone rather than shot just now, and when it was taken, read before the
   *  shrink drops its EXIF. */
  chosen: boolean;
  taken: TakenAt | null;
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
  const live = useRef<DraftPhoto[]>([]);
  live.current = photos;
  const mounted = useRef(true);

  const add = useCallback(
    async (files: readonly File[], chosen: boolean): Promise<void> => {
      const room = MAX_MEAL_PHOTOS - live.current.length;
      const made: DraftPhoto[] = [];
      for (const file of files.slice(0, Math.max(0, room))) {
        // Read before shrinking: a redrawn picture has lost its EXIF.
        const taken = chosen ? await photoTakenAt(file) : null;
        let blob: Blob = file;
        try {
          blob = await shrink(file);
        } catch {
          // a picture this browser can't redraw still goes up as taken
        }
        made.push({ id: crypto.randomUUID(), blob, url: URL.createObjectURL(blob), chosen, taken });
      }
      // The screen went while these were shrinking: no draft is left to hold them.
      if (!mounted.current) {
        for (const p of made) URL.revokeObjectURL(p.url);
        return;
      }
      setPhotos((list) => {
        const kept = [...list, ...made].slice(0, MAX_MEAL_PHOTOS);
        for (const p of made) if (!kept.includes(p)) URL.revokeObjectURL(p.url);
        return kept;
      });
    },
    [shrink],
  );

  const remove = useCallback((id: string) => {
    setPhotos((list) => {
      const gone = list.find((p) => p.id === id);
      if (gone) URL.revokeObjectURL(gone.url);
      return list.filter((p) => p.id !== id);
    });
  }, []);

  /** Empties the draft. `keepUrls` when the pictures went into a meal, whose row shows them. */
  const clear = useCallback((keepUrls = false) => {
    if (!keepUrls) for (const p of live.current) URL.revokeObjectURL(p.url);
    setPhotos([]);
    setText("");
    setSlot(null);
  }, []);

  // Leaving the screen drops whatever was never sent.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      for (const p of live.current) URL.revokeObjectURL(p.url);
    };
  }, []);

  return {
    photos,
    text,
    setText,
    slot,
    setSlot,
    add,
    remove,
    clear,
    full: photos.length >= MAX_MEAL_PHOTOS,
  };
}

export type Draft = ReturnType<typeof useDraft>;
