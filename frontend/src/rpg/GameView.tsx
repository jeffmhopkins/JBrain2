// The play screen (docs/mocks/rpg/c-director.html, the director's view): every seat in a strip
// with its stress and the spotlight ringed, the clocks, then the table's transcript. An AI-only
// game plays while the owner watches, with Pause and Take a seat; a seat he holds gets the main
// chat's composer and, when it rolls, the dice sheet. Every number on screen is the engine's.

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  type RpgChoice,
  type RpgEntry,
  type RpgGame,
  type RpgPending,
  type RpgPersona,
  type RpgPicture,
  type RpgPictures,
  type RpgRollEntry,
  type RpgSeat,
  type RpgSeatLink,
  type RpgTalkTo,
  type RpgThinking,
  type TravellerRollEntry,
  api,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import { FadeIn, useFreshFrom } from "../components/FadeIn";
import { PickOne } from "../components/PickOne";
import { Sheet } from "../components/Sheet";
import { CheckIcon, ImageIcon, SpeakerIcon } from "../components/icons";
import { easeIntoView } from "../footFollow";
import { useForeground } from "../visibility";
import { CastSheet } from "./CastSheet";
import { DiceSheet } from "./DiceSheet";
import { MOVE_MODES, RpgComposer } from "./RpgComposer";
import { RpgContextMeter, RpgContextSheet } from "./RpgContext";
import { RulesInfo } from "./RulesInfo";
import { SeatCharacter } from "./SeatCharacter";
import { ShareSeatSheet } from "./ShareSeatSheet";
import { VoicesSheet } from "./VoicesSheet";
import { ClockChip, Dots, Face, errorText } from "./bits";
import { OUTCOME_TONE, OUTCOME_WORD, faceTone } from "./dice";
import {
  crewSeats,
  gameBadge,
  gmSeat,
  ownerPending,
  ownerSeat,
  personaName,
  pickPending,
  playsOn,
  seatLine,
  seatName,
  speaker,
  thinkingSeat,
  title,
} from "./game";
import { rollReading, stakesReading } from "./rules";
import { GameShopSheet } from "./traveller/Gear";
import { ShipSheet, WorldsSheet, travellerShip } from "./traveller/ShipWorld";
import { SpaceTracker } from "./traveller/SpaceFight";
import {
  CombatTracker,
  type Terms,
  TravellerMoveCard,
  TravellerPendingCard,
  TravellerRollCard,
  gamePack,
  isTraveller,
  termsFallback,
  travellerChangeText,
  useTerms,
} from "./traveller/TravellerPlay";
import { PLAY_CHECK_RULE } from "./traveller/coach";
import { useTableVoice } from "./useTableVoice";

// A persona turn takes seconds to tens of seconds on the box; this keeps the table live
// without re-reading the whole transcript (each poll asks only for the tail).
const POLL_MS = 2500;

export function GameView({ id, onClose }: { id: number; onClose: () => void }) {
  useBackLayer(onClose);
  const [game, setGame] = useState<RpgGame | null>(null);
  const [entries, setEntries] = useState<RpgEntry[]>([]);
  const freshFrom = useFreshFrom(entries.length);
  const [personas, setPersonas] = useState<RpgPersona[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [seatsOpen, setSeatsOpen] = useState(false);
  // A seat whose character the owner tapped in the strip, its sheet open over the game.
  const [peek, setPeek] = useState<string | null>(null);
  // Each character's uploaded portrait, by id: the seats show it in place of the initial.
  const [faces, setFaces] = useState<Map<number, string | null>>(new Map());
  useEffect(() => {
    api
      .rpgCharacters()
      .then((all) => setFaces(new Map(all.map((c) => [c.id, c.portrait_url]))))
      .catch(() => {});
  }, []);
  const face = (s: RpgSeat | undefined) =>
    s?.character_id === undefined ? null : (faces.get(s.character_id) ?? null);
  // Who the owner's table talk is for; it stays as he left it between lines.
  const [talkTo, setTalkTo] = useState<RpgTalkTo>("everyone");
  const [sharing, setSharing] = useState<string | null>(null);
  // The game's seat links, read while a guest holds a seat, so a seat whose link has run out
  // (expired, or its turns spent) can be taken back from the table itself.
  const [seatLinks, setSeatLinks] = useState<RpgSeatLink[]>([]);
  // The roll the player asked to open. The dice never open on their own: they covered the
  // narration and the check before he had read what he was rolling for (owner, 2026-12-10).
  const [asked, setAsked] = useState<string | null>(null);
  const foreground = useForeground();
  // The dice sheet, held by its own state rather than by the pending: the last pick clears the
  // pending on the server, and a poll landing in the outcome's hold must not unmount it.
  const [rolling, setRolling] = useState<PickPending | null>(null);
  // The last die's outcome is on screen: nothing may swap or close the sheet until it ends.
  const holding = useRef(false);
  // An action's refusal, kept apart from read errors so the next poll does not wipe it.
  const [actError, setActError] = useState("");
  // Questions to the DM and their answers. They are never in the game, so they live only
  // here, for as long as the screen is open, each after the line it was asked under.
  const [asides, setAsides] = useState<Aside[]>([]);
  // Whether thinking is shown, and each call's level: the context sheet reads and sets them.
  const [thinkingCfg, setThinkingCfg] = useState<RpgThinking | null>(null);
  const [ctxOpen, setCtxOpen] = useState(false);
  // The game's scene pictures, read beside the game: they live apart from its transcript, so
  // a picture that lands a minute after its line still finds it.
  const [pics, setPics] = useState<RpgPictures | null>(null);
  const [picError, setPicError] = useState("");
  const loadPics = useCallback(async () => {
    try {
      const p = await api.rpgPictures(id);
      if (live.current) setPics(p);
    } catch {
      // Unread: the game plays on without its pictures until the next poll.
    }
  }, [id]);
  useEffect(() => {
    let stale = false;
    api
      .rpgThinking()
      .then((t) => {
        if (!stale) setThinkingCfg(t);
      })
      .catch(() => {
        // Unread: thinking stays hidden and the sheet's controls wait on a reopen.
      });
    return () => {
      stale = true;
    };
  }, []);
  const [asking, setAsking] = useState(false);
  // Its own error: a move's refusal and a question's must not clear each other.
  const [askError, setAskError] = useState("");
  const askSeq = useRef(0);
  const finished = useRef(new Set<string>());
  const count = useRef(0);
  const live = useRef(true);
  const streamEnd = useRef<HTMLDivElement>(null);
  // Reads run one at a time: two tails asked for from the same count would append the same
  // lines twice, and a late answer would put an older state back.
  const chain = useRef<Promise<void>>(Promise.resolve());
  const queued = useRef(0);

  const fetchOnce = useCallback(
    async (full: boolean) => {
      try {
        const g = await api.rpgGame(
          id,
          full || count.current === 0 ? undefined : count.current - 1,
        );
        if (!live.current) return;
        const tail = g.transcript ?? [];
        if (full || count.current === 0) {
          count.current = tail.length;
          setEntries(tail);
        } else if (tail.length) {
          count.current += tail.length;
          setEntries((prev) => [...prev, ...tail]);
        }
        setGame(g);
        setError("");
      } catch (e) {
        if (live.current) setError(errorText(e));
      }
    },
    [id],
  );

  const load = useCallback(
    (full = false): Promise<void> => {
      queued.current += 1;
      const next = chain.current
        .then(() => fetchOnce(full))
        .finally(() => {
          queued.current -= 1;
        });
      chain.current = next;
      return next;
    },
    [fetchOnce],
  );

  useEffect(() => {
    live.current = true;
    count.current = 0;
    void load(true);
    api
      .rpgPersonas()
      .then((p) => live.current && setPersonas(p))
      .catch(() => {});
    return () => {
      live.current = false;
    };
  }, [load]);

  useEffect(() => {
    void loadPics();
  }, [loadPics]);

  const active = game !== null && game.status !== "done" && game.status !== "paused";
  useEffect(() => {
    if (!foreground || !active) return;
    // A poll skips while a read is already queued: that read brings the same news.
    const t = setInterval(() => {
      if (queued.current === 0) void load();
    }, POLL_MS);
    return () => clearInterval(t);
  }, [foreground, active, load]);
  // A picture still painting is waited on even in a paused game: it lands all the same.
  const painting = Boolean(pics?.painting || pics?.pictures.some((p) => p.status === "painting"));
  useEffect(() => {
    if (!foreground || !(active || painting)) return;
    const t = setInterval(() => void loadPics(), POLL_MS);
    return () => clearInterval(t);
  }, [foreground, active, painting, loadPics]);

  const pickNow = game ? pickPending(game) : null;
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new pick is a new id; polls re-create the object
  useEffect(() => {
    if (holding.current) return;
    // The pick went away without the dice (handed back, ended or paused elsewhere).
    if (!pickNow) {
      setRolling(null);
      return;
    }
    if (asked !== pickNow.id || finished.current.has(pickNow.id)) return;
    setRolling((r) => (r?.id === pickNow.id ? r : pickNow));
  }, [pickNow?.id, asked, rolling?.id]);

  const guestKey = (game?.state.seats ?? [])
    .filter((s) => s.kind === "guest")
    .map((s) => s.seat)
    .join(",");
  const pendingId = game?.state.pending?.id ?? "";
  // Re-read as each decision passes: that is when a guest's turn is spent.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the pending id marks a passed turn
  useEffect(() => {
    if (!guestKey) {
      setSeatLinks([]);
      return;
    }
    api
      .rpgSeatLinks(id)
      .then((l) => live.current && setSeatLinks(l))
      .catch(() => {});
  }, [id, guestKey, pendingId]);

  // The box creates a game in setup and nothing plays until it is started: opening one starts
  // it, once. A start that fails says why, and the header's Start tries again.
  const startTried = useRef(false);
  useEffect(() => {
    if (game?.status !== "setup" || startTried.current) return;
    startTried.current = true;
    void act(() => api.rpgLifecycle(id, "start"));
  }, [game?.status, id]);

  // Keep the newest line in view as the table plays.
  // biome-ignore lint/correctness/useExhaustiveDependencies: scroll when a line lands
  useEffect(() => {
    // Eased down to the new line rather than jumped (footFollow.ts).
    easeIntoView(streamEnd.current);
  }, [entries.length, asides]);

  const terms = useTerms(game);
  const taken = useMemo(() => takenBack(entries), [entries]);
  // "Picture this" sits under the GM's newest words still standing, once.
  const lastGm = useMemo(() => {
    for (let i = entries.length - 1; i >= 0; i--) {
      const e = entries[i];
      if (e?.t === "narration" && e.seat === "gm" && !taken.has(i)) return i;
    }
    return -1;
  }, [entries, taken]);

  const tv = useTableVoice(id, entries.length, lastGm);
  const [voicesOpen, setVoicesOpen] = useState(false);
  const [castOpen, setCastOpen] = useState(false);

  async function askPicture() {
    setPicError("");
    try {
      const made = await api.rpgAskPicture(id);
      setPics((p) => (p ? { ...p, painting: true, pictures: [...p.pictures, made] } : p));
    } catch (e) {
      setPicError(errorText(e));
    }
  }

  async function switchPictures(on: boolean) {
    setPicError("");
    try {
      const now = await api.rpgSetPictures(id, on);
      setPics((p) => (p ? { ...p, on: now } : p));
    } catch (e) {
      setPicError(errorText(e));
    }
  }

  // Never through act(): a question takes no turn and changes nothing, so there is nothing to
  // reload, and the table's own buttons stay live while the DM answers. The box clears at once
  // (the aside already shows the question), so an answer landing tens of seconds later can't
  // wipe a move typed since, nor leave the question in the box to be sent as a move.
  function ask(text: string): Promise<boolean> {
    const key = ++askSeq.current;
    const question = text.trim();
    setAsking(true);
    setAskError("");
    setAsides((prev) => [...prev, { key, at: entries.length, question, answer: null }]);
    api
      .rpgAsk(id, question)
      .then(({ answer, retracted, thinking: thought }) => {
        if (!live.current) return;
        setAsides((prev) =>
          prev.map((a) => (a.key === key ? { ...a, answer, thinking: thought || undefined } : a)),
        );
        // The DM took its last words back and is saying its turn again: the table moved.
        if (retracted) void load();
      })
      .catch((e: unknown) => {
        if (!live.current) return;
        setAsides((prev) => prev.filter((a) => a.key !== key));
        setAskError(`“${question}” wasn't answered: ${errorText(e)}`);
      })
      .finally(() => {
        if (live.current) setAsking(false);
      });
    return Promise.resolve(true);
  }

  async function act(fn: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setActError("");
    try {
      await fn();
      await load();
      return true;
    } catch (e) {
      setActError(errorText(e));
      await load();
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (!game) {
    return (
      <main className="screen-body rpg-screen">
        {error ? <p className="rpg-msg bad">{error}</p> : <p className="rpg-empty">Loading…</p>}
      </main>
    );
  }

  const badge = gameBadge(game, personas);
  const mine = ownerSeat(game);
  const pending = ownerPending(game);
  const thinking = thinkingSeat(game);
  const dm = seatName(gmSeat(game), personas) || "The DM";
  const seats = [gmSeat(game), ...crewSeats(game)].filter((s) => s !== undefined);
  const spot = game.state.spotlight?.seat;
  // By what is pending, not the spotlight, which stays on a guest after it has moved.
  const pendingSeat = game.state.seats.find((s) => s.seat === game.state.pending?.seat);
  const guestTurn = game.status !== "done" && pendingSeat?.kind === "guest" ? pendingSeat : null;
  const stranded = game.status === "done" ? [] : strandedGuests(game, seatLinks);
  const pick = rolling;
  const pickSeat = pick ? game.state.seats.find((s) => s.seat === pick.seat) : undefined;

  const lifecycle =
    game.status === "setup" ? "start" : game.status === "paused" ? "resume" : "pause";
  // Pause and the seats: a bar under an AI-only table, and in the header while the owner
  // plays, so his composer keeps the bottom of the screen as it does in the chat.
  const controls = (
    <>
      {game.status !== "done" && (
        <button
          type="button"
          className={`rpg-btn${mine ? " sm" : ""}`}
          disabled={busy}
          onClick={() => void act(() => api.rpgLifecycle(game.id, lifecycle))}
        >
          {lifecycle === "start" ? "Start" : lifecycle === "resume" ? "Resume" : "Pause"}
        </button>
      )}
      {pics && (
        <button
          type="button"
          className={`rpg-btn rpg-pic-switch${pics.on ? " on" : ""}${mine ? " sm" : ""}`}
          aria-pressed={pics.on}
          aria-label="Scene pictures"
          title={
            pics.available
              ? pics.on
                ? "The GM paints new scenes and big moments. Tap to turn off."
                : "Pictures are off. Tap to have the GM paint new scenes and big moments."
              : "This box can't paint yet: download the image model in Settings → Images."
          }
          onClick={() => void switchPictures(!pics.on)}
        >
          <ImageIcon size={16} />
          {pics.on ? "On" : "Off"}
        </button>
      )}
      {tv.available && (
        <button
          type="button"
          className={`rpg-btn rpg-pic-switch rpg-voice-switch${tv.on ? " on" : ""}${mine ? " sm" : ""}`}
          aria-pressed={tv.on}
          aria-label="Voice"
          title={
            tv.on
              ? tv.needsTap
                ? "Voice is on. Tap to let this device play it; tap again after to turn it off."
                : "Vesper and the table read each new line aloud. Tap to turn off."
              : "Voice is off. Tap to hear the table read aloud."
          }
          onClick={tv.tap}
        >
          <SpeakerIcon size={16} />
          <span className="rpg-voice-who">
            {tv.on ? (tv.needsTap ? "Tap" : (tv.speaking ?? "On")) : "Off"}
          </span>
        </button>
      )}
      <button
        type="button"
        className={`rpg-btn pri${mine ? " sm" : ""}`}
        onClick={() => setSeatsOpen(true)}
      >
        {mine ? "Seats" : "Take a seat"}
      </button>
    </>
  );

  return (
    <main className="screen-body rpg-screen rpg-game">
      <header className="rpg-head">
        <span className="rpg-head-t">{game.title}</span>
        {game.state.queued && <span className="rpg-dot amber" aria-hidden="true" />}
        <span className={`rpg-badge ${badge.tone}`}>{badge.text}</span>
        {mine && controls}
      </header>

      <div className="rpg-seats" aria-label="Seats">
        {seats.map((s) => (
          <SeatChip
            key={s.seat}
            seat={s}
            name={seatName(s, personas)}
            src={face(s)}
            spot={s.seat === spot}
            onOpen={s.sheet ? () => setPeek(s.seat) : undefined}
          />
        ))}
        <span className="rpg-strip-info">
          <RulesInfo topic={isTraveller(game) ? "travellerSeats" : "seats"} />
        </span>
      </div>

      {game.state.clocks.length > 0 && (
        <div className="rpg-clocks" aria-label="Clocks">
          {game.state.clocks.map((c) => (
            <ClockChip key={c.id} name={c.name} filled={c.filled} segments={c.segments} />
          ))}
          <span className="rpg-strip-info">
            <RulesInfo topic="clocks" />
          </span>
        </div>
      )}

      {isTraveller(game) && (
        <TravellerShipStrip
          game={game}
          personas={personas}
          terms={terms}
          pack={gamePack(game)}
          onShopped={() => void load()}
        />
      )}

      <div className="rpg-stream">
        <div className="rpg-lines" role="log">
          {asides
            .filter((a) => a.at === 0)
            .map((a) => (
              <AsideLine key={a.key} aside={a} dm={dm} />
            ))}
          {entries.map((e, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the transcript is append-only, so an index is a line's identity
            <Fragment key={i}>
              <FadeIn fresh={i >= freshFrom}>
                <Line
                  entry={e}
                  game={game}
                  personas={personas}
                  terms={terms}
                  taken={taken.has(i)}
                  showThinking={thinkingCfg?.show ?? false}
                />
              </FadeIn>
              {pics?.pictures
                // A picture of words the DM took back is not the story any more.
                .filter((p) => p.at === i && !taken.has(i))
                .map((p) => (
                  <ScenePicture key={`pic-${p.id}`} picture={p} />
                ))}
              {i === lastGm &&
                pics?.available &&
                game.status !== "done" &&
                // A failed picture leaves the ask, so the owner can try again.
                !pics.pictures.some((p) => p.at >= i && p.status !== "failed") && (
                  <button
                    type="button"
                    className="rpg-pic-ask"
                    disabled={painting}
                    onClick={() => void askPicture()}
                  >
                    <ImageIcon size={14} />
                    {painting ? "Painting a picture…" : "Picture this"}
                  </button>
                )}
              {asides
                .filter((a) => a.at === i + 1)
                .map((a) => (
                  <AsideLine key={a.key} aside={a} dm={dm} />
                ))}
            </Fragment>
          ))}
        </div>
        {thinking && (
          <div className="rpg-pc rpg-thinking">
            <span className="rpg-who">{seatName(thinking, personas)} · thinking</span>
          </div>
        )}
        {guestTurn && !stranded.some((g) => g.seat.seat === guestTurn.seat) && (
          <div className="rpg-pc rpg-thinking">
            <span className="rpg-who">{seatName(guestTurn, personas)} · the guest's turn</span>
          </div>
        )}
        {stranded.map(({ seat: s, link, why }) => (
          <div key={s.seat} className="rpg-pc rpg-thinking">
            <span className="rpg-who">
              {seatName(s, personas)} · the guest's link {why}
            </span>
            <button
              type="button"
              className="rpg-btn sm"
              disabled={busy}
              onClick={() =>
                void act(() =>
                  link ? api.rpgRevokeSeatLink(link.link_id) : api.rpgTakeSeat(game.id, s.seat),
                )
              }
            >
              Take back
            </button>
          </div>
        ))}
        {isTraveller(game) && <CombatTracker game={game} personas={personas} terms={terms} />}
        {isTraveller(game) && <SpaceTracker game={game} personas={personas} terms={terms} />}
        {pending && (
          <PendingCard
            key={pending.id}
            game={game}
            pending={pending}
            busy={busy}
            personas={personas}
            terms={terms}
            onChoose={(choice) => {
              // Rolling is asking for the dice: the sheet opens on the pick that follows.
              setAsked(pending.id);
              return act(() => api.rpgRollChoose(game.id, pending.id, choice));
            }}
            onHelp={(help) => act(() => api.rpgHelp(game.id, pending.id, help))}
            // Re-read first: picks made before the swipe move the board on.
            onReopenDice={() => void load().then(() => setAsked(pending.id))}
          />
        )}
        {askError && <p className="rpg-msg bad">{askError}</p>}
        {picError && <p className="rpg-msg bad">{picError}</p>}
        {tv.error && <p className="rpg-msg bad">{tv.error}</p>}
        {(actError || error) && <p className="rpg-msg bad">{actError || error}</p>}
        <div ref={streamEnd} />
      </div>

      {mine ? (
        <RpgComposer
          modes={MOVE_MODES}
          foot={<RpgContextMeter game={game} open={ctxOpen} onOpen={() => setCtxOpen(true)} />}
          extra={(mode) =>
            mode === "table" ? <TalkTo to={talkTo} onTo={setTalkTo} dm={dm} /> : null
          }
          enabled={(mode) =>
            mode === "ask"
              ? !asking
              : mode === "table"
                ? Boolean(pending) && game.status !== "paused"
                : pending?.type === "move" && game.status !== "paused"
          }
          busy={(mode) => mode !== "ask" && busy}
          waiting={(mode) =>
            mode === "ask"
              ? `${dm} is answering…`
              : game.status === "paused"
                ? "The game is paused."
                : game.status === "setup"
                  ? "The game hasn't started. Press Start."
                  : mode === "table" && !pending
                    ? "Table talk opens while the game waits on you."
                    : pending
                      ? "Answer the card above first."
                      : "The table is playing…"
          }
          onSend={(mode, text) =>
            mode === "ask"
              ? ask(text)
              : mode === "table"
                ? act(() => api.rpgTalk(game.id, text.trim(), talkTo))
                : pending?.type === "move"
                  ? act(() => api.rpgMove(game.id, pending.id, text.trim()))
                  : Promise.resolve(false)
          }
        />
      ) : null}
      {!mine && (
        <div className="rpg-bar">
          <RpgContextMeter game={game} open={ctxOpen} onOpen={() => setCtxOpen(true)} />
          {controls}
        </div>
      )}
      {ctxOpen && (
        <RpgContextSheet
          game={game}
          personas={personas}
          thinking={thinkingCfg}
          onThinking={setThinkingCfg}
          onClose={() => setCtxOpen(false)}
          onVoices={() => {
            setCtxOpen(false);
            setVoicesOpen(true);
          }}
          onCast={() => {
            setCtxOpen(false);
            setCastOpen(true);
          }}
        />
      )}
      {voicesOpen && <VoicesSheet onClose={() => setVoicesOpen(false)} />}
      {castOpen && <CastSheet game={id} onClose={() => setCastOpen(false)} />}

      {peek &&
        (() => {
          const seat = game.state.seats.find((x) => x.seat === peek);
          return seat ? (
            <SeatCharacter
              seat={seat}
              portraitUrl={face(seat)}
              skills={terms.skills}
              campaignId={game.campaign_id}
              onClose={() => setPeek(null)}
            />
          ) : null;
        })()}
      {seatsOpen && (
        <SeatSheet
          game={game}
          personas={personas}
          faces={face}
          busy={busy}
          onTake={(seat) =>
            act(() => api.rpgTakeSeat(game.id, seat)).then(() => setSeatsOpen(false))
          }
          onHand={(seat, persona) =>
            act(() => api.rpgHandSeat(game.id, seat, persona)).then(() => setSeatsOpen(false))
          }
          onShare={(seat) => {
            setSeatsOpen(false);
            setSharing(seat);
          }}
          onClose={() => setSeatsOpen(false)}
        />
      )}

      {sharing && (
        <ShareSeatSheet
          game={game}
          seat={sharing}
          name={seatName(
            game.state.seats.find((s) => s.seat === sharing),
            personas,
          )}
          onChanged={() => void load()}
          onClose={() => setSharing(null)}
        />
      )}

      {pick && (
        <DiceSheet
          key={pick.id}
          title={`Roll for ${seatName(pickSeat, personas)} · ${rollTitle(pick)}`}
          note={rollNote(pick)}
          info={pick.roll === "action" ? "roll" : pick.roll === "vice" ? "stress" : "resist"}
          {...(pick.roll === "check" ? { infoRule: PLAY_CHECK_RULE } : {})}
          sides={pick.sides ?? 6}
          picks={pick.picks ?? 0}
          picked={pick.picked ?? 0}
          onPick={async (section) => {
            const res = await api.rpgRollPick(game.id, pick.id, section);
            if (res.done) holding.current = true;
            return res;
          }}
          onDone={() => {
            holding.current = false;
            finished.current.add(pick.id);
            setRolling(null);
            void load();
          }}
          onClose={() => {
            if (holding.current) {
              holding.current = false;
              finished.current.add(pick.id);
            }
            setAsked(null);
            setRolling(null);
          }}
        />
      )}
    </main>
  );
}

/** Time in play as the referee is told it ("1d 4h 20m"); nothing before any has passed. */
export function playedTime(seconds: number | undefined): string {
  const s = Math.max(0, Math.floor(seconds ?? 0));
  if (s < 60) return "";
  const days = Math.floor(s / 86_400);
  const hours = Math.floor((s % 86_400) / 3_600);
  const minutes = Math.floor((s % 3_600) / 60);
  return [days ? `${days}d` : "", hours || days ? `${hours}h` : "", `${minutes}m`]
    .filter(Boolean)
    .join(" ");
}

/** Where a Traveller game stands, under the seats: the scene and the time played, and the
 *  ship and the worlds seen, each a tap from its sheet. A lone "Worlds" chip with no worlds
 *  behind it (a game on one derelict station) took a row and said nothing, so a chip shows
 *  only with something behind it, and the row only with something to say. */
export function TravellerShipStrip({
  game,
  personas,
  terms,
  pack,
  onShopped,
}: {
  game: RpgGame;
  personas: RpgPersona[];
  terms: Terms;
  pack: string | undefined;
  /** A buy on the referee's shopping trip landed: read the game again. */
  onShopped?: () => void;
}) {
  const [open, setOpen] = useState<"ship" | "worlds" | "facts" | "shop" | null>(null);
  const trip = game.state.shop;
  const ship = travellerShip(game.state.ship);
  const worlds = game.state.worlds ?? [];
  const facts = game.state.facts ?? [];
  const crew = crewSeats(game).map((s) => ({
    key: s.seat,
    name: seatName(s, personas),
    line:
      s.kind === "owner"
        ? "You"
        : s.kind === "guest"
          ? "Guest"
          : personaName(s.persona, personas) || "Persona",
  }));
  const scene = game.state.scene;
  const played = playedTime(game.state.time?.seconds);
  // Before the first scene is framed, its title is the game's own, already in the header.
  const where =
    scene.number > 0
      ? [`Scene ${scene.number}`, scene.title?.trim() ?? "", played ? `${played} in play` : ""]
      : [played ? `${played} in play` : ""];
  const said = where.filter(Boolean);
  if (!ship && !trip && worlds.length === 0 && facts.length === 0 && said.length === 0) return null;
  return (
    <section className="rpg-clocks tv-ship-strip" aria-label="Where things stand">
      {said.length > 0 && <span className="rpg-f tv-where">{said.join(" · ")}</span>}
      {ship && (
        <button type="button" className="rpg-chip" onClick={() => setOpen("ship")}>
          {ship.name}
          {ship.fuel !== undefined ? ` · fuel ${ship.fuel_now ?? ship.fuel}/${ship.fuel}` : ""}
        </button>
      )}
      {worlds.length > 0 && (
        <button type="button" className="rpg-chip" onClick={() => setOpen("worlds")}>
          Worlds ({worlds.length})
        </button>
      )}
      {facts.length > 0 && (
        <button type="button" className="rpg-chip" onClick={() => setOpen("facts")}>
          Facts ({facts.length})
        </button>
      )}
      {open === "facts" && (
        <Sheet title="What stands now" onClose={() => setOpen(null)}>
          <ul className="rpg-form tv-facts">
            {facts.map((f) => (
              <li key={f.key} className="rpg-f">
                <strong>{f.key}</strong>: {f.value}
              </li>
            ))}
          </ul>
        </Sheet>
      )}
      {trip && (
        <button type="button" className="rpg-chip on" onClick={() => setOpen("shop")}>
          Shop open · TL{trip.tl}
        </button>
      )}
      {open === "shop" && (
        <GameShopSheet
          game={game}
          personas={personas}
          onClose={() => setOpen(null)}
          onBought={() => onShopped?.()}
        />
      )}
      {open === "ship" && ship && (
        <ShipSheet
          ship={ship}
          crew={crew}
          terms={terms}
          market={game.state.market}
          now={game.state.time?.seconds}
          onClose={() => setOpen(null)}
        />
      )}
      {open === "worlds" && (
        <WorldsSheet worlds={worlds} pack={pack} terms={terms} onClose={() => setOpen(null)} />
      )}
    </section>
  );
}

export type PickPending = NonNullable<ReturnType<typeof pickPending>>;

/** Guest seats the game could wait on for good: the link has expired or spent its turns (or
 *  there is none). Revoking that link gives the seat back to the owner, mid-roll too. */
export function strandedGuests(
  game: RpgGame,
  links: RpgSeatLink[],
): { seat: RpgSeat; link: RpgSeatLink | null; why: string }[] {
  const out: { seat: RpgSeat; link: RpgSeatLink | null; why: string }[] = [];
  for (const s of game.state.seats) {
    if (s.kind !== "guest") continue;
    // The newest link that still holds the seat (the list comes newest first).
    const link =
      links.find((l) => l.seat === s.seat && (l.status === "live" || l.status === "expired")) ??
      null;
    if (link === null) {
      // Not read yet, or the seat was left without one: only once the list has come back.
      if (links.length > 0) out.push({ seat: s, link: null, why: "is gone" });
    } else if (link.status === "expired" || Date.parse(link.expires_at) <= Date.now()) {
      out.push({ seat: s, link, why: "has expired" });
    } else if (link.turns_used >= link.turn_budget) {
      out.push({ seat: s, link, why: "has used all its turns" });
    }
  }
  return out;
}

/** What the dice sheet's title names: the action, the Traveller's skill, or the roll's kind. */
export function rollTitle(p: Extract<RpgPending, { type: "roll" }>): string {
  if (p.roll === "action") return title(p.action);
  if (p.roll === "check") return p.skill ?? p.characteristic ?? "Check";
  return title(p.roll);
}

/** "3d6, keep the highest · Risky · Standard"; a Traveller's "2D + 1 · Average 8+ · 7+ on
 *  the dice". */
export function rollNote(p: Extract<RpgPending, { type: "roll" }>): string {
  if (p.roll === "check") {
    const sum = p.dms.reduce((a, d) => a + d.value, 0);
    const dice = p.boon !== p.bane ? `3D, ${p.boon ? "best" : "worst"} 2` : "2D";
    const dms = sum === 0 ? "" : sum > 0 ? ` + ${sum}` : ` − ${-sum}`;
    const need = p.target - sum;
    const shown =
      need <= 2 ? "any roll succeeds" : need > 12 ? "no roll reaches it" : `${need}+ on the dice`;
    return `${dice}${dms} · ${p.difficulty} ${p.target}+ · ${shown}`;
  }
  const n = p.pool ?? 0;
  const dice = n <= 0 ? "2d6, keep the lowest" : `${n}d6, keep the highest`;
  if (p.roll === "action") return `${dice} · ${title(p.position)} · ${title(p.effect)}`;
  return `${dice} · resist with ${title(p.attribute)}`;
}

interface Aside {
  key: number;
  /** How many transcript lines were on screen when it was asked: it sits after them. */
  at: number;
  question: string;
  answer: string | null;
  /** The DM's thinking behind the answer, when thinking is shown. */
  thinking?: string | undefined;
}

/** A question to the DM and its answer: out of character, for the owner's eyes only. */
function AsideLine({ aside, dm }: { aside: Aside; dm: string }) {
  return (
    <div className="rpg-aside">
      <span className="rpg-who">You asked {dm}</span>
      <span className="rpg-aside-q">{aside.question}</span>
      {aside.thinking && (
        <details className="rpg-thought">
          <summary className="rpg-who">{dm} · thinking</summary>
          <span className="rpg-tx">{aside.thinking}</span>
        </details>
      )}
      <span className="rpg-tx">{aside.answer ?? `${dm} is answering…`}</span>
      <span className="rpg-aside-note">Only you see this</span>
    </div>
  );
}

/** The transcript indices the DM took back: kept on screen, struck through. */
export function takenBack(entries: RpgEntry[]): Set<number> {
  const out = new Set<number>();
  for (const e of entries) if (e.t === "retract") for (const i of e.of) out.add(i);
  return out;
}

export function Line({
  entry,
  game,
  personas,
  terms = termsFallback,
  taken = false,
  showThinking = false,
}: {
  entry: RpgEntry;
  game: RpgGame;
  personas: RpgPersona[];
  /** A Traveller game's glossary, for its ⓘ. */
  terms?: Terms;
  /** The DM took these words back (a later retract entry names them). */
  taken?: boolean;
  /** The owner has thinking shown: a model's thinking is a line of its own. */
  showThinking?: boolean;
}) {
  switch (entry.t) {
    case "thought":
      return showThinking && entry.text ? (
        <details className="rpg-thought">
          <summary className="rpg-who">
            {speaker(entry.seat, game, personas)} · thinking
            {entry.kind === "reply" ? " (answering a crewmate)" : ""}
            {entry.kind === "talk" ? " (table talk)" : ""}
            {entry.effort ? ` · ${entry.effort}` : ""}
          </summary>
          <span className="rpg-tx">{entry.text}</span>
        </details>
      ) : null;
    case "scene":
      return (
        <p className="rpg-scene">
          Scene {entry.number} · {entry.title}
        </p>
      );
    case "narration":
      return (
        <div className={`rpg-gm${taken ? " rpg-taken" : ""}`}>
          <span className="rpg-who">
            {speaker(entry.seat, game, personas)}
            {taken && " · taken back"}
          </span>
          <span className="rpg-tx">{entry.text}</span>
        </div>
      );
    case "retract":
      return (
        <p className="rpg-change">
          {speaker(entry.seat, game, personas)} took that back: {entry.why}
        </p>
      );
    case "talk": {
      const mine = game.state.seats.find((s) => s.seat === entry.seat)?.kind === "owner";
      const to = entry.to ? ` → ${TALK_WORD[entry.to]}` : "";
      return (
        <div className={`rpg-talk${mine ? " me" : ""}`}>
          <span className="rpg-who">
            {seatName(
              game.state.seats.find((s) => s.seat === entry.seat),
              personas,
            )}
            {to} · table talk
          </span>
          <span className="rpg-tx">{entry.text}</span>
        </div>
      );
    }
    case "speech":
      return (
        <div
          className={`rpg-pc${game.state.seats.find((s) => s.seat === entry.seat)?.kind === "owner" ? " me" : ""}`}
        >
          <span className="rpg-who">
            {speaker(entry.seat, game, personas)}
            {entry.reply_to ? ` → ${speaker(entry.reply_to, game, personas)}` : ""}
          </span>
          <span className="rpg-tx">{entry.text}</span>
        </div>
      );
    case "roll":
      return isTravellerRoll(entry) ? (
        <TravellerRollCard entry={entry} game={game} personas={personas} terms={terms} />
      ) : (
        <RollCard entry={entry} game={game} personas={personas} />
      );
    case "change":
      return <p className="rpg-change">{changeText(entry, game, personas)}</p>;
    case "end":
      return (
        <div className="rpg-gm rpg-end">
          <span className="rpg-who">The game ends</span>
          <span className="rpg-tx">{entry.summary}</span>
        </div>
      );
    default:
      return null;
  }
}

function isTravellerRoll(e: RpgEntry & { t: "roll" }): e is TravellerRollEntry {
  return ["check", "attack", "initiative", "damage", "reaction"].includes(e.roll);
}

const HARM: Record<number, string> = {
  1: "lesser harm",
  2: "moderate harm",
  3: "severe harm",
  4: "fatal harm",
};

function changeText(
  e: Extract<RpgEntry, { t: "change" }>,
  game: RpgGame,
  personas: RpgPersona[],
): string {
  const who = e.seat
    ? seatName(
        game.state.seats.find((s) => s.seat === e.seat),
        personas,
      )
    : "";
  if (isTraveller(game)) {
    const said = travellerChangeText(e, who);
    if (said !== null) return said;
  }
  const d = e.detail as Record<string, string | number | undefined>;
  switch (e.kind) {
    case "stress": {
      // The box sends the new total and, since 2026-12-09, `by`: what this change cost.
      const by = Number(d.by ?? 0);
      const why = d.why
        ? ` (${d.why === "resist" ? "resisting" : d.why === "push" ? "pushing" : "helping"})`
        : "";
      if (by < 0) return `${who} clears ${-by} stress`;
      if (by > 0) return `${who} takes ${by} stress${why}`;
      return `${who}: stress ${d.stress ?? "?"}/9`;
    }
    case "harm": {
      const what = d.description ?? d.harm ?? "";
      if (Number(d.level ?? 0) < 1) return `${who} shrugs off ${what || "the harm"}`.trim();
      return `${who}: ${HARM[Number(d.level)] ?? `level ${d.level} harm`}, ${what}`.replace(
        /, $/,
        "",
      );
    }
    case "clock": {
      const clock = game.state.clocks.find((c) => c.id === d.clock);
      const name = d.name ?? clock?.name ?? "A clock";
      if (d.ticks === undefined && Number(d.filled ?? 0) === 0) return `New clock: ${name}`;
      return d.ticks === undefined ? `${name}: ${d.filled}` : `${name} +${d.ticks}`;
    }
    case "ship":
      return d.ticks === undefined ? "The hull takes damage" : `Hull damage +${d.ticks}`;
    case "xp":
      return `${who} marks xp`;
    case "trauma":
      return `${who} marks trauma${d.trauma ? `: ${d.trauma}` : ""}`;
    default:
      return `${title(e.kind)}${who ? ` · ${who}` : ""}`;
  }
}

function RollCard({
  entry,
  game,
  personas,
}: {
  entry: RpgRollEntry;
  game: RpgGame;
  personas: RpgPersona[];
}) {
  const seat = game.state.seats.find((s) => s.seat === entry.seat);
  const name = seatName(seat, personas);
  const what = entry.action ? title(entry.action) : title(entry.roll);
  const rating = entry.action ? (seat?.sheet?.actions[entry.action] ?? null) : null;
  let keptShown = false;
  return (
    <div className="rpg-roll">
      <div className="rpg-roll-hd">
        <b>
          {name} · {what}
        </b>
        {rating !== null && <Dots n={rating} />}
        {entry.position && <span className="rpg-tag amber">{title(entry.position)}</span>}
        {entry.effect && <span className="rpg-tag steel">{title(entry.effect)}</span>}
        <span className="rpg-grow" />
        {entry.picked_by === "owner" && <span className="rpg-f">picked by you</span>}
      </div>
      <div className="rpg-roll-row">
        <span className="rpg-dice-faces">
          {entry.dice.map((d, i) => {
            const kept = !keptShown && d === entry.kept;
            if (kept) keptShown = true;
            return (
              // biome-ignore lint/suspicious/noArrayIndexKey: dice in the order thrown
              <span key={i} className={`rpg-die ${faceTone(d)}${kept ? "" : " off"}`}>
                {d}
              </span>
            );
          })}
        </span>
        <span className={`rpg-outcome-s rpg-${OUTCOME_TONE[entry.outcome]}`}>
          {OUTCOME_WORD[entry.outcome]}
        </span>
        <RulesInfo
          topic={entry.roll === "resist" ? "resist" : "roll"}
          label="this roll"
          lead={[
            rollReading(entry),
            entry.roll === "action" ? stakesReading(entry.position, entry.effect) : "",
          ]
            .filter(Boolean)
            .join(" ")}
        />
      </div>
    </div>
  );
}

export function PendingCard({
  game,
  pending,
  busy,
  personas,
  onChoose,
  onHelp,
  onReopenDice,
  terms = termsFallback,
}: {
  game: RpgGame;
  pending: RpgPending;
  busy: boolean;
  personas: RpgPersona[];
  onChoose: (choice: RpgChoice) => Promise<boolean>;
  onHelp: (help: boolean) => Promise<boolean>;
  onReopenDice: () => void;
  terms?: Terms;
}) {
  const seat = game.state.seats.find((s) => s.seat === pending.seat);
  if (isTraveller(game)) {
    const who = seatName(seat, personas);
    if (pending.type === "move") {
      return (
        <TravellerMoveCard
          seat={seat}
          name={who}
          referee={seatName(gmSeat(game), personas) || "The referee"}
          terms={terms}
        />
      );
    }
    if (pending.type === "roll" && pending.roll === "check") {
      return (
        <TravellerPendingCard
          pending={pending}
          name={who}
          terms={terms}
          onReopenDice={onReopenDice}
        />
      );
    }
    return null;
  }
  const name = `${seatName(seat, personas)}${seat?.sheet ? ` · ${seat.sheet.playbook}` : ""}`;
  if (pending.type === "move") {
    const best = Object.entries(seat?.sheet?.actions ?? {})
      .filter(([, v]) => v > 0)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3);
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t">Your move, {name}</span>
        {best.length > 0 && (
          <div className="rpg-kv">
            <span className="rpg-f rpg-with-info">
              Best fits
              <RulesInfo topic="bestFits" />
            </span>
            <span className="rpg-best">
              {best.map(([a, v]) => (
                <span key={a}>
                  {title(a)} <Dots n={v} />
                </span>
              ))}
            </span>
          </div>
        )}
        <p className="rpg-f">
          {seatName(gmSeat(game), personas) || "The GM"} will set position and effect once you say
          what you do.
        </p>
      </div>
    );
  }
  if (pending.type === "help") {
    const for_ = seatName(
      game.state.seats.find((s) => s.seat === pending.for_seat),
      personas,
    );
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t rpg-with-info">
          Help {for_} {pending.action}?
          <RulesInfo topic="help" />
        </span>
        <p className="rpg-f">It adds a die to their roll and costs you 1 stress.</p>
        <div className="rpg-btns">
          <button
            type="button"
            className="rpg-btn"
            disabled={busy}
            onClick={() => void onHelp(false)}
          >
            Not this time
          </button>
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy}
            onClick={() => void onHelp(true)}
          >
            Help
          </button>
        </div>
      </div>
    );
  }
  if (pending.type === "downtime") {
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t rpg-with-info">
          Downtime
          <RulesInfo topic="downtime" />
        </span>
        <p className="rpg-f">{pending.left} actions left. Pick them on the campaign screen.</p>
      </div>
    );
  }
  if (pending.stage === "pick") {
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t">Your roll, {name}</span>
        <button type="button" className="rpg-btn pri" onClick={onReopenDice}>
          Pick your dice
        </button>
      </div>
    );
  }
  if (pending.roll !== "action") {
    return (
      <div className="rpg-yours">
        <span className="rpg-yours-t">{pending.consequence}</span>
        <p className="rpg-f">
          Resist with {title(pending.attribute)} to reduce or avoid it. It costs stress: 6 minus
          your best die. <RulesInfo topic="resist" />
        </p>
        <div className="rpg-btns">
          <button
            type="button"
            className="rpg-btn"
            disabled={busy}
            onClick={() => void onChoose({ resist: false })}
          >
            Take it
          </button>
          <button
            type="button"
            className="rpg-btn pri"
            disabled={busy}
            onClick={() => void onChoose({ resist: true })}
          >
            Resist
          </button>
        </div>
      </div>
    );
  }
  return (
    <ActionChoice
      pending={pending}
      game={game}
      personas={personas}
      busy={busy}
      onChoose={onChoose}
    />
  );
}

function ActionChoice({
  pending,
  game,
  personas,
  busy,
  onChoose,
}: {
  pending: Extract<RpgPending, { type: "roll"; roll: "action" }>;
  game: RpgGame;
  personas: RpgPersona[];
  busy: boolean;
  onChoose: (choice: RpgChoice) => Promise<boolean>;
}) {
  const [push, setPush] = useState(false);
  const [bargain, setBargain] = useState(false);
  const [trade, setTrade] = useState<"effect" | "position" | null>(null);
  const [help, setHelp] = useState<string | null>(null);
  const seat = game.state.seats.find((s) => s.seat === pending.seat);
  const rating = seat?.sheet?.actions[pending.action] ?? 0;
  const pool = rating + (help ? 1 : 0) + (push || bargain ? 1 : 0);
  const o = pending.options;
  // A trade moves both dials one step: risk for reward, or safety for less.
  const position =
    trade === "effect" ? "desperate" : trade === "position" ? "controlled" : pending.position;
  const effect = trade === "effect" ? "great" : trade === "position" ? "limited" : pending.effect;
  return (
    <div className="rpg-yours">
      <div className="rpg-roll-hd">
        <b>
          {seatName(seat, personas)} · {title(pending.action)}
        </b>
        <Dots n={rating} />
        <span className="rpg-tag amber">{title(position)}</span>
        <RulesInfo topic="position" lead={stakesReading(position)} />
        <span className="rpg-tag steel">{title(effect)}</span>
        <RulesInfo topic="effect" lead={stakesReading(undefined, effect)} />
      </div>
      {pending.why && <p className="rpg-f">{pending.why}</p>}
      {(o.push || o.bargain || o.help_offers.length > 0) && (
        <div className="rpg-opt-group">
          <span className="rpg-label rpg-with-info">
            Add a die
            <RulesInfo topic="addDie" />
          </span>
          <div className="rpg-opts">
            {o.push && (
              <button
                type="button"
                className={`rpg-chip${push ? " on" : ""}`}
                aria-pressed={push}
                onClick={() => {
                  setPush(!push);
                  setBargain(false);
                }}
              >
                {push && <CheckIcon size={14} />}
                Push: +1d, 2 stress
              </button>
            )}
            {o.bargain && (
              <button
                type="button"
                className={`rpg-chip${bargain ? " on" : ""}`}
                aria-pressed={bargain}
                onClick={() => {
                  setBargain(!bargain);
                  setPush(false);
                }}
              >
                {bargain && <CheckIcon size={14} />}
                Bargain: +1d
              </button>
            )}
            {o.help_offers.map((s) => {
              const who = seatName(
                game.state.seats.find((x) => x.seat === s),
                personas,
              );
              return (
                <button
                  key={s}
                  type="button"
                  className={`rpg-chip${help === s ? " on" : ""}`}
                  aria-pressed={help === s}
                  onClick={() => setHelp(help === s ? null : s)}
                >
                  {help === s && <CheckIcon size={14} />}
                  Help from {who}: +1d
                </button>
              );
            })}
          </div>
        </div>
      )}
      {o.trade.length > 0 && (
        <div className="rpg-opt-group">
          <span className="rpg-label rpg-with-info">
            Trade position for effect
            <RulesInfo topic="trade" />
          </span>
          <div className="rpg-opts">
            {o.trade.includes("effect") && (
              <button
                type="button"
                className={`rpg-chip${trade === "effect" ? " on" : ""}`}
                aria-pressed={trade === "effect"}
                onClick={() => setTrade(trade === "effect" ? null : "effect")}
              >
                {trade === "effect" && <CheckIcon size={14} />}
                More risk, more effect
              </button>
            )}
            {o.trade.includes("position") && (
              <button
                type="button"
                className={`rpg-chip${trade === "position" ? " on" : ""}`}
                aria-pressed={trade === "position"}
                onClick={() => setTrade(trade === "position" ? null : "position")}
              >
                {trade === "position" && <CheckIcon size={14} />}
                Less risk, less effect
              </button>
            )}
          </div>
        </div>
      )}
      {bargain && o.bargain && <p className="rpg-bargain">The cost: {o.bargain}</p>}
      <button
        type="button"
        className="rpg-btn pri"
        disabled={busy}
        onClick={() => void onChoose({ push, bargain, trade, help })}
      >
        Roll {pool <= 0 ? "2d, keep the lowest" : `${pool}d`}
      </button>
    </div>
  );
}

function SeatSheet({
  game,
  personas,
  faces,
  busy,
  onTake,
  onHand,
  onShare,
  onClose,
}: {
  game: RpgGame;
  personas: RpgPersona[];
  faces: (s: RpgSeat) => string | null;
  busy: boolean;
  onTake: (seat: string) => void;
  onHand: (seat: string, persona: string) => void;
  onShare: (seat: string) => void;
  onClose: () => void;
}) {
  return (
    <Sheet title="Take a seat" onClose={onClose}>
      <p className="rpg-f rpg-sheet-note">
        The persona hands the character over at the end of its turn. Give it back any time. Share a
        seat to let someone else play it from their own phone.
      </p>
      <div className="rpg-seat-rows">
        {crewSeats(game).map((s) => (
          <div key={s.seat} className="rpg-seat-row">
            <Face name={seatName(s, personas)} src={faces(s)} />
            <span className="rpg-grow">
              <span className="rpg-t">
                {seatName(s, personas)}
                {s.sheet ? ` · ${s.sheet.playbook ?? "Traveller"}` : ""}
              </span>
              <span className="rpg-f">
                {s.kind === "owner" ? (
                  "You"
                ) : s.kind === "guest" ? (
                  <span className="rpg-badge steel">Guest</span>
                ) : (
                  personaName(s.persona, personas)
                )}
              </span>
            </span>
            {s.character_id !== undefined && s.sheet && (
              <button
                type="button"
                className="rpg-btn sm"
                aria-label={`Share ${seatName(s, personas)}'s seat`}
                onClick={() => onShare(s.seat)}
              >
                Share
              </button>
            )}
            {s.kind === "owner" ? (
              <button
                type="button"
                className="rpg-btn sm"
                disabled={busy}
                onClick={() => onHand(s.seat, playsOn(s.persona, personas))}
              >
                Give back
              </button>
            ) : (
              <button
                type="button"
                className="rpg-btn sm"
                disabled={busy}
                onClick={() => onTake(s.seat)}
              >
                Take
              </button>
            )}
          </div>
        ))}
      </div>
    </Sheet>
  );
}

/** One seat in the play screen's strip. A crew seat with a character is a button onto its
    sheet; the GM's seat has none to show, so it stays a plain block that reads the same. */
export function SeatChip({
  seat,
  name,
  src,
  spot,
  onOpen,
}: {
  seat: RpgSeat;
  name: string;
  src: string | null;
  spot: boolean;
  onOpen?: (() => void) | undefined;
}) {
  const inner = (
    <>
      <Face name={name} src={src} gm={seat.seat === "gm"} />
      <span className="rpg-seat-n">{name}</span>
      {seat.kind === "guest" ? (
        <span className="rpg-badge steel">Guest</span>
      ) : (
        <span className="rpg-seat-l">{seat.kind === "owner" ? "you" : seatLine(seat)}</span>
      )}
    </>
  );
  const cls = `rpg-seat${spot ? " spot" : ""}`;
  return onOpen ? (
    <button
      type="button"
      className={`${cls} rpg-seat-btn`}
      aria-label={`${name}, ${seat.kind === "guest" ? "guest" : seat.kind === "owner" ? "you" : seatLine(seat)}: open sheet`}
      onClick={onOpen}
    >
      {inner}
    </button>
  ) : (
    <div className={cls}>{inner}</div>
  );
}

const TALK_WORD: Record<RpgTalkTo, string> = {
  everyone: "everyone",
  people: "the people",
  ai: "the AI players",
  gm: "the GM",
};

/** Table talk's *To* row: who at the table should answer (owner, 2026-12-10). */
function TalkTo({ to, onTo, dm }: { to: RpgTalkTo; onTo: (to: RpgTalkTo) => void; dm: string }) {
  const options: [RpgTalkTo, string][] = [
    ["everyone", "Everyone"],
    ["people", "People"],
    ["ai", "AI players"],
    ["gm", dm],
  ];
  return (
    <div className="rpg-talk-to">
      <span className="rpg-f" aria-hidden="true">
        To
      </span>
      <PickOne
        label="To"
        value={to}
        onPick={onTo}
        options={options.map(([key, label]) => ({ key, label }))}
      />
    </div>
  );
}

/** A scene picture under the line it shows: painting, painted, or why it could not be. */
function ScenePicture({ picture }: { picture: RpgPicture }) {
  const label =
    picture.source === "scene"
      ? "The new scene"
      : picture.source === "moment"
        ? "A moment the GM pictured"
        : "The picture you asked for";
  if (picture.status === "failed") {
    return (
      <p className="rpg-pic-failed">
        No picture this time{picture.reason ? `: ${picture.reason}` : "."}
      </p>
    );
  }
  if (picture.status === "painting" || !picture.url) {
    return (
      <output className="rpg-pic rpg-pic-wait" aria-label={`${label}, painting`}>
        <span>Painting the picture…</span>
      </output>
    );
  }
  return (
    <figure className="rpg-pic">
      <img src={picture.url} alt={label} width={768} height={448} loading="lazy" />
    </figure>
  );
}
