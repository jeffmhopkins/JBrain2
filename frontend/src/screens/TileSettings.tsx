// The Tile line in Server settings → Connections: the owner's Tile (Life360) sign-in, kept on
// the box like the other stored credentials, and the Tiles it linked. The box uses each Tile's
// key to recognize it over Bluetooth; the password lets it sign in again without asking.

import { type ReactNode, useEffect, useState } from "react";
import { type TileSettings, api } from "../api/client";
import { SettingLine } from "../components/SettingsList";

export interface Tiles {
  tiles: TileSettings | null;
  setTiles: (t: TileSettings) => void;
}

declare global {
  interface Window {
    /** Set by the Android app (android PageBridge.kt): asks for Nearby devices, then has the
     *  location tracker listen for Tiles while it runs. */
    __jbrainListenTiles?: (() => void) | undefined;
  }
}

/** Read live: the app can add the hook after this module loads. */
function phoneListener(): (() => void) | null {
  const f = typeof window === "undefined" ? undefined : window.__jbrainListenTiles;
  return typeof f === "function" ? () => f() : null;
}

const NOT_LINKED: TileSettings = { email: "", password_present: false, linked: false, tiles: [] };

// An older box answers this route with its SPA page or a 404 body: read it as not linked.
function shaped(t: TileSettings): TileSettings {
  return t && Array.isArray(t.tiles) ? t : NOT_LINKED;
}

export function useTiles(): Tiles {
  const [tiles, setTiles] = useState<TileSettings | null>(null);
  useEffect(() => {
    let stale = false;
    api
      .getTileSettings()
      .then((t) => {
        if (!stale) setTiles(shaped(t));
      })
      .catch(() => {
        if (!stale) setTiles(NOT_LINKED);
      });
    return () => {
      stale = true;
    };
  }, []);
  return { tiles, setTiles };
}

export function TileLine({ t }: { t: Tiles }): ReactNode {
  const { tiles } = t;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ringing, setRinging] = useState<string | null>(null);
  const [rang, setRang] = useState<string | null>(null);

  function ring(id: string) {
    setRang(null);
    setRinging(id);
    void api
      .ringTile(id)
      .then((r) => setRang(r.message))
      .catch((err: unknown) =>
        setRang(err instanceof Error ? err.message : "Couldn't reach the box."),
      )
      .finally(() => setRinging(null));
  }

  function run(work: Promise<TileSettings>) {
    setError(null);
    setBusy(true);
    void work
      .then((next) => {
        t.setTiles(shaped(next));
        setPassword("");
        setEmail("");
      })
      .catch((err: unknown) =>
        setError(err instanceof Error ? err.message : "Couldn't reach the box."),
      )
      .finally(() => setBusy(false));
  }

  function link() {
    const e = email.trim();
    run(api.linkTiles({ ...(e ? { email: e } : {}), ...(password ? { password } : {}) }));
  }

  const count = tiles?.tiles.length ?? 0;
  const status =
    tiles === null ? "…" : tiles.linked ? `${count} Tile${count === 1 ? "" : "s"}` : "Not linked";
  // The saved password goes only with the saved email.
  const sameAccount = !email.trim() || email.trim() === tiles?.email;
  const canLink = Boolean(
    (email.trim() || tiles?.email) && (password || (sameAccount && tiles?.password_present)),
  );
  return (
    <SettingLine
      id="tiles"
      title="Tile"
      value={<span aria-label="Tile status">{status}</span>}
      hint="Sign in with your Tile or Life360 email and password. The box keeps them, and each Tile's key, so it can tell your Tiles apart from anyone else's over Bluetooth. Keys and the password never leave the box."
    >
      <label className="settings-field">
        Email
        <input
          type="email"
          autoComplete="off"
          placeholder={tiles?.email || "Your Tile or Life360 email"}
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
          placeholder={tiles?.password_present ? "•••••• (saved)" : "Your Tile or Life360 password"}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </label>
      <div className="settings-actions">
        <button type="button" className="seg" disabled={busy || !canLink} onClick={link}>
          {busy ? "Signing in…" : tiles?.linked && !password ? "Refresh Tiles" : "Link Tiles"}
        </button>
        <button
          type="button"
          className="seg"
          aria-label="Unlink Tiles"
          disabled={busy || (!tiles?.linked && !tiles?.password_present)}
          onClick={() => run(api.unlinkTiles())}
        >
          Unlink
        </button>
      </div>
      <p className="settings-meta">
        This is your Tile app account, which is separate from Life360. Signed in to Tile with
        Google? Set a Tile password first with Forgot password on the Tile app's sign-in screen.
      </p>
      {tiles?.linked && phoneListener() && (
        <div className="settings-actions">
          <button
            type="button"
            className="seg"
            onClick={() => {
              try {
                phoneListener()?.();
              } catch {
                // The app's own prompt says what happened; nothing for the page to undo.
              }
            }}
          >
            Listen with this phone too
          </button>
          <p className="settings-meta">
            The phone hears your Tiles while location sharing is on, and sends each one with where
            you were. Android asks for Nearby devices once.
          </p>
        </div>
      )}
      {tiles?.linked && (
        <ul className="settings-meta" aria-label="Linked Tiles">
          {tiles.tiles.map((tile, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: two Tiles can share a name.
            <li key={i}>
              {tile.name}
              {tile.id && (
                <>
                  {" "}
                  <button
                    type="button"
                    className="seg"
                    aria-label={`Ring ${tile.name}`}
                    disabled={ringing !== null}
                    onClick={() => tile.id && ring(tile.id)}
                  >
                    {ringing === tile.id ? "Ringing…" : "Ring"}
                  </button>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {tiles?.linked && (
        <output className="settings-meta">
          {rang ??
            "Ring plays a Tile's song from the box, so it has to be near the box. It takes about 20 seconds."}
        </output>
      )}
      {error && (
        <p className="settings-meta settings-error" role="alert">
          {error}
        </p>
      )}
    </SettingLine>
  );
}
