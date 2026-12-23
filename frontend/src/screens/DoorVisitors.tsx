// The Cameras screen's Visitors tab (docs/plans/DOOR_TALK_PLAN.md A4, mock screen 5): each
// conversation at a door, newest first, with its summary, the recording and the transcript. The
// box keeps them for the camera's history days; background listening keeps nothing.

import { useEffect, useRef, useState } from "react";
import { ApiError, type DoorTalk, api } from "../api/client";
import { clock, dayLabel } from "../cameras";
import { PlayIcon } from "../components/icons";
import { lineText, speaker, talkFacts } from "../doorTalk";
import "./doorTalk.css";

const PAGE = 50;

export function DoorVisitors({
  onOpenLive,
}: {
  /** A conversation still running opens the door's live view. */
  onOpenLive: (cameraId: string) => void;
}) {
  const [talks, setTalks] = useState<DoorTalk[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api
      .doorTalks({ limit: PAGE })
      .then((rows) => alive && setTalks(rows))
      .catch((e) => {
        if (!alive) return;
        setTalks([]);
        setProblem(e instanceof ApiError ? e.message : String(e));
      });
    return () => {
      alive = false;
    };
  }, []);

  if (talks === null) return <p className="cam-empty">Loading…</p>;
  if (problem) {
    return (
      <div className="cam-banner bad">
        <div className="cam-banner-t">Couldn't load the visitors</div>
        <p>{problem}</p>
      </div>
    );
  }
  if (!talks.length) {
    return (
      <p className="cam-empty">
        No one has talked at a door yet. When jerv or you answer someone, the conversation shows up
        here.
      </p>
    );
  }
  return (
    <>
      {talks.map((t) => (
        <Visit key={t.id} talk={t} onOpenLive={onOpenLive} />
      ))}
      <p className="door-callout">
        Recordings and transcripts are kept for the camera's history days, then deleted. Background
        listening keeps nothing.
      </p>
    </>
  );
}

function Visit({ talk, onOpenLive }: { talk: DoorTalk; onOpenLive: (cameraId: string) => void }) {
  const [open, setOpen] = useState(false);
  const [audio, setAudio] = useState<string | null>(null);
  const [audioError, setAudioError] = useState<string | null>(null);
  // A recording that lands after the row has gone is let go of, not kept.
  const gone = useRef(false);
  useEffect(
    () => () => {
      gone.current = true;
    },
    [],
  );

  useEffect(
    () => () => {
      if (audio) URL.revokeObjectURL(audio);
    },
    [audio],
  );

  async function play() {
    if (audio) return;
    try {
      const blob = await api.doorTalkAudio(talk.id);
      if (!gone.current) setAudio(URL.createObjectURL(blob));
    } catch (e) {
      setAudioError(e instanceof ApiError && e.status === 404 ? "No recording kept" : String(e));
    }
  }

  const when = (iso: string) => `${dayLabel(iso)} ${clock(iso)}`;
  return (
    <section className="cam-card door-visit">
      <div className="door-visit-head">
        <span>
          <b>{talk.camera_name}</b> · {talk.summary || (talk.live ? "Talking now" : "No words")}
        </span>
        <span className="cam-faint">{talkFacts(talk, when)}</span>
      </div>
      <div className="door-visit-acts">
        {talk.live ? (
          <button type="button" className="cam-btn pri" onClick={() => onOpenLive(talk.camera_id)}>
            Open the live view
          </button>
        ) : (
          talk.audio_s !== null && (
            <button
              type="button"
              className="cam-btn"
              disabled={!!audio}
              onClick={() => void play()}
            >
              <PlayIcon size={16} />
              Play
            </button>
          )
        )}
        {talk.lines.length > 0 && (
          <button
            type="button"
            className="cam-btn"
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
          >
            {open ? "Hide transcript" : "Transcript"}
          </button>
        )}
      </div>
      {audio && (
        // biome-ignore lint/a11y/useMediaCaption: the transcript is the caption, one tap away
        <audio src={audio} controls autoPlay />
      )}
      {audioError && <p className="cam-faint door-visit-acts">{audioError}</p>}
      {open && (
        <div className="door-say">
          {talk.lines.map((l, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: a finished, append-only transcript
            <div key={i} className={`door-line ${l.who}`}>
              <div className="door-who">{speaker(l.who)}</div>
              <div className="door-bubble">{lineText(l)}</div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
