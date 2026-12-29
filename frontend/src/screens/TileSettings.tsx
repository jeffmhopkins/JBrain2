// Device settings → Your other devices → Tiles (docs/mocks/tile-settings/, the owner's OK of
// 2026-12-29). Tiles are things the owner carries, so they sit with the other devices: whether
// this phone listens, each Tile with where it was last heard and a Ring, and the Tile (Life360)
// account folded to one line once linked. The account lives here, not in Server settings,
// because linking it is the step that makes Tiles appear at all. The box keeps the password and
// each Tile's key; neither comes back.

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { type PlaceGeofence, type TileSettings, type TileTracker, api } from "../api/client";
import { SettingSwitch } from "../components/SettingsControls";
import { SettingLine, SettingsSub } from "../components/SettingsList";
import { BY, Bars, TileBadge, ago, tileStatus } from "./LocationTiles";

/** What the app says of its Tile listening: `on` is the owner's choice with leave given, and
 *  `why` is what keeps an on switch from hearing, or the missing leave behind an off one. */
export interface PhoneTiles {
  on: boolean;
  why: "nearby" | "location" | "sharing" | "bluetooth" | null;
}

declare global {
  interface Window {
    /** Set by the Android app (android PageBridge.kt). `state` has it answer through
     *  `__jbrainTilesState`; `on` asks for Nearby devices if it must, then listens. */
    __jbrainTiles?:
      | { state: () => void; on: () => void; off: () => void; ring?: (id: string) => void }
      | undefined;
    /** Set by this page for the app's ring from the phone: each step, then `done`. */
    __jbrainTileRang?: ((r: PhoneRang) => void) | undefined;
    /** Set by this page for the app to answer on. */
    __jbrainTilesState?: ((s: PhoneTiles) => void) | undefined;
    /** An older app's one-way "listen", with no way to stop or to say what it is doing. */
    __jbrainListenTiles?: (() => void) | undefined;
  }
}

/** What the app says of a ring from the phone. */
export interface PhoneRang {
  id: string;
  step?: string;
  done?: boolean;
  ok?: boolean;
  message?: string;
}

// The phone scans 15 s, waits up to 35 s to connect, then the handshake (a minute at its
// slowest) and the song.
const PHONE_RING_MS = 180_000;

/** Rings a Tile from the phone, when the app can. Null outside an app that rings. */
export function phoneRinger(): ((id: string, step: (s: string) => void) => Promise<string>) | null {
  const app = typeof window === "undefined" ? undefined : window.__jbrainTiles;
  const ring = app?.ring;
  if (typeof ring !== "function") return null;
  return (id, step) =>
    new Promise((resolve, reject) => {
      const quit = window.setTimeout(() => {
        window.__jbrainTileRang = undefined;
        reject(new Error("The phone didn't say how the ring went."));
      }, PHONE_RING_MS);
      window.__jbrainTileRang = (r) => {
        if (r?.id !== id) return;
        if (!r.done) {
          if (r.step) step(r.step);
          return;
        }
        window.clearTimeout(quit);
        window.__jbrainTileRang = undefined;
        if (r.ok) resolve(r.message ?? "Ringing from this phone.");
        else reject(new Error(r.message ?? "Couldn't ring it from this phone."));
      };
      ring(id);
    });
}

const NOT_LINKED: TileSettings = { email: "", password_present: false, linked: false, tiles: [] };
// The app's answer can lag a change: Android's prompt, or the tracker starting the scan.
const PHONE_RECHECK_MS = 4_000;
const HOUR = 3_600_000;

// An older box answers this route with its SPA page or a 404 body: read it as not linked.
function shaped(t: TileSettings): TileSettings {
  return t && Array.isArray(t.tiles) ? t : NOT_LINKED;
}

export interface Tiles {
  settings: TileSettings | null;
  setSettings: (t: TileSettings) => void;
  /** Sightings by Tile id; empty until read, and on a box with none. */
  heard: TileTracker[];
  places: PlaceGeofence[];
  read: () => void;
}

export function useTiles(): Tiles {
  const [settings, setSettings] = useState<TileSettings | null>(null);
  const [heard, setHeard] = useState<TileTracker[]>([]);
  const [places, setPlaces] = useState<PlaceGeofence[]>([]);
  const [tick, setTick] = useState(0);
  const read = useCallback(() => setTick((n) => n + 1), []);
  useEffect(() => {
    let stale = false;
    void tick;
    api
      .getTileSettings()
      .then((t) => !stale && setSettings(shaped(t)))
      .catch(() => !stale && setSettings(NOT_LINKED));
    api
      .listTiles()
      .then((t) => !stale && setHeard(t))
      .catch(() => {});
    api
      .listLocationPlaces()
      .then((p) => !stale && setPlaces(p))
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [tick]);
  return { settings, setSettings, heard, places, read };
}

/** The Tiles row's value: how many, and how many were left somewhere. */
export function tilesSummary(t: Tiles, now: number): string {
  const s = t.settings;
  if (s === null) return "";
  if (!s.linked) return "Not linked";
  const mine = new Set(s.tiles.map((x) => x.id));
  const left = t.heard.filter(
    (x) => mine.has(x.id) && tileStatus(x, [], now).state === "left",
  ).length;
  const n = s.tiles.length;
  return left ? `${n} · ${left} left behind` : String(n);
}

function usePhoneTiles(): { state: PhoneTiles | null; set: (on: boolean) => void } | null {
  const app = typeof window === "undefined" ? undefined : window.__jbrainTiles;
  const [state, setState] = useState<PhoneTiles | null>(null);
  useEffect(() => {
    if (!app) return;
    window.__jbrainTilesState = (s) => setState({ on: Boolean(s?.on), why: s?.why ?? null });
    app.state();
    const every = window.setInterval(() => app.state(), PHONE_RECHECK_MS);
    return () => {
      window.clearInterval(every);
      window.__jbrainTilesState = undefined;
    };
  }, [app]);
  if (!app) return null;
  return {
    state,
    set: (on) => {
      if (on) app.on();
      else app.off();
      // The answer that follows comes once Android's prompt is closed.
      window.setTimeout(() => app.state(), 800);
    },
  };
}

const WHY: Record<NonNullable<PhoneTiles["why"]>, string> = {
  nearby: "allow Nearby devices for JBrain first",
  location: "this phone isn't sharing its location with the box",
  sharing: "waiting for location sharing to be on",
  bluetooth: "turn on Bluetooth",
};

function PhoneSwitch({
  heard,
  now,
  linked,
}: {
  heard: TileTracker[];
  now: number;
  linked: boolean;
}): ReactNode {
  const phone = usePhoneTiles();
  const [asked, setAsked] = useState(false);
  if (phone === null) {
    if (!linked) return null;
    const old = typeof window === "undefined" ? undefined : window.__jbrainListenTiles;
    if (typeof old !== "function") return null;
    // An older app can only start listening, and can't say whether it did.
    return (
      <SettingLine
        id="tiles-phone"
        title="Listen with this phone"
        value={asked ? "Asked" : "Off"}
        hint="Update the JBrain app to see whether it's listening and to turn it off."
      >
        <div className="settings-actions">
          <button
            type="button"
            className="seg"
            onClick={() => {
              setAsked(true);
              try {
                old();
              } catch {
                // The app's own prompt says what happened; nothing for the page to undo.
              }
            }}
          >
            Listen with this phone
          </button>
        </div>
      </SettingLine>
    );
  }
  const s = phone.state;
  // Unlinked, it shows only while the phone still listens, so there is a way to stop it.
  if (!linked && !s?.on) return null;
  const recent = heard.filter((t) =>
    [t.last_heard, ...t.recent].some((x) => x?.by === "phone" && now - Date.parse(x.at) < HOUR),
  ).length;
  let sub: ReactNode = "Hears your Tiles wherever you go and places them where you are.";
  if (s?.on && !s.why)
    sub = (
      <>
        <span className="ts-ok">On</span>
        {recent > 0 && ` · heard ${recent} Tile${recent === 1 ? "" : "s"} in the last hour`}
      </>
    );
  else if (s?.why)
    sub = (
      <>
        <span className="ts-warn">{s.on ? "Not listening" : "Off"}</span> · {WHY[s.why]}
      </>
    );
  return (
    <SettingSwitch
      title="Listen with this phone"
      sub={sub}
      checked={s === null ? null : s.on}
      onChange={phone.set}
    />
  );
}

function TileRow({
  name,
  tile,
  heard,
  places,
  now,
  ringing,
  rang,
  onRing,
}: {
  name: string;
  tile: { id?: string };
  heard: TileTracker | undefined;
  places: PlaceGeofence[];
  now: number;
  ringing: string | null;
  rang: { id: string; message: string } | null;
  onRing: (id: string) => void;
}): ReactNode {
  const s = heard ? tileStatus(heard, places, now) : null;
  const last = heard?.last_heard ?? null;
  const id = tile.id;
  return (
    <>
      <div className="ts-row">
        <TileBadge state={s?.state ?? "old"} />
        <span className="lt-text">
          <span className="lt-name">{name}</span>
          <span className={`lt-heard${s?.state === "left" ? " ts-warn" : ""}`}>
            {last && s ? `${s.where} · ${ago(last.at, now)} · ${BY[last.by]}` : "Not heard yet"}
          </span>
        </span>
        {s?.near && <Bars n={s.bars} word="" />}
        {id && (
          <button
            type="button"
            className={`ts-ring${ringing === id ? " on" : ""}`}
            aria-label={`Ring ${name}`}
            disabled={ringing !== null}
            onClick={() => onRing(id)}
          >
            {ringing === id ? "Ringing…" : "Ring"}
          </button>
        )}
      </div>
      {id && rang?.id === id && <output className="ts-status">{rang.message}</output>}
    </>
  );
}

function Account({ t }: { t: Tiles }): ReactNode {
  const tiles = t.settings;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Set by a refused sign-in, cleared only by one that works, so a retry keeps its fields.
  const [refused, setRefused] = useState(false);

  function run(work: Promise<TileSettings>) {
    setError(null);
    setBusy(true);
    void work
      .then((next) => {
        setRefused(false);
        t.setSettings(shaped(next));
        setPassword("");
        setEmail("");
        t.read();
      })
      .catch((err: unknown) => {
        setRefused(true);
        setError(err instanceof Error ? err.message : "Couldn't reach the box.");
      })
      .finally(() => setBusy(false));
  }

  const linked = Boolean(tiles?.linked);
  // A refused refresh means the saved sign-in no longer works: offer the fields again.
  const fields = !linked || refused;
  const typed = email.trim();
  // The saved password goes only with the saved email.
  const sameAccount = !typed || typed === tiles?.email;
  const canLink = Boolean(
    (typed || tiles?.email) && (password || (sameAccount && tiles?.password_present)),
  );
  const n = tiles?.tiles.length ?? 0;
  return (
    <SettingLine
      id="tile-account"
      title={linked ? "Linked" : "Tile account"}
      value={
        <span aria-label="Tile status">
          {tiles === null
            ? "…"
            : linked
              ? `${tiles.email} · ${n} Tile${n === 1 ? "" : "s"}`
              : "Not linked"}
        </span>
      }
      hint={
        linked
          ? "The box keeps the password and each Tile's key, and neither ever leaves it."
          : "Your Tile app account, which is separate from Life360. Signed in to Tile with Google? Set a Tile password first with Forgot password on the Tile app's sign-in screen."
      }
    >
      {fields && (
        <>
          <label className="settings-field">
            Email
            <input
              type="email"
              autoComplete="off"
              placeholder={tiles?.email || "Your Tile email"}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <label className="settings-field">
            Password
            <input
              type="password"
              // Not this box's own sign-in, so the browser must not fill one in.
              autoComplete="new-password"
              placeholder={tiles?.password_present ? "•••••• (saved)" : "Your Tile password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
        </>
      )}
      <div className="settings-actions">
        <button
          type="button"
          className="seg"
          disabled={busy || !canLink}
          onClick={() =>
            run(
              api.linkTiles({
                ...(typed ? { email: typed } : {}),
                ...(password ? { password } : {}),
              }),
            )
          }
        >
          {busy ? "Signing in…" : linked && !password ? "Refresh Tiles" : "Link Tiles"}
        </button>
        <button
          type="button"
          className="seg"
          aria-label="Unlink Tiles"
          disabled={busy || (!linked && !tiles?.password_present)}
          onClick={() => run(api.unlinkTiles())}
        >
          Unlink
        </button>
      </div>
      {error && (
        <p className="settings-meta settings-error" role="alert">
          {error}
        </p>
      )}
    </SettingLine>
  );
}

export function TileLines({ t, now = Date.now() }: { t: Tiles; now?: number }): ReactNode {
  const [ringing, setRinging] = useState<string | null>(null);
  const [rang, setRang] = useState<{ id: string; message: string } | null>(null);
  const settings = t.settings;

  const phone = phoneRinger();

  function ring(id: string) {
    setRang(null);
    setRinging(id);
    const say = (message: string) => setRang({ id, message });
    void api
      .ringTile(id)
      .then((r) => {
        // The box tries first; a Tile it can't hear may be with the phone.
        if (r.status !== "not_heard" || !phone) return say(r.message);
        say("The box can't hear it. Trying this phone…");
        return phone(id, (step) => say(`From this phone: ${step}…`)).then(say);
      })
      .catch((err: unknown) =>
        setRang({ id, message: err instanceof Error ? err.message : "Couldn't reach the box." }),
      )
      .finally(() => setRinging(null));
  }

  const byId = new Map(t.heard.map((x) => [x.id, x]));
  return (
    <>
      {settings !== null && <PhoneSwitch heard={t.heard} now={now} linked={settings.linked} />}
      {settings?.linked && settings.tiles.length > 0 && (
        <>
          <SettingsSub title="Your Tiles" />
          <ul className="ts-list" aria-label="Your Tiles">
            {settings.tiles.map((tile, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: two Tiles can share a name.
              <li key={i}>
                <TileRow
                  name={tile.name}
                  tile={tile}
                  heard={tile.id ? byId.get(tile.id) : undefined}
                  places={t.places}
                  now={now}
                  ringing={ringing}
                  rang={rang}
                  onRing={ring}
                />
              </li>
            ))}
          </ul>
          <p className="sl-hint">
            {phone
              ? "Ring plays a Tile's song. The box tries first; a Tile it can't hear rings from this phone if the phone is near it."
              : "Ring plays a Tile's song from the box, so the Tile has to be near the box. It takes about 20 seconds."}
          </p>
        </>
      )}
      <Account t={t} />
    </>
  );
}
