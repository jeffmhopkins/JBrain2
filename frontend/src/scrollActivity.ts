// Scroll bars while scrolling, on touch screens. The Android owner app's WebView paints
// no scroll bar for an element that scrolls inside the page (Chrome on a phone at least
// flashes one), and almost every list here scrolls inside the page rather than the page
// itself, so on the phone nothing ever said how long a list was or where you were in it.
// A ::-webkit-scrollbar style is the one kind the WebView does draw, but it draws it all
// the time; this marks the element being scrolled so the stylesheet shows its thumb only
// then, the way the platform's own bars come and go (styles.css "Scroll bars").

export const SCROLLING_ATTR = "data-scrolling";

/** How long the thumb stays after the last scroll event: long enough to read where the
 *  list stopped, short enough to be gone before the next tap. */
export const LINGER_MS = 900;

const timers = new WeakMap<Element, ReturnType<typeof setTimeout>>();

function onScroll(event: Event): void {
  // A scroll on the page itself targets the document; its bar belongs to the root element.
  const target = event.target;
  const el = target instanceof Element ? target : document.documentElement;
  if (!el.hasAttribute(SCROLLING_ATTR)) el.setAttribute(SCROLLING_ATTR, "");
  const pending = timers.get(el);
  if (pending !== undefined) clearTimeout(pending);
  timers.set(
    el,
    setTimeout(() => {
      el.removeAttribute(SCROLLING_ATTR);
      timers.delete(el);
    }, LINGER_MS),
  );
}

/** Scroll events don't bubble, so one capturing listener on the document hears every
 *  scroller, including ones mounted later. Returns the uninstaller (tests). */
export function initScrollActivity(): () => void {
  document.addEventListener("scroll", onScroll, { capture: true, passive: true });
  return () => document.removeEventListener("scroll", onScroll, { capture: true });
}
