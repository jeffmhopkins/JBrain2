// generated_music — jerv's generate_music card (docs/mocks/music-chat-card, the owner's pick
// A "Player row", 2026-12-14): the Music launcher's own player in a chat frame. Play and a
// seekable waveform, the musical frame on one line, Loop, Download and Add to library chips,
// and the prompt, seed, model and render time behind a details toggle. jerv's tracks stay out
// of the Music library until Add to library files one there (owner, 2026-12-14). Data-only slots
// {music_id, prompt, duration_s, bpm, keyscale, timesignature, seed, model, render_seconds,
// lyrics, language, media_type, loop_bars}:
// the bytes come from the owner-only audio route by id (invariant #9, never a model URL).

import { type ReactNode, useEffect, useState } from "react";
import { type GeneratedMusicOut, api, musicFileExt } from "../../api/client";
import {
  CheckIcon,
  ChevronDownIcon,
  DownloadIcon,
  PlusIcon,
  RepeatIcon,
} from "../../components/icons";
import { TrackPlayerView, fmtTime, useTrackPlayer } from "../../screens/MusicPlayer";

// Every card in a chat has its own <audio>; starting one pauses the others, so two tracks
// never play over each other.
const playing = new Set<HTMLAudioElement>();

function trackOf(data: Record<string, unknown>): GeneratedMusicOut | null {
  const id = typeof data.music_id === "string" ? data.music_id : "";
  if (!id) return null;
  const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);
  const str = (v: unknown): string => (typeof v === "string" ? v : "");
  return {
    id,
    prompt: str(data.prompt),
    durationS: num(data.duration_s),
    bpm: num(data.bpm),
    keyscale: str(data.keyscale),
    timesignature: str(data.timesignature),
    seed: num(data.seed),
    model: str(data.model),
    renderSeconds: num(data.render_seconds),
    createdAt: "",
    lyrics: str(data.lyrics),
    language: str(data.language),
    mediaType: str(data.media_type) || "audio/mpeg",
    loopBars: typeof data.loop_bars === "number" && data.loop_bars > 0 ? data.loop_bars : null,
    // The card's slots are written when the tool ran; whether it was added since is asked of
    // the server (see `added` below).
    title: "",
    starred: false,
    tags: [],
    inLibrary: false,
    cover: false,
  };
}

// The first style tags, as the Music screen titles a track; names the downloaded file.
function fileStem(prompt: string): string {
  const first = prompt.split(",")[0]?.trim().toLowerCase() ?? "";
  return first.replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "") || "track";
}

function modelLabel(model: string): string {
  if (!model.startsWith("ace-step-1.5")) return model;
  return model.includes("xl") ? "ACE-Step 1.5 XL" : "ACE-Step 1.5";
}

function metreLabel(beats: string): string {
  return beats === "6" ? "6/8" : beats ? `${beats}/4` : "";
}

export function GeneratedMusicCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const track = trackOf(data);
  const player = useTrackPlayer();
  // A seamless loop (make_loop) is made to repeat, so its card opens with Loop on.
  const [loop, setLoop] = useState(track?.loopBars != null);
  const [open, setOpen] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  // Whether the Music library lists this track: null until the server says, and it stays null
  // if it can't (the chip still offers the add, which is safe to repeat).
  const [added, setAdded] = useState<boolean | null>(null);
  const [adding, setAdding] = useState<"idle" | "busy" | "failed">("idle");
  const { audioRef } = player;
  const trackId = track?.id ?? "";

  useEffect(() => {
    setAdded(null);
    setAdding("idle");
    if (!trackId) return;
    let stale = false;
    api.getGeneratedMusic(trackId).then(
      (t) => !stale && setAdded(t.inLibrary),
      () => undefined,
    );
    return () => {
      stale = true;
    };
  }, [trackId]);

  useEffect(() => {
    if (audioRef.current) audioRef.current.loop = loop;
  }, [audioRef, loop]);

  useEffect(() => {
    const el = audioRef.current;
    return () => {
      if (el) playing.delete(el);
    };
  }, [audioRef]);

  if (!track) return null;

  async function download(t: GeneratedMusicOut): Promise<void> {
    let url: string;
    setSaveFailed(false);
    try {
      url = await player.urlFor(t.id);
    } catch {
      setSaveFailed(true);
      return;
    }
    const a = document.createElement("a");
    a.href = url;
    a.download = `${fileStem(t.prompt)}-${t.seed}${t.loopBars ? "-loop" : ""}.${musicFileExt(t.mediaType)}`;
    a.click();
  }

  async function addToLibrary(t: GeneratedMusicOut): Promise<void> {
    setAdding("busy");
    try {
      setAdded((await api.fileGeneratedMusic(t.id, { inLibrary: true })).inLibrary);
      setAdding("idle");
    } catch {
      setAdding("failed");
    }
  }

  const frame = [
    track.loopBars ? `seamless loop · ${track.loopBars} bars` : "",
    track.bpm ? `${track.bpm} BPM` : "",
    track.keyscale,
    metreLabel(track.timesignature),
    track.lyrics ? `sung${track.language ? ` · ${track.language}` : ""}` : "",
  ].filter(Boolean);

  return (
    <div className="tv-music">
      <TrackPlayerView track={track} player={player} />
      <div className="tv-music-meta">
        <b>{fmtTime(track.durationS)}</b>
        {frame.map((f) => (
          <span key={f}>{f}</span>
        ))}
      </div>
      <div className="tv-music-acts">
        <button
          type="button"
          className={`tv-music-chip${loop ? " on" : ""}`}
          aria-pressed={loop}
          onClick={() => setLoop((v) => !v)}
        >
          <RepeatIcon size={16} /> Loop
        </button>
        <button type="button" className="tv-music-chip" onClick={() => void download(track)}>
          <DownloadIcon size={16} /> {saveFailed ? "Download failed, retry" : "Download"}
        </button>
        {added ? (
          <output className="tv-music-chip on">
            <CheckIcon size={16} /> In library
          </output>
        ) : (
          <button
            type="button"
            className="tv-music-chip"
            disabled={adding === "busy"}
            onClick={() => void addToLibrary(track)}
          >
            <PlusIcon size={16} /> {adding === "failed" ? "Add failed, retry" : "Add to library"}
          </button>
        )}
        <span className="tv-music-sp" />
        <button
          type="button"
          className={`tv-music-more${open ? " open" : ""}`}
          aria-expanded={open}
          aria-label={open ? "Hide details" : "Show details"}
          onClick={() => setOpen((v) => !v)}
        >
          <ChevronDownIcon size={18} />
        </button>
      </div>
      {open && (
        <div className="tv-music-det">
          <p>{track.prompt}</p>
          {track.lyrics && <pre className="tv-music-lyrics">{track.lyrics}</pre>}
          <div className="tv-music-meta">
            <span>seed {track.seed}</span>
            <span>{modelLabel(track.model)}</span>
            {track.renderSeconds > 0 && (
              <span>rendered in {Math.round(track.renderSeconds)} s</span>
            )}
          </div>
        </div>
      )}
      <audio
        ref={audioRef}
        preload="none"
        hidden
        {...player.audioHandlers}
        onPlay={(e) => {
          for (const other of playing) if (other !== e.currentTarget) other.pause();
          playing.add(e.currentTarget);
          player.audioHandlers.onPlay();
        }}
        onPause={(e) => {
          playing.delete(e.currentTarget);
          player.audioHandlers.onPause();
        }}
      />
    </div>
  );
}
