// Device settings: this phone, and every physical thing the owner holds, plugs in or pairs
// (DESIGN.md "Server settings and Device settings", binding mock
// docs/mocks/settings-sweep/Main.dc.html). Setting up and pairing lives here; using a thing
// (tuning a radio, watching a camera) stays on its own launcher screen.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { readAutoPlay, writeAutoPlay } from "../agent/useReadAloud";
import { ApiError, api } from "../api/client";
import { BUILD_SHA, BUILD_TIME, buildLabel } from "../buildInfo";
import { JControlPairing } from "../components/JControlSettings";
import {
  hasOwnOrder,
  hiddenTiles,
  launcherTileNames,
  resetTileOrder,
  showTile,
} from "../components/Launcher";
import { PickOne } from "../components/PickOne";
import { SdrRadioLines } from "../components/SdrRadioLines";
import { ConfirmButton, SettingSwitch, SettingValue } from "../components/SettingsControls";
import {
  SettingLine,
  SettingsCategory,
  SettingsSection,
  SettingsSub,
  useOnClosed,
  useOpenOne,
} from "../components/SettingsList";
import { GATES, type Gate } from "../dictation";
import { getDictationGate, setDictationGate } from "../dictationGate";
import { FONT_SCALES, type FontScale, getFontScale, setFontScale } from "../fontScale";
import { isLocationCaptureEnabled, setLocationCaptureEnabled } from "../location";
import { deviceStorage } from "../mediaCacheClient";
import { asRadios } from "../sdrRadios";
import { type ThemePref, getThemePref, setThemePref } from "../theme";
import { CameraLines, camerasSummary, useCameras } from "./CameraSettings";
import { DeskPanels, panelLine, panelsSummary, usePanels } from "./DeskPanels";
import { DeviceGrowbots, growbotsSummary, useGrowbots } from "./DeviceGrowbots";
import { DeviceTrackers, trackersSummary, useTrackers } from "./DeviceTrackers";
import { NotificationsLine, PhonesAndWatch } from "./DevicesSettings";
import { StorageLine, bytesText } from "./StorageLine";
import { type TileScheme, readTileScheme, writeTileScheme } from "./tileScheme";

export type DeviceCategory =
  | "phone"
  | "phones"
  | "cameras"
  | "panels"
  | "radio"
  | "growbots"
  | "pcs"
  | "trackers";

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
  initialPanel,
}: {
  deviceLabel: string;
  onLogout: () => void;
  /** Open on this category, as a screen's "change it in Device settings" link does. */
  initialCategory?: DeviceCategory | undefined;
  /** With Desk panels: the panel whose Notices to open, as jpanel's turned-away notice asks. */
  initialPanel?: string | undefined;
}): ReactNode {
  const [open, toggle] = useOpenOne(initialCategory ?? null);
  const [theme, setTheme] = useState<ThemePref>(getThemePref);
  const [fontScale, setScale] = useState<FontScale>(getFontScale);
  const [locationOn, setLocationOn] = useState<boolean>(isLocationCaptureEnabled);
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
  const panels = usePanels();
  // The deep link to a panel's Notices is spent once shown (DeskPanels).
  const [noticesFor, setNoticesFor] = useState(initialPanel);
  const noticesShown = useCallback(() => setNoticesFor(undefined), []);
  const growbots = useGrowbots();
  const trackers = useTrackers();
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
    else if (id === "growbots") growbots.read();
    else if (id === "cameras") cameras.read();
  });
  const readPanels = panels.read;
  const readGrowbots = growbots.read;
  const readTrackers = trackers.read;
  // Each read once for the closed rows' counts; the panels and trackers again after a change.
  useEffect(() => {
    void readPanels();
    readGrowbots();
    readTrackers();
  }, [readPanels, readGrowbots, readTrackers]);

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
      <SettingsSection>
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
          <SettingsSub title="Launcher & map" />
          <LauncherLines />
          <MapStyleLine />
          <SettingsSub title="Notes & reading" />
          <SettingSwitch
            title="Tag notes with where you are"
            sub="Only with a fresh fix. Never waits for GPS."
            checked={locationOn}
            onChange={(on) => {
              setLocationCaptureEnabled(on);
              setLocationOn(on);
            }}
          />
          <ReadAloudLine />
          <DictationGateLine />
          {/* The owner's display zone, synced from this phone on app load: nothing to set. */}
          <SettingValue title="Time zone" value={<span aria-label="Time zone">{timezone}</span>} />
          <SettingsSub title="This device" />
          <StorageLine />
          <NotificationsLine />
          {typeof window.__jbrainKeyboard?.open === "function" && (
            <SettingLine
              id="keyboard"
              title="Phone keyboard"
              hint="Voice typing and the swipe keyboard are set up on the app's own screen."
            >
              <button type="button" onClick={() => window.__jbrainKeyboard?.open()}>
                Set up the keyboard
              </button>
            </SettingLine>
          )}
          <SettingValue title="Signed in as" value={deviceLabel} />
          {/* The only reliable way to confirm which bundle a cached PWA is really running. */}
          <SettingValue
            title="App build"
            mono
            value={
              <span
                title={BUILD_TIME ? `Built ${new Date(BUILD_TIME).toLocaleString()}` : undefined}
              >
                {buildLabel(BUILD_SHA, BUILD_TIME)}
              </span>
            }
          />
          <div className="sl-nest-block sl-body-fields">
            <ConfirmButton confirmLabel="Tap again to log out" onConfirm={onLogout}>
              Log out
            </ConfirmButton>
            <p className="sl-hint">Signs out this phone only.</p>
          </div>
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
          value={camerasSummary(cameras.cameras, cameras.failed)}
          open={open === "cameras"}
          onToggle={() => toggle("cameras")}
        >
          <CameraLines c={cameras} />
        </SettingsCategory>
        <SettingsCategory
          title="Desk panels"
          value={panelsSummary(panels.panels)}
          open={open === "panels"}
          onToggle={() => toggle("panels")}
          initialLine={initialPanel ? panelLine(initialPanel) : undefined}
        >
          <DeskPanels
            panels={panels.panels}
            error={panels.error}
            onChanged={() => void panels.read()}
            noticesFor={noticesFor}
            onNoticesShown={noticesShown}
          />
        </SettingsCategory>
        <SettingsCategory
          title="Radios"
          value={count(radios, "radio", "radios")}
          open={open === "radio"}
          onToggle={() => toggle("radio")}
        >
          <SdrRadioLines />
          <CallsignLine saved={callsign} onSaved={setCallsign} />
        </SettingsCategory>
        <SettingsCategory
          title="GrowBots"
          value={growbotsSummary(growbots.robots)}
          open={open === "growbots"}
          onToggle={() => toggle("growbots")}
        >
          <DeviceGrowbots />
        </SettingsCategory>
        <SettingsCategory
          title="PCs"
          value={count(pcs, "paired", "paired")}
          open={open === "pcs"}
          onToggle={() => toggle("pcs")}
        >
          <JControlPairing />
        </SettingsCategory>
        <SettingsCategory
          title="Location trackers"
          value={trackersSummary(trackers.devices)}
          open={open === "trackers"}
          onToggle={() => toggle("trackers")}
        >
          <DeviceTrackers
            devices={trackers.devices}
            failed={trackers.failed}
            onChanged={trackers.read}
          />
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

/** The launcher's hidden tiles and its order, both kept on this phone. Hiding and dragging stay
 *  the launcher's own long-press gesture; bringing a tile back and starting the order over are
 *  here too, so neither needs the gesture found first. */
function LauncherLines(): ReactNode {
  const [hidden, setHidden] = useState(hiddenTiles);
  const [ownOrder, setOwnOrder] = useState(hasOwnOrder);
  const [confirming, setConfirming] = useState(false);
  const names = new Map(launcherTileNames().map((t) => [t.target, t.title]));
  return (
    <>
      <SettingLine
        id="tiles"
        title="Hidden tiles"
        value={hidden.length ? `${hidden.length} hidden` : "None"}
        hint="Long-pressing a tile on the launcher hides it, or drags it to a new place."
      >
        {hidden.length === 0 && <p className="settings-meta">Every tile is showing.</p>}
        {hidden.map((t) => (
          <div key={t} className="sl-item">
            <span className="sl-item-t">
              {names.get(t) ?? t}
              <span className="sl-item-s">hidden</span>
            </span>
            <button
              type="button"
              className="seg"
              aria-label={`Show ${names.get(t) ?? t}`}
              onClick={() => {
                showTile(t);
                setHidden(hiddenTiles());
              }}
            >
              Show
            </button>
          </div>
        ))}
      </SettingLine>
      <SettingLine
        id="tileorder"
        title="Tile order"
        value={ownOrder ? "Your own" : "Default"}
        changed={ownOrder}
        hint="Hidden tiles stay hidden."
      >
        <button
          type="button"
          className="seg"
          disabled={!ownOrder}
          onClick={() => {
            if (!confirming) {
              setConfirming(true);
              return;
            }
            setConfirming(false);
            resetTileOrder();
            setOwnOrder(hasOwnOrder());
          }}
          onBlur={() => setConfirming(false)}
        >
          {confirming ? "Tap again to reset" : "Back to the default order"}
        </button>
      </SettingLine>
    </>
  );
}

const MAP_STYLE_LABEL: Record<TileScheme, string> = { dark: "Dark", light: "Light" };

/** The Location map's tiles, kept on this phone. */
function MapStyleLine(): ReactNode {
  const [scheme, setScheme] = useState<TileScheme>(readTileScheme);
  return (
    <SettingLine
      id="mapstyle"
      title="Map style"
      value={MAP_STYLE_LABEL[scheme]}
      hint="For the Location map on this phone."
    >
      <PickOne
        label="Map style"
        value={scheme}
        onPick={(k) => {
          writeTileScheme(k);
          setScheme(k);
        }}
        options={(Object.keys(MAP_STYLE_LABEL) as TileScheme[]).map((k) => ({
          key: k,
          label: MAP_STYLE_LABEL[k],
        }))}
      />
    </SettingLine>
  );
}

const GATE_LABEL: Record<Gate, string> = { low: "Low", medium: "Medium", high: "High" };

/** How loud a sound must be before dictation sends it to be heard: higher stops the engine
 *  writing words into a quiet room, at the price of a soft voice needing to speak up. */
function DictationGateLine(): ReactNode {
  const [gate, setGate] = useState<Gate>(getDictationGate);
  return (
    <SettingLine
      id="dictation-gate"
      title="Dictation noise gate"
      value={GATE_LABEL[gate]}
      hint={
        window.__jbrainKeyboard
          ? "Raise it if dictation types words while you're quiet. The phone keyboard follows it."
          : "Raise it if dictation types words while you're quiet."
      }
    >
      <PickOne
        label="Dictation noise gate"
        value={gate}
        onPick={(k) => {
          setDictationGate(k as Gate);
          setGate(k as Gate);
        }}
        options={GATES.map((k) => ({ key: k, label: GATE_LABEL[k] }))}
      />
    </SettingLine>
  );
}

/** The chat's auto-play, the same switch on this phone: the chat's own control still flips it. */
function ReadAloudLine(): ReactNode {
  const [on, setOn] = useState<boolean>(readAutoPlay);
  return (
    <SettingSwitch
      title="Read answers out loud"
      sub="On this phone only. The voice is in Server settings → Voice."
      checked={on}
      onChange={(next) => {
        writeAutoPlay(next);
        setOn(next);
      }}
    />
  );
}
