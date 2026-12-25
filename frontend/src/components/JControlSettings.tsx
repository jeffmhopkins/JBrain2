// JControl, in its two homes (docs/plans/JCONTROL_PLAN.md, DESIGN.md "Server settings and
// Device settings"): what jerv may do on the owner's PCs is a Server settings → Connections
// line, because it is the assistant's reach; pairing the PCs is Device settings → PCs, because
// a PC is a thing on the desk. Find lists the PCs offering to pair, with the fingerprint and
// squares the PC's Approve prompt will show; Pair asks one; the list then re-reads until the
// PC answers.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";

import { api } from "../api/client";
import {
  type JControlAccess,
  type JControlPc,
  type JControlState,
  type Offering,
  binaryNote,
  pairingNote,
  swatch,
} from "../jcontrol";
import { PickOne } from "./PickOne";
import { SettingSwitch } from "./SettingsControls";
import { SettingLine, SettingsSub } from "./SettingsList";

/** How often to re-read while a PC is waiting on Approve, and for how long at most:
 *  JControl's Agent pairing switch turns itself off after two minutes. */
export const WAIT_POLL_MS = 3000;
export const WAIT_LIMIT_MS = 150_000;

export const JCONTROL_CAUTION = "Anything on a screen it reads could get it to run a command.";

/** The access switch lives in the api's settings, so it reads (and flips) with the sidecar
 *  down. Held by the screen, whose closed Connections row shows whether it is on. */
export function useJControlAccess() {
  const [access, setAccessState] = useState<JControlAccess | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api
      .getJControlAccess()
      .then((a) => {
        if (live) setAccessState(a);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);
  async function change(patch: Partial<JControlAccess>): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      setAccessState(await api.setJControlAccess(patch));
    } catch (err) {
      setError(err instanceof Error ? err.message : "That didn't work.");
    } finally {
      setBusy(false);
    }
  }
  return { access, busy, error, change };
}

export type JControlAccessState = ReturnType<typeof useJControlAccess>;

/** True while jerv may click and type with no approval: the setting the caution is for. */
export function jcontrolUnasked(a: JControlAccess | null): boolean {
  return a?.enabled === true && a.write && a.text === "allow";
}

export function jcontrolSummary(a: JControlAccess | null): string {
  if (a === null) return "…";
  if (!a.enabled) return "Off";
  if (!a.write) return "Read only";
  return a.text === "allow" ? "Always allow" : "Ask me first";
}

export function JControlAccessLine({ j }: { j: JControlAccessState }): ReactNode {
  const { access, busy } = j;
  const enabled = access?.enabled ?? null;
  const write = access?.write ?? null;
  const text = access?.text ?? null;
  return (
    <>
      <SettingSwitch
        title="JControl"
        sub="Only in a chat where you name JControl. Moving your mouse takes control back. Pairing PCs is in Device settings → PCs."
        checked={enabled}
        disabled={busy}
        onChange={(on) => void j.change({ enabled: on })}
      >
        {enabled === false && (
          <p className="settings-meta">
            Off: jerv can't see or use JControl. Your PCs stay paired, ready for when you turn it
            back on.
          </p>
        )}
        {j.error !== null && (
          <p className="settings-meta" role="alert" style={{ color: "var(--danger)" }}>
            {j.error}
          </p>
        )}
      </SettingSwitch>
      <SettingLine
        id="jcontrol"
        title="What jerv may do"
        value={jcontrolSummary(access)}
        hint={enabled === false ? "Turn JControl on to change it." : undefined}
      >
        <PickOne
          label="What Jerv may do on your PCs"
          value={write === null ? null : write ? "write" : "read"}
          onPick={(k) => void j.change({ write: k === "write" })}
          options={(["read", "write"] as const).map((key) => ({
            key,
            label: key === "write" ? "Read and write" : "Read only",
            disabled: write === null || enabled !== true || busy,
          }))}
        />
        <p className="settings-meta">
          {write
            ? "Read and write: jerv may click, type and press keys on a screen it has looked at. It asks before anything that sends, deletes or can't be undone, and never presses Ctrl+Alt+Del or Ctrl+Shift+Esc."
            : "Read only: jerv can list windows and take screenshots, but can't click, type or press keys."}
        </p>
        {write === true && (
          <>
            <PickOne
              label="Clicks, text and Windows-key shortcuts"
              value={text}
              onPick={(mode) => void j.change({ text: mode })}
              options={(["ask", "allow"] as const).map((mode) => ({
                key: mode,
                label: mode === "ask" ? "Ask me first" : "Always allow",
                disabled: text === null || enabled !== true || busy,
              }))}
            />
            <p className="settings-meta">
              {text === "allow"
                ? "Always allow: jerv clicks, types any text and presses shortcuts like Win+R without asking, in every chat."
                : "Ask me first: your own words are typed straight away; clicks, other text and shortcuts like Win+R wait on an approval card in the chat, for once, 5 or 30 minutes, or the rest of that chat."}
            </p>
            {jcontrolUnasked(access) && <p className="sl-hint">{JCONTROL_CAUTION}</p>}
          </>
        )}
      </SettingLine>
    </>
  );
}

/** A PC's pairing in a word or two, for its closed line. */
function pairingShort(pc: JControlPc): string {
  switch (pc.pairing) {
    case "paired":
      return "Paired";
    case "waiting":
      return "Waiting on Approve";
    case "declined":
      return "Declined";
    case "failed":
      return "Failed";
    default:
      return pc.running ? "Starting…" : "Not running";
  }
}

/** Device settings → PCs: the paired PCs, one line each, and pairing a new one. */
export function JControlPairing(): ReactNode {
  const [state, setState] = useState<JControlState | null>(null);
  const [offering, setOffering] = useState<Offering | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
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
  const update = () =>
    act("update", async () => {
      await api.updateJControl();
      await load();
    });

  const served = new Set(state?.pcs.map((pc) => pc.pc) ?? []);

  return (
    <>
      <SettingsSub title="Paired through JControl" />
      {state?.pcs.map((pc) => {
        const note = pairingNote(pc);
        const last = pc.log.at(-1)?.line;
        return (
          <SettingLine key={pc.pc} id={`pc:${pc.pc}`} title={pc.pc} value={pairingShort(pc)}>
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
          </SettingLine>
        );
      })}
      <SettingLine
        id="pc:add"
        title="Pair a PC"
        hint={
          <>
            On the PC, turn on "Agents from other machines on my network" and Agent pairing on
            JControl's MCP page (it turns itself off after two minutes), then Find, Pair, and
            Approve on the PC. Once paired the box finds it by itself, even after its address
            changes.
          </>
        }
      >
        {offering !== null &&
          (offering.pcs.length === 0 ? (
            <p className="settings-meta">
              No PC is offering to pair. Turn on Agent pairing on the PC, then Find again.
            </p>
          ) : (
            offering.pcs.map((pc) => (
              <div key={pc.name} className="sl-item">
                <span className="sl-item-t">
                  {pc.name}
                  <span className="sl-item-s">
                    fingerprint {pc.fingerprint}
                    {pc.squares.length > 0 && " · "}
                    {pc.squares.map((sq, i) => (
                      // biome-ignore lint/suspicious/noArrayIndexKey: a square IS its position; colors repeat.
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
          ))}
        <div className="settings-actions">
          <button
            type="button"
            className="seg"
            disabled={busy !== null || state?.binary.version == null}
            onClick={() => void find()}
          >
            {busy === "find" ? "Looking…" : "Find PCs"}
          </button>
        </div>
      </SettingLine>
      <SettingLine
        id="pc:jcontrol"
        title="JControl on the box"
        value={state?.binary.version ? state.binary.version : state === null ? "…" : "Not yet"}
      >
        {state !== null && (
          <p className="settings-meta" aria-label="JControl on the box">
            {binaryNote(state)}
          </p>
        )}
        <div className="settings-actions">
          <button
            type="button"
            className="seg"
            disabled={busy !== null || state === null}
            onClick={() => void update()}
          >
            {busy === "update" ? "Checking…" : "Check for a new JControl"}
          </button>
        </div>
      </SettingLine>
      {error !== null && (
        <div className="sl-nest-block">
          <p className="settings-meta" role="alert" style={{ color: "var(--danger)" }}>
            {error}
          </p>
        </div>
      )}
    </>
  );
}
