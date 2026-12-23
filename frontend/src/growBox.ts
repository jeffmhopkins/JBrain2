import { type RefObject, useLayoutEffect } from "react";

/**
 * Grows a text box with what is in it: collapse to the CSS minimum, then take the content height.
 * Measured again whenever `key` changes, and whenever the box's width does: a page that starts
 * before its window has a size (the Android app's web view) wraps the placeholder a letter to a
 * line, and that height would otherwise stay until the first keystroke.
 */
export function useGrowBox(ref: RefObject<HTMLTextAreaElement | null>, key: unknown): void {
  // biome-ignore lint/correctness/useExhaustiveDependencies: `key` is the trigger; the DOM is read
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    let width = -1;
    const fit = () => {
      width = el.clientWidth;
      el.style.height = "auto";
      el.style.height = `${el.scrollHeight}px`;
    };
    fit();
    const watch = new ResizeObserver(() => {
      // The height is this hook's own doing; answering that would measure in circles.
      if (el.clientWidth !== width) fit();
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, [key]);
}
