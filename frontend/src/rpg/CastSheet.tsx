// A campaign's NPCs and the voice each speaks in (owner, 2026-12-31: "each character should
// have a voice section where we can describe the voice and lock it in"). The box makes a voice
// for an NPC the first time they speak at a voiced table; here the owner hears it, picks
// another, or describes or records one. Whatever they keep stands for the campaign.

import { useEffect, useRef, useState } from "react";
import { type RpgCast, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { PlayIcon } from "../components/icons";
import { MakeVoice } from "./MakeVoice";
import { SPEAKING_SAMPLE, VoicePick, sample } from "./VoicesSheet";
import { errorText } from "./bits";

// While the box is making a voice the sheet looks again this often, so it shows when it lands.
const MAKING_POLL_MS = 5000;

export function CastSheet({ game, onClose }: { game: number; onClose: () => void }) {
  const [cast, setCast] = useState<RpgCast | null>(null);
  const [box, setBox] = useState<string[]>([]);
  const [error, setError] = useState("");
  const alive = useRef(true);
  // Bumped by each pick, so a read sent before it never puts the old voice back.
  const picks = useRef(0);
  const making = (cast?.making.length ?? 0) > 0;

  // biome-ignore lint/correctness/useExhaustiveDependencies: read is rebuilt each render
  useEffect(() => {
    if (!making) return;
    const timer = setInterval(() => void read(), MAKING_POLL_MS);
    return () => clearInterval(timer);
  }, [making, game]);

  function read(): Promise<void> {
    const at = picks.current;
    return api
      .rpgCast(game)
      .then((c) => {
        if (!alive.current || at !== picks.current) return;
        setCast(c);
        setError("");
      })
      .catch((e: unknown) => {
        if (alive.current) setError(errorText(e));
      });
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: a new game is a new read
  useEffect(() => {
    alive.current = true;
    void read();
    api
      .brainVoices()
      .then((v) => {
        if (alive.current) setBox(v);
      })
      .catch(() => {
        // Each pick still shows the voice the NPC has.
      });
    return () => {
      alive.current = false;
    };
  }, [game]);

  async function pick(key: string, voice: string) {
    if (!cast) return;
    picks.current += 1;
    setError("");
    try {
      const got = await api.rpgSetCastVoice(game, key, voice);
      setCast((c) => c && { ...c, npcs: c.npcs.map((n) => (n.key === key ? got : n)) });
    } catch (e) {
      setError(`Not saved: ${errorText(e)}`);
    }
  }

  return (
    <Sheet title="Cast" onClose={onClose}>
      {!cast ? (
        error ? (
          <p className="rpg-msg bad">{error}</p>
        ) : (
          <p className="rpg-empty">Loading…</p>
        )
      ) : cast.npcs.length === 0 ? (
        <p className="rpg-empty">No NPCs in this campaign yet.</p>
      ) : (
        <>
          <p className="rpg-f">
            {cast.can_make
              ? "The first time an NPC speaks with Voice on, the box makes them a voice from their notes. Hear it, pick another, or make one yourself."
              : "Pick each NPC's voice, or record one. To have the box make voices, install the voice designer in Settings → Models."}
          </p>
          <section className="rpg-card rpg-rows rpg-vc">
            {cast.npcs.map((n) => {
              const making = cast.making.some(
                (m) => m.endsWith(`:${n.key}`) && m.startsWith("npc:"),
              );
              return (
                <div key={n.key} className="rpg-vc-npc tv-col">
                  <span className="rpg-t">
                    {n.name}
                    {making ? (
                      <span className="rpg-f"> · making a voice…</span>
                    ) : n.own ? (
                      <span className="rpg-f"> · their own voice</span>
                    ) : null}
                  </span>
                  <div className="rpg-vc-pick">
                    {n.voice ? (
                      <VoicePick
                        label={`${n.name}'s voice`}
                        value={n.voice}
                        voices={box}
                        onChange={(v) => void pick(n.key, v)}
                      />
                    ) : (
                      <span className="rpg-f">Gets a voice when they first speak.</span>
                    )}
                    {n.voice && (
                      <button
                        type="button"
                        className="rpg-btn sm"
                        aria-label={`Hear ${n.name}`}
                        onClick={() => void sample(n.voice, SPEAKING_SAMPLE, 0)}
                      >
                        <PlayIcon size={16} />
                      </button>
                    )}
                  </div>
                  <MakeVoice
                    who={n.name}
                    idea={n.idea}
                    onMade={(v) => {
                      setBox((b) => (b.includes(v) ? b : [...b, v]));
                      void pick(n.key, v);
                    }}
                  />
                </div>
              );
            })}
          </section>
        </>
      )}
      {cast && error && <p className="rpg-msg bad">{error}</p>}
    </Sheet>
  );
}
