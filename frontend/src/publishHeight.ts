import { type RefObject, useLayoutEffect } from "react";

/** Publishes an out-of-flow bar's live height as a custom property on its parent, so the
 * scrollers beneath it can pad themselves clear. Measured, not assumed: the omnibox grows with
 * a draft and the top bar with its engine banner, and a fixed pad would hide content behind
 * either. The property is taken back when the bar stops floating or unmounts.
 *
 * `rootName`, when given, mirrors the height onto the document root too, for what is fixed to
 * the viewport outside the bar's subtree (the app-wide presence toast) and so cannot inherit it.
 * A hidden bar measures 0, so the mirror drops to 0 while its screen is covered. */
export function usePublishHeight(
  ref: RefObject<HTMLElement | null>,
  name: `--${string}`,
  enabled: boolean,
  rootName?: `--${string}`,
): void {
  useLayoutEffect(() => {
    const bar = ref.current;
    const host = bar?.parentElement;
    if (!enabled || !bar || !host) return;
    const root = document.documentElement;
    const publish = () => {
      const h = `${bar.offsetHeight}px`;
      host.style.setProperty(name, h);
      if (rootName) root.style.setProperty(rootName, h);
    };
    publish();
    const sizer = new ResizeObserver(publish);
    sizer.observe(bar);
    return () => {
      sizer.disconnect();
      host.style.removeProperty(name);
      if (rootName) root.style.removeProperty(rootName);
    };
  }, [ref, name, enabled, rootName]);
}
