// Device settings → Desk panels (binding mock docs/mocks/settings-sweep/Main.dc.html, owner
// 2026-12-24: setting up and pairing lives in Device settings, using a thing on its own screen).
// The knobs every panel shares, then one line per panel: its name, its pet, its reach into the
// real agents, and for the display its alarms and its own settings. jpanel keeps the messages,
// sending notices, flashing and each panel's live status.
//
// The panels' settings were reachable from the PWA only because the owner has no terminal
// (CLAUDE.md #10): the shared knobs were debug-console-only, and naming or retiring a panel
// meant a cable. Every guard those screens grew stays with the control here.

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  type EndpointSettings,
  PANEL_NAME_CHARS,
  PANEL_NAME_MAX,
  PET_NAME_CHARS,
  PET_NAME_MAX,
  type PanelAppearance,
  type PanelForm,
  type PanelStatusOut,
  api,
} from "../api/client";
import { SettingSwitch } from "../components/SettingsControls";
import { SettingLine, SettingsSub } from "../components/SettingsList";
import { agoLabel, panelHealth } from "../panelStatus";
import { PanelAlarms } from "./PanelAlarms";
import { PanelBattery } from "./PanelBattery";
import { PanelSettings } from "./PanelSettings";
import "./jpanel.css";
import { useLastValue } from "../lastValue";

/** How long "Saved." stays up. Long enough to be read by someone who was looking at the panel
 *  rather than the phone; short enough that it is gone before the next knob is touched, so it
 *  can never be read as confirming THAT one. */
const SAVED_MS = 4_000;

/** How long a revoke stays armed: walking away from an armed revoke is a cancellation. */
const ARMED_MS = 3_000;

/** The line id a panel's settings open under; the notice composer's refusal links to it. */
export function panelLine(deviceId: string): string {
  return `panel:${deviceId}`;
}

/** The closed category's value: how many, and how many have gone quiet. */
export function panelsSummary(panels: PanelStatusOut[] | null): string {
  if (panels === null) return "";
  if (panels.length === 0) return "None";
  const quiet = panels.filter((p) => {
    const h = panelHealth(p.age_s);
    return h === "silent" || h === "never";
  }).length;
  const n = `${panels.length} ${panels.length === 1 ? "panel" : "panels"}`;
  return quiet ? `${n} · ${quiet} not reporting` : n;
}

/** A panel's warning line while it is not reporting: a change made here waits on the box. */
export function quietWarning(panel: PanelStatusOut, now: number = Date.now()): string | null {
  const h = panelHealth(panel.age_s);
  if (h === "never") return "Has never reported. Changes wait until it does.";
  if (h !== "silent") return null;
  const at = new Date(now - panel.age_s * 1000);
  const when =
    panel.age_s < 86_400
      ? at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
      : at.toLocaleDateString();
  return `Not reporting since ${when}. Changes wait until it is back.`;
}

/** A panel's line on the closed list: its role, its battery when it reports one, and its age. */
export function lineValue(panel: PanelStatusOut): string {
  const parts = panel.role === "display" ? ["display"] : [];
  if (panel.battery_pct != null) {
    parts.push(`${panel.battery_pct}%${panel.battery_charging ? " charging" : ""}`);
  }
  parts.push(agoLabel(panel.age_s));
  return parts.join(" · ");
}

export function agedBy(
  fleet: PanelStatusOut[] | null,
  keptAt: number | null,
  now = Date.now(),
): PanelStatusOut[] | null {
  if (fleet === null || keptAt === null) return fleet;
  const since = Math.max(0, Math.floor((now - keptAt) / 1000));
  return fleet.map((p) => (p.age_s < 0 ? p : { ...p, age_s: p.age_s + since }));
}

/** The fleet, as the box collapses it: one row per unit, not per flash. */
export function usePanels() {
  // Opens on the fleet the last visit read; only the newest read lands, so the opening read
  // can't put back what a change's own re-read already showed.
  const [fleet, setPanels, keptAt] = useLastValue<PanelStatusOut[]>("panels.status");
  // A kept copy's ages are as old as the copy: moved on by the time since, so a panel that
  // has gone quiet in between is not drawn as having just reported.
  const panels = useMemo(() => agedBy(fleet, keptAt), [fleet, keptAt]);
  const [error, setError] = useState<string | null>(null);
  const reads = useRef(0);
  const read = useCallback(async (): Promise<void> => {
    const n = ++reads.current;
    try {
      const got = (await api.panelStatus()).panels;
      if (n !== reads.current) return;
      setPanels(got);
      setError(null);
    } catch {
      if (n === reads.current) setError("Could not read the panels. Is the box reachable?");
    }
  }, [setPanels]);
  return { panels, error, read };
}

/** The category's body. */
export function DeskPanels({
  panels,
  error,
  onChanged,
  noticesFor,
  onNoticesShown,
}: {
  panels: PanelStatusOut[] | null;
  error: string | null;
  onChanged: () => void;
  /** The panel whose Notices to open, as the composer's "turned away" link asks. */
  noticesFor?: string | undefined;
  /** Spends that link once Notices is in view, so a fold and reopen doesn't scroll again. */
  onNoticesShown?: (() => void) | undefined;
}): ReactNode {
  return (
    <>
      {/* The panels first and with no heading of their own: there may be just one, and a
          heading over a single line only repeats it. */}
      {error !== null && panels === null && (
        <div className="sl-nest-block">
          <p className="settings-meta settings-error">{error}</p>
        </div>
      )}
      {panels === null && error === null && (
        <div className="sl-nest-block">
          <p className="settings-meta">Reading the panels…</p>
        </div>
      )}
      {panels?.length === 0 && (
        <div className="sl-nest-block">
          <p className="settings-meta">No panels yet. Flash one from jpanel → Flash.</p>
        </div>
      )}
      {panels?.map((p) => (
        <PanelLine
          key={p.device_id}
          panel={p}
          onChanged={onChanged}
          showNotices={noticesFor === p.device_id}
          onNoticesShown={onNoticesShown}
        />
      ))}
      <SettingsSub title="Shared by every panel" />
      <SharedLines />
    </>
  );
}

/** THE KNOBS EVERY PANEL SHARES — one row on the box, not per panel. `mic_agc` is why it was
 *  brought to the PWA at all: two panels on one fixed gain read a clipping 32767 and a
 *  near-silent 814, and the owner asked for the auto gain. */
function SharedLines(): ReactNode {
  const [cfg, setCfg] = useState<EndpointSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  // The debug overlay is a switch on its row, always in view, so its save note and error sit
  // under it alone; the sliders' sit in the opened line.
  const [bySwitch, setBySwitch] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const got = await api.endpointSettings();
        if (!cancelled) setCfg(got);
      } catch {
        if (!cancelled) setError("Could not read the panel settings.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Restarted by each save, so the line always refers to the knob just turned.
  useEffect(() => {
    if (!saved) return;
    const t = setTimeout(() => setSaved(false), SAVED_MS);
    return () => clearTimeout(t);
  }, [saved]);

  async function save(next: EndpointSettings, fromSwitch = false): Promise<void> {
    setBySwitch(fromSwitch);
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      // The box CLAMPS rather than rejects, so what comes back is the truth: shown rather than
      // the number just typed, or a capped value reads as the control ignoring you.
      setCfg(await api.setEndpointSettings(next));
      setSaved(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save it.");
    } finally {
      setBusy(false);
    }
  }

  // Each line is drawn before the numbers land, so nothing below moves under a thumb.
  const waiting =
    cfg === null ? (
      <p className={`settings-meta${error !== null ? " settings-error" : ""}`}>
        {error ?? "Reading the settings…"}
      </p>
    ) : null;
  const note = bySwitch ? null : (
    <>
      {saved && <p className="jp-unit-saved">Saved. Panels pick this up within 15 minutes.</p>}
      {error !== null && cfg !== null && <p className="jp-unit-error">{error}</p>}
    </>
  );
  function slider(
    key: "volume" | "mic_gain_db" | "brightness" | "dim_percent",
    label: ReactNode,
    max: number,
  ): ReactNode {
    if (cfg === null) return null;
    return (
      <label className="jp-slider">
        <span>{label}</span>
        <input
          type="range"
          min={0}
          max={max}
          value={cfg[key]}
          disabled={busy}
          onChange={(e) => setCfg({ ...cfg, [key]: Number(e.target.value) })}
          onPointerUp={() => void save(cfg)}
          onKeyUp={() => void save(cfg)}
        />
      </label>
    );
  }

  return (
    <>
      <SettingLine id="pvol" title="Volume" value={cfg === null ? "…" : `${cfg.volume}`}>
        {cfg === null
          ? waiting
          : slider(
              "volume",
              <>
                Speaker volume <strong>{cfg.volume}</strong>
              </>,
              100,
            )}
        {note}
      </SettingLine>
      <SettingLine
        id="pmic"
        title="Microphone"
        value={cfg === null ? "…" : cfg.mic_agc ? "Auto gain" : `${cfg.mic_gain_db} dB`}
        hint="Auto gain turns the panel's microphone up for a quiet voice and down for a loud one. Worth trying if a panel sounds too quiet."
      >
        {cfg === null ? (
          waiting
        ) : (
          <>
            <label className="jp-check">
              <input
                type="checkbox"
                checked={cfg.mic_agc}
                disabled={busy}
                onChange={(e) => void save({ ...cfg, mic_agc: e.target.checked })}
              />
              <span>Automatic microphone gain</span>
            </label>
            {slider(
              "mic_gain_db",
              <>
                Microphone gain <strong>{cfg.mic_gain_db} dB</strong>
              </>,
              42,
            )}
          </>
        )}
        {note}
      </SettingLine>
      <SettingLine
        id="pscreen"
        title="Screen"
        value={cfg === null ? "…" : `Bright ${cfg.brightness} · dim ${cfg.dim_percent}%`}
        hint="Dimmed is the first sleep stage, as a share of the brightness."
      >
        {cfg === null ? (
          waiting
        ) : (
          <>
            {slider(
              "brightness",
              <>
                Screen brightness <strong>{cfg.brightness}</strong>
              </>,
              255,
            )}
            {/* Shown as the resulting VALUE as well as the percentage: a quarter of 255 is 63,
                which does not read as dim in a dark room, and that number misled us once.
                FLOOR, NOT ROUND, because the panel's `screen_level()` truncates. */}
            {slider(
              "dim_percent",
              <>
                Dimmed to <strong>{cfg.dim_percent}%</strong>{" "}
                <em>{`(${Math.floor((cfg.brightness * cfg.dim_percent) / 100)} of ${cfg.brightness})`}</em>
              </>,
              100,
            )}
          </>
        )}
        {note}
      </SettingLine>
      <SettingSwitch
        title="Debug overlay"
        sub="Draws the panel's own numbers over its screen, for chasing a fault."
        checked={cfg === null ? null : cfg.debug_overlay}
        disabled={busy}
        onChange={(on) => {
          if (cfg !== null) void save({ ...cfg, debug_overlay: on }, true);
        }}
      >
        {bySwitch && saved && (
          <p className="jp-unit-saved">Saved. Panels pick this up within 15 minutes.</p>
        )}
        {bySwitch && error !== null && <p className="jp-unit-error">{error}</p>}
      </SettingSwitch>
    </>
  );
}

/** One panel: its line reads its name and how long since it reported; opened, everything the
 *  owner sets on it. */
function PanelLine({
  panel,
  onChanged,
  showNotices,
  onNoticesShown,
}: {
  panel: PanelStatusOut;
  onChanged: () => void;
  showNotices: boolean;
  onNoticesShown?: (() => void) | undefined;
}): ReactNode {
  const state = panelHealth(panel.age_s);
  return (
    <SettingLine
      id={panelLine(panel.device_id)}
      title={panel.name}
      value={state === "never" ? "never reported" : lineValue(panel)}
      warn={quietWarning(panel)}
    >
      <p className="settings-meta">
        {panel.version || "no firmware reported yet"}
        {panel.role === "display" ? " · display" : ""}
      </p>
      <PanelBattery panel={panel} />
      {panel.role === "display" && <AgentAccessSwitch panel={panel} />}
      {panel.role === "display" && <PanelAlarms deviceId={panel.device_id} />}
      {panel.role === "display" && (
        <PanelSettings
          deviceId={panel.device_id}
          showNotices={showNotices ? 1 : 0}
          onNoticesShown={onNoticesShown}
        />
      )}
      <PanelActions panel={panel} onChanged={onChanged} />
    </SettingLine>
  );
}

/** Rename, the pet, and revoke: what used to be the foot of a panel's card in jpanel. */
function PanelActions({
  panel,
  onChanged,
}: {
  panel: PanelStatusOut;
  onChanged: () => void;
}): ReactNode {
  const [renaming, setRenaming] = useState(false);
  const [editingPet, setEditingPet] = useState(false);
  const [draft, setDraft] = useState(panel.name);
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [renamed, setRenamed] = useState<string | null>(null);

  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), ARMED_MS);
    return () => clearTimeout(t);
  }, [armed]);

  const trimmed = draft.trim();
  // Checked here as well as on the box, so the owner finds out while still typing.
  const nameOk =
    trimmed.length > 0 && trimmed.length <= PANEL_NAME_MAX && PANEL_NAME_CHARS.test(trimmed);

  async function rename(): Promise<void> {
    if (!nameOk || busy) return;
    setBusy(true);
    setError(null);
    setRenamed(null);
    try {
      const done = await api.renamePanel(panel.device_id, trimmed);
      setRenaming(false);
      // Said out loud when it is not one key, because it usually is not: every flash mints a
      // fresh device key, and they all move together or the roster grows a second panel still
      // called "the other one" that nothing can reach.
      setRenamed(
        done.keys > 1
          ? `Now ${done.name} — ${done.keys} device keys moved (every flash mints one).`
          : `Now ${done.name}.`,
      );
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not rename it.");
    } finally {
      setBusy(false);
    }
  }

  async function revoke(): Promise<void> {
    if (!armed) {
      setArmed(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.revokePanel(panel.device_id);
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not revoke it.");
      setBusy(false);
      setArmed(false);
    }
  }

  return (
    <>
      {renaming ? (
        <div className="jp-unit-edit">
          <label>
            Call it
            <input
              // biome-ignore lint/a11y/noAutofocus: the owner tapped rename; the box is the next thing they want
              autoFocus
              value={draft}
              maxLength={PANEL_NAME_MAX}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void rename();
                if (e.key === "Escape") setRenaming(false);
              }}
            />
          </label>
          {/* The panel's 5x7 font has A-Z, digits, space, hyphen and full stop; anything else
              draws as nothing on the other panel's screen. */}
          <p className="jp-unit-hint">
            Letters, digits, spaces, hyphens and full stops — {PANEL_NAME_MAX} at most. It is drawn
            on the other panel&rsquo;s screen, which has no other characters.
          </p>
          <div className="jp-unit-actions">
            <button
              type="button"
              className="primary"
              disabled={!nameOk || busy}
              onClick={() => void rename()}
            >
              {busy ? "Saving…" : "Save"}
            </button>
            <button type="button" onClick={() => setRenaming(false)}>
              Cancel
            </button>
          </div>
        </div>
      ) : editingPet ? (
        <PetEditor
          panel={panel}
          onDone={() => {
            setEditingPet(false);
            onChanged();
          }}
        />
      ) : (
        <div className="jp-unit-actions">
          <button
            type="button"
            onClick={() => {
              setDraft(panel.name);
              setArmed(false);
              setRenaming(true);
            }}
          >
            Rename
          </button>
          {/* The panel's name and the pet's are different things: Rename is which unit this is,
              this is the creature on the glass and the word the twins say to it. */}
          <button
            type="button"
            onClick={() => {
              setArmed(false);
              setEditingPet(true);
            }}
          >
            Its pet
          </button>
          <button
            type="button"
            className={armed ? "danger armed" : "danger"}
            disabled={busy}
            onClick={() => void revoke()}
          >
            {busy ? "Revoking…" : armed ? "Tap again to revoke" : "Revoke"}
          </button>
          {armed && !busy && (
            <button type="button" onClick={() => setArmed(false)}>
              Cancel
            </button>
          )}
        </div>
      )}
      {renamed && <output className="jp-unit-saved">{renamed}</output>}
      {error && <p className="jp-unit-error">{error}</p>}
    </>
  );
}

/** THE PET ITSELF: what it is called, and which body it wears. `pet_name` is the WAKE WORD, so
 *  this changes what a four-year-old says to the thing on her wall. Both fields save together in
 *  one PUT, because they are one question and two saves could leave the panel half-changed. */
function PetEditor({ panel, onDone }: { panel: PanelStatusOut; onDone: () => void }): ReactNode {
  const [look, setLook] = useState<PanelAppearance | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Read before editing: opening on a default would overwrite a real setting on save.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const got = await api.panelAppearance(panel.device_id);
        if (!cancelled) setLook(got);
      } catch {
        if (!cancelled) setError("Could not read this panel's pet.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [panel.device_id]);

  if (error !== null && look === null) return <p className="jp-unit-error">{error}</p>;
  if (look === null) return <p className="jp-unit-hint">Reading…</p>;

  const trimmed = look.pet_name.trim();
  // Empty is ALLOWED and means "leave it as the firmware shipped": a blank name would leave a
  // child saying something the panel cannot hear.
  const nameOk = trimmed === "" || (trimmed.length <= PET_NAME_MAX && PET_NAME_CHARS.test(trimmed));

  async function save(): Promise<void> {
    if (!nameOk || busy || look === null) return;
    setBusy(true);
    setError(null);
    try {
      await api.setPanelAppearance(panel.device_id, { ...look, pet_name: trimmed });
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save it.");
      setBusy(false);
    }
  }

  return (
    <div className="jp-unit-edit">
      <label>
        Its name
        <input
          value={look.pet_name}
          maxLength={PET_NAME_MAX}
          placeholder="fish"
          onChange={(e) => setLook({ ...look, pet_name: e.target.value })}
        />
      </label>
      <p className="jp-unit-hint">
        This is what they <strong>say</strong> to it — the panel listens for &ldquo;hey{" "}
        {trimmed.toLowerCase() || "fish"}&rdquo;. Letters and spaces only, {PET_NAME_MAX} at most.
        Leave it empty to keep the name it shipped with.
      </p>

      <fieldset className="jp-form-pick">
        <legend>Its body</legend>
        {(["ostrich", "robot"] as PanelForm[]).map((f) => (
          <label className="jp-radio" key={f}>
            <input
              type="radio"
              name={`form-${panel.device_id}`}
              checked={look.form === f}
              onChange={() => setLook({ ...look, form: f })}
            />
            <span>{f === "ostrich" ? "Ostrich" : "Robot"}</span>
          </label>
        ))}
      </fieldset>
      <p className="jp-unit-hint">
        What it comes back as after a restart. Four taps and a hold on the panel still swaps the
        body there and then.
      </p>

      <div className="jp-unit-actions">
        <button
          type="button"
          className="primary"
          disabled={!nameOk || busy}
          onClick={() => void save()}
        >
          {busy ? "Saving…" : "Save"}
        </button>
        <button type="button" onClick={onDone}>
          Cancel
        </button>
      </div>
      {error !== null && <p className="jp-unit-error">{error}</p>}
    </div>
  );
}

/** THE OWNER'S DESK PANEL REACHING THE REAL AGENTS. A display only: the box refuses a pet panel,
 *  and this switch is never drawn for one. */
function AgentAccessSwitch({ panel }: { panel: PanelStatusOut }): ReactNode {
  const [on, setOn] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const got = await api.panelAgentAccess(panel.device_id);
        if (!cancelled) setOn(got.agent_access);
      } catch {
        if (!cancelled) setError("Could not read whether this panel reaches Jerv.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [panel.device_id]);

  async function flip(next: boolean): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      setOn((await api.setPanelAgentAccess(panel.device_id, next)).agent_access);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not change it.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="jp-unit-agent">
      <label className="jp-radio">
        <input
          type="checkbox"
          checked={on === true}
          disabled={on === null || busy}
          onChange={(e) => void flip(e.target.checked)}
        />
        <span>Talks to the full Jerv and Dave</span>
      </label>
      <p className="jp-unit-hint">
        Its spoken questions run as you, with every tool and memory, into a &ldquo;Desk panel&rdquo;
        chat. Anything that needs your OK still waits for it here.
      </p>
      {error !== null && <p className="jp-unit-error">{error}</p>}
    </div>
  );
}
