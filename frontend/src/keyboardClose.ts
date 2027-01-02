/* A text box that lets go of focus when the phone's keyboard is put away (the back gesture, the
 * keyboard's own hide key). Android hides the keyboard without blurring the box, and a box that
 * still holds focus brings it straight back the moment dictation writes into it, so a tap on the
 * mic opened the keyboard nobody asked for (owner, 2027-01-02: *"if I click the transcribe
 * button, it shouldn't bring the keyboard up unless I actually click inside the Omnibox"*). Let
 * go, a mic tap leaves focus nowhere and the words land with the keyboard down; a tap in the box
 * brings it back as any tap does. */
import { type RefObject, useEffect } from "react";

/** How much the viewport must grow back for the keyboard to have gone: more than a browser's
 *  address bar sliding away, less than the smallest phone keyboard. */
export const KEYBOARD_PX = 150;

export function useBlurOnKeyboardClose(box: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const view = window.visualViewport;
    if (!view) return;
    // The shortest the viewport has been while the box held focus: the keyboard's top.
    let low = view.height;
    let width = view.width;
    const reset = () => {
      low = view.height;
      width = view.width;
    };
    const onResize = () => {
      const el = box.current;
      // A turn or a pinch changes the width too; that is a new baseline, not a keyboard.
      if (el === null || document.activeElement !== el || view.width !== width) return reset();
      if (view.height < low) low = view.height;
      else if (view.height - low > KEYBOARD_PX) {
        el.blur();
        reset();
      }
    };
    const onFocus = (e: FocusEvent) => {
      if (e.target === box.current) reset();
    };
    view.addEventListener("resize", onResize);
    document.addEventListener("focusin", onFocus);
    return () => {
      view.removeEventListener("resize", onResize);
      document.removeEventListener("focusin", onFocus);
    };
  }, [box]);
}
