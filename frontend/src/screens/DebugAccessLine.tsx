// Server settings → Access → Debug access for Claude (DESIGN.md "Server settings and Device
// settings"; the token rows are owner's pick C of docs/mocks/access-page/): owner-minted,
// revocable, time-boxed capability tokens. Each row is a switch (on = working, off =
// suspended) and a two-tap ✕; a new token lands at the top of the list with its one-time
// payload, since that row is the one to copy from.

import { type ReactNode, useEffect, useState } from "react";
import { ApiError, type DebugToken, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { SettingLine } from "../components/SettingsList";
import { LockIcon } from "../components/icons";
import { defaultTokenLabel, isLiveToken, tokenWhen } from "../debugAccess";

type Ttl = "1" | "24" | "168" | "720";
const TTL_OPTIONS: { key: Ttl; label: string }[] = [
  { key: "1", label: "1h" },
  { key: "24", label: "24h" },
  { key: "168", label: "7d" },
  { key: "720", label: "30d" },
];

export const DEBUG_CAUTION =
  "A live key can run prompts, read-only SQL and read logs until it ends.";

export function DebugAccessLine(): ReactNode {
  const [tokens, setTokens] = useState<DebugToken[] | null>(null);
  const [label, setLabel] = useState("");
  const [ttl, setTtl] = useState<Ttl>("24");
  // The payload (server URL + key) is shown ONCE, under the row it belongs to.
  const [minted, setMinted] = useState<{ id: string; payload: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [revokingAll, setRevokingAll] = useState(false);

  function load() {
    void api
      .debugTokens()
      .then(setTokens)
      .catch(() => setTokens([]));
  }
  useEffect(load, []);

  function mint() {
    setError(null);
    setCopied(false);
    void api
      .mintDebugToken(label.trim() || defaultTokenLabel(), Number(ttl))
      .then((m) => {
        setMinted({ id: m.id, payload: m.payload });
        setLabel("");
        load();
      })
      .catch((e) => {
        setError(
          e instanceof ApiError && e.status === 409
            ? "Debug access is off on the server (set JBRAIN_DEBUG_ACCESS_ENABLED)."
            : e instanceof ApiError && e.status === 422
              ? e.message
              : "Could not mint a token.",
        );
      });
  }

  function toggle(t: DebugToken) {
    const call = t.suspended_at ? api.resumeDebugToken(t.id) : api.suspendDebugToken(t.id);
    void call.then(load).catch(() => {});
  }

  function revoke(id: string) {
    setRevoking(null);
    if (minted?.id === id) setMinted(null);
    void api
      .revokeDebugToken(id)
      .then(load)
      .catch(() => {});
  }

  function revokeAll(ids: string[]) {
    setRevokingAll(false);
    setMinted(null);
    void Promise.allSettled(ids.map((id) => api.revokeDebugToken(id))).then(load);
  }

  const now = Date.now();
  // Newest first, so a token just minted is the top row; revoked/expired ones are dropped
  // rather than kept as history.
  const live = (Array.isArray(tokens) ? tokens : [])
    .filter((t) => isLiveToken(t, now))
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
  const offCount = live.filter((t) => t.suspended_at).length;

  const payloadBlock = minted && (
    <div className="debug-token-payload">
      <p className="settings-meta debug-token-fresh">
        New. Copy it now; it's shown once and can't be recovered.
      </p>
      <input
        className="feed-url"
        readOnly
        value={minted.payload}
        aria-label="Debug token payload"
        onFocus={(e) => e.currentTarget.select()}
      />
      <div className="debug-token-payload-actions">
        <button
          type="button"
          className="debug-mint-go"
          onClick={() => {
            void navigator.clipboard?.writeText(minted.payload);
            setCopied(true);
          }}
        >
          {copied ? "Copied" : "Copy"}
        </button>
        <a
          className="debug-console-link"
          href={`/debug-console.html#${minted.payload}`}
          target="_blank"
          rel="noreferrer"
        >
          Open console
        </a>
        <button type="button" onClick={() => setMinted(null)}>
          Hide
        </button>
      </div>
    </div>
  );
  // A token the list hasn't caught up with yet still shows its payload, at the top.
  const orphan = minted != null && !live.some((t) => t.id === minted.id);

  const onCount = live.length - offCount;
  return (
    <SettingLine
      id="debug"
      title="Debug access for Claude"
      value={tokens === null ? "…" : `${onCount} live`}
    >
      <p className="settings-meta">
        A time-boxed key for an assistant: prompts on your model, read-only SQL, logs, model
        routing.
      </p>
      <p className="settings-meta debug-caution">
        <LockIcon size={16} />
        <span>Reads health, finance and location data. Treat it like a password.</span>
      </p>
      {onCount > 0 && <p className="sl-hint">{DEBUG_CAUTION}</p>}
      <div className="debug-mint" aria-label="New debug token">
        <input
          value={label}
          placeholder={`Name (${defaultTokenLabel()})`}
          aria-label="Debug token label"
          onChange={(e) => setLabel(e.currentTarget.value)}
        />
        <div className="debug-mint-row">
          <PickOne label="Token lifetime" options={TTL_OPTIONS} value={ttl} onPick={setTtl} />
          <button type="button" className="debug-mint-go" aria-label="Mint token" onClick={mint}>
            Mint
          </button>
        </div>
      </div>
      {error && <p className="settings-meta settings-error debug-error">{error}</p>}

      <div className="debug-tokens">
        <div className="debug-tokens-head">
          <h2 className="settings-label">
            On · {live.length - offCount}
            <span className="debug-tokens-off">Off · {offCount}</span>
          </h2>
          {live.length > 0 && (
            <button
              type="button"
              className="debug-revoke-all"
              onClick={() =>
                revokingAll ? revokeAll(live.map((t) => t.id)) : setRevokingAll(true)
              }
              onBlur={() => setRevokingAll(false)}
            >
              {revokingAll ? "Tap to revoke all" : "Revoke all"}
            </button>
          )}
        </div>
        {orphan && payloadBlock}
        {live.length === 0 && !orphan ? (
          <p className="settings-meta">
            No live tokens. Nothing can reach the box with a debug key.
          </p>
        ) : live.length === 0 ? null : (
          <ul className="debug-token-list" aria-label="Debug tokens">
            {live.map((t) => {
              const on = !t.suspended_at;
              const isNew = minted?.id === t.id;
              return (
                <li key={t.id} className={`debug-token-row${isNew ? " debug-token-new" : ""}`}>
                  <div className="debug-token-line">
                    <button
                      type="button"
                      role="switch"
                      aria-checked={on}
                      aria-label={t.label}
                      className={`settings-switch${on ? " on" : ""}`}
                      onClick={() => toggle(t)}
                    >
                      <span className="knob" />
                    </button>
                    <div className="debug-token-main">
                      <span className={`debug-token-name${on ? "" : " off"}`}>{t.label}</span>
                      <p className="settings-meta">{tokenWhen(t, now)}</p>
                    </div>
                    <button
                      type="button"
                      className={`debug-token-x${revoking === t.id ? " armed" : ""}`}
                      aria-label={
                        revoking === t.id
                          ? `Revoke ${t.label}? Tap to confirm`
                          : `Revoke ${t.label}`
                      }
                      onClick={() => (revoking === t.id ? revoke(t.id) : setRevoking(t.id))}
                      onBlur={() => setRevoking(null)}
                    >
                      {revoking === t.id ? "Revoke?" : "✕"}
                    </button>
                  </div>
                  {isNew && payloadBlock}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </SettingLine>
  );
}
