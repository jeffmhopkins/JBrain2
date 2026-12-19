// A box whose content swaps or folds glides between heights instead of jumping (owner,
// 2026-12-19: "when jumping between thinking/worked/complete in an agent turn, they need to
// smoothly change the chat position like our fade text effect does"). The chat follows its
// turns' sizes every frame (footFollow.ts), so a body that glides moves the chat by the pixel
// too; one that swaps in a frame moved it by the whole difference at once.

import { type RefObject, useLayoutEffect, useRef } from "react";

export const GLIDE_MS = 320;
const EASE = "cubic-bezier(0.25, 0.7, 0.3, 1)";

/**
 * Glide `ref`'s height from what it last painted at to its new natural height whenever `key`
 * changes. Web Animations, not a CSS transition: the box keeps no inline height to clean up,
 * and a switch mid-glide starts from where the glide had got to.
 */
export function useHeightGlide(ref: RefObject<HTMLElement | null>, key: unknown): void {
  const painted = useRef(0);
  const glide = useRef<Animation | null>(null);
  const watched = useRef<{ el: HTMLElement; ro: ResizeObserver } | null>(null);
  // Every commit, not once: the box can mount after the hook's host (a turn whose panel appears
  // with its first reasoning), and a watcher armed only on the host's mount never saw it.
  useLayoutEffect(() => {
    const el = ref.current;
    if (watched.current?.el === el) return;
    watched.current?.ro.disconnect();
    watched.current = null;
    if (!el || typeof ResizeObserver === "undefined") return;
    painted.current = el.getBoundingClientRect().height;
    const ro = new ResizeObserver(() => {
      painted.current = el.getBoundingClientRect().height;
    });
    ro.observe(el);
    watched.current = { el, ro };
  });
  useLayoutEffect(
    () => () => {
      watched.current?.ro.disconnect();
      watched.current = null;
    },
    [],
  );
  // biome-ignore lint/correctness/useExhaustiveDependencies: `key` is the trigger; the DOM is read
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof el.animate !== "function") return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    // Mid-glide the box reads at its animated height; settled, at its new one, so the start
    // is the height the observer last saw painted.
    const from = glide.current ? el.getBoundingClientRect().height : painted.current;
    glide.current?.cancel();
    glide.current = null;
    const to = el.getBoundingClientRect().height;
    if (Math.abs(to - from) < 1) return;
    // A grid body folds its one row to 0fr as it closes, which would squash its content to
    // nothing at once; held at 1fr, what was showing stays as the box glides shut over it.
    const a = el.animate(
      [
        { height: `${from}px`, gridTemplateRows: "1fr" },
        { height: `${to}px`, gridTemplateRows: "1fr" },
      ],
      {
        duration: GLIDE_MS,
        easing: EASE,
      },
    );
    glide.current = a;
    a.onfinish = () => {
      if (glide.current === a) glide.current = null;
    };
  }, [key]);
}
