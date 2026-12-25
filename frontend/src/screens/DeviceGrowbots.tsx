// Device settings → GrowBots (binding mock docs/mocks/settings-sweep/Main.dc.html): per robot,
// who wears it and its legs' calibration, moved from the GrowBot screen (owner 2026-12-24). The
// GrowBot screen keeps personas, walks, driving, flashing and keys.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { type GrowbotOverview, type GrowbotRobot, type GrowbotStatus, api } from "../api/client";
import { GrowbotLegs } from "../components/GrowbotBodyControls";
import { stopCreature } from "../components/GrowbotMovePanel";
import { SettingValue } from "../components/SettingsControls";
import { SettingLine, SettingsSub } from "../components/SettingsList";
import { type Places, handover, onPhone, riderOf, robotName, storedThisPhone } from "../growbot";
import "./growbot.css";

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function growbotsSummary(robots: GrowbotRobot[] | null): string {
  if (robots === null) return "";
  if (robots.length === 0) return "None";
  return `${robots.length} ${robots.length === 1 ? "robot" : "robots"}`;
}

/** The box's robots, read for the closed row's count. */
export function useGrowbots() {
  const [status, setStatus] = useState<GrowbotStatus | null>(null);
  const read = useCallback(() => {
    api
      .growbotStatus()
      .then(setStatus)
      .catch(() => {});
  }, []);
  return { robots: status?.robots ?? null, read };
}

/** The category's body. */
export function DeviceGrowbots(): ReactNode {
  const [status, setStatus] = useState<GrowbotStatus | null>(null);
  const [overview, setOverview] = useState<GrowbotOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Overviews are numbered as asked for, and only one newer than the last taken is taken: a read
  // that set out before a rider change and lands after it would undo the change on screen.
  const asked = useRef(0);
  const taken = useRef(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const take = useCallback((next: GrowbotOverview, at: number): boolean => {
    if (at < taken.current) return false;
    taken.current = at;
    setOverview(next);
    return true;
  }, []);

  useEffect(() => {
    const at = ++asked.current;
    Promise.all([
      api.growbotStatus(),
      // A box before personas has none; the robots still show.
      api
        .growbotPersonas()
        .catch(() => null),
    ])
      .then(([s, ov]) => {
        if (!mounted.current) return;
        setStatus(s);
        if (ov) take(ov, at);
      })
      .catch((e) => mounted.current && setError(message(e)));
  }, [take]);

  const robots = status?.robots ?? [];
  const pl: Places = { thisPhone: storedThisPhone(), phones: overview?.phones ?? [], robots };

  if (error) {
    return (
      <div className="sl-nest-block">
        <p className="settings-meta settings-error">{error}</p>
      </div>
    );
  }
  if (status === null) {
    return (
      <div className="sl-nest-block">
        <p className="settings-meta">Reading the robots…</p>
      </div>
    );
  }
  return (
    <>
      {robots.length === 0 && (
        <div className="sl-nest-block">
          <p className="settings-meta">No robots yet. Add one from GrowBot → Body.</p>
        </div>
      )}
      {robots.map((r) => (
        <RobotLine key={r.code} robot={r} overview={overview} pl={pl} asked={asked} take={take} />
      ))}
      <div className="sl-nest-block">
        <p className="sl-hint">Personas and walks stay on the GrowBot screen.</p>
      </div>
    </>
  );
}

function RobotLine({
  robot: r,
  overview,
  pl,
  asked,
  take,
}: {
  robot: GrowbotRobot;
  overview: GrowbotOverview | null;
  pl: Places;
  asked: { current: number };
  take: (next: GrowbotOverview, at: number) => boolean;
}): ReactNode {
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);
  const name = r.name || r.code;
  const rider = overview ? riderOf(overview, r.code) : null;

  async function ride(pid: string | null) {
    if ((rider?.id ?? null) === pid || overview === null) return;
    const last = overview;
    setNote(null);
    const at = ++asked.current;
    try {
      const next = await api.setGrowbotRider(r.code, pid);
      if (!take(next, at)) return;
      // Said as the GrowBot screen says it: who now wears it, and who carries on alone.
      const said = handover(last, next, { ...pl, phones: next.phones });
      setNote({ text: said ?? `Nothing moved — ${name} was already that way.`, bad: false });
    } catch (e) {
      setNote({ text: `${robotName(r.code, pl)} didn't change hands — ${message(e)}`, bad: true });
    }
  }

  if (r.revoked_at) {
    return (
      <SettingValue
        title={name}
        value="key revoked"
        warn="Its key is revoked. Reflash it from GrowBot → Body."
      />
    );
  }
  return (
    <SettingLine
      id={`gb:${r.code}`}
      title={name}
      value={overview ? (rider?.name ?? "No rider") : ""}
      hint="The one it leaves carries on alone on its phone."
    >
      {overview === null ? (
        <p className="settings-meta">This box hasn&apos;t got personas yet — run Ops → Update.</p>
      ) : (
        <fieldset className="gb-choices gb-rider-pick">
          <legend>Who wears {name}</legend>
          <label className={`gb-choice${rider === null ? " sel" : ""}`}>
            <input
              type="radio"
              name={`gb-ride-${r.code}`}
              checked={rider === null}
              onChange={() => void ride(null)}
            />
            <span className="gb-tx">
              Nobody
              <em>{name} stands still.</em>
            </span>
          </label>
          {overview.personas.map((p) => (
            // A persona open on no phone has no creature to wear the body: opening it is using
            // it, so that stays on the GrowBot screen's Open.
            <label key={p.id} className={`gb-choice${rider?.id === p.id ? " sel" : ""}`}>
              <input
                type="radio"
                name={`gb-ride-${r.code}`}
                checked={rider?.id === p.id}
                disabled={!p.phone}
                onChange={() => void ride(p.id)}
              />
              <span className="gb-tx">
                {p.name}
                <em>
                  {p.phone
                    ? onPhone(p.phone, pl)
                    : `not open — open it on the GrowBot screen, wearing ${name}`}
                </em>
              </span>
            </label>
          ))}
        </fieldset>
      )}
      {note && (
        <p className={`settings-meta${note.bad ? " settings-error" : ""}`} aria-live="polite">
          {note.text}
        </p>
      )}
      <SettingsSub title="Legs" sub="Which leg, trim, direction and calibration." />
      <GrowbotLegs robot={r} onStop={() => stopCreature(r)} />
    </SettingLine>
  );
}
