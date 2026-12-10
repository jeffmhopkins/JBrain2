// The owner's composer at the table: the main agent chat's omnibox (owner, 2026-12-08: "borrow
// the chat box from the main agent chat"), built from the same markup and classes so it looks
// and grows the same, with the mode row swapped for Do / Say / Ask. The omnibox itself is bound to the
// home modes, so this reuses its look rather than the component.

import { type CSSProperties, useLayoutEffect, useRef, useState } from "react";
import { SendIcon } from "../components/icons";

export type MoveMode = "do" | "say" | "ask";

export interface ComposerMode<M extends string> {
  id: M;
  label: string;
  placeholder: string;
  /** The server's cap on this tab's text, when it has one. */
  maxLength?: number;
}

export const MOVE_MODES: ComposerMode<MoveMode>[] = [
  { id: "do", label: "Do", placeholder: "What does your character do? This ends your turn." },
  // Talk without ending the turn, as at a real table: say something, then act (2026-12-09).
  { id: "say", label: "Say", placeholder: "Say something in character. Your turn goes on." },
  // Out of character: a rules or lore question the DM answers privately (owner, 2026-12-08).
  {
    id: "ask",
    label: "Ask",
    placeholder: "Ask the DM about the rules or the world…",
    maxLength: 4000,
  },
];

/** A Traveller table's tabs. Speaking is how a Traveller deals with the people in the
    adventure, so a line said ends the turn and the referee answers it, as the guest page
    already plays it: the owner's Say to an NPC waited on a Do before (owner, 2026-12-10). */
export const TRAVELLER_MOVE_MODES: ComposerMode<MoveMode>[] = MOVE_MODES.map((m) =>
  m.id === "say"
    ? { ...m, placeholder: "Say something in character. The referee answers; this ends your turn." }
    : m,
);

interface RpgComposerProps<M extends string> {
  /** The header row's tabs; the table's Do | Say | Ask unless given. */
  modes?: ComposerMode<M>[];
  /** A tab that switches the surface rather than the text (the intake's Edit by hand). */
  onModeChange?: (mode: M) => void;
  inputLabel?: string;
  /** Off when it is not the owner's move: the box shows why instead of taking text. Per mode
   *  when a tab takes text at other times (Ask, any time). */
  enabled: boolean | ((mode: M) => boolean);
  /** Why the box is off, as its placeholder. */
  waiting?: string | ((mode: M) => string);
  busy?: boolean | ((mode: M) => boolean);
  /** Only the header row: the tab in use has a surface of its own above (Edit by hand). */
  collapsed?: boolean;
  onSend: (mode: M, text: string) => Promise<boolean>;
}

const BOX_STYLE = { "--mode": "var(--steel)", "--mode-tint": "var(--steel-tint)" } as CSSProperties;

export function RpgComposer<M extends string = MoveMode>({
  modes,
  onModeChange,
  inputLabel = "Your move",
  enabled: enabledFor,
  waiting: waitingFor,
  busy: busyFor,
  collapsed,
  onSend,
}: RpgComposerProps<M>) {
  const list = (modes ?? MOVE_MODES) as ComposerMode<M>[];
  const [mode, setMode] = useState<M>(() => (list[0] as ComposerMode<M>).id);
  const [text, setText] = useState("");
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // biome-ignore lint/correctness/useExhaustiveDependencies: re-measure when the text changes
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);

  const enabled = typeof enabledFor === "function" ? enabledFor(mode) : enabledFor;
  const waiting = typeof waitingFor === "function" ? waitingFor(mode) : waitingFor;
  const busy = typeof busyFor === "function" ? busyFor(mode) : busyFor;

  async function send() {
    if (!enabled || busy || !text.trim()) return;
    const sent = text;
    // Only what was sent: anything typed while it was out stays.
    if (await onSend(mode, sent)) setText((t) => (t === sent ? "" : t));
  }

  const meta = list.find((m) => m.id === mode) ?? list[0];
  return (
    <div className="dock rpg-dock">
      <div className="omnibox" style={BOX_STYLE}>
        <div className="seg-row" role="tablist" aria-label="Composer">
          {list.map((m) => (
            <button
              key={m.id}
              type="button"
              role="tab"
              aria-selected={m.id === mode}
              className={`seg${m.id === mode ? " seg-on" : ""}`}
              onClick={() => {
                setMode(m.id);
                onModeChange?.(m.id);
              }}
            >
              {m.label}
            </button>
          ))}
        </div>
        <div className="omnibox-body" hidden={collapsed}>
          <textarea
            ref={inputRef}
            className="composer-input"
            placeholder={enabled ? meta?.placeholder : (waiting ?? "Waiting for the table…")}
            value={text}
            maxLength={meta?.maxLength}
            disabled={!enabled}
            onChange={(e) => setText(e.target.value)}
            aria-label={inputLabel}
          />
          <div className="composer-foot">
            <div className="foot-icons">
              <button
                type="button"
                className="icon-btn send-btn"
                aria-label="Send"
                onClick={() => void send()}
                disabled={!enabled || busy || text.trim() === ""}
              >
                <SendIcon size={24} />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
