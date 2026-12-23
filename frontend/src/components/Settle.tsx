// Holds a surface's first paint until the reads it started on opening have answered, so a
// menu appears whole instead of drawing its static rows and then shoving them down as each
// loaded row (Reasoning, Shared pads, a setting's value) arrives (owner 2026-12-23: "most
// times when opening menus, they populate from values ... always refreshing at first load").
//
// It needs nothing from the rows themselves: React runs children's mount effects before a
// parent's, so by Settle's own effect every read its rows started is already in flight in
// the api client, which numbers them. A row that loads in two steps (a read, then a second
// read off the first) is waited out too, a round at a time. A slow box never holds the
// surface past HOLD_MS: then it shows what it has and the late rows arrive as before.
// Nothing in flight on opening (a surface with nothing to load) shows at once. The count is
// app-wide, so a poll that starts while a surface waits holds it to the cap at most; reads
// that skip the client's request() (EventSource streams, a lazy chunk) aren't waited for.

import { type HTMLAttributes, type ReactNode, useEffect, useState } from "react";
import { nextRequestSeq, requestsInFlightSince } from "../api/inflight";

export const HOLD_MS = 450;
// A read's answer lands in state a tick or two after its request settles (the body parse,
// then the row's setState), so each round waits that out before looking again.
const SETTLE_TICKS = 2;

function ticks(n: number): Promise<void> {
  let p = Promise.resolve();
  for (let i = 0; i < n; i++) p = p.then(() => new Promise((r) => setTimeout(r, 0)));
  return p;
}

/** A div that stays see-through (and untappable) until its rows' first reads are in. */
export function Settle({
  children,
  className,
  ...rest
}: HTMLAttributes<HTMLDivElement>): ReactNode {
  // Noted during the first render, before any row's effect fires its read.
  const [since] = useState(nextRequestSeq);
  const [settled, setSettled] = useState(false);

  useEffect(() => {
    if (requestsInFlightSince(since).length === 0) {
      setSettled(true);
      return;
    }
    // Off once unmounted or shown, so the loop stops waiting on reads nobody holds for.
    let live = true;
    const deadline = setTimeout(() => {
      live = false;
      setSettled(true);
    }, HOLD_MS);
    void (async () => {
      for (;;) {
        const pending = requestsInFlightSince(since);
        if (pending.length === 0) break;
        await Promise.allSettled(pending);
        await ticks(SETTLE_TICKS);
        if (!live) return;
      }
      live = false;
      clearTimeout(deadline);
      setSettled(true);
    })();
    return () => {
      live = false;
      clearTimeout(deadline);
    };
  }, [since]);

  return (
    <div
      {...rest}
      className={`settle${settled ? "" : " settling"}${className ? ` ${className}` : ""}`}
      aria-busy={settled ? undefined : true}
    >
      {children}
    </div>
  );
}
