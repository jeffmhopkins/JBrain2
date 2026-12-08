// A campaign (docs/mocks/rpg/hub-d-campaign.html, picked 2026-12-08): everything between games
// on one screen. The setting, ship and stage; the threads with their clocks (a proposed one the
// crew can choose); the crew with stress and downtime, each with the swipe menu; the jobs the
// setting offers at this stage; and Downtime and Set the table at the foot.

import { useCallback, useEffect, useState } from "react";
import {
  type RpgCampaign,
  type RpgCharacter,
  type RpgPlot,
  type RpgRecap,
  type RpgStage,
  api,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import { Sheet } from "../components/Sheet";
import { type RailAction, SwipeRow } from "../components/SwipeRow";
import { ChevronRightIcon, PencilIcon } from "../components/icons";
import { DowntimeSheet } from "./DowntimeSheet";
import { ClockChip, errorText } from "./bits";
import { title } from "./game";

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
  onOpenCharacter: (id: number) => void;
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
  const canEnrol = roster.filter((r) => r.setting === c.setting && !enrolled.has(r.id));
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
          onOpenCharacter(cid);
        },
      },
    ];
    if (c?.downtime_open && left > 0 && !isOut) {
      out.unshift({
        key: "downtime",
        label: "downtime",
        tone: "archive",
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
      </header>
      {error && <p className="rpg-msg bad">{error}</p>}

      <section className="rpg-card rpg-pad">
        <div className="rpg-kv">
          <span className="rpg-f">{c.setting_name}</span>
          {c.ship && (
            <b>
              {c.ship.name} · {c.ship.credits} credits · heat {c.ship.heat}
            </b>
          )}
        </div>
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
      </section>

      {c.threads.length > 0 && (
        <>
          <span className="rpg-label">Threads</span>
          <div className="rpg-clocks rpg-clocks-flat">
            {c.threads.map((t) =>
              t.status === "proposed" ? (
                <button
                  key={t.id}
                  type="button"
                  className="rpg-chip"
                  disabled={busy}
                  onClick={() => void act(() => api.rpgChooseThread(c.id, t.id))}
                >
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
            open={rail === x.id}
            onOpenChange={(o) => setRail(o ? x.id : null)}
            onTap={() => onOpenCharacter(x.id)}
            actions={crewActions(x.id, x.downtime_left, x.out)}
          >
            {portrait(x.id) ? (
              <img className="rpg-portrait sm" src={portrait(x.id) as string} alt="" />
            ) : (
              <span className="rpg-av" aria-hidden="true">
                {x.name.charAt(0).toUpperCase()}
              </span>
            )}
            <span className="rpg-grow">
              <span className="rpg-t">
                {x.name} · {x.playbook}
              </span>
              <span className="rpg-f">
                {x.out
                  ? "Out of play"
                  : c.downtime_open
                    ? `${x.downtime_left} downtime left`
                    : "Ready"}
              </span>
            </span>
            <ChevronRightIcon size={16} />
          </SwipeRow>
        ))}
      </section>
      {canEnrol.length > 0 && (
        <button type="button" className="rpg-btn" onClick={() => setEnrolling(true)}>
          Enrol a character
        </button>
      )}

      <span className="rpg-label">Next job</span>
      <section className="rpg-card rpg-swipe-list" aria-label="Jobs">
        {plots.length === 0 && (
          <p className="rpg-empty">Jerv makes the next job from where the campaign stands.</p>
        )}
        {plots.map((p) => (
          <button
            key={p.id}
            type="button"
            className={`rpg-row${chosen?.id === p.id ? " on" : ""}`}
            aria-pressed={chosen?.id === p.id}
            onClick={() => setPlot(p.id)}
          >
            <span className="rpg-grow">
              <span className="rpg-t">{p.title}</span>
              <span className="rpg-f">
                {KIND_WORD[p.kind] ?? title(p.kind)} ·{" "}
                {p.sessions === 1 ? "1 session" : `${p.sessions} sessions`}
              </span>
            </span>
            {chosen?.id === p.id && <span aria-hidden="true">✓</span>}
          </button>
        ))}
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
        <button
          type="button"
          className="rpg-btn"
          disabled={!c.downtime_open}
          onClick={() => setPickDowntime(true)}
        >
          {c.downtime_open ? "Downtime" : "No downtime now"}
        </button>
        <button type="button" className="rpg-btn pri" onClick={() => onSetTable(c, chosen)}>
          Set the table
        </button>
      </div>

      {pickDowntime && (
        <Sheet title="Downtime" onClose={() => setPickDowntime(false)}>
          <p className="rpg-f rpg-sheet-note">Two actions each between jobs. Whose turn?</p>
          <div className="rpg-seat-rows">
            {c.characters
              .filter((x) => !x.out)
              .map((x) => (
                <button
                  key={x.id}
                  type="button"
                  className="rpg-row"
                  disabled={x.downtime_left <= 0}
                  onClick={() => {
                    setPickDowntime(false);
                    setDowntimeFor(x.id);
                  }}
                >
                  <span className="rpg-grow rpg-t">
                    {x.name} · {x.playbook}
                  </span>
                  <span className="rpg-f">{x.downtime_left} left</span>
                </button>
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
      {enrolling && (
        <Sheet title="Enrol a character" onClose={() => setEnrolling(false)}>
          <div className="rpg-seat-rows">
            {canEnrol.map((r) => (
              <button
                key={r.id}
                type="button"
                className="rpg-row"
                disabled={busy}
                onClick={() => {
                  setEnrolling(false);
                  void act(() => api.rpgEnrol(c.id, r.id));
                }}
              >
                <span className="rpg-grow rpg-t">
                  {r.name} · {r.sheet.playbook}
                </span>
              </button>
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
            <div className="rpg-seat-rows">
              {open.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  className="rpg-row"
                  onClick={() => {
                    setMoving(null);
                    void act(() => api.rpgStage(c.id, "end", t.id));
                  }}
                >
                  <span className="rpg-grow rpg-t">{t.name}</span>
                </button>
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
