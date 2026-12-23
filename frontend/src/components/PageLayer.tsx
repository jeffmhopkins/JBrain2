// A pushed page inside a card screen: its own back bar over the screen beneath, climbed by
// back or the platform Back gesture (it registers in the shared back-layer stack, like a
// Sheet), never a swipe down. Settings and Ops open their category tiles into one of these
// (DESIGN.md "Navigation: the card launcher").

import { type ReactNode, useEffect, useRef } from "react";
import { useBackLayer } from "../backLayers";
import { Settle } from "./Settle";
import { ChevronLeftIcon } from "./icons";

export function PageLayer({
  title,
  onBack,
  bodyClassName,
  children,
}: {
  title: string;
  onBack: () => void;
  bodyClassName?: string;
  children: ReactNode;
}) {
  useBackLayer(onBack);
  const back = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    back.current?.focus({ preventScroll: true });
  }, []);
  return (
    <div className="subscreen">
      <header className="top-bar">
        <button type="button" className="back-btn" onClick={onBack} aria-label="Back" ref={back}>
          <ChevronLeftIcon size={22} />
          <span className="screen-title">{title}</span>
        </button>
      </header>
      {/* The back bar shows at once; the page once the reads its rows start are in. */}
      <Settle className={`screen-body${bodyClassName ? ` ${bodyClassName}` : ""}`}>
        {children}
      </Settle>
    </div>
  );
}
