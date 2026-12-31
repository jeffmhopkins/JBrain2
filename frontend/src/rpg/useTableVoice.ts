// Voiced play (backend rpg/voice.py): with a game's Voice switch on, each new line at the table
// is read aloud on the box, Vesper narrating and every NPC and crew member in a voice
// of their own. The box splits each line into parts by speaker; this plays them in order, one
// render ahead so the next part is ready when the one playing ends.
//
// It reads only what lands after the screen opened, or from the GM's newest line when the
// owner turns it on, never the whole history. Phones refuse sound that no tap started, so a
// game opened with Voice already on waits for a tap on the switch before it speaks.

import { useCallback, useEffect, useRef, useState } from "react";
import { RENDER_TIMEOUT_MS } from "../agent/useReadAloud";
import { type RpgVoicePart, api } from "../api/client";

// Past any transcript: a script read from here only says whether Voice is on and where the
// transcript ends.
const END = 1_000_000;
// A silent WAV, played from the tap that turns Voice on, so the phone lets later parts play.
const SILENCE =
  "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";

export interface TableVoice {
  /** The box can speak (its TTS service is wired). */
  available: boolean;
  on: boolean;
  /** Voice is on but the phone wants a tap before it plays sound. */
  needsTap: boolean;
  /** Who is speaking now, or null. */
  speaking: string | null;
  error: string;
  /** The switch's tap: turns Voice on or off, or lets a waiting Voice start. */
  tap: () => void;
}

interface Clip {
  part: RpgVoicePart;
  first: boolean;
  blob?: Promise<Blob>;
}

export function useTableVoice(id: number, lines: number, lastGm: number): TableVoice {
  const [available, setAvailable] = useState(false);
  const [on, setOn] = useState(false);
  const [needsTap, setNeedsTap] = useState(false);
  const [speaking, setSpeaking] = useState<string | null>(null);
  const [error, setError] = useState("");
  // The next transcript index to read, once known.
  const cursor = useRef<number | null>(null);
  // The generation a read is out for: a read from before a stop never blocks a new one.
  const reading = useRef<number | null>(null);
  const onRef = useRef(false);
  const unlocked = useRef(false);
  const queue = useRef<Clip[]>([]);
  // Bumped by every stop, so a render or a clip from before it bails.
  const gen = useRef(0);
  const pumping = useRef(false);
  const audio = useRef<HTMLAudioElement | null>(null);
  // Ends the clip playing now: a paused clip fires no "ended", so stop calls it.
  const finish = useRef<(() => void) | null>(null);
  // Renders that failed in a row: past a few, the box is not speaking and the owner hears why.
  const failed = useRef(0);
  const live = useRef(true);

  const stop = useCallback(() => {
    gen.current += 1;
    queue.current = [];
    pumping.current = false;
    audio.current?.pause();
    finish.current?.();
    setSpeaking(null);
  }, []);

  useEffect(() => {
    live.current = true;
    api
      .rpgVoiceScript(id, END)
      .then((s) => {
        if (!live.current) return;
        setAvailable(s.available);
        setOn(s.on);
        onRef.current = s.on;
        cursor.current = s.next;
        if (s.on) setNeedsTap(true);
      })
      .catch(() => {
        // Unread: the switch stays hidden until the screen is opened again.
      });
    return () => {
      live.current = false;
      stop();
    };
  }, [id, stop]);

  const render = useCallback((clip: Clip): Promise<Blob> => {
    if (!clip.blob) {
      const p = clip.part;
      let timer: ReturnType<typeof setTimeout> | undefined;
      const deadline = new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error("timed out")), RENDER_TIMEOUT_MS);
      });
      clip.blob = Promise.race([
        api.brainTts(p.voice, p.text, clip.first ? undefined : 0, p.speed, undefined, {
          pitch: p.pitch,
          chorus: p.chorus ?? false,
          robot: p.robot ?? false,
        }),
        deadline,
      ]).finally(() => clearTimeout(timer));
      // Held for later: an unread rejection must not surface before its turn comes.
      clip.blob.catch(() => {});
    }
    return clip.blob;
  }, []);

  // "blocked" when the phone refused to play without a tap.
  const play = useCallback((blob: Blob): Promise<"played" | "blocked"> => {
    return new Promise((resolve) => {
      const el = audio.current ?? new Audio();
      audio.current = el;
      const url = URL.createObjectURL(blob);
      let settled = false;
      const done = (how: "played" | "blocked" = "played") => {
        // Once: a late play() rejection after "error" must not clear the next clip's handlers.
        if (settled) return;
        settled = true;
        el.onended = null;
        el.onerror = null;
        if (finish.current === stopNow) finish.current = null;
        URL.revokeObjectURL(url);
        resolve(how);
      };
      const stopNow = () => done();
      finish.current = stopNow;
      el.onended = () => done();
      el.onerror = () => done();
      el.src = url;
      el.play().catch((e: unknown) => {
        done(e instanceof DOMException && e.name === "NotAllowedError" ? "blocked" : "played");
      });
    });
  }, []);

  const pump = useCallback(async () => {
    if (pumping.current) return;
    pumping.current = true;
    const mine = gen.current;
    while (gen.current === mine && queue.current.length > 0) {
      const clip = queue.current.shift() as Clip;
      const next = queue.current[0];
      if (next) render(next);
      let blob: Blob;
      try {
        blob = await render(clip);
        failed.current = 0;
      } catch {
        failed.current += 1;
        if (failed.current >= 3 && live.current) setError("The box isn't speaking right now.");
        continue;
      }
      if (gen.current !== mine) break;
      setSpeaking(clip.part.who);
      if ((await play(blob)) === "blocked") {
        // The phone wants a tap: this part and the rest wait for it, in order.
        if (gen.current === mine && live.current) {
          queue.current.unshift(clip);
          unlocked.current = false;
          setNeedsTap(true);
        }
        break;
      }
    }
    if (gen.current === mine) {
      pumping.current = false;
      setSpeaking(null);
    }
  }, [render, play]);

  const linesRef = useRef(lines);
  linesRef.current = lines;
  const read = useCallback(async (): Promise<void> => {
    if (cursor.current === null || !onRef.current || !unlocked.current) return;
    if (reading.current === gen.current || cursor.current >= linesRef.current) return;
    const mine = gen.current;
    reading.current = mine;
    let again = false;
    try {
      const from = cursor.current;
      const s = await api.rpgVoiceScript(id, from);
      if (!live.current || gen.current !== mine) return;
      cursor.current = s.next;
      setError("");
      const parts = s.lines.flatMap((l) => l.parts);
      queue.current.push(...parts.map((part, i) => ({ part, first: i === 0 })));
      void pump();
      // Lines that landed while this read was out are read next.
      // Only while the box moves on, so a read that gets no further never loops.
      again = s.next > from && s.next < linesRef.current;
    } catch {
      if (live.current) setError("The table's voices couldn't be read. The next line tries again.");
    } finally {
      if (reading.current === mine) reading.current = null;
    }
    if (again) await read();
  }, [id, pump]);

  // A new line, or Voice just started: read what is new.
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new line is what triggers a read
  useEffect(() => {
    void read();
  }, [read, lines]);

  const unlock = useCallback(() => {
    const el = audio.current ?? new Audio();
    audio.current = el;
    el.src = SILENCE;
    el.play().catch(() => {});
    unlocked.current = true;
    setNeedsTap(false);
  }, []);

  const tap = useCallback(() => {
    if (onRef.current && needsTap) {
      unlock();
      void pump();
      void read();
      return;
    }
    const want = !onRef.current;
    onRef.current = want;
    setOn(want);
    setError("");
    if (want) {
      unlock();
      // Start from the GM's newest line, so turning it on is heard at once.
      cursor.current = lastGm >= 0 ? lastGm : lines;
      void read();
    } else {
      stop();
    }
    api.rpgSetVoice(id, want).catch(() => {
      if (!live.current) return;
      onRef.current = !want;
      setOn(!want);
      if (want) stop();
      setError("The switch didn't change. Try again.");
    });
  }, [id, lines, lastGm, needsTap, pump, read, stop, unlock]);

  return { available, on, needsTap, speaking, error, tap };
}
