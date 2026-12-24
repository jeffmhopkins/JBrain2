// Settings → Devices: the owner's phones (OWNER_TUNNEL_PLAN §3.5, wave A5b; binding mock
// docs/mocks/owner-devices/b-devices-page.html). A phone that scanned the box's QR is a banner
// at the top, because confirming it is the security step: the code can be read off a TV or a
// screen, so only the owner comparing the words proves the phone is theirs. The code is shown
// from here (binding mock docs/mocks/android-pairing/, owner 2026-12-22).

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type CastTv,
  type OwnerApp,
  type OwnerDevice,
  type PublicUrlSetting,
  api,
} from "../api/client";
import { CERT_URL } from "../growbot";
import { setPublicOrigin } from "../publicOrigin";
import { ThisDeviceCard } from "./ThisDeviceCard";

export const APP_URL = "/api/owner-devices/app/jbrain.apk";

/** The version of the Android app this page is open in, or null in a browser. */
function appVersion(): number | null {
  const found = / JBrainOwner\/(\d+)/.exec(navigator.userAgent);
  return found ? Number(found[1]) : null;
}

declare global {
  interface Window {
    /** Set by the Android app (android PageBridge.kt): opens its Add a watch walkthrough. */
    __jbrainAddWatch?: (() => void) | undefined;
    /** The same, as an app from before Add a watch names it: its watch test screen. */
    __jbrainWatchTest?: (() => void) | undefined;
    /** Set by an app that can open the walkthrough on Update the watch, the watch's own pointer
     *  for a build it may not install itself. */
    __jbrainUpdateWatch?: (() => void) | undefined;
  }
}

/** Add a watch (docs/plans/WATCH_APP_PLAN.md W3): the app's step-by-step walkthrough, which also
 *  updates the watch over wireless debugging. Only inside the app, which does the work. */
function AddWatch() {
  const open =
    typeof window === "undefined"
      ? undefined
      : (window.__jbrainAddWatch ?? window.__jbrainWatchTest);
  if (typeof open !== "function") return null;
  const update = window.__jbrainUpdateWatch;
  // The button names the walk it starts: a row titled Add a watch with a button reading Open was
  // missed, and an Update the watch beside it at the same weight took the tap meant for adding.
  return (
    <div className="devices-app">
      <div className="devices-row-main">
        <span className="devices-name">Pixel Watch</span>
        <p className="settings-meta">Put jerv on your watch and pair it, step by step.</p>
        {typeof update === "function" && (
          <button type="button" className="devices-watch-update" onClick={() => update()}>
            Already added? Update the watch
          </button>
        )}
      </div>
      <button type="button" className="devices-app-get devices-watch-add" onClick={() => open()}>
        Add a watch
      </button>
    </div>
  );
}

/** How long an update reads as downloading: a 30 MB file from away, with room to spare. */
export const GETTING_MS = 60_000;

/** Where to get the app; inside it, whether there is a newer one. The app hands a tap on this
 *  file to Android's installer (android Updater.kt); it also installs a newer one by itself once off
 *  the screen (android AutoUpdate.kt), as the watch does on its charger, unless they are held. */
function AppLink() {
  const [app, setApp] = useState<OwnerApp | null | "asking" | "failed">("asking");
  // The file takes a while to come over before Android's installer shows (owner 2026-12-23:
  // "like 10s until anything happens"), and nothing tells the page when it has.
  const [getting, setGetting] = useState(false);
  // The page never hears how it ended: a failed download or a cancelled installer leaves
  // the app open on this, so after a while the tap is offered again.
  useEffect(() => {
    if (!getting) return;
    const t = setTimeout(() => setGetting(false), GETTING_MS);
    return () => clearTimeout(t);
  }, [getting]);
  useEffect(() => {
    let live = true;
    api
      .ownerApp()
      .then((a) => live && setApp(a))
      .catch(() => live && setApp("failed"));
    return () => {
      live = false;
    };
  }, []);
  const [holdFailed, setHoldFailed] = useState(false);
  const mine = appVersion();
  // Drawn before the answer, so that nothing below moves under a finger when it comes.
  const offer = app !== null && typeof app === "object" ? app : null;
  const current = offer !== null && mine !== null && mine >= offer.version;
  const toggleHeld = async () => {
    if (!offer) return;
    setHoldFailed(false);
    try {
      setApp({ ...offer, held: await api.setAppUpdatesHeld(!offer.held) });
    } catch {
      setHoldFailed(true);
    }
  };
  return (
    <>
      <div className="devices-app">
        <div className="devices-row-main">
          <span className="devices-name">Android app</span>
          <p className="settings-meta">
            {app === "asking" && "Checking…"}
            {app === "failed" && "The box didn't say. Open this page again."}
            {app === null && "The box has none yet. Ops → Update makes one."}
            {offer &&
              (current
                ? `Up to date · version ${mine}`
                : `Version ${offer.version} · ${Math.max(1, Math.round(offer.size / 1_000_000))} MB`)}
            {offer &&
              !current &&
              mine !== null &&
              (getting
                ? ". Downloading… the installer opens when it's done."
                : ". It closes when it's done; open it again.")}
          </p>
        </div>
        {offer && !current && (
          <a
            className="devices-app-get"
            href={APP_URL}
            download="jbrain.apk"
            aria-label={
              mine === null
                ? "Get the Android app"
                : getting
                  ? "Downloading the update"
                  : "Update this app"
            }
            aria-disabled={getting || undefined}
            onClick={(e) => {
              // A second tap would fetch the whole file again behind the first.
              if (getting) e.preventDefault();
              else if (mine !== null) setGetting(true);
            }}
          >
            {mine === null ? "Get" : getting ? "Downloading…" : "Update"}
          </a>
        )}
      </div>
      {offer && (
        <div className="settings-switch-row">
          <span className="settings-meta" style={{ margin: 0 }}>
            {holdFailed
              ? "Couldn't save. Try again."
              : "The phone and watch apps update by themselves after Ops → Update. Off keeps the version they have."}
          </span>
          <button
            type="button"
            role="switch"
            aria-label="Apps update by themselves"
            aria-checked={offer.held !== true}
            className={`settings-switch${offer.held !== true ? " on" : ""}`}
            onClick={() => void toggleHeld()}
          >
            <span className="knob" />
          </button>
        </div>
      )}
    </>
  );
}

/** Often enough that a phone that just scanned shows up while the owner is still at the box. */
export const POLL_MS = 2_000;
const LABEL_MAX = 80;

/** "just now", "4 min ago", "3 h ago"; older than a day reads as a date. */
export function seenText(iso: string, now: number): string {
  const s = (now - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(iso).toLocaleString();
}

// The two home-network-only saves answer the same way, in the box's own words: a 403 is where
// the owner is and the address it saw, a 422 the value.
function saveError(e: unknown): string {
  if (e instanceof ApiError && (e.status === 403 || e.status === 422)) return e.message;
  return "Could not save.";
}

/** A phone waiting to be let in. It holds its own error and busy state: with two phones
 *  waiting, one of them may be a stranger's. */
function WaitingPhone({
  device: d,
  onConfirmed,
  onReject,
}: {
  device: OwnerDevice;
  onConfirmed: () => void;
  onReject: () => void;
}) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function confirm() {
    setError(null);
    setBusy(true);
    void api
      .confirmOwnerDevice(d.id)
      .then(onConfirmed)
      .catch((e) => {
        setBusy(false);
        setError(
          e instanceof ApiError && e.status === 403
            ? e.message
            : "That didn't go through. Try again.",
        );
      });
  }

  return (
    <section className="devices-banner" aria-label={`${d.label} wants in`}>
      <span className="devices-banner-ic" aria-hidden="true">
        !
      </span>
      <div className="devices-banner-body">
        <h2 className="devices-banner-title">{d.label} wants in</h2>
        <p className="settings-meta">
          It can't reach your box until you confirm. Check these match the phone:
        </p>
        <ul className="devices-words" aria-label="Words">
          {d.words.map((w, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the words can repeat; order is the identity.
            <li key={i}>{w}</li>
          ))}
        </ul>
        {error && <p className="settings-meta settings-error">{error}</p>}
        <div className="devices-actions">
          <button type="button" className="devices-go" disabled={busy} onClick={confirm}>
            Confirm
          </button>
          <button type="button" className="btn-destructive" onClick={onReject}>
            Not mine
          </button>
        </div>
      </div>
    </section>
  );
}

/** Sends one test notification and says whether a phone was listening for it: what a phone that
 *  shows nothing needs checked first. */
export function TestNotification() {
  const [msg, setMsg] = useState<{ text: string; error: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  // null until read: the switch shows no state it doesn't know.
  const [replies, setReplies] = useState<boolean | null>(null);
  useEffect(() => {
    let live = true;
    api
      .notificationSettings()
      .then((s) => {
        if (live) setReplies(s.replies);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);
  const toggleReplies = async () => {
    if (replies === null) return;
    try {
      setReplies((await api.setNotificationSettings({ replies: !replies })).replies);
    } catch {
      setMsg({ text: "Couldn't save that.", error: true });
    }
  };
  const send = async () => {
    setBusy(true);
    try {
      const { listening } = await api.sendTestNotification();
      setMsg(
        listening > 0
          ? { text: "Sent. Your phone's app is connected, so it should pop up now.", error: false }
          : {
              text: "No phone is listening right now, so nothing was shown. Open the app and try again.",
              error: true,
            },
      );
    } catch {
      setMsg({ text: "Couldn't send one.", error: true });
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="settings-card">
      <h2 className="settings-label">Notifications</h2>
      <div className="settings-switch-row">
        <span className="settings-meta" style={{ margin: 0 }}>
          When jerv answers in a chat you wrote in. Questions for you always come.
        </span>
        <button
          type="button"
          role="switch"
          aria-label="Notify when jerv answers"
          aria-checked={replies === true}
          className={`settings-switch${replies ? " on" : ""}`}
          disabled={replies === null}
          onClick={() => void toggleReplies()}
        >
          <span className="knob" />
        </button>
      </div>
      <button type="button" className="devices-primary" disabled={busy} onClick={() => void send()}>
        Send a test notification
      </button>
      {msg && (
        <p className={`settings-meta devices-msg${msg.error ? " settings-error" : ""}`}>
          {msg.text}
        </p>
      )}
    </section>
  );
}

export function DevicesSettings() {
  const [devices, setDevices] = useState<OwnerDevice[] | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [armedUntil, setArmedUntil] = useState<number | null>(null);
  const [armError, setArmError] = useState<string | null>(null);
  const [tvs, setTvs] = useState<CastTv[]>([]);
  // null is this screen; undefined, until the owner picks, is the first TV that would take it.
  const [picked, setPicked] = useState<string | null | undefined>(undefined);
  const [showing, setShowing] = useState(false);
  const [qr, setQr] = useState<string | null>(null);
  // The TV it is on; null is a screen, which after a reload is one we no longer have.
  const [shownOn, setShownOn] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [renaming, setRenaming] = useState<{ id: string; value: string } | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [publicUrl, setPublicUrl] = useState<PublicUrlSetting | null>(null);
  const [urlDraft, setUrlDraft] = useState("");
  const [urlMsg, setUrlMsg] = useState<{ text: string; error: boolean } | null>(null);
  const [subnetDraft, setSubnetDraft] = useState("");
  const [subnetMsg, setSubnetMsg] = useState<{ text: string; error: boolean } | null>(null);
  // Pending phones already there when the window opened, so only a new one ends the countdown.
  const pendingAtArm = useRef<Set<string>>(new Set());
  // The code on the card was up before this page opened, so only the box knows when it ends.
  const [found, setFound] = useState(false);
  const ownShow = useRef(false);
  const mounted = useRef(true);

  const load = useCallback(() => {
    void api
      .ownerDevices()
      .then((list) => {
        if (mounted.current) setDevices(list);
      })
      .catch(() => {
        if (mounted.current) setDevices((d) => d ?? []);
      });
  }, []);

  // A code may still be up from before this page was left, and Stop must stay within reach.
  const askShowing = useCallback(
    (again: boolean) => {
      void api
        .pairingCodeShowing()
        .then((r) => {
          // This page's own Show, tapped meanwhile, knows better.
          if (!mounted.current || ownShow.current) return;
          setFound(r.expires_at !== null);
          // Ended, perhaps by a scan: the phone is on the list by now, and nothing else asks.
          if (again && r.expires_at === null) load();
          setShownOn(r.tv_id);
          setNow(Date.now());
          setArmedUntil(r.expires_at === null ? null : new Date(r.expires_at).getTime());
        })
        .catch(() => {});
    },
    [load],
  );

  useEffect(() => {
    mounted.current = true;
    load();
    askShowing(false);
    void api
      .castTvs()
      .then((r) => {
        if (mounted.current) setTvs(r.tvs);
      })
      .catch(() => {});
    void api
      .publicUrl()
      .then((s) => {
        if (!mounted.current) return;
        setPublicUrl(s);
        setUrlDraft(s.url);
      })
      .catch(() => {});
    void api
      .ownerEnrollSubnet()
      .then((s) => {
        if (mounted.current) setSubnetDraft(s.subnet);
      })
      .catch(() => {});
    return () => {
      mounted.current = false;
    };
  }, [load, askShowing]);

  const list = devices ?? [];
  const pending = list.filter((d) => !d.confirmed && !d.revoked && !d.lapsed);
  const active = list.filter((d) => d.confirmed && !d.revoked);
  const revoked = list.filter((d) => d.revoked);
  const lapsed = list.filter((d) => d.lapsed && !d.revoked);
  const place = picked === undefined ? (tvs.find((t) => t.castable)?.id ?? null) : picked;
  const armed = armedUntil !== null;
  const polling = armed || pending.length > 0;

  useEffect(() => {
    if (!polling) return;
    const timer = window.setInterval(load, POLL_MS);
    return () => window.clearInterval(timer);
  }, [polling, load]);

  // A found code can end without this page hearing: refused by a TV, scanned, or stopped at
  // the box. So the box is asked until it says there is none.
  useEffect(() => {
    if (!found) return;
    const timer = window.setInterval(() => askShowing(true), POLL_MS);
    return () => window.clearInterval(timer);
  }, [found, askShowing]);

  useEffect(() => {
    if (armedUntil === null) return;
    const timer = window.setInterval(() => {
      const t = Date.now();
      setNow(t);
      if (t >= armedUntil) setArmedUntil(null);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [armedUntil]);

  // A phone that scanned has used the window, so the card goes back to idle and the banner
  // above takes over.
  const scanned = armed && !found && pending.some((d) => !pendingAtArm.current.has(d.id));
  useEffect(() => {
    if (scanned) setArmedUntil(null);
  }, [scanned]);

  function show() {
    setArmError(null);
    setShowing(true);
    ownShow.current = true;
    setFound(false);
    void api
      .showPairingCode(place)
      .then((r) => {
        pendingAtArm.current = new Set(pending.map((d) => d.id));
        setQr(r.qr_svg);
        setShownOn(place);
        setNow(Date.now());
        setArmedUntil(new Date(r.expires_at).getTime());
      })
      .catch((e) => {
        setArmError(
          e instanceof ApiError && (e.status === 409 || e.status === 503)
            ? e.message
            : "Could not reach the box.",
        );
      })
      .finally(() => setShowing(false));
  }

  function stop() {
    setArmError(null);
    // The card stays until the box has ended the code, or a failed Stop could not be retried.
    void api
      .stopPairingCode()
      .then(() => {
        ownShow.current = true;
        setFound(false);
        setArmedUntil(null);
      })
      .catch(() => setArmError("Could not reach the box to take it down."));
  }

  function act(call: Promise<void>) {
    setActionError(null);
    void call.then(load).catch(() => setActionError("That didn't go through. Try again."));
  }

  function saveRename() {
    if (!renaming) return;
    const label = renaming.value.trim();
    if (!label || label.length > LABEL_MAX) return;
    act(api.renameOwnerDevice(renaming.id, label));
    setRenaming(null);
  }

  function saveUrl() {
    setUrlMsg(null);
    void api
      .setPublicUrl(urlDraft.trim())
      .then((s) => {
        setPublicUrl(s);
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
        setSubnetDraft(s.subnet);
        setSubnetMsg({ text: "Saved.", error: false });
      })
      .catch((e) => setSubnetMsg({ text: saveError(e), error: true }));
  }

  const secondsLeft = armedUntil === null ? 0 : Math.max(0, Math.round((armedUntil - now) / 1000));
  const renameValid =
    renaming !== null &&
    renaming.value.trim().length > 0 &&
    renaming.value.trim().length <= LABEL_MAX;

  return (
    <>
      <ThisDeviceCard />
      {pending.map((d) => (
        <WaitingPhone
          key={d.id}
          device={d}
          onConfirmed={load}
          onReject={() => act(api.revokeOwnerDevice(d.id))}
        />
      ))}
      {actionError && <p className="settings-meta settings-error">{actionError}</p>}

      <section className="settings-card">
        {armed ? (
          <div className="devices-armed">
            {qr ? (
              <img
                className="devices-qr"
                alt="Pairing code"
                src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(qr)}`}
              />
            ) : null}
            <p className="devices-armed-title">
              {qr
                ? "Scan it with the new app"
                : shownOn
                  ? `The code is on ${tvs.find((t) => t.id === shownOn)?.name ?? "the TV"}`
                  : "A code is up"}
            </p>
            <p className="settings-meta">
              On your home Wi-Fi.{" "}
              <span aria-label={`${secondsLeft} seconds left`}>
                {Math.floor(secondsLeft / 60)}:{String(secondsLeft % 60).padStart(2, "0")} left
              </span>
            </p>
            <button type="button" className="devices-msg" onClick={stop}>
              Stop showing it
            </button>
          </div>
        ) : (
          <>
            <h2 className="settings-label">Add a phone</h2>
            {/* First, because the app has to be there before it can scan. */}
            <AppLink />
            <AddWatch />
            <p className="settings-meta">
              Show a code, then scan it with the JBrain app on your home Wi-Fi.
            </p>
            <fieldset className="devices-places" disabled={showing}>
              <legend className="settings-meta">Show it on</legend>
              {tvs.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  aria-pressed={place === t.id}
                  disabled={!t.castable}
                  onClick={() => setPicked(t.id)}
                >
                  {t.name}
                  {!t.castable && <span className="settings-meta"> · {t.why || "in use"}</span>}
                </button>
              ))}
              <button type="button" aria-pressed={place === null} onClick={() => setPicked(null)}>
                This screen
              </button>
            </fieldset>
            <button type="button" className="devices-primary" disabled={showing} onClick={show}>
              {showing ? "Showing it…" : "Show the code for 5 minutes"}
            </button>
          </>
        )}
        {armError && <p className="settings-meta settings-error devices-msg">{armError}</p>}
      </section>

      <section className="settings-card">
        <h2 className="settings-label">Your phones · {active.length}</h2>
        {active.length === 0 ? (
          <p className="settings-meta">None yet.</p>
        ) : (
          <ul className="devices-list" aria-label="Your phones">
            {active.map((d) => (
              <li key={d.id} className="devices-row">
                {renaming?.id === d.id ? (
                  <div className="devices-rename">
                    <input
                      value={renaming.value}
                      maxLength={LABEL_MAX}
                      aria-label="Phone name"
                      onChange={(e) => setRenaming({ id: d.id, value: e.currentTarget.value })}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") saveRename();
                        if (e.key === "Escape") setRenaming(null);
                      }}
                    />
                    <div className="devices-actions">
                      <button type="button" disabled={!renameValid} onClick={saveRename}>
                        Save
                      </button>
                      <button type="button" onClick={() => setRenaming(null)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="devices-row-main">
                      <div className="devices-name">
                        {d.label} <span className="devices-pill">connected</span>
                      </div>
                      <p className="settings-meta">
                        {d.last_seen_at
                          ? `last seen ${seenText(d.last_seen_at, Date.now())}${
                              d.last_ingress ? ` · via ${d.last_ingress}` : ""
                            }`
                          : "never seen"}
                      </p>
                    </div>
                    <div className="devices-row-actions">
                      <button
                        type="button"
                        onClick={() => setRenaming({ id: d.id, value: d.label })}
                      >
                        Rename
                      </button>
                      <button
                        type="button"
                        className="btn-destructive"
                        onClick={() => {
                          if (revoking === d.id) {
                            setRevoking(null);
                            act(api.revokeOwnerDevice(d.id));
                          } else setRevoking(d.id);
                        }}
                        onBlur={() => setRevoking(null)}
                      >
                        {revoking === d.id ? "Tap to confirm" : "Revoke"}
                      </button>
                    </div>
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
        {lapsed.length > 0 && (
          <ul className="devices-list" aria-label="Not confirmed in time">
            {lapsed.map((d) => (
              <li key={d.id} className="devices-row">
                <div className="devices-row-main">
                  <div className="devices-name">{d.label}</div>
                  <p className="settings-meta">Not confirmed in time. Scan again to add it.</p>
                </div>
                <div className="devices-row-actions">
                  <button type="button" onClick={() => act(api.revokeOwnerDevice(d.id))}>
                    Remove
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
        {revoked.length > 0 && (
          <p className="settings-meta devices-revoked">
            Revoked: {revoked.map((d) => d.label).join(", ")}
          </p>
        )}
      </section>

      <TestNotification />

      <section className="settings-card">
        <h2 className="settings-label">Links you share</h2>
        <div className="devices-field">
          <input
            value={urlDraft}
            placeholder={publicUrl?.env_url || "https://brain.example.com"}
            aria-label="Public address"
            inputMode="url"
            onChange={(e) => setUrlDraft(e.currentTarget.value)}
          />
          <button type="button" onClick={saveUrl}>
            Save
          </button>
        </div>
        {urlMsg && (
          <p className={`settings-meta devices-msg${urlMsg.error ? " settings-error" : ""}`}>
            {urlMsg.text}
          </p>
        )}
        <p className="settings-meta devices-msg">
          Share links, chat shares and map shares start with this address, never the phone's private
          one.
        </p>
        {publicUrl && !publicUrl.url && (
          <p className="settings-meta">
            {publicUrl.env_url
              ? `Using ${publicUrl.env_url} from the box's setup.`
              : "Not set: links use the address you opened this app at."}
          </p>
        )}
      </section>

      <section className="settings-card">
        <h2 className="settings-label">Home network</h2>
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
        {subnetMsg && (
          <p className={`settings-meta devices-msg${subnetMsg.error ? " settings-error" : ""}`}>
            {subnetMsg.text}
          </p>
        )}
        <p className="settings-meta devices-msg">
          Phones can be added only from this network. You can change it only from home.
        </p>
      </section>

      <section className="settings-card">
        <h2 className="settings-label">Box certificate</h2>
        <p className="settings-meta">
          Install it once on a phone and the box's own address (jbrain.local and GrowBot) opens with
          no warning. On Android, Settings → search "CA certificate" → Install a certificate → CA
          certificate. On iPhone, Settings → Profile Downloaded → Install, then General → About →
          Certificate Trust Settings. Newer Android also needs Chrome → Permissions → Nearby devices
          (or Local network) → Allow, or Chrome says ERR_TOO_MANY_RETRIES.
        </p>
        {/* A same-origin link: the api refuses it opened from another site (mail, chat) as
            cross-site, so this is the dependable way to the file. */}
        <a className="devices-primary devices-msg" href={CERT_URL} download="jbrain-box-root.crt">
          Download the box's certificate
        </a>
      </section>
    </>
  );
}
