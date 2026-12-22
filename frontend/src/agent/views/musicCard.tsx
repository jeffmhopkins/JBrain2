// generated_music — jerv's generate_music card. Since the owner's pick G (2026-12-15) it is a
// slim strip: play (wearing the cover once there is one), the title with the length, tempo and
// the lyric check's badge, and a ⋯ that opens a sheet of everything else: Song page (the Music
// screen's full page, in the library or not), Loop, Download, Add to library (jerv's tracks stay out of the Music library until then), Make cover, the lyric
// check's sheet and the prompt, frame, seed, model and render time. Under the strip the
// seekable waveform, and for a sung track a three-line lyric window that rolls with the song
// (pick G2). The earlier player-row card is mock A of docs/mocks/music-chat-card.
// Data-only slots {music_id, title, prompt, duration_s, bpm, keyscale, timesignature, seed,
// model, render_seconds, lyrics, language, media_type, loop_bars, finish}:
// the bytes come from the owner-only audio route by id (invariant #9, never a model URL).

import { type ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ApiError,
  type GeneratedMusicOut,
  type MusicRenderStatus,
  api,
  musicFileExt,
} from "../../api/client";
import { Sheet } from "../../components/Sheet";
import {
  AlertTriangleIcon,
  CheckIcon,
  DownloadIcon,
  ImageIcon,
  MoreIcon,
  MusicIcon,
  PlusIcon,
  RepeatIcon,
} from "../../components/icons";
import { OverlayRootContext } from "../../components/overlayRoot";
import { canOpenSongPage, openSongPage } from "../../musicSongNav";
import {
  LyricCheckPanel,
  LyricWindow,
  counts,
  useLyricCheck,
  wantsLyricCheck,
} from "../../screens/LyricSheet";
import { tidyLyrics } from "../../screens/MusicLibrary";
import { TrackPlayButton, TrackWave, fmtTime, useTrackPlayer } from "../../screens/MusicPlayer";
import { replaceCover, useCoverUrl } from "../../screens/musicCover";
import { claimPlayer, releasePlayer } from "./chatPlayers";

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
    finish: typeof data.finish === "string" ? data.finish : null,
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

export const MUSIC_POLL_MS = 2000;
// A blip is not a failure: the render runs on the box regardless. Only a run of misses means
// the render is gone (the box restarted under it), and then the card says so.
const MAX_POLL_FAILURES = 5;

export function GeneratedMusicCard({ data }: { data: Record<string, unknown> }): ReactNode {
  // A track jerv started in the background arrives as its render; the card follows it and
  // becomes the player with the stored track's slots once it lands.
  if (data.status === "rendering") return <MusicRenderCard data={data} />;
  return <MusicPlayerCard data={data} />;
}

function MusicRenderCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const id = typeof data.music_id === "string" ? data.music_id : "";
  const [status, setStatus] = useState<MusicRenderStatus | null>(null);
  const [lost, setLost] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [stopNote, setStopNote] = useState<string | null>(null);
  const ended = status !== null && status.state !== "rendering";

  useEffect(() => {
    if (!id || ended || lost) return;
    let stale = false;
    let misses = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = (): void => {
      api.getMusicRender(id).then(
        (s) => {
          if (stale) return;
          misses = 0;
          setStatus(s);
          if (s.state === "rendering") timer = setTimeout(poll, MUSIC_POLL_MS);
        },
        (err: unknown) => {
          if (stale) return;
          misses += 1;
          // A 404 is the box saying it has no such render: no use asking again.
          if ((err instanceof ApiError && err.status === 404) || misses >= MAX_POLL_FAILURES) {
            setLost(true);
            return;
          }
          timer = setTimeout(poll, MUSIC_POLL_MS);
        },
      );
    };
    poll();
    return () => {
      stale = true;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [id, ended, lost]);

  if (status?.state === "done" && status.track) return <MusicPlayerCard data={status.track} />;

  const title = (typeof data.title === "string" && data.title) || firstTag(data.prompt) || "Track";
  const step = status?.done ?? 0;
  const total = status?.total ?? 0;
  const stageTotal = status?.stage_total ?? 0;
  // A stage with its own count (the planner's tokens, the decode) drives the bar; otherwise
  // the steps do, and before either the bar runs indeterminate.
  const barTotal = stageTotal > 0 ? stageTotal : total;
  const barDone = stageTotal > 0 ? (status?.stage_done ?? 0) : step;
  const pct = barTotal > 0 ? Math.min(100, Math.round((barDone / barTotal) * 100)) : 0;
  const where = lost
    ? "This render didn't finish (the box may have restarted)"
    : status?.state === "stopped"
      ? "Stopped before it finished"
      : status?.state === "failed"
        ? status.error || "The render failed."
        : renderStage(status);
  const running = !lost && (status === null || status.state === "rendering");
  // Until the first answer the card can't tell a live render from one that ended long ago.
  const known = status !== null;

  const stop = (): void => {
    setStopping(true);
    setStopNote(null);
    api.stopMusicRender(id).then(
      (r) => {
        setStopping(false);
        if (!r.stopped) setStopNote("It had already finished, so it was kept.");
        api.getMusicRender(id).then(setStatus, () => undefined);
      },
      () => {
        setStopping(false);
        setStopNote("Couldn't stop it. Try again.");
      },
    );
  };

  // The look is the compose tracker's (MusicComposeStatus), which this card takes over once
  // the tool has returned and the render runs on its own.
  return (
    <div className="tv-music tv-music-live">
      <div className="tv-music-title">{title}</div>
      {running && (
        <>
          {/* biome-ignore lint/a11y/useFocusableInteractive: a progressbar is a live status
              region, not a focus target. */}
          <div
            className={`tv-task-bar${barTotal > 0 ? "" : " is-indeterminate"}`}
            role="progressbar"
            aria-label="Composing"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={barTotal > 0 ? pct : undefined}
          >
            <div className="tv-task-fill" style={barTotal > 0 ? { width: `${pct}%` } : undefined} />
          </div>
          <output className="tv-music-meta" aria-live="polite">
            <b>{stopping ? "Stopping…" : where}</b>
          </output>
          {known && !stopping && (
            <div className="tv-music-acts">
              <button type="button" className="tv-music-chip" onClick={stop}>
                <span className="fb-genprev-sq" aria-hidden="true" /> Stop
              </button>
            </div>
          )}
        </>
      )}
      {!running && (
        <p className="tv-music-note" role="alert">
          {where}
        </p>
      )}
      {stopNote && (
        <p className="tv-music-note" role="alert">
          {stopNote}
        </p>
      )}
    </div>
  );
}

/** Where a running render stands: its stage and that stage's count, or the steps, or for a
 *  stage with no count (a load, ComfyUI starting) how long it has been at it. */
export function renderStage(status: MusicRenderStatus | null): string {
  if (status === null) return "Starting";
  const label = status.label;
  if (status.stage_total > 0) {
    const pct = Math.min(100, Math.round((status.stage_done / status.stage_total) * 100));
    return `${label} · ${pct}%`;
  }
  if (status.total === 100) return `${label || "Composing"} · ${status.done}% done`;
  if (status.total > 0) return `${label || "Composing"} · step ${status.done} of ${status.total}`;
  let said = label || "Starting";
  if (status.load_gb > 0)
    said += ` · ${status.loaded_gb.toFixed(1)} of ${Math.round(status.load_gb)} GB`;
  return status.stage_s >= 5 ? `${said} · ${span(status.stage_s)}` : said;
}

function span(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m > 0 ? `${m}m ${String(s).padStart(2, "0")}s` : `${s}s`;
}

function firstTag(prompt: unknown): string {
  return typeof prompt === "string" ? (prompt.split(",")[0]?.trim() ?? "") : "";
}

function MusicPlayerCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const track = trackOf(data);
  const player = useTrackPlayer();
  // A seamless loop (make_loop) is made to repeat, so its card opens with Loop on.
  const [loop, setLoop] = useState(track?.loopBars != null);
  // The ⋯ sheet: shut, open, or opened from the lyric window (its lyric sheet starts open).
  const [sheet, setSheet] = useState<"shut" | "open" | "lyrics">("shut");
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
  const lyric = useLyricCheck(trackId, track !== null && wantsLyricCheck(track));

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
      if (el) releasePlayer(el);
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

  const mine = player.now.id === track.id;
  const length = (mine ? player.now.duration : null) ?? track.durationS;
  const time =
    mine && player.now.t > 0
      ? `${fmtTime(player.now.t)} / ${fmtTime(length)}`
      : fmtTime(track.durationS);
  const frame = [
    track.keyscale,
    metreLabel(track.timesignature),
    track.lyrics ? `sung${track.language ? ` · ${track.language}` : ""}` : "",
  ].filter(Boolean);
  const { check } = lyric;
  const lines = check?.state === "done" ? (check.lines ?? []) : [];
  const tally = counts(lines);
  const close = (): void => setSheet("shut");
  // An older card carries no name: its first style tag stands in, as in the download's name.
  const name = track.title || track.prompt.split(",")[0]?.trim() || "Track";

  let badge: ReactNode = null;
  if (check?.state === "running") {
    badge = (
      <output className="tv-music-badge">
        <span className="lyc-spin" aria-hidden="true" /> Checking
      </output>
    );
  } else if (check?.state === "failed") {
    badge = <output className="tv-music-badge dim">Not checked</output>;
  } else if (lines.length) {
    badge = (
      <output
        className={`tv-music-badge${tally.skipped ? " warn" : ""}`}
        aria-label={`Lyrics ${tally.percent}% sung${tally.skipped ? `, ${tally.skipped} skipped` : ""}`}
      >
        {tally.skipped ? <AlertTriangleIcon size={12} /> : <CheckIcon size={12} />}
        {tally.percent}%
      </output>
    );
  }

  return (
    <div className="tv-music">
      <div className="tv-music-strip">
        <TrackPlayButton track={track} player={player} coverUrl={coverUrl} />
        <div className="tv-music-head">
          <div className="tv-music-title">{name}</div>
          <div className="tv-music-meta">
            {track.loopBars ? <span>seamless loop · {track.loopBars} bars</span> : null}
            <b>{time}</b>
            {track.finish === "truncated" ? (
              <span title="YuE2 ran out of length before its plan did; it plays as it is">
                ended early
              </span>
            ) : null}
            {track.bpm > 0 && <span>{track.bpm} BPM</span>}
            {badge}
          </div>
        </div>
        <button
          type="button"
          className="tv-music-more"
          aria-haspopup="dialog"
          aria-label="Track actions"
          onClick={() => setSheet("open")}
        >
          <MoreIcon size={20} />
        </button>
      </div>
      <TrackWave track={track} player={player} times={false} />
      <LyricWindow track={track} player={player} lines={lines} onOpen={() => setSheet("lyrics")} />
      {coverNote && sheet === "shut" && (
        <p className="tv-music-note" role="alert">
          {coverNote}
        </p>
      )}
      {sheet !== "shut" &&
        createPortal(
          // Already out of the chat, on the body: it keeps its place there.
          <OverlayRootContext.Provider value={null}>
            <Sheet title={name} onClose={close}>
              <div className="tv-music-rows">
                {canOpenSongPage() && (
                  <button
                    type="button"
                    className="tv-music-act"
                    onClick={() => {
                      close();
                      openSongPage(track.id);
                    }}
                  >
                    <MusicIcon size={20} /> <span>Song page</span>
                  </button>
                )}
                <button
                  type="button"
                  className={`tv-music-act${loop ? " on" : ""}`}
                  aria-label="Loop"
                  aria-pressed={loop}
                  onClick={() => setLoop((v) => !v)}
                >
                  <RepeatIcon size={20} /> <span>Loop</span>
                  <small>{loop ? "On" : "Off"}</small>
                </button>
                <button type="button" className="tv-music-act" onClick={() => void download(track)}>
                  <DownloadIcon size={20} />{" "}
                  <span>{saveFailed ? "Download failed, retry" : "Download"}</span>
                </button>
                {added ? (
                  <output className="tv-music-act on">
                    <CheckIcon size={20} /> <span>In library</span>
                  </output>
                ) : (
                  <button
                    type="button"
                    className="tv-music-act"
                    disabled={adding === "busy"}
                    onClick={() => void addToLibrary(track)}
                  >
                    <PlusIcon size={20} />{" "}
                    <span>{adding === "failed" ? "Add failed, retry" : "Add to library"}</span>
                  </button>
                )}
                <button
                  type="button"
                  className="tv-music-act"
                  disabled={drawing === "busy"}
                  onClick={() => void makeCover(track)}
                >
                  <ImageIcon size={20} />{" "}
                  <span>
                    {drawing === "busy" ? "Drawing…" : hasCover ? "New cover" : "Make cover"}
                  </span>
                </button>
                {coverNote && (
                  <p className="tv-music-note" role="alert">
                    {coverNote}
                  </p>
                )}
              </div>
              <LyricCheckPanel
                key={track.id}
                track={track}
                player={player}
                lyric={lyric}
                startOpen={sheet === "lyrics"}
              />
              <div className="tv-music-det">
                <p>{track.prompt}</p>
                {/* The timed sheet above already lists a checked song's words. */}
                {track.lyrics && !lines.length && (
                  <pre className="tv-music-lyrics">{tidyLyrics(track.lyrics)}</pre>
                )}
                <div className="tv-music-meta">
                  {frame.map((f) => (
                    <span key={f}>{f}</span>
                  ))}
                  <span>seed {track.seed}</span>
                  <span>{modelLabel(track.model)}</span>
                  {track.renderSeconds > 0 && (
                    <span>rendered in {Math.round(track.renderSeconds)} s</span>
                  )}
                </div>
              </div>
            </Sheet>
          </OverlayRootContext.Provider>,
          document.body,
        )}
      <audio
        ref={audioRef}
        preload="none"
        hidden
        {...player.audioHandlers}
        onPlay={(e) => {
          claimPlayer(e.currentTarget);
          player.audioHandlers.onPlay();
        }}
        onPause={(e) => {
          releasePlayer(e.currentTarget);
          player.audioHandlers.onPause();
        }}
      />
    </div>
  );
}
