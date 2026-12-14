// The table's voices (backend rpg/voice.py): Vesper's voice, the pools she gives NPCs from, and
// each crew character's voice with its two pitches. A change saves itself a moment after the
// last touch, so dragging a slider is one write. Every voice can be heard before it is kept.

import { useEffect, useRef, useState } from "react";
import { ApiError, type RpgVoices, type RpgVoicesIn, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { PlayIcon } from "../components/icons";
import { voiceLabel } from "../voices";
import { errorText } from "./bits";

const SAVE_MS = 600;
const GM_SAMPLE = "The airlock cycles, and the corridor beyond is dark and cold.";
const NARRATION_SAMPLE = "I check the console, then the corridor beyond the airlock.";
const SPEAKING_SAMPLE = "Stay close. I don't like the look of this.";

type Gender = "female" | "male";

/** Which pool a box voice belongs in, by its accent prefix (af_ = American female); a blend
 *  such as kokoro-narrator fits either. */
export function voiceGender(id: string): Gender | null {
  const m = /^kokoro-[ab]([fm])_/.exec(id);
  if (!m) return null;
  return m[1] === "f" ? "female" : "male";
}

/** Says `text` on the box; resolves once it has played, or at once when it can't. */
function sample(voice: string, text: string, pitch: number, speed = 1): Promise<void> {
  return api
    .brainTts(voice, text, undefined, speed, undefined, { pitch })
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

function Slider({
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

function VoicePick({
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

/** `later` over `earlier`, characters merged by id. */
function merge(earlier: RpgVoicesIn, later: RpgVoicesIn): RpgVoicesIn {
  const out: RpgVoicesIn = { ...earlier, ...later };
  if (earlier.characters || later.characters)
    out.characters = { ...earlier.characters, ...later.characters };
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
    change({ ...voices, gm: next }, { gm: next });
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

  function setChar(id: number, c: Partial<RpgVoices["characters"][number]>) {
    if (!voices) return;
    const characters = voices.characters.map((x) =>
      x.id === id ? { ...x, ...c, chosen: true } : x,
    );
    const now = characters.find((x) => x.id === id);
    if (!now) return;
    change(
      { ...voices, characters },
      {
        characters: {
          [String(id)]: {
            voice: now.voice,
            narration_pitch: now.narration_pitch,
            speaking_pitch: now.speaking_pitch,
          },
        },
      },
    );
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
      </section>

      <span className="rpg-label">NPC voices</span>
      <section className="rpg-card rpg-rows rpg-vc">
        <span className="rpg-f">
          A new NPC gets the least-used voice of their pool and keeps it for the campaign. Tap a
          voice to add it (you'll hear it) or take it out.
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

      <span className="rpg-label">Crew</span>
      <section className="rpg-card rpg-rows rpg-vc">
        {voices.characters.length === 0 && <p className="rpg-empty">No characters yet.</p>}
        {voices.characters.map((c) => (
          <div key={c.id} className="rpg-vc-char">
            <span className="rpg-t">
              {c.name}
              {!c.chosen && <span className="rpg-f"> · picked for them</span>}
            </span>
            <div className="rpg-vc-pick">
              <VoicePick
                label={`${c.name}'s voice`}
                value={c.voice}
                voices={box}
                onChange={(v) => setChar(c.id, { voice: v })}
              />
              <button
                type="button"
                className="rpg-btn sm"
                aria-label={`Hear ${c.name}`}
                onClick={() =>
                  void sample(c.voice, NARRATION_SAMPLE, c.narration_pitch, gm.speed).then(() =>
                    sample(c.voice, SPEAKING_SAMPLE, c.speaking_pitch, gm.speed),
                  )
                }
              >
                <PlayIcon size={16} />
              </button>
            </div>
            <Slider
              label="Narration pitch"
              value={c.narration_pitch}
              min={-6}
              max={6}
              step={0.5}
              unit="st"
              onChange={(v) => setChar(c.id, { narration_pitch: v })}
            />
            <Slider
              label="Speaking pitch"
              value={c.speaking_pitch}
              min={-6}
              max={6}
              step={0.5}
              unit="st"
              onChange={(v) => setChar(c.id, { speaking_pitch: v })}
            />
          </div>
        ))}
      </section>
      {error && <p className="rpg-msg bad">{error}</p>}
      {saved && !error && <p className="rpg-f">Saved.</p>}
    </Sheet>
  );
}
