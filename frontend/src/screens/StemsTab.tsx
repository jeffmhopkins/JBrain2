// The song page's Stems tab (YUE2_MUSIC_PLAN §6b, Y5; the owner's pick of docs/mocks/yue2-stems/):
// split the take once into vocals, drums, bass and other, mix it live with a mute, solo and
// level per stem and four presets, and keep a mix as a new version of the same take.
//
// The live mix plays the four stems' MP3s on their own <audio> elements, each through a Web Audio
// gain, in step with the page's player, which keeps the clock and is muted while a mix differs
// from the take. That is a
// preview: elements drift a few milliseconds, which a sum of stems doesn't mind. Save is exact,
// made on the box by subtracting what was turned down from the take itself.

import { type ReactNode, useEffect, useRef, useState } from "react";
import { ApiError, type GeneratedMusicOut, MUSIC_STEMS, type MusicStem, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import type { TrackPlayer } from "./MusicPlayer";

const STEM_LABEL: Record<MusicStem, string> = {
  vocals: "Vocals",
  drums: "Drums",
  bass: "Bass",
  other: "Other",
};

// A stem further than this from the player is moved back to it.
const DRIFT_S = 0.08;

export type Levels = Record<MusicStem, number>;
export type Preset = "full" | "karaoke" | "vocals" | "custom";

const FULL: Levels = { vocals: 1, drums: 1, bass: 1, other: 1 };
const PRESETS: { id: Exclude<Preset, "custom">; label: string; levels: Levels }[] = [
  { id: "full", label: "Full song", levels: FULL },
  { id: "karaoke", label: "Karaoke", levels: { ...FULL, vocals: 0 } },
  { id: "vocals", label: "Vocals only", levels: { vocals: 1, drums: 0, bass: 0, other: 0 } },
];

export interface Mixer {
  levels: Levels;
  muted: ReadonlySet<MusicStem>;
  solo: MusicStem | null;
}

export const FRESH_MIX: Mixer = { levels: FULL, muted: new Set(), solo: null };

/** What each stem plays at once mute and solo are applied, 0 to 1. */
export function gainsOf(mixer: Mixer): Levels {
  const out = { ...FULL };
  for (const s of MUSIC_STEMS) {
    const on = mixer.solo ? s === mixer.solo : !mixer.muted.has(s);
    out[s] = on ? mixer.levels[s] : 0;
  }
  return out;
}

export function presetOf(gains: Levels): Preset {
  const same = (a: Levels) => MUSIC_STEMS.every((s) => a[s] === gains[s]);
  return PRESETS.find((p) => same(p.levels))?.id ?? "custom";
}

/** The mix in the words the box names it by (music/stems.py `mix_label`). */
export function mixLabel(gains: Levels): string {
  const preset = presetOf(gains);
  if (preset === "karaoke") return "karaoke";
  if (preset === "vocals") return "vocals only";
  return MUSIC_STEMS.filter((s) => gains[s] !== 1)
    .map((s) => (gains[s] === 0 ? `no ${s}` : `${s} ${Math.round(gains[s] * 100)}%`))
    .join(", ");
}

/** The gains the ask bar's "remove the drums" or "just the vocals" means. */
export function gainsFor(remove: string[] = [], keep: string[] = []): Levels {
  const named = (keep.length ? keep : remove).filter((s): s is MusicStem =>
    (MUSIC_STEMS as readonly string[]).includes(s),
  );
  const out = { ...FULL };
  for (const s of MUSIC_STEMS) {
    const listed = named.includes(s);
    out[s] = keep.length ? (listed ? 1 : 0) : listed ? 0 : 1;
  }
  return out;
}

/** The four stems' object URLs, fetched once the track is split and revoked on leaving. */
function useStemUrls(track: GeneratedMusicOut): Partial<Record<MusicStem, string>> {
  const [urls, setUrls] = useState<Partial<Record<MusicStem, string>>>({});
  useEffect(() => {
    if (!track.stems) return;
    let live = true;
    const minted: string[] = [];
    for (const s of MUSIC_STEMS) {
      api.fetchMusicStem(track.id, s).then(
        (blob) => {
          const url = URL.createObjectURL(blob);
          if (!live) {
            URL.revokeObjectURL(url);
            return;
          }
          minted.push(url);
          setUrls((u) => ({ ...u, [s]: url }));
        },
        () => {},
      );
    }
    return () => {
      live = false;
      for (const url of minted) URL.revokeObjectURL(url);
    };
  }, [track.id, track.stems]);
  return urls;
}

/** Each stem's level through Web Audio, wired on the owner's first touch of the mixer: iOS
 * ignores an element's own `volume` and won't start an element outside a tap, so that touch
 * also starts and parks each stem once, after which the effect below may play them. */
function useStemGraph(els: Record<MusicStem, HTMLAudioElement | null>) {
  const ctx = useRef<AudioContext | null>(null);
  const gains = useRef(new Map<HTMLAudioElement, GainNode>());
  useEffect(
    () => () => {
      void ctx.current?.close().catch(() => {});
    },
    [],
  );
  function prime(): void {
    if (typeof AudioContext === "undefined") return;
    ctx.current ??= new AudioContext();
    void ctx.current.resume().catch(() => {});
    for (const s of MUSIC_STEMS) {
      const el = els[s];
      if (!el || gains.current.has(el)) continue;
      const node = ctx.current.createGain();
      ctx.current.createMediaElementSource(el).connect(node).connect(ctx.current.destination);
      gains.current.set(el, node);
      if (el.paused) {
        void el
          .play()
          ?.then(() => el.pause())
          .catch(() => {});
      }
    }
  }
  return { prime, gainOf: (el: HTMLAudioElement) => gains.current.get(el) ?? null };
}

/** Keep the stems' elements playing with the page's player while a mix differs from the take,
 * and the player itself muted for that time. */
function useLiveMix(
  track: GeneratedMusicOut,
  player: TrackPlayer,
  gains: Levels,
  els: Record<MusicStem, HTMLAudioElement | null>,
  ready: boolean,
  gainOf: (el: HTMLAudioElement) => GainNode | null,
): boolean {
  const live = ready && presetOf(gains) !== "full";
  const ours = player.now.id === track.id;
  const playing = ours && player.now.playing;
  const main = player.audioRef.current;
  useEffect(() => {
    if (main) main.muted = live && ours;
    for (const s of MUSIC_STEMS) {
      const el = els[s];
      if (!el) continue;
      const node = gainOf(el);
      if (node) node.gain.value = gains[s];
      else el.volume = Math.min(1, gains[s]);
      if (!(live && playing && main)) {
        if (!el.paused) el.pause();
        continue;
      }
      if (Math.abs(el.currentTime - main.currentTime) > DRIFT_S) el.currentTime = main.currentTime;
      if (el.paused) void el.play()?.catch(() => {});
    }
  });
  useEffect(
    () => () => {
      if (main) main.muted = false;
    },
    [main],
  );
  return live;
}

export function StemsTab({
  track,
  player,
  onFiled,
  onMade,
  ask,
  onAsked,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  /** The track as the server now has it, after its split. */
  onFiled: (t: GeneratedMusicOut) => void;
  /** A saved mix, the new version, opened by the screen. */
  onMade: (t: GeneratedMusicOut) => void;
  /** A stems edit the ask bar planned and the owner applied: split if needed, then saved. */
  ask: Levels | null;
  onAsked: () => void;
}): ReactNode {
  const [mixer, setMixer] = useState<Mixer>(() =>
    ask ? { ...FRESH_MIX, levels: ask } : FRESH_MIX,
  );
  const [splitting, setSplitting] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const urls = useStemUrls(track);
  const els = useRef<Record<MusicStem, HTMLAudioElement | null>>({
    vocals: null,
    drums: null,
    bass: null,
    other: null,
  });
  const gains = gainsOf(mixer);
  const ready = MUSIC_STEMS.every((s) => urls[s]);
  const graph = useStemGraph(els.current);
  const live = useLiveMix(track, player, gains, els.current, ready, graph.gainOf);
  // Made in the effect, not at first render, so StrictMode's rehearsed unmount can't leave
  // the tab holding an aborted signal.
  const leaving = useRef(new AbortController());
  useEffect(() => {
    leaving.current = new AbortController();
    return () => leaving.current.abort();
  }, []);
  // The ask last carried out, so a rerun of its effect never saves the mix twice.
  const applied = useRef<Levels | null>(null);
  function touch(change: (m: Mixer) => Mixer): void {
    graph.prime();
    setMixer(change);
  }

  async function split(): Promise<GeneratedMusicOut | null> {
    setSplitting(0);
    setError(null);
    try {
      const done = await api.splitMusicStems(track.id, {
        signal: leaving.current.signal,
        onDone: (pct) => setSplitting(pct),
      });
      onFiled(done);
      return done;
    } catch (err) {
      if (!leaving.current.signal.aborted) {
        setError(err instanceof ApiError ? err.message : "The song couldn't be split.");
      }
      return null;
    } finally {
      setSplitting(null);
    }
  }

  async function save(levels: Levels): Promise<void> {
    setSaving(true);
    setError(null);
    try {
      onMade(await api.mixMusicStems(track.id, levels));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "The mix couldn't be saved.");
    } finally {
      setSaving(false);
    }
  }

  // The ask bar's "remove the drums": the same split and save, with no tap in between.
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs once per applied ask
  useEffect(() => {
    if (!ask || applied.current === ask) return;
    applied.current = ask;
    onAsked();
    setMixer({ ...FRESH_MIX, levels: ask });
    void (async () => {
      if (!track.stems && !(await split())) return;
      await save(ask);
    })();
  }, [ask]);

  if (!track.stems) {
    return (
      <div className="mustems">
        <div className="mustemsplit">
          {splitting === null ? (
            <>
              <b>Split this take into stems</b>
              <p className="munote">
                Vocals, drums, bass and the rest, pulled out of the take you hear, so you can mute
                or turn down any of them and keep the rest exactly as it is.
              </p>
              <p className="munote">
                A minute or two on the box’s processor, once per song. The language model keeps
                running.
              </p>
              <button
                type="button"
                className="mubtn"
                disabled={track.loopBars != null}
                onClick={() => void split()}
              >
                Split into stems
              </button>
              {track.loopBars != null && (
                <p className="munote">A loop can’t be split: split the song it came from.</p>
              )}
            </>
          ) : (
            <>
              <b>Splitting into stems…</b>
              <progress className="mustembar" max={100} value={splitting} />
              <p className="munote">You can leave the page; the split carries on.</p>
            </>
          )}
        </div>
        {error && (
          <p className="munote muerr" role="alert">
            {error}
          </p>
        )}
      </div>
    );
  }

  const preset = presetOf(gains);
  const label = mixLabel(gains);
  const silent = MUSIC_STEMS.every((s) => gains[s] === 0);
  return (
    <div className="mustems">
      {/* repick: a tap on the picked preset still clears any mute or solo back to it. Custom
          only shows the mix is the owner's own, so it can't be tapped. */}
      <PickOne
        label="Mix presets"
        className="mupick mustempresets"
        repick
        options={[
          ...PRESETS.map((p) => ({ key: p.id, label: p.label })),
          { key: "custom" as const, label: "Custom", disabled: true },
        ]}
        value={preset}
        onPick={(id) => {
          const levels = PRESETS.find((p) => p.id === id)?.levels;
          if (levels) touch(() => ({ ...FRESH_MIX, levels }));
        }}
      />
      {MUSIC_STEMS.map((s) => {
        const off = gains[s] === 0;
        const muted = mixer.muted.has(s);
        return (
          <div key={s} className={`mustemrow${off ? " off" : ""}`}>
            <span className={`mustemdot mustem-${s}`} aria-hidden />
            <span className="mustemname">{STEM_LABEL[s]}</span>
            <button
              type="button"
              className={`mustemmute${muted ? " on" : ""}`}
              aria-pressed={muted}
              aria-label={`Mute ${STEM_LABEL[s]}`}
              onClick={() =>
                touch((m) => {
                  const next = new Set(m.muted);
                  if (muted) next.delete(s);
                  else next.add(s);
                  return { ...m, muted: next };
                })
              }
            >
              M
            </button>
            <button
              type="button"
              className={`mustemsolo${mixer.solo === s ? " on" : ""}`}
              aria-pressed={mixer.solo === s}
              aria-label={`Solo ${STEM_LABEL[s]}`}
              onClick={() => touch((m) => ({ ...m, solo: m.solo === s ? null : s }))}
            >
              S
            </button>
            <input
              type="range"
              className="mustemlevel"
              min={0}
              max={100}
              step={5}
              value={Math.round(mixer.levels[s] * 100)}
              aria-label={`${STEM_LABEL[s]} level`}
              onChange={(e) => {
                const level = Number(e.target.value) / 100;
                touch((m) => ({ ...m, levels: { ...m.levels, [s]: level } }));
              }}
            />
            <span className="mustempct">{off ? "off" : `${Math.round(gains[s] * 100)}%`}</span>
            {urls[s] && (
              <audio
                ref={(el) => {
                  els.current[s] = el;
                }}
                src={urls[s]}
                preload="auto"
              >
                <track kind="captions" />
              </audio>
            )}
          </div>
        );
      })}
      <p className="munote">
        {ready
          ? live
            ? "You hear this mix live as it plays."
            : "Mute or turn down a stem to hear the song without it."
          : "Loading the stems…"}
      </p>
      <div className="mustemacts">
        <button type="button" className="muact" onClick={() => touch(() => FRESH_MIX)}>
          Reset
        </button>
        <button
          type="button"
          className="mubtn"
          disabled={saving || preset === "full" || silent}
          onClick={() => void save(gains)}
        >
          {saving ? "Saving…" : "Save as a new version"}
          {preset !== "full" && !silent && <small>{label}</small>}
        </button>
      </div>
      {error && (
        <p className="munote muerr" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
