// The external-LLM session screen: a token-gated public endpoint that exposes the
// on-box coder to a remote OpenAI-compatible client (grok build). Shows the endpoint URL
// + how to wire it, the secret (only right after minting — never recoverable), live
// token-usage stats, an on/off toggle, and delete. Opened from Server settings → Access.

import { useState } from "react";
import { api } from "../api/client";
import { useBackLayer } from "../backLayers";
import { ChevronLeftIcon } from "../components/icons";
import type { ExternalSession } from "../externalLlm";

function fmt(n: number): string {
  return n.toLocaleString();
}

export function ExternalSessionScreen({
  session,
  secret = null,
  url,
  onClose,
  onChanged,
}: {
  session: ExternalSession;
  // The bearer secret, present ONLY immediately after minting (shown once).
  secret?: string | null;
  // The endpoint base URL the remote points OPENAI_BASE_URL at (append `/v1`).
  url: string;
  onClose: () => void;
  // Called after a toggle/delete so the Settings list refreshes.
  onChanged: () => void;
}) {
  // It opens over Settings, so the phone's back gesture closes it rather than leaving Settings.
  useBackLayer(onClose);
  const [enabled, setEnabled] = useState(session.enabled);
  const [busy, setBusy] = useState(false);
  const [confirmDel, setConfirmDel] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);

  // The bearer secret is shown only at mint; afterwards the recipes carry a placeholder
  // the owner fills in. OpenAI clients want the `/v1` suffix on the base URL (the client
  // appends `/chat/completions`).
  const tok = secret ?? "<token>";
  const grokCmd = `OPENAI_BASE_URL=${url}/v1 \\\n  OPENAI_API_KEY=${tok} \\\n  grok`;
  // Windows has no easy inline env-var form, so we host a setup script (api/install.py)
  // that installs the CLI and prompts for this URL + token. Derive the host from the
  // endpoint so the one-liner is correct on any deployment.
  let host = "";
  try {
    host = new URL(url).origin;
  } catch {
    // Tests pass a relative url; production always passes an absolute one.
  }
  const grokWinCmd = `irm ${host}/api/install/grok.ps1 | iex`;

  async function toggle() {
    const next = !enabled;
    setEnabled(next); // optimistic
    setBusy(true);
    try {
      await api.externalSetEnabled(session.id, next);
      onChanged();
    } catch {
      setEnabled(!next); // revert on failure
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setBusy(true);
    try {
      await api.externalRevoke(session.id);
      onChanged();
      onClose();
    } finally {
      setBusy(false);
    }
  }

  function copy(what: string, value: string) {
    void navigator.clipboard?.writeText(value);
    setCopied(what);
  }

  return (
    <section className="jcode-screen">
      <header className="jcode-bar">
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={22} />
        </button>
        <span className="jcode-sesshead">
          <span className={`jcode-sd${enabled ? " live" : ""}`} />
          <span className="jcode-repo">{session.label || "external session"}</span>
          <span className="jcode-branch">external LLM</span>
        </span>
      </header>

      <div className="jcode-body jcode-extbody">
        {/* On/off — the kill switch. */}
        <div className="jcode-extrow">
          <div>
            <span className="jcode-extlabel">Endpoint {enabled ? "enabled" : "off"}</span>
            <p className="jcode-empty">
              {enabled
                ? "Accepting requests while the coder is loaded."
                : "Off — the remote gets refused until you switch it on."}
            </p>
          </div>
          <button
            type="button"
            className={`jcode-toggle${enabled ? " on" : ""}`}
            role="switch"
            aria-checked={enabled}
            aria-label="Enabled"
            disabled={busy}
            onClick={toggle}
          >
            <span className="jcode-toggle-knob" />
          </button>
        </div>

        {/* The secret — shown once, right after minting. */}
        {secret && (
          <div className="jcode-extcard jcode-extsecret">
            <span className="jcode-extlabel">Access token</span>
            <p className="jcode-empty">Copy it now — it's shown once and can't be recovered.</p>
            <input
              className="jcode-share-input"
              readOnly
              value={secret}
              aria-label="Access token"
              onFocus={(e) => e.currentTarget.select()}
            />
            <button type="button" className="jcode-act" onClick={() => copy("secret", secret)}>
              {copied === "secret" ? "Copied ✓" : "Copy token"}
            </button>
          </div>
        )}

        {/* The endpoint + how to wire a remote grok build client to it. */}
        <div className="jcode-extcard">
          <span className="jcode-extlabel">Endpoint</span>
          <input
            className="jcode-share-input"
            readOnly
            value={url}
            aria-label="Endpoint URL"
            onFocus={(e) => e.currentTarget.select()}
          />
          <button type="button" className="jcode-act" onClick={() => copy("url", url)}>
            {copied === "url" ? "Copied ✓" : "Copy URL"}
          </button>
          <p className="jcode-empty">
            Point a remote coder at it — expand a recipe and copy. Requests run on your loaded
            coder, whatever model the client asks for.
          </p>

          {/* Wire-up recipe — OpenAI (grok build), copyable. */}
          <details className="jcode-extrecipe">
            <summary>grok build (OpenAI)</summary>
            <span className="jcode-extlabel">macOS / Linux</span>
            <pre className="jcode-extcode">{grokCmd}</pre>
            <button type="button" className="jcode-act" onClick={() => copy("grok", grokCmd)}>
              {copied === "grok" ? "Copied ✓" : "Copy"}
            </button>
            <span className="jcode-extlabel">Windows (PowerShell)</span>
            <pre className="jcode-extcode">{grokWinCmd}</pre>
            <button type="button" className="jcode-act" onClick={() => copy("grokwin", grokWinCmd)}>
              {copied === "grokwin" ? "Copied ✓" : "Copy"}
            </button>
            <p className="jcode-empty">
              Installs the Grok Build CLI, then prompts for this URL and your token.
            </p>
          </details>
        </div>

        {/* Cumulative usage. */}
        <div className="jcode-extcard">
          <span className="jcode-extlabel">Token usage</span>
          <div className="jcode-extstats">
            <div className="jcode-extstat">
              <span className="jcode-extnum">{fmt(session.in_tokens)}</span>
              <span className="jcode-extcap">input</span>
            </div>
            <div className="jcode-extstat">
              <span className="jcode-extnum">{fmt(session.out_tokens)}</span>
              <span className="jcode-extcap">output</span>
            </div>
            <div className="jcode-extstat">
              <span className="jcode-extnum">{fmt(session.requests)}</span>
              <span className="jcode-extcap">requests</span>
            </div>
          </div>
          <p className="jcode-empty">
            {session.last_used_at
              ? `Last used ${new Date(session.last_used_at).toLocaleString()}`
              : "Not used yet."}
            {session.expires_at
              ? ` · expires ${new Date(session.expires_at).toLocaleString()}`
              : " · no expiry"}
          </p>
        </div>

        <button
          type="button"
          className="jcode-act danger jcode-extdelete"
          disabled={busy}
          onClick={() => (confirmDel ? remove() : setConfirmDel(true))}
          onBlur={() => setConfirmDel(false)}
        >
          {confirmDel ? "Tap again — deletes this endpoint" : "Delete endpoint"}
        </button>
      </div>
    </section>
  );
}
