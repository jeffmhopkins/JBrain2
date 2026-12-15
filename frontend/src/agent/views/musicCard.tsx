// generated_music — jerv's generate_music card (docs/mocks/music-chat-card, the owner's pick
// A "Player row", 2026-12-14): the Music launcher's own player in a chat frame. Play and a
// seekable waveform, the musical frame on one line, Loop, Download and Add to library chips,
// a Make cover chip (on demand, the Music screen's own cover path, owner 2026-12-14), and the
// prompt, seed, model and render time behind a details toggle. jerv's tracks stay out
// of the Music library until Add to library files one there (owner, 2026-12-14). Data-only slots
// {music_id, title, prompt, duration_s, bpm, keyscale, timesignature, seed, model, render_seconds,
// lyrics, language, media_type, loop_bars}:
// the bytes come from the owner-only audio route by id (invariant #9, never a model URL).
// A sung track adds the lyric check's chip and timed lyric sheet under its actions
// (screens/LyricSheet.tsx, docs/mocks/lyric-check pick A).

import { type ReactNode, useEffect, useRef, useState } from "react";
import { ApiError, type GeneratedMusicOut, api, musicFileExt } from "../../api/client";
import {
  CheckIcon,
  ChevronDownIcon,
  DownloadIcon,
  ImageIcon,
  PlusIcon,
  RepeatIcon,
} from "../../components/icons";
import { LyricCheckPanel } from "../../screens/LyricSheet";
import { tidyLyrics } from "../../screens/MusicLibrary";
import { TrackPlayerView, fmtTime, useTrackPlayer } from "../../screens/MusicPlayer";
import { replaceCover, useCoverUrl } from "../../screens/musicCover";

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
    // The name jerv gave it when the tool ran (an older card has none). The other slots are
    // written then too; whether it was added since is asked of the server (see `added` below).
    title: str(data.title),
    starred: false,
    tags: [],
    inLibrary: false,
    cover: false,
  };
}

// The downloaded file's name: from jerv's title, else the first style tag.
function fileStem(words: string): string {
  const first = words.split(",")[0]?.trim().toLowerCase() ?? "";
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
  // Whether the track has cover art, as the server says (the card's slots predate any cover).
  const [hasCover, setHasCover] = useState(false);
  const [drawing, setDrawing] = useState<"idle" | "busy">("idle");
  const [coverNote, setCoverNote] = useState<string | null>(null);
  const { audioRef } = player;
  const trackId = track?.id ?? "";
  const coverUrl = useCoverUrl({ id: trackId, cover: hasCover });
  // The track this card shows now, so a draw that finishes after a change doesn't land on it.
  const current = useRef(trackId);

  useEffect(() => {
    setAdded(null);
    setAdding("idle");
    setHasCover(false);
    setCoverNote(null);
    setDrawing("idle");
    current.current = trackId;
    if (!trackId) return;
    let stale = false;
    api.getGeneratedMusic(trackId).then(
      (t) => {
        if (stale) return;
        setAdded(t.inLibrary);
        setHasCover(t.cover);
      },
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
    a.download = `${t.title ? fileStem(t.title) : fileStem(t.prompt)}-${t.seed}${t.loopBars ? "-loop" : ""}.${musicFileExt(t.mediaType)}`;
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

  // The Music screen's cover path: the same one-render-at-a-time memory guard, refused at once
  // while anything else renders, and drawn only when asked.
  async function makeCover(t: GeneratedMusicOut): Promise<void> {
    const id = t.id;
    setDrawing("busy");
    setCoverNote(null);
    let note: string | null = null;
    let made: GeneratedMusicOut | null = null;
    try {
      made = await api.makeMusicCover(id);
      replaceCover(id);
    } catch (err) {
      note = err instanceof ApiError && err.message ? err.message : "The cover couldn't be drawn.";
    }
    if (current.current !== id) return;
    if (made) setHasCover(made.cover);
    setCoverNote(note);
    setDrawing("idle");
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
      {coverUrl && <img className="tv-music-cover" src={coverUrl} alt="Cover art" />}
      {track.title && <div className="tv-music-title">{track.title}</div>}
      <TrackPlayerView track={track} player={player} />
      <div className="tv-music-meta">
        <b>{fmtTime(track.durationS)}</b>
        {frame.map((f) => (
          <span key={f}>{f}</span>
        ))}
      </div>
      {/* One row on a phone (owner, 2026-12-15): short visible labels, the full action in the
          accessible name, and the icons only once the row has room for them. */}
      <div className="tv-music-acts fit">
        <button
          type="button"
          className={`tv-music-chip${loop ? " on" : ""}`}
          aria-pressed={loop}
          onClick={() => setLoop((v) => !v)}
        >
          <RepeatIcon size={16} /> <span>Loop</span>
        </button>
        <button
          type="button"
          className="tv-music-chip"
          aria-label={saveFailed ? "Download failed, retry" : "Download"}
          onClick={() => void download(track)}
        >
          <DownloadIcon size={16} /> <span>{saveFailed ? "Retry" : "Download"}</span>
        </button>
        {added ? (
          <output className="tv-music-chip on" aria-label="In library">
            <CheckIcon size={16} /> <span>Library</span>
          </output>
        ) : (
          <button
            type="button"
            className="tv-music-chip"
            aria-label={adding === "failed" ? "Add failed, retry" : "Add to library"}
            disabled={adding === "busy"}
            onClick={() => void addToLibrary(track)}
          >
            <PlusIcon size={16} /> <span>{adding === "failed" ? "Retry" : "Library"}</span>
          </button>
        )}
        <button
          type="button"
          className="tv-music-chip"
          aria-label={drawing === "busy" ? "Drawing…" : hasCover ? "New cover" : "Make cover"}
          disabled={drawing === "busy"}
          onClick={() => void makeCover(track)}
        >
          <ImageIcon size={16} /> <span>{drawing === "busy" ? "Drawing…" : "Cover"}</span>
        </button>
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
      <LyricCheckPanel key={track.id} track={track} player={player} />
      {coverNote && (
        <p className="tv-music-note" role="alert">
          {coverNote}
        </p>
      )}
      {open && (
        <div className="tv-music-det">
          <p>{track.prompt}</p>
          {track.lyrics && <pre className="tv-music-lyrics">{tidyLyrics(track.lyrics)}</pre>}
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
