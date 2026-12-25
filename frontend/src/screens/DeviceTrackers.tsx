// Device settings → Location trackers (binding mock docs/mocks/settings-sweep/Main.dc.html):
// renaming, revoking and deleting a tracker, moved from the Location screen's Older trackers
// sheet (owner 2026-12-24). The map, history and replaying one stay on the Location screen;
// location sharing stays there too.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { type DeviceSummary, api } from "../api/client";
import { AddForm, ItemList, ItemRow, useDisarmOutside } from "../components/SettingsControls";
import { pickDevice, relativeTime } from "./LocationScreen";

export function trackersSummary(devices: DeviceSummary[] | null): string {
  if (devices === null) return "";
  const live = devices.filter((d) => !d.revoked).length;
  if (devices.length === 0) return "None";
  return `${live} ${live === 1 ? "tracker" : "trackers"}`;
}

function deviceStatus(x: DeviceSummary, now: number): string {
  if (x.last_seen === null) return x.revoked ? "revoked, never reported" : "no fixes yet";
  const parts = [`last seen ${relativeTime(x.last_seen, now)}`];
  if (x.battery_pct !== null) parts.push(`${x.battery_pct}% battery`);
  parts.push(`${x.fix_count.toLocaleString()} ${x.fix_count === 1 ? "fix" : "fixes"}`);
  return parts.join(" · ");
}

/** The box's trackers, read for the closed row's count; the category reads them again. */
export function useTrackers() {
  const [devices, setDevices] = useState<DeviceSummary[] | null>(null);
  const [failed, setFailed] = useState(false);
  const read = useCallback(() => {
    api
      .listLocationDevices()
      .then((d) => {
        setDevices(d);
        setFailed(false);
      })
      .catch(() => setFailed(true));
  }, []);
  return { devices, failed, read };
}

/** The category's body. */
export function DeviceTrackers({
  devices,
  failed,
  onChanged,
}: {
  devices: DeviceSummary[] | null;
  failed: boolean;
  onChanged: () => void;
}): ReactNode {
  if (failed && devices === null) {
    return (
      <div className="sl-nest-block">
        <p className="settings-meta settings-error">Couldn&apos;t read the trackers.</p>
      </div>
    );
  }
  if (devices === null) {
    return (
      <div className="sl-nest-block">
        <p className="settings-meta">Reading the trackers…</p>
      </div>
    );
  }
  if (devices.length === 0) {
    return (
      <div className="sl-nest-block">
        <p className="settings-meta">
          None yet. The JBrain app on a phone is one, once it shares where you are.
        </p>
      </div>
    );
  }
  // The phone the Location screen follows was never revocable from its old tracker sheet:
  // two taps on Delete here would erase the owner's whole location history.
  const followed = pickDevice(devices);
  return (
    <div className="sl-nest-block sl-body-fields">
      <ItemList label="Trackers">
        {devices.map((x) => (
          <TrackerRow
            key={x.id}
            device={x}
            followed={x.id === followed?.id}
            onChanged={onChanged}
          />
        ))}
      </ItemList>
      <p className="sl-hint">The map and history stay on the Location screen.</p>
    </div>
  );
}

/** One tracker: rename is its action, the trash deletes it with its fixes, and Revoke (stop it
 *  reporting, keep its history) is a quiet second tap of its own. */
function TrackerRow({
  device,
  followed,
  onChanged,
}: {
  device: DeviceSummary;
  followed: boolean;
  onChanged: () => void;
}): ReactNode {
  const [revoking, setRevoking] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState(device.label);
  const [failed, setFailed] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const revokeBtn = useRef<HTMLButtonElement>(null);
  // Blur alone never disarms it on iOS Safari, which doesn't focus a tapped button.
  useDisarmOutside(revokeBtn, revoking, () => setRevoking(false));
  useEffect(() => {
    if (renaming) input.current?.focus();
  }, [renaming]);

  // A failure says so (owner 2026-12-24: Delete armed, then did nothing, silently).
  async function act(fn: () => Promise<void>, what: string): Promise<void> {
    setRevoking(false);
    setFailed(null);
    try {
      await fn();
    } catch {
      setFailed(`couldn't ${what}. Try again.`);
      return;
    }
    onChanged();
  }

  if (renaming) {
    return (
      <AddForm>
        <label className="settings-field">
          Name
          <input
            ref={input}
            aria-label="Tracker name"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur();
              if (e.key === "Escape") setRenaming(false);
            }}
            onBlur={() => {
              setRenaming(false);
              const label = draft.trim();
              if (label && label !== device.label)
                void act(() => api.renameDevice(device.id, label), "rename it");
            }}
          />
        </label>
      </AddForm>
    );
  }

  const now = Date.now();
  const sub = (
    <>
      {device.revoked ? "revoked" : deviceStatus(device, now)}
      {device.source === "app" && !followed && " · the JBrain app on a phone"}
      {followed && (
        <span className="sl-irow-s">
          {device.source === "app"
            ? "This is the phone the app tracks from; revoke it under Phones & watch."
            : "The Location screen follows this tracker, so it can only be renamed here."}
        </span>
      )}
      {failed && <span className="sl-irow-s settings-error">{failed}</span>}
    </>
  );
  return (
    <ItemRow
      name={device.label}
      sub={sub}
      action={
        device.revoked
          ? undefined
          : {
              icon: "edit",
              label: `Rename ${device.label}`,
              onClick: () => {
                setDraft(device.label);
                setRenaming(true);
              },
            }
      }
      remove={
        followed
          ? undefined
          : {
              note:
                device.fix_count > 0
                  ? `This also deletes its ${device.fix_count.toLocaleString()} ${device.fix_count === 1 ? "fix" : "fixes"}, for good.`
                  : "This can't be undone.",
              onArm: () => setRevoking(false),
              onRemove: () => void act(() => api.deleteDevice(device.id), "delete it"),
            }
      }
    >
      {!device.revoked && !followed && (
        <button
          ref={revokeBtn}
          type="button"
          className={`sl-btn-sm${revoking ? " btn-destructive" : " ghost"}`}
          aria-label={revoking ? `Tap again to revoke ${device.label}` : `Revoke ${device.label}`}
          onClick={() =>
            revoking ? void act(() => api.revokeDevice(device.id), "revoke it") : setRevoking(true)
          }
        >
          {revoking ? "Tap again" : "Revoke"}
        </button>
      )}
    </ItemRow>
  );
}
