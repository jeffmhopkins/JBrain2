// Device settings → Phones & watch: the owner's phones (OWNER_TUNNEL_PLAN §3.5, wave A5b;
// binding mock docs/mocks/settings-sweep/Main.dc.html). A phone that scanned the box's QR is a
// banner at the top of the category, because confirming it is the security step: the code can
// be read off a TV or a screen, so only the owner comparing the words proves the phone is
// theirs. The code is shown from here (binding mock docs/mocks/android-pairing/, 2026-12-22).
// Also this phone's Notifications line, which Device settings → This phone shows.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, type CastTv, type OwnerApp, type OwnerDevice, api } from "../api/client";
import { AddWatchSheet } from "../components/AddWatchSheet";
import { SettingLine, SettingsSub } from "../components/SettingsList";
import { watchBridge } from "../watchWalk";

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

/** Add a watch (docs/plans/WATCH_APP_PLAN.md W3): the step-by-step walkthrough, which also
 *  updates the watch over wireless debugging. Only inside the app, which does the work: on this
 *  page through its bridge where the app has one (ANDROID_APP_PLAN design change 11), otherwise
 *  on the app's own screen. */
function AddWatchLine() {
  const [walking, setWalking] = useState(false);
  const bridge = watchBridge();
  const native =
    typeof window === "undefined"
      ? undefined
      : (window.__jbrainAddWatch ?? window.__jbrainWatchTest);
  const open = bridge ? () => setWalking(true) : native;
  if (typeof open !== "function") return null;
  // The button names the walk it starts: a row titled Add a watch with a button reading Open was
  // missed. Updating an added watch is in Ops → Updates.
  return (
    <SettingLine
      id="addwatch"
      title="Add a watch"
      value="Pixel Watch"
      hint="Put jerv on your watch and pair it, step by step. Updates live in Ops → Updates."
    >
      <button type="button" className="devices-app-get devices-watch-add" onClick={() => open()}>
        Add a watch
      </button>
      {walking && bridge && (
        <AddWatchSheet bridge={bridge} update={false} onClose={() => setWalking(false)} />
      )}
    </SettingLine>
  );
}

/** How long an update reads as downloading: a 30 MB file from away, with room to spare. */
export const GETTING_MS = 60_000;

/** Where a phone without the app gets it. Inside the app this row is gone: its updates, and the
 *  tap for one it didn't install by itself, are in Ops → Updates (owner 2026-12-24: "remove it
 *  then from the other screen"). */
function AppLink() {
  const [app, setApp] = useState<OwnerApp | null | "asking" | "failed">("asking");
  const inApp = appVersion() !== null;
  useEffect(() => {
    if (inApp) return;
    let live = true;
    api
      .ownerApp()
      .then((a) => live && setApp(a))
      .catch(() => live && setApp("failed"));
    return () => {
      live = false;
    };
  }, [inApp]);
  if (inApp) return null;
  // Drawn before the answer, so that nothing below moves under a finger when it comes.
  const offer = app !== null && typeof app === "object" ? app : null;
  return (
    <div className="devices-app">
      <div className="devices-row-main">
        <span className="devices-name">Android app</span>
        <p className="settings-meta">
          {app === "asking" && "Checking…"}
          {app === "failed" && "The box didn't say. Open this page again."}
          {app === null && "The box has none yet. Ops → Update makes one."}
          {offer &&
            `Version ${offer.version} · ${Math.max(1, Math.round(offer.size / 1_000_000))} MB`}
        </p>
      </div>
      {offer && (
        <a
          className="devices-app-get"
          href={APP_URL}
          download="jbrain.apk"
          aria-label="Get the Android app"
        >
          Get
        </a>
      )}
    </div>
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

/** Whether a reply notifies, and one test notification that says whether a phone was listening
 *  for it: what a phone that shows nothing needs checked first. */
export function NotificationsLine() {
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
    <SettingLine
      id="notif"
      title="When jerv answers"
      value={replies === null ? "…" : replies ? "On" : "Off"}
      hint="For chats you wrote in. Questions for you always come."
    >
      <div className="settings-switch-row">
        <span className="settings-meta" style={{ margin: 0 }}>
          Notify this phone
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
      {msg && <p className={`settings-meta${msg.error ? " settings-error" : ""}`}>{msg.text}</p>}
    </SettingLine>
  );
}

/** The category's body: phones waiting to be let in, the owner's phones, and adding one. */
export function PhonesAndWatch() {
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

  const secondsLeft = armedUntil === null ? 0 : Math.max(0, Math.round((armedUntil - now) / 1000));
  const renameValid =
    renaming !== null &&
    renaming.value.trim().length > 0 &&
    renaming.value.trim().length <= LABEL_MAX;

  const addPhone = armed ? (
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
      {/* First, because the app has to be there before it can scan. */}
      <AppLink />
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
  );

  return (
    <>
      {pending.map((d) => (
        <div key={d.id} className="sl-nest-block">
          <WaitingPhone
            device={d}
            onConfirmed={load}
            onReject={() => act(api.revokeOwnerDevice(d.id))}
          />
        </div>
      ))}
      {actionError && (
        <div className="sl-nest-block">
          <p className="settings-meta settings-error">{actionError}</p>
        </div>
      )}

      <SettingsSub title={`Your phones · ${active.length}`} />
      {active.length === 0 && (
        <div className="sl-nest-block">
          <p className="settings-meta">None yet.</p>
        </div>
      )}
      {active.map((d) => (
        <SettingLine
          key={d.id}
          id={`phone:${d.id}`}
          title={d.label}
          value={d.last_seen_at ? `seen ${seenText(d.last_seen_at, Date.now())}` : "never seen"}
        >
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
              <p className="settings-meta">
                <span className="devices-pill">connected</span>{" "}
                {d.last_seen_at
                  ? `last seen ${seenText(d.last_seen_at, Date.now())}${
                      d.last_ingress ? ` · via ${d.last_ingress}` : ""
                    }`
                  : "never seen"}
              </p>
              <div className="devices-row-actions">
                <button type="button" onClick={() => setRenaming({ id: d.id, value: d.label })}>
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
        </SettingLine>
      ))}
      {lapsed.map((d) => (
        <SettingLine
          key={d.id}
          id={`phone:${d.id}`}
          title={d.label}
          value="not confirmed"
          hint="Not confirmed in time. Scan again to add it."
        >
          <div className="devices-row-actions">
            <button type="button" onClick={() => act(api.revokeOwnerDevice(d.id))}>
              Remove
            </button>
          </div>
        </SettingLine>
      ))}
      {revoked.length > 0 && (
        <div className="sl-nest-block">
          <p className="settings-meta devices-revoked">
            Revoked: {revoked.map((d) => d.label).join(", ")}
          </p>
        </div>
      )}

      <SettingsSub title="Add one" />
      <SettingLine
        id="addphone"
        title="Add a phone"
        value={
          armed
            ? `code up · ${Math.floor(secondsLeft / 60)}:${String(secondsLeft % 60).padStart(2, "0")}`
            : ""
        }
        hint={
          armed
            ? undefined
            : "Install the app first, then show a code and scan it on your home Wi-Fi."
        }
      >
        {addPhone}
        {armError && <p className="settings-meta settings-error">{armError}</p>}
      </SettingLine>
      <AddWatchLine />
    </>
  );
}
