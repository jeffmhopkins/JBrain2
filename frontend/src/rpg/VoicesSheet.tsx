// The table's own voices (backend rpg/voice.py): Vesper's, and the pools she gives NPCs from.
// A crew character's voice is set on their own sheet (CharacterVoice.tsx), not here (owner,
// 2026-12-14). A change saves itself a moment after the last touch, so dragging a slider is
// one write. Every voice can be heard before it is kept.

import { useEffect, useRef, useState } from "react";
import { ApiError, type RpgVoices, type RpgVoicesIn, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { PlayIcon } from "../components/icons";
import { loadVoiceSounds, soundOf } from "../voiceSounds";
import { voiceLabel } from "../voices";
import { MakeVoice } from "./MakeVoice";
import { errorText } from "./bits";

const SAVE_MS = 600;
const GM_SAMPLE = "The airlock cycles, and the corridor beyond is dark and cold.";
export const NARRATION_SAMPLE = "I check the console, then the corridor beyond the airlock.";
export const SPEAKING_SAMPLE = "Stay close. I don't like the look of this.";

type Gender = "female" | "male";

/** Which pool a box voice belongs in, by its accent prefix (af_ = American female); a blend
 *  such as kokoro-narrator fits either. */
export function voiceGender(id: string): Gender | null {
  const m = /^kokoro-[ab]([fm])_/.exec(id);
  if (!m) return null;
  return m[1] === "f" ? "female" : "male";
}

/** Says `text` on the box as the table will: the game's pitch on top of the voice's own sound,
 *  the voice's speed where the game sets none. Resolves once it has played, or at once when it
 *  can't. */
export function sample(voice: string, text: string, pitch: number, speed = 1): Promise<void> {
  return loadVoiceSounds()
    .then((sounds) => {
      const own = soundOf(sounds, voice);
      return api.brainTts(voice, text, undefined, speed !== 1 ? speed : own.speed, undefined, {
        pitch: Math.max(-12, Math.min(12, pitch + own.pitch)),
        chorus: own.chorus,
        robot: own.robot,
      });
    })
    .then(
      (blob) =>
        new Promise<void>((resolve) => {
          const url = URL.createObjectURL(blob);
          const a = new Audio(url);
          const done = () => {
            URL.revokeObjectURL(url);
            resolve();
          };
          a.onended = done;
          a.onerror = done;
          a.play().catch(done);
        }),
    )
    .catch(() => {
      // A sample that can't render is just silent: the box's own voices list says why.
    });
}

export function Slider({
  label,
  value,
  min,
  max,
  step,
  unit,
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  unit: string;
  onChange: (v: number) => void;
}) {
  return (
    <label className="rpg-vc-slider">
      <span className="rpg-f">
        {label} <b>{unit === "×" ? `${value.toFixed(2)}×` : `${value > 0 ? "+" : ""}${value}`}</b>
      </span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        aria-label={label}
        onChange={(e) => onChange(Number(e.target.value))}
      />
    </label>
  );
}

export function VoicePick({
  label,
  value,
  voices,
  onChange,
}: {
  label: string;
  value: string;
  voices: string[];
  onChange: (v: string) => void;
}) {
  // A saved voice the box no longer lists stays shown.
  const listed = voices.includes(value) ? voices : [value, ...voices];
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
      {listed.map((v) => (
        <option key={v} value={v}>
          {voiceLabel(v)}
        </option>
      ))}
    </select>
  );
}

/** `later` over `earlier`: each part is sent whole, so the newer one wins. */
function merge(earlier: RpgVoicesIn, later: RpgVoicesIn): RpgVoicesIn {
  const out = { ...earlier, ...later };
  // Vesper's parts are sent only as they change, so a pitch after a voice keeps the voice.
  if (earlier.gm && later.gm) out.gm = { ...earlier.gm, ...later.gm };
  return out;
}

export function VoicesSheet({ onClose }: { onClose: () => void }) {
  const [voices, setVoices] = useState<RpgVoices | null>(null);
  const [box, setBox] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  // What waits to be written: each part named once, the latest value winning.
  const pending = useRef<RpgVoicesIn>({});
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    api
      .rpgVoices()
      .then(setVoices)
      .catch((e: unknown) => setError(errorText(e)));
    api
      .brainVoices()
      // Vesper can read in any box voice, a Qwen3 or cloned one too. The NPC pools stay
      // Kokoro's: voiceGender knows only Kokoro's accent prefixes.
      .then(setBox)
      .catch(() => setError("Couldn't reach the box's voices."));
  }, []);

  // Saves run one at a time, so a slow one never lands after the edit that followed it.
  const chain = useRef<Promise<void>>(Promise.resolve());

  function flush(): Promise<void> {
    chain.current = chain.current.then(async () => {
      const body = pending.current;
      pending.current = {};
      if (!Object.keys(body).length) return;
      try {
        await api.rpgSetVoices(body);
        setSaved(true);
        setError("");
      } catch (e) {
        // A refusal (a 4xx) would be refused again, and would sink every later change with
        // it: it is dropped. Anything else (the box busy, the network) is kept for the next
        // save, under anything changed since.
        if (e instanceof ApiError && e.status >= 400 && e.status < 500) {
          setError(`Not saved: ${errorText(e)}`);
          return;
        }
        pending.current = merge(body, pending.current);
        setError(`Not saved: ${errorText(e)}. It tries again with your next change.`);
      }
    });
    return chain.current;
  }

  // Leaving the sheet writes what is still waiting.
  // biome-ignore lint/correctness/useExhaustiveDependencies: on close only
  useEffect(
    () => () => {
      clearTimeout(timer.current);
      void flush();
    },
    [],
  );

  function change(next: RpgVoices, part: RpgVoicesIn) {
    setVoices(next);
    setSaved(false);
    pending.current = merge(pending.current, part);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), SAVE_MS);
  }

  if (!voices) {
    return (
      <Sheet title="Voices" onClose={onClose}>
        {error ? <p className="rpg-msg bad">{error}</p> : <p className="rpg-empty">Loading…</p>}
      </Sheet>
    );
  }

  const gm = voices.gm;
  const setGm = (g: Partial<typeof gm>) => {
    const next = { ...gm, ...g };
    // Picking a voice locks it in on the box; a pitch or speed leaves the lock as it was.
    const locked = next.locked || next.voice !== gm.voice;
    // Only what moved: the voice this sheet read may be one the box has since replaced.
    const part: NonNullable<RpgVoicesIn["gm"]> = {};
    if (g.voice !== undefined) part.voice = g.voice;
    if (g.pitch !== undefined) part.pitch = g.pitch;
    if (g.speed !== undefined) part.speed = g.speed;
    change({ ...voices, gm: { ...next, locked } }, { gm: part });
  };

  function togglePool(gender: Gender, v: string) {
    if (!voices) return;
    const pool = voices.npc[gender];
    const has = pool.includes(v);
    // A pool keeps at least one voice: an NPC always has someone to sound like.
    if (has && pool.length === 1) return;
    const next = has ? pool.filter((x) => x !== v) : [...pool, v];
    if (!has) void sample(v, SPEAKING_SAMPLE, 0);
    const npc = { ...voices.npc, [gender]: next };
    change({ ...voices, npc }, { npc });
  }

  const byGender = (g: Gender) => box.filter((v) => voiceGender(v) === g);

  return (
    <Sheet title="Voices" onClose={onClose}>
      <p className="rpg-f">
        With a game's Voice on, Vesper reads the story, each NPC speaks in a voice of their own, and
        each character's turn is read in theirs.
      </p>

      <span className="rpg-label">Vesper</span>
      <section className="rpg-card rpg-rows rpg-vc">
        <div className="rpg-vc-pick">
          <VoicePick
            label="Vesper's voice"
            value={gm.voice}
            voices={box}
            onChange={(v) => setGm({ voice: v })}
          />
          <button
            type="button"
            className="rpg-btn sm"
            aria-label="Hear Vesper"
            onClick={() => void sample(gm.voice, GM_SAMPLE, gm.pitch, gm.speed)}
          >
            <PlayIcon size={16} />
          </button>
        </div>
        <Slider
          label="Pitch"
          value={gm.pitch}
          min={-6}
          max={6}
          step={0.5}
          unit="st"
          onChange={(v) => setGm({ pitch: v })}
        />
        <Slider
          label="Speed"
          value={gm.speed}
          min={0.7}
          max={1.3}
          step={0.05}
          unit="×"
          onChange={(v) => setGm({ speed: v })}
        />
        <MakeVoice
          who="Vesper"
          idea={gm.idea ?? ""}
          onMade={(v) => {
            setBox((b) => (b.includes(v) ? b : [...b, v]));
            setGm({ voice: v });
          }}
        />
        {!gm.locked && (
          <span className="rpg-f">
            Until you pick one, the box makes Vesper a voice of her own the first time she reads.
          </span>
        )}
      </section>

      <span className="rpg-label">NPC voices</span>
      <section className="rpg-card rpg-rows rpg-vc">
        <span className="rpg-f">
          A new NPC speaks in the least-used voice of their pool while the box makes them a voice of
          their own from their notes, which they keep for the campaign. Change any of them from a
          game's Cast. Tap a voice to add it to a pool (you'll hear it) or take it out.
        </span>
        {(["female", "male"] as Gender[]).map((g) => (
          <div key={g} className="rpg-vc-pool">
            <span className="rpg-t">{g === "female" ? "Women" : "Men"}</span>
            <div className="rpg-opts">
              {[...new Set([...byGender(g), ...voices.npc[g]])].map((v) => {
                const on = voices.npc[g].includes(v);
                return (
                  <button
                    key={v}
                    type="button"
                    className={`rpg-chip${on ? " on" : ""}`}
                    aria-pressed={on}
                    onClick={() => togglePool(g, v)}
                  >
                    {voiceLabel(v).split(" · ")[0]}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </section>

      {error && <p className="rpg-msg bad">{error}</p>}
      {saved && !error && <p className="rpg-f">Saved.</p>}
    </Sheet>
  );
}
