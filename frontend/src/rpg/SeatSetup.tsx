// Set the table (docs/mocks/rpg/c-director.html, "New game"): the job, the game master, and each
// crew seat as Me, a persona or empty. The owner holds at most one seat; with none, the table is
// AI only and the owner watches. The server re-checks all of it (create_game), so a refusal shows here.

import { useEffect, useState } from "react";
import {
  type RpgCampaign,
  type RpgPersona,
  type RpgPlot,
  type RpgSeatIn,
  api,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import { Sheet } from "../components/Sheet";
import { RulesInfo } from "./RulesInfo";
import { Face, PickRow, errorText } from "./bits";
import { title } from "./game";

const SEATS = ["s1", "s2", "s3", "s4"] as const;
const KIND_WORD: Record<string, string> = {
  starter: "Starter",
  mid: "Mid",
  end: "End",
  one_off: "One-off",
};

interface SeatPick {
  character_id: number | null;
  kind: "owner" | "persona" | "empty";
  persona: string;
}

export function SeatSetup({
  campaign,
  plot,
  onStarted,
  onClose,
}: {
  campaign: RpgCampaign;
  plot: RpgPlot | null;
  onStarted: (gameId: number) => void;
  onClose: () => void;
}) {
  useBackLayer(onClose);
  // A Traveller table plays an adventure under a referee, not jobs under a GM.
  const traveller = campaign.ruleset === "traveller";
  const [personas, setPersonas] = useState<RpgPersona[]>([]);
  // The table's own game master (owner, 2026-12-09), whatever the owner has named it.
  const [gm, setGm] = useState("game_master");
  const [gmOpen, setGmOpen] = useState(false);
  const crew = campaign.characters.filter((c) => !c.out);
  const [seats, setSeats] = useState<SeatPick[]>(() =>
    SEATS.map((_, i) => {
      const who = crew[i];
      return who
        ? { character_id: who.id, kind: i === 0 ? "owner" : "persona", persona: "crew" }
        : { character_id: null, kind: "empty", persona: "crew" };
    }),
  );
  const [kind, setKind] = useState(plot?.kind ?? campaign.kinds[0] ?? "starter");
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    let live = true;
    api
      .rpgPersonas()
      .then((p) => live && setPersonas(p))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  function set(i: number, change: Partial<SeatPick>) {
    setSeats((prev) =>
      prev.map((s, j) => {
        if (j === i) return { ...s, ...change };
        // One seat is the owner's at most: taking another hands this one to a persona.
        if (change.kind === "owner" && s.kind === "owner") return { ...s, kind: "persona" };
        return s;
      }),
    );
  }

  const filled = seats.filter((s) => s.kind !== "empty" && s.character_id !== null);
  const aiOnly = !seats.some((s) => s.kind === "owner" && s.character_id !== null);
  const label = (name: string) => personas.find((p) => p.name === name)?.label ?? name;
  const players = personas.filter((p) => p.roles.includes("player"));

  async function start() {
    setStarting(true);
    setError("");
    const body: RpgSeatIn[] = seats.map((s, i) =>
      s.kind === "empty" || s.character_id === null
        ? { seat: SEATS[i] as string, kind: "empty" }
        : {
            seat: SEATS[i] as string,
            kind: s.kind,
            character_id: s.character_id,
            ...(s.kind === "persona" ? { persona: s.persona } : {}),
          },
    );
    try {
      const id = await api.rpgCampaignGame(campaign.id, {
        kind,
        gm_persona: gm,
        seats: body,
        ...(plot ? { plot: plot.id, title: plot.title } : {}),
      });
      onStarted(id);
    } catch (e) {
      setError(errorText(e));
      setStarting(false);
    }
  }

  return (
    <main className="screen-body rpg-screen">
      <header className="rpg-head rpg-head-flush">
        <span className="rpg-head-t">New game</span>
      </header>
      <section className="rpg-card rpg-pad">
        <span className="rpg-label">{traveller ? "Adventure" : "Job"}</span>
        <span className="rpg-t">
          {plot ? plot.title : traveller ? "The referee's own" : "A job of the GM's making"}
        </span>
        <span className="rpg-f">{plot ? plot.pitch : campaign.setting_name}</span>
        {!plot && campaign.kinds.length > 1 && (
          <div className="seg-row rpg-mini" role="radiogroup" aria-label="Kind of game">
            {campaign.kinds.map((k) => (
              <button
                key={k}
                type="button"
                // biome-ignore lint/a11y/useSemanticElements: a styled segment; a native radio can't carry this 44px button layout.
                role="radio"
                aria-checked={kind === k}
                className={`seg${kind === k ? " seg-on" : ""}`}
                onClick={() => setKind(k)}
              >
                {KIND_WORD[k] ?? title(k)}
              </button>
            ))}
          </div>
        )}
      </section>

      <span className="rpg-label">Table</span>
      <section className="rpg-card rpg-rows">
        <div className="rpg-seat-row">
          <Face name={label(gm)} gm />
          <span className="rpg-grow">
            <span className="rpg-t">
              {traveller ? "Referee" : "Game master"}: {label(gm)}
            </span>
            <span className="rpg-f">Runs the world, never rolls</span>
          </span>
          <button type="button" className="rpg-btn sm" onClick={() => setGmOpen(true)}>
            Change
          </button>
        </div>
      </section>

      <span className="rpg-label rpg-with-info">
        Crew
        <RulesInfo topic={traveller ? "travellerSeats" : "seats"} />
      </span>
      <section className="rpg-card rpg-rows">
        {seats.map((s, i) => {
          const who = crew.find((c) => c.id === s.character_id);
          return (
            <div key={SEATS[i]} className={`rpg-seat-block${who ? "" : " empty"}`}>
              {who ? (
                <Face name={who.name} />
              ) : (
                <span className="rpg-av rpg-av-empty" aria-hidden="true" />
              )}
              <div className="rpg-grow rpg-seat-pick">
                <span className="rpg-label">
                  Seat {i + 1}
                  {s.kind === "owner" && who ? " · you" : ""}
                </span>
                <select
                  aria-label={`Seat ${i + 1} character`}
                  value={s.character_id ?? ""}
                  onChange={(e) =>
                    set(
                      i,
                      e.target.value
                        ? {
                            character_id: Number(e.target.value),
                            kind: s.kind === "empty" ? "persona" : s.kind,
                          }
                        : { character_id: null, kind: "empty" },
                    )
                  }
                >
                  <option value="">Nobody</option>
                  {crew.map((c) => (
                    <option
                      key={c.id}
                      value={c.id}
                      disabled={seats.some((o, j) => j !== i && o.character_id === c.id)}
                    >
                      {c.name} · {c.playbook ?? "Traveller"}
                    </option>
                  ))}
                </select>
                {who && (
                  <div
                    className="seg-row rpg-mini rpg-plays"
                    role="radiogroup"
                    aria-label={`Seat ${i + 1} plays as`}
                  >
                    {(["owner", "persona", "empty"] as const).map((k) => (
                      <button
                        key={k}
                        type="button"
                        // biome-ignore lint/a11y/useSemanticElements: a styled segment; a native radio can't carry this 44px button layout.
                        role="radio"
                        aria-checked={s.kind === k}
                        className={`seg${s.kind === k ? " seg-on" : ""}`}
                        onClick={() => {
                          if (k !== "empty") return set(i, { kind: k });
                          set(i, { kind: k, character_id: null });
                          // Empty takes this group off the screen; focus moves to the seat's
                          // select rather than falling to the page.
                          document
                            .querySelector<HTMLSelectElement>(
                              `select[aria-label="Seat ${i + 1} character"]`,
                            )
                            ?.focus();
                        }}
                      >
                        {k === "owner" ? "Me" : k === "persona" ? "Persona" : "Empty"}
                      </button>
                    ))}
                  </div>
                )}
                {s.kind === "persona" && who && (
                  <select
                    aria-label={`Seat ${i + 1} persona`}
                    value={s.persona}
                    onChange={(e) => set(i, { persona: e.target.value })}
                  >
                    {players.map((p) => (
                      <option key={p.name} value={p.name}>
                        Played by {p.label}
                      </option>
                    ))}
                  </select>
                )}
              </div>
            </div>
          );
        })}
      </section>
      {crew.length < 2 && (
        <p className="rpg-msg">Enroll at least two characters in the campaign to start a game.</p>
      )}
      <p className="rpg-note">
        {aiOnly
          ? "No human seat: the crew plays itself. You can watch, pause, or take any seat."
          : "The game waits for you on your turns. Pick it up any time."}
      </p>
      {error && <p className="rpg-msg bad">{error}</p>}
      <button
        type="button"
        className="rpg-btn pri"
        disabled={starting || filled.length < 2}
        onClick={() => void start()}
      >
        {starting ? "Starting…" : aiOnly ? "Start AI-only game" : "Start the job"}
      </button>

      {gmOpen && (
        <Sheet title="Game master" onClose={() => setGmOpen(false)}>
          <p className="rpg-f rpg-sheet-note">Who runs the world this game.</p>
          <div className="rpg-picks">
            {personas
              .filter((p) => p.roles.includes("gm"))
              .map((p) => (
                <PickRow
                  key={p.name}
                  lead={<Face name={p.label} gm />}
                  t={p.label}
                  on={gm === p.name}
                  onClick={() => {
                    setGm(p.name);
                    setGmOpen(false);
                  }}
                />
              ))}
          </div>
        </Sheet>
      )}
    </main>
  );
}
