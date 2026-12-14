// A seat's character as the table sees it mid-game: opened from the play screen's seat strip
// (the owner's view of any seat) and from a guest's own page. The numbers on it are the
// engine's, as the game holds them now; only the owner's view adds the character's campaign
// log, which they can edit.

import type { RpgSeat, TravellerTerm } from "../api/client";
import { Sheet } from "../components/Sheet";
import { CampaignLog } from "./CampaignLog";
import { ATTRIBUTES, Portrait } from "./CharacterView";
import { CharacterVoiceCard } from "./CharacterVoice";
import { Dots } from "./bits";
import { STRESS_MAX, title } from "./game";
import { TravellerSummary } from "./traveller/TravellerSheet";
import { travellerSeatLine, travellerSheet } from "./traveller/body";

export function SeatCharacter({
  seat,
  portraitUrl,
  skills,
  campaignId,
  onClose,
}: {
  seat: RpgSeat;
  portraitUrl: string | null;
  /** The owner's view: the game's campaign, for the character's campaign log. */
  campaignId?: number | undefined;
  /** The pack's skill glossary, for the ⓘ on each skill; a guest's page has none. */
  skills?: Record<string, TravellerTerm> | undefined;
  onClose: () => void;
}) {
  // The owner's view only: a guest's page sets no voices.
  const log = (name: string) =>
    campaignId !== undefined && seat.character_id !== undefined ? (
      <>
        <CharacterVoiceCard id={seat.character_id} />
        <CampaignLog campaignId={campaignId} characterId={seat.character_id} name={name} />
      </>
    ) : null;
  const traveller = travellerSheet(seat);
  if (traveller) {
    const name = seat.sheet?.name ?? traveller.lifepath.name ?? seat.seat;
    const now = travellerSeatLine(seat);
    return (
      <Sheet title={`${name} · Traveller`} onClose={onClose}>
        <div className="rpg-form">
          <section className="rpg-hero">
            <Portrait c={{ name, portrait_url: portraitUrl }} size="lg" />
            {now && <span className="rpg-f rpg-center">{title(now)}</span>}
          </section>
          <TravellerSummary path={traveller.lifepath} terms={{}} skills={skills} />
          {log(name)}
        </div>
      </Sheet>
    );
  }
  const s = seat.sheet;
  const name = s?.name ?? seat.seat;
  const harm = Object.entries(s?.harm ?? {}).flatMap(([level, list]) =>
    list.map((h) => `${h} (${level})`),
  );
  return (
    <Sheet title={s ? `${name} · ${s.playbook}` : name} onClose={onClose}>
      <div className="rpg-form">
        <section className="rpg-hero">
          <Portrait c={{ name, portrait_url: portraitUrl }} size="lg" />
        </section>
        {s && (
          <>
            <section className="rpg-card rpg-pad" aria-label="Actions">
              {Object.entries(ATTRIBUTES).map(([attr, acts]) => (
                <div key={attr} className="rpg-attr">
                  <span className="rpg-label">{title(attr)}</span>
                  <span className="rpg-attr-acts">
                    {acts.map((a) => (
                      <span key={a} className="rpg-act">
                        {title(a)} <Dots n={s.actions[a] ?? 0} />
                      </span>
                    ))}
                  </span>
                </div>
              ))}
            </section>
            <section className="rpg-card rpg-pad">
              <div className="rpg-kv">
                <span className="rpg-f">Stress</span>
                <b>
                  {s.stress}/{STRESS_MAX}
                </b>
              </div>
              <div className="rpg-kv">
                <span className="rpg-f">Harm</span>
                <b>{harm.length ? harm.join(", ") : "None"}</b>
              </div>
              {s.trauma.length > 0 && (
                <div className="rpg-kv">
                  <span className="rpg-f">Trauma</span>
                  <b>{s.trauma.join(", ")}</b>
                </div>
              )}
              <div className="rpg-kv">
                <span className="rpg-f">Abilities</span>
                <b>{s.abilities.join(", ") || "None"}</b>
              </div>
              {s.dead && <p className="rpg-msg bad">Dead.</p>}
            </section>
          </>
        )}
        {log(name)}
      </div>
    </Sheet>
  );
}
