import { type RefObject, useLayoutEffect } from "react";

/** Publishes an out-of-flow bar's live height as a custom property on its parent, so the
 * scrollers beneath it can pad themselves clear. Measured, not assumed: the omnibox grows with
 * a draft and the top bar with its engine banner, and a fixed pad would hide content behind
 * either. The property is taken back when the bar stops floating or unmounts. */
export function usePublishHeight(
  ref: RefObject<HTMLElement | null>,
  name: `--${string}`,
  enabled: boolean,
): void {
  useLayoutEffect(() => {
    const bar = ref.current;
    const host = bar?.parentElement;
    if (!enabled || !bar || !host) return;
    const publish = () => host.style.setProperty(name, `${bar.offsetHeight}px`);
    publish();
    const sizer = new ResizeObserver(publish);
    sizer.observe(bar);
    return () => {
      sizer.disconnect();
      host.style.removeProperty(name);
    };
  }, [ref, name, enabled]);
}
