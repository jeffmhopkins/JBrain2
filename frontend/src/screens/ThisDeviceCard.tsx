// Settings → Devices → "This device" (docs/archive/MEDIA_CACHE_PLAN.md C4; the owner's pick of
// three mocks, docs/mocks/media-cache-settings/): how much this phone keeps of what was opened,
// the limit, and Clear. Per device on purpose: the cache lives in this browser, not on the box.

import { useCallback, useEffect, useState } from "react";
import { Sheet } from "../components/Sheet";
import {
  type DeviceStorage,
  clearDevice,
  deviceStorage,
  setDeviceLimit,
} from "../mediaCacheClient";

// Decimal, as phones count storage, so "500 MB" picked reads back as 500 MB.
const GB = 1e9;
const MB = 1e6;
export const LIMITS: { bytes: number; label: string }[] = [
  { bytes: 500 * MB, label: "500 MB" },
  { bytes: GB, label: "1 GB" },
  { bytes: 2 * GB, label: "2 GB" },
  { bytes: 5 * GB, label: "5 GB" },
  { bytes: 10 * GB, label: "10 GB" },
];

export function bytesText(n: number): string {
  if (n < GB) return `${Math.round(n / MB)} MB`;
  return `${(n / GB).toFixed(n >= 10 * GB ? 0 : 1).replace(/\.0$/, "")} GB`;
}

export interface ThisDeviceDeps {
  read: () => Promise<DeviceStorage | null>;
  setLimit: (bytes: number) => Promise<void>;
  clear: () => Promise<void>;
}

const LIVE: ThisDeviceDeps = { read: deviceStorage, setLimit: setDeviceLimit, clear: clearDevice };

export function ThisDeviceCard({ deps = LIVE }: { deps?: ThisDeviceDeps }) {
  const [info, setInfo] = useState<DeviceStorage | null | undefined>(undefined);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const refresh = useCallback(() => {
    void deps.read().then(setInfo, () => setInfo(null));
  }, [deps]);
  useEffect(() => refresh(), [refresh]);

  // Nothing is cached in this browser (private mode, site data blocked): no card to show.
  if (info === null) return null;

  async function pick(bytes: number) {
    const before = info?.used ?? 0;
    setBusy(true);
    setSaid(null);
    setInfo((i) => (i ? { ...i, chosen: bytes } : i));
    try {
      await deps.setLimit(bytes);
      const after = await deps.read();
      setInfo(after);
      if (after && after.used < before)
        setSaid(`Made room: kept the newest within ${bytesText(after.limit)}.`);
    } catch {
      setSaid("Couldn't change it on this device.");
      refresh();
    }
    setBusy(false);
  }

  async function clear() {
    setConfirming(false);
    setBusy(true);
    setSaid(null);
    try {
      await deps.clear();
      setSaid("Cleared. It all comes back from the box as you open it.");
    } catch {
      setSaid("Couldn't clear this device.");
    }
    setBusy(false);
    refresh();
  }

  const used = info?.used ?? 0;
  const limit = info?.limit ?? 2 * GB;
  return (
    <section className="settings-card this-device">
      <h2 className="settings-label">This device</h2>
      <div className="this-device-row">
        <span className="this-device-used">{info ? bytesText(used) : "…"}</span>
        <span className="settings-meta this-device-of">of {bytesText(limit)}</span>
      </div>
      <div
        className="this-device-bar"
        role="meter"
        aria-label="Kept on this device"
        aria-valuemin={0}
        aria-valuemax={limit}
        aria-valuenow={Math.min(used, limit)}
        aria-valuetext={`${bytesText(used)} of ${bytesText(limit)}`}
      >
        <i style={{ width: `${Math.min(100, (used / limit) * 100)}%` }} />
      </div>
      <p className="settings-meta">
        Photos, artifacts, music and long chats you've opened, kept here so they open at once. The
        oldest go first when it fills.
      </p>
      {info && info.limit < info.chosen && (
        <p className="settings-meta">This browser allows less than you picked, so it keeps less.</p>
      )}
      <h2 className="settings-label">Keep up to</h2>
      <fieldset className="theme-picker" aria-label="Keep up to">
        {LIMITS.map((l) => (
          <button
            key={l.bytes}
            type="button"
            aria-pressed={info?.chosen === l.bytes}
            className={`seg${info?.chosen === l.bytes ? " seg-on" : ""}`}
            disabled={busy || !info}
            onClick={() => void pick(l.bytes)}
          >
            {l.label}
          </button>
        ))}
      </fieldset>
      <div className="settings-actions">
        <button
          type="button"
          className="this-device-clear"
          disabled={busy || !info || used === 0}
          onClick={() => setConfirming(true)}
        >
          Clear this device
        </button>
      </div>
      <output className="settings-meta this-device-said">{said}</output>
      {confirming && (
        <Sheet title="Clear what this device kept?" onClose={() => setConfirming(false)}>
          <p className="settings-meta">
            Nothing is lost: everything is still on the box and comes back as you open it, just
            slower the first time.
          </p>
          <div className="settings-actions">
            <button type="button" className="this-device-clear" onClick={() => void clear()}>
              Clear
            </button>
            <button type="button" onClick={() => setConfirming(false)}>
              Cancel
            </button>
          </div>
        </Sheet>
      )}
    </section>
  );
}
