// Server settings → Network: the address links that leave the app start with, the home
// network phones may be added from, and the box's certificate. Both saves change only from
// the home network, and the box says why in its own words when they don't (a 403 is where the
// owner is and the address it saw, a 422 the value).

import { type ReactNode, useEffect, useState } from "react";
import { ApiError, type PublicUrlSetting, api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { SettingLine, SettingsSub } from "../components/SettingsList";
import { CERT_URL } from "../growbot";
import { setPublicOrigin } from "../publicOrigin";

function saveError(e: unknown): string {
  if (e instanceof ApiError && (e.status === 403 || e.status === 422)) return e.message;
  return "Could not save.";
}

type Msg = { text: string; error: boolean } | null;

export function useNetwork() {
  const [publicUrl, setPublicUrl] = useState<PublicUrlSetting | null>(null);
  const [subnet, setSubnet] = useState<string | null>(null);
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
  return { publicUrl, setPublicUrl, subnet, setSubnet };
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
    </>
  );
}
