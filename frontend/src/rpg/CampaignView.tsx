// A campaign (docs/mocks/rpg/hub-d-campaign.html, picked 2026-12-08): everything between games
// on one screen. The setting, ship and stage; the threads with their clocks (a proposed one the
// crew can choose); the crew with stress and downtime, each with the swipe menu; the jobs the
// setting offers at this stage; and Downtime and Set the table at the foot.

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  type RpgCampaign,
  type RpgCharacter,
  type RpgPlot,
  type RpgRecap,
  type RpgStage,
  type TravellerShip,
  api,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import { Sheet } from "../components/Sheet";
import { type RailAction, SwipeRow } from "../components/SwipeRow";
import { useArm } from "../components/growbotArm";
import { CheckIcon, ClockIcon, MoreIcon, PencilIcon, PlusIcon } from "../components/icons";
import { DowntimeSheet } from "./DowntimeSheet";
import { RulesInfo } from "./RulesInfo";
import { ClockChip, ClockPie, Face, PickRow, errorText } from "./bits";
import { title } from "./game";
import { ShipSheet, WorldsSheet, travellerShip } from "./traveller/ShipWorld";
import { usePackTerms } from "./traveller/TravellerPlay";

const STAGES: RpgStage[] = ["early", "mid", "end"];
const KIND_WORD: Record<string, string> = {
  starter: "Starter",
  mid: "Mid",
  end: "End",
  one_off: "One-off",
};

export function CampaignView({
  id,
  onOpenCharacter,
  onSetTable,
  onClose,
}: {
  id: number;
  /** A Traveller opens on its own sheet. */
  onOpenCharacter: (id: number, traveller: boolean) => void;
  onSetTable: (campaign: RpgCampaign, plot: RpgPlot | null) => void;
  onClose: () => void;
}) {
  useBackLayer(onClose);
  const [c, setC] = useState<RpgCampaign | null>(null);
  const [roster, setRoster] = useState<RpgCharacter[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [plot, setPlot] = useState<string | null>(null);
  const [rail, setRail] = useState<number | null>(null);
  const [downtimeFor, setDowntimeFor] = useState<number | null>(null);
  const [pickDowntime, setPickDowntime] = useState(false);
  const [enrolling, setEnrolling] = useState(false);
  const [moving, setMoving] = useState<RpgStage | null>(null);
  const [recap, setRecap] = useState<RpgRecap | null>(null);
  const [managing, setManaging] = useState(false);
  const [tvOpen, setTvOpen] = useState<"ship" | "worlds" | null>(null);
  const terms = usePackTerms(c?.ruleset === "traveller" ? c.rules_pack : null);

  const load = useCallback(
    () =>
      api
        .rpgCampaign(id)
        // A reload never clears the error: it follows a refused action, whose words must stay up.
        .then(setC)
        .catch((e: unknown) => setError(errorText(e))),
    [id],
  );

  useEffect(() => {
    void load();
    api
      .rpgCharacters()
      .then(setRoster)
      .catch(() => {});
  }, [load]);

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(errorText(e));
    } finally {
      await load();
      setBusy(false);
    }
  }

  if (!c) {
    return (
      <main className="screen-body rpg-screen">
        {error ? <p className="rpg-msg bad">{error}</p> : <p className="rpg-empty">Loading…</p>}
      </main>
    );
  }

  const next = STAGES[STAGES.indexOf(c.stage) + 1];
  const plots = c.plots.filter((p) => !p.played);
  const chosen = plots.find((p) => p.id === plot) ?? plots[0] ?? null;
  const open = c.threads.filter((t) => t.status === "open");
  const enrolled = new Set(c.characters.map((x) => x.id));
  const traveller = c.ruleset === "traveller";
  const canEnrol = roster.filter(
    (r) => !enrolled.has(r.id) && (traveller ? readyTraveller(r, c) : r.setting === c.setting),
  );
  const portrait = (cid: number) => roster.find((r) => r.id === cid)?.portrait_url ?? null;

  function crewActions(cid: number, left: number, isOut: boolean): RailAction[] {
    const out: RailAction[] = [
      {
        key: "edit",
        label: "edit",
        tone: "edit",
        icon: <PencilIcon size={18} />,
        onClick: () => {
          setRail(null);
          onOpenCharacter(cid, c?.ruleset === "traveller");
        },
      },
    ];
    if (c?.downtime_open && left > 0 && !isOut) {
      out.unshift({
        key: "downtime",
        label: "downtime",
        tone: "archive",
        icon: <ClockIcon size={18} />,
        onClick: () => {
          setRail(null);
          setDowntimeFor(cid);
        },
      });
    }
    return out;
  }

  return (
    <main className="screen-body rpg-screen">
      <header className="rpg-head rpg-head-flush">
        <span className="rpg-head-t">{c.title}</span>
        {c.archived && <span className="rpg-badge dim">Archived</span>}
        <button
          type="button"
          className="icon-btn"
          aria-label="Campaign actions"
          onClick={() => setManaging(true)}
        >
          <MoreIcon size={20} />
        </button>
      </header>
      {error && <p className="rpg-msg bad">{error}</p>}

      <section className="rpg-card rpg-pad">
        <div className="rpg-kv">
          <span className="rpg-f">{c.setting_name}</span>
          {traveller ? (
            <span className="tv-ship-strip">
              {travellerShip(c.ship) && (
                <button type="button" className="rpg-chip" onClick={() => setTvOpen("ship")}>
                  {c.ship?.name}
                </button>
              )}
              <button type="button" className="rpg-chip" onClick={() => setTvOpen("worlds")}>
                Worlds{c.worlds?.length ? ` (${c.worlds.length})` : ""}
              </button>
            </span>
          ) : (
            c.ship && (
              <b className="rpg-with-info">
                {c.ship.name} · {c.ship.credits} credits · heat {c.ship.heat}
                <RulesInfo topic="ship" />
              </b>
            )
          )}
        </div>
        {/* Stages pick the dice-pool game's jobs; a Traveller campaign follows its adventure. */}
        {!traveller && (
          <div className="rpg-stage-row">
            <div className="seg-row rpg-mini" role="radiogroup" aria-label="Stage">
              {STAGES.map((s) => (
                <button
                  key={s}
                  type="button"
                  // biome-ignore lint/a11y/useSemanticElements: a styled segment; a native radio can't carry this 44px button layout.
                  role="radio"
                  aria-checked={c.stage === s}
                  className={`seg${c.stage === s ? " seg-on" : ""}`}
                  disabled={s !== next || busy}
                  onClick={() => setMoving(s)}
                >
                  {title(s)}
                </button>
              ))}
            </div>
            <RulesInfo topic="stage" />
          </div>
        )}
      </section>

      {c.threads.length > 0 && (
        <>
          <span className="rpg-label rpg-with-info">
            Threads
            <RulesInfo topic="threads" />
          </span>
          <div className="rpg-clocks rpg-clocks-flat">
            {c.threads.map((t) =>
              t.status === "proposed" ? (
                <button
                  key={t.id}
                  type="button"
                  className="rpg-chip proposed"
                  disabled={busy}
                  onClick={() => void act(() => api.rpgChooseThread(c.id, t.id))}
                >
                  <PlusIcon size={14} />
                  Choose: {t.name}
                </button>
              ) : (
                <ClockChip
                  key={t.id}
                  name={t.name}
                  filled={t.clock.filled}
                  segments={t.clock.segments}
                />
              ),
            )}
          </div>
        </>
      )}

      <span className="rpg-label">Crew</span>
      <section className="rpg-card rpg-swipe-list" aria-label="Crew">
        {c.characters.length === 0 && <p className="rpg-empty">Nobody is enrolled yet.</p>}
        {c.characters.map((x) => (
          <SwipeRow
            key={x.id}
            className="rpg-swipe"
            label={`Open ${x.name}`}
            more={`Actions for ${x.name}`}
            open={rail === x.id}
            onOpenChange={(o) => setRail(o ? x.id : null)}
            onTap={() => onOpenCharacter(x.id, traveller)}
            actions={crewActions(x.id, x.downtime_left, x.out)}
          >
            <Face name={x.name} src={portrait(x.id)} />
            <span className="rpg-grow">
              <span className="rpg-t">
                {x.name} · {x.playbook ?? "Traveller"}
              </span>
              <span className="rpg-f">
                {x.out
                  ? "Out of play"
                  : c.downtime_open
                    ? `${x.downtime_left} downtime left`
                    : "Ready"}
              </span>
            </span>
          </SwipeRow>
        ))}
      </section>
      {canEnrol.length > 0 && (
        <button type="button" className="rpg-btn" onClick={() => setEnrolling(true)}>
          Enroll a character
        </button>
      )}

      <span className="rpg-label">Next job</span>
      <section className="rpg-card rpg-swipe-list" aria-label="Jobs">
        {plots.length === 0 && (
          <p className="rpg-empty">The GM makes the next job from where the campaign stands.</p>
        )}
        {plots.map((p) => {
          const on = chosen?.id === p.id;
          return (
            <div key={p.id} className={`rpg-job${on ? " on" : ""}`}>
              <button
                type="button"
                className="rpg-row"
                aria-pressed={on}
                onClick={() => setPlot(p.id)}
              >
                <span className="rpg-grow">
                  <span className="rpg-t">{p.title}</span>
                  <span className="rpg-f">
                    {KIND_WORD[p.kind] ?? title(p.kind)} ·{" "}
                    {p.sessions === 1 ? "1 session" : `${p.sessions} sessions`}
                  </span>
                </span>
                <span className={`rpg-radio${on ? " on" : ""}`} aria-hidden="true">
                  {on && <CheckIcon size={12} />}
                </span>
              </button>
              {p.pitch?.trim() && <JobPitch text={p.pitch} title={p.title} />}
            </div>
          );
        })}
      </section>

      <button
        type="button"
        className="rpg-link"
        onClick={() =>
          void api
            .rpgRecap(c.id)
            .then(setRecap)
            .catch((e: unknown) => setError(errorText(e)))
        }
      >
        The story so far
      </button>

      <div className="rpg-bar rpg-bar-sticky">
        {!traveller && (
          <button
            type="button"
            className="rpg-btn"
            disabled={!c.downtime_open}
            onClick={() => setPickDowntime(true)}
          >
            {c.downtime_open ? "Downtime" : "No downtime now"}
          </button>
        )}
        <button type="button" className="rpg-btn pri" onClick={() => onSetTable(c, chosen)}>
          Set the table
        </button>
      </div>

      {pickDowntime && (
        <Sheet title="Downtime" onClose={() => setPickDowntime(false)}>
          <p className="rpg-f rpg-sheet-note">
            Two actions each between jobs. Whose turn? <RulesInfo topic="downtime" />
          </p>
          <div className="rpg-picks">
            {c.characters
              .filter((x) => !x.out)
              .map((x) => (
                <PickRow
                  key={x.id}
                  lead={<Face name={x.name} src={portrait(x.id)} />}
                  t={`${x.name} · ${x.playbook}`}
                  end={
                    <span className={`rpg-badge ${x.downtime_left > 0 ? "steel" : "dim"}`}>
                      {x.downtime_left} left
                    </span>
                  }
                  go
                  disabled={x.downtime_left <= 0}
                  onClick={() => {
                    setPickDowntime(false);
                    setDowntimeFor(x.id);
                  }}
                />
              ))}
          </div>
        </Sheet>
      )}
      {downtimeFor !== null && (
        <DowntimeSheet
          campaign={c}
          characterId={downtimeFor}
          onDone={() => {
            setError("");
            void load();
          }}
          onClose={() => setDowntimeFor(null)}
        />
      )}
      {tvOpen === "ship" && travellerShip(c.ship) && (
        <ShipSheet
          ship={travellerShip(c.ship) as TravellerShip}
          crew={c.characters.map((x) => ({
            key: String(x.id),
            name: x.name,
            line: x.out ? "Out of play" : "Traveller",
          }))}
          terms={terms}
          onClose={() => setTvOpen(null)}
        />
      )}
      {tvOpen === "worlds" && (
        <WorldsSheet
          worlds={c.worlds ?? []}
          pack={c.rules_pack ?? undefined}
          terms={terms}
          onClose={() => setTvOpen(null)}
        />
      )}
      {enrolling && (
        <Sheet title="Enroll a character" onClose={() => setEnrolling(false)}>
          <p className="rpg-f rpg-sheet-note">
            {traveller
              ? "Finished Travellers made with this adventure's rules, not on this crew."
              : `Characters from ${c.setting_name} not on this crew.`}
          </p>
          <div className="rpg-picks">
            {canEnrol.map((r) => (
              <PickRow
                key={r.id}
                lead={<Face name={r.name} src={r.portrait_url} />}
                t={`${r.name} · ${traveller ? "Traveller" : r.sheet.playbook}`}
                f={r.story.drive || r.story.look}
                end={<PlusIcon size={18} />}
                disabled={busy}
                onClick={() => {
                  setEnrolling(false);
                  void act(() => api.rpgEnrol(c.id, r.id));
                }}
              />
            ))}
          </div>
        </Sheet>
      )}
      {moving && (
        <Sheet title={`Move to the ${moving} stage`} onClose={() => setMoving(null)}>
          <p className="rpg-f rpg-sheet-note">
            A campaign only moves forward.
            {moving === "end" ? " The end stage closes one thread as its arc: pick it." : ""}
          </p>
          {moving === "end" ? (
            <div className="rpg-picks">
              {open.map((t) => (
                <PickRow
                  key={t.id}
                  lead={<ClockPie filled={t.clock.filled} segments={t.clock.segments} />}
                  t={t.name}
                  f={`${t.clock.filled} of ${t.clock.segments} on its clock`}
                  go
                  onClick={() => {
                    setMoving(null);
                    void act(() => api.rpgStage(c.id, "end", t.id));
                  }}
                />
              ))}
              {open.length === 0 && <p className="rpg-empty">No open thread to make the arc.</p>}
            </div>
          ) : (
            <button
              type="button"
              className="rpg-btn pri"
              onClick={() => {
                setMoving(null);
                void act(() => api.rpgStage(c.id, moving));
              }}
            >
              Move to {title(moving)}
            </button>
          )}
        </Sheet>
      )}
      {managing && (
        <ManageSheet
          c={c}
          onChanged={() => {
            setManaging(false);
            setError("");
            void load();
          }}
          onDeleted={onClose}
          onClose={() => setManaging(false)}
        />
      )}
      {recap && (
        <Sheet title="The story so far" onClose={() => setRecap(null)}>
          {recap.story.length === 0 && <p className="rpg-empty">No game has ended yet.</p>}
          {recap.story.map((s) => (
            <div key={s.game_id} className="rpg-gm">
              <span className="rpg-who">{s.title}</span>
              <span className="rpg-tx">{s.text}</span>
            </div>
          ))}
        </Sheet>
      )}
    </main>
  );
}

/** The campaign's own actions from inside it, the same as its row's rail on home: rename,
 *  archive or bring back, and delete (armed, then confirmed). */
function ManageSheet({
  c,
  onChanged,
  onDeleted,
  onClose,
}: {
  c: RpgCampaign;
  onChanged: () => void;
  onDeleted: () => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(c.title);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const { isArmed, arm } = useArm();

  async function run(fn: () => Promise<unknown>, after: () => void) {
    setBusy(true);
    setError("");
    try {
      await fn();
      after();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  return (
    <Sheet title="Campaign" onClose={onClose}>
      <div className="rpg-form">
        <label className="rpg-field">
          <span className="rpg-label">Title</span>
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy || !name.trim() || name.trim() === c.title}
          onClick={() =>
            void run(() => api.rpgUpdateCampaign(c.id, { title: name.trim() }), onChanged)
          }
        >
          Rename
        </button>
        <div className="rpg-btns">
          <button
            type="button"
            className="rpg-btn"
            disabled={busy}
            onClick={() =>
              void run(() => api.rpgUpdateCampaign(c.id, { archived: !c.archived }), onChanged)
            }
          >
            {c.archived ? "Unarchive" : "Archive"}
          </button>
          <button
            type="button"
            className="rpg-btn danger"
            disabled={busy}
            onClick={() => {
              if (arm("delete")) void run(() => api.rpgDeleteCampaign(c.id), onDeleted);
            }}
          >
            {isArmed("delete") ? "Sure? Tap again" : "Delete"}
          </button>
        </div>
        {error && <p className="rpg-msg bad">{error}</p>}
      </div>
    </Sheet>
  );
}

/** A Traveller a Traveller campaign can enroll: finished, alive, made on the campaign's pack. */
export function readyTraveller(r: RpgCharacter, c: RpgCampaign): boolean {
  if (r.ruleset !== "traveller") return false;
  const sheet = r.sheet as unknown as {
    pack?: string;
    dead?: boolean;
    lifepath?: { step?: string };
  };
  return sheet.pack === c.rules_pack && sheet.lifepath?.step === "done" && !sheet.dead;
}

/** A job's pitch under its row, at reading size and the full width of the card: the books'
    blurbs run to a long paragraph, which the old one-line caption beside the radio squeezed
    into a dim column. Blank lines in the pitch become paragraphs. It starts folded to its first
    paragraph's first four lines, and offers *Read more* only when that fold actually hides
    something: measured, since how many characters fit four lines turns on the width and the
    owner's text size. */
export function JobPitch({ text, title }: { text: string; title: string }) {
  const paras = text
    .split(/\n\s*\n/)
    .map((t) => t.trim())
    .filter(Boolean);
  const first = useRef<HTMLParagraphElement>(null);
  const [open, setOpen] = useState(false);
  const [hides, setHides] = useState(paras.length > 1);
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new text re-measures
  useLayoutEffect(() => {
    const p = first.current;
    if (!p || open) return;
    const check = () => setHides(paras.length > 1 || p.scrollHeight > p.clientHeight + 1);
    check();
    if (typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(check);
    watch.observe(p);
    return () => watch.disconnect();
  }, [open, paras.length, text]);
  if (paras.length === 0) return null;
  // The clamp stays on until opened, fitting or not, so the measure above sees it.
  return (
    <div className={`rpg-job-pitch${open ? "" : " folded"}`}>
      {paras.map((t, i) => (
        // A pitch's paragraphs never reorder, so their place is their identity.
        // biome-ignore lint/suspicious/noArrayIndexKey: see above
        <p key={i} ref={i === 0 ? first : undefined}>
          {t}
        </p>
      ))}
      {(hides || open) && (
        <button
          type="button"
          className="rpg-job-more"
          aria-expanded={open}
          aria-label={`${open ? "Show less" : "Read more"}: ${title}`}
          onClick={() => setOpen((o) => !o)}
        >
          {open ? "Show less" : "Read more"}
        </button>
      )}
    </div>
  );
}
