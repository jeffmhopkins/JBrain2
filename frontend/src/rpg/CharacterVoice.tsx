// One character's voice, on their own sheet and on their card mid-game (owner, 2026-12-14: "a
// characters voice should be set from it's profile"): a voice, the narration pitch their
// actions are read at and the speaking pitch for what
// they say in quotes, with a test that plays both. This is the only place it is set; the Voices
// sheet holds Vesper and the NPC pools. A change saves itself a moment after the last touch.

import { useEffect, useRef, useState } from "react";
import { ApiError, type RpgCharacterVoice, type RpgGmVoice, api } from "../api/client";
import { SpeakerIcon } from "../components/icons";
import { MakeVoice } from "./MakeVoice";
import { NARRATION_SAMPLE, SPEAKING_SAMPLE, Slider, VoicePick, sample } from "./VoicesSheet";
import { errorText } from "./bits";

const SAVE_MS = 600;

export function CharacterVoiceCard({ id }: { id: number }) {
  const [mine, setMine] = useState<RpgCharacterVoice | null>(null);
  const [gm, setGm] = useState<RpgGmVoice | null>(null);
  const [box, setBox] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [testing, setTesting] = useState(false);
  const pending = useRef<RpgCharacterVoice | null>(null);
  // Whether the owner changed the voice itself since the last save: a pitch alone never sends
  // the voice this card read, which the box may have since made them.
  const voiceMoved = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // Saves run one at a time, so a slow one never lands after the edit that followed it.
  const chain = useRef<Promise<void>>(Promise.resolve());

  // The id the latest read is for: a late answer for another character is dropped.
  const asked = useRef(id);

  function load() {
    asked.current = id;
    api
      .rpgVoices()
      .then((v) => {
        if (asked.current !== id) return;
        const found = v.characters.find((c) => c.id === id) ?? null;
        setMine(found);
        setGm(v.gm);
        if (!found) setError("This character isn't on the voices roster yet.");
      })
      .catch((e: unknown) => {
        if (asked.current === id) setError(errorText(e));
      });
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: a new character is a new read
  useEffect(() => {
    load();
    api
      .brainVoices()
      // Every box voice, Qwen3 and the owner's own included (owner, 2026-12-31). Voices made or
      // recorded all run on one Qwen3 model; a named Qwen3 voice is another, and the speech
      // service swaps between them in about two seconds, so a cast of the owner's own voices
      // never waits on a swap.
      .then(setBox)
      .catch(() => {
        // The pick still shows the saved voice; the box's list fills it in when it answers.
      });
  }, [id]);

  function flush(): Promise<void> {
    chain.current = chain.current.then(async () => {
      const c = pending.current;
      pending.current = null;
      if (!c) return;
      const moved = voiceMoved.current;
      voiceMoved.current = false;
      try {
        const saved = await api.rpgSetVoices({
          characters: {
            [String(c.id)]: {
              ...(moved ? { voice: c.voice } : {}),
              narration_pitch: c.narration_pitch,
              speaking_pitch: c.speaking_pitch,
            },
          },
        });
        const now = saved.characters.find((x) => x.id === c.id);
        if (now && !pending.current && asked.current === c.id) setMine(now);
        setError("");
      } catch (e) {
        // A refusal would be refused again: show what is stored. Anything else waits for the
        // next change.
        if (e instanceof ApiError && e.status >= 400 && e.status < 500) {
          load();
          setError(`Not saved: ${errorText(e)}`);
        } else {
          if (moved) voiceMoved.current = true;
          pending.current ??= c;
          setError(`Not saved: ${errorText(e)}. It tries again with your next change.`);
        }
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

  function change(c: Partial<RpgCharacterVoice>) {
    if (!mine) return;
    if (c.voice !== undefined) voiceMoved.current = true;
    const next = { ...mine, ...c, chosen: true };
    setMine(next);
    pending.current = next;
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), SAVE_MS);
  }

  if (!mine) {
    return error ? (
      <section className="rpg-card rpg-pad tv-col" aria-label="Voice">
        <span className="rpg-t">Voice</span>
        <p className="rpg-msg bad">{error}</p>
      </section>
    ) : null;
  }
  const speed = gm?.speed ?? 1;
  const test = () => {
    setTesting(true);
    void sample(mine.voice, NARRATION_SAMPLE, mine.narration_pitch, speed)
      .then(() => sample(mine.voice, SPEAKING_SAMPLE, mine.speaking_pitch, speed))
      .finally(() => setTesting(false));
  };
  return (
    <section className="rpg-card rpg-pad tv-col rpg-vc" aria-label="Voice">
      <span className="rpg-t">
        Voice{!mine.chosen && <span className="rpg-f"> · picked for them, not yet chosen</span>}
      </span>
      <div className="rpg-vc-pick">
        <VoicePick
          label={`${mine.name}'s voice`}
          value={mine.voice}
          voices={box}
          onChange={(v) => change({ voice: v })}
        />
        <button
          type="button"
          className="rpg-btn sm"
          aria-label={`Test ${mine.name}'s voice`}
          title="Plays an action at the narration pitch, then a line at the speaking pitch"
          disabled={testing}
          onClick={test}
        >
          <SpeakerIcon size={16} />
          Test
        </button>
      </div>
      <MakeVoice
        who={mine.name}
        idea={mine.idea ?? ""}
        onMade={(v) => {
          setBox((b) => (b.includes(v) ? b : [...b, v]));
          change({ voice: v });
        }}
      />
      <Slider
        label="Narration pitch"
        value={mine.narration_pitch}
        min={-6}
        max={6}
        step={0.5}
        unit="st"
        onChange={(v) => change({ narration_pitch: v })}
      />
      <Slider
        label="Speaking pitch"
        value={mine.speaking_pitch}
        min={-6}
        max={6}
        step={0.5}
        unit="st"
        onChange={(v) => change({ speaking_pitch: v })}
      />
      <span className="rpg-f">
        With a game's Voice on, their actions are read at the narration pitch and what they say in
        quotes at the speaking pitch.
      </span>
      {error && <p className="rpg-msg bad">{error}</p>}
    </section>
  );
}
