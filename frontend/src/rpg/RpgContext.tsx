// The game's context meter and its sheet (owner, 2026-12-12): like the agent chat's meter at the
// composer foot, a tap opens a sheet with how full the GM's and each crew seat's context was on
// its last call, the switch that keeps every call's thinking in the game, and how hard each kind
// of call thinks.

import { useState } from "react";
import {
  type RpgEffortLevel,
  type RpgEffortName,
  type RpgGame,
  type RpgPersona,
  type RpgThinking,
  type RpgVoiceContext,
  api,
} from "../api/client";
import { Sheet } from "../components/Sheet";
import { SpeakerIcon } from "../components/icons";
import { seatName, speaker } from "./game";

/** "850", "12.3k", "512k", "1M": terse, as the agent chat's meter. */
export function fmtTokens(n: number): string {
  if (n < 1000) return String(n);
  if (n >= 999_500) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  const k = n / 1000;
  return `${k < 10 ? k.toFixed(1) : Math.round(k)}k`;
}

/** What the voice holds after its last call: the prompt it read and what it wrote. */
const held = (c: RpgVoiceContext) => c.prompt + c.out;

/** The share of the window, 0 to 100; 0 when the window is unknown. */
function pct(c: RpgVoiceContext): number {
  return c.window > 0 ? Math.min(100, Math.round((held(c) / c.window) * 100)) : 0;
}

/** The meter in the composer foot: the GM's context, which is the largest at the table. */
export function RpgContextMeter({
  game,
  open,
  onOpen,
}: {
  game: RpgGame;
  open: boolean;
  onOpen: () => void;
}) {
  const gm = game.state.context?.gm;
  const p = gm ? pct(gm) : 0;
  return (
    <button
      type="button"
      className="ctx-meter rpg-ctx-meter"
      aria-haspopup="dialog"
      aria-expanded={open}
      aria-label={
        gm
          ? `GM context: ${held(gm)} of ${gm.window || "unknown"} tokens. Opens context and thinking`
          : "Context and thinking"
      }
      onClick={onOpen}
    >
      <span className="ctx-bar" aria-hidden="true">
        <span className="ctx-fill ctx-fill-base" style={{ width: `${p}%` }} />
      </span>
      <span className="ctx-text">
        {gm
          ? `GM ${fmtTokens(held(gm))}${gm.window ? `/${fmtTokens(gm.window)} · ${p}%` : ""}`
          : "Context"}
      </span>
    </button>
  );
}

const EFFORT_ROWS: { name: RpgEffortName; label: string; note: string }[] = [
  { name: "gm", label: "GM", note: "Every turn the GM or referee takes" },
  { name: "seat", label: "AI crew", note: "Each AI seat's move, and its answer to a crewmate" },
  { name: "ask", label: "Ask", note: "Your side questions to the GM" },
  { name: "talk", label: "Table talk", note: "Answers to your out-of-character talk" },
];

const LEVEL_WORD: Record<RpgEffortLevel, string> = {
  none: "Off",
  low: "Low",
  medium: "Med",
  high: "High",
};

export function RpgContextSheet({
  game,
  personas,
  thinking,
  onThinking,
  onClose,
  onVoices,
  onCast,
  save = api.rpgSetThinking,
}: {
  game: RpgGame;
  personas: RpgPersona[];
  /** Null while the first read is out. */
  thinking: RpgThinking | null;
  onThinking: (t: RpgThinking) => void;
  onClose: () => void;
  /** Opens the table's voices, where the game reads aloud. */
  onVoices?: () => void;
  /** Opens this campaign's NPCs and the voice each speaks in. */
  onCast?: () => void;
  /** Injected in tests. */
  save?: typeof api.rpgSetThinking;
}) {
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const voices = [
    { key: "gm", name: speaker("gm", game, personas) },
    ...game.state.seats
      // Only seats a model plays make calls: the owner's and a guest's never would.
      .filter((s) => s.seat !== "gm" && s.kind === "persona")
      .map((s) => ({ key: s.seat, name: seatName(s, personas) })),
  ];

  async function put(body: Parameters<typeof api.rpgSetThinking>[0]) {
    setSaving(true);
    setError("");
    try {
      onThinking(await save(body));
    } catch {
      setError("That didn't save. Try again.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Sheet title="Context and thinking" onClose={onClose}>
      {onVoices && (
        <button type="button" className="rpg-btn rpg-voices-btn" onClick={onVoices}>
          <SpeakerIcon size={16} />
          Voices: Vesper and NPCs
        </button>
      )}
      {onCast && (
        <button type="button" className="rpg-btn rpg-voices-btn" onClick={onCast}>
          <SpeakerIcon size={16} />
          Cast: this campaign's NPCs
        </button>
      )}
      <span className="rpg-label">Context, as of each one's last call</span>
      <section className="rpg-card rpg-rows">
        {voices.map((v) => {
          const c = game.state.context?.[v.key];
          return (
            <div key={v.key} className="rpg-ctx-row">
              <span className="rpg-t">{v.name}</span>
              {c ? (
                <>
                  <span className="ctx-bar" aria-hidden="true">
                    <span className="ctx-fill ctx-fill-base" style={{ width: `${pct(c)}%` }} />
                  </span>
                  <span className="rpg-f">
                    {fmtTokens(held(c))}
                    {c.window ? ` of ${fmtTokens(c.window)} (${pct(c)}%)` : ""} ·{" "}
                    {fmtTokens(c.cached)} from cache · wrote {fmtTokens(c.out)} · thinking{" "}
                    {c.effort}
                  </span>
                </>
              ) : (
                <span className="rpg-f">No call yet</span>
              )}
            </div>
          );
        })}
      </section>

      <span className="rpg-label">Thinking</span>
      <section className="rpg-card rpg-rows">
        <div className="rpg-ctx-switch">
          <span className="rpg-grow">
            <span className="rpg-t">Show thinking</span>
            <span className="rpg-f">
              Every call's thinking appears in the game, for you only. From the next call on.
            </span>
          </span>
          <button
            type="button"
            role="switch"
            aria-checked={thinking?.show ?? false}
            aria-label="Show thinking"
            className={`rpg-switch${thinking?.show ? " on" : ""}`}
            disabled={!thinking || saving}
            onClick={() => void put({ show: !thinking?.show })}
          >
            <span className="rpg-knob" />
          </button>
        </div>
        {EFFORT_ROWS.map((row) => {
          const e = thinking?.efforts[row.name];
          const now = e ? (e.override ?? e.default) : null;
          return (
            <div key={row.name} className="rpg-ctx-effort">
              <span className="rpg-t">{row.label}</span>
              <span className="rpg-f">{row.note}</span>
              <div
                className="seg-row rpg-mini"
                role="radiogroup"
                aria-label={`${row.label} thinking`}
              >
                {(e?.levels ?? (["none", "low", "medium", "high"] as RpgEffortLevel[])).map((l) => (
                  <button
                    key={l}
                    type="button"
                    // biome-ignore lint/a11y/useSemanticElements: a styled segment, as the game's other pickers.
                    role="radio"
                    aria-checked={now === l}
                    className={`seg${now === l ? " seg-on" : ""}`}
                    disabled={!e || saving}
                    onClick={() =>
                      void put({ efforts: { [row.name]: l === e?.default ? null : l } })
                    }
                  >
                    {LEVEL_WORD[l]}
                    {e?.default === l ? " ·" : ""}
                  </button>
                ))}
              </div>
            </div>
          );
        })}
        <span className="rpg-f">· marks the shipped level.</span>
      </section>
      {error && <p className="rpg-msg bad">{error}</p>}
    </Sheet>
  );
}
