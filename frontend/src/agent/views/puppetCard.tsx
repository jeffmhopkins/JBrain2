// jerv's puppet cards (docs/plans/PUPPETS_PLAN.md §4, DESIGN.md "`puppet_cast` and
// `puppet_draft` tool-views").
//
// `puppet_cast`: the puppets `puppets show=true` listed, one on a small stage and the rest as a
// strip; a tap switches the stage and play has the puppet say its name.
// `puppet_draft`: the drawing `generate_puppet` made, talking on play, with Keep (the tap is
// the save, through the same route the Puppets screen uses) and, while the turn is the chat's
// last, Try again, which asks jerv for another drawing as the owner's next message.
//
// The cards carry ids alone and read each puppet fresh on mount, so a card reopened after a
// draft was swept says so instead of drawing what is gone. Each stage takes a key of its own,
// because a chat can hold Tom on several cards at once and the driver finds parts by id.

import { type ReactNode, useContext, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, type Puppet, type PuppetSaid, api } from "../../api/client";
import { CheckIcon, LockIcon, PlaySolidIcon, RefreshIcon, StopIcon } from "../../components/icons";
import { PuppetStage, Thumb } from "../../puppets/PuppetStage";
import { freshKey } from "../../puppets/puppet";
import { CoderAskContext } from "../CoderAskCard";
import { claimPlayer, releasePlayer } from "./chatPlayers";
import "../../screens/puppets.css";

const strings = (v: unknown): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === "string" && x !== "") : [];

/** One puppet's voice for a card: a line said through the box and played on the chat's one
 *  shared player, its cues driving the stage. */
function useVoice() {
  const [said, setSaid] = useState<PuppetSaid | null>(null);
  const [audio, setAudio] = useState<HTMLAudioElement | null>(null);
  const [saying, setSaying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const req = useRef(0);
  const el = useRef<HTMLAudioElement | null>(null);

  const stop = () => {
    req.current += 1;
    const a = el.current;
    if (a) {
      a.pause();
      releasePlayer(a);
    }
    el.current = null;
    setAudio(null);
    setSaid(null);
    setSaying(false);
  };
  // biome-ignore lint/correctness/useExhaustiveDependencies: refs only; unmount must stop it
  useEffect(() => stop, []);

  async function say(puppet: Puppet, text: string) {
    stop();
    setError(null);
    setSaying(true);
    const mine = req.current;
    try {
      const out = await api.puppetSay(puppet.id, text);
      if (req.current !== mine) return;
      const a = new Audio(`data:${out.media_type};base64,${out.audio}`);
      a.onended = () => {
        releasePlayer(a);
        if (el.current === a) stop();
      };
      // Another card took the player: this one goes quiet and idle with it.
      a.onpause = () => {
        if (el.current === a && !a.ended) stop();
      };
      el.current = a;
      claimPlayer(a);
      setSaid(out);
      setAudio(a);
      await a.play().catch((err: unknown) => {
        // An AbortError is another card taking the player: its pause already quieted this one.
        if (el.current !== a) return;
        stop();
        if (err instanceof DOMException && err.name === "NotAllowedError") {
          setError("The phone held the sound back. Tap play again.");
        }
      });
    } catch (err) {
      if (req.current !== mine) return;
      setError(
        err instanceof ApiError && err.status === 503
          ? "The box has no voice service running right now."
          : "The puppet couldn't say that.",
      );
    } finally {
      // Not keyed to `mine`: a refused play stops this line itself, and the button must come
      // back for the retry.
      setSaying(false);
    }
  }

  return { said, audio, saying, error, say, stop };
}

function PlayButton({
  puppet,
  voice,
}: {
  puppet: Puppet;
  voice: ReturnType<typeof useVoice>;
}) {
  const talking = voice.said !== null;
  return (
    <button
      type="button"
      className="pup-ghost pup-play"
      aria-label={talking ? "Stop" : `Hear ${puppet.name}`}
      disabled={voice.saying}
      onClick={() => (talking ? voice.stop() : void voice.say(puppet, `Hi, I'm ${puppet.name}.`))}
    >
      {talking ? <StopIcon size={18} /> : <PlaySolidIcon size={18} />}
    </button>
  );
}

export function PuppetCastCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const ids = useMemo(() => strings(data.ids), [data.ids]);
  const focus = typeof data.focus === "string" ? data.focus : null;
  const [cast, setCast] = useState<Puppet[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [on, setOn] = useState<string | null>(focus);
  const voice = useVoice();
  const stageKey = useMemo(() => freshKey("c"), []);
  const stripKey = useMemo(() => freshKey("s"), []);

  useEffect(() => {
    let stale = false;
    // One puppet is read by its id, as the tool found it: the list's drafts stop at a day.
    const one = ids.length === 1 && ids[0] ? ids[0] : null;
    const read = one
      ? api.puppet(one).then(
          (p) => [p],
          (err) => {
            if (err instanceof ApiError && err.status === 404) return [];
            throw err;
          },
        )
      : api.puppets(true).then((list) => {
          const byId = new Map(list.puppets.map((p) => [p.id, p]));
          return ids.flatMap((id) => byId.get(id) ?? []);
        });
    read.then(
      (found) => !stale && setCast(found),
      () => !stale && setFailed(true),
    );
    return () => {
      stale = true;
    };
  }, [ids]);

  if (failed) return <p className="muted pup-card-note">The puppets didn't load.</p>;
  if (!cast) return <p className="muted pup-card-note">Loading the puppets…</p>;
  if (cast.length === 0) {
    return <p className="muted pup-card-note">These puppets are gone; a draft goes after a day.</p>;
  }
  const shown = cast.find((p) => p.id === on) ?? cast[0];
  if (!shown) return null;
  return (
    <section className="pup-card" aria-label="Puppets">
      <div className="pup-stage pup-card-stage">
        <PuppetStage
          puppet={shown}
          said={voice.said}
          audio={voice.audio}
          pageKey={`${stageKey}x`}
        />
      </div>
      <div className="pup-row">
        <span className="pup-name">{shown.name}</span>
        {shown.locked && (
          <span className="pup-chip">
            <LockIcon size={13} />
            Locked
          </span>
        )}
        {!shown.kept && <span className="pup-chip pup-chip-new">Draft</span>}
        <PlayButton puppet={shown} voice={voice} />
      </div>
      {voice.error && (
        <p className="pup-error" role="alert">
          {voice.error}
        </p>
      )}
      {cast.length > 1 && (
        <div className="pup-strip">
          {cast.map((p, i) => (
            <button
              key={p.id}
              type="button"
              className={`pup-th${p.id === shown.id ? " on" : ""}`}
              aria-pressed={p.id === shown.id}
              onClick={() => {
                voice.stop();
                setOn(p.id);
              }}
            >
              <Thumb puppet={p} pageKey={`${stripKey}x${i}`} />
              <span>{p.name}</span>
            </button>
          ))}
        </div>
      )}
    </section>
  );
}

export function PuppetDraftCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const id = typeof data.id === "string" ? data.id : "";
  const words = typeof data.words === "string" ? data.words : "";
  const startFrom = typeof data.start_from === "string" ? data.start_from : "";
  const ask = useContext(CoderAskContext);
  const [puppet, setPuppet] = useState<Puppet | null>(null);
  const [gone, setGone] = useState<string | null>(null);
  const [keeping, setKeeping] = useState(false);
  const [keepError, setKeepError] = useState<string | null>(null);
  const voice = useVoice();
  const stageKey = useMemo(() => freshKey("d"), []);

  useEffect(() => {
    let stale = false;
    if (!id) {
      setGone("This drawing has no id.");
      return;
    }
    api.puppet(id).then(
      (p) => !stale && setPuppet(p),
      (err) =>
        !stale &&
        setGone(
          err instanceof ApiError && err.status === 404
            ? "This drawing is gone: a draft not kept goes a day after it was drawn."
            : "The drawing didn't load.",
        ),
    );
    return () => {
      stale = true;
    };
  }, [id]);

  async function keep() {
    if (!puppet || keeping) return;
    setKeeping(true);
    setKeepError(null);
    try {
      // A change to a puppet is saved over it, the way the Puppets screen's Save does.
      setPuppet(
        await (puppet.change_of
          ? api.puppetSave(puppet.id)
          : api.puppetUpdate(puppet.id, { kept: true })),
      );
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        setGone(
          puppet.change_of
            ? "This change is gone: it was saved, thrown away or replaced by a newer one."
            : "This drawing is gone: a draft not kept goes a day after it was drawn.",
        );
      } else {
        setKeepError("It wasn't kept. Try again.");
      }
    } finally {
      setKeeping(false);
    }
  }

  if (gone) return <p className="muted pup-card-note">{gone}</p>;
  if (!puppet) return <p className="muted pup-card-note">Loading the drawing…</p>;
  const retry = ask?.live && !ask.answer && words;
  return (
    <section className="pup-card" aria-label={`New puppet: ${puppet.name}`}>
      <div className="pup-stage pup-card-stage">
        <PuppetStage puppet={puppet} said={voice.said} audio={voice.audio} pageKey={stageKey} />
      </div>
      <div className="pup-row">
        <span className="pup-name">{puppet.name}</span>
        <span className={`pup-chip${puppet.kept ? "" : " pup-chip-new"}`}>
          {puppet.kept ? "Kept" : "New"}
        </span>
        <PlayButton puppet={puppet} voice={voice} />
      </div>
      {voice.error && (
        <p className="pup-error" role="alert">
          {voice.error}
        </p>
      )}
      {keepError && (
        <p className="pup-error" role="alert">
          {keepError}
        </p>
      )}
      {(!puppet.kept || retry) && (
        <div className="pup-actions">
          {!puppet.kept && (
            <button
              type="button"
              className="pup-primary"
              disabled={keeping}
              onClick={() => void keep()}
            >
              <CheckIcon size={18} />
              Keep
            </button>
          )}
          {retry && (
            <button
              type="button"
              className="pup-ghost"
              onClick={() =>
                ask.send(
                  startFrom
                    ? `Try again: draw another puppet from "${words}", starting from ${startFrom}.`
                    : `Try again: draw another puppet from "${words}".`,
                )
              }
            >
              <RefreshIcon size={18} />
              Try again
            </button>
          )}
        </div>
      )}
    </section>
  );
}
