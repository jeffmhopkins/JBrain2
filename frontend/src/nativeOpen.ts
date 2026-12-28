// A tap on a native notification lands here: the Android owner app calls
// `window.__jbrainOpen(target)` with the notification's `open` field once the page is up.
// The grammar mirrors the box's allow-list (backend notify/channels.py `_OPEN`) so a target
// the box would never mint is refused here too, rather than guessed at.

import { useEffect, useRef } from "react";

declare global {
  interface Window {
    /** Open a notification's tap target; returns whether it was understood. Published for
     * the native owner app (docs/archive/OWNER_NOTIFICATIONS_PLAN.md). */
    __jbrainOpen?: ((target: string) => boolean) | undefined;
    /** Tell the Android owner app which chat is on screen ("" for none), so it holds back that
     * chat's question notification while the card is already showing. */
    __jbrainViewing?: ((chat: string) => void) | undefined;
  }
}

export const OPEN_SCREENS = ["cameras", "growbot", "jmolt", "ops"] as const;
export type OpenScreen = (typeof OPEN_SCREENS)[number];

export type OpenTarget =
  | { kind: "chat"; id: string }
  | { kind: "task"; id: string }
  | { kind: "camera"; camera: string; event: string | null }
  | { kind: "screen"; screen: OpenScreen };

const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const CHAT = new RegExp(`^chat:(${UUID})$`);
const TASK = /^task:([A-Za-z0-9-]{1,64})$/;
const CAMERA = new RegExp(`^camera:([0-9a-f]{12})(?::(${UUID}))?$`);
const SCREEN = new RegExp(`^screen:(${OPEN_SCREENS.join("|")})$`);

export function parseOpenTarget(raw: unknown): OpenTarget | null {
  if (typeof raw !== "string") return null;
  let m = CHAT.exec(raw);
  if (m) return { kind: "chat", id: m[1] as string };
  m = TASK.exec(raw);
  if (m) return { kind: "task", id: m[1] as string };
  m = CAMERA.exec(raw);
  if (m) return { kind: "camera", camera: m[1] as string, event: m[2] ?? null };
  m = SCREEN.exec(raw);
  if (m) return { kind: "screen", screen: m[1] as OpenScreen };
  return null;
}

const HASH = /^#open=(.*)$/;

/** A cold start from a tap arrives as `/#open=<target>`: the page was not up to be called. */
export function takeHashTarget(): OpenTarget | null {
  const m = HASH.exec(window.location.hash);
  if (!m) return null;
  window.history.replaceState(
    window.history.state,
    "",
    window.location.pathname + window.location.search,
  );
  try {
    return parseOpenTarget(decodeURIComponent(m[1] as string));
  } catch {
    return null;
  }
}

/** Publish `window.__jbrainOpen` while mounted. A tap that lands before `ready` (signed
 * in) — mid-load, or as a cold start's URL target — is held and acted on once it is: the
 * native side was told it was taken, so dropping it would lose it. `onOpen` always sees the
 * latest render's closure, so the bridge is registered once. */
export function useNativeOpen(ready: boolean, onOpen: (target: OpenTarget) => void): void {
  const ref = useRef(onOpen);
  ref.current = onOpen;
  const readyRef = useRef(ready);
  readyRef.current = ready;
  const held = useRef<OpenTarget | null>(null);
  useEffect(() => {
    window.__jbrainOpen = (raw) => {
      const target = parseOpenTarget(raw);
      if (target === null) return false;
      if (readyRef.current) ref.current(target);
      else held.current = target;
      return true;
    };
    return () => {
      window.__jbrainOpen = undefined;
    };
  }, []);
  useEffect(() => {
    const fromUrl = takeHashTarget();
    if (fromUrl !== null) held.current = fromUrl;
    if (!ready || held.current === null) return;
    const target = held.current;
    held.current = null;
    ref.current(target);
  }, [ready]);
}

/** Keep the Android owner app told which chat is on screen. Owner, 2026-12-28: a question
 * should notify "if I'm not in that session, but if I'm open in that session, it shouldn't".
 * The app knows on its own whether it is in the foreground; only the page knows the chat. */
export function useNativeViewing(chatId: string | null): void {
  useEffect(() => {
    window.__jbrainViewing?.(chatId ?? "");
  }, [chatId]);
  useEffect(() => () => window.__jbrainViewing?.(""), []);
}
