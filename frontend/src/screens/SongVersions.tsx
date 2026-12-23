// The song page's Versions and Export tabs (YUE2_MUSIC_PLAN Y6, the owner's pick A of
// docs/mocks/music-reimagined/). Versions lists every take linked to this song through what
// it was made from, with an A/B switch that keeps the playhead, so two takes are compared bar
// for bar, and Keep for the better one. Export hands the score over as MIDI, ABC or a printed
// sheet (save as PDF from the print dialog), and the audio as MP3 or WAV, all made on the
// device: the box is asked for nothing new.

import { type ReactNode, useEffect, useMemo, useState } from "react";
import { type GeneratedMusicOut, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { StarIcon } from "../components/icons";
import { trackName } from "./MusicLibrary";
import { TrackPlayButton, type TrackPlayer, fmtTime } from "./MusicPlayer";

export interface Version {
  track: GeneratedMusicOut;
  /** "v1" for the oldest, in the order they were made. */
  tag: string;
  /** What this take is: "Original", "New take", "Part redone · 0:42–1:10", "Loop · 8 bars",
   * "Mix · no drums". */
  what: string;
  /** The version it was made from, when that one is still stored. */
  from: string | null;
  /** How many links from the oldest version, for the list's indent. */
  depth: number;
}

function changes(t: GeneratedMusicOut, src: GeneratedMusicOut): string {
  const parts: string[] = [];
  if (t.prompt.trim() !== src.prompt.trim()) parts.push("style");
  if (t.lyrics.trim() !== src.lyrics.trim()) parts.push("words");
  if (parts.length > 0) {
    const said = parts.join(" and ");
    return `${said[0]?.toUpperCase()}${said.slice(1)} changed`;
  }
  if (t.seed !== src.seed) return "New take";
  return t.hasScore ? "Score edited" : "Rendered again";
}

/** A stems mix (Y5) renders nothing, so it took no time; its title carries the mix's words,
 * "Hull Lights (no drums)", or is them, "Karaoke". */
function mixLabel(t: GeneratedMusicOut): string {
  const said = /\(([^)]+)\)\s*$/.exec(t.title)?.[1] ?? t.title.trim().toLowerCase();
  return said ? `Mix · ${said}` : "Mix";
}

/** Each version's tag, what it is and what it came from. A version whose source was deleted
 * reads as an original, the way the server roots its family there. */
export function describeVersions(list: GeneratedMusicOut[]): Version[] {
  const byId = new Map(list.map((t, i) => [t.id, { t, tag: `v${i + 1}` }]));
  const depth = new Map<string, number>();
  for (const t of list) {
    const src = t.sourceId ? byId.get(t.sourceId) : undefined;
    depth.set(t.id, src ? (depth.get(src.t.id) ?? 0) + 1 : 0);
  }
  return list.map((t, i) => {
    const src = t.sourceId ? byId.get(t.sourceId) : undefined;
    let what = "Original";
    if (t.loopBars != null) what = `Loop · ${t.loopBars} bars`;
    else if (src && t.renderSeconds === 0) what = mixLabel(t);
    else if (src && t.windowStartS != null && t.windowEndS != null)
      what = `Part redone · ${fmtTime(t.windowStartS)}–${fmtTime(t.windowEndS)}`;
    else if (src) what = changes(t, src.t);
    return {
      track: t,
      tag: `v${i + 1}`,
      what,
      from: src ? src.tag : null,
      depth: depth.get(t.id) ?? 0,
    };
  });
}

export function VersionsTab({
  track,
  player,
  onOpen,
  onFiled,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  /** Open a version's own page. */
  onOpen: (t: GeneratedMusicOut) => void;
  onFiled: (t: GeneratedMusicOut) => void;
}): ReactNode {
  const [list, setList] = useState<GeneratedMusicOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [otherId, setOtherId] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.getMusicVersions(track.id).then(
      (rows) => live && setList(rows),
      () => live && setError("The versions didn't load."),
    );
    return () => {
      live = false;
    };
  }, [track.id]);
  const versions = useMemo(() => describeVersions(list ?? []), [list]);
  if (error) return <p className="munote">{error}</p>;
  if (list === null) return <p className="munote">Loading the versions…</p>;
  if (versions.length < 2)
    return (
      <p className="munote">
        This is the only version. A re-render, a part redone or a loop of it lists here, with an A/B
        switch to compare them.
      </p>
    );
  const a = versions.find((v) => v.track.id === track.id);
  const b = versions.find((v) => v.track.id === otherId);
  const pair = a && b ? { a, b, heard: player.now.id === b.track.id ? b : a } : null;

  function pick(v: Version): void {
    setNote(null);
    setOtherId(v.track.id === track.id ? null : v.track.id);
    // Fetched now so the first switch to it is instant.
    if (v.track.id !== track.id) void player.urlFor(v.track.id).catch(() => {});
  }

  function hear(v: Version, pairIds: string[]): void {
    if (player.now.id === v.track.id) return;
    // Only a take of this pair hands over its place; anything else starts the take afresh.
    if (player.now.id === null || !pairIds.includes(player.now.id)) player.toggle(v.track);
    else player.swap(v.track, player.now.t);
  }

  async function keep(v: Version): Promise<void> {
    setNote(null);
    try {
      const patch = { starred: true, ...(v.track.inLibrary ? {} : { inLibrary: true }) };
      const kept = await api.fileGeneratedMusic(v.track.id, patch);
      setList((prev) => (prev ?? []).map((t) => (t.id === kept.id ? kept : t)));
      onFiled(kept);
      setNote(`${v.tag} is starred${v.track.inLibrary ? "" : " and in your songs"}.`);
    } catch {
      setNote("That didn't save.");
    }
  }

  return (
    <div className="muversions">
      {pair && (
        <section className="muab" aria-label="Compare two versions">
          {/* repick: the picked take is not always playing, and a tap on it starts it. */}
          <PickOne
            label="Version to hear"
            className="mupick"
            repick
            options={[pair.a, pair.b].map((v, i) => ({
              key: v.track.id,
              label: (
                <>
                  <b>{i === 0 ? "A" : "B"}</b> {v.tag} · {v.what}
                </>
              ),
            }))}
            value={pair.heard.track.id}
            onPick={(id) => {
              const v = id === pair.a.track.id ? pair.a : pair.b;
              hear(v, [pair.a.track.id, pair.b.track.id]);
            }}
          />
          <div className="muabrow">
            <TrackPlayButton track={pair.heard.track} player={player} />
            <span className="munote">
              {player.now.id ? fmtTime(player.now.t) : "0:00"} · the switch keeps your place
            </span>
          </div>
          <div className="muabacts">
            <button type="button" className="muact" onClick={() => void keep(pair.heard)}>
              <StarIcon size={15} filled={pair.heard.track.starred} /> Keep {pair.heard.tag}
            </button>
            {pair.heard.track.id !== track.id && (
              <button type="button" className="muact" onClick={() => onOpen(pair.heard.track)}>
                Open {pair.heard.tag}
              </button>
            )}
          </div>
          {note && (
            <p className="munote" aria-live="polite">
              {note}
            </p>
          )}
        </section>
      )}
      <ol className="muversionlist" aria-label="Versions of this song">
        {versions.map((v) => {
          const mine = v.track.id === track.id;
          const picked = v.track.id === otherId;
          return (
            <li key={v.track.id} style={{ paddingLeft: `${Math.min(v.depth, 4) * 14}px` }}>
              <button
                type="button"
                className={`muversion${mine ? " mine" : ""}${picked ? " on" : ""}`}
                aria-current={mine ? "true" : undefined}
                aria-pressed={mine ? undefined : picked}
                onClick={() => pick(v)}
              >
                <span className="muvtag">{v.tag}</span>
                <span className="muvwhat">
                  {v.what}
                  {v.track.starred && <StarIcon size={12} filled />}
                  <small>
                    {v.from ? `from ${v.from} · ` : ""}
                    {fmtTime(v.track.durationS)} · {new Date(v.track.createdAt).toLocaleString()}
                    {mine ? " · this page" : ""}
                  </small>
                </span>
                {!mine && <span className="muvab">{picked ? "B" : "Compare"}</span>}
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

/** A file name for a track's exports: its name and seed, the same stem as Download's. */
export function songFileStem(t: GeneratedMusicOut): string {
  const stem = trackName(t).split(" · ")[0]?.toLowerCase().replace(/\W+/g, "-") || "track";
  return `${stem.replace(/^-+|-+$/g, "") || "track"}-${t.seed}`;
}

function save(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

type AbcMidi = {
  synth: { getMidiFile: (abc: string, opts: object) => Uint8Array[] };
  renderAbc: (el: HTMLElement, abc: string, opts: object) => unknown;
};

async function abcjs(): Promise<AbcMidi> {
  const mod = await import("abcjs");
  return ((mod as { default?: AbcMidi }).default ?? mod) as AbcMidi;
}

/** The score as a standard MIDI file, written by abcjs on the device. */
export async function midiOf(score: string): Promise<Blob> {
  const files = (await abcjs()).synth.getMidiFile(score, { midiOutputType: "binary" });
  const first = files[0];
  if (!first || first.length === 0) throw new Error("no tune in the score");
  return new Blob([new Uint8Array(first)], { type: "audio/midi" });
}

/** 16-bit PCM WAV of decoded audio, interleaved. */
export function wavOf(audio: AudioBuffer): ArrayBuffer {
  const channels = audio.numberOfChannels;
  const frames = audio.length;
  const bytes = 44 + frames * channels * 2;
  const view = new DataView(new ArrayBuffer(bytes));
  const ascii = (at: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(at + i, s.charCodeAt(i));
  };
  ascii(0, "RIFF");
  view.setUint32(4, bytes - 8, true);
  ascii(8, "WAVE");
  ascii(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, channels, true);
  view.setUint32(24, audio.sampleRate, true);
  view.setUint32(28, audio.sampleRate * channels * 2, true);
  view.setUint16(32, channels * 2, true);
  view.setUint16(34, 16, true);
  ascii(36, "data");
  view.setUint32(40, frames * channels * 2, true);
  const data = Array.from({ length: channels }, (_, c) => audio.getChannelData(c));
  let at = 44;
  for (let i = 0; i < frames; i++) {
    for (const ch of data) {
      const v = Math.max(-1, Math.min(1, ch[i] ?? 0));
      view.setInt16(at, v < 0 ? v * 0x8000 : v * 0x7fff, true);
      at += 2;
    }
  }
  return view.buffer;
}

/** Print the score as notation on its own: everything else on the page is hidden for the
 * print, and the print dialog's Save as PDF makes the PDF. */
async function printScore(score: string, title: string): Promise<void> {
  const lib = await abcjs();
  // A browser that skipped afterprint last time (a cancelled dialog, an iOS home-screen app)
  // left its sheet behind.
  for (const old of document.querySelectorAll(".muprintsheet")) old.remove();
  const sheet = document.createElement("div");
  sheet.className = "muprintsheet";
  const head = document.createElement("h1");
  head.textContent = title;
  const notes = document.createElement("div");
  sheet.append(head, notes);
  document.body.append(sheet);
  lib.renderAbc(notes, score, { staffwidth: 680 });
  document.body.classList.add("muprinting");
  const done = () => {
    document.body.classList.remove("muprinting");
    sheet.remove();
    window.removeEventListener("afterprint", done);
  };
  window.addEventListener("afterprint", done);
  window.print();
}

export function ExportTab({
  track,
  player,
  onDownload,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  /** The MP3 (or a loop's FLAC) as stored: the page's own Download. */
  onDownload: (t: GeneratedMusicOut) => void;
}): ReactNode {
  const [busy, setBusy] = useState<"" | "midi" | "abc" | "print" | "wav">("");
  const [error, setError] = useState<string | null>(null);
  const stem = songFileStem(track);

  async function run(kind: typeof busy, work: () => Promise<void>, failed: string) {
    setBusy(kind);
    setError(null);
    try {
      await work();
    } catch {
      setError(failed);
    } finally {
      setBusy("");
    }
  }

  const score = () => api.getMusicScore(track.id);
  return (
    <div className="muexport">
      {track.hasScore && (
        <>
          <div className="musheet-label">score</div>
          <div className="muacts mugrid">
            <button
              type="button"
              className="muact"
              disabled={busy !== ""}
              onClick={() =>
                void run(
                  "midi",
                  async () => save(await midiOf(await score()), `${stem}.mid`),
                  "The MIDI file couldn't be made from this score.",
                )
              }
            >
              {busy === "midi" ? "Writing…" : "MIDI"}
            </button>
            <button
              type="button"
              className="muact"
              disabled={busy !== ""}
              onClick={() =>
                void run(
                  "print",
                  async () => printScore(await score(), trackName(track)),
                  "The notation couldn't be printed.",
                )
              }
            >
              Print or PDF
            </button>
            <button
              type="button"
              className="muact"
              disabled={busy !== ""}
              onClick={() =>
                void run(
                  "abc",
                  async () =>
                    save(new Blob([await score()], { type: "text/vnd.abc" }), `${stem}.abc`),
                  "The score didn't load.",
                )
              }
            >
              ABC text
            </button>
          </div>
          <p className="munote">
            MIDI is the score's notes and chords, not the singing. For a PDF, pick Save as PDF in
            the print dialog.
          </p>
        </>
      )}
      <div className="musheet-label">audio</div>
      <div className="muacts mugrid">
        <button type="button" className="muact" onClick={() => onDownload(track)}>
          {track.mediaType === "audio/flac" ? "FLAC" : "MP3"}
        </button>
        <button
          type="button"
          className="muact"
          disabled={busy !== ""}
          onClick={() =>
            void run(
              "wav",
              async () => {
                const url = await player.urlFor(track.id);
                const raw = await (await fetch(url)).arrayBuffer();
                const ctx = new AudioContext();
                try {
                  const wav = wavOf(await ctx.decodeAudioData(raw));
                  save(new Blob([wav], { type: "audio/wav" }), `${stem}.wav`);
                } finally {
                  void ctx.close();
                }
              },
              "This device couldn't decode the track to WAV.",
            )
          }
        >
          {busy === "wav" ? "Making WAV…" : "WAV"}
        </button>
      </div>
      {error && (
        <p className="muerr" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
