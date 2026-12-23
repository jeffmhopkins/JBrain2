// Settings → Access → External LLM: token-gated public endpoints that hand the on-box coder
// to a client outside the app. It moved here when jcode, whose launcher it lived in, retired
// (CODER_SESSIONS_PLAN C5). A new endpoint opens straight onto its screen, because that is
// the one moment its secret can be shown.

import { type ReactNode, useEffect, useState } from "react";
import { api } from "../api/client";
import { ChevronRightIcon } from "../components/icons";
import type { ExternalSession } from "../externalLlm";
import { publicOrigin } from "../publicOrigin";
import { ExternalSessionScreen } from "./ExternalSessionScreen";

type Open = { session: ExternalSession; secret: string | null };

// Handed to a client outside the app, so never the phone's private origin.
export function externalEndpointUrl(id: string): string {
  return `${publicOrigin()}/api/ext/llm/${id}`;
}

export function ExternalLlmCard(): ReactNode {
  const [endpoints, setEndpoints] = useState<ExternalSession[] | null>(null);
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<Open | null>(null);

  function load() {
    void api
      .externalSessions()
      .then(setEndpoints)
      .catch(() => setEndpoints([]));
  }
  useEffect(load, []);

  async function create() {
    setBusy(true);
    setError(null);
    try {
      const m = await api.externalMint(label.trim() || "external session");
      setLabel("");
      setOpen({
        session: {
          id: m.id,
          label: m.label,
          enabled: true,
          created_at: new Date().toISOString(),
          expires_at: m.expires_at,
          last_used_at: null,
          in_tokens: 0,
          out_tokens: 0,
          requests: 0,
        },
        secret: m.token,
      });
      load();
    } catch {
      setError("Couldn't create the endpoint.");
    } finally {
      setBusy(false);
    }
  }

  const list = Array.isArray(endpoints) ? endpoints : [];
  return (
    <>
      <section className="settings-card">
        <h2 className="settings-label">External LLM</h2>
        <p className="settings-meta">
          A token-gated public endpoint that runs a remote coding client on your loaded coder model.
          Revoke it anytime.
        </p>
        <div className="debug-mint" aria-label="New external endpoint">
          <input
            value={label}
            placeholder="Name (e.g. Claude on my laptop)"
            aria-label="Endpoint label"
            onChange={(e) => setLabel(e.currentTarget.value)}
          />
          <button
            type="button"
            className="debug-mint-go"
            disabled={busy}
            onClick={() => void create()}
          >
            {busy ? "Creating…" : "Create endpoint"}
          </button>
        </div>
        {error && <p className="settings-meta settings-error debug-error">{error}</p>}
        {list.length > 0 && (
          <ul className="debug-token-list ext-llm-list" aria-label="External LLM endpoints">
            {list.map((e) => (
              <li key={e.id} className="debug-token-row">
                <button
                  type="button"
                  className="ext-llm-row"
                  onClick={() => setOpen({ session: e, secret: null })}
                >
                  <span className="debug-token-main">
                    <span className={`debug-token-name${e.enabled ? "" : " off"}`}>
                      {e.label || "external session"}
                    </span>
                    <span className="settings-meta">
                      {e.enabled ? "on" : "off"} · {e.requests.toLocaleString()} req ·{" "}
                      {(e.in_tokens + e.out_tokens).toLocaleString()} tok
                    </span>
                  </span>
                  <ChevronRightIcon size={16} />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {open && (
        <ExternalSessionScreen
          session={open.session}
          secret={open.secret}
          url={externalEndpointUrl(open.session.id)}
          onChanged={load}
          onClose={() => {
            setOpen(null);
            load();
          }}
        />
      )}
    </>
  );
}
