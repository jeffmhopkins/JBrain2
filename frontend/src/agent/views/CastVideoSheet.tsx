// The video card's Cast button (owner 2026-12-28: "I want a cast button on these video
// renders too"): the Cast screen's own "Cast to" pick, then the render goes to each TV picked
// at its own quality (`POST /api/cast/video`). Nothing is picked to start, since a TV in a
// bedroom must never light up by default; the box re-checks each TV as it casts and never
// goes over something on screen, so the answer says how each took it.
import { type ReactNode, useEffect, useState } from "react";
import { ApiError, type CastSendResult, type CastTv, api } from "../../api/client";
import { landed, resultTitle, tvWords } from "../../cast";
import { Sheet } from "../../components/Sheet";
import { CheckIcon, MonitorIcon } from "../../components/icons";
import "../../screens/cast.css";

const REFUSALS: Record<string, string> = {
  no_tvs: "Pick at least one TV.",
  not_ready: "It's still rendering.",
  not_found: "That video is gone.",
  bad_video: "That video can't be sent to a TV.",
  too_big: "That video is over the 2 GB a TV takes.",
};

/** The words for how a cast went, or why it didn't. */
export function castVideoWords(out: CastSendResult): { text: string; bad: boolean } {
  if ("sent" in out) {
    return { text: resultTitle(out.sent), bad: landed(out.sent) === 0 };
  }
  return {
    text: REFUSALS[out.refused.reason] ?? `The box said no (${out.refused.reason}).`,
    bad: true,
  };
}

export function CastVideoSheet({
  videoId,
  title,
  onDone,
  loadTvs = api.castTvs,
  cast = api.castVideo,
}: {
  videoId: string;
  title: string;
  /** The answer to show on the card, or null when the sheet was closed without casting. */
  onDone: (words: { text: string; bad: boolean } | null) => void;
  loadTvs?: typeof api.castTvs;
  cast?: typeof api.castVideo;
}): ReactNode {
  const [tvs, setTvs] = useState<CastTv[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [sending, setSending] = useState(false);

  useEffect(() => {
    let stale = false;
    loadTvs()
      .then((out) => {
        if (!stale) setTvs(out.tvs);
      })
      .catch((e) => {
        if (stale) return;
        setTvs([]);
        setProblem(
          e instanceof ApiError && (e.status === 502 || e.status === 503)
            ? "The box can't reach its TV finder right now."
            : "Couldn't read the TVs.",
        );
      });
    return () => {
      stale = true;
    };
  }, [loadTvs]);

  const targets = (tvs ?? []).filter((t) => picked.has(t.id));

  function toggle(id: string) {
    setPicked((p) => {
      const next = new Set(p);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function send() {
    setSending(true);
    setProblem(null);
    try {
      const out = await cast(
        videoId,
        targets.map((t) => t.id),
      );
      // A refusal keeps the sheet open to pick again; a cast closes it with how each TV took it.
      if ("sent" in out) onDone(castVideoWords(out));
      else setProblem(castVideoWords(out).text);
    } catch (e) {
      setProblem(
        e instanceof ApiError && (e.status === 502 || e.status === 503)
          ? "The box can't reach the TVs right now."
          : "That didn't send. Try again.",
      );
    } finally {
      setSending(false);
    }
  }

  const go = sending
    ? "Sending…"
    : targets.length === 1
      ? `Cast to ${targets[0]?.name}`
      : targets.length > 1
        ? `Cast to ${targets.length} TVs`
        : "Pick a TV";

  return (
    <Sheet title={`Cast ${title || "this video"}`} onClose={() => onDone(null)}>
      {tvs === null ? (
        <p className="cast-note">Finding the TVs…</p>
      ) : tvs.length === 0 ? (
        <p className="cast-note">{problem ?? "No TVs found on the house network."}</p>
      ) : (
        <fieldset className="cast-card cast-choices" aria-label="TVs">
          {tvs.map((tv) => {
            const w = tvWords(tv);
            const on = picked.has(tv.id);
            return (
              <button
                key={tv.id}
                type="button"
                className={`cast-tv cast-choice${on ? " on" : ""}${tv.castable ? "" : " busy"}`}
                aria-pressed={on}
                onClick={() => toggle(tv.id)}
              >
                <span className="cast-tv-ic" aria-hidden="true">
                  <MonitorIcon size={20} />
                </span>
                <span className="cast-tv-meta">
                  <span className="cast-tv-name">{tv.name}</span>
                  <span className="cast-tv-sub">
                    <span className={`cast-dot cast-${w.tone}`} aria-hidden="true" /> {w.label}
                  </span>
                </span>
                <span className="cast-check" aria-hidden="true">
                  {on && <CheckIcon size={20} />}
                </span>
              </button>
            );
          })}
        </fieldset>
      )}
      {tvs !== null && tvs.length > 0 && (
        <button
          type="button"
          className="cast-primary"
          disabled={sending || targets.length === 0}
          onClick={() => void send()}
        >
          {go}
        </button>
      )}
      {tvs !== null && tvs.length > 0 && problem && (
        <p className="cast-note" role="alert">
          {problem}
        </p>
      )}
    </Sheet>
  );
}
