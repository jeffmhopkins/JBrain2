// A report played on a TV instead of the phone (owner 2026-12-28: "these news reports I can just
// cast it to a TV"). The box reads the report aloud into one clip, a screen per story, and casts
// it (backend `cast/briefing.py`); while it is up, the drive-mode player is that TV's remote, so
// Pause, Prev story and Next story move the TV. Kept per play key outside React, so a card that
// scrolls away and back picks the same cast back up.

import { useCallback, useEffect, useState } from "react";
import { ApiError, type BriefingCast, type CastNow, api } from "../api/client";

/** How often the phone reads the job while the box reads aloud, and the TV's player once up. */
const POLL_MS = 2000;
/** Reads of the TV in a row that no longer show our cast before the remote folds away: one
 *  missed read is a TV slow to answer, not a cast taken down. */
const GONE_AFTER = 2;

export interface TvCast {
  tvId: string;
  tvName: string;
  job: BriefingCast | null;
  /** Where the TV is in the clip, and whether it is playing, from the last read. */
  position: number;
  playing: boolean;
  /** Words for a cast that didn't go: the box's refusal, or the TV's. */
  error: string | null;
}

interface Entry {
  cast: TvCast;
  timer: ReturnType<typeof setTimeout> | null;
  missed: number;
  /** Bumped when a press moves the TV, so a read already in flight doesn't undo it. */
  gen: number;
  /** When the last press went out: a read that began just after it may not show it yet. */
  pressedAt: number;
}

const entries = new Map<string, Entry>();
const listeners = new Map<string, Set<() => void>>();

function emit(key: string): void {
  for (const fn of listeners.get(key) ?? []) fn();
}

function set(key: string, patch: Partial<TvCast>): void {
  const e = entries.get(key);
  if (!e) return;
  e.cast = { ...e.cast, ...patch };
  emit(key);
}

const WHY: Record<string, string> = {
  nothing_to_say: "this report has nothing to read aloud",
  too_long: "read aloud it runs past the half hour a TV plays",
  too_many_stories: "it has more stories than a TV briefing takes",
  tts_unavailable: "the box can't speak right now",
  clip_failed: "the box couldn't make the video",
  no_tvs: "no TV was chosen",
  unavailable: "the TVs can't be reached right now",
};

export function whyWords(why: string): string {
  return WHY[why] || why || "it didn't go";
}

/** The story the TV is in: the last whose start it has passed. */
export function storyAt(chapters: number[], position: number): number {
  let cur = 0;
  for (let k = 0; k < chapters.length; k++) {
    if (position + 0.5 >= (chapters[k] ?? 0)) cur = k;
  }
  return cur;
}

function schedule(key: string): void {
  const e = entries.get(key);
  if (!e) return;
  if (e.timer) clearTimeout(e.timer);
  e.timer = setTimeout(() => void poll(key), POLL_MS);
}

async function poll(key: string): Promise<void> {
  const e = entries.get(key);
  if (!e) return;
  e.timer = null;
  const job = e.cast.job;
  const gen = e.gen;
  try {
    if (job && job.state !== "cast" && job.state !== "failed") {
      const next = await api.castBriefingJob(job.id);
      if (entries.get(key) !== e) return;
      set(key, {
        job: next,
        error: next.state === "failed" ? whyWords(next.why) : null,
        playing: next.state === "cast",
      });
      if (next.state !== "failed") schedule(key);
      return;
    }
    if (job?.state === "cast" && job.notice_id) {
      const rows = await api.castNow();
      if (entries.get(key) !== e || e.gen !== gen) {
        schedule(key);
        return;
      }
      const row = rows.find(
        (r: CastNow) => r.notice_id === job.notice_id && r.tv_id === e.cast.tvId && !r.ended_at,
      );
      if (Date.now() - e.pressedAt < POLL_MS) {
        schedule(key);
        return;
      }
      if (!row || row.on_screen === "no") {
        e.missed += 1;
        if (e.missed >= GONE_AFTER) {
          clear(key);
          return;
        }
      } else {
        e.missed = 0;
        set(key, {
          position: typeof row.position === "number" ? row.position : e.cast.position,
          playing: row.player_state !== "PAUSED",
        });
      }
      schedule(key);
    }
  } catch (err) {
    // The box no longer knows the job (it restarted, or forgot an old one): nothing will come.
    if (err instanceof ApiError && err.status === 404 && job && job.state !== "cast") {
      set(key, { error: "the box lost track of it; try again" });
      return;
    }
    // Any other failed read says nothing about the TV: try again on the next beat.
    schedule(key);
  }
}

function clear(key: string): void {
  const e = entries.get(key);
  if (e?.timer) clearTimeout(e.timer);
  entries.delete(key);
  emit(key);
}

export interface BriefingCastControls {
  cast: TvCast | null;
  start: (tvId: string, tvName: string, reportMd: string, title: string) => Promise<void>;
  pause: () => void;
  resume: () => void;
  /** Seek the TV to story `k`'s start. */
  story: (k: number) => void;
  stop: () => void;
  /** Fold away a cast that failed. */
  dismiss: () => void;
}

export function useBriefingCast(key: string): BriefingCastControls {
  const [, bump] = useState(0);
  useEffect(() => {
    const fn = () => bump((n) => n + 1);
    let set_ = listeners.get(key);
    if (!set_) {
      set_ = new Set();
      listeners.set(key, set_);
    }
    set_.add(fn);
    return () => {
      set_?.delete(fn);
    };
  }, [key]);
  const entry = entries.get(key);

  const start = useCallback(
    async (tvId: string, tvName: string, reportMd: string, title: string) => {
      clear(key);
      const e: Entry = {
        cast: { tvId, tvName, job: null, position: 0, playing: false, error: null },
        timer: null,
        missed: 0,
        gen: 0,
        pressedAt: 0,
      };
      entries.set(key, e);
      emit(key);
      try {
        const job = await api.castBriefing(tvId, reportMd, title);
        if (entries.get(key) !== e) return;
        set(key, { job });
        schedule(key);
      } catch (err) {
        if (entries.get(key) !== e) return;
        // The box's refusal names its reason only in a body the client words as a status.
        const words =
          err instanceof ApiError && err.status === 422
            ? "this report has nothing to read aloud, or runs past the half hour a TV plays"
            : whyWords("unavailable");
        set(key, { error: words });
      }
    },
    [key],
  );

  const press = useCallback(
    (op: "play" | "pause" | "seek", seconds?: number, patch?: Partial<TvCast>) => {
      const e = entries.get(key);
      const id = e?.cast.job?.notice_id;
      if (!e || !id) return;
      e.gen += 1;
      e.pressedAt = Date.now();
      if (patch) set(key, patch);
      api
        .castControl(id, e.cast.tvId, op, seconds)
        .then((out) => {
          if (entries.get(key) !== e) return;
          if (!out.done && out.why === "not_ours") clear(key);
          else if (typeof out.player?.position === "number")
            set(key, { position: out.player.position });
        })
        .catch(() => {});
    },
    [key],
  );

  return {
    cast: entry?.cast ?? null,
    start,
    pause: () => press("pause", undefined, { playing: false }),
    resume: () => press("play", undefined, { playing: true }),
    story: (k: number) => {
      const at = entry?.cast.job?.chapters[k];
      if (at === undefined) return;
      press("seek", at, { position: at, playing: true });
    },
    stop: () => {
      const job = entry?.cast.job;
      if (job?.notice_id && entry) api.castStop(job.notice_id, [entry.cast.tvId]).catch(() => {});
      else if (job && job.state !== "failed") api.castBriefingCancel(job.id).catch(() => {});
      clear(key);
    },
    dismiss: () => clear(key),
  };
}
