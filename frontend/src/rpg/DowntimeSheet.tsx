// Downtime between games (docs/mocks/rpg/hub-d-campaign.html, "Downtime"): a sheet per
// character with the SRD's six actions, two a gap. An action that needs a choice (a track, an
// asset and its cost, a project) asks for it in place; the engine rolls and the result shows.

import { useState } from "react";
import {
  type RpgCampaign,
  type RpgDowntimeAction,
  type RpgDowntimeIn,
  type RpgDowntimeOut,
  api,
} from "../api/client";
import { Sheet } from "../components/Sheet";
import { RulesInfo } from "./RulesInfo";
import { errorText } from "./bits";
import { OUTCOME_WORD } from "./dice";
import { title } from "./game";

const ACTIONS: { id: RpgDowntimeAction; label: string; blurb: string }[] = [
  { id: "recover", label: "Recover", blurb: "Heal harm on a healing clock" },
  { id: "train", label: "Train", blurb: "Mark xp on a track" },
  { id: "vice", label: "Indulge a vice", blurb: "Clear stress, roll for it" },
  { id: "project", label: "Long-term project", blurb: "Tick a project clock" },
  { id: "acquire", label: "Acquire an asset", blurb: "Spend credits" },
  { id: "reduce_heat", label: "Reduce heat", blurb: "Lie low" },
];
const TRACKS = ["insight", "prowess", "resolve", "playbook"];
const ROLL_ACTIONS = [
  "scan",
  "hack",
  "patch",
  "fix",
  "fly",
  "sneak",
  "fight",
  "wreck",
  "sense",
  "lead",
  "bargain",
  "charm",
];

/** What a downtime action did, in a line. */
export function downtimeLine(r: RpgDowntimeOut): string {
  const roll = r.outcome ? `${OUTCOME_WORD[r.outcome]}. ` : "";
  switch (r.action) {
    case "vice":
      return `${roll}Cleared ${r.cleared ?? 0} stress${r.overindulged ? ", and overindulged" : ""}.`;
    case "train":
      return `Marked ${title(String(r.track))} xp (${r.xp ?? 0})${r.advance_ready ? ": ready to advance" : ""}.`;
    case "acquire":
      return `Bought ${r.asset} for ${r.cost} credits; ${r.credits} left.`;
    case "project":
      return `${roll}${r.project} +${r.ticked ?? 0}.`;
    case "reduce_heat":
      return `${roll}Heat down ${r.heat_cut ?? 0}, now ${r.heat}.`;
    default:
      return `${roll}${r.healed ? "Healed." : `Healing +${r.ticked ?? 0}.`}`;
  }
}

export function DowntimeSheet({
  campaign,
  characterId,
  onDone,
  onClose,
}: {
  campaign: RpgCampaign;
  characterId: number;
  onDone: () => void;
  onClose: () => void;
}) {
  const who = campaign.characters.find((c) => c.id === characterId);
  const [open, setOpen] = useState<RpgDowntimeAction | null>(null);
  const [track, setTrack] = useState("prowess");
  const [rollWith, setRollWith] = useState("fix");
  const [asset, setAsset] = useState("");
  const [cost, setCost] = useState(1);
  const [project, setProject] = useState("");
  const [left, setLeft] = useState(who?.downtime_left ?? 0);
  const [result, setResult] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function take(action: RpgDowntimeAction) {
    const act: RpgDowntimeIn = { character_id: characterId, action };
    if (action === "train") act.track = track;
    if (action === "acquire") Object.assign(act, { asset: asset.trim(), cost });
    if (action === "project")
      Object.assign(act, { project: project.trim(), action_used: rollWith });
    if (action === "reduce_heat") act.action_used = rollWith;
    setBusy(true);
    setError("");
    try {
      const out = await api.rpgDowntime(campaign.id, act);
      setResult(downtimeLine(out));
      setLeft(out.left);
      setOpen(null);
      onDone();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const needs = (a: RpgDowntimeAction) =>
    ["train", "acquire", "project", "reduce_heat"].includes(a);

  return (
    <Sheet title={`Downtime for ${who?.name ?? "the crew"}`} onClose={onClose}>
      <p className="rpg-f rpg-sheet-note">
        {left > 0
          ? `${left} action${left === 1 ? "" : "s"} left before the next job.`
          : "No actions left this gap."}{" "}
        <RulesInfo topic="downtime" />
      </p>
      {result && <output className="rpg-msg ok rpg-result">{result}</output>}
      {error && <p className="rpg-msg bad">{error}</p>}
      <div className="rpg-seat-rows">
        {ACTIONS.map((a) => (
          <div key={a.id} className={`rpg-seat-row rpg-dt-row${open === a.id ? " open" : ""}`}>
            <span className="rpg-grow">
              <span className="rpg-t">{a.label}</span>
              <span className="rpg-f">{a.blurb}</span>
            </span>
            <button
              type="button"
              className={`rpg-btn sm${open === a.id ? " pri" : ""}`}
              disabled={busy || left <= 0}
              aria-expanded={needs(a.id) ? open === a.id : undefined}
              // A toggle says which action it opens; its Pick | Close text alone would not.
              aria-label={needs(a.id) ? `${a.label} options` : undefined}
              onClick={() => (needs(a.id) ? setOpen(open === a.id ? null : a.id) : void take(a.id))}
            >
              {open === a.id ? "Close" : "Pick"}
            </button>
            {open === a.id && (
              <div className="rpg-dt-form">
                {a.id === "train" && (
                  <select
                    aria-label="Track"
                    value={track}
                    onChange={(e) => setTrack(e.target.value)}
                  >
                    {TRACKS.map((t) => (
                      <option key={t} value={t}>
                        {title(t)}
                      </option>
                    ))}
                  </select>
                )}
                {a.id === "acquire" && (
                  <>
                    <input
                      aria-label="Asset"
                      placeholder="What to acquire"
                      value={asset}
                      onChange={(e) => setAsset(e.target.value)}
                    />
                    <input
                      aria-label="Cost in credits"
                      type="number"
                      min={1}
                      value={cost}
                      onChange={(e) => setCost(Math.max(1, Number(e.target.value) || 1))}
                    />
                  </>
                )}
                {a.id === "project" && (
                  <input
                    aria-label="Project"
                    placeholder="Name the project"
                    value={project}
                    onChange={(e) => setProject(e.target.value)}
                  />
                )}
                {(a.id === "project" || a.id === "reduce_heat") && (
                  <select
                    aria-label="Roll with"
                    value={rollWith}
                    onChange={(e) => setRollWith(e.target.value)}
                  >
                    {ROLL_ACTIONS.map((r) => (
                      <option key={r} value={r}>
                        {title(r)}
                      </option>
                    ))}
                  </select>
                )}
                <button
                  type="button"
                  className="rpg-btn pri rpg-dt-go"
                  disabled={
                    busy ||
                    (a.id === "acquire" && !asset.trim()) ||
                    (a.id === "project" && !project.trim())
                  }
                  onClick={() => void take(a.id)}
                >
                  {a.label}
                </button>
              </div>
            )}
          </div>
        ))}
      </div>
    </Sheet>
  );
}
