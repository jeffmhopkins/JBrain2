// One embedded player at a time across a chat's link cards (YouTube and X alike): starting
// one stops whichever was playing, so two videos never talk over each other.

import { useEffect } from "react";

let stopPlaying: (() => void) | null = null;

/** While `playing`, this card holds the one live slot; another card taking it calls `stop`. */
export function usePlayOne(playing: boolean, stop: () => void): void {
  // biome-ignore lint/correctness/useExhaustiveDependencies: `stop` is a fresh closure each render; only `playing` decides the claim
  useEffect(() => {
    if (!playing) return;
    const mine = () => stop();
    stopPlaying?.();
    stopPlaying = mine;
    return () => {
      if (stopPlaying === mine) stopPlaying = null;
    };
  }, [playing]);
}
