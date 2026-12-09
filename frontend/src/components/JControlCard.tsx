// Settings → Connections → JControl: pairing the box with the owner's PCs, which was
// chat-only until the owner asked for it here (docs/plans/JCONTROL_PLAN.md). Find lists
// the PCs offering to pair, with the fingerprint and squares the PC's Approve prompt
// will show; Pair asks one; the card then re-reads until the PC answers.

import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "../api/client";
import {
  type JControlAccess,
  type JControlState,
  type Offering,
  binaryNote,
  pairingNote,
  swatch,
} from "../jcontrol";

/** How often to re-read while a PC is waiting on Approve, and for how long at most:
 *  JControl's Agent pairing switch turns itself off after two minutes. */
export const WAIT_POLL_MS = 3000;
export const WAIT_LIMIT_MS = 150_000;

export function JControlCard() {
  const [state, setState] = useState<JControlState | null>(null);
  const [offering, setOffering] = useState<Offering | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [write, setWrite] = useState<boolean | null>(null);
  const [text, setText] = useState<JControlAccess["text"] | null>(null);
  const waitingSince = useRef<number | null>(null);

  const load = useCallback(async () => {
    try {
      setState(await api.getJControl());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't reach JControl on the box.");
    }
  }, []);

  useEffect(() => {
    void load();
    // The switch lives in the api's settings, so it reads (and flips) with the sidecar down.
    api
      .getJControlAccess()
      .then((a) => {
        setEnabled(a.enabled);
        setWrite(a.write);
        setText(a.text);
      })
      .catch(() => setEnabled(null));
  }, [load]);

  // Keyed on `state` itself: each read is a new object, so each one schedules the next.
  useEffect(() => {
    const waiting = state?.pcs.some((pc) => !pairingNote(pc).settled) ?? false;
    if (!waiting) {
      waitingSince.current = null;
      return;
    }
    waitingSince.current ??= Date.now();
    if (Date.now() - waitingSince.current > WAIT_LIMIT_MS) return;
    const timer = setTimeout(() => void load(), WAIT_POLL_MS);
    return () => clearTimeout(timer);
  }, [state, load]);

  async function act(key: string, run: () => Promise<unknown>): Promise<void> {
    setBusy(key);
    setError(null);
    try {
      await run();
    } catch (err) {
      setError(err instanceof Error ? err.message : "That didn't work.");
    } finally {
      setBusy(null);
    }
  }

  const find = () => act("find", async () => setOffering(await api.findJControlPcs()));
  const pair = (pc: string) =>
    act(`pair:${pc}`, async () => {
      waitingSince.current = null;
      await api.pairJControlPc(pc);
      await load();
    });
  const forget = (pc: string) =>
    act(`forget:${pc}`, async () => {
      await api.forgetJControlPc(pc);
      await load();
    });
  const setAccess = (change: Partial<JControlAccess>) =>
    act("access", async () => {
      const now = await api.setJControlAccess(change);
      setEnabled(now.enabled);
      setWrite(now.write);
      setText(now.text);
    });
  const update = () =>
    act("update", async () => {
      await api.updateJControl();
      await load();
    });

  const served = new Set(state?.pcs.map((pc) => pc.pc) ?? []);

  return (
    <section className="settings-card">
      <h2 className="settings-label">JControl</h2>
      <p className="settings-meta">
        lets Jerv use your PCs through JControl, only in a chat where you name JControl: list
        their monitors and windows and take screenshots, and, set to Read and write, click, type
        and press keys, asking you first as you set below. On the PC, turn on "Agents from other
        machines on my network" and Agent pairing on JControl's MCP page, then Find and Pair here,
        and press Approve on the PC. Once paired, the box finds the PC on the network by itself,
        even after its address changes, as long as that switch stays on.
      </p>

      <div className="settings-field">
        Jerv's access
        <div className="theme-picker" aria-label="Jerv's access to JControl">
          {[true, false].map((on) => (
            <button
              key={on ? "on" : "off"}
              type="button"
              aria-pressed={enabled === on}
              className={`seg${enabled === on ? " seg-on" : ""}`}
              disabled={enabled === null || busy !== null}
              onClick={() => void setAccess({ enabled: on })}
            >
              {on ? "On" : "Off"}
            </button>
          ))}
        </div>
        {enabled === false && (
          <p className="settings-meta">
            off: Jerv can't see or use JControl. Your PCs stay paired, ready for when you turn it
            back on.
          </p>
        )}
      </div>

      <div className="settings-field">
        What Jerv may do
        <div className="theme-picker" aria-label="What Jerv may do on your PCs">
          {[false, true].map((on) => (
            <button
              key={on ? "write" : "read"}
              type="button"
              aria-pressed={write === on}
              className={`seg${write === on ? " seg-on" : ""}`}
              disabled={write === null || enabled !== true || busy !== null}
              onClick={() => void setAccess({ write: on })}
            >
              {on ? "Read and write" : "Read only"}
            </button>
          ))}
        </div>
        <p className="settings-meta">
          {write
            ? "read and write: Jerv may click, type and press keys on a screen it has looked at. It is told to ask before anything that sends, deletes or can't be undone, and never presses Ctrl+Alt+Del or Ctrl+Shift+Esc. Moving your mouse takes control back."
            : "read only: Jerv can list windows and take screenshots, but can't click, type or press keys."}
        </p>
      </div>

      {write === true && (
        <div className="settings-field">
          Clicks, text and Windows-key shortcuts
          <div className="theme-picker" aria-label="Clicks, text and Windows-key shortcuts">
            {(["ask", "allow"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                aria-pressed={text === mode}
                className={`seg${text === mode ? " seg-on" : ""}`}
                disabled={text === null || enabled !== true || busy !== null}
                onClick={() => void setAccess({ text: mode })}
              >
                {mode === "ask" ? "Ask me first" : "Always allow"}
              </button>
            ))}
          </div>
          <p className="settings-meta">
            {text === "allow"
              ? "always allow: Jerv clicks, types any text and presses shortcuts like Win+R without asking, in every chat. Anything on a screen it looks at could then get it to open Run and run a command on that PC."
              : "ask me first: your own words are typed straight away, and moving the pointer or scrolling never asks. Clicks, any other text, and shortcuts like Win+R wait on an approval card in the chat, where you can approve just once, for 5 or 30 minutes, or for the rest of that chat."}
          </p>
        </div>
      )}

      {state !== null && (
        <div className="settings-value" aria-label="JControl on the box">
          {binaryNote(state)}
        </div>
      )}

      {state?.pcs.map((pc) => {
        const note = pairingNote(pc);
        const last = pc.log.at(-1)?.line;
        return (
          <div key={pc.pc} className="settings-subcard">
            <h3 className="settings-label">{pc.pc}</h3>
            <p className="settings-meta" aria-label={`${pc.pc} pairing`}>
              {note.text}
            </p>
            {last && <p className="settings-meta">{last}</p>}
            <div className="settings-actions">
              <button
                type="button"
                className="seg"
                aria-label={`Pair ${pc.pc} again`}
                disabled={busy !== null || state.binary.version === null}
                onClick={() => void pair(pc.pc)}
              >
                {busy === `pair:${pc.pc}` ? "Asking…" : "Pair again"}
              </button>
              <button
                type="button"
                className="seg"
                aria-label={`Forget ${pc.pc}`}
                disabled={busy !== null}
                onClick={() => void forget(pc.pc)}
              >
                {busy === `forget:${pc.pc}` ? "Forgetting…" : "Forget"}
              </button>
            </div>
          </div>
        );
      })}

      {offering !== null && (
        <div className="settings-subcard">
          <h3 className="settings-label">Offering to pair</h3>
          {offering.pcs.length === 0 ? (
            <p className="settings-meta">
              no PC is offering to pair. Turn on Agent pairing on the PC (it turns itself off after
              two minutes), then Find again.
            </p>
          ) : (
            offering.pcs.map((pc) => (
              <div key={pc.name} className="settings-field">
                <strong>{pc.name}</strong>
                <span className="settings-meta">
                  fingerprint {pc.fingerprint}
                  {pc.squares.length > 0 && " · "}
                  {pc.squares.map((sq, i) => (
                    // biome-ignore lint/suspicious/noArrayIndexKey: a square IS its position; colours repeat.
                    <span key={i}>
                      {i > 0 && ", "}
                      <span
                        aria-hidden="true"
                        style={{
                          display: "inline-block",
                          width: "0.8em",
                          height: "0.8em",
                          marginRight: "0.25em",
                          verticalAlign: "middle",
                          background: swatch(sq),
                          border: "1px solid var(--border)",
                        }}
                      />
                      {sq}
                    </span>
                  ))}
                </span>
                <button
                  type="button"
                  className="seg"
                  aria-label={`Pair ${pc.name}`}
                  disabled={busy !== null || served.has(pc.name)}
                  onClick={() => void pair(pc.name)}
                >
                  {served.has(pc.name)
                    ? "Listed above"
                    : busy === `pair:${pc.name}`
                      ? "Asking…"
                      : "Pair"}
                </button>
              </div>
            ))
          )}
        </div>
      )}

      <div className="settings-actions">
        <button
          type="button"
          className="seg"
          disabled={busy !== null || state?.binary.version == null}
          onClick={() => void find()}
        >
          {busy === "find" ? "Looking…" : "Find PCs"}
        </button>
        <button
          type="button"
          className="seg"
          disabled={busy !== null || state === null}
          onClick={() => void update()}
        >
          {busy === "update" ? "Checking…" : "Check for a new JControl"}
        </button>
      </div>

      {error !== null && (
        <p className="settings-meta" role="alert" style={{ color: "var(--danger)" }}>
          {error}
        </p>
      )}
    </section>
  );
}
