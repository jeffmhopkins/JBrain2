// Server settings → Network: the address links that leave the app start with, the home
// network phones may be added from, the box's certificate, and the house's ad blocking (moved
// from the Home network screen, settings sweep W2; that screen keeps the per-device and
// per-site rules). Both saves change only from
// the home network, and the box says why in its own words when they don't (a 403 is where the
// owner is and the address it saw, a 422 the value).

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, type HomeNetSummary, type PublicUrlSetting, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { SettingLine, SettingsSub } from "../components/SettingsList";
import { CERT_URL } from "../growbot";
import { setPublicOrigin } from "../publicOrigin";

function saveError(e: unknown): string {
  if (e instanceof ApiError && (e.status === 403 || e.status === 422)) return e.message;
  return "Could not save.";
}

type Msg = { text: string; error: boolean } | null;

/** How long Pause holds blocking off before AdGuard turns it back on by itself. */
export const PAUSE_MINUTES = 30;

type Blocking = "on" | "pause" | "off";

/** Ad blocking as the box reports it: null until read, a reason while the DNS isn't answering. */
type Protection = { state: Blocking; resumesInS: number } | { down: string } | null;

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function protectionOf(s: HomeNetSummary): Protection {
  if (s.protection_enabled) return { state: "on", resumesInS: 0 };
  return s.resumes_in_s > 0
    ? { state: "pause", resumesInS: s.resumes_in_s }
    : { state: "off", resumesInS: 0 };
}

export function useNetwork() {
  const [publicUrl, setPublicUrl] = useState<PublicUrlSetting | null>(null);
  const [subnet, setSubnet] = useState<string | null>(null);
  const [protection, setProtection] = useState<Protection>(null);
  const readProtection = useCallback(async () => {
    try {
      setProtection(protectionOf(await api.homeNetwork()));
    } catch (e) {
      setProtection({ down: errorText(e) });
    }
  }, []);
  useEffect(() => {
    void readProtection();
  }, [readProtection]);
  // A timed pause counts down on the box; re-read as it ends so the line turns back to On.
  const resumes = protection && "state" in protection ? protection.resumesInS : 0;
  useEffect(() => {
    if (resumes <= 0) return;
    const t = window.setTimeout(() => void readProtection(), (Math.min(resumes, 60) + 1) * 1000);
    return () => window.clearTimeout(t);
  }, [resumes, readProtection]);
  useEffect(() => {
    let live = true;
    api
      .publicUrl()
      .then((s) => {
        if (live) setPublicUrl(s);
      })
      .catch(() => {});
    api
      .ownerEnrollSubnet()
      .then((s) => {
        if (live) setSubnet(s.subnet);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);
  return { publicUrl, setPublicUrl, subnet, setSubnet, protection, readProtection };
}

export type Network = ReturnType<typeof useNetwork>;

/** "brain.example.com" from the saved address, or the box's setup one. */
export function shareHost(p: PublicUrlSetting | null): string {
  const url = p ? p.url || p.env_url : "";
  if (!url) return p ? "Not set" : "";
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** The closed Network row and the Protection line: whether the house is filtered now. */
export function blockingText(p: Protection): string {
  if (p === null) return "";
  if ("down" in p) return "Not answering";
  if (p.state === "on") return "On";
  if (p.state === "pause") return `Paused · back in ${Math.ceil(p.resumesInS / 60)} min`;
  return "Off";
}

/** The closed Network row: ad blocking once read, else the share address. */
export function networkSummary(n: Network): string {
  const p = n.protection;
  if (p === null || "down" in p) return shareHost(n.publicUrl);
  return p.state === "on"
    ? "Ad blocking on"
    : p.state === "pause"
      ? "Ad blocking paused"
      : "Ad blocking off";
}

function MsgLine({ msg }: { msg: Msg }): ReactNode {
  if (!msg) return null;
  return <p className={`settings-meta${msg.error ? " settings-error" : ""}`}>{msg.text}</p>;
}

export function NetworkLines({ n }: { n: Network }): ReactNode {
  const [urlDraft, setUrlDraft] = useState(n.publicUrl?.url ?? "");
  const [urlMsg, setUrlMsg] = useState<Msg>(null);
  const [subnetDraft, setSubnetDraft] = useState(n.subnet ?? "");
  const [subnetMsg, setSubnetMsg] = useState<Msg>(null);
  const [certOs, setCertOs] = useState<"android" | "iphone">("android");
  const [blockMsg, setBlockMsg] = useState<Msg>(null);
  const [blockBusy, setBlockBusy] = useState(false);

  // The reads may land after the category opened; a draft the owner hasn't touched follows.
  useEffect(() => {
    if (n.publicUrl) setUrlDraft((d) => d || n.publicUrl?.url || "");
  }, [n.publicUrl]);
  useEffect(() => {
    if (n.subnet !== null) setSubnetDraft((d) => d || n.subnet || "");
  }, [n.subnet]);

  function saveUrl() {
    setUrlMsg(null);
    void api
      .setPublicUrl(urlDraft.trim())
      .then((s) => {
        n.setPublicUrl(s);
        setUrlDraft(s.url);
        setPublicOrigin(s.url || s.env_url || null);
        setUrlMsg({ text: "Saved.", error: false });
      })
      .catch((e) => setUrlMsg({ text: saveError(e), error: true }));
  }

  function pickBlocking(next: Blocking) {
    setBlockMsg(null);
    setBlockBusy(true);
    const minutes = next === "pause" ? PAUSE_MINUTES : 0;
    void api
      .setHomeNetworkProtection(next === "on", minutes)
      .then(() => n.readProtection())
      .catch((e) => setBlockMsg({ text: `Couldn't change blocking: ${errorText(e)}`, error: true }))
      .finally(() => setBlockBusy(false));
  }

  function saveSubnet() {
    setSubnetMsg(null);
    void api
      .setOwnerEnrollSubnet(subnetDraft.trim())
      .then((s) => {
        n.setSubnet(s.subnet);
        setSubnetDraft(s.subnet);
        setSubnetMsg({ text: "Saved.", error: false });
      })
      .catch((e) => setSubnetMsg({ text: saveError(e), error: true }));
  }

  return (
    <>
      <SettingsSub title="Addresses" />
      <SettingLine
        id="url"
        title="Links you share"
        value={shareHost(n.publicUrl)}
        hint="Share links, chat shares and map shares start with this, never the phone's private address."
      >
        <div className="devices-field">
          <input
            value={urlDraft}
            placeholder={n.publicUrl?.env_url || "https://brain.example.com"}
            aria-label="Public address"
            inputMode="url"
            onChange={(e) => setUrlDraft(e.currentTarget.value)}
          />
          <button type="button" onClick={saveUrl}>
            Save
          </button>
        </div>
        <MsgLine msg={urlMsg} />
        {n.publicUrl && !n.publicUrl.url && (
          <p className="settings-meta">
            {n.publicUrl.env_url
              ? `Using ${n.publicUrl.env_url} from the box's setup.`
              : "Not set: links use the address you opened this app at."}
          </p>
        )}
      </SettingLine>
      <SettingLine
        id="subnet"
        title="Home network"
        value={n.subnet ?? ""}
        hint="Phones can be added only from here, and it can be changed only from home."
      >
        <div className="devices-field">
          <input
            value={subnetDraft}
            placeholder="192.168.1.0/24"
            aria-label="Home subnet"
            onChange={(e) => setSubnetDraft(e.currentTarget.value)}
          />
          <button type="button" onClick={saveSubnet}>
            Save
          </button>
        </div>
        <MsgLine msg={subnetMsg} />
      </SettingLine>
      <SettingsSub title="Trust" />
      <SettingLine
        id="cert"
        title="Box certificate"
        value="Download"
        hint={
          certOs === "android"
            ? 'Settings → search "CA certificate" → Install a certificate → CA certificate. Newer Android also needs Chrome → Permissions → Nearby devices (or Local network) → Allow, or Chrome says ERR_TOO_MANY_RETRIES.'
            : "Settings → Profile Downloaded → Install, then General → About → Certificate Trust Settings."
        }
      >
        {/* A same-origin link: the api refuses it opened from another site (mail, chat) as
            cross-site, so this is the dependable way to the file. */}
        <a className="devices-primary" href={CERT_URL} download="jbrain-box-root.crt">
          Download the box's certificate
        </a>
        <p className="sl-hint">
          Install it once per phone so jbrain.local and GrowBot open with no warning.
        </p>
        <PickOne
          label="Steps for"
          value={certOs}
          onPick={setCertOs}
          options={[
            { key: "android", label: "Android" },
            { key: "iphone", label: "iPhone" },
          ]}
        />
      </SettingLine>
      <SettingsSub title="Protection" />
      <ProtectionLine p={n.protection} busy={blockBusy} msg={blockMsg} onPick={pickBlocking} />
    </>
  );
}

function ProtectionLine({
  p,
  busy,
  msg,
  onPick,
}: {
  p: Protection;
  busy: boolean;
  msg: Msg;
  onPick: (b: Blocking) => void;
}): ReactNode {
  const down = p !== null && "down" in p ? p.down : null;
  const state = p !== null && "state" in p ? p.state : null;
  const locked = state === null || busy;
  return (
    <SettingLine
      id="adblock"
      title="Block ads and trackers"
      value={p === null ? "…" : blockingText(p)}
      changed={state === "off" || state === "pause"}
      hint={`For every device on the home network. Pause turns it back on by itself after ${PAUSE_MINUTES} minutes; per-site rules are on the Home network screen.`}
    >
      <PickOne
        label="Ad blocking"
        value={state}
        onPick={onPick}
        options={[
          { key: "on", label: "On", disabled: locked },
          { key: "pause", label: `Pause ${PAUSE_MINUTES} min`, disabled: locked },
          { key: "off", label: "Off", warn: true, disabled: locked },
        ]}
      />
      {down !== null && (
        <p className="settings-meta settings-error">
          The house's DNS is not answering, so blocking can't be changed. {down}
        </p>
      )}
      <MsgLine msg={msg} />
    </SettingLine>
  );
}
