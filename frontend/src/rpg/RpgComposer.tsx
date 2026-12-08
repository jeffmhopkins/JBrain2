// The owner's composer at the table: the main agent chat's omnibox (owner, 2026-12-08: "borrow
// the chat box from the main agent chat"), built from the same markup and classes so it looks
// and grows the same, with the mode row swapped for Do / Say. The omnibox itself is bound to the
// home modes, so this reuses its look rather than the component.

import { type CSSProperties, useLayoutEffect, useRef, useState } from "react";
import { SendIcon } from "../components/icons";

export type MoveMode = "do" | "say";

const MODES: { id: MoveMode; label: string; placeholder: string }[] = [
  { id: "do", label: "Do", placeholder: "What does your character do?" },
  { id: "say", label: "Say", placeholder: "What does your character say?" },
];

interface RpgComposerProps {
  /** Off when it is not the owner's move: the box shows why instead of taking text. */
  enabled: boolean;
  /** Why the box is off, as its placeholder. */
  waiting?: string;
  busy?: boolean;
  onSend: (mode: MoveMode, text: string) => Promise<boolean>;
}

const BOX_STYLE = { "--mode": "var(--steel)", "--mode-tint": "var(--steel-tint)" } as CSSProperties;

export function RpgComposer({ enabled, waiting, busy, onSend }: RpgComposerProps) {
  const [mode, setMode] = useState<MoveMode>("do");
  const [text, setText] = useState("");
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // biome-ignore lint/correctness/useExhaustiveDependencies: re-measure when the text changes
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);

  async function send() {
    if (!enabled || busy || !text.trim()) return;
    if (await onSend(mode, text)) setText("");
  }

  const meta = MODES.find((m) => m.id === mode) ?? MODES[0];
  return (
    <div className="dock rpg-dock">
      <div className="omnibox" style={BOX_STYLE}>
        <div className="seg-row" role="tablist" aria-label="Move">
          {MODES.map((m) => (
            <button
              key={m.id}
              type="button"
              role="tab"
              aria-selected={m.id === mode}
              className={`seg${m.id === mode ? " seg-on" : ""}`}
              onClick={() => setMode(m.id)}
            >
              {m.label}
            </button>
          ))}
        </div>
        <div className="omnibox-body">
          <textarea
            ref={inputRef}
            className="composer-input"
            placeholder={enabled ? meta?.placeholder : (waiting ?? "Waiting for the table…")}
            value={text}
            disabled={!enabled}
            onChange={(e) => setText(e.target.value)}
            aria-label="Your move"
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
