// The owner's composer at the table: the main agent chat's omnibox (owner, 2026-12-08: "borrow
// the chat box from the main agent chat"), built from the same markup and classes so it looks
// and grows the same, with the mode row swapped for the table's own: Turn | Table | Ask, each
// with an icon and its own colour as the chat's modes have (mock
// `docs/mocks/rpg/composer-turn-table-ask.html`, owner, 2026-12-10). The omnibox itself is bound
// to the home modes, so this reuses its look rather than the component.

import { type CSSProperties, type ReactNode, useLayoutEffect, useRef, useState } from "react";
import { ArrowRightIcon, HelpIcon, SendIcon, UsersIcon } from "../components/icons";

export type MoveMode = "turn" | "table" | "ask";

export interface ComposerMode<M extends string> {
  id: M;
  label: string;
  placeholder: string;
  /** The server's cap on this tab's text, when it has one. */
  maxLength?: number;
  icon?: (p: { size?: number }) => ReactNode;
  /** The tab's colour token (steel, amber, violet); steel when unset. */
  tone?: "steel" | "amber" | "violet";
  /** One line beside the send button: what sending in this tab does. */
  hint?: string;
}

export const MOVE_MODES: ComposerMode<MoveMode>[] = [
  {
    id: "turn",
    label: "Turn",
    placeholder: "What does your character do, and say? This ends your turn.",
    icon: ArrowRightIcon,
    tone: "steel",
    hint: "Ends your turn",
  },
  // Out of character, to the people and AIs at the table; never ends a turn (owner, 2026-12-10).
  {
    id: "table",
    label: "Table",
    placeholder: "Talk to the table, out of character…",
    icon: UsersIcon,
    tone: "amber",
    hint: "Out of character · your turn stays open",
    maxLength: 4000,
  },
  // A rules, allowed-actions or lore question the GM answers privately (owner, 2026-12-08).
  {
    id: "ask",
    label: "Ask",
    placeholder: "Ask the GM about the rules, what's allowed, or the setting…",
    icon: HelpIcon,
    tone: "violet",
    hint: "Only you see this · any time",
    maxLength: 4000,
  },
];

interface RpgComposerProps<M extends string> {
  /** The header row's tabs; the table's Turn | Table | Ask unless given. */
  modes?: ComposerMode<M>[];
  /** A row between the tabs and the text for the tab in use (Table's *To*). */
  extra?: (mode: M) => ReactNode;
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
  /** Left of the send button in the foot: the game's context meter. */
  foot?: ReactNode;
}

function toneStyle(tone: ComposerMode<string>["tone"] = "steel"): CSSProperties {
  return { "--mode": `var(--${tone})`, "--mode-tint": `var(--${tone}-tint)` } as CSSProperties;
}

export function RpgComposer<M extends string = MoveMode>({
  modes,
  extra,
  onModeChange,
  inputLabel = "Your move",
  enabled: enabledFor,
  waiting: waitingFor,
  busy: busyFor,
  collapsed,
  onSend,
  foot,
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
      <div className="omnibox" style={toneStyle(meta?.tone)}>
        <div className="seg-row" role="tablist" aria-label="Composer">
          {list.map((m) => (
            <button
              key={m.id}
              type="button"
              role="tab"
              aria-selected={m.id === mode}
              className={`seg${m.id === mode ? " seg-on" : ""}`}
              style={m.id === mode ? toneStyle(m.tone) : undefined}
              onClick={() => {
                setMode(m.id);
                onModeChange?.(m.id);
              }}
            >
              {m.icon && <span className="seg-ic">{m.icon({ size: 18 })}</span>}
              {m.label}
            </button>
          ))}
        </div>
        <div className="omnibox-body" hidden={collapsed}>
          {extra?.(mode)}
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
            {meta?.hint && <span className="rpg-compose-hint">{meta.hint}</span>}
            {foot}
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
