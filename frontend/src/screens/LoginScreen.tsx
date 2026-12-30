import { type FormEvent, useEffect, useState } from "react";
import { ApiError, type Principal, type SignInHere, api } from "../api/client";

/** Best-effort "Chrome on Android"-style default so devices are tellable apart. */
function defaultDeviceLabel(): string {
  const ua = navigator.userAgent;
  const browser = ua.includes("Firefox")
    ? "Firefox"
    : ua.includes("Edg")
      ? "Edge"
      : ua.includes("Chrome")
        ? "Chrome"
        : ua.includes("Safari")
          ? "Safari"
          : "Browser";
  const platform = ua.includes("Android")
    ? "Android"
    : /iPhone|iPad/.test(ua)
      ? "iOS"
      : ua.includes("Mac")
        ? "macOS"
        : ua.includes("Win")
          ? "Windows"
          : ua.includes("Linux")
            ? "Linux"
            : "device";
  return `${browser} on ${platform}`;
}

const RETRY_MS = 5000;

interface LoginScreenProps {
  onLogin: (principal: Principal) => void;
}

export function LoginScreen({ onLogin }: LoginScreenProps) {
  const [ownerKey, setOwnerKey] = useState("");
  const [deviceLabel, setDeviceLabel] = useState(defaultDeviceLabel);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The box takes the key only from home; null until it says. The field shows only once the
  // box has said yes: a page that can't reach the box can't sign in anyway, and offering the
  // field there reads as the public site taking the key.
  const [here, setHere] = useState<SignInHere | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  const [attempt, setAttempt] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` is the trigger to ask again
  useEffect(() => {
    let live = true;
    let retry: ReturnType<typeof setTimeout> | undefined;
    api.signInHere().then(
      (said) => {
        if (!live) return;
        setUnreachable(false);
        setHere(said);
      },
      () => {
        if (!live) return;
        setUnreachable(true);
        // The box comes back on its own after an update or restart; meet it there.
        retry = setTimeout(() => setAttempt((n) => n + 1), RETRY_MS);
      },
    );
    return () => {
      live = false;
      clearTimeout(retry);
    };
  }, [attempt]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.login(ownerKey.trim(), deviceLabel.trim());
      onLogin(await api.me());
    } catch (err) {
      // A 403 is not always about where this is (a cross-site refusal is one too), so ask.
      const said =
        err instanceof ApiError && err.status === 403
          ? await api.signInHere().catch(() => null)
          : null;
      if (said?.allowed === false) setHere(said);
      else
        setError(
          err instanceof ApiError && err.status === 401
            ? "Invalid owner key."
            : "Login failed. Is the server reachable?",
        );
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <h1 className="wordmark login-wordmark">
        JBrain<i>.</i>
      </h1>
      {here === null ? (
        unreachable ? (
          <Unreachable onRetry={() => setAttempt((n) => n + 1)} />
        ) : (
          <p className="muted">Checking the connection…</p>
        )
      ) : here.allowed === false ? (
        <AwayFromHome seen={here.seen} />
      ) : (
        <form onSubmit={submit}>
          <label htmlFor="owner-key">Owner key</label>
          <textarea
            id="owner-key"
            value={ownerKey}
            onChange={(e) => setOwnerKey(e.target.value)}
            placeholder="Paste your owner key"
            rows={3}
            autoComplete="off"
            required
          />
          <label htmlFor="device-label">Device label</label>
          <input
            id="device-label"
            value={deviceLabel}
            onChange={(e) => setDeviceLabel(e.target.value)}
            maxLength={200}
            required
          />
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <button type="submit" disabled={busy || ownerKey.trim() === ""}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
      )}
    </main>
  );
}

function Unreachable({ onRetry }: { onRetry: () => void }) {
  return (
    <>
      <p role="alert">
        Can't reach JBrain right now. It may be restarting or updating. This page tries again on its
        own.
      </p>
      <button type="button" onClick={onRetry}>
        Try again
      </button>
    </>
  );
}

/** In the app, the page shows here only once this phone's own sign-in has lapsed or it was
 *  removed, so it can't say "use the app"; it says how to pair the phone again instead. */
function AwayFromHome({ seen }: { seen: string }) {
  const inApp = / JBrainOwner\//.test(navigator.userAgent);
  return (
    <>
      {inApp ? (
        <p>
          This phone isn't signed in. At home, open Settings → Devices in a browser at the box's
          home address, such as https://jbrain.local, and pair it again.
        </p>
      ) : (
        <p>
          Sign-in works only at home. Away from home, use the JBrain app on your phone. At home,
          open the box's home address, such as https://jbrain.local, in a browser.
        </p>
      )}
      {seen && <p className="muted">The box saw this browser at {seen}.</p>}
    </>
  );
}
