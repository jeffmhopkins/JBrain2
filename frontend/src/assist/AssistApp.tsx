// The sheet a hold of the phone's power button opens over whatever is on screen
// (docs/plans/PHONE_ASSISTANT_PLAN.md, mock docs/mocks/phone-assistant/a-peek-sheet.html).
// The Android app shows this page see-through in its own window; the app underneath stays
// visible past the scrim. It starts a new jerv chat, the snapshot of the screen in its first
// turn, and Open in JBrain carries that chat into the app as an ordinary one.

import {
  type CSSProperties,
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Markdown } from "../agent/markdown";
import type { AgentSession } from "../agent/types";
import { ApiError, api } from "../api/client";
import { closeTopModalLayer, useModalLayerCount } from "../backLayers";
import { Omnibox } from "../components/Omnibox";
import { freshCoords, warmFix } from "../location";
import type { SegState } from "../notes/modes";
import { createIdbStore } from "../notes/outbox";
import type { SendInput } from "../notes/useNotes";
import { useBackGesture } from "../useBackGesture";
import { AssistCamera, type Grab } from "./AssistCamera";

export const ASSIST_PATH = "/assist";
/** The longest the sheet waits, unseen, for the screenshot before it shows without it. */
export const SHOT_HOLD_MS = 400;

/** Served by the Android app from memory, never by the box: the screen as the hold found it. */
export const SHOT_URL = "/__assist/shot.jpg";

/** Why the app had no picture to give (AssistShot.kt): the owner's switch is off, the app on
 * screen blocks capture, or the picture came too late. */
export const SHOT_REASON = "X-Assist-Shot";
type Missed = "off" | "none" | "late" | "setup";

/** When the sheet's page showed, and what let it, for the app's timing note (`assist.shown`):
 * ms since the page began loading. */
export interface ShownTiming {
  mount: number;
  shot: number;
  shown: number;
  by: "picture" | "cap" | "none";
}

declare global {
  interface Window {
    /** The Android app's side of the sheet (PageBridge.kt). Absent in a browser. */
    __jbrainAssist?:
      | {
          open: (chatId: string) => void;
          close: () => void;
          settings: () => void;
          /** Not in apps before build 329. */
          shown?: (timing: ShownTiming) => void;
        }
      | undefined;
  }
}

export const isAssistPath = (): boolean => window.location.pathname === ASSIST_PATH;

/** A system bar's height, which the app passes as `?top=` / `?bottom=` (CSS px): the sheet
 * reaches under both bars, so `env(safe-area-inset-*)` reads 0 here. */
export const barHeight = (side: "top" | "bottom"): number => cssParam(side);

/** The screen's corner radius, which the app reads off the phone (`?corner=`, CSS px): the edge
 * glow follows its curve. 0, a square frame, where the app sent none. */
export const screenCorner = (): number => cssParam("corner");

const cssParam = (name: string): number => {
  const px = Number(new URLSearchParams(window.location.search).get(name));
  return Number.isFinite(px) && px > 0 && px < 200 ? px : 0;
};

interface Turn {
  role: "user" | "assistant";
  text: string;
  /** The first picture the turn carried, as an object URL. */
  picture?: string;
}

/** Where Open in JBrain goes: the app's own chat, or in a browser the web app's. */
export function openChat(id: string): void {
  if (window.__jbrainAssist) window.__jbrainAssist.open(id);
  else window.location.assign(`/#open=${encodeURIComponent(`chat:${id}`)}`);
}

export function closeSheet(): void {
  if (window.__jbrainAssist) window.__jbrainAssist.close();
  else window.location.assign("/");
}

/** Ends a chat's live turn whose id never came back: the box may take a moment to start it. */
async function cancelLive(chatId: string, tries = 3): Promise<void> {
  for (let i = 0; i < tries; i++) {
    const live = await api.sessionLiveRun(chatId).catch(() => null);
    if (live) {
      await api.cancelChatRun(live.runId).catch(() => undefined);
      return;
    }
    await new Promise((done) => setTimeout(done, 500));
  }
}

/** The app's own new chat for each conversation tab (useFullBrain's `newSessionBody`). */
const ALL_DOMAINS = ["general", "health", "finance", "location"];
function newChat(mode: "research" | "fullbrain") {
  return mode === "fullbrain"
    ? { domain_scopes: ALL_DOMAINS, agent: "curator", from_assistant: true }
    : { domain_scopes: [], agent: "jerv", from_assistant: true };
}

// Said in the box's own placeholder, the one place the owner wanted anything but the box
// (owner, 2026-12-24: no tray, nothing around it). Gone at the first word typed.
const MISSED: Record<Missed, string> = {
  // Pixels name the switch "Use screen and app data", others "Use screenshot".
  off: "No screenshot: Android didn’t share the screen. Ask anyway…",
  none: "No screenshot: this app blocks them. Ask anyway…",
  late: "No screenshot: it came too late. Ask anyway…",
  // Android won't hand a power-button assistant the screen; the app's accessibility switch can.
  setup: "No screenshot yet. Ask anyway…",
};

/** Text the app hands the sheet (AssistQuote): `picked` from another app's selection menu (Ask
 * JBrain), or `copied`, what was just copied, offered for one tap. Never sent until the owner asks. */
export const QUOTE_URL = "/__assist/quote";
export interface Quote {
  text: string;
  from: string;
  kind: "picked" | "copied";
}

const asQuote = (raw: unknown): Quote | null => {
  if (!raw || typeof raw !== "object") return null;
  const { text, from, kind } = raw as Record<string, unknown>;
  if (typeof text !== "string" || !text.trim()) return null;
  if (kind !== "picked" && kind !== "copied") return null;
  return { text, from: typeof from === "string" ? from : "", kind };
};

/** The words as sent: the quote as a Markdown blockquote, then the question. */
export const withQuote = (quote: string | null, words: string): string =>
  quote
    ? `${quote
        .trim()
        // Every line break Markdown honors, or a line could step out of the quote and read as
        // the owner's own words.
        .split(/\r\n|[\n\r\u2028\u2029\u0085\v\f]/)
        .map((line) => `> ${line}`)
        .join("\n")}\n\n${words}`
    : words;

/** The app opens its accessibility switch's own page for this path (AssistShot.SETUP). */
export const SETUP_URL = "/__assist/screen-setup";

type Saved = "sent" | "queued" | "failed";

/** An Entry is sent straight to the box. One the box can't be reached for goes in the app's own
 * outbox, which the app sends the next time it is open: the sheet never flushes that outbox
 * itself, since the app underneath may be flushing it too and would upload the files twice. */
async function saveNote(input: SendInput): Promise<Saved> {
  const note = {
    client_id: crypto.randomUUID(),
    domain: input.domain,
    destination: input.destination,
    body: input.body,
    created_at: new Date().toISOString(),
    tz_offset_minutes: -new Date().getTimezoneOffset(),
    ...(freshCoords() ?? {}),
  };
  let created: { id: string } | null = null;
  try {
    created = await api.createNote({
      ...note,
      ...(input.files.length ? { attachments_expected: input.files.length } : {}),
    });
  } catch (err) {
    // Refused by the box rather than not reached: queueing it would only be refused again.
    if (err instanceof ApiError && err.status < 500) return "failed";
  }
  const left = created ? [] : input.files;
  if (created) {
    for (const [i, file] of input.files.entries()) {
      try {
        await api.uploadAttachment(created.id, file, file.name);
      } catch {
        // The note is in; its files still to go ride the outbox under the same client id,
        // which the box answers with the note it already has.
        left.push(...input.files.slice(i));
        break;
      }
    }
    if (left.length === 0) return "sent";
  }
  try {
    await createIdbStore().put({
      ...note,
      attachments: left.map((f) => ({
        filename: f.name,
        media_type: f.type || "application/octet-stream",
        blob: f,
      })),
    });
    return "queued";
  } catch {
    return "failed";
  }
}

/** How long the screen above the box is held before it opens in Mark up. */
export const SCREEN_HOLD_MS = 500;

/** A tap and a hold on the screen above the box, kept apart: the hold's own release is no tap. */
function useScreenHold(onTap: () => void, onHold: () => boolean) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const held = useRef(false);
  const start = useRef({ x: 0, y: 0 });
  const latest = useRef({ onTap, onHold });
  latest.current = { onTap, onHold };
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  const release = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };
  return {
    onPointerDown: (e: React.PointerEvent) => {
      if (e.button > 0) return;
      held.current = false;
      start.current = { x: e.clientX, y: e.clientY };
      release();
      timer.current = setTimeout(() => {
        timer.current = null;
        // A hold with nothing to do leaves the release a tap.
        held.current = latest.current.onHold();
      }, SCREEN_HOLD_MS);
    },
    // A finger that wanders is not holding still on the screen.
    onPointerMove: (e: React.PointerEvent) => {
      if (Math.hypot(e.clientX - start.current.x, e.clientY - start.current.y) > 12) release();
    },
    onPointerUp: release,
    onPointerLeave: release,
    onPointerCancel: release,
    // Android's long-press menu would otherwise open over the screen.
    onContextMenu: (e: { preventDefault: () => void }) => e.preventDefault(),
    onClick: () => {
      if (held.current) {
        held.current = false;
        return;
      }
      latest.current.onTap();
    },
  };
}

/** How far the answer card is swiped, as a share of its width, before it goes. */
const SWIPE_AWAY = 0.3;

/** A quicker flick throws it however short, in px/ms, once past this many px. */
const FLICK_SPEED = 0.5;
const FLICK_MIN = 40;

/** How long the swiped card takes to slide off. */
const SWIPE_OUT_MS = 180;

/** A sideways swipe that throws the answer card off, for a fresh chat (owner, 2026-12-27: "if I
 *  side-swipe the response bubble, it should just kind of clear the previous conversation").
 *  Up and down stays the card's own scroll (`touch-action: pan-y`), and a turn still being
 *  written springs back: it is the one thing that can't be thrown away half done. `onThrow`
 *  runs as the card is let go, `onGone` once it has slid off. */
function useSwipeAway(onThrow: () => void, onGone: () => void, locked: boolean) {
  const [dx, setDx] = useState(0);
  const [leaving, setLeaving] = useState(0);
  const start = useRef<{
    id: number;
    x: number;
    y: number;
    sideways: boolean;
    last: { x: number; t: number };
    speed: number;
  } | null>(null);
  const latest = useRef({ onThrow, onGone });
  latest.current = { onThrow, onGone };
  useEffect(() => {
    if (!leaving) return;
    const t = setTimeout(() => {
      setLeaving(0);
      setDx(0);
      latest.current.onGone();
    }, SWIPE_OUT_MS);
    return () => clearTimeout(t);
  }, [leaving]);
  // Read from the event, not state: the last moves may not have rendered yet.
  const drag = (x: number, s0: { x: number }) => (locked ? (x - s0.x) / 4 : x - s0.x);
  const end = (e: React.PointerEvent<HTMLElement>, cancelled: boolean) => {
    const s0 = start.current;
    if (!s0 || s0.id !== e.pointerId) return;
    start.current = null;
    const moved = drag(e.clientX, s0);
    const width = e.currentTarget.offsetWidth || 1;
    const flicked = Math.abs(s0.speed) > FLICK_SPEED && Math.abs(moved) > FLICK_MIN;
    if (!cancelled && s0.sideways && !locked && (Math.abs(moved) > width * SWIPE_AWAY || flicked)) {
      // A flick goes the way it was flicked, even back over where the finger started.
      setLeaving((flicked ? s0.speed : moved) > 0 ? 1 : -1);
      latest.current.onThrow();
    } else {
      setDx(0);
    }
  };
  return {
    // Transform only: below full opacity the card's glass would lose its blur.
    style: (leaving
      ? {
          transform: `translateX(${leaving * 110}%)`,
          transition: `transform ${SWIPE_OUT_MS}ms ease-in`,
        }
      : dx
        ? { transform: `translateX(${dx}px)` }
        : undefined) as CSSProperties | undefined,
    handlers: {
      onPointerDown: (e: React.PointerEvent<HTMLElement>) => {
        // A second finger leaves the first one's drag alone (captured, so its release comes).
        if (leaving || start.current?.sideways || (e.pointerType === "mouse" && e.button !== 0))
          return;
        setDx(0);
        start.current = {
          id: e.pointerId,
          x: e.clientX,
          y: e.clientY,
          sideways: false,
          last: { x: e.clientX, t: e.timeStamp },
          speed: 0,
        };
      },
      onPointerMove: (e: React.PointerEvent<HTMLElement>) => {
        const s0 = start.current;
        if (!s0 || s0.id !== e.pointerId) return;
        const mx = e.clientX - s0.x;
        const my = e.clientY - s0.y;
        // Two moves in the same millisecond read as fast, not as no speed at all.
        s0.speed = (e.clientX - s0.last.x) / Math.max(1, e.timeStamp - s0.last.t);
        s0.last = { x: e.clientX, t: e.timeStamp };
        if (!s0.sideways) {
          // Decided once, past a slop: mostly sideways is a swipe, anything else is left alone.
          if (Math.hypot(mx, my) < 10) return;
          if (Math.abs(mx) < Math.abs(my) * 1.5) {
            start.current = null;
            return;
          }
          s0.sideways = true;
          e.currentTarget.setPointerCapture?.(e.pointerId);
        }
        // A turn still being written follows the finger only a little, then springs back.
        setDx(drag(e.clientX, s0));
      },
      onPointerUp: (e: React.PointerEvent<HTMLElement>) => end(e, false),
      onPointerCancel: (e: React.PointerEvent<HTMLElement>) => end(e, true),
    },
  };
}

export function AssistApp(): ReactNode {
  // The app's own box, opening on Research as the app does; the mic is there but off.
  const [seg, setSeg] = useState<SegState>({ row: "main", mode: "research" });
  const [shot, setShot] = useState<File[] | undefined>(undefined);
  // The screen under the sheet, drawn exactly over it: a page can't blur another app's window,
  // so the box's glass blurs this picture of it instead. Without one the glass goes near solid.
  const [screenUrl, setScreenUrl] = useState<string | null>(null);
  // On the root, where the app updates it as the keyboard comes and goes (MainActivity).
  useEffect(() => {
    const root = document.documentElement.style;
    if (!root.getPropertyValue("--assist-bottom")) {
      root.setProperty("--assist-bottom", `${barHeight("bottom")}px`);
    }
    // Also on the root for Mark up, which is portalled out of the sheet to the body.
    root.setProperty("--assist-top", `${barHeight("top")}px`);
    root.setProperty("--assist-corner", `${screenCorner()}px`);
    // The glow frames the phone's screen, not the page: the keyboard shortens the page, and a
    // frame that shrank with it curved its bottom corners in over the app above the keyboard
    // (owner, 2027-01-02). Kept the screen's height, it runs on down behind the keyboard instead.
    // Again on a resize: the page isn't rebuilt when the phone turns or unfolds.
    const screenH = () => root.setProperty("--assist-screen-h", `${window.screen.height}px`);
    screenH();
    window.addEventListener("resize", screenH);
    return () => window.removeEventListener("resize", screenH);
  }, []);
  useEffect(
    () => () => {
      if (screenUrl) URL.revokeObjectURL(screenUrl);
    },
    [screenUrl],
  );
  // The hold's screenshot as staged, so turning to the camera can take it back out of the box.
  const screenFile = useRef<File | null>(null);
  const [haveShot, setHaveShot] = useState(false);
  // The copy of it in the box now (or Mark up's marked copy), null while it isn't: the owner
  // attaches it with a tap on the screen above the box and takes it out with another (owner,
  // 2026-12-27: "by default, I do not want it to attach a screenshot").
  const shotIn = useRef<File | null>(null);
  // Every copy made of it, marked ones too, so one handed back to the box (a note that failed
  // to save) is known as the screen again.
  const copies = useRef(new WeakSet<File>());
  const [attached, setAttached] = useState(false);
  const [withdrawn, setWithdrawn] = useState<File | null>(null);
  const [markup, setMarkup] = useState<{ file: File } | null>(null);
  // The words of a turn the box took and then dropped, handed back to the box for a retry.
  const [retry, setRetry] = useState("");
  const [missed, setMissed] = useState<Missed | null>(null);
  // The quote above the box, and what was just copied, offered until it's used or waved off.
  const [quote, setQuote] = useState<string | null>(null);
  const [quoteFrom, setQuoteFrom] = useState("");
  const [copied, setCopied] = useState<Quote | null>(null);
  // Opened from another app's selection menu: it starts on jerv (Research), with no screenshot.
  const [picked, setPicked] = useState(false);
  useEffect(() => {
    let live = true;
    const load = () =>
      fetch(QUOTE_URL, { cache: "no-store" })
        .then((r) => (r.ok ? r.json() : null))
        .then((raw) => {
          const got = live ? asQuote(raw) : null;
          if (!got) return;
          if (got.kind === "picked") {
            setPicked(true);
            setQuote(got.text);
            setQuoteFrom(got.from);
            setSeg({ row: "main", mode: "research" });
          } else {
            setCopied(got);
          }
        })
        .catch(() => undefined);
    void load();
    // The clipboard can be read only once the sheet has focus, after the page loaded.
    window.addEventListener("jbrain-quote", load);
    return () => {
      live = false;
      window.removeEventListener("jbrain-quote", load);
    };
  }, []);
  const [session, setSession] = useState<AgentSession | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const stopRef = useRef<AbortController | null>(null);
  // The turn runs on at the box when the stream is cut, so Stop also ends it there.
  const runRef = useRef<string | null>(null);
  const list = useRef<HTMLDivElement>(null);
  // Whether the answer card follows the reply as it grows: only while the reader is at its
  // end, so scrolling back up to reread is not yanked down by every new word.
  const following = useRef(true);
  const lastTop = useRef(0);
  const pictures = useRef<string[]>([]);
  useEffect(
    () => () => {
      for (const url of pictures.current) URL.revokeObjectURL(url);
    },
    [],
  );

  useEffect(() => {
    // The owner's own page, so an Entry is placed as one written in the app would be.
    warmFix();
    document.documentElement.classList.add("assist-root");
    return () => document.documentElement.classList.remove("assist-root");
  }, []);

  // Nothing shows until the screenshot is in or known missing: drawn first as solid glass, the
  // sheet flicked to see-through a moment later (owner, 2026-12-26: "a little flicker").
  const [settled, setSettled] = useState(false);
  // The opening's timings, for the app's note: the owner felt every tenth of a second of it
  // ("almost two seconds"), and the app alone can't see where the page's share goes.
  const timing = useRef({ mount: 0, shot: 0, by: "" as ShownTiming["by"] | "" });
  const settle = useCallback((by: ShownTiming["by"]) => {
    if (!timing.current.by) timing.current.by = by;
    setSettled(true);
  }, []);
  useEffect(() => {
    if (!settled) return;
    const { mount, shot, by } = timing.current;
    const ms = (t: number) => Math.round(t);
    const at = performance.now();
    // After a frame: the app shows the page on this word, so the sheet is drawn by then.
    const frame = requestAnimationFrame(() =>
      window.__jbrainAssist?.shown?.({
        mount: ms(mount),
        shot: ms(shot),
        shown: ms(at),
        by: by || "cap",
      }),
    );
    return () => cancelAnimationFrame(frame);
  }, [settled]);
  // The screenshot shows only behind the sheet, where the glass blurs it. Above it the app
  // itself shows through the see-through window: a still of the screen laid over the live one
  // never quite matches it, and the swap read as a flicker (owner, 2026-12-26: "almost like
  // it's the screenshot causing it").
  const sheetRef = useRef<HTMLElement>(null);
  const [sheetTop, setSheetTop] = useState(0);
  useLayoutEffect(() => {
    const el = sheetRef.current;
    if (!el) return;
    // offsetTop, not the bounding box: the box's rise moves it by a transform as it comes. Two
    // px short, for the card glass's 1px bleed above it and offsetTop's rounding.
    const measure = () => setSheetTop(Math.max(0, el.offsetTop - 2));
    measure();
    // The keyboard opening shortens the window and moves the bottom-anchored sheet up without
    // resizing it, so the page's own size is watched too.
    const watch = new ResizeObserver(measure);
    watch.observe(el, { box: "border-box" });
    if (el.parentElement) watch.observe(el.parentElement);
    window.addEventListener("resize", measure);
    return () => {
      watch.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, []);
  useEffect(() => {
    timing.current.mount = performance.now();
    const t = setTimeout(() => settle("cap"), SHOT_HOLD_MS);
    return () => clearTimeout(t);
  }, [settle]);
  // The app stops guarding taps once the page commits, before the hold ends: a tap on the
  // still-unseen sheet closes it, as one before the page arrived does, rather than vanish.
  useEffect(() => {
    if (settled) return;
    const close = () => closeSheet();
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [settled]);

  useEffect(() => {
    let live = true;
    let picture = false;
    fetch(SHOT_URL, { cache: "no-store" })
      .then(async (r) => {
        if (r.ok) return r.blob();
        const why = r.headers.get(SHOT_REASON);
        if (live && (why === "off" || why === "none" || why === "late" || why === "setup")) {
          setMissed(why);
        }
        return null;
      })
      .then((blob) => {
        // A box answering the path with its own page would otherwise be attached as a picture.
        if (live && blob && blob.size > 0 && blob.type.startsWith("image/")) {
          const file = new File([blob], "screen.jpg", { type: blob.type || "image/jpeg" });
          // Not staged: the screen goes only when a tap above the box says so.
          screenFile.current = file;
          setHaveShot(true);
          setScreenUrl(URL.createObjectURL(file));
          picture = true;
          timing.current.shot = performance.now();
        }
      })
      .catch(() => undefined)
      .finally(() => {
        // With a picture, the page waits for it to be decoded ([shotDrawn]).
        if (live && !picture) settle("none");
      });
    return () => {
      live = false;
    };
  }, [settle]);
  // Shown the moment the picture had arrived, the box's glass had nothing under it for the
  // frames the phone took to decode a full-screen JPEG: the app showed sharp through it, then
  // the glass went dark (owner, 2026-12-26: "bottom of screen has a box that flickers").
  const shotDrawn = useCallback(
    (e: React.SyntheticEvent<HTMLImageElement>) => {
      e.currentTarget
        .decode()
        .catch(() => undefined)
        .finally(() => settle("picture"));
    },
    [settle],
  );
  const consumeDraft = useCallback(() => {
    setShot(undefined);
    setRetry("");
  }, []);

  // Mark up registers itself as a layer; with none open, back closes the sheet (the app's side).
  useBackGesture(useModalLayerCount(), closeTopModalLayer);

  const startFresh = () => {
    setBackdrop(null);
    setSession(null);
    setTurns([]);
    setError("");
  };
  // The chat it held stays in the app's chat list; only the sheet lets go of it. The chat goes
  // the moment the card is thrown, so a question sent while it slides starts the new one; the
  // card's words go once it is off, unless such a question has put its own there.
  const sends = useRef(0);
  const sendsAtThrow = useRef(0);
  const swipe = useSwipeAway(
    () => {
      sendsAtThrow.current = sends.current;
      setSession(null);
      setBackdrop(null);
    },
    () => {
      if (sends.current === sendsAtThrow.current) startFresh();
    },
    busy,
  );

  const changeSeg = (next: SegState) => {
    const talking = (m: string) => m === "research" || m === "fullbrain";
    // The answer streaming belongs to this tab's agent: the other one waits until it is done.
    if (busy && talking(next.mode) && next.mode !== seg.mode) return;
    // As in the app, a tap on the conversation tab already open starts a new chat, and the
    // other conversation tab is another agent's, so its chat starts fresh too.
    const theirs = next.mode === "fullbrain" ? "curator" : "jerv";
    const other = session !== null && session.agent !== theirs;
    if (!busy && talking(next.mode) && (next.mode === seg.mode || other)) startFresh();
    setSaved("");
    setError("");
    setSeg(next);
  };

  const converse = (typed: string, files: File[]): Promise<boolean> => {
    const sentQuote = quote;
    const words = withQuote(sentQuote, typed);
    const mode = seg.mode === "fullbrain" ? "fullbrain" : "research";
    const body = newChat(mode);
    // The other tab's chat is another agent's: a send there begins one of its own.
    const current = session && session.agent === body.agent ? session : null;
    sends.current += 1;
    if (!current && session) startFresh();
    setBusy(true);
    setError("");
    setSaved("");
    const picture = files.find((f) => f.type.startsWith("image/"));
    const pictureUrl = picture ? URL.createObjectURL(picture) : undefined;
    if (pictureUrl) pictures.current.push(pictureUrl);
    following.current = true;
    setTurns((t) => [
      ...(current ? t : []),
      { role: "user", text: words, ...(pictureUrl ? { picture: pictureUrl } : {}) },
      { role: "assistant", text: "" },
    ]);
    const controller = new AbortController();
    stopRef.current = controller;
    // Once the POST is out the box has the words and runs the turn on its own, even before its
    // run id comes back: from then on the turn is kept, never taken back and sent twice.
    let posted = false;
    let resolve: (ok: boolean) => void = () => undefined;
    const handed = new Promise<boolean>((done) => {
      resolve = done;
    });
    void (async () => {
      let chatId: string | null = current?.id ?? null;
      try {
        const chat = current ?? (await api.createSession(body));
        setSession(chat);
        chatId = chat.id;
        const ids: string[] = [];
        for (const file of files) ids.push((await api.uploadChatAttachment(chat.id, file)).id);
        if (controller.signal.aborted) throw new DOMException("stopped", "AbortError");
        posted = true;
        resolve(true);
        setQuote(null);
        const turn = {
          session_id: chat.id,
          message: words,
          ...(ids.length ? { attachment_ids: ids } : {}),
        };
        for await (const event of api.chat(turn, controller.signal)) {
          if (event.type === "run") {
            runRef.current = event.run_id;
          } else if (event.type === "text_delta") {
            setTurns((t) => {
              const last = t[t.length - 1];
              if (!last || last.role !== "assistant") return t;
              return [...t.slice(0, -1), { ...last, text: last.text + event.text }];
            });
          }
        }
      } catch {
        // No run id and not stopped means the box turned the POST down (or never got it): no
        // turn started there either.
        if (!posted || (runRef.current === null && !controller.signal.aborted)) {
          // The turn never reached the box, stopped or failed: the box takes the words and
          // files back, so a retry sends them again.
          if (pictureUrl) URL.revokeObjectURL(pictureUrl);
          setTurns((t) => t.slice(0, -2));
          if (posted) {
            setShot(files);
            setRetry(typed);
            // The quote was taken off the box once posted: it comes back with the words.
            setQuote(sentQuote);
          }
          if (!controller.signal.aborted) setError("Couldn’t reach the box. Try again.");
        } else if (controller.signal.aborted) {
          // Stopped before its id came back: find the run to end it at the box all the same.
          const id = chatId;
          if (runRef.current === null && id) void cancelLive(id);
          // Stopped: what was said stays in the chat, as it does in the app.
          setTurns((t) => {
            const last = t[t.length - 1];
            if (!last || last.role !== "assistant" || last.text) return t;
            return [...t.slice(0, -1), { ...last, text: "Stopped." }];
          });
        } else {
          setError("The answer was cut off. Open the chat in JBrain to see how it went.");
        }
      } finally {
        resolve(false);
        stopRef.current = null;
        runRef.current = null;
        setBusy(false);
      }
    })();
    return handed;
  };

  // The viewfinder (wave D). Its still becomes the backdrop the answer lands over, as the
  // screenshot's app does for a hold.
  const [camera, setCamera] = useState(false);
  const grab = useRef<Grab | null>(null);
  const [backdrop, setBackdrop] = useState<string | null>(null);
  useEffect(
    () => () => {
      if (backdrop) URL.revokeObjectURL(backdrop);
    },
    [backdrop],
  );
  const closeCamera = useCallback(() => setCamera(false), []);
  const cameraFailed = useCallback((why: string) => {
    setCamera(false);
    setError(why);
  }, []);
  /** The still the viewfinder holds now, which also closes it; null (said why) with none. */
  const takeStill = async (): Promise<File | null> => {
    const still = (await grab.current?.().catch(() => null)) ?? null;
    if (!still) {
      setError("The camera has no picture yet. Try again.");
      return null;
    }
    const url = URL.createObjectURL(still);
    // Decoded before the held viewfinder gives way to it, or the swap shows a frame of nothing.
    const img = new Image();
    img.src = url;
    // Optional only for jsdom, which has no decode(); every browser the sheet runs in does.
    await img.decode?.().catch(() => undefined);
    setBackdrop(url);
    setCamera(false);
    return still;
  };
  const openCamera = () => {
    // The camera is what the owner is asking about now, not the app under the sheet.
    if (shotIn.current) setWithdrawn(shotIn.current);
    setCamera(true);
  };
  const notScreen = (files: File[]) => files.filter((f) => f !== shotIn.current);

  /** Stages a fresh copy of the screenshot: a new File each time, so taking it out again is a
   *  change the box sees. */
  const attachShot = (): File | null => {
    const from = screenFile.current;
    if (!from) return null;
    const file = new File([from], from.name, { type: from.type });
    copies.current.add(file);
    shotIn.current = file;
    setAttached(true);
    setShot([file]);
    return file;
  };
  const tapScreen = () => {
    if (!screenFile.current || backdrop) return closeSheet();
    if (shotIn.current) {
      setWithdrawn(shotIn.current);
      shotIn.current = null;
      setAttached(false);
    } else {
      attachShot();
    }
  };
  const holdScreen = (): boolean => {
    if (!screenFile.current || backdrop) return false;
    navigator.vibrate?.(12);
    const file = shotIn.current ?? attachShot();
    if (file) setMarkup({ file });
    return true;
  };
  const filesChange = useCallback((files: File[]) => {
    // Gone when sent, taken out with its chip's ×, or deleted in Mark up; back when a send
    // that failed hands it back.
    const now = files.find((f) => copies.current.has(f)) ?? null;
    shotIn.current = now;
    setAttached(now !== null);
  }, []);
  const marked = useCallback((from: File, to: File) => {
    if (!copies.current.has(from)) return;
    copies.current.add(to);
    if (from === shotIn.current) shotIn.current = to;
  }, []);
  const hold = useScreenHold(tapScreen, holdScreen);
  // One still per tap: a second Send while the first is still being taken goes nowhere.
  const taking = useRef(false);
  const snap = async () => {
    if (taking.current) return;
    taking.current = true;
    const still = await takeStill();
    taking.current = false;
    if (still) setShot([still]);
  };
  // In the viewfinder a send takes the picture at that moment and goes with it; a send that
  // never reached the box hands the still back to the box with the words.
  const sendTurn = (words: string, files: File[]): Promise<boolean> => {
    if (!camera) return converse(words, files);
    if (taking.current) return Promise.resolve(false);
    taking.current = true;
    return takeStill().then((still) => {
      taking.current = false;
      if (!still) return false;
      return converse(words, [...notScreen(files), still]).then((ok) => {
        if (!ok) setShot([still]);
        return ok;
      });
    });
  };
  const sendEntry = (input: SendInput) => {
    if (!camera) return capture(input);
    if (taking.current) return;
    taking.current = true;
    void takeStill().then((still) => {
      taking.current = false;
      if (still) capture({ ...input, files: [...notScreen(input.files), still] });
      else {
        setRetry(input.body);
        if (input.files.length) setShot(input.files);
      }
    });
  };

  const capture = (input: SendInput) => {
    setError("");
    setSaved("Saving…");
    void saveNote({ ...input, body: withQuote(quote, input.body) }).then((how) => {
      if (how !== "failed") setQuote(null);
      if (how === "failed") {
        setSaved("");
        setError("Couldn’t save the note. Try again.");
        setRetry(input.body);
        if (input.files.length) setShot(input.files);
      } else {
        setSaved(
          how === "sent" ? "Saved to your notes." : "Saved. JBrain sends it when it’s next open.",
        );
      }
    });
  };

  const stop = () => {
    const run = runRef.current;
    if (run) void api.cancelChatRun(run).catch(() => undefined);
    stopRef.current?.abort();
  };

  // biome-ignore lint/correctness/useExhaustiveDependencies: follows the reply as each turn grows
  useEffect(() => {
    const el = list.current;
    if (el && following.current) el.scrollTop = el.scrollHeight;
  }, [turns]);

  const conversing = seg.mode === "research" || seg.mode === "fullbrain";
  const answered = conversing && turns.length > 0;

  return (
    <div
      className={`assist${backdrop || screenUrl ? "" : " assist-solid"}${settled ? "" : " assist-hold"}`}
      style={{ "--assist-top": `${barHeight("top")}px` } as CSSProperties}
    >
      {screenUrl && !backdrop && (
        <img
          className="assist-screen"
          src={screenUrl}
          alt=""
          style={{ clipPath: `inset(${sheetTop}px 0 0 0)` }}
          onLoad={shotDrawn}
          onError={() => settle("none")}
        />
      )}
      {backdrop && <img className="assist-backdrop" src={backdrop} alt="" />}
      <div className="assist-glow" aria-hidden="true">
        <div className="assist-glow-spin" />
      </div>
      <button
        type="button"
        className="assist-scrim"
        aria-label={
          haveShot && !backdrop ? (attached ? "Remove the screen" : "Attach the screen") : "Close"
        }
        aria-pressed={haveShot && !backdrop ? attached : undefined}
        {...hold}
      />
      {camera && <AssistCamera grab={grab} onClose={closeCamera} onFail={cameraFailed} />}
      <section className="assist-sheet" aria-label="jerv" ref={sheetRef}>
        {answered && !camera && (
          <div className="assist-card" style={swipe.style} {...swipe.handlers}>
            <div
              className="assist-turns"
              ref={list}
              onScroll={(e) => {
                // Only a move up lets go: the follow's own scroll can land short of a reply
                // that grew in the same frame, and must not read as the reader leaving.
                const el = e.currentTarget;
                if (el.scrollTop < lastTop.current - 1) following.current = false;
                else if (el.scrollHeight - el.scrollTop - el.clientHeight < 32)
                  following.current = true;
                lastTop.current = el.scrollTop;
              }}
            >
              {turns.map((turn, i) =>
                turn.role === "user" ? (
                  // biome-ignore lint/suspicious/noArrayIndexKey: turns are only ever appended
                  <div key={i} className="assist-you">
                    {turn.picture && <img src={turn.picture} alt="What you sent" />}
                    {turn.text && <span>{turn.text}</span>}
                  </div>
                ) : (
                  // biome-ignore lint/suspicious/noArrayIndexKey: turns are only ever appended
                  <div key={i} className="assist-jerv">
                    {turn.text ? (
                      <Markdown text={turn.text} streaming={busy && i === turns.length - 1} />
                    ) : (
                      <span className="assist-wait">Thinking…</span>
                    )}
                  </div>
                ),
              )}
            </div>
            {session && (
              <div className="assist-actions">
                <button type="button" className="assist-btn" onClick={() => openChat(session.id)}>
                  Open in JBrain
                </button>
              </div>
            )}
          </div>
        )}
        {missed === "setup" && !picked && conversing && !answered && !camera && (
          // The one thing besides the box: a one-time switch, gone for good once it's on.
          <button
            type="button"
            className="assist-note assist-setup"
            onClick={() =>
              // Opening Settings closes the sheet: the owner turns the switch on, then holds again.
              void fetch(SETUP_URL, {
                cache: "no-store",
                headers: { "X-Assist-Setup": "1" },
              }).catch(() => undefined)
            }
          >
            Turn on screenshots
          </button>
        )}
        {copied && !quote && !answered && !camera && (
          <button
            type="button"
            className="assist-note assist-setup"
            onClick={() => {
              setQuote(copied.text);
              setQuoteFrom("");
              setCopied(null);
            }}
          >
            Use copied text
          </button>
        )}
        {quote && (
          <blockquote className="assist-quote">
            <p>{quote}</p>
            {quoteFrom && <span className="assist-quote-from">from {quoteFrom}</span>}
            <button
              type="button"
              className="assist-quote-x"
              aria-label="Remove the quote"
              onClick={() => setQuote(null)}
            >
              ×
            </button>
          </blockquote>
        )}
        {error && <p className="assist-error">{error}</p>}
        {saved && !conversing && <p className="assist-note">{saved}</p>}

        {camera && (
          <div className="assist-shutter-row">
            <button
              type="button"
              className="assist-shutter"
              aria-label="Take the picture"
              onClick={() => void snap()}
            />
          </div>
        )}

        <div className="assist-box">
          <Omnibox
            seg={seg}
            onSegChange={changeSeg}
            onSend={sendEntry}
            onConversation={sendTurn}
            busy={conversing && busy}
            onStop={conversing ? stop : undefined}
            contextSessionId={conversing ? (session?.id ?? null) : null}
            onOpenLauncher={() => undefined}
            draft={retry}
            draftFiles={shot}
            onConsumeDraft={consumeDraft}
            placeholder={
              quote && conversing
                ? "Ask about this…"
                : missed && !picked && conversing && !answered && !camera
                  ? MISSED[missed]
                  : undefined
            }
            micAlways
            // Not while an answer comes: a send then waits for it, and would take its still later.
            onCamera={camera || busy ? undefined : openCamera}
            withdraw={withdrawn}
            markup={markup}
            markupChips
            onFilesChange={filesChange}
            onMarked={marked}
          />
        </div>
      </section>
    </div>
  );
}
