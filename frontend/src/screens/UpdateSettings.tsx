// Server settings → Updates: which of the box, the phone app and the watch app Ops → Update now
// takes in (owner 2026-12-24: the switches are a standing choice, so they live here; the tap
// itself and what is new stay on Ops). Each switch is read from and saved to the box.

import { type ReactNode, useEffect, useState } from "react";
import { type BoxUpdates, type UpdateTarget, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { SettingLine, SettingsSub } from "../components/SettingsList";

/** Whether a switch on also means "updates by itself" (backend `box_updates.ON_MEANS_BY_ITSELF`).
 *  Off: a switch only picks what Update now does (owner 2026-12-24: "Only when I tap Update now"). */
export const ON_MEANS_BY_ITSELF = false;

const SAVE_FAILED = "Couldn't save that — check the connection to the box, then try again.";

const LINES: { id: UpdateTarget; title: string; short: string; on: string; off: string }[] = [
  {
    id: "server",
    title: "The box",
    short: "box",
    on: "Installs new versions of the box when they land.",
    off: "Off: Update now leaves the box alone.",
  },
  {
    id: "phone",
    title: "Phone app",
    short: "phone",
    on: "The phone installs its new version when you leave the app.",
    off: "Off: Update now leaves the phone app alone.",
  },
  {
    id: "watch",
    title: "Watch app",
    short: "watch",
    on: "The watch installs its new version on its charger.",
    off: "Off: Update now leaves the watch app alone.",
  },
];

type Autos = Record<UpdateTarget, boolean>;

export function useAutoUpdates() {
  // null until the box answers; "failed" when it didn't.
  const [auto, setAuto] = useState<Autos | null | "failed">(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api
      .boxUpdates()
      .then((u: BoxUpdates) => {
        if (live) setAuto({ server: u.server.auto, phone: u.phone.auto, watch: u.watch.auto });
      })
      .catch(() => {
        if (live) setAuto("failed");
      });
    return () => {
      live = false;
    };
  }, []);

  function pick(id: UpdateTarget, on: boolean) {
    if (auto === null || auto === "failed") return;
    setAuto((a) => (a && a !== "failed" ? { ...a, [id]: on } : a));
    setError(null);
    api.setAutoUpdate(id, on).catch(() => {
      // A switch the box would not save flips back.
      setAuto((a) => (a && a !== "failed" ? { ...a, [id]: !on } : a));
      setError(SAVE_FAILED);
    });
  }

  return { auto, error, pick };
}

export type AutoUpdates = ReturnType<typeof useAutoUpdates>;

function listed(names: string[]): string {
  if (names.length < 2) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** The closed Updates row: what is switched on, at a glance. */
export function autoSummary(a: AutoUpdates): string {
  if (a.auto === null || a.auto === "failed") return "";
  const auto = a.auto;
  const on = LINES.filter((l) => auto[l.id]).map((l) => l.short);
  if (on.length === LINES.length) return ON_MEANS_BY_ITSELF ? "All automatic" : "All included";
  if (on.length === 0) return "Every switch off";
  const names = listed(on);
  return `${names.charAt(0).toUpperCase()}${names.slice(1)} ${ON_MEANS_BY_ITSELF ? "auto" : "included"}`;
}

export function AutoUpdateLines({ a }: { a: AutoUpdates }): ReactNode {
  const auto = a.auto === "failed" ? null : a.auto;
  return (
    <>
      <SettingsSub
        title={ON_MEANS_BY_ITSELF ? "Update by themselves" : "What Update now includes"}
        sub="Update now and what is new stay on Ops."
      />
      {a.auto === "failed" && (
        <p className="settings-meta settings-error">
          The box didn't say what Update now includes. Open Server settings again.
        </p>
      )}
      {LINES.map((l) => {
        const on = auto ? auto[l.id] : null;
        return (
          <SettingLine
            key={l.id}
            id={`auto-${l.id}`}
            title={l.title}
            value={on === null ? "…" : on ? "On" : "Off"}
            changed={on === false}
            hint={on === false ? l.off : ON_MEANS_BY_ITSELF ? l.on : "On: Update now updates it."}
          >
            <PickOne
              label={`${l.title} in Update now`}
              value={on === null ? null : on ? "on" : "off"}
              onPick={(k) => a.pick(l.id, k === "on")}
              options={[
                { key: "on", label: "On", disabled: on === null },
                { key: "off", label: "Off", disabled: on === null },
              ]}
            />
            {a.error && (
              <p className="settings-meta settings-error" role="alert">
                {a.error}
              </p>
            )}
          </SettingLine>
        );
      })}
    </>
  );
}
