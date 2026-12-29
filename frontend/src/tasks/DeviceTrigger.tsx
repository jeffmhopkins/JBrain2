// The Device kind of a task's schedule (docs/plans/LAN_DEVICES_PLAN.md L3; binding mock
// docs/mocks/lan-devices/c-timeline-lanes.html, phone 4): the trigger reads as a sentence,
// "When <device> goes offline", and a dry run over the device's past week says how often it
// would have run, so a phone that keeps dropping off reads as often before it is saved.

import type { DeviceTransition, LanDevices } from "../api/client";
import { PickOne } from "../components/PickOne";
import { WifiIcon, WifiOffIcon } from "../components/icons";
import { AxisDays, Strip } from "../screens/LanStrip";
import { daysBefore, deviceStatus, runsOf, stretches, transitions, when } from "../screens/lanTime";
// The cards, rows and hints are Home network's own (homenet.css), as on that screen.
import "../screens/homenet.css";
import "../screens/lan.css";

/** Past this many the bar can't name them all in a phone's width; a list is clearer. */
const PICK_MAX = 9;
/** A week's runs past this reads as noisy, and the device's own wait is the fix. */
const OFTEN = 14;

export function DeviceTrigger({
  devices,
  error = "",
  onRetry,
  deviceId,
  transition,
  orphan,
  onChange,
}: {
  /** Null while loading or after a failed read (then `error` says why). */
  devices: LanDevices | null;
  error?: string;
  onRetry?: () => void;
  deviceId: string;
  transition: DeviceTransition;
  /** The task's device was removed: it stays, and never runs until given another. */
  orphan: boolean;
  onChange: (patch: {
    deviceId?: string;
    deviceTransition?: DeviceTransition;
  }) => void;
}) {
  if (error) {
    return (
      <div className="hn-card lan-pad lan-col">
        <p className="hn-error">Couldn't read your watched devices: {error}</p>
        <button type="button" className="hn-btn" onClick={onRetry}>
          Try again
        </button>
      </div>
    );
  }
  if (devices === null) return <p className="ted-hint">Loading your watched devices…</p>;
  if (!devices.devices.length) {
    return (
      <div className="hn-card lan-pad lan-col">
        <div>No watched devices yet.</div>
        <p className="lan-hint">Watch one on the Home network screen, then pick it here.</p>
      </div>
    );
  }
  const now = Date.parse(devices.now);
  const d = devices.devices.find((x) => x.id === deviceId) ?? null;
  const from = daysBefore(now, 6);
  const st = d ? stretches(d.spans) : [];
  const runs = d ? runsOf(transitions(d, st, from, now), transition, now) : [];
  const options = devices.devices.map((x) => ({
    key: x.id,
    label: (
      <span className="lan-pick">
        <span
          className={`lan-dot ${deviceStatus(x, now, devices.watch).tone}`}
          aria-hidden="true"
        />
        {x.name}
      </span>
    ),
  }));
  return (
    <>
      <div className="hn-card lan-pad lan-sentence">
        <span className="lan-when">When</span>
        {options.length <= PICK_MAX ? (
          <PickOne
            label="Device"
            options={options}
            value={d ? d.id : null}
            onPick={(id) => onChange({ deviceId: id })}
          />
        ) : (
          <select
            className="ted-input"
            aria-label="Device"
            value={deviceId}
            onChange={(e) => onChange({ deviceId: e.target.value })}
          >
            <option value="">Pick a device</option>
            {devices.devices.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        )}
        <PickOne
          label="Which way"
          options={[
            {
              key: "offline",
              label: (
                <span className="lan-pick">
                  <WifiOffIcon size={16} />
                  goes offline
                </span>
              ),
            },
            {
              key: "online",
              label: (
                <span className="lan-pick">
                  <WifiIcon size={16} />
                  comes back online
                </span>
              ),
            },
          ]}
          value={transition}
          onPick={(t) => onChange({ deviceTransition: t })}
        />
      </div>
      <div className="lan-readsas">
        <div className="hn-h">Reads as</div>
        {d
          ? `Runs when ${d.name} ${transition === "offline" ? "goes offline" : "comes back online"}.`
          : orphan
            ? "Its device is no longer watched, so it never runs. Pick another."
            : "Pick a device."}
      </div>
      {d && (
        <div className="hn-card lan-pad lan-col">
          <div className="hn-muted">
            This past week it would have run <b>{runs.length}</b> time
            {runs.length === 1 ? "" : "s"}
          </div>
          <div className="lan-marks" aria-hidden="true">
            {runs.map((t) => (
              <i key={t} style={{ left: `${((t - from) / (now - from)) * 100}%` }} />
            ))}
          </div>
          <Strip
            st={st}
            created={Date.parse(d.created_at)}
            from={from}
            to={now}
            now={now}
            height={12}
            days
          />
          <AxisDays from={from} to={now} now={now} />
          {runs.length > 0 && (
            <div className="hn-faint">
              {runs
                .slice(0, 4)
                .map((t) => when(t, now))
                .join(" · ")}
              {runs.length > 4 ? " · …" : ""}
            </div>
          )}
          {runs.length > OFTEN && (
            <div className="hn-faint lan-warn">
              That is often. A longer wait before offline would run it less.
            </div>
          )}
        </div>
      )}
      {d && (
        <p className="ted-hint">
          {transition === "offline"
            ? `Runs once each time it goes offline, when the box notices: its last check plus the ${Math.round(d.offline_after_s / 60)} min wait, so about ${Math.round(d.offline_after_s / 60) + 1} min after it leaves. A run more than 15 minutes late is skipped.`
            : "Runs once each time it comes back, within about 30 s. A run more than 15 minutes late is skipped."}{" "}
          This turns on location for the task: whether a phone is home is location data.
        </p>
      )}
    </>
  );
}
