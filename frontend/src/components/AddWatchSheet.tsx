// Add a watch, and Update the watch, on the box's own page (docs/plans/ANDROID_APP_PLAN.md design
// change 11; the native screen's mock D, docs/mocks/watch-app/d-logo.html): a bar of steps, one
// step at a time with a picture of the watch's own menu and the item to tap outlined, Back and one
// button, and a plain fix in rose when a step fails, the button then Try again. The walk is
// watchWalk.ts; the phone's bridge does the raw steps and this page asks the box the rest.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api/client";
import {
  type NativeBridge,
  type Walk,
  alreadyPaired,
  asFix,
  back,
  bar,
  checked,
  count,
  failed,
  fixText,
  heardSinceConfirmed,
  installed,
  joined,
  joinedDevice,
  opened,
  passed,
  restore,
  save,
  shown,
  startOver,
  step,
  toPair,
  toUpdate,
  unpaired,
  validCode,
  welcome,
  wiped,
  working,
} from "../watchWalk";
import { Sheet } from "./Sheet";

/** The box's pairing window. */
export const JOIN_MS = 5 * 60_000;
export const JOIN_POLL_MS = 3_000;
/** The box stamps a device's last word at most once a minute, so a watch that talked just before
 *  the confirm shows as heard only at its next stamp. */
export const HELLO_MS = 90_000;
export const HELLO_POLL_MS = 3_000;

interface AddWatchSheetProps {
  bridge: NativeBridge;
  /** Opened from Ops → Updates' Update the watch. */
  update: boolean;
  onClose: () => void;
}

const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));

export function AddWatchSheet({ bridge, update, onClose }: AddWatchSheetProps) {
  const [walk, setWalk] = useState<Walk>(() => opened(restore(), update));
  const [code, setCode] = useState("");
  const [pairing, setPairing] = useState("");
  const [address, setAddress] = useState("");
  const [words, setWords] = useState<string[] | null>(null);
  const [progress, setProgress] = useState<{ percent: number; line: string } | null>(null);
  // Bumped whenever the walk moves on by the owner's hand, or the sheet closes, so work for an
  // old step that ends late changes nothing.
  const turn = useRef(0);
  const current = useRef(walk);

  const set = useCallback((next: Walk) => {
    current.current = next;
    setWalk(next);
    save(next);
  }, []);

  useEffect(() => {
    save(current.current);
    return () => {
      turn.current++;
    };
  }, []);

  /** From the work: applied only if the owner has not moved on meanwhile. */
  const settle = useCallback(
    (asOf: number, change: (w: Walk) => Walk) => {
      if (asOf !== turn.current) return;
      setProgress(null);
      set(change(current.current));
    },
    [set],
  );

  const fail = (asOf: number, a: { fix?: string; detail?: string }) =>
    settle(asOf, (w) => failed(w, asFix(a.fix), String(a.detail ?? "")));

  const watchId = walk.watchId;
  const s = step(walk);
  useEffect(() => {
    if (s !== "words" || walk.done || words !== null || watchId === null) return;
    let live = true;
    api
      .ownerDevices()
      .then((list) => {
        const d = list.find((x) => x.id === watchId);
        if (live && d) setWords(d.words);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [s, walk.done, words, watchId]);

  const devices = async () => {
    try {
      return await api.ownerDevices();
    } catch {
      return null;
    }
  };

  async function join(asOf: number) {
    // The watch first, as the native walk did: a code the box hands out for a watch that isn't
    // there is wasted, and the walk would forget the watch it last joined for nothing.
    const reached = await bridge.call("watch.reach", { address });
    if (!reached.ok) return fail(asOf, reached);
    const before = await devices();
    if (before === null) return settle(asOf, (w) => failed(w, "BOX_UNREACHABLE"));
    let qr: string | null | undefined;
    try {
      qr = (await api.showPairingCode(null)).qr_text;
    } catch (e) {
      const fix =
        e instanceof ApiError
          ? e.status === 409
            ? "PHONE_WAITING"
            : "NO_CODE"
          : "BOX_UNREACHABLE";
      return settle(asOf, (w) => failed(w, fix));
    }
    if (!qr) return settle(asOf, (w) => failed(w, "NO_CODE"));
    if (asOf !== turn.current) return;
    // Saved before the wipe, not after: the page can be closed mid-join.
    set(wiped(current.current));
    const handed = await bridge.call("watch.handOver", { qr, address });
    if (!handed.ok) return fail(asOf, handed);
    if (asOf === turn.current)
      setProgress({ percent: -1, line: "Tap Join on the watch. Waiting for the watch to join…" });
    const ids = new Set(before.map((d) => d.id));
    const until = Date.now() + JOIN_MS;
    while (Date.now() < until && asOf === turn.current) {
      await wait(JOIN_POLL_MS);
      const list = await devices();
      const found = list && joinedDevice(list, ids);
      if (!found) continue;
      setWords(found.words);
      return settle(asOf, (w) => joined(w, found.id));
    }
    settle(asOf, (w) => failed(w, "NOT_JOINED"));
  }

  async function confirm(asOf: number) {
    const id = current.current.watchId;
    if (id === null) return settle(asOf, checked);
    try {
      await api.confirmOwnerDevice(id);
      settle(asOf, passed);
    } catch (e) {
      const fix = e instanceof ApiError && e.status === 404 ? "NOT_WAITING" : "CONFIRM_FAILED";
      settle(asOf, (w) => failed(w, fix));
    }
  }

  async function hello(asOf: number) {
    const id = current.current.watchId;
    if (id === null) return settle(asOf, checked);
    const until = Date.now() + HELLO_MS;
    for (;;) {
      const d = (await devices())?.find((x) => x.id === id);
      if (d && heardSinceConfirmed(d)) return settle(asOf, passed);
      if (asOf !== turn.current || Date.now() >= until) break;
      await wait(HELLO_POLL_MS);
    }
    settle(asOf, (w) => failed(w, "NOT_HEARD"));
  }

  async function run(asOf: number) {
    const w = current.current;
    switch (step(w)) {
      case "developer":
        return settle(asOf, passed);
      case "wireless": {
        const a = await bridge.call("watch.find", { address });
        if (!a.ok) return fail(asOf, a);
        return settle(asOf, (x) => (a.paired === true ? alreadyPaired(x) : passed(x)));
      }
      case "pair": {
        if (!validCode(code)) return settle(asOf, (x) => failed(x, "BAD_CODE"));
        const a = await bridge.call("watch.pair", { code: code.trim(), pairing });
        setCode("");
        return a.ok ? settle(asOf, passed) : fail(asOf, a);
      }
      case "install": {
        if (asOf === turn.current)
          setProgress({ percent: 0, line: "Getting the watch app from your box…" });
        const a = await bridge.call("watch.install", { address, adding: w.mode === "add" }, (p) => {
          if (asOf !== turn.current) return;
          setProgress({
            percent: Number(p.percent) || 0,
            line: p.putting ? "Putting it on the watch…" : "Getting the watch app from your box…",
          });
        });
        return a.ok ? settle(asOf, (x) => installed(x, a.selfUpdate === true)) : fail(asOf, a);
      }
      case "join":
        return join(asOf);
      case "words":
        return confirm(asOf);
      case "hello":
        return hello(asOf);
    }
  }

  function primary() {
    const w = current.current;
    if (w.done) {
      turn.current++;
      return set(unpaired(w) ? toPair(w) : toUpdate(w));
    }
    const asOf = ++turn.current;
    set(working(w));
    run(asOf).catch(() => settle(asOf, (x) => failed(x, "FAILED")));
  }

  function goBack() {
    turn.current++;
    setProgress(null);
    set(back(current.current));
  }

  function again() {
    turn.current++;
    setProgress(null);
    setWords(null);
    set(startOver());
  }

  if (walk.done) return <Done walk={walk} onPrimary={primary} onAgain={again} onClose={onClose} />;

  const v = shown(walk);
  // The pairing address is the way on when the phone can't see Pair new device by itself.
  const showPairing = s === "pair" && (walk.fix !== null || pairing !== "");
  const showAddress =
    (s === "wireless" || s === "install" || s === "join") &&
    (walk.fix === "WATCH_NOT_FOUND" || walk.fix === "NO_LOCAL_NETWORK" || address !== "");
  return (
    <Sheet title={v.title} onClose={onClose}>
      <Steps walk={walk} />
      <p className="aw-kicker">
        Step {walk.at + 1} of {count(walk)} · {v.where}
      </p>
      {walk.welcomeBack && <p className="aw-note ok">{welcome(walk.at)}</p>}
      {v.menu.length > 0 && <WatchMenu items={v.menu} hit={v.hit} />}
      <p className="aw-body">{v.body}</p>
      {s === "pair" && (
        <input
          className="aw-field"
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={6}
          placeholder="Six-digit code"
          aria-label="Six-digit code"
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
      )}
      {showPairing && (
        <input
          className="aw-field"
          placeholder="Or type the address the watch shows, like 192.168.1.20:37155"
          aria-label="Pairing address"
          value={pairing}
          onChange={(e) => setPairing(e.target.value)}
        />
      )}
      {showAddress && (
        <input
          className="aw-field"
          placeholder="Or type the address the watch shows, like 192.168.1.20:37155"
          aria-label="Watch address"
          value={address}
          onChange={(e) => setAddress(e.target.value)}
        />
      )}
      {s === "words" && (
        <p className="aw-words">
          {words === null ? "Asking the box for its words…" : words.join(" · ")}
        </p>
      )}
      {progress && (
        <div className="aw-progress">
          <p>{progress.line}</p>
          {progress.percent >= 0 && <progress max={100} value={progress.percent} />}
        </div>
      )}
      {walk.fix && <p className="aw-note bad">{fixText(walk.fix, walk.detail)}</p>}
      <div className="aw-foot">
        {walk.at > 0 ? (
          <button type="button" className="aw-btn" onClick={goBack}>
            Back
          </button>
        ) : (
          <span />
        )}
        <button type="button" className="aw-btn primary" onClick={primary} disabled={walk.busy}>
          {walk.fix ? "Try again" : v.button}
        </button>
      </div>
    </Sheet>
  );
}

function Steps({ walk }: { walk: Walk }) {
  return (
    <div className="aw-bar" aria-hidden="true">
      {bar(walk).map((b, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: the bar's segments are positional.
        <span key={i} className={`aw-seg ${b}`} />
      ))}
    </div>
  );
}

/** A picture of the watch's own screen: its menu items, with the one to tap outlined. */
function WatchMenu({ items, hit }: { items: string[]; hit: number }) {
  return (
    <div className="aw-watch" aria-hidden="true">
      {items.map((item, i) => (
        <span key={item} className={`aw-watch-item${i === hit ? " hit" : ""}`}>
          {item}
        </span>
      ))}
    </div>
  );
}

function Done({
  walk,
  onPrimary,
  onAgain,
  onClose,
}: {
  walk: Walk;
  onPrimary: () => void;
  onAgain: () => void;
  onClose: () => void;
}) {
  if (unpaired(walk)) {
    return (
      <Sheet title="The app is on the watch" onClose={onClose}>
        <p className="aw-note bad">This phone hasn't paired it with your box yet.</p>
        <p className="aw-body">
          If the watch shows Pair from your phone, keep Wireless debugging on and tap Pair the
          watch: it hands the watch a pairing code from the box, then shows six words to compare. A
          watch already talking to JBrain needs nothing; pairing it again replaces its old pairing.
        </p>
        <div className="aw-foot">
          <button type="button" className="aw-btn" onClick={onAgain}>
            Add another
          </button>
          <button type="button" className="aw-btn primary" onClick={onPrimary}>
            Pair the watch
          </button>
        </div>
      </Sheet>
    );
  }
  const updated = walk.mode === "update";
  const then =
    walk.selfUpdate === true
      ? "It updates itself from the box from now on: after an Ops → Update, tap Install on the watch when it asks. You can turn Wireless debugging off now."
      : walk.selfUpdate === false
        ? "This watch would not take the right to install its own updates, so after an Ops → Update tap Update the watch under Ops → Updates, with Wireless debugging on. You can turn Wireless debugging off until then."
        : "After an Ops → Update the watch offers its new version itself where it can; otherwise tap Update the watch under Ops → Updates.";
  return (
    <Sheet title={updated ? "The watch is up to date" : "Your watch is set up"} onClose={onClose}>
      <p className="aw-note ok">
        {updated
          ? "The newest watch app from your box is on the watch."
          : "Paired, installed, joined the box, and heard JBrain."}
      </p>
      <p className="aw-body">{then}</p>
      <div className="aw-foot">
        <button type="button" className="aw-btn" onClick={onAgain}>
          Add another
        </button>
        <button type="button" className="aw-btn primary" onClick={onPrimary}>
          Update the watch
        </button>
      </div>
    </Sheet>
  );
}
