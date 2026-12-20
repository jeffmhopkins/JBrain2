// Where an overlay opened from inside a scrolling surface is mounted. A `position: fixed`
// overlay is placed against the screen only while no ancestor is transformed, and the chat is:
// it shifts by part of a pixel while a reply streams (`shiftBySubpixel`, footFollow.ts). So a
// surface that transforms its scroller names a root outside it, and every overlay primitive
// (Sheet, Dialog, the computation popover) portals there. They stay in the React tree where
// they were opened, so their events and context are unchanged. With no root named (every
// other screen) an overlay renders in place, as before.

import { type ReactNode, type ReactPortal, createContext, useContext } from "react";
import { createPortal } from "react-dom";

export const OverlayRootContext = createContext<HTMLElement | null>(null);

/** `overlay`, mounted in the nearest named overlay root if there is one. */
export function useOverlayRoot(): (overlay: ReactNode) => ReactNode | ReactPortal {
  const root = useContext(OverlayRootContext);
  return (overlay) => (root ? createPortal(overlay, root) : overlay);
}
