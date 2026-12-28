// The drive-mode read-aloud player for a deep-research report (owner-chosen variant C2,
// docs/mocks/research-drive-play/compare-c.html). The report is meant to be played in the
// car, so every control is a large, distinct target: an amber round play/pause, steel
// square "Prev story" / "Next story" buttons as tall as it, and a progress bar split into
// one segment per story (tap a segment to jump there). Shared by the chat card and the
// Research Library's report screen. The cast button beside Play sends the brief to a TV
// (`briefingCast.ts`); while it is up there, the same controls are that TV's remote.

import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { type CastTv, api } from "../api/client";
import { CastIcon } from "../components/icons";
import { type BriefingCastControls, storyAt, useBriefingCast } from "./briefingCast";
import { reportSections } from "./reportSections";
import type { ReadAloudProgress } from "./useReadAloud";

/** The read-aloud capability a report player needs: the keyed play/pause every turn uses,
 * plus story-by-story playback and its progress. */
export interface ReportReadAloud {
  playing: string | null;
  onToggle: (key: string, markdown: string) => void;
  playSections: (key: string, sections: string[], start: number, resume?: boolean) => void;
  progress: ReadAloudProgress | null;
}

// Within this long of a story's start, "Prev story" goes to the previous story; past it,
// it restarts the current one — the usual media-player convention.
const RESTART_AFTER_MS = 4000;

const fmtMin = (seconds: number): string => `~${Math.max(1, Math.ceil(seconds / 60))} min`;

export function ReportPlayer({
  playKey,
  reportMd,
  readAloud,
  title = "",
}: {
  playKey: string;
  reportMd: string;
  readAloud: ReportReadAloud;
  /** The report's question: the TV's top line when it is cast. */
  title?: string;
}): ReactNode {
  const sections = useMemo(() => reportSections(reportMd), [reportMd]);
  const mds = useMemo(() => sections.map((s) => s.md), [sections]);
  const isPlaying = readAloud.playing === playKey;
  const pos = readAloud.progress?.key === playKey ? readAloud.progress : null;
  const last = sections.length - 1;
  const cur = Math.min(pos?.section ?? 0, Math.max(0, last));
  const finished = !isPlaying && pos !== null && pos.section >= last && pos.fraction >= 1;
  // The player stays open while paused mid-report; Stop (or the end of the brief) folds it
  // back to the single Play button. A key that's playing always shows the player, so a
  // remounted card picks its run back up; a paused run left behind starts folded.
  const [stopped, setStopped] = useState(!isPlaying);
  const open = isPlaying || (pos !== null && !finished && !stopped);

  // When the current story began speaking — re-stamped on every story change (so `cur` is
  // the trigger even though the body doesn't read it) and on a fresh play, but not on a
  // resume, so "Prev story" after resuming mid-story still restarts it.
  const storyStart = useRef(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: cur is the re-stamp trigger
  useEffect(() => {
    storyStart.current = Date.now();
  }, [cur]);
  const tv = useBriefingCast(playKey);
  const [picking, setPicking] = useState(false);

  if (!sections.length) return null;

  if (tv.cast) return <TvRemote tv={tv} />;
  if (picking) {
    return (
      <TvPicker
        onCancel={() => setPicking(false)}
        onPick={(t) => {
          setPicking(false);
          // One voice at a time: the brief moves to the TV.
          if (isPlaying) readAloud.onToggle(playKey, "");
          void tv.start(t.id, t.name, reportMd, title);
        }}
      />
    );
  }

  const total = sections.reduce((a, s) => a + s.seconds, 0);
  const play = (from: number): void => {
    setStopped(false);
    storyStart.current = Date.now();
    readAloud.playSections(playKey, mds, Math.max(0, Math.min(last, from)));
  };
  const resume = (): void => readAloud.playSections(playKey, mds, cur, true);
  const pause = (): void => readAloud.onToggle(playKey, "");

  const castButton = (
    <button
      type="button"
      className="rp-cast"
      onClick={() => setPicking(true)}
      aria-label="Play on a TV"
      title="Play on a TV"
    >
      <CastIcon size={22} />
    </button>
  );

  if (!open) {
    return (
      <div className="rp-idle-row">
        <button type="button" className="rp-idle" onClick={() => play(0)}>
          <PlayIcon />
          <span>Play brief · {fmtMin(total)}</span>
        </button>
        {castButton}
      </div>
    );
  }

  const fraction = pos?.fraction ?? 0;
  const left =
    sections.slice(cur + 1).reduce((a, s) => a + s.seconds, 0) +
    (1 - fraction) * (sections[cur]?.seconds ?? 0);
  const storyTitle = sections[cur]?.title || "Intro";

  return (
    <section className="rp" aria-label="Report player">
      <div className="rp-head">
        <div className="rp-now">
          Story {cur + 1} of {sections.length}
          {isPlaying ? "" : " · paused"}
        </div>
        {castButton}
      </div>
      <div className="rp-title">{storyTitle}</div>
      <div className="rp-segs">
        {sections.map((s, k) => (
          <button
            type="button"
            // biome-ignore lint/suspicious/noArrayIndexKey: stories are positional
            key={k}
            className={`rp-seg${k === cur ? " cur" : ""}`}
            style={{ flexGrow: s.seconds }}
            onClick={() => play(k)}
            aria-label={`Play story ${k + 1}: ${s.title || "Intro"}`}
          >
            <i style={{ width: `${(k < cur ? 1 : k === cur ? fraction : 0) * 100}%` }} />
          </button>
        ))}
      </div>
      <div className="rp-meta">
        <span>{fmtMin(left)} left</span>
        <span>{fmtMin(total)}</span>
      </div>
      <div className="rp-ctrls">
        <button
          type="button"
          className="rp-skip"
          onClick={() => {
            const restart = isPlaying && Date.now() - storyStart.current > RESTART_AFTER_MS;
            play(restart || cur === 0 ? cur : cur - 1);
          }}
        >
          <PrevIcon />
          <span>Prev story</span>
        </button>
        <button
          type="button"
          className="rp-pp"
          onClick={() => (isPlaying ? pause() : resume())}
          aria-label={isPlaying ? "Pause" : "Play"}
        >
          {isPlaying ? <PauseIcon /> : <PlayIcon />}
        </button>
        <button
          type="button"
          className="rp-skip"
          disabled={cur >= last}
          onClick={() => play(cur + 1)}
        >
          <NextIcon />
          <span>Next story</span>
        </button>
      </div>
      <button
        type="button"
        className="rp-stop"
        onClick={() => {
          if (isPlaying) pause();
          setStopped(true);
        }}
      >
        Stop
      </button>
    </section>
  );
}

const STATE_WORDS: Record<string, string> = {
  idle: "On, nothing playing",
  standby: "Off · casting turns it on",
  busy: "In use",
  unknown: "Can't be reached",
};

/** The house's TVs to send the brief to: a TV showing something is never interrupted. */
function TvPicker({
  onPick,
  onCancel,
}: {
  onPick: (tv: CastTv) => void;
  onCancel: () => void;
}): ReactNode {
  const [tvs, setTvs] = useState<CastTv[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    api
      .castTvs()
      .then((r) => live && setTvs(r.tvs))
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, []);
  return (
    <section className="rp rp-pick" aria-label="Play on a TV">
      <div className="rp-now">Play on a TV</div>
      {failed && <div className="rp-note">The TVs can't be reached right now.</div>}
      {!failed && tvs === null && <div className="rp-note">Looking for TVs…</div>}
      {tvs?.length === 0 && <div className="rp-note">No TVs found on the network.</div>}
      {tvs && tvs.length > 0 && (
        <ul className="rp-tvs">
          {tvs.map((t) => {
            const ok = t.state === "idle" || t.state === "standby";
            return (
              <li key={t.id}>
                <button type="button" className="rp-tv" disabled={!ok} onClick={() => onPick(t)}>
                  <CastIcon size={18} />
                  <span className="rp-tv-name">{t.name}</span>
                  <span className="rp-tv-state">
                    {t.state === "busy" && t.why ? `In use · ${t.why}` : STATE_WORDS[t.state]}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
      <button type="button" className="rp-stop" onClick={onCancel}>
        Cancel
      </button>
    </section>
  );
}

/** The player as the TV's remote: getting it ready while the box reads it through, then
 *  the same big controls, moving the TV. */
function TvRemote({ tv }: { tv: BriefingCastControls }): ReactNode {
  const cast = tv.cast;
  if (!cast) return null;
  const job = cast.job;
  if (cast.error) {
    return (
      <section className="rp" aria-label="Report player">
        <div className="rp-now">Not playing on {cast.tvName}</div>
        <div className="rp-note">Couldn't play it there: {cast.error}.</div>
        <button type="button" className="rp-stop" onClick={tv.dismiss}>
          OK
        </button>
      </section>
    );
  }
  if (!job || job.state !== "cast") {
    const total = job?.total ?? 0;
    const done = job?.done ?? 0;
    const step =
      !job || job.state === "speaking"
        ? total
          ? `Reading story ${Math.min(done + 1, total)} of ${total} aloud`
          : "Starting"
        : job.state === "making"
          ? "Making the video"
          : "Sending it to the TV";
    return (
      <section className="rp" aria-label="Report player">
        <div className="rp-now">Getting it ready for {cast.tvName}</div>
        <div className="rp-title">{step}…</div>
        <div className="rp-segs" aria-hidden="true">
          <span className="rp-seg">
            <i style={{ width: `${total ? (done / total) * 100 : 0}%` }} />
          </span>
        </div>
        <div className="rp-note">It starts on the TV in a few minutes; you can leave this.</div>
        <button type="button" className="rp-stop" onClick={tv.stop}>
          Cancel
        </button>
      </section>
    );
  }
  const chapters = job.chapters;
  const last = chapters.length - 1;
  const cur = storyAt(chapters, cast.position);
  const start = chapters[cur] ?? 0;
  const end = chapters[cur + 1] ?? job.seconds;
  const fraction =
    end > start ? Math.max(0, Math.min(1, (cast.position - start) / (end - start))) : 0;
  const lengths = chapters.map((c, k) => (chapters[k + 1] ?? job.seconds) - c);
  const left = Math.max(0, job.seconds - cast.position);
  return (
    <section className="rp" aria-label="Report player">
      <div className="rp-head">
        <div className="rp-now">
          Story {cur + 1} of {chapters.length} · on {cast.tvName}
          {cast.playing ? "" : " · paused"}
        </div>
        <span className="rp-cast on" aria-hidden="true">
          <CastIcon size={22} />
        </span>
      </div>
      <div className="rp-title">{job.titles[cur] || "Intro"}</div>
      <div className="rp-segs">
        {lengths.map((n, k) => (
          <button
            type="button"
            // biome-ignore lint/suspicious/noArrayIndexKey: stories are positional
            key={k}
            className={`rp-seg${k === cur ? " cur" : ""}`}
            style={{ flexGrow: Math.max(1, n) }}
            onClick={() => tv.story(k)}
            aria-label={`Play story ${k + 1}: ${job.titles[k] || "Intro"}`}
          >
            <i style={{ width: `${(k < cur ? 1 : k === cur ? fraction : 0) * 100}%` }} />
          </button>
        ))}
      </div>
      <div className="rp-meta">
        <span>{fmtMin(left)} left</span>
        <span>{fmtMin(job.seconds)}</span>
      </div>
      <div className="rp-ctrls">
        <button
          type="button"
          className="rp-skip"
          onClick={() => {
            const restart = cast.position - start > RESTART_AFTER_MS / 1000;
            tv.story(restart || cur === 0 ? cur : cur - 1);
          }}
        >
          <PrevIcon />
          <span>Prev story</span>
        </button>
        <button
          type="button"
          className="rp-pp"
          onClick={() => (cast.playing ? tv.pause() : tv.resume())}
          aria-label={cast.playing ? "Pause" : "Play"}
        >
          {cast.playing ? <PauseIcon /> : <PlayIcon />}
        </button>
        <button
          type="button"
          className="rp-skip"
          disabled={cur >= last}
          onClick={() => tv.story(cur + 1)}
        >
          <NextIcon />
          <span>Next story</span>
        </button>
      </div>
      <button type="button" className="rp-stop" onClick={tv.stop}>
        Stop on the TV
      </button>
    </section>
  );
}

function PlayIcon(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M8 5v14l11-7z" />
    </svg>
  );
}
function PauseIcon(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <rect x="6" y="5" width="4" height="14" rx="1" />
      <rect x="14" y="5" width="4" height="14" rx="1" />
    </svg>
  );
}
function PrevIcon(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M11 6 3 12l8 6zM21 6l-8 6 8 6z" />
    </svg>
  );
}
function NextIcon(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="m3 6 8 6-8 6zM13 6l8 6-8 6z" />
    </svg>
  );
}
