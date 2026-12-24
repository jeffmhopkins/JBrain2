// Device settings: this phone, and every physical thing the owner holds, plugs in or pairs
// (DESIGN.md "Server settings and Device settings", binding mock
// docs/mocks/settings-sweep/Main.dc.html). Setting up and pairing lives here; using a thing
// (tuning a radio, watching a camera) stays on its own launcher screen.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import { BUILD_SHA, BUILD_TIME } from "../buildInfo";
import { JControlPairing } from "../components/JControlSettings";
import { PickOne } from "../components/PickOne";
import { SdrRadioLines } from "../components/SdrRadioLines";
import {
  SettingLine,
  SettingsCategory,
  SettingsSection,
  SettingsSub,
  useOnClosed,
  useOpenOne,
} from "../components/SettingsList";
import { FONT_SCALES, type FontScale, getFontScale, setFontScale } from "../fontScale";
import { isLocationCaptureEnabled, setLocationCaptureEnabled } from "../location";
import { deviceStorage } from "../mediaCacheClient";
import { asRadios } from "../sdrRadios";
import { type ThemePref, getThemePref, setThemePref } from "../theme";
import { CameraLines, camerasSummary, useCameras } from "./CameraSettings";
import { NotificationsLine, PhonesAndWatch } from "./DevicesSettings";
import { StorageLine, bytesText } from "./StorageLine";

export type DeviceCategory = "phone" | "phones" | "cameras" | "radio" | "pcs";

const THEME_LABEL: Record<ThemePref, string> = {
  system: "System",
  dark: "Dark",
  "dark-bright": "Dark+",
  light: "Light",
};

export const WAITING_WARNING = "A phone is waiting to be let in.";

function count(n: number | null, one: string, many: string): string {
  if (n === null) return "";
  return `${n} ${n === 1 ? one : many}`;
}

export function DeviceSettingsScreen({
  deviceLabel,
  onLogout,
  initialCategory,
}: {
  deviceLabel: string;
  onLogout: () => void;
  /** Open on this category, as a screen's "change it in Device settings" link does. */
  initialCategory?: DeviceCategory | undefined;
}): ReactNode {
  const [open, toggle] = useOpenOne(initialCategory ?? null);
  const [theme, setTheme] = useState<ThemePref>(getThemePref);
  const [fontScale, setScale] = useState<FontScale>(getFontScale);
  const [locationOn, setLocationOn] = useState<boolean>(isLocationCaptureEnabled);
  // Inline confirm per DESIGN.md: no window.confirm for a destructive act.
  const [confirmingLogout, setConfirmingLogout] = useState(false);
  // The owner's display zone, synced from this phone on app load (App.tsx), so it is shown
  // read-only. The browser's own zone stands in until the box answers.
  const [timezone, setTimezone] = useState<string>(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
  );
  const [callsign, setCallsign] = useState<string | null>(null);
  const [kept, setKept] = useState<number | null>(null);
  const cameras = useCameras();
  // Counts for the closed rows; each category reads its own list again when it opens, and
  // folding it reads its count again, so a phone let in or a PC paired inside shows.
  const [phones, setPhones] = useState<{ active: number; waiting: number } | null>(null);
  const [radios, setRadios] = useState<number | null>(null);
  const [pcs, setPcs] = useState<number | null>(null);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const readPhones = useCallback(() => {
    api
      .ownerDevices()
      .then((list) => {
        if (!live.current) return;
        setPhones({
          active: list.filter((d) => d.confirmed && !d.revoked).length,
          waiting: list.filter((d) => !d.confirmed && !d.revoked && !d.lapsed).length,
        });
      })
      .catch(() => {});
  }, []);
  const readRadios = useCallback(() => {
    api
      .getSdrRadios()
      .then((r) => {
        if (live.current) setRadios(asRadios(r)?.radios.length ?? 0);
      })
      .catch(() => {});
  }, []);
  const readPcs = useCallback(() => {
    api
      .getJControl()
      .then((j) => {
        if (live.current) setPcs(j.pcs.length);
      })
      .catch(() => {});
  }, []);
  useOnClosed(open, (id) => {
    if (id === "phones") readPhones();
    else if (id === "radio") readRadios();
    else if (id === "pcs") readPcs();
  });

  useEffect(() => {
    let live = true;
    api
      .getSettings()
      .then((s) => {
        if (!live) return;
        if (s.owner_timezone) setTimezone(s.owner_timezone);
        setCallsign(s.owner_callsign ?? "");
      })
      .catch(() => {
        if (live) setCallsign("");
      });
    void deviceStorage()
      .then((d) => {
        if (live && d) setKept(d.used);
      })
      .catch(() => {});
    readPhones();
    readRadios();
    readPcs();
    return () => {
      live = false;
    };
  }, [readPhones, readRadios, readPcs]);

  function pickTheme(pref: ThemePref) {
    setThemePref(pref);
    setTheme(pref);
  }

  return (
    <main className="screen-body settings sl-screen">
      <SettingsSection title="This phone">
        <SettingsCategory
          title="This phone"
          value={kept === null ? THEME_LABEL[theme] : `${THEME_LABEL[theme]} · ${bytesText(kept)}`}
          open={open === "phone"}
          onToggle={() => toggle("phone")}
        >
          <SettingsSub title="Look" />
          <SettingLine
            id="theme"
            title="Theme"
            value={THEME_LABEL[theme]}
            hint="Dark+ raises contrast for bright rooms."
          >
            <PickOne
              label="Theme"
              value={theme}
              onPick={pickTheme}
              options={(Object.keys(THEME_LABEL) as ThemePref[]).map((k) => ({
                key: k,
                label: THEME_LABEL[k],
              }))}
            />
          </SettingLine>
          <SettingLine
            id="text"
            title="Text size"
            value={`${fontScale}%`}
            changed={fontScale !== 100}
          >
            <PickOne
              label="Text size"
              value={String(fontScale)}
              onPick={(k) => {
                const scale = Number(k) as FontScale;
                setFontScale(scale);
                setScale(scale);
              }}
              options={FONT_SCALES.map((scale) => ({ key: String(scale), label: `${scale}%` }))}
            />
          </SettingLine>
          <SettingsSub title="Notes you write here" />
          <SettingLine
            id="location"
            title="Tag notes with where you are"
            value={locationOn ? "On" : "Off"}
            changed={!locationOn}
            hint="Only when the phone already has a fresh fix. Writing a note never waits for GPS."
          >
            <PickOne
              label="Location tag"
              value={locationOn ? "on" : "off"}
              onPick={(k) => {
                setLocationCaptureEnabled(k === "on");
                setLocationOn(k === "on");
              }}
              options={[
                { key: "on", label: "On" },
                { key: "off", label: "Off" },
              ]}
            />
          </SettingLine>
          <SettingLine
            id="timezone"
            title="Time zone"
            value={<span aria-label="Time zone">{timezone}</span>}
            hint="Taken from this phone each time the app opens, so the assistant's times match the cards. Nothing to set."
          />
          <SettingsSub title="Storage" />
          <StorageLine />
          <SettingsSub title="Notifications" />
          <NotificationsLine />
          <SettingsSub title="Signed in" />
          <SettingLine
            id="session"
            title="Signed in as"
            value={deviceLabel}
            hint="Log out signs out this phone only."
          >
            <button
              type="button"
              className="btn-destructive"
              onClick={() => (confirmingLogout ? onLogout() : setConfirmingLogout(true))}
              onBlur={() => setConfirmingLogout(false)}
            >
              {confirmingLogout ? "Tap again to confirm" : "Log out"}
            </button>
          </SettingLine>
          {/* The only reliable way to confirm which bundle a cached PWA is really running. */}
          <SettingLine
            id="build"
            title="App build"
            value={BUILD_SHA}
            hint={
              BUILD_TIME
                ? `Built ${new Date(BUILD_TIME).toLocaleString()}. Shows which version this phone is really running.`
                : "Shows which version this phone is really running."
            }
          />
        </SettingsCategory>
      </SettingsSection>

      <SettingsSection
        title="Your other devices"
        sub="Everything you plug in or carry, each with its own settings."
      >
        <SettingsCategory
          title="Phones & watch"
          value={phones ? count(phones.active, "phone", "phones") : ""}
          warnings={[phones !== null && phones.waiting > 0 && WAITING_WARNING]}
          open={open === "phones"}
          onToggle={() => toggle("phones")}
        >
          <PhonesAndWatch />
        </SettingsCategory>
        <SettingsCategory
          title="Cameras"
          value={camerasSummary(cameras.cameras)}
          open={open === "cameras"}
          onToggle={() => toggle("cameras")}
        >
          <CameraLines c={cameras} />
        </SettingsCategory>
        <SettingsCategory
          title="Radios"
          value={count(radios, "radio", "radios")}
          open={open === "radio"}
          onToggle={() => toggle("radio")}
        >
          <SdrRadioLines />
          <SettingsSub title="You" />
          <CallsignLine saved={callsign} onSaved={setCallsign} />
        </SettingsCategory>
        <SettingsCategory
          title="PCs"
          value={count(pcs, "paired", "paired")}
          open={open === "pcs"}
          onToggle={() => toggle("pcs")}
        >
          <JControlPairing />
        </SettingsCategory>
      </SettingsSection>
    </main>
  );
}

/** The owner's amateur callsign. Held as typed, so a half-entered "KE8X" is a legal
 *  intermediate state; normalized and checked by the box on save. */
function CallsignLine({
  saved,
  onSaved,
}: {
  saved: string | null;
  onSaved: (c: string) => void;
}): ReactNode {
  const [draft, setDraft] = useState(saved ?? "");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (saved !== null) setDraft(saved);
  }, [saved]);

  async function save(): Promise<void> {
    setSaving(true);
    setError(null);
    try {
      const next = await api.updateSettings({ owner_callsign: draft.trim() });
      onSaved(next.owner_callsign ?? "");
      setDraft(next.owner_callsign ?? "");
    } catch (err) {
      // The box refuses a mangled callsign rather than cleaning it, so its reason is the useful
      // one: a silently stripped character would filter for a station that does not exist, and
      // an empty heard log reads as a deaf radio.
      setError(err instanceof ApiError ? err.message : "That callsign wasn't accepted.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <SettingLine
      id="callsign"
      title="Amateur callsign"
      value={saved === null ? "…" : saved || "Not set"}
      hint="Tells your own packet traffic from everyone else's. A bare callsign covers every SSID. Leave it empty if you'd rather not say."
    >
      <label className="settings-field">
        Callsign
        <input
          value={draft}
          placeholder="not set"
          spellCheck={false}
          autoCapitalize="characters"
          autoComplete="off"
          onChange={(e) => {
            setDraft(e.target.value.toUpperCase());
            setError(null);
          }}
        />
      </label>
      <div className="settings-actions">
        <button
          type="button"
          className="seg"
          disabled={saving || saved === null || draft.trim() === saved}
          onClick={() => void save()}
        >
          {saving ? "Saving…" : "Save callsign"}
        </button>
      </div>
      {error !== null && (
        <p className="settings-meta" role="alert" style={{ color: "var(--danger)" }}>
          {error}
        </p>
      )}
    </SettingLine>
  );
}
