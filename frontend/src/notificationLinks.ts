// The two ways a tapped notification reaches the app (docs/plans/LAN_CAMERAS_PLAN.md W3c): the
// page's address on a cold start (`?notify=<kind>&ref=<ref>`), and `window.__jbrainNotification`
// from a host already showing it. Apart from App so the sign-in gate can be tested alone.

import { type MutableRefObject, useEffect } from "react";
import { notificationFromUrl, notificationTarget } from "./cameraMotion";

/** Handles both once signed in: before that there is nothing to open them over, and the
 *  address keeps the link so it still opens after the sign-in. */
export function useNotificationLinks(
  signedIn: boolean,
  open: MutableRefObject<(kind: string, ref: string) => boolean>,
): void {
  useEffect(() => {
    if (!signedIn) return;
    const link = notificationFromUrl(window.location.search);
    // Only a link this app opens is taken off the address; any other query is left alone.
    if (link && notificationTarget(link.kind, link.ref)) {
      window.history.replaceState(window.history.state, "", window.location.pathname);
      open.current(link.kind, link.ref);
    }
    window.__jbrainNotification = (kind, ref) => open.current(kind, ref);
    return () => {
      window.__jbrainNotification = undefined;
    };
  }, [signedIn, open]);
}
